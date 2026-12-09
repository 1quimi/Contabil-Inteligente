"""Emissão de NFS-e pelo Sistema Nacional (API da SEFIN Nacional), com o certificado A1 da empresa.

Fluxo (manual "APIs - Emissão de NFS-e", gov.br/nfse):
  POST {base}/nfse  {"dpsXmlGZipB64": DPS assinada, em gzip + base64}  ->  201 com chaveAcesso e nfseXmlGZipB64,
       ou 4xx com a lista de erros. TLS mútuo com o e-CNPJ do prestador.
  GET  {base}/dps/{idDps}            ->  chave de acesso da NFS-e gerada a partir da DPS (para confirmar um envio sem resposta)
  GET  {base}/nfse/{chaveAcesso}     ->  NFS-e (nfseXmlGZipB64)
  POST {base}/nfse/{chave}/eventos   {"pedidoRegistroEventoXmlGZipB64": ...}  ->  cancelamento (evento 101101)

A DPS segue o leiaute nacional (XSD v1.01, versão de 24/11/2026: finNFSe e indDest no infDPS) e é validada antes da assinatura e depois dela.
Nada é simulado: sem certificado válido, município conveniado e resposta da SEFIN, a nota não existe. A nota autorizada
é guardada junto das NFS-e baixadas do ADN e entra no faturamento do Fator R.
"""
from __future__ import annotations

import base64
import gzip
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Certificate, Company, NfseDocument, NfseEmission, NfseEmitConfig, TaxRegime, User
from app.services import certificates as certs
from app.services import nfse as dist
from app.services.common import DomainError, audit, only_digits, valid_cnpj, valid_cpf

BASES = {1: "https://sefin.nfse.gov.br/SefinNacional", 2: "https://sefin.producaorestrita.nfse.gov.br/SefinNacional"}
AMBIENTES = {1: "Produção", 2: "Produção restrita (testes)"}
NS = "http://www.sped.fazenda.gov.br/nfse"
XSD_DIR = Path(__file__).resolve().parent.parent / "fiscal_xsd"
VER_APLIC = "ContabilInteligente1"
MOTIVOS_CANCELAMENTO = {"1": "Erro na emissão", "2": "Serviço não prestado", "9": "Outros"}
OP_SIMP_NAC = {"1": "Não optante", "2": "MEI", "3": "Optante ME/EPP"}
REG_ESP_TRIB = {"0": "Nenhum", "1": "Ato cooperado (cooperativa)", "2": "Estimativa", "3": "Microempresa municipal",
                "4": "Notário ou registrador", "5": "Profissional autônomo", "6": "Sociedade de profissionais", "9": "Outros"}
REG_AP_TRIB_SN = {"1": "Tributos federais e municipal pelo Simples Nacional",
                  "2": "Federais pelo Simples Nacional e ISSQN fora dele (sublimite)",
                  "3": "Federais e municipal fora do Simples Nacional (limite excedido)"}

TRIB_ISSQN = {"1": "Operação tributável", "2": "Imunidade", "4": "Não incidência"}  # 3 (exportação) não é emitida aqui
TP_IMUNIDADE = {"0": "Imunidade (tipo não informado)", "1": "Patrimônio, renda ou serviços entre entes (CF art. 150, VI, a)",
                "2": "Templos de qualquer culto (VI, b)",
                "3": "Partidos, sindicatos de trabalhadores, educação e assistência social sem fins lucrativos (VI, c)",
                "4": "Livros, jornais e periódicos (VI, d)", "5": "Fonogramas e videofonogramas musicais (VI, e)"}
TP_RET_ISSQN = {"1": "Não retido", "2": "Retido pelo tomador", "3": "Retido pelo intermediário"}
CST_PIS_COFINS = {"00": "Nenhum", "01": "Tributável com alíquota básica", "02": "Tributável com alíquota diferenciada",
                  "03": "Tributável por unidade de medida", "04": "Monofásica - revenda a alíquota zero",
                  "05": "Substituição tributária", "06": "Alíquota zero", "07": "Isenta", "08": "Sem incidência",
                  "09": "Com suspensão", "49": "Outras operações de saída", "99": "Outras operações"}
TP_RET_PIS_COFINS = {"0": "PIS/COFINS/CSLL não retidos", "1": "PIS/COFINS retidos", "2": "PIS/COFINS não retidos",
                     "3": "PIS/COFINS/CSLL retidos", "4": "PIS/COFINS retidos, CSLL não retida",
                     "5": "PIS retido, COFINS/CSLL não retidos", "6": "COFINS retida, PIS/CSLL não retidos",
                     "7": "PIS não retido, COFINS/CSLL retidos", "8": "PIS/COFINS não retidos, CSLL retida",
                     "9": "COFINS não retida, PIS/CSLL retidos"}

# ------------------------------------------------------------------ configuração

def config_for(db: Session, company: Company) -> NfseEmitConfig:
    c = db.get(NfseEmitConfig, company.id)
    if c is None:
        op = {TaxRegime.SIMPLES_NACIONAL: "3", TaxRegime.MEI: "2"}.get(company.regime_tributario, "1")
        c = NfseEmitConfig(company_id=company.id, environment=2, versao="1.01", serie="1", next_number=1, op_simp_nac=op,
                           reg_ap_trib_sn="1" if op == "3" else None, reg_esp_trib="0", data={})
        db.add(c)
        db.flush()
    return c


def certificate(db: Session, company: Company, cfg: NfseEmitConfig) -> Certificate | None:
    cid = cfg.certificate_id or dist.sync_for(db, company).certificate_id
    if not cid:
        from app.services import esocial as es
        cid = es.config_for(db, company).certificate_id
    from app.services import certificates as certs
    cert = db.get(Certificate, cid) if cid else None
    return cert if certs.usable_by(cert, company) else certs.own_certificate(db, company)


def problems(db: Session, company: Company, cfg: NfseEmitConfig) -> list[str]:
    p = []
    if not company.codigo_municipio_ibge:
        p.append("Código IBGE do município da empresa não cadastrado (cadastro da empresa).")
    if not cfg.op_simp_nac:
        p.append("Situação perante o Simples Nacional não informada.")
    if not cfg.c_trib_nac:
        p.append("Código de tributação nacional do serviço (cTribNac) não informado.")
    cert = certificate(db, company, cfg)
    if cert is None:
        p.append("Nenhum certificado digital escolhido.")
    else:
        if not certs.validity(cert)["valido"]:
            p.append("O certificado escolhido está fora da validade.")
        if cert.holder_doc and (len(cert.holder_doc) != 14 or cert.holder_doc[:8] != company.cnpj[:8]):
            p.append("A NFS-e é emitida com o e-CNPJ da própria empresa (mesma raiz de CNPJ); o certificado escolhido é de "
                     f"{cert.holder_name}.")
    return p


# ------------------------------------------------------------------ XML

def _clean(text: str | None, limit: int) -> str | None:
    """O leiaute aceita só caracteres imprimíveis do Latin-1, sem quebras de linha."""
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text)).strip()
    t = "".join(ch for ch in t if 0x20 <= ord(ch) <= 0xFF)
    return t[:limit] or None


def _dh(when: datetime) -> str:
    """Data e hora com fuso em horas cheias (AAAA-MM-DDThh:mm:ss-03:00)."""
    when = when.astimezone().replace(microsecond=0)
    off = when.utcoffset() or timedelta(0)
    hours = int(off.total_seconds() // 3600)
    return when.strftime("%Y-%m-%dT%H:%M:%S") + f"{'-' if hours < 0 else '+'}{abs(hours):02d}:00"


def dps_id(c_loc: str, cnpj: str, serie: str, numero: int) -> str:
    """DPS + município emissor (7) + tipo de inscrição (2 = CNPJ) + CNPJ (14) + série (5) + número (15)."""
    return f"DPS{c_loc}2{cnpj}{int(serie):05d}{numero:015d}"


def _sub(parent, tag, text=None):
    el = etree.SubElement(parent, f"{{{NS}}}{tag}")
    if text is not None:
        el.text = str(text)
    return el


def _money(v: Decimal) -> str:
    return f"{Decimal(v).quantize(Decimal('0.01'))}"


def _d(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal("0")


def totals(d: dict) -> dict:
    """Totalizadores da tela: descontos, retenções (ISS retido + federais) e valor líquido."""
    valor = _d(d.get("valor"))
    desc = _d(d.get("desconto_incondicionado")) + _d(d.get("desconto_condicionado"))
    pc = d.get("pis_cofins") or {}
    tp = pc.get("tp_ret") or ""
    fed = _d(d.get("ret_irrf")) + _d(d.get("ret_csll")) + _d(d.get("ret_cp"))
    if tp in ("1", "3", "4", "5", "9"):
        fed += _d(pc.get("v_pis"))
    if tp in ("1", "3", "4", "6", "7"):
        fed += _d(pc.get("v_cofins"))
    iss = Decimal("0")
    if d.get("tp_ret_issqn") in ("2", "3") and d.get("aliquota") not in (None, "") and (d.get("trib_issqn") or "1") == "1":
        iss = ((valor - _d(d.get("desconto_incondicionado"))) * _d(d.get("aliquota")) / 100).quantize(Decimal("0.01"))
    ret = fed + iss
    return {"valor": valor, "descontos": desc, "retencoes_federais": fed, "iss_retido_estimado": iss, "retencoes": ret,
            "liquido": valor - desc - ret}


# Leiautes da DPS (XSD v1.01). O de 24/11/2026 vale na produção restrita desde 24/11/2026 e na produção a partir de
# 07/12/2026; antes disso a produção aceita só o de 09/02/2026 (finNFSe e indDest dentro do IBSCBS).
LEIAUTE_NOVO, LEIAUTE_ANTIGO = "20261124", "20260209"
PRODUCAO_LEIAUTE_NOVO = date(2026, 12, 7)
BRT = timezone(timedelta(hours=-3))


def layout_for(environment: int, now: datetime) -> str:
    if environment == 2 or now.astimezone(BRT).date() >= PRODUCAO_LEIAUTE_NOVO:
        return LEIAUTE_NOVO
    return LEIAUTE_ANTIGO


def iss_pelo_simples_sem_retencao(cfg, tp_ret_issqn: str | None) -> bool:
    """ME/EPP com o ISS apurado no Simples Nacional e sem retenção: a SEFIN não aceita alíquota na DPS (E0625),
    porque usa a da faixa do Simples."""
    return cfg.op_simp_nac == "3" and (cfg.reg_ap_trib_sn or "1") == "1" and (tp_ret_issqn or "1") == "1"


def build_dps(company: Company, cfg: NfseEmitConfig, numero: int, d: dict, now: datetime,
              layout: str | None = None) -> tuple[str, bytes]:
    novo = (layout or layout_for(cfg.environment, now)) == LEIAUTE_NOVO
    ident = dps_id(company.codigo_municipio_ibge, company.cnpj, cfg.serie, numero)
    root = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao=cfg.versao)
    inf = _sub(root, "infDPS")
    inf.set("Id", ident)
    _sub(inf, "tpAmb", cfg.environment)
    _sub(inf, "dhEmi", _dh(now - timedelta(minutes=1)))  # margem para relógios adiantados
    _sub(inf, "verAplic", VER_APLIC)
    _sub(inf, "serie", str(int(cfg.serie)))
    _sub(inf, "nDPS", numero)
    _sub(inf, "dCompet", d["competencia"].isoformat())
    _sub(inf, "tpEmit", 1)
    if novo:
        _sub(inf, "finNFSe", 0)  # NFS-e regular
    _sub(inf, "cLocEmi", company.codigo_municipio_ibge)
    prest = _sub(inf, "prest")
    _sub(prest, "CNPJ", company.cnpj)
    if company.inscricao_municipal:
        _sub(prest, "IM", _clean(only_digits(company.inscricao_municipal) or company.inscricao_municipal, 15))
    reg = _sub(prest, "regTrib")
    _sub(reg, "opSimpNac", cfg.op_simp_nac)
    if cfg.op_simp_nac == "3" and cfg.reg_ap_trib_sn:
        _sub(reg, "regApTribSN", cfg.reg_ap_trib_sn)
    _sub(reg, "regEspTrib", cfg.reg_esp_trib or "0")
    t = d.get("tomador")
    if t:
        toma = _sub(inf, "toma")
        _sub(toma, "CNPJ" if len(t["documento"]) == 14 else "CPF", t["documento"])
        if t.get("inscricao_municipal"):
            _sub(toma, "IM", _clean(t["inscricao_municipal"], 15))
        _sub(toma, "xNome", _clean(t["nome"], 300))
        e = t.get("endereco")
        if e:
            end = _sub(toma, "end")
            nac = _sub(end, "endNac")
            _sub(nac, "cMun", e["cod_municipio"])
            _sub(nac, "CEP", e["cep"])
            _sub(end, "xLgr", _clean(e["logradouro"], 255))
            _sub(end, "nro", _clean(e.get("numero") or "S/N", 60))
            if e.get("complemento"):
                _sub(end, "xCpl", _clean(e["complemento"], 156))
            _sub(end, "xBairro", _clean(e.get("bairro") or "Não informado", 60))
        if t.get("telefone"):
            _sub(toma, "fone", only_digits(t["telefone"])[:20])
        if t.get("email"):
            _sub(toma, "email", _clean(t["email"], 80))
    ib = d.get("ibscbs") or {}
    if novo:
        _sub(inf, "indDest", ib.get("ind_dest") or "0")  # 0: o destinatário é o próprio tomador
    serv = _sub(inf, "serv")
    _sub(_sub(serv, "locPrest"), "cLocPrestacao", d["local_prestacao"])
    cs = _sub(serv, "cServ")
    _sub(cs, "cTribNac", d["c_trib_nac"])
    if d.get("c_trib_mun"):
        _sub(cs, "cTribMun", d["c_trib_mun"])
    if novo and d.get("c_nbs"):
        _sub(cs, "cNBS", d["c_nbs"])
    _sub(cs, "xDescServ", _clean(d["descricao"], 2000))
    if not novo and d.get("c_nbs"):
        _sub(cs, "cNBS", d["c_nbs"])
    if d.get("informacoes_complementares"):
        _sub(_sub(serv, "infoCompl"), "xInfComp", _clean(d["informacoes_complementares"], 2000))
    val = _sub(inf, "valores")
    _sub(_sub(val, "vServPrest"), "vServ", _money(d["valor"]))
    di, dc = _d(d.get("desconto_incondicionado")), _d(d.get("desconto_condicionado"))
    if di > 0 or dc > 0:
        dg = _sub(val, "vDescCondIncond")
        if di > 0:
            _sub(dg, "vDescIncond", _money(di))
        if dc > 0:
            _sub(dg, "vDescCond", _money(dc))
    trib = _sub(val, "trib")
    tm = _sub(trib, "tribMun")
    trib_issqn = d.get("trib_issqn") or "1"
    _sub(tm, "tribISSQN", trib_issqn)
    if trib_issqn == "2":
        _sub(tm, "tpImunidade", d.get("tp_imunidade") or "0")
    tp_ret = d.get("tp_ret_issqn") or ("2" if d.get("iss_retido") else "1")
    _sub(tm, "tpRetISSQN", tp_ret if trib_issqn == "1" else "1")
    if trib_issqn == "1" and d.get("aliquota") not in (None, "") and not iss_pelo_simples_sem_retencao(cfg, tp_ret):
        _sub(tm, "pAliq", _money(d["aliquota"]))
    pc = d.get("pis_cofins") or {}
    fed = [(k, _d(d.get(k))) for k in ("ret_cp", "ret_irrf", "ret_csll")]
    if pc.get("cst") or any(v > 0 for _, v in fed):
        tf = _sub(trib, "tribFed")
        if pc.get("cst"):
            g = _sub(tf, "piscofins")
            _sub(g, "CST", pc["cst"])
            for key, tag in (("base", "vBCPisCofins"), ("aliq_pis", "pAliqPis"), ("aliq_cofins", "pAliqCofins"),
                             ("v_pis", "vPis"), ("v_cofins", "vCofins")):
                if pc.get(key) not in (None, ""):
                    _sub(g, tag, _money(pc[key]))
            if pc.get("tp_ret") not in (None, ""):
                _sub(g, "tpRetPisCofins", pc["tp_ret"])
        for key, tag in (("ret_cp", "vRetCP"), ("ret_irrf", "vRetIRRF"), ("ret_csll", "vRetCSLL")):
            if _d(d.get(key)) > 0:
                _sub(tf, tag, _money(d[key]))
    tot = _sub(trib, "totTrib")
    ta = d.get("tributos_aproximados") or {}
    tipo = ta.get("tipo") or ("SIMPLES" if cfg.op_simp_nac == "3" and (cfg.data or {}).get("p_tot_trib_sn") else "NAO")
    if tipo == "PERCENTUAL":
        g = _sub(tot, "pTotTrib")
        for k, tag in (("fed", "pTotTribFed"), ("est", "pTotTribEst"), ("mun", "pTotTribMun")):
            _sub(g, tag, _money(_d(ta.get(k))))
    elif tipo == "VALOR":
        g = _sub(tot, "vTotTrib")
        for k, tag in (("fed", "vTotTribFed"), ("est", "vTotTribEst"), ("mun", "vTotTribMun")):
            _sub(g, tag, _money(_d(ta.get(k))))
    elif tipo == "SIMPLES":
        _sub(tot, "pTotTribSN", _money(_d(ta.get("sn")) if ta.get("sn") not in (None, "") else _d((cfg.data or {}).get("p_tot_trib_sn"))))
    else:
        _sub(tot, "indTotTrib", 0)  # não informa estimativa de tributos (Decreto 8.264/2014)
    if novo and ib.get("cst") and ib.get("c_class_trib"):
        g = _sub(inf, "IBSCBS")
        if ib.get("ind_final") not in (None, ""):
            _sub(g, "indFinal", ib["ind_final"])
        if ib.get("c_ind_op"):
            _sub(g, "cIndOp", ib["c_ind_op"])
        tr = _sub(_sub(g, "valores"), "trib")
        _sub(tr, "CST", ib["cst"])
        _sub(tr, "cClassTrib", ib["c_class_trib"])
    elif not novo and ib.get("c_ind_op") and ib.get("cst") and ib.get("c_class_trib"):
        g = _sub(inf, "IBSCBS")
        _sub(g, "finNFSe", 0)
        if ib.get("ind_final") not in (None, ""):
            _sub(g, "indFinal", ib["ind_final"])
        _sub(g, "cIndOp", ib["c_ind_op"])
        _sub(g, "indDest", ib.get("ind_dest") or "0")
        sit = _sub(_sub(_sub(g, "valores"), "trib"), "gIBSCBS")
        _sub(sit, "CST", ib["cst"])
        _sub(sit, "cClassTrib", ib["c_class_trib"])
    return ident, etree.tostring(root, encoding="UTF-8", xml_declaration=False)


def cancel_request(chave: str, cnpj: str, amb: int, versao: str, motivo: str, justificativa: str, now: datetime) -> tuple[str, bytes]:
    ident = f"PRE{chave}101101"
    root = etree.Element(f"{{{NS}}}pedRegEvento", nsmap={None: NS}, versao=versao)
    inf = _sub(root, "infPedReg")
    inf.set("Id", ident)
    _sub(inf, "tpAmb", amb)
    _sub(inf, "verAplic", VER_APLIC)
    _sub(inf, "dhEvento", _dh(now - timedelta(minutes=1)))
    _sub(inf, "CNPJAutor", cnpj)
    _sub(inf, "chNFSe", chave)
    ev = _sub(inf, "e101101")
    _sub(ev, "xDesc", "Cancelamento de NFS-e")
    _sub(ev, "cMotivo", motivo)
    _sub(ev, "xMotivo", _clean(justificativa, 255))
    return ident, etree.tostring(root, encoding="UTF-8", xml_declaration=False)


@lru_cache
def _schema(name: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(XSD_DIR / name)))


def dps_layout(xml: bytes) -> str:
    """Leiaute de uma DPS montada: o novo tem finNFSe direto no infDPS."""
    inf = dist._ln(etree.fromstring(xml), "infDPS")
    return LEIAUTE_NOVO if inf is not None and inf.find(f"{{{NS}}}finNFSe") is not None else LEIAUTE_ANTIGO


def validate(xml: bytes, kind: str = "DPS", signed: bool = False) -> list[str]:
    from app.esocial.eventos import _signature_placeholder

    doc = etree.fromstring(xml)
    if not signed:
        doc.append(_signature_placeholder("http://www.w3.org/2000/09/xmldsig#"))
    if kind == "DPS":
        schema = _schema("DPS_v1.01.xsd" if dps_layout(xml) == LEIAUTE_NOVO else f"{LEIAUTE_ANTIGO}/DPS_v1.01.xsd")
    else:
        schema = _schema("pedRegEvento_v1.01.xsd")
    if schema.validate(doc):
        return []
    return [f"{e.path}: {e.message}" for e in schema.error_log][:20]


XML_DECL = b'<?xml version="1.0" encoding="UTF-8"?>'


def with_declaration(xml: bytes) -> bytes:
    """A SEFIN Nacional exige a declaração de codificação UTF-8 no início do XML (sem ela responde E1229). Tira BOM e
    declaração anterior, se houver. Fica fora do elemento assinado, então não afeta a assinatura."""
    xml = xml.lstrip(b"\xef\xbb\xbf").lstrip()
    if xml.startswith(b"<?xml"):
        xml = xml[xml.index(b"?>") + 2:].lstrip()
    return XML_DECL + xml


def _gz(xml: bytes) -> str:
    return base64.b64encode(gzip.compress(with_declaration(xml))).decode("ascii")


def _ungz(b64: str) -> str:
    return gzip.decompress(base64.b64decode(b64)).decode("utf-8")


# ------------------------------------------------------------------ respostas

def _json(text: str) -> dict:
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _get(d: dict, name: str):
    for k, v in d.items():
        if k.lower() == name.lower():
            return v
    return None


def _messages(d: dict) -> list[str]:
    out = []
    for key in ("erros", "erro", "alertas"):
        items = _get(d, key) or []
        if isinstance(items, dict):
            items = [items]
        for e in items:
            if isinstance(e, dict):
                code = _get(e, "codigo") or ""
                desc = _get(e, "descricao") or _get(e, "mensagem") or ""
                comp = _get(e, "complemento") or ""
                out.append(" ".join(x for x in (f"[{code}]" if code else "", desc, f"({comp})" if comp else "") if x).strip())
            else:
                out.append(str(e))
    return [m[:500] for m in out]


def _store_nfse(db: Session, company: Company, user: User | None, em: NfseEmission, xml: str) -> None:
    dist.store(db, company, user, xml, None, "EMISSAO")
    doc = db.scalar(select(NfseDocument).where(NfseDocument.company_id == company.id, NfseDocument.chave == em.chave))
    em.nfse_document_id = doc.id if doc else None


# ------------------------------------------------------------------ emissão

def _signer(db: Session, company: Company, cfg: NfseEmitConfig):
    probs = problems(db, company, cfg)
    if probs:
        raise DomainError("Emissão bloqueada: " + " ".join(probs))
    cert = certificate(db, company, cfg)
    return cert, certs.signer_for(cert)


def _ca() -> str | None:
    st = get_settings()
    return st.nfse_ca_bundle or st.esocial_ca_bundle or None


def _post(signer, url: str, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    return signer.post(url, body, {"Content-Type": "application/json", "Accept": "application/json"},
                       _ca())


def _prepare(db: Session, company: Company, d: dict) -> tuple[NfseEmitConfig, dict, int]:
    cfg = config_for(db, company)
    t = d.get("tomador")
    if t:
        doc = only_digits(t.get("documento"))
        if not (len(doc) == 14 and valid_cnpj(doc)) and not (len(doc) == 11 and valid_cpf(doc)):
            raise DomainError("CPF/CNPJ do tomador inválido.")
        t["documento"] = doc
        if not (t.get("nome") or "").strip():
            raise DomainError("Informe o nome do tomador.")
    if _d(d.get("valor")) <= 0:
        raise DomainError("Informe o valor do serviço.")
    data = {**d, "c_trib_nac": d.get("c_trib_nac") or cfg.c_trib_nac, "c_trib_mun": d.get("c_trib_mun") or cfg.c_trib_mun,
            "c_nbs": d.get("c_nbs") or cfg.c_nbs, "descricao": d.get("descricao") or cfg.descricao,
            "aliquota": d.get("aliquota") if d.get("aliquota") is not None else cfg.aliquota,
            "local_prestacao": d.get("local_prestacao") or company.codigo_municipio_ibge}
    if not data["descricao"]:
        raise DomainError("Descreva o serviço prestado.")
    if not data["c_trib_nac"]:
        raise DomainError("Informe o código de tributação nacional do serviço.")
    if (data.get("trib_issqn") or "1") == "2" and data.get("tp_imunidade") in (None, ""):
        raise DomainError("Informe o tipo de imunidade do ISS.")
    if data.get("tp_ret_issqn") in ("2", "3") and not t:
        raise DomainError("ISS retido exige o tomador identificado.")
    tot = totals(data)
    if tot["liquido"] < 0:
        raise DomainError("Descontos e retenções somam mais que o valor do serviço.")
    ib = data.get("ibscbs")
    if ib and (ib.get("c_ind_op") or ib.get("cst") or ib.get("c_class_trib")) and not (ib.get("cst") and ib.get("c_class_trib")):
        raise DomainError("IBS/CBS: informe a situação tributária (CST) e a classificação tributária (cClassTrib).")
    numero = cfg.next_number
    while db.scalar(select(NfseEmission.id).where(NfseEmission.company_id == company.id, NfseEmission.environment == cfg.environment,
                                                  NfseEmission.serie == cfg.serie, NfseEmission.numero == numero)):
        numero += 1
    return cfg, data, numero


def preview(db: Session, company: Company, d: dict, *, now: datetime | None = None) -> dict:
    """Monta e valida a DPS sem assinar, sem transmitir e sem consumir o número."""
    now = now or datetime.now().astimezone()
    cfg, data, numero = _prepare(db, company, d)
    ident, xml = build_dps(company, cfg, numero, data, now)
    return {"serie": cfg.serie, "numero": numero, "ambiente": cfg.environment, "ambiente_nome": AMBIENTES[cfg.environment],
            "dps_id": ident, "erros": validate(xml), "xml": xml.decode("utf-8"),
            "leiaute": "24/11/2026" if dps_layout(xml) == LEIAUTE_NOVO else "09/02/2026",
            "totais": {k: str(v) for k, v in totals(data).items()}}


def emit(db: Session, company: Company, user: User, d: dict, *, now: datetime | None = None) -> NfseEmission:
    """Monta, valida, assina e transmite a DPS. O número só é consumido se a DPS passar na validação do leiaute."""
    now = now or datetime.now().astimezone()
    cert, signer = _signer(db, company, config_for(db, company))
    cfg, data, numero = _prepare(db, company, d)
    t = data.get("tomador")
    ident, xml = build_dps(company, cfg, numero, data, now)
    errs = validate(xml)
    if errs:
        raise DomainError("A DPS não passou na validação do leiaute nacional: " + "; ".join(errs[:3]))
    signed = signer.sign(xml, ident)
    errs = validate(signed, signed=True)
    if errs:
        raise DomainError("A DPS assinada não passou na validação: " + "; ".join(errs[:3]))
    certs.log_use(db, cert, user, "assinatura", f"DPS série {cfg.serie} nº {numero}", company_id=company.id)
    em = NfseEmission(company_id=company.id, environment=cfg.environment, certificate_id=cert.id, serie=cfg.serie, numero=numero,
                      dps_id=ident, status="ERRO", competencia=d["competencia"], valor=_d(d["valor"]),
                      tomador_doc=t["documento"] if t else None, tomador_nome=_clean(t["nome"], 300) if t else None,
                      descricao=_clean(data["descricao"], 2000), dps_xml=signed.decode("utf-8"), messages=[],
                      created_by=user.id)
    db.add(em)
    cfg.next_number = numero + 1
    db.flush()
    _transmit(db, company, user, cfg, cert, signer, em)
    audit(db, user, "nfse.emitir", "nfse_emission", em.id, company_id=company.id,
          after={"serie": em.serie, "numero": em.numero, "valor": str(em.valor), "situacao": em.status, "ambiente": em.environment})
    return em


# ------------------------------------------------------------------ apoio à tela de emissão

def _t(el, name):
    return dist._txt(el, name)


def form_from_xml(xml: str) -> dict:
    """Converte uma NFS-e (ou DPS) do padrão nacional nos campos da tela de emissão, para reaproveitar numa nova nota."""
    doc = etree.fromstring(xml.encode("utf-8"), parser=dist.PARSER)
    dps = dist._ln(doc, "infDPS")
    if dps is None:
        raise DomainError("O documento não tem a DPS da nota.")
    out: dict = {}
    toma = dist._ln(dps, "toma")
    if toma is not None:
        end = dist._ln(toma, "end")
        out["tomador"] = {
            "documento": dist._doc(toma), "nome": _t(toma, "xNome"), "inscricao_municipal": _t(toma, "IM"),
            "email": _t(toma, "email"), "telefone": _t(toma, "fone"),
            "endereco": {"cep": _t(end, "CEP"), "cod_municipio": _t(end, "cMun"), "logradouro": _t(end, "xLgr"),
                         "numero": _t(end, "nro"), "complemento": _t(end, "xCpl"), "bairro": _t(end, "xBairro")}
            if end is not None and dist._ln(end, "endNac") is not None else None}
    cs = dist._ln(dps, "cServ")
    out.update({"descricao": _t(cs, "xDescServ"), "c_trib_nac": _t(cs, "cTribNac"), "c_trib_mun": _t(cs, "cTribMun"),
                "c_nbs": _t(cs, "cNBS"), "local_prestacao": _t(dps, "cLocPrestacao"),
                "informacoes_complementares": _t(dps, "xInfComp"),
                "valor": _t(dist._ln(dps, "vServPrest"), "vServ"), "desconto_incondicionado": _t(dps, "vDescIncond"),
                "desconto_condicionado": _t(dps, "vDescCond")})
    tm = dist._ln(dps, "tribMun")
    out.update({"trib_issqn": _t(tm, "tribISSQN") or "1", "tp_imunidade": _t(tm, "tpImunidade"),
                "tp_ret_issqn": _t(tm, "tpRetISSQN") or "1", "aliquota": _t(tm, "pAliq")})
    pc = dist._ln(dps, "piscofins")
    out["pis_cofins"] = {"cst": _t(pc, "CST"), "base": _t(pc, "vBCPisCofins"), "aliq_pis": _t(pc, "pAliqPis"),
                         "aliq_cofins": _t(pc, "pAliqCofins"), "v_pis": _t(pc, "vPis"), "v_cofins": _t(pc, "vCofins"),
                         "tp_ret": _t(pc, "tpRetPisCofins")} if pc is not None else None
    out.update({"ret_irrf": _t(dps, "vRetIRRF"), "ret_csll": _t(dps, "vRetCSLL"), "ret_cp": _t(dps, "vRetCP")})
    tt = dist._ln(dps, "totTrib")
    if dist._ln(tt, "pTotTrib") is not None:
        out["tributos_aproximados"] = {"tipo": "PERCENTUAL", "fed": _t(tt, "pTotTribFed"), "est": _t(tt, "pTotTribEst"),
                                       "mun": _t(tt, "pTotTribMun")}
    elif dist._ln(tt, "vTotTrib") is not None:
        out["tributos_aproximados"] = {"tipo": "VALOR", "fed": _t(tt, "vTotTribFed"), "est": _t(tt, "vTotTribEst"),
                                       "mun": _t(tt, "vTotTribMun")}
    elif _t(tt, "pTotTribSN"):
        out["tributos_aproximados"] = {"tipo": "SIMPLES", "sn": _t(tt, "pTotTribSN")}
    else:
        out["tributos_aproximados"] = {"tipo": "NAO"}
    ib = dist._ln(dps, "IBSCBS")
    # leiaute atual: indDest no infDPS; notas antigas o tinham dentro do IBSCBS
    out["ibscbs"] = {"c_ind_op": _t(ib, "cIndOp"), "ind_dest": _t(dps, "indDest") or "0", "ind_final": _t(ib, "indFinal"),
                     "cst": _t(ib, "CST"), "c_class_trib": _t(ib, "cClassTrib")} if ib is not None else None
    return out


def _emitted_docs(db: Session, company: Company):
    return select(NfseDocument).where(NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA")


def last_number(db: Session, company: Company) -> int | None:
    nums = [int(n) for n in db.scalars(select(NfseDocument.numero).where(
        NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA")) if n and n.isdigit()]
    return max(nums) if nums else None


def load_note(db: Session, company: Company, numero: str) -> dict:
    """Dados de uma NFS-e já emitida pela empresa (pelo número da nota) para preencher uma nova."""
    numero = only_digits(numero)
    if not numero:
        raise DomainError("Informe o número da nota.")
    docs = [x for x in db.scalars(_emitted_docs(db, company).where(NfseDocument.numero.in_([numero, numero.lstrip("0")])))]
    if not docs:
        raise DomainError(f"A NFS-e nº {numero} emitida pela empresa não está no sistema. Importe-a em Fiscal › NFS-e "
                          "(Ambiente Nacional ou XML).", status_code=404)
    d = max(docs, key=lambda x: x.emissao or datetime.min.astimezone())
    return {"origem": {"numero": d.numero, "chave": d.chave, "emissao": d.emissao, "situacao": d.situacao}, **form_from_xml(d.xml)}


def search_tomadores(db: Session, company: Company, q: str, limit: int = 15) -> list[dict]:
    """Tomadores para escolher na tela: os das notas já emitidas e os clientes cadastrados, por nome ou CPF/CNPJ."""
    from app.models import Party, PartyKind
    q = (q or "").strip()
    digits = only_digits(q)
    out: dict[str, dict] = {}
    stmt = (select(NfseDocument.tomador_doc, NfseDocument.tomador_nome, func.max(NfseDocument.emissao))
            .where(NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA", NfseDocument.tomador_doc.is_not(None))
            .group_by(NfseDocument.tomador_doc, NfseDocument.tomador_nome).order_by(func.max(NfseDocument.emissao).desc().nullslast()))
    is_doc = bool(digits) and not any(ch.isalpha() for ch in q)
    if q:
        stmt = stmt.where(NfseDocument.tomador_doc.startswith(digits) if is_doc else NfseDocument.tomador_nome.ilike(f"%{q}%"))
    for doc, nome, _ in db.execute(stmt.limit(limit * 2)):
        out.setdefault(doc, {"documento": doc, "nome": nome, "fonte": "notas emitidas"})
    ps = select(Party).where(Party.company_id == company.id, Party.is_active.is_(True), Party.document.is_not(None),
                             Party.kind.in_((PartyKind.CLIENTE, PartyKind.AMBOS)))
    if q:
        ps = ps.where(Party.document.startswith(digits) if is_doc else Party.name.ilike(f"%{q}%"))
    for p in db.scalars(ps.order_by(Party.name).limit(limit)):
        out.setdefault(p.document, {"documento": p.document, "nome": p.name, "fonte": "clientes"})
    return list(out.values())[:limit]


def lookup_cnpj(cnpj: str) -> dict:
    """Dados públicos do CNPJ (Receita Federal) pela BrasilAPI, serviço gratuito. O código IBGE vem do CEP quando faltar."""
    import httpx
    try:
        r = httpx.get(f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}", timeout=15)
        data = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        raise DomainError("Não foi possível consultar o CNPJ na Receita agora (sem conexão com a BrasilAPI). Preencha os dados.",
                          status_code=503) from None
    if r.status_code == 404 or (data is not None and not data.get("razao_social")):
        raise DomainError("CNPJ não encontrado na base pública da Receita. Preencha os dados.", status_code=404)
    if data is None:
        raise DomainError(f"A consulta pública de CNPJ respondeu HTTP {r.status_code}. Tente de novo ou preencha os dados.",
                          status_code=503)
    tipo = (data.get("descricao_tipo_de_logradouro") or "").strip()
    lgr = (data.get("logradouro") or "").strip()
    if tipo and not lgr.upper().startswith(tipo.upper()):
        lgr = f"{tipo} {lgr}".strip()
    cep = only_digits(str(data.get("cep") or ""))
    ibge = only_digits(str(data.get("codigo_municipio_ibge") or ""))
    if len(ibge) != 7 and len(cep) == 8:
        try:
            ibge = lookup_cep(cep)["cod_municipio"]
        except DomainError:
            ibge = ""
    fone = only_digits(str(data.get("ddd_telefone_1") or ""))
    end = {"cep": cep, "logradouro": lgr, "numero": (data.get("numero") or "").strip(), "complemento": (data.get("complemento") or "").strip(),
           "bairro": (data.get("bairro") or "").strip(), "cod_municipio": ibge,
           "municipio": f"{(data.get('municipio') or '').title()}/{data.get('uf') or ''}".strip("/")} if lgr and len(cep) == 8 else None
    return {"fonte": "Receita Federal (consulta pública)", "documento": cnpj, "nome": data.get("razao_social"),
            "nome_fantasia": data.get("nome_fantasia") or None, "situacao_cadastral": data.get("descricao_situacao_cadastral"),
            "email": (data.get("email") or "").strip().lower() or None, "telefone": fone or None, "inscricao_municipal": None,
            "endereco": end}


def find_tomador(db: Session, company: Company, documento: str) -> dict:
    """Dados do tomador: última nota emitida para ele, cadastro de clientes e, para CNPJ, a consulta pública da Receita."""
    from app.models import Party
    doc = only_digits(documento)
    if not ((len(doc) == 14 and valid_cnpj(doc)) or (len(doc) == 11 and valid_cpf(doc))):
        raise DomainError("CPF/CNPJ inválido.")
    d = db.scalars(_emitted_docs(db, company).where(NfseDocument.tomador_doc == doc)
                   .order_by(NfseDocument.emissao.desc().nullslast()).limit(1)).first()
    if d is not None:
        t = form_from_xml(d.xml).get("tomador") or {}
        if t.get("documento") == doc:
            return {"fonte": f"NFS-e nº {d.numero}", **t}
    p = db.scalar(select(Party).where(Party.company_id == company.id, Party.document == doc))
    if p is not None:
        out = {"fonte": "cadastro de clientes", "documento": doc, "nome": p.name, "email": p.email, "telefone": p.phone,
               "inscricao_municipal": None, "endereco": None}
        if len(doc) == 14:  # completa o endereço com a Receita, se der
            try:
                rf = lookup_cnpj(doc)
                out.update(endereco=rf["endereco"], email=out["email"] or rf["email"], telefone=out["telefone"] or rf["telefone"],
                           fonte="cadastro de clientes + Receita Federal")
            except DomainError:
                pass
        return out
    if len(doc) == 14:
        return lookup_cnpj(doc)
    raise DomainError("CPF não encontrado nas notas nem nos clientes (CPF não tem consulta pública): preencha os dados.",
                      status_code=404)


def services_used(db: Session, company: Company, limit: int = 200) -> list[dict]:
    """Serviços das últimas notas emitidas (códigos e descrição), para escolher na tela."""
    seen: dict[tuple, dict] = {}
    for x in db.scalars(_emitted_docs(db, company).where(NfseDocument.situacao == "NORMAL")
                        .order_by(NfseDocument.emissao.desc().nullslast()).limit(limit)):
        try:
            f = form_from_xml(x.xml)
        except (DomainError, etree.XMLSyntaxError):
            continue
        if not f.get("c_trib_nac"):
            continue
        key = (f["c_trib_nac"], f.get("c_trib_mun"), f.get("c_nbs"))
        if key in seen:
            seen[key]["notas"] += 1
        else:
            seen[key] = {"c_trib_nac": f["c_trib_nac"], "c_trib_mun": f.get("c_trib_mun"), "c_nbs": f.get("c_nbs"),
                         "descricao": f.get("descricao"), "aliquota": f.get("aliquota"), "notas": 1}
    return list(seen.values())[:30]


def lookup_cep(cep: str) -> dict:
    """Endereço pelo CEP no ViaCEP (serviço público gratuito); traz também o código IBGE do município."""
    import httpx
    cep = only_digits(cep)
    if len(cep) != 8:
        raise DomainError("CEP deve ter 8 dígitos.")
    try:
        r = httpx.get(f"https://viacep.com.br/ws/{cep}/json/", timeout=10)
        data = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        raise DomainError("Não foi possível consultar o CEP agora (sem conexão com o ViaCEP). Preencha o endereço.",
                          status_code=503) from None
    if not data or data.get("erro"):
        raise DomainError("CEP não encontrado.", status_code=404)
    return {"cep": cep, "logradouro": data.get("logradouro") or "", "bairro": data.get("bairro") or "",
            "complemento": data.get("complemento") or "", "cod_municipio": data.get("ibge") or "",
            "municipio": data.get("localidade") or "", "uf": data.get("uf") or ""}


def send_email(db: Session, company: Company, user: User, em: NfseEmission, to: list[str]) -> None:
    """Envia a NFS-e autorizada (XML anexo) ao tomador pelo SMTP do escritório."""
    from app.services import mailer
    if em.status != "AUTORIZADA" or not em.nfse_document_id:
        raise DomainError("Só uma NFS-e autorizada pode ser enviada por e-mail.", status_code=409)
    to = [x.strip() for x in to if x and x.strip()]
    if not to or any(not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", x) for x in to):
        raise DomainError("Informe um e-mail válido para o envio.")
    doc = db.get(NfseDocument, em.nfse_document_id)
    s = mailer.settings_for(db, company.office_id)
    valor = f"{em.valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    texto = (f"Prezado(a) {em.tomador_nome or 'cliente'},\n\n"
             f"Segue a NFS-e nº {doc.numero} emitida por {company.razao_social} (CNPJ {company.cnpj}), "
             f"competência {em.competencia:%m/%Y}, no valor de R$ {valor}.\n\n"
             f"Chave de acesso: {em.chave}\nConsulte a autenticidade em https://www.nfse.gov.br/consultapublica\n\n"
             "O XML da nota segue anexo.\n")
    mailer.send(s, to, f"NFS-e nº {doc.numero} - {company.razao_social}", texto,
                attachments=[(f"NFSe-{em.chave}.xml", doc.xml.encode("utf-8"), "application", "xml")])
    em.messages = [*(em.messages or []), f"Enviada por e-mail para {', '.join(to)} em {datetime.now():%d/%m/%Y %H:%M}."]
    audit(db, user, "nfse.enviar_email", "nfse_emission", em.id, company_id=company.id, after={"para": to})


def _transmit(db, company, user, cfg, cert, signer, em: NfseEmission) -> None:
    try:
        res = _post(signer, f"{BASES[em.environment]}/nfse", {"dpsXmlGZipB64": _gz(em.dps_xml.encode("utf-8"))})
    except Exception as ex:  # rede, TLS ou Windows: a DPS fica guardada para consultar/reenviar
        motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:300]}"
        em.status, em.messages = "ERRO", [f"Falha de conexão com a SEFIN Nacional ({motivo}). Use Consultar para saber se a nota "
                                          "foi gerada antes de reenviar."]
        certs.log_use(db, cert, user, "transmissao", f"NFS-e: falha de conexão ({type(ex).__name__})", company_id=company.id,
                      success=False)
        return
    em.response = (res.body or "")[:200000]
    body = _json(res.body)
    chave = _get(body, "chaveAcesso")
    xml_b64 = _get(body, "nfseXmlGZipB64")
    msgs = _messages(body)
    certs.log_use(db, cert, user, "transmissao", f"NFS-e DPS {em.numero}: HTTP {res.status}", company_id=company.id,
                  success=bool(chave))
    if chave and xml_b64:
        em.status, em.chave, em.messages = "AUTORIZADA", str(chave)[:50], msgs
        _store_nfse(db, company, user, em, _ungz(xml_b64))
    elif 400 <= res.status < 500 and res.status not in (401, 403, 408, 429):
        em.status, em.messages = "REJEITADA", msgs or [f"HTTP {res.status}: {res.body[:300]}"]
    else:
        em.status, em.messages = "ERRO", msgs or [f"Resposta inesperada da SEFIN Nacional (HTTP {res.status})."]


def emission(db: Session, company: Company, em_id: int) -> NfseEmission:
    em = db.get(NfseEmission, em_id)
    if em is None or em.company_id != company.id:
        raise DomainError("Emissão não encontrada.", status_code=404)
    return em


def check(db: Session, company: Company, user: User, em: NfseEmission) -> NfseEmission:
    """Envio sem resposta: pergunta à SEFIN se a DPS gerou nota (GET /dps/{id}); se não gerou, reenvia a mesma DPS."""
    if em.status != "ERRO":
        raise DomainError("Só emissões sem resposta da SEFIN podem ser consultadas e reenviadas.")
    cfg = config_for(db, company)
    cert = db.get(Certificate, em.certificate_id) or certificate(db, company, cfg)
    signer = certs.signer_for(cert)
    base = BASES[em.environment]
    try:
        res = signer.get(f"{base}/dps/{em.dps_id}", _ca())
    except Exception as ex:
        motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:300]}"
        raise DomainError(f"Falha de conexão com a SEFIN Nacional ({motivo}).") from None
    chave = _get(_json(res.body), "chaveAcesso") if res.status == 200 else None
    if chave:
        r2 = signer.get(f"{base}/nfse/{chave}", _ca())
        xml_b64 = _get(_json(r2.body), "nfseXmlGZipB64") if r2.status == 200 else None
        em.chave, em.status = str(chave)[:50], "AUTORIZADA"
        em.messages = [] if xml_b64 else ["Nota gerada; o XML será obtido na próxima busca no Ambiente Nacional."]
        if xml_b64:
            _store_nfse(db, company, user, em, _ungz(xml_b64))
    elif res.status == 404:
        _transmit(db, company, user, cfg, cert, signer, em)  # a SEFIN não recebeu: mesma DPS, mesmo número
    else:
        em.messages = _messages(_json(res.body)) or [f"Consulta sem resposta conclusiva (HTTP {res.status}). Tente mais tarde."]
    audit(db, user, "nfse.consultar_emissao", "nfse_emission", em.id, company_id=company.id, after={"situacao": em.status})
    return em


def cancel(db: Session, company: Company, user: User, em: NfseEmission, motivo: str, justificativa: str,
           *, now: datetime | None = None) -> NfseEmission:
    if em.status != "AUTORIZADA" or not em.chave:
        raise DomainError("Só notas autorizadas podem ser canceladas.")
    if motivo not in MOTIVOS_CANCELAMENTO:
        raise DomainError("Motivo de cancelamento inválido.")
    just = _clean(justificativa, 255) or ""
    if len(just) < 15:
        raise DomainError("A justificativa do cancelamento precisa ter ao menos 15 caracteres.")
    cfg = config_for(db, company)
    cert = db.get(Certificate, em.certificate_id) or certificate(db, company, cfg)
    signer = certs.signer_for(cert)
    ident, xml = cancel_request(em.chave, company.cnpj, em.environment, cfg.versao, motivo, just,
                                now or datetime.now().astimezone())
    errs = validate(xml, "EVENTO")
    if errs:
        raise DomainError("Pedido de cancelamento inválido: " + "; ".join(errs[:3]))
    signed = signer.sign(xml, ident)
    certs.log_use(db, cert, user, "assinatura", f"cancelamento da NFS-e {em.chave}", company_id=company.id)
    em.cancel_xml = signed.decode("utf-8")
    try:
        res = _post(signer, f"{BASES[em.environment]}/nfse/{em.chave}/eventos", {"pedidoRegistroEventoXmlGZipB64": _gz(signed)})
    except Exception as ex:
        motivo_ex = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:300]}"
        raise DomainError(f"Falha de conexão com a SEFIN Nacional ({motivo_ex}). A nota continua autorizada.") from None
    body = _json(res.body)
    ev_b64 = _get(body, "eventoXmlGZipB64")
    certs.log_use(db, cert, user, "transmissao", f"cancelamento NFS-e: HTTP {res.status}", company_id=company.id,
                  success=bool(ev_b64))
    if not ev_b64:
        msgs = _messages(body) or [f"HTTP {res.status}"]
        raise DomainError("A SEFIN Nacional não registrou o cancelamento: " + "; ".join(msgs[:3]))
    em.status = "CANCELADA"
    em.messages = [f"Cancelada: {MOTIVOS_CANCELAMENTO[motivo]} - {just}"]
    dist.store(db, company, user, _ungz(ev_b64), None, "EMISSAO")
    audit(db, user, "nfse.cancelar", "nfse_emission", em.id, company_id=company.id, after={"chave": em.chave, "motivo": motivo})
    return em


