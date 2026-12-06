"""Emissão de NFS-e pelo Sistema Nacional (API da SEFIN Nacional), com o certificado A1 da empresa.

Fluxo (manual "APIs - Emissão de NFS-e", gov.br/nfse):
  POST {base}/nfse  {"dpsXmlGZipB64": DPS assinada, em gzip + base64}  ->  201 com chaveAcesso e nfseXmlGZipB64,
       ou 4xx com a lista de erros. TLS mútuo com o e-CNPJ do prestador.
  GET  {base}/dps/{idDps}            ->  chave de acesso da NFS-e gerada a partir da DPS (para confirmar um envio sem resposta)
  GET  {base}/nfse/{chaveAcesso}     ->  NFS-e (nfseXmlGZipB64)
  POST {base}/nfse/{chave}/eventos   {"pedidoRegistroEventoXmlGZipB64": ...}  ->  cancelamento (evento 101101)

A DPS segue o leiaute nacional (XSD v1.01, pacote oficial de 09/02/2026) e é validada antes da assinatura e depois dela.
Nada é simulado: sem certificado válido, município conveniado e resposta da SEFIN, a nota não existe. A nota autorizada
é guardada junto das NFS-e baixadas do ADN e entra no faturamento do Fator R.
"""
from __future__ import annotations

import base64
import gzip
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree
from sqlalchemy import select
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
    return db.get(Certificate, cid) if cid else None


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


def build_dps(company: Company, cfg: NfseEmitConfig, numero: int, d: dict, now: datetime) -> tuple[str, bytes]:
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
        if t.get("email"):
            _sub(toma, "email", _clean(t["email"], 80))
    serv = _sub(inf, "serv")
    _sub(_sub(serv, "locPrest"), "cLocPrestacao", d["local_prestacao"])
    cs = _sub(serv, "cServ")
    _sub(cs, "cTribNac", d["c_trib_nac"])
    if d.get("c_trib_mun"):
        _sub(cs, "cTribMun", d["c_trib_mun"])
    _sub(cs, "xDescServ", _clean(d["descricao"], 2000))
    if d.get("c_nbs"):
        _sub(cs, "cNBS", d["c_nbs"])
    val = _sub(inf, "valores")
    _sub(_sub(val, "vServPrest"), "vServ", _money(d["valor"]))
    trib = _sub(val, "trib")
    tm = _sub(trib, "tribMun")
    _sub(tm, "tribISSQN", 1)
    _sub(tm, "tpRetISSQN", 2 if d.get("iss_retido") else 1)
    if d.get("aliquota") is not None:
        _sub(tm, "pAliq", _money(d["aliquota"]))
    tot = _sub(trib, "totTrib")
    if cfg.op_simp_nac == "3" and (cfg.data or {}).get("p_tot_trib_sn"):
        _sub(tot, "pTotTribSN", _money(Decimal(str(cfg.data["p_tot_trib_sn"]))))
    else:
        _sub(tot, "indTotTrib", 0)  # não informa estimativa de tributos (Decreto 8.264/2014)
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


def validate(xml: bytes, kind: str = "DPS", signed: bool = False) -> list[str]:
    from app.esocial.eventos import _signature_placeholder

    doc = etree.fromstring(xml)
    if not signed:
        doc.append(_signature_placeholder("http://www.w3.org/2000/09/xmldsig#"))
    schema = _schema("DPS_v1.01.xsd" if kind == "DPS" else "pedRegEvento_v1.01.xsd")
    if schema.validate(doc):
        return []
    return [f"{e.path}: {e.message}" for e in schema.error_log][:20]


def _gz(xml: bytes) -> str:
    return base64.b64encode(gzip.compress(xml)).decode("ascii")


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


def emit(db: Session, company: Company, user: User, d: dict, *, now: datetime | None = None) -> NfseEmission:
    """Monta, valida, assina e transmite a DPS. O número só é consumido se a DPS passar na validação do leiaute."""
    now = now or datetime.now().astimezone()
    cfg = config_for(db, company)
    cert, signer = _signer(db, company, cfg)
    t = d.get("tomador")
    if t:
        doc = only_digits(t.get("documento"))
        if not (len(doc) == 14 and valid_cnpj(doc)) and not (len(doc) == 11 and valid_cpf(doc)):
            raise DomainError("CPF/CNPJ do tomador inválido.")
        t["documento"] = doc
        if not (t.get("nome") or "").strip():
            raise DomainError("Informe o nome do tomador.")
    if Decimal(d["valor"]) <= 0:
        raise DomainError("Informe o valor do serviço.")
    data = {**d, "c_trib_nac": d.get("c_trib_nac") or cfg.c_trib_nac, "c_trib_mun": d.get("c_trib_mun") or cfg.c_trib_mun,
            "c_nbs": d.get("c_nbs") or cfg.c_nbs, "descricao": d.get("descricao") or cfg.descricao,
            "aliquota": d.get("aliquota") if d.get("aliquota") is not None else cfg.aliquota,
            "local_prestacao": d.get("local_prestacao") or company.codigo_municipio_ibge}
    if not data["descricao"]:
        raise DomainError("Descreva o serviço prestado.")
    numero = cfg.next_number
    while db.scalar(select(NfseEmission.id).where(NfseEmission.company_id == company.id, NfseEmission.environment == cfg.environment,
                                                  NfseEmission.serie == cfg.serie, NfseEmission.numero == numero)):
        numero += 1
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
                      dps_id=ident, status="ERRO", competencia=d["competencia"], valor=Decimal(d["valor"]),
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


