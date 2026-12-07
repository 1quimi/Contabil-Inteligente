"""Regras de integridade contábil reforçadas no próprio PostgreSQL.

Mesmo que algum código da aplicação tente burlar as regras, o banco recusa:
- lançamentos desbalanceados (débitos <> créditos) ou com menos de duas partidas;
- partidas em conta sintética, inativa ou de outra empresa;
- lançamentos em período encerrado;
- alteração ou exclusão de lançamentos contabilizados (só estorno é permitido);
- alteração ou exclusão da trilha de auditoria.
"""

INTEGRITY_SQL = r"""
CREATE OR REPLACE FUNCTION ci_block_change() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'CI_IMUTAVEL: registros de % não podem ser alterados ou excluídos', TG_TABLE_NAME
    USING ERRCODE = 'P0001';
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_lines_immutable ON journal_lines;
CREATE TRIGGER trg_lines_immutable BEFORE UPDATE OR DELETE ON journal_lines
  FOR EACH ROW EXECUTE FUNCTION ci_block_change();

DROP TRIGGER IF EXISTS trg_audit_immutable ON audit_log;
CREATE TRIGGER trg_audit_immutable BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION ci_block_change();

CREATE OR REPLACE FUNCTION ci_entry_guard() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: lançamentos contábeis não podem ser excluídos; utilize estorno'
      USING ERRCODE = 'P0001';
  END IF;
  IF NEW.company_id <> OLD.company_id OR NEW.number <> OLD.number OR NEW.date <> OLD.date
     OR NEW.history <> OLD.history OR NEW.total <> OLD.total OR NEW.origin <> OLD.origin
     OR NEW.reversal_of_id IS DISTINCT FROM OLD.reversal_of_id
     OR NEW.document IS DISTINCT FROM OLD.document THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: lançamento contabilizado não pode ser alterado; utilize estorno'
      USING ERRCODE = 'P0001';
  END IF;
  IF NEW.status <> OLD.status AND NOT (OLD.status = 'CONTABILIZADO' AND NEW.status = 'ESTORNADO'
       AND OLD.reversed_by_id IS NULL AND NEW.reversed_by_id IS NOT NULL) THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: transição de status inválida' USING ERRCODE = 'P0001';
  END IF;
  IF NEW.status = OLD.status AND NEW.reversed_by_id IS DISTINCT FROM OLD.reversed_by_id THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: vínculo de estorno inválido' USING ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_entry_guard ON journal_entries;
CREATE TRIGGER trg_entry_guard BEFORE UPDATE OR DELETE ON journal_entries
  FOR EACH ROW EXECUTE FUNCTION ci_entry_guard();

CREATE OR REPLACE FUNCTION ci_entry_period_check() RETURNS trigger AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM accounting_periods p
             WHERE p.company_id = NEW.company_id
               AND p.year = EXTRACT(YEAR FROM NEW.date)::int
               AND p.month = EXTRACT(MONTH FROM NEW.date)::int
               AND p.status = 'ENCERRADO') THEN
    RAISE EXCEPTION 'CI_PERIODO_ENCERRADO: o período %/% está encerrado',
      EXTRACT(MONTH FROM NEW.date)::int, EXTRACT(YEAR FROM NEW.date)::int USING ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_entry_period ON journal_entries;
CREATE TRIGGER trg_entry_period BEFORE INSERT ON journal_entries
  FOR EACH ROW EXECUTE FUNCTION ci_entry_period_check();

CREATE OR REPLACE FUNCTION ci_line_check() RETURNS trigger AS $$
DECLARE acc RECORD; ent RECORD;
BEGIN
  SELECT company_id INTO ent FROM journal_entries WHERE id = NEW.entry_id;
  SELECT company_id, is_analytic, is_active INTO acc FROM accounts WHERE id = NEW.account_id;
  IF ent.company_id <> NEW.company_id OR acc.company_id <> NEW.company_id THEN
    RAISE EXCEPTION 'CI_EMPRESA: partida de outra empresa' USING ERRCODE = 'P0001';
  END IF;
  IF NOT acc.is_analytic THEN
    RAISE EXCEPTION 'CI_CONTA_SINTETICA: lançamentos só em contas analíticas' USING ERRCODE = 'P0001';
  END IF;
  IF NOT acc.is_active THEN
    RAISE EXCEPTION 'CI_CONTA_INATIVA: conta inativa' USING ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_line_check ON journal_lines;
CREATE TRIGGER trg_line_check BEFORE INSERT ON journal_lines
  FOR EACH ROW EXECUTE FUNCTION ci_line_check();

CREATE OR REPLACE FUNCTION ci_entry_balance_check() RETURNS trigger AS $$
DECLARE d numeric; c numeric; n int; t numeric;
BEGIN
  SELECT COALESCE(SUM(debit),0), COALESCE(SUM(credit),0), COUNT(*) INTO d, c, n
    FROM journal_lines WHERE entry_id = NEW.entry_id;
  SELECT total INTO t FROM journal_entries WHERE id = NEW.entry_id;
  IF n < 2 OR d <> c OR d <> t THEN
    RAISE EXCEPTION 'CI_PARTIDAS_DOBRADAS: lançamento % desbalanceado (D=% C=% partidas=%)',
      NEW.entry_id, d, c, n USING ERRCODE = 'P0001';
  END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION ci_entry_has_lines_check() RETURNS trigger AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM journal_lines WHERE entry_id = NEW.id) THEN
    RAISE EXCEPTION 'CI_PARTIDAS_DOBRADAS: lançamento % sem partidas', NEW.id USING ERRCODE = 'P0001';
  END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_entry_has_lines ON journal_entries;
CREATE CONSTRAINT TRIGGER trg_entry_has_lines AFTER INSERT ON journal_entries
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ci_entry_has_lines_check();

DROP TRIGGER IF EXISTS trg_entry_balance ON journal_lines;
CREATE CONSTRAINT TRIGGER trg_entry_balance AFTER INSERT ON journal_lines
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ci_entry_balance_check();
"""


# Expurgo de pares lançamento + estorno (migração 0010). Fora disso, as regras acima continuam valendo: a exclusão só é
# aceita quando a própria transação liga ci.expurgo_estornos e o lançamento é um estornado ou um estorno de período não
# encerrado. Pares assim somam zero em todas as contas, então os saldos não mudam.
PURGE_SQL = r"""
CREATE OR REPLACE FUNCTION ci_purge_ok(p_company int, p_status text, p_reversal_of int, p_date date) RETURNS boolean AS $$
BEGIN
  RETURN COALESCE(current_setting('ci.expurgo_estornos', true), '') = 'on'
    AND (p_status = 'ESTORNADO' OR p_reversal_of IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM accounting_periods p
                    WHERE p.company_id = p_company AND p.year = EXTRACT(YEAR FROM p_date)::int
                      AND p.month = EXTRACT(MONTH FROM p_date)::int AND p.status = 'ENCERRADO');
END $$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION ci_line_guard() RETURNS trigger AS $$
DECLARE e RECORD;
BEGIN
  IF TG_OP = 'DELETE' THEN
    SELECT company_id, status::text AS status, reversal_of_id, date INTO e FROM journal_entries WHERE id = OLD.entry_id;
    IF FOUND AND ci_purge_ok(e.company_id, e.status, e.reversal_of_id, e.date) THEN
      RETURN OLD;
    END IF;
  END IF;
  RAISE EXCEPTION 'CI_IMUTAVEL: registros de % não podem ser alterados ou excluídos', TG_TABLE_NAME
    USING ERRCODE = 'P0001';
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_lines_immutable ON journal_lines;
CREATE TRIGGER trg_lines_immutable BEFORE UPDATE OR DELETE ON journal_lines
  FOR EACH ROW EXECUTE FUNCTION ci_line_guard();

CREATE OR REPLACE FUNCTION ci_entry_guard() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF ci_purge_ok(OLD.company_id, OLD.status::text, OLD.reversal_of_id, OLD.date) THEN
      RETURN OLD;
    END IF;
    RAISE EXCEPTION 'CI_IMUTAVEL: lançamentos contábeis não podem ser excluídos; utilize estorno'
      USING ERRCODE = 'P0001';
  END IF;
  IF NEW.company_id <> OLD.company_id OR NEW.number <> OLD.number OR NEW.date <> OLD.date
     OR NEW.history <> OLD.history OR NEW.total <> OLD.total OR NEW.origin <> OLD.origin
     OR NEW.reversal_of_id IS DISTINCT FROM OLD.reversal_of_id
     OR NEW.document IS DISTINCT FROM OLD.document THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: lançamento contabilizado não pode ser alterado; utilize estorno'
      USING ERRCODE = 'P0001';
  END IF;
  IF NEW.status <> OLD.status AND NOT (OLD.status = 'CONTABILIZADO' AND NEW.status = 'ESTORNADO'
       AND OLD.reversed_by_id IS NULL AND NEW.reversed_by_id IS NOT NULL) THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: transição de status inválida' USING ERRCODE = 'P0001';
  END IF;
  IF NEW.status = OLD.status AND NEW.reversed_by_id IS DISTINCT FROM OLD.reversed_by_id THEN
    RAISE EXCEPTION 'CI_IMUTAVEL: vínculo de estorno inválido' USING ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""

PURGE_DOWN_SQL = r"""
DROP TRIGGER IF EXISTS trg_lines_immutable ON journal_lines;
CREATE TRIGGER trg_lines_immutable BEFORE UPDATE OR DELETE ON journal_lines
  FOR EACH ROW EXECUTE FUNCTION ci_block_change();
DROP FUNCTION IF EXISTS ci_line_guard();
"""
