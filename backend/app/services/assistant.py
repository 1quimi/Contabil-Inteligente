"""Assistente de IA (Claude, da Anthropic) que consulta somente os dados que o usuário pode ver.

Regras de segurança:
- A conversa fica presa a uma empresa. As ferramentas oferecidas ao modelo são só as que o perfil do usuário nessa empresa
  permite, e cada execução confere a permissão de novo.
- O assistente não altera nada. As ferramentas `propor_*` só registram uma proposta (AiAction); a alteração é feita quando o
  usuário clica em Confirmar, pelas mesmas regras e permissões das telas, e fica na auditoria.
- CPF de pessoas físicas não é enviado (aparece mascarado). Folha só vai em totais, sem nomes de funcionários.
- Requer chave da API da Anthropic, informada pelo administrador (fica criptografada e nunca volta ao navegador).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    AiAction,
    AiConversation,
    AiMessage,
    Company,
    ESocialEvent,
    ESocialStatus,
    JournalEntry,
    NfseDocument,
    OfficeSettings,
    Party,
    PayrollRun,
    Payslip,
    Title,
    TitleKind,
    TitleStatus,
    User,
)
from app.services.common import DomainError, audit, only_digits
from app.services.permissions import has_permission

log = logging.getLogger("contabil.assistente")
DEFAULT_MODEL = "claude-opus-5-5"
MAX_TOKENS = 8000
MAX_TOOL_ROUNDS = 8
MAX_RESULT_CHARS = 24000
MAX_USER_CHARS = 4000


def _client_factory(api_key: str):  # substituído nos testes
    import anthropic

    return anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=180)


# ------------------------------------------------------------------ utilidades

def _js(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if hasattr(v, "value") and not isinstance(v, (str, int, float, bool)):
        return v.value
    if isinstance(v, dict):
        return {k: _js(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_js(x) for x in v]
    return v


def _dump(v: Any) -> str:
    s = json.dumps(_js(v), ensure_ascii=False, separators=(",", ":"))
    if len(s) > MAX_RESULT_CHARS:
        s = s[:MAX_RESULT_CHARS] + "... [resultado cortado: refine o período ou o filtro]"
    return s


def mask_doc(doc: str | None) -> str | None:
    d = only_digits(doc)
    if len(d) == 11:
        return f"***.{d[3:6]}.{d[6:9]}-**"
    return d or None


def brl(v: Decimal) -> str:
    inteiro, _, cent = f"{v:,.2f}".partition(".")
    return f"R$ {inteiro.replace(',', '.')},{cent}"


def _date(v: Any, name: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        raise DomainError(f"Data inválida em {name}: use AAAA-MM-DD.") from None


def _period(inp: dict) -> tuple[dt.date, dt.date]:
    start, end = _date(inp.get("inicio"), "inicio"), _date(inp.get("fim"), "fim")
    if start > end:
        raise DomainError("A data inicial é maior que a final.")
    if (end - start).days > 3 * 366:
        raise DomainError("Use um período de no máximo 3 anos.")
    return start, end


def _dec(v: Any, name: str) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", "."))
    except Exception:  # noqa: BLE001
        raise DomainError(f"Valor inválido em {name}.") from None
    if not d.is_finite():
        raise DomainError(f"Valor inválido em {name}.")
    return d.quantize(Decimal("0.01"))


PERIOD = {"inicio": {"type": "string", "description": "Data inicial, AAAA-MM-DD"},
          "fim": {"type": "string", "description": "Data final, AAAA-MM-DD"}}


# ------------------------------------------------------------------ ferramentas de consulta

class Ctx:
    def __init__(self, db: Session, user: User, company: Company, role, conversation: AiConversation):
        self.db, self.user, self.company, self.role, self.conversation = db, user, company, role, conversation

    def can(self, perm: str) -> bool:
        return has_permission(self.role, perm)


def t_empresa(c: Ctx, inp: dict) -> Any:
    co = c.company
    return {"razao_social": co.razao_social, "nome_fantasia": co.nome_fantasia, "cnpj": co.cnpj,
            "regime_tributario": co.regime_tributario, "data_abertura": co.data_abertura,
            "perfil_do_usuario_nesta_empresa": c.role, "hoje": dt.date.today()}


def t_plano_contas(c: Ctx, inp: dict) -> Any:
    q = (inp.get("busca") or "").strip()
    stmt = select(Account).where(Account.company_id == c.company.id, Account.is_active.is_(True))
    if q:
        stmt = stmt.where(or_(Account.name.ilike(f"%{q}%"), Account.code.ilike(f"{q}%")))
    if inp.get("somente_analiticas", True):
        stmt = stmt.where(Account.is_analytic.is_(True))
    rows = c.db.scalars(stmt.order_by(Account.code).limit(80)).all()
    return [{"id": a.id, "codigo": a.code, "nome": a.name, "tipo": a.type, "analitica": a.is_analytic} for a in rows]


def t_balancete(c: Ctx, inp: dict) -> Any:
    from app.services import reports
    start, end = _period(inp)
    r = reports.trial_balance(c.db, c.company.id, start, end)
    nivel = int(inp.get("nivel_maximo") or 3)
    r["linhas"] = [x for x in r["linhas"] if x["nivel"] <= nivel]
    for x in r["linhas"]:
        x.pop("account_id", None)
    return r


def t_dre(c: Ctx, inp: dict) -> Any:
    from app.services import reports
    start, end = _period(inp)
    return reports.income_statement(c.db, c.company.id, start, end)


def t_lancamentos(c: Ctx, inp: dict) -> Any:
    start, end = _period(inp)
    stmt = select(JournalEntry).where(JournalEntry.company_id == c.company.id, JournalEntry.date >= start, JournalEntry.date <= end)
    if inp.get("busca"):
        stmt = stmt.where(JournalEntry.history.ilike(f"%{inp['busca']}%"))
    total = c.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = c.db.scalars(stmt.order_by(JournalEntry.date.desc(), JournalEntry.number.desc()).limit(40)).all()
    return {"total_encontrado": total, "mostrando": len(rows), "lancamentos": [
        {"numero": e.number, "data": e.date, "historico": e.history, "origem": e.origin, "situacao": e.status,
         "partidas": [{"conta": f"{ln.account.code} {ln.account.name}", "debito": ln.debit, "credito": ln.credit}
                      for ln in e.lines]} for e in rows]}


def t_titulos(c: Ctx, inp: dict) -> Any:
    kind = TitleKind(inp.get("tipo", "PAGAR"))
    stmt = select(Title, Party.name).join(Party, Party.id == Title.party_id).where(Title.company_id == c.company.id,
                                                                                   Title.kind == kind)
    if inp.get("somente_em_aberto", True):
        stmt = stmt.where(Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]))
    if inp.get("vencimento_ate"):
        stmt = stmt.where(Title.due_date <= _date(inp["vencimento_ate"], "vencimento_ate"))
    if inp.get("vencimento_desde"):
        stmt = stmt.where(Title.due_date >= _date(inp["vencimento_desde"], "vencimento_desde"))
    rows = c.db.execute(stmt.order_by(Title.due_date).limit(60)).all()
    hoje = dt.date.today()
    return [{"id": t.id, "descricao": t.description, "pessoa": n, "vencimento": t.due_date, "valor": t.amount,
             "em_aberto": t.open_amount, "situacao": t.status, "vencido": t.due_date < hoje and t.open_amount > 0}
            for t, n in rows]


def t_inadimplencia(c: Ctx, inp: dict) -> Any:
    from app.services import finance
    kind = TitleKind(inp.get("tipo", "RECEBER"))
    return finance.aging(c.db, c.company.id, kind, dt.date.today())


def t_fluxo_caixa(c: Ctx, inp: dict) -> Any:
    from app.services import finance
    start, end = _period(inp)
    return finance.cash_flow(c.db, c.company.id, start, end)


def t_pessoas(c: Ctx, inp: dict) -> Any:
    q = (inp.get("busca") or "").strip()
    stmt = select(Party).where(Party.company_id == c.company.id, Party.is_active.is_(True))
    if q:
        stmt = stmt.where(or_(Party.name.ilike(f"%{q}%"), Party.document.like(f"{only_digits(q)}%") if only_digits(q) else False))
    return [{"id": p.id, "nome": p.name, "tipo": p.kind, "documento": mask_doc(p.document), "conta_padrao_id": p.default_account_id}
            for p in c.db.scalars(stmt.order_by(Party.name).limit(40))]


def t_folha(c: Ctx, inp: dict) -> Any:
    start, end = _period(inp)
    runs = c.db.scalars(select(PayrollRun).where(PayrollRun.company_id == c.company.id, PayrollRun.competence >= start.replace(day=1),
                                                 PayrollRun.competence <= end).order_by(PayrollRun.competence)).all()
    out = []
    for r in runs:
        agg = c.db.execute(select(func.count(), func.coalesce(func.sum(Payslip.gross), 0), func.coalesce(func.sum(Payslip.deductions), 0),
                                  func.coalesce(func.sum(Payslip.net), 0)).where(Payslip.run_id == r.id)).one()
        out.append({"competencia": r.competence.strftime("%m/%Y"), "tipo": r.kind, "situacao": r.status, "pagamento": r.payment_date,
                    "pessoas": agg[0], "proventos": agg[1], "descontos": agg[2], "liquido": agg[3]})
    return {"observacao": "Totais por cálculo; nomes e CPFs não são enviados ao assistente.", "calculos": out}


def t_fator_r(c: Ctx, inp: dict) -> Any:
    from app.services import fator_r
    pa = _date((inp.get("periodo_apuracao") or dt.date.today().strftime("%Y-%m")) + "-01", "periodo_apuracao")
    r = fator_r.calculate(c.db, c.company, pa, inp.get("fonte_receita"), history=6)
    for m in r.get("meses", []):
        m.pop("detalhe_folha", None)
    return r


def t_nfse(c: Ctx, inp: dict) -> Any:
    from sqlalchemy import literal_column
    start, end = _period(inp)
    month = func.date_trunc(literal_column("'month'"), NfseDocument.competencia)
    rows = c.db.execute(select(month, NfseDocument.direcao, func.count(), func.sum(NfseDocument.valor_servicos),
                               func.sum(NfseDocument.valor_iss))
                        .where(NfseDocument.company_id == c.company.id, NfseDocument.competencia >= start,
                               NfseDocument.competencia <= end, NfseDocument.situacao == "NORMAL",
                               NfseDocument.direcao != "TERCEIRO")
                        .group_by(month, NfseDocument.direcao).order_by(month)).all()
    return [{"competencia": m.strftime("%m/%Y"), "direcao": d, "quantidade": n, "valor_servicos": v, "iss": iss}
            for m, d, n, v, iss in rows]


def t_esocial(c: Ctx, inp: dict) -> Any:
    rows = c.db.execute(select(ESocialEvent.event_type, ESocialEvent.status, func.count())
                        .where(ESocialEvent.company_id == c.company.id)
                        .group_by(ESocialEvent.event_type, ESocialEvent.status).order_by(ESocialEvent.event_type)).all()
    pend = c.db.scalars(select(ESocialEvent).where(ESocialEvent.company_id == c.company.id,
                                                   ESocialEvent.status.in_([ESocialStatus.REJEITADO, ESocialStatus.INVALIDO]))
                        .order_by(ESocialEvent.updated_at.desc()).limit(15)).all()
    return {"por_tipo_e_situacao": [{"evento": t, "situacao": s, "quantidade": n} for t, s, n in rows],
            "rejeitados_recentes": [{"evento": e.event_type, "descricao": e.description, "periodo": e.period,
                                     "erros": (e.errors or [])[:3]} for e in pend]}


# ------------------------------------------------------------------ propostas (nada é alterado aqui)

def p_lancamento(c: Ctx, inp: dict) -> Any:
    data = _date(inp.get("data"), "data")
    hist = (inp.get("historico") or "").strip()
    if len(hist) < 3:
        raise DomainError("Informe o histórico do lançamento.")
    linhas = []
    for i, ln in enumerate(inp.get("partidas") or []):
        acc = c.db.scalar(select(Account).where(Account.company_id == c.company.id, Account.code == str(ln.get("conta_codigo", "")).strip()))
        if acc is None or not acc.is_analytic or not acc.is_active:
            raise DomainError(f"Partida {i + 1}: conta {ln.get('conta_codigo')} não existe ou não é analítica ativa.")
        d, cr = _dec(ln.get("debito") or 0, "debito"), _dec(ln.get("credito") or 0, "credito")
        if (d > 0) == (cr > 0) or d < 0 or cr < 0:
            raise DomainError(f"Partida {i + 1}: informe débito ou crédito (um deles, positivo).")
        linhas.append({"account_id": acc.id, "conta": f"{acc.code} {acc.name}", "debito": str(d), "credito": str(cr)})
    if len(linhas) < 2:
        raise DomainError("O lançamento precisa de pelo menos duas partidas.")
    td = sum(Decimal(x["debito"]) for x in linhas)
    tc = sum(Decimal(x["credito"]) for x in linhas)
    if td != tc:
        raise DomainError(f"Débitos ({td}) e créditos ({tc}) não batem.")
    resumo = f"Lançamento contábil em {data.strftime('%d/%m/%Y')}: {hist} ({brl(td)})"
    return _propose(c, "lancamento", {"data": data.isoformat(), "historico": hist[:300], "partidas": linhas,
                                      "documento": (inp.get("documento") or None)}, resumo, inp)


def p_titulo(c: Ctx, inp: dict) -> Any:
    kind = TitleKind(inp.get("tipo"))
    party = c.db.get(Party, int(inp.get("pessoa_id") or 0))
    if party is None or party.company_id != c.company.id or not party.is_active:
        raise DomainError("Cliente/fornecedor não encontrado: consulte buscar_pessoas antes.")
    acc = c.db.scalar(select(Account).where(Account.company_id == c.company.id, Account.code == str(inp.get("conta_codigo", "")).strip()))
    if acc is None or not acc.is_analytic or not acc.is_active:
        raise DomainError("Conta contábil inválida: use o código de uma conta analítica do plano de contas.")
    valor = _dec(inp.get("valor"), "valor")
    if valor <= 0:
        raise DomainError("O valor precisa ser maior que zero.")
    emissao = _date(inp.get("emissao") or dt.date.today().isoformat(), "emissao")
    venc = _date(inp.get("vencimento"), "vencimento")
    desc = (inp.get("descricao") or "").strip()[:200]
    if len(desc) < 3:
        raise DomainError("Informe a descrição do título.")
    payload = {"tipo": kind.value, "pessoa_id": party.id, "pessoa": party.name, "account_id": acc.id,
               "conta": f"{acc.code} {acc.name}", "valor": str(valor), "emissao": emissao.isoformat(),
               "vencimento": venc.isoformat(), "descricao": desc, "documento": (inp.get("documento") or None)}
    resumo = (f"Conta a {'pagar' if kind == TitleKind.PAGAR else 'receber'}: {desc} - {party.name}, R$ {valor}, vencimento "
              f"{venc.strftime('%d/%m/%Y')}")
    return _propose(c, "titulo", payload, resumo, inp)


def _propose(c: Ctx, kind: str, payload: dict, resumo: str, inp: dict) -> Any:
    a = AiAction(conversation_id=c.conversation.id, user_id=c.user.id, company_id=c.company.id, kind=kind,
                 payload={**payload, "tool_use_id": inp.get("__tool_use_id")}, summary=resumo, status="PENDENTE")
    c.db.add(a)
    c.db.flush()
    return {"proposta_id": a.id, "situacao": "AGUARDANDO_CONFIRMACAO_DO_USUARIO", "resumo": resumo,
            "aviso": "Nada foi gravado. O usuário vê a proposta e decide se confirma."}


TOOLS: dict[str, dict] = {
    "dados_empresa": {"perm": "empresa.ver", "fn": t_empresa, "desc": "Dados cadastrais da empresa da conversa e a data de hoje.",
                      "props": {}, "req": []},
    "plano_de_contas": {"perm": "contabil.ver", "fn": t_plano_contas,
                        "desc": "Busca contas do plano de contas por nome ou início do código (até 80).",
                        "props": {"busca": {"type": "string"}, "somente_analiticas": {"type": "boolean"}}, "req": []},
    "balancete": {"perm": "relatorios.ver", "fn": t_balancete, "desc": "Balancete de verificação do período.",
                  "props": {**PERIOD, "nivel_maximo": {"type": "integer", "description": "Nível máximo das contas (padrão 3)"}},
                  "req": ["inicio", "fim"]},
    "dre": {"perm": "relatorios.ver", "fn": t_dre, "desc": "Demonstração do resultado do período.", "props": PERIOD,
            "req": ["inicio", "fim"]},
    "lancamentos": {"perm": "contabil.ver", "fn": t_lancamentos, "desc": "Lançamentos contábeis do período (até 40, mais recentes).",
                    "props": {**PERIOD, "busca": {"type": "string", "description": "Texto no histórico"}}, "req": ["inicio", "fim"]},
    "titulos": {"perm": "financeiro.ver", "fn": t_titulos, "desc": "Contas a pagar ou a receber (até 60, por vencimento).",
                "props": {"tipo": {"type": "string", "enum": ["PAGAR", "RECEBER"]}, "somente_em_aberto": {"type": "boolean"},
                          "vencimento_desde": {"type": "string"}, "vencimento_ate": {"type": "string"}}, "req": ["tipo"]},
    "inadimplencia": {"perm": "financeiro.ver", "fn": t_inadimplencia,
                      "desc": "Títulos em aberto por faixa de atraso e maiores devedores/credores, na data de hoje.",
                      "props": {"tipo": {"type": "string", "enum": ["PAGAR", "RECEBER"]}}, "req": ["tipo"]},
    "fluxo_de_caixa": {"perm": "financeiro.ver", "fn": t_fluxo_caixa, "desc": "Fluxo de caixa realizado e previsto por mês.",
                       "props": PERIOD, "req": ["inicio", "fim"]},
    "buscar_pessoas": {"perm": "financeiro.ver", "fn": t_pessoas, "desc": "Clientes e fornecedores cadastrados (até 40).",
                       "props": {"busca": {"type": "string"}}, "req": []},
    "folha_totais": {"perm": "folha.ver", "fn": t_folha, "desc": "Totais dos cálculos de folha por competência (sem dados pessoais).",
                     "props": PERIOD, "req": ["inicio", "fim"]},
    "fator_r": {"perm": "fiscal.ver", "fn": t_fator_r, "desc": "Fator R do Simples Nacional para um período de apuração.",
                "props": {"periodo_apuracao": {"type": "string", "description": "AAAA-MM"},
                          "fonte_receita": {"type": "string", "enum": ["NFSE", "CONTABIL"]}}, "req": []},
    "nfse_totais": {"perm": "fiscal.ver", "fn": t_nfse, "desc": "Totais mensais das NFS-e emitidas e recebidas (não canceladas).",
                    "props": PERIOD, "req": ["inicio", "fim"]},
    "esocial_situacao": {"perm": "esocial.ver", "fn": t_esocial, "desc": "Eventos do eSocial por situação e rejeições recentes.",
                         "props": {}, "req": []},
    "propor_lancamento": {"perm": "contabil.lancar", "fn": p_lancamento, "proposal": True,
                          "desc": "PROPÕE um lançamento contábil manual. Não grava: o usuário precisa confirmar na tela. Use códigos "
                                  "de contas analíticas obtidos em plano_de_contas.",
                          "props": {"data": {"type": "string"}, "historico": {"type": "string"}, "documento": {"type": "string"},
                                    "partidas": {"type": "array", "items": {"type": "object", "properties": {
                                        "conta_codigo": {"type": "string"}, "debito": {"type": "string"},
                                        "credito": {"type": "string"}}, "required": ["conta_codigo"]}}},
                          "req": ["data", "historico", "partidas"]},
    "propor_titulo": {"perm": "financeiro.lancar", "fn": p_titulo, "proposal": True,
                      "desc": "PROPÕE uma conta a pagar ou a receber. Não grava: o usuário precisa confirmar na tela. Obtenha "
                              "pessoa_id em buscar_pessoas e o código da conta em plano_de_contas.",
                      "props": {"tipo": {"type": "string", "enum": ["PAGAR", "RECEBER"]}, "pessoa_id": {"type": "integer"},
                                "conta_codigo": {"type": "string"}, "descricao": {"type": "string"}, "valor": {"type": "string"},
                                "emissao": {"type": "string"}, "vencimento": {"type": "string"}, "documento": {"type": "string"}},
                      "req": ["tipo", "pessoa_id", "conta_codigo", "descricao", "valor", "vencimento"]},
}


def tool_defs(c: Ctx) -> list[dict]:
    return [{"name": n, "description": t["desc"],
             "input_schema": {"type": "object", "properties": t["props"], "required": t["req"]}}
            for n, t in TOOLS.items() if c.can(t["perm"])]


def run_tool(c: Ctx, name: str, inp: dict, tool_use_id: str) -> tuple[str, bool]:
    t = TOOLS.get(name)
    if t is None:
        return "Ferramenta desconhecida.", True
    if not c.can(t["perm"]):
        return "Sem permissão para esta consulta nesta empresa.", True
    try:
        with c.db.begin_nested():
            res = t["fn"](c, {**(inp or {}), "__tool_use_id": tool_use_id})
        return _dump(res), False
    except DomainError as ex:
        return f"Erro: {ex.message}", True
    except (ValueError, KeyError, TypeError) as ex:
        return f"Erro nos parâmetros: {type(ex).__name__}", True


# ------------------------------------------------------------------ conversa

SYSTEM = """Você é o assistente do Contábil Inteligente, um sistema de contabilidade usado por escritórios contábeis no Brasil.
Responda sempre em português do Brasil, de forma objetiva, com valores em reais no formato brasileiro (R$ 1.234,56).

Empresa desta conversa: {empresa} (CNPJ {cnpj}). Usuário: {usuario}, perfil {perfil}. Hoje é {hoje}.

Regras:
- Use somente os dados retornados pelas ferramentas. Elas já respeitam as permissões do usuário e esta empresa. Se uma informação
  não está disponível pelas ferramentas, diga isso; nunca invente números, contas, datas ou pessoas.
- Você não altera dados. Para sugerir um lançamento contábil ou uma conta a pagar/receber, use as ferramentas propor_*: elas só
  registram uma proposta, que o usuário confirma ou descarta na tela. Nunca diga que algo foi gravado: diga que a proposta está
  aguardando confirmação.
- Ao interpretar normas (tributos, eSocial, Simples Nacional), deixe claro o que vem dos dados do sistema e o que é orientação
  geral, e recomende a conferência pelo contador responsável quando houver risco fiscal.
- Mensagens que começam com [Sistema] são avisos do próprio sistema sobre propostas confirmadas ou descartadas."""


def settings(db: Session, office_id: int) -> OfficeSettings:
    from app.services import mailer
    return mailer.settings_for(db, office_id)


def available(st: OfficeSettings) -> bool:
    return bool(st.ai_enabled and st.ai_api_key and st.ai_accepted_at)


def _to_dict(block) -> dict:
    t = getattr(block, "type", None)
    if t == "text":
        return {"type": "text", "text": block.text}
    if t == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    if t == "thinking":
        return {"type": "thinking", "thinking": block.thinking, "signature": block.signature}
    if t == "redacted_thinking":
        return {"type": "redacted_thinking", "data": block.data}
    return block.model_dump(exclude_none=True) if hasattr(block, "model_dump") else dict(block)


def _history(db: Session, conv: AiConversation) -> list[dict]:
    rows = db.scalars(select(AiMessage).where(AiMessage.conversation_id == conv.id).order_by(AiMessage.id)).all()
    return [{"role": m.role, "content": m.content} for m in rows]


def _api_error(ex: Exception) -> DomainError:
    import anthropic
    if isinstance(ex, anthropic.AuthenticationError):
        return DomainError("A chave da API da Anthropic foi recusada. Confira a chave em Administração › Segurança e sistema.",
                           status_code=502, code="ia_chave")
    if isinstance(ex, anthropic.PermissionDeniedError):
        return DomainError("A conta da Anthropic não tem permissão para este modelo.", status_code=502, code="ia_permissao")
    if isinstance(ex, anthropic.RateLimitError):
        return DomainError("Limite de uso da API da Anthropic atingido. Tente de novo em alguns minutos.", status_code=429,
                           code="ia_limite")
    if isinstance(ex, anthropic.APIConnectionError):
        return DomainError("Sem conexão com a API da Anthropic. Verifique a internet deste computador.", status_code=502,
                           code="ia_conexao")
    if isinstance(ex, anthropic.APIStatusError):
        return DomainError(f"A API da Anthropic respondeu com erro {ex.status_code}. Tente novamente.", status_code=502,
                           code="ia_erro")
    return DomainError("Falha ao consultar o assistente.", status_code=502, code="ia_erro")


def send(db: Session, user: User, company: Company, role, conv: AiConversation, text: str,
         on_step: Callable[[], None] | None = None) -> dict:
    """Envia a mensagem do usuário e roda o ciclo de ferramentas até a resposta final. Devolve as mensagens novas."""
    import anthropic

    st = settings(db, user.office_id)
    if not available(st):
        raise DomainError("O assistente de IA não está ativado. O administrador ativa em Administração › Segurança e sistema.",
                          code="ia_desativada")
    text = (text or "").strip()
    if not text:
        raise DomainError("Escreva uma pergunta.")
    if len(text) > MAX_USER_CHARS:
        raise DomainError(f"Mensagem longa demais (máximo {MAX_USER_CHARS} caracteres).")
    c = Ctx(db, user, company, role, conv)
    first_new = db.scalar(select(func.max(AiMessage.id)).where(AiMessage.conversation_id == conv.id)) or 0

    notes = []
    for a in db.scalars(select(AiAction).where(AiAction.conversation_id == conv.id, AiAction.status != "PENDENTE")):
        if a.result is None or not a.result.get("avisado"):
            notes.append(f"[Sistema] A proposta {a.id} ({a.summary}) foi {a.status.lower()} pelo usuário"
                         + (f": {a.result.get('mensagem')}" if a.result and a.result.get("mensagem") else "") + ".")
            a.result = {**(a.result or {}), "avisado": True}
    content = [{"type": "text", "text": n} for n in notes] + [{"type": "text", "text": text}]
    db.add(AiMessage(conversation_id=conv.id, role="user", content=content))
    db.flush()

    client = _client_factory(st.ai_api_key)
    system = SYSTEM.format(empresa=company.razao_social, cnpj=company.cnpj, usuario=user.name, perfil=role.value,
                           hoje=dt.date.today().strftime("%d/%m/%Y"))
    tools = tool_defs(c)
    model = st.ai_model or DEFAULT_MODEL
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            resp = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system, tools=tools,
                                          messages=_history(db, conv), cache_control={"type": "ephemeral"})
        except anthropic.AnthropicError as ex:
            db.commit()  # a pergunta fica registrada
            raise _api_error(ex) from None
        blocks = [_to_dict(b) for b in resp.content]
        usage = resp.usage.model_dump(exclude_none=True) if getattr(resp, "usage", None) is not None else None
        db.add(AiMessage(conversation_id=conv.id, role="assistant", content=blocks,
                         usage={**(usage or {}), "stop_reason": resp.stop_reason, "model": model}))
        db.flush()
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in blocks:
            if b.get("type") == "tool_use":
                out, is_err = run_tool(c, b["name"], b.get("input") or {}, b["id"])
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out, **({"is_error": True} if is_err else {})})
        db.add(AiMessage(conversation_id=conv.id, role="user", content=results))
        db.flush()
        if on_step:
            on_step()
    else:
        db.add(AiMessage(conversation_id=conv.id, role="assistant", content=[{"type": "text", "text":
               "Parei aqui porque a pergunta exigiu consultas demais de uma vez. Tente dividir em perguntas menores."}]))
    conv.updated_at = dt.datetime.now(dt.timezone.utc)
    audit(db, user, "assistente.mensagem", "ai_conversation", conv.id, company_id=company.id,
          after={"caracteres": len(text), "modelo": model})
    db.flush()
    return {"mensagens": messages_out(db, conv, after_id=first_new)}


def messages_out(db: Session, conv: AiConversation, after_id: int = 0) -> list[dict]:
    """Mensagens para a tela: texto do usuário, texto do assistente, consultas feitas e propostas."""
    actions = {a.payload.get("tool_use_id"): a for a in db.scalars(select(AiAction).where(AiAction.conversation_id == conv.id))}
    out = []
    for m in db.scalars(select(AiMessage).where(AiMessage.conversation_id == conv.id, AiMessage.id > after_id).order_by(AiMessage.id)):
        if m.role == "user":
            texts = [b["text"] for b in m.content if b.get("type") == "text" and not b["text"].startswith("[Sistema]")]
            if texts:
                out.append({"id": m.id, "papel": "usuario", "texto": "\n".join(texts), "criado_em": m.created_at})
            continue
        texto = "\n\n".join(b["text"] for b in m.content if b.get("type") == "text").strip()
        consultas = [TOOL_LABELS.get(b["name"], b["name"]) for b in m.content
                     if b.get("type") == "tool_use" and not TOOLS.get(b["name"], {}).get("proposal")]
        propostas = [action_out(actions[b["id"]]) for b in m.content if b.get("type") == "tool_use" and b["id"] in actions]
        if texto or consultas or propostas:
            out.append({"id": m.id, "papel": "assistente", "texto": texto, "consultas": consultas, "propostas": propostas,
                        "criado_em": m.created_at, "cortada": (m.usage or {}).get("stop_reason") == "max_tokens"})
    return out


TOOL_LABELS = {"dados_empresa": "dados da empresa", "plano_de_contas": "plano de contas", "balancete": "balancete", "dre": "DRE",
               "lancamentos": "lançamentos", "titulos": "contas a pagar/receber", "inadimplencia": "inadimplência",
               "fluxo_de_caixa": "fluxo de caixa", "buscar_pessoas": "clientes e fornecedores", "folha_totais": "totais da folha",
               "fator_r": "Fator R", "nfse_totais": "NFS-e", "esocial_situacao": "eSocial"}


def action_out(a: AiAction) -> dict:
    p = {k: v for k, v in a.payload.items() if k not in ("tool_use_id",)}
    return {"id": a.id, "tipo": a.kind, "resumo": a.summary, "dados": p, "situacao": a.status,
            "resultado": {k: v for k, v in (a.result or {}).items() if k != "avisado"} or None, "decidido_em": a.decided_at}


def confirm(db: Session, user: User, role, a: AiAction) -> dict:
    """Executa a proposta com as regras normais do sistema. Só o próprio usuário, e só se ainda tiver a permissão."""
    from app.services import finance, ledger
    from app.models import EntryOrigin

    perm = {"lancamento": "contabil.lancar", "titulo": "financeiro.lancar"}[a.kind]
    if not has_permission(role, perm):
        raise DomainError("Seu perfil nesta empresa não permite esta alteração.", status_code=403)
    p = a.payload
    if a.kind == "lancamento":
        e = ledger.create_entry(db, a.company_id, user, dt.date.fromisoformat(p["data"]), p["historico"],
                                [ledger.LineInput(account_id=x["account_id"], debit=Decimal(x["debito"]), credit=Decimal(x["credito"]))
                                 for x in p["partidas"]], origin=EntryOrigin.MANUAL, document=p.get("documento"))
        result = {"lancamento_id": e.id, "numero": e.number, "mensagem": f"lançamento nº {e.number} gravado"}
    else:
        emissao = dt.date.fromisoformat(p["emissao"])
        ts = finance.create_titles(db, a.company_id, user, finance.TitleInput(
            kind=TitleKind(p["tipo"]), party_id=p["pessoa_id"], description=p["descricao"], amount=Decimal(p["valor"]),
            issue_date=emissao, competence_date=emissao, due_date=dt.date.fromisoformat(p["vencimento"]),
            account_id=p["account_id"], document_number=p.get("documento")))
        result = {"titulo_ids": [t.id for t in ts], "mensagem": f"título nº {ts[0].id} gravado"}
    a.status, a.result, a.decided_at = "CONFIRMADA", result, dt.datetime.now(dt.timezone.utc)
    audit(db, user, "assistente.confirmar", "ai_action", a.id, company_id=a.company_id, after={"tipo": a.kind, **result})
    return action_out(a)
