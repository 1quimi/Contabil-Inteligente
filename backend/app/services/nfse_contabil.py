"""Contabilização das NFS-e importadas (ADN, arquivo XML ou emitidas pelo sistema).

Cada nota em que a empresa é prestadora ou tomadora gera, na competência da nota:
  - um título no financeiro pelo valor líquido (a receber do tomador ou a pagar ao prestador), para a baixa pelo extrato;
  - o lançamento de competência com as retenções separadas.

Nota prestada (receita):                         Nota tomada (despesa):
  D Clientes .................. valor líquido      D Despesa com serviços ...... valor do serviço
  D Tributos a recuperar ...... federais retidos   C Fornecedores .............. valor líquido
  D (-) ISS sobre serviços .... ISS retido         C Tributos retidos a recolher federais retidos
  D Descontos concedidos ...... descontos          C ISS a recolher ............ ISS retido
  C Receita de serviços ....... valor do serviço   C Descontos obtidos ......... descontos
ISS próprio (não retido) só para não optantes do Simples ou optantes com ISS fora do DAS:
  D (-) ISS sobre serviços / C ISS a recolher.

Cancelamento ou substituição da nota: o título é cancelado e o lançamento estornado; se o título já tem baixa, a nota fica
"atenção" até o usuário estornar a baixa. O recebimento/pagamento deve ser feito pela baixa do título (a partir do
extrato), não classificando o crédito do banco direto em receita, para a receita não entrar duas vezes.
"""
from __future__ import annotations

from datetime import date, timedelta, timezone
from decimal import Decimal

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    Company,
    EntryOrigin,
    NfseDocument,
    Party,
    PartyKind,
    Settlement,
    SettlementStatus,
    Title,
    TitleKind,
    TitleStatus,
    User,
)
from app.services import finance
from app.services import nfse
from app.services.common import DomainError, audit, money
from app.services.ledger import LineInput, create_entry, reverse_entry

ZERO = Decimal("0.00")
BRT = timezone(timedelta(hours=-3))

# função -> (rótulo, chave do sistema no plano padrão, código no plano padrão quando não há chave)
CONTAS = {
    "receita": ("Receita de prestação de serviços", "receita_servicos", None),
    "despesa": ("Despesa com serviços tomados", "despesa_servicos_terceiros", None),
    "deducao_iss": ("(-) ISS sobre serviços (dedução da receita)", None, "3.2.03"),
    "tributos_recuperar": ("Tributos retidos pelo tomador (a recuperar)", "tributos_recuperar", None),
    "iss_recolher": ("ISS a recolher", "iss_recolher", None),
    "retidos_recolher": ("Tributos federais retidos a recolher (IRRF, CSRF, INSS)", "tributos_recolher", None),
    "descontos_concedidos": ("Descontos concedidos", "descontos_concedidos", None),
    "descontos_obtidos": ("Descontos obtidos", "descontos_obtidos", None),
}
STATUS = {"PENDENTE": "Pendente", "LANCADA": "Lançada", "ERRO": "Não lançada", "ESTORNADA": "Estornada",
          "ATENCAO": "Cancelada com baixa", "NAO_SE_APLICA": "Sem lançamento", "IGNORADA": "Não lançar"}
PIS_RETIDO = {"1", "3", "4", "5", "9"}
COFINS_RETIDO = {"1", "3", "4", "6", "7"}


# ------------------------------------------------------------------ configuração

def _default_account(db: Session, company_id: int, key: str | None, code: str | None) -> Account | None:
    if key:
        a = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == key))
    else:
        a = db.scalar(select(Account).where(Account.company_id == company_id, Account.code == code))
    return a if a is not None and a.is_analytic and a.is_active else None


def settings(db: Session, company: Company) -> dict:
    s = nfse.sync_for(db, company)
    saved = (s.data or {}).get("contabil") or {}
    contas = {}
    for k, (_, key, code) in CONTAS.items():
        cid = (saved.get("contas") or {}).get(k)
        if cid is None:
            a = _default_account(db, company.id, key, code)
            cid = a.id if a else None
        contas[k] = cid
    return {"contas": contas, "prazo_receber": int(saved.get("prazo_receber", 30)),
            "prazo_pagar": int(saved.get("prazo_pagar", 30))}


def save_settings(db: Session, company: Company, user: User, contas: dict, prazo_receber: int, prazo_pagar: int) -> dict:
    for k, cid in contas.items():
        if k not in CONTAS:
            raise DomainError(f"Função de conta desconhecida: {k}.")
        if cid is not None:
            a = db.get(Account, cid)
            if a is None or a.company_id != company.id or not a.is_analytic or not a.is_active:
                raise DomainError(f"{CONTAS[k][0]}: escolha uma conta analítica e ativa.")
    s = nfse.sync_for(db, company)
    before = (s.data or {}).get("contabil")
    s.data = {**(s.data or {}), "contabil": {"contas": {k: contas.get(k) for k in CONTAS}, "prazo_receber": prazo_receber,
                                            "prazo_pagar": prazo_pagar}}
    audit(db, user, "nfse.contabil_configurar", "company", company.id, company_id=company.id, before=before,
          after=s.data["contabil"])
    return settings(db, company)


def _account(db: Session, company_id: int, cfg: dict, key: str) -> Account:
    cid = cfg["contas"].get(key)
    a = db.get(Account, cid) if cid else None
    if a is None or a.company_id != company_id or not a.is_analytic or not a.is_active:
        raise DomainError(f"Escolha a conta \"{CONTAS[key][0]}\" em Fiscal › NFS-e › Contas da contabilização.")
    return a


# ------------------------------------------------------------------ valores da nota

def _d(v) -> Decimal:
    return money(nfse._dec(v) or ZERO)


def amounts(xml: str) -> dict:
    """Valores para a contabilização: serviço, descontos, ISS (próprio ou retido), retenções federais e líquido."""
    doc = etree.fromstring(xml.encode("utf-8"), parser=nfse.PARSER)
    inf = nfse._ln(doc, "infNFSe") if etree.QName(doc).localname != "infNFSe" else doc
    dps = nfse._ln(inf, "infDPS")
    val = nfse._child(inf, "valores")
    serv = _d(nfse._txt(nfse._ln(dps, "vServPrest"), "vServ"))
    desc = _d(nfse._txt(dps, "vDescIncond")) + _d(nfse._txt(dps, "vDescCond"))
    iss = _d(nfse._txt(val, "vISSQN"))
    tp_ret = nfse._txt(nfse._ln(dps, "tribMun"), "tpRetISSQN") or "1"
    iss_ret = iss if tp_ret in ("2", "3") else ZERO
    fed: dict[str, Decimal] = {}
    for tag, nome in (("vRetIRRF", "IRRF"), ("vRetCP", "INSS"), ("vRetCSLL", "CSLL")):
        v = _d(nfse._txt(dps, tag))
        if v > 0:
            fed[nome] = v
    pc = nfse._ln(dps, "piscofins")
    tp_pc = nfse._txt(pc, "tpRetPisCofins")
    if tp_pc in PIS_RETIDO and _d(nfse._txt(pc, "vPis")) > 0:
        fed["PIS"] = _d(nfse._txt(pc, "vPis"))
    if tp_pc in COFINS_RETIDO and _d(nfse._txt(pc, "vCofins")) > 0:
        fed["COFINS"] = _d(nfse._txt(pc, "vCofins"))
    total_ret = nfse._txt(val, "vTotalRet")
    if total_ret is not None:
        extra = _d(total_ret) - iss_ret - sum(fed.values(), ZERO)
        if extra > Decimal("0.01"):
            fed["Outras retenções"] = extra
    liq_txt = nfse._txt(val, "vLiq")
    liq = _d(liq_txt) if liq_txt is not None else serv - desc - iss_ret - sum(fed.values(), ZERO)
    reg = nfse._ln(nfse._ln(dps, "prest"), "regTrib")
    return {"servico": serv, "descontos": desc, "iss": iss, "iss_retido": iss_ret, "federais": fed, "liquido": liq,
            "op_simp_nac": nfse._txt(reg, "opSimpNac"), "reg_ap_trib_sn": nfse._txt(reg, "regApTribSN")}


# ------------------------------------------------------------------ cliente/fornecedor

def _party(db: Session, company_id: int, doc: str | None, name: str | None, kind: PartyKind) -> Party | None:
    if not doc and not name:
        return None
    if doc:
        p = db.scalar(select(Party).where(Party.company_id == company_id, Party.document == doc))
    else:
        p = db.scalar(select(Party).where(Party.company_id == company_id, Party.document.is_(None), Party.name == name[:200]))
    if p is None:
        p = Party(company_id=company_id, kind=kind, name=(name or f"Documento {doc}")[:200], document=doc, is_active=True,
                  notes="Cadastrado pela importação de NFS-e.")
        db.add(p)
        db.flush()
    elif p.kind not in (kind, PartyKind.AMBOS):
        p.kind = PartyKind.AMBOS
    return p


# ------------------------------------------------------------------ lançamento

def _post(db: Session, company: Company, user: User | None, d: NfseDocument, cfg: dict) -> None:
    a = amounts(d.xml)
    emitida = d.direcao == "EMITIDA"
    fed_total = sum(a["federais"].values(), ZERO)
    outros = a["servico"] - a["liquido"] - a["iss_retido"] - fed_total
    if outros < Decimal("-0.01"):
        raise DomainError("Os valores da nota não fecham (líquido maior que o serviço menos as retenções). Lance manualmente.")
    outros = max(outros, ZERO)
    num = f"NFS-e nº {d.numero or d.chave[-15:]}"
    if emitida:
        party = _party(db, company.id, d.tomador_doc, d.tomador_nome, PartyKind.CLIENTE)
        quem = d.tomador_nome or d.tomador_doc or "tomador não identificado"
    else:
        party = _party(db, company.id, d.emitente_doc, d.emitente_nome, PartyKind.FORNECEDOR)
        quem = d.emitente_nome or d.emitente_doc or "prestador não identificado"
    op = None
    if party and party.default_account_id:
        op = db.get(Account, party.default_account_id)
        if op is None or not op.is_analytic or not op.is_active:
            op = None
    op = op or _account(db, company.id, cfg, "receita" if emitida else "despesa")
    kind = TitleKind.RECEBER if emitida else TitleKind.PAGAR
    ctrl = finance.control_account(db, company.id, kind)
    lines: list[LineInput] = []
    if emitida:
        if a["liquido"] > 0:
            lines.append(LineInput(account_id=ctrl.id, debit=a["liquido"], history=f"A receber de {quem}"[:300]))
        if fed_total > 0:
            rec = _account(db, company.id, cfg, "tributos_recuperar")
            for nome, v in a["federais"].items():
                lines.append(LineInput(account_id=rec.id, debit=v, history=f"{nome} retido pelo tomador"))
        if a["iss_retido"] > 0:
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "deducao_iss").id, debit=a["iss_retido"],
                                   history="ISS retido pelo tomador"))
        if outros > 0:
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "descontos_concedidos").id, debit=outros,
                                   history="Descontos na nota"))
        lines.append(LineInput(account_id=op.id, credit=a["servico"], history=f"Serviço prestado a {quem}"[:300]))
        proprio = a["iss_retido"] == 0 and a["iss"] > 0 and (a["op_simp_nac"] == "1" or a["reg_ap_trib_sn"] in ("2", "3"))
        if proprio:
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "deducao_iss").id, debit=a["iss"],
                                   history="ISS próprio sobre o serviço"))
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "iss_recolher").id, credit=a["iss"],
                                   history="ISS próprio a recolher"))
    else:
        lines.append(LineInput(account_id=op.id, debit=a["servico"], history=f"Serviço tomado de {quem}"[:300]))
        if a["liquido"] > 0:
            lines.append(LineInput(account_id=ctrl.id, credit=a["liquido"], history=f"A pagar a {quem}"[:300]))
        if fed_total > 0:
            ret = _account(db, company.id, cfg, "retidos_recolher")
            for nome, v in a["federais"].items():
                lines.append(LineInput(account_id=ret.id, credit=v, history=f"{nome} retido de {quem}"[:300]))
        if a["iss_retido"] > 0:
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "iss_recolher").id, credit=a["iss_retido"],
                                   history=f"ISS retido de {quem}"[:300]))
        if outros > 0:
            lines.append(LineInput(account_id=_account(db, company.id, cfg, "descontos_obtidos").id, credit=outros,
                                   history="Descontos na nota"))
    hist = f"{num} - {'serviço prestado a' if emitida else 'serviço tomado de'} {quem}"[:300]
    comp = d.competencia or (d.emissao.astimezone(BRT).date() if d.emissao else date.today())
    entry = create_entry(db, company.id, user, comp, hist, lines, origin=EntryOrigin.FISCAL, document=num[:60])
    d.entry_id = entry.id
    title = None
    if a["liquido"] > 0 and party is not None:
        issue = d.emissao.astimezone(BRT).date() if d.emissao else comp
        prazo = cfg["prazo_receber"] if emitida else cfg["prazo_pagar"]
        title = Title(company_id=company.id, kind=kind, party_id=party.id, description=hist[:300], document_number=num[:60],
                      issue_date=issue, competence_date=comp, due_date=issue + timedelta(days=prazo), amount=a["liquido"],
                      paid_principal=ZERO, account_id=op.id, installment=1, installments=1, status=TitleStatus.ABERTO,
                      accrual_entry_id=entry.id, created_by=user.id if user else None)
        db.add(title)
        db.flush()
        d.title_id = title.id
    d.contab_status = "LANCADA"
    d.contab_message = None if title or a["liquido"] <= 0 else \
        "Sem tomador/prestador identificado: o valor ficou na conta de controle sem título no financeiro."


def post(db: Session, company: Company, user: User | None, d: NfseDocument) -> str:
    """Contabiliza uma nota (se couber). Erros ficam registrados na nota, sem desfazer a importação."""
    if d.entry_id and d.contab_status in ("LANCADA", "ATENCAO"):
        return d.contab_status
    if d.direcao == "TERCEIRO" or d.situacao != "NORMAL" or not d.valor_servicos:
        d.contab_status, d.contab_message = "NAO_SE_APLICA", None
        return d.contab_status
    cfg = settings(db, company)
    sp = db.begin_nested()
    try:
        _post(db, company, user, d, cfg)
        sp.commit()
    except (DomainError, etree.XMLSyntaxError) as ex:
        sp.rollback()
        d.entry_id = d.title_id = None
        d.contab_status = "ERRO"
        d.contab_message = (ex.message if isinstance(ex, DomainError) else f"XML ilegível: {ex}")[:500]
    return d.contab_status


def _reimportable(d: NfseDocument) -> bool:
    """Sem lançamento ativo: pendente, não lançada, marcada para não lançar, sem lançamento ou estornada (se ainda válida)."""
    return d.contab_status in ("PENDENTE", "ERRO", "IGNORADA", "NAO_SE_APLICA") or \
        (d.contab_status == "ESTORNADA" and d.situacao == "NORMAL")


def _reread(db: Session, company: Company, d: NfseDocument) -> None:
    sp = db.begin_nested()
    try:
        nfse.refresh(company, d)
        sp.commit()
    except (DomainError, etree.XMLSyntaxError):
        sp.rollback()  # XML ilegível: a nota fica com os dados que já tinha e o erro aparece ao lançar


def reimport(db: Session, company: Company, user: User, d: NfseDocument) -> str:
    """Relê o XML guardado e contabiliza a nota como se tivesse acabado de ser importada."""
    if not _reimportable(d):
        raise DomainError("Esta nota já está lançada. Para lançar de novo, estorne o lançamento em Lançamentos.", status_code=409)
    antes = d.contab_status
    _reread(db, company, d)
    d.contab_status, d.contab_message = "PENDENTE", None
    st = post(db, company, user, d)
    audit(db, user, "nfse.reimportar", "nfse", d.id, company_id=company.id,
          before={"contabilizacao": antes}, after={"contabilizacao": st, "mensagem": d.contab_message})
    return st


def post_pending(db: Session, company: Company, user: User, start: date | None, end: date | None,
                 ids: list[int] | None = None, include_reversed: bool = False) -> dict:
    """Reimporta (relê o XML guardado) e lança as notas pendentes ou não lançadas do período. Com include_reversed,
    também as notas válidas cujo lançamento foi estornado (por exemplo, depois de "Excluir todos os lançamentos")."""
    cond = NfseDocument.contab_status.in_(("PENDENTE", "ERRO"))
    if include_reversed:
        cond = cond | ((NfseDocument.contab_status == "ESTORNADA") & (NfseDocument.situacao == "NORMAL"))
    stmt = select(NfseDocument).where(NfseDocument.company_id == company.id, cond)
    if start:
        stmt = stmt.where(NfseDocument.competencia >= start)
    if end:
        stmt = stmt.where(NfseDocument.competencia <= end)
    if ids:
        stmt = stmt.where(NfseDocument.id.in_(ids))
    res = {"lancadas": 0, "erros": 0, "sem_lancamento": 0, "mensagens": []}
    for d in db.scalars(stmt.order_by(NfseDocument.competencia, NfseDocument.id).limit(2000)).all():
        _reread(db, company, d)
        st = post(db, company, user, d)
        if st == "LANCADA":
            res["lancadas"] += 1
        elif st == "ERRO":
            res["erros"] += 1
            if len(res["mensagens"]) < 20:
                res["mensagens"].append(f"Nota {d.numero or d.chave}: {d.contab_message}")
        else:
            res["sem_lancamento"] += 1
    audit(db, user, "nfse.contabilizar", "company", company.id, company_id=company.id,
          after={k: v for k, v in res.items() if k != "mensagens"})
    return res


def ignore(db: Session, company: Company, user: User, d: NfseDocument, reason: str) -> None:
    if d.contab_status not in ("PENDENTE", "ERRO"):
        raise DomainError("Só notas pendentes ou não lançadas podem ser marcadas para não lançar.", status_code=409)
    if not reason or len(reason.strip()) < 5:
        raise DomainError("Informe o motivo (por exemplo: receita já lançada pelo extrato).")
    d.contab_status, d.contab_message = "IGNORADA", reason.strip()[:500]
    audit(db, user, "nfse.contabil_ignorar", "nfse", d.id, company_id=company.id, after={"motivo": reason.strip()})


def on_cancel(db: Session, company: Company, user: User | None, d: NfseDocument) -> None:
    """A nota foi cancelada ou substituída: cancela o título e estorna o lançamento."""
    if d.contab_status in ("PENDENTE", "ERRO"):
        d.contab_status, d.contab_message = "NAO_SE_APLICA", None
        return
    if d.contab_status != "LANCADA" or not d.entry_id:
        return
    motivo = f"NFS-e {'substituída' if d.situacao == 'SUBSTITUIDA' else 'cancelada'} no Ambiente Nacional"
    t = db.get(Title, d.title_id) if d.title_id else None
    if t is not None and t.status != TitleStatus.CANCELADO:
        baixas = db.scalar(select(func.count()).select_from(Settlement).where(
            Settlement.title_id == t.id, Settlement.status == SettlementStatus.ATIVA))
        if baixas:
            d.contab_status = "ATENCAO"
            d.contab_message = f"{motivo}, mas o título já tem baixa. Estorne a baixa e cancele o título no financeiro."
            return
        sp = db.begin_nested()
        try:
            finance.cancel_title(db, company.id, user, t.id, motivo)
            sp.commit()
        except DomainError as ex:
            sp.rollback()
            d.contab_status, d.contab_message = "ATENCAO", f"{motivo}; não foi possível estornar: {ex.message}"[:500]
            return
    elif t is None:
        sp = db.begin_nested()
        try:
            reverse_entry(db, company.id, d.entry_id, user, motivo)
            sp.commit()
        except DomainError as ex:
            sp.rollback()
            d.contab_status, d.contab_message = "ATENCAO", f"{motivo}; não foi possível estornar: {ex.message}"[:500]
            return
    d.contab_status, d.contab_message = "ESTORNADA", motivo


def on_entry_reversed(db: Session, entry_id: int) -> None:
    """O lançamento de uma nota foi estornado diretamente em Lançamentos."""
    for d in db.scalars(select(NfseDocument).where(NfseDocument.entry_id == entry_id, NfseDocument.contab_status == "LANCADA")):
        d.contab_status, d.contab_message = "ESTORNADA", "Lançamento estornado manualmente."


# ------------------------------------------------------------------ configurar o emissor a partir de uma nota

def emitter_settings_from_xml(db: Session, company: Company, xml: str) -> dict:
    """Lê uma NFS-e emitida pela empresa e devolve os dados para preencher a configuração da emissão (não grava)."""
    try:
        doc = etree.fromstring(xml.encode("utf-8"), parser=nfse.PARSER)
    except etree.XMLSyntaxError as ex:
        raise DomainError(f"XML inválido: {ex}") from None
    inf = nfse._ln(doc, "infNFSe") if etree.QName(doc).localname != "infNFSe" else doc
    dps = nfse._ln(inf, "infDPS") if inf is not None else nfse._ln(doc, "infDPS")
    if dps is None:
        raise DomainError("O arquivo não é uma NFS-e (nem uma DPS) do padrão nacional.")
    prest = nfse._ln(dps, "prest")
    if nfse._doc(prest) != company.cnpj:
        raise DomainError("Esta nota não foi emitida pela empresa selecionada: use uma NFS-e em que ela é a prestadora.")
    reg = nfse._ln(prest, "regTrib")
    cs = nfse._ln(dps, "cServ")
    tm = nfse._ln(dps, "tribMun")
    tot = nfse._ln(dps, "totTrib")
    serie = (nfse._txt(dps, "serie") or "").lstrip("0") or None
    n_dps = nfse._txt(dps, "nDPS")
    aliq = nfse._txt(tm, "pAliq")
    out = {
        "op_simp_nac": nfse._txt(reg, "opSimpNac"), "reg_ap_trib_sn": nfse._txt(reg, "regApTribSN"),
        "reg_esp_trib": nfse._txt(reg, "regEspTrib"), "c_trib_nac": nfse._txt(cs, "cTribNac"),
        "c_trib_mun": nfse._txt(cs, "cTribMun"), "c_nbs": nfse._txt(cs, "cNBS"), "descricao": nfse._txt(cs, "xDescServ"),
        "aliquota": str(nfse._dec(aliq)) if aliq else None,
        "p_tot_trib_sn": nfse._txt(tot, "pTotTribSN"),
        "serie": serie, "ultimo_numero": int(n_dps) if n_dps and n_dps.isdigit() else None,
        "ambiente": int(nfse._txt(dps, "tpAmb") or 0) or None,
        "municipio": nfse._txt(dps, "cLocEmi"), "inscricao_municipal": nfse._txt(prest, "IM"),
        "numero_nfse": nfse._txt(inf, "nNFSe") if inf is not None else None,
        "emissao": nfse._txt(dps, "dhEmi"),
    }
    # maior número de DPS da mesma série entre as notas emitidas já importadas
    maior = out["ultimo_numero"] or 0
    if serie:
        rows = db.scalars(select(NfseDocument.xml).where(NfseDocument.company_id == company.id,
                                                         NfseDocument.direcao == "EMITIDA")
                          .order_by(NfseDocument.emissao.desc().nullslast()).limit(500))
        for x in rows:
            try:
                dd = nfse._ln(etree.fromstring(x.encode("utf-8"), parser=nfse.PARSER), "infDPS")
            except etree.XMLSyntaxError:
                continue
            if ((nfse._txt(dd, "serie") or "").lstrip("0") or None) == serie:
                n = nfse._txt(dd, "nDPS")
                if n and n.isdigit():
                    maior = max(maior, int(n))
    out["proximo_numero"] = maior + 1 if maior else None
    avisos = []
    if out["municipio"] and company.codigo_municipio_ibge and out["municipio"] != company.codigo_municipio_ibge:
        avisos.append(f"O município da nota ({out['municipio']}) é diferente do cadastrado na empresa "
                      f"({company.codigo_municipio_ibge}).")
    if out["municipio"] and not company.codigo_municipio_ibge:
        avisos.append(f"Cadastre o código IBGE {out['municipio']} no cadastro da empresa.")
    out["avisos"] = avisos
    return out


def latest_emitted_xml(db: Session, company: Company) -> str:
    x = db.scalar(select(NfseDocument.xml).where(NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA")
                  .order_by(NfseDocument.emissao.desc().nullslast(), NfseDocument.id.desc()).limit(1))
    if x is None:
        raise DomainError("Nenhuma NFS-e emitida pela empresa foi importada ainda. Envie o XML de uma nota.", status_code=404)
    return x
