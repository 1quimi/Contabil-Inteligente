"""NF-e (modelo 55) e NFC-e (modelo 65) de entrada e saída: leitura de XML e distribuição pela SEFAZ.

Origens:
- Arquivos XML (avulsos, vários de uma vez, .zip ou uma pasta inteira): qualquer nota em que a empresa é emitente ou
  destinatária, inclusive as NF-e de saída e as NFC-e, que a SEFAZ não distribui para o próprio emitente.
- Distribuição de DF-e do Ambiente Nacional (web service NFeDistribuicaoDFe, NT 2014.002), com o e-CNPJ da empresa
  (ou outro certificado com a mesma raiz de CNPJ): devolve as NF-e em que a empresa é destinatária, transportadora ou
  autorizada no XML (autXML), dos últimos 90 dias, até 50 por consulta, em ordem de NSU.
  Regras de uso (consumo indevido = rejeição 656 e bloqueio de 1 hora):
    * seguir sempre o ultNSU devolvido pela consulta anterior;
    * quando ultNSU = maxNSU (nada mais na fila) ou cStat 137, esperar 1 hora antes de consultar de novo;
    * consulta de uma nota pela chave (consChNFe): no máximo 20 por hora.
  A NF-e do destinatário chega como resumo (resNFe) até a manifestação "Ciência da operação", "Confirmação da operação"
  ou "Operação não realizada"; depois disso o XML completo (procNFe) entra na fila com um NSU novo.
- Manifestação do destinatário: evento enviado ao Ambiente Nacional (NFeRecepcaoEvento4, cOrgao 91), assinado com
  RSA-SHA1 como exigem os esquemas da NF-e.

A NFC-e (modelo 65) não é distribuída pela SEFAZ: entra só por arquivo XML (exportado do emissor ou do PDV).
"""
from __future__ import annotations

import base64
import gzip
import io
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Certificate, Company, NfeDocument, NfeSync, User
from app.services import certificates as certs
from app.services.common import DomainError, audit, only_digits

NS = "http://www.portalfiscal.inf.br/nfe"
SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
WS_DIST = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"
WS_EVENTO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4"
URL_DIST = {1: "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
            2: "https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx"}
URL_EVENTO = {1: "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
              2: "https://hom1.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx"}
AMBIENTES = {1: "Produção", 2: "Homologação (testes)"}
UF_IBGE = {"RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17", "MA": "21", "PI": "22",
           "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27", "SE": "28", "BA": "29", "MG": "31", "ES": "32",
           "RJ": "33", "SP": "35", "PR": "41", "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53"}
MODELOS = {"55": "NF-e", "65": "NFC-e"}
# Manifestação do destinatário: código do evento, descrição oficial (sem acento, como no esquema) e situação gravada.
MANIFESTACOES = {
    "CIENCIA": ("210210", "Ciencia da Operacao"),
    "CONFIRMADA": ("210200", "Confirmacao da Operacao"),
    "DESCONHECIDA": ("210220", "Desconhecimento da Operacao"),
    "NAO_REALIZADA": ("210240", "Operacao nao Realizada"),
}
MANIFESTACAO_POR_CODIGO = {v[0]: k for k, v in MANIFESTACOES.items()}
EVENTOS = {"110110": "Carta de correção", "110111": "Cancelamento", "110112": "Cancelamento por substituição",
           "210200": "Confirmação da operação", "210210": "Ciência da operação", "210220": "Desconhecimento da operação",
           "210240": "Operação não realizada", "610600": "Registro de passagem (CT-e)", "610110": "Prestação de serviço em desacordo (CT-e)",
           "790700": "Averbação para exportação", "110140": "EPEC"}
CANCELAMENTOS = {"110111", "110112"}
SIT_RESUMO = {"1": "AUTORIZADA", "2": "DENEGADA", "3": "CANCELADA"}
PROT_AUTORIZADA = {"100", "150"}
PROT_DENEGADA = {"110", "205", "301", "302", "303"}
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, remove_blank_text=False)
LOTE = 50
MAX_CONSULTAS = 20  # por clique (até 1.000 documentos); o restante continua na próxima busca
TEMPO_MAX = 110  # segundos por clique
ESPERA = timedelta(hours=1)  # fim da fila (137 ou ultNSU = maxNSU) e consumo indevido (656)
MAX_CHAVE_HORA = 20
MAX_ZIP = 50 * 1024 * 1024
MAX_DESCOMPACTADO = 300 * 1024 * 1024
BRT = timezone(timedelta(hours=-3))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hora(d: datetime) -> str:
    return d.astimezone(BRT).strftime("%H:%M")


# ------------------------------------------------------------------ leitura do XML

def _ln(el, name):
    if el is None:
        return None
    r = el.xpath(f".//*[local-name()='{name}']")
    return r[0] if r else None


def _child(el, name):
    if el is None:
        return None
    for c in el:
        if isinstance(c.tag, str) and etree.QName(c).localname == name:
            return c
    return None


def _ctxt(el, name) -> str | None:
    c = _child(el, name)
    return ((c.text or "").strip() or None) if c is not None else None


def _txt(el, name) -> str | None:
    e = _ln(el, name)
    return ((e.text or "").strip() or None) if e is not None else None


def _dec(v: str | None) -> Decimal | None:
    if not v:
        return None
    try:
        return Decimal(v.replace(",", "."))
    except InvalidOperation:
        return None


def _doc(el) -> str | None:
    if el is None:
        return None
    for tag in ("CNPJ", "CPF"):
        v = _ctxt(el, tag)
        if v:
            return (only_digits(v) if v.isdigit() else v.upper())[:14] or None
    return None


def _dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.strip())
    except ValueError:
        try:
            d = datetime.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=BRT)


def da_chave(chave: str) -> dict:
    """Partes da chave de acesso: cUF(2) AAMM(4) CNPJ(14) modelo(2) série(3) número(9) tpEmis(1) cNF(8) DV(1)."""
    if len(chave) != 44:
        return {}
    return {"cuf": chave[:2], "emitente_doc": chave[6:20], "modelo": chave[20:22], "serie": str(int(chave[22:25])),
            "numero": str(int(chave[25:34]))}


def _load(xml: str):
    try:
        return etree.fromstring(xml.encode("utf-8"), parser=PARSER)
    except etree.XMLSyntaxError as ex:
        raise DomainError(f"XML inválido: {ex}") from None


def _nota(inf, prot) -> dict:
    ide, emit, dest = _child(inf, "ide"), _child(inf, "emit"), _child(inf, "dest")
    tot = _ln(_child(inf, "total"), "ICMSTot")
    chave = only_digits(inf.get("Id") or "")
    if prot is not None and not chave:
        chave = _txt(prot, "chNFe") or ""
    cstat = _txt(prot, "cStat") if prot is not None else None
    situacao = ("AUTORIZADA" if cstat in PROT_AUTORIZADA else "DENEGADA" if cstat in PROT_DENEGADA
                else "SEM_PROTOCOLO")
    cfops = []
    for det in inf:
        if isinstance(det.tag, str) and etree.QName(det).localname == "det":
            cf = _txt(_child(det, "prod"), "CFOP")
            if cf and cf not in cfops:
                cfops.append(cf)
    ender = _child(emit, "enderEmit")
    return {
        "tipo": "NFE", "completo": True, "chave": chave, "modelo": _ctxt(ide, "mod") or da_chave(chave).get("modelo"),
        "serie": _ctxt(ide, "serie"), "numero": _ctxt(ide, "nNF"), "tp_nf": _ctxt(ide, "tpNF"),
        "emissao": _dt(_ctxt(ide, "dhEmi") or _ctxt(ide, "dEmi")), "natureza": _ctxt(ide, "natOp"),
        "emitente_doc": _doc(emit), "emitente_nome": _ctxt(emit, "xNome"), "emitente_uf": _ctxt(ender, "UF"),
        "destinatario_doc": _doc(dest), "destinatario_nome": _ctxt(dest, "xNome"),
        "valor_total": _dec(_ctxt(tot, "vNF")) or Decimal("0"), "valor_produtos": _dec(_ctxt(tot, "vProd")),
        "valor_desconto": _dec(_ctxt(tot, "vDesc")), "valor_frete": _dec(_ctxt(tot, "vFrete")),
        "valor_icms": _dec(_ctxt(tot, "vICMS")), "valor_icms_st": _dec(_ctxt(tot, "vST")),
        "valor_ipi": _dec(_ctxt(tot, "vIPI")), "valor_pis": _dec(_ctxt(tot, "vPIS")), "valor_cofins": _dec(_ctxt(tot, "vCOFINS")),
        "cfops": cfops, "protocolo": _txt(prot, "nProt") if prot is not None and situacao != "SEM_PROTOCOLO" else None,
        "situacao": situacao, "transportador_doc": _doc(_ln(_child(inf, "transp"), "transporta")),
        "autorizados": [d for d in (_doc(a) for a in inf if isinstance(a.tag, str) and etree.QName(a).localname == "autXML") if d],
    }


def parse(xml: str) -> dict:
    """Lê nfeProc/NFe (nota completa), resNFe (resumo da SEFAZ), procEventoNFe/evento/resEvento (eventos)."""
    doc = _load(xml)
    raiz = etree.QName(doc).localname
    if raiz in ("nfeProc", "NFe", "infNFe"):
        inf = doc if raiz == "infNFe" else _ln(doc, "infNFe")
        if inf is None:
            raise DomainError("O arquivo não tem os dados da nota (infNFe).")
        return _nota(inf, _ln(doc, "infProt"))
    if raiz == "resNFe":
        chave = _ctxt(doc, "chNFe") or ""
        partes = da_chave(chave)
        return {"tipo": "NFE", "completo": False, "chave": chave, "modelo": partes.get("modelo"), "serie": partes.get("serie"),
                "numero": partes.get("numero"), "tp_nf": _ctxt(doc, "tpNF"), "emissao": _dt(_ctxt(doc, "dhEmi")),
                "natureza": None, "emitente_doc": _doc(doc) or partes.get("emitente_doc"), "emitente_nome": _ctxt(doc, "xNome"),
                "emitente_uf": None, "destinatario_doc": None, "destinatario_nome": None,
                "valor_total": _dec(_ctxt(doc, "vNF")) or Decimal("0"), "valor_produtos": None, "valor_desconto": None,
                "valor_frete": None, "valor_icms": None, "valor_icms_st": None, "valor_ipi": None, "valor_pis": None,
                "valor_cofins": None, "cfops": [], "protocolo": _ctxt(doc, "nProt"),
                "situacao": SIT_RESUMO.get(_ctxt(doc, "cSitNFe") or "", "AUTORIZADA"), "transportador_doc": None,
                "autorizados": []}
    if raiz in ("procEventoNFe", "evento", "resEvento"):
        inf = doc if raiz == "resEvento" else _ln(doc, "infEvento")
        ret = _ln(doc, "retEvento")
        cstat = _txt(ret, "cStat") if ret is not None else None
        codigo = _ctxt(inf, "tpEvento")
        return {"tipo": "EVENTO", "chave": _ctxt(inf, "chNFe"), "codigo": codigo,
                "descricao": EVENTOS.get(codigo or "", _ctxt(inf, "xEvento") or _txt(inf, "descEvento") or f"Evento {codigo}"),
                "data": _ctxt(inf, "dhEvento"), "autor": _doc(inf), "protocolo": _ctxt(inf, "nProt") or _txt(ret, "nProt"),
                "valido": cstat is None or cstat in ("135", "136", "155")}
    if raiz in ("cteProc", "CTe", "resCTe", "NFSe", "CompNfse", "procEventoCTe", "mdfeProc"):
        raise DomainError("O arquivo não é NF-e nem NFC-e (é CT-e, MDF-e ou NFS-e).")
    raise DomainError("O arquivo não é uma NF-e/NFC-e nem um evento de NF-e.")


# ------------------------------------------------------------------ armazenamento

def sync_for(db: Session, company: Company) -> NfeSync:
    s = db.get(NfeSync, company.id)
    if s is None:
        s = NfeSync(company_id=company.id, environment=1, ult_nsu=0, max_nsu=0, status="NUNCA", data={})
        db.add(s)
        db.flush()
    return s


def direcao(company: Company, info: dict) -> str | None:
    """Entrada ou saída do ponto de vista da empresa; TERCEIRO quando ela só é transportadora ou autorizada no XML."""
    cnpj = company.cnpj
    if info["emitente_doc"] == cnpj:
        return "ENTRADA" if info["tp_nf"] == "0" else "SAIDA"
    if info["destinatario_doc"] == cnpj or (not info["completo"] and info["destinatario_doc"] is None):
        # Resumo da SEFAZ: só chega ao destinatário. Nota de entrada do fornecedor (tpNF 0) é devolução da empresa.
        return "SAIDA" if info["tp_nf"] == "0" else "ENTRADA"
    if info.get("transportador_doc") == cnpj or cnpj in (info.get("autorizados") or []):
        return "TERCEIRO"
    return None


def _fill(d: NfeDocument, info: dict) -> None:
    for k in ("modelo", "tp_nf", "emissao", "natureza", "emitente_uf", "valor_total", "valor_produtos", "valor_desconto",
              "valor_frete", "valor_icms", "valor_icms_st", "valor_ipi", "valor_pis", "valor_cofins", "protocolo"):
        setattr(d, k, info[k])
    d.numero = (info["numero"] or "")[:9] or None
    d.serie = (info["serie"] or "")[:3] or None
    d.natureza = (info["natureza"] or "")[:60] or None
    d.emitente_doc = info["emitente_doc"]
    d.emitente_nome = (info["emitente_nome"] or "")[:200] or None
    d.destinatario_doc = info["destinatario_doc"]
    d.destinatario_nome = (info["destinatario_nome"] or "")[:200] or None
    d.cfops = info["cfops"]
    d.data_es = info["emissao"].astimezone(BRT).date() if info["emissao"] else None
    d.completo = info["completo"]


def _apply_event(d: NfeDocument, ev: dict, company: Company) -> None:
    if not ev.get("valido", True):
        return
    if any(e.get("codigo") == ev.get("codigo") and e.get("data") == ev.get("data") for e in d.eventos or []):
        return
    d.eventos = [*(d.eventos or []), {k: ev.get(k) for k in ("codigo", "descricao", "data", "protocolo", "nsu")}]
    if ev.get("codigo") in CANCELAMENTOS:
        d.situacao = "CANCELADA"
    m = MANIFESTACAO_POR_CODIGO.get(ev.get("codigo") or "")
    if m and (ev.get("autor") in (None, company.cnpj)):
        d.manifestacao = m


def store(db: Session, company: Company, user: User | None, xml: str, nsu: int | None, origem: str) -> str:
    """Guarda uma nota, completa um resumo com o XML completo ou aplica um evento.
    Devolve NOVA, COMPLETADA, EXISTENTE, EVENTO, EVENTO_PENDENTE ou OUTRA_EMPRESA."""
    return store_doc(db, company, user, xml, nsu, origem)[0]


def store_doc(db: Session, company: Company, user: User | None, xml: str, nsu: int | None,
              origem: str) -> tuple[str, NfeDocument | None]:
    info = parse(xml)
    chave = only_digits(info.get("chave") or "")
    if len(chave) != 44:
        raise DomainError("Documento sem chave de acesso válida.")
    s = sync_for(db, company)
    atual = db.scalar(select(NfeDocument).where(NfeDocument.company_id == company.id, NfeDocument.chave == chave))
    if info["tipo"] == "EVENTO":
        ev = {**info, "nsu": nsu}
        if atual is None:  # o evento pode chegar antes da nota: fica guardado até ela chegar
            pend = dict((s.data or {}).get("eventos_pendentes") or {})
            pend[chave] = [*pend.get(chave, []), {k: ev.get(k) for k in ("codigo", "descricao", "data", "protocolo", "nsu",
                                                                         "autor", "valido")}]
            s.data = {**(s.data or {}), "eventos_pendentes": pend}
            return "EVENTO_PENDENTE", None
        _apply_event(atual, ev, company)
        return "EVENTO", atual
    if info["modelo"] not in MODELOS:
        raise DomainError(f"Modelo {info['modelo']} não é NF-e (55) nem NFC-e (65).")
    dirc = direcao(company, info)
    if dirc is None and origem == "SEFAZ":  # a SEFAZ só distribui notas de interesse da empresa (transporte, autXML)
        dirc = "TERCEIRO"
    if atual is not None:
        if atual.completo or not info["completo"]:
            return "EXISTENTE", atual
        # Resumo que agora chega completo (depois da manifestação): troca o XML e os dados, mantém eventos e manifestação.
        cancelada = atual.situacao == "CANCELADA"
        _fill(atual, info)
        atual.xml, atual.nsu = xml, nsu or atual.nsu
        atual.direcao = dirc or atual.direcao
        atual.situacao = "CANCELADA" if cancelada else info["situacao"]
        if origem == "SEFAZ" or atual.origem != "SEFAZ":
            atual.origem = origem
        return "COMPLETADA", atual
    if dirc is None:
        return "OUTRA_EMPRESA", None
    d = NfeDocument(company_id=company.id, chave=chave, direcao=dirc, origem=origem, nsu=nsu, situacao=info["situacao"],
                    eventos=[], xml=xml, created_by=user.id if user else None)
    _fill(d, info)
    db.add(d)
    pend = dict((s.data or {}).get("eventos_pendentes") or {})
    for ev in pend.pop(chave, []):
        _apply_event(d, ev, company)
    s.data = {**(s.data or {}), "eventos_pendentes": pend}
    db.flush()
    return "NOVA", d


def read_files(db: Session, company: Company, user: User, files: list[tuple[str, bytes]]) -> dict:
    """XMLs de NF-e/NFC-e e de eventos (avulsos, vários, em .zip ou de uma pasta)."""
    res = {"novas": 0, "completadas": 0, "existentes": 0, "eventos": 0, "outra_empresa": 0, "ignorados": 0,
           "entradas": 0, "saidas": 0, "nfce": 0, "erros": []}

    def one(name: str, data: bytes):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = data.decode("latin-1")
                text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
            except UnicodeDecodeError:  # pragma: no cover - latin-1 aceita qualquer byte
                res["erros"].append(f"{name}: arquivo ilegível")
                return
        try:
            r, d = store_doc(db, company, user, text, None, "ARQUIVO")
        except DomainError as ex:
            res["erros"].append(f"{name}: {ex.message}")
            return
        key = {"NOVA": "novas", "COMPLETADA": "completadas", "EXISTENTE": "existentes", "EVENTO": "eventos",
               "EVENTO_PENDENTE": "eventos", "OUTRA_EMPRESA": "outra_empresa"}[r]
        res[key] += 1
        if r == "NOVA" and d is not None:
            if d.direcao in ("ENTRADA", "SAIDA"):
                res["entradas" if d.direcao == "ENTRADA" else "saidas"] += 1
            res["nfce"] += 1 if d.modelo == "65" else 0

    for name, data in files:
        low = name.lower()
        if low.endswith(".zip"):
            if len(data) > MAX_ZIP:
                res["erros"].append(f"{name}: arquivo maior que 50 MB")
                continue
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                res["erros"].append(f"{name}: .zip inválido")
                continue
            total = 0
            for zi in zf.infolist():
                if zi.is_dir() or not zi.filename.lower().endswith(".xml"):
                    continue
                total += zi.file_size
                if total > MAX_DESCOMPACTADO:
                    res["erros"].append(f"{name}: conteúdo descompactado grande demais")
                    break
                one(zi.filename, zf.read(zi))
        elif low.endswith(".xml"):
            one(name, data)
        else:
            res["ignorados"] += 1
    db.flush()
    audit(db, user, "nfe.importar_arquivos", "company", company.id, company_id=company.id,
          after={k: v for k, v in res.items() if k != "erros"})
    return res


# ------------------------------------------------------------------ comunicação com a SEFAZ

def _certificate(db: Session, company: Company, s: NfeSync) -> Certificate:
    from app.models import NfseEmitConfig, NfseSync
    from app.services import esocial as es
    nfse_sync = db.get(NfseSync, company.id)
    emit_cfg = db.get(NfseEmitConfig, company.id)
    for cid in (s.certificate_id, nfse_sync.certificate_id if nfse_sync else None,
                emit_cfg.certificate_id if emit_cfg else None, es.config_for(db, company).certificate_id):
        cert = db.get(Certificate, cid) if cid else None
        if certs.usable_by(cert, company) and cert.holder_doc and cert.holder_doc[:8] == company.cnpj[:8]:
            break
    else:
        cert = certs.own_certificate(db, company)
    if cert is None:
        raise DomainError("Cadastre o certificado A1 (e-CNPJ) da empresa em Certificados para buscar as notas na SEFAZ.")
    if cert.holder_doc and len(cert.holder_doc) == 11:
        raise DomainError("O certificado escolhido é de pessoa física (e-CPF). A SEFAZ só entrega as NF-e da empresa com o e-CNPJ dela.")
    if cert.holder_doc and cert.holder_doc[:8] != company.cnpj[:8]:
        raise DomainError("A SEFAZ só aceita o certificado da própria empresa (mesma raiz de CNPJ); procuração não vale aqui. "
                          f"O certificado escolhido é de {cert.holder_name}.")
    return cert


def _soap(body_xml: str, wsdl_ns: str, method: str | None) -> str:
    inner = f'<{method} xmlns="{wsdl_ns}"><nfeDadosMsg>{body_xml}</nfeDadosMsg></{method}>' if method else \
        f'<nfeDadosMsg xmlns="{wsdl_ns}">{body_xml}</nfeDadosMsg>'
    return (f'<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="{SOAP12}" '
            f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">'
            f"<soap12:Body>{inner}</soap12:Body></soap12:Envelope>")


def _post(signer, url: str, envelope: str, action: str):
    ca = get_settings().nfse_ca_bundle or get_settings().esocial_ca_bundle or None
    headers = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'}
    return signer.post(url, envelope.encode("utf-8"), headers, ca)


def _ret(body: str, name: str):
    try:
        doc = etree.fromstring(body.encode("utf-8"), parser=PARSER)
    except (etree.XMLSyntaxError, ValueError):
        return None
    return doc if etree.QName(doc).localname == name else _ln(doc, name)


def _fault(body: str) -> str:
    try:
        doc = etree.fromstring(body.encode("utf-8"), parser=PARSER)
        t = _txt(doc, "Text") or _txt(doc, "faultstring") or _txt(doc, "Reason")
        if t:
            return t[:300]
    except (etree.XMLSyntaxError, ValueError):
        pass
    return " ".join(re.sub(r"<[^>]+>", " ", body[:400]).split())[:200]


def _dist_request(company: Company, env: int, tag: str) -> str:
    cuf = UF_IBGE.get((company.uf or "").upper())
    return (f'<distDFeInt xmlns="{NS}" versao="1.01"><tpAmb>{env}</tpAmb>' + (f"<cUFAutor>{cuf}</cUFAutor>" if cuf else "")
            + f"<CNPJ>{company.cnpj}</CNPJ>{tag}</distDFeInt>")


def _docs(ret) -> list[tuple[int, str, str]]:
    out = []
    lote = _child(ret, "loteDistDFeInt")
    for dz in (lote if lote is not None else []):
        if not isinstance(dz.tag, str) or etree.QName(dz).localname != "docZip":
            continue
        try:
            xml = gzip.decompress(base64.b64decode(dz.text or "")).decode("utf-8-sig")
        except (OSError, ValueError, UnicodeDecodeError):
            xml = ""
        out.append((int(dz.get("NSU") or 0), dz.get("schema") or "", xml))
    return out


def _consultar(db: Session, company: Company, user: User | None, signer, s: NfeSync, tag: str):
    envelope = _soap(_dist_request(company, s.environment, tag), WS_DIST, "nfeDistDFeInteresse")
    res = _post(signer, URL_DIST[s.environment], envelope, f"{WS_DIST}/nfeDistDFeInteresse")
    ret = _ret(res.body, "retDistDFeInt")
    if res.status != 200 or ret is None:
        motivo = _fault(res.body) if res.body else ""
        if res.status in (401, 403):
            raise DomainError(f"A SEFAZ recusou o certificado (HTTP {res.status}). Confira se é o e-CNPJ da empresa e se está válido.")
        raise DomainError(f"A SEFAZ não respondeu como esperado (HTTP {res.status}){': ' + motivo if motivo else ''}.")
    return ret


def _guardar_lote(db, company, user, ret, counts) -> None:
    for nsu, schema, xml in _docs(ret):
        if not xml:
            counts["erros"].append(f"NSU {nsu}: documento ilegível")
            continue
        try:
            r = store(db, company, user, xml, nsu, "SEFAZ")
        except DomainError as ex:
            counts["erros"].append(f"NSU {nsu} ({schema}): {ex.message}")
            continue
        counts[{"NOVA": "novas", "COMPLETADA": "completadas", "EXISTENTE": "existentes",
                "OUTRA_EMPRESA": "outras"}.get(r, "eventos")] += 1
    db.flush()


def _log(s: NfeSync, counts: dict) -> None:
    log = [*((s.data or {}).get("log") or [])][-29:] + [{"em": _now().isoformat(), "situacao": s.status, "mensagem": s.message,
                                                         **{k: v for k, v in counts.items() if k != "erros"}}]
    s.data = {**(s.data or {}), "log": log}


def synchronize(db: Session, company: Company, user: User | None, *, clock=time.monotonic) -> dict:
    """Busca na SEFAZ os documentos novos a partir do último NSU lido (distNSU), 50 por consulta, respeitando a espera
    de 1 hora no fim da fila."""
    s = sync_for(db, company)
    if s.next_allowed_at and s.next_allowed_at > _now():
        raise DomainError(f"A SEFAZ só permite uma nova busca a partir de {_hora(s.next_allowed_at)} "
                          "(regra de uso: 1 hora depois de chegar ao fim da fila). Consultar antes bloqueia a empresa por mais 1 hora.",
                          status_code=429)
    cert = _certificate(db, company, s)
    signer = certs.signer_for(cert)
    counts = {"novas": 0, "completadas": 0, "existentes": 0, "eventos": 0, "outras": 0, "consultas": 0, "erros": []}
    start, fim = clock(), False
    s.last_run_at, s.updated_by = _now(), user.id if user else None
    while counts["consultas"] < MAX_CONSULTAS and clock() - start < TEMPO_MAX:
        counts["consultas"] += 1
        try:
            ret = _consultar(db, company, user, signer, s, f"<distNSU><ultNSU>{s.ult_nsu:015d}</ultNSU></distNSU>")
        except DomainError as ex:
            s.status, s.message = "ERRO", ex.message[:500]
            break
        except Exception as ex:  # noqa: BLE001 - rede, TLS, Windows
            s.status, s.message = "ERRO", f"Falha de conexão com a SEFAZ ({type(ex).__name__}: {str(ex)[:200]})"[:500]
            break
        cstat, motivo = _ctxt(ret, "cStat"), _ctxt(ret, "xMotivo") or ""
        ult, mx = int(_ctxt(ret, "ultNSU") or 0), int(_ctxt(ret, "maxNSU") or 0)
        if cstat == "656":
            s.status, s.next_allowed_at = "AGUARDANDO", _now() + ESPERA
            if ult > s.ult_nsu:
                s.ult_nsu = ult
            s.message = (f"A SEFAZ bloqueou as consultas da empresa por 1 hora (656 - {motivo}). A busca continua de onde parou "
                         f"a partir de {_hora(s.next_allowed_at)}.")[:500]
            break
        if cstat == "137":
            s.ult_nsu = max(s.ult_nsu, ult)
            s.max_nsu = max(mx, s.ult_nsu)
            fim = True
            break
        if cstat != "138":
            s.status, s.message = "ERRO", f"A SEFAZ rejeitou a consulta ({cstat} - {motivo})."[:500]
            break
        _guardar_lote(db, company, user, ret, counts)
        s.ult_nsu, s.max_nsu = max(s.ult_nsu, ult), max(mx, ult)
        if s.ult_nsu >= s.max_nsu:
            fim = True
            break
    else:
        s.status = "OK"
        s.message = "Ainda há documentos na SEFAZ: clique em Buscar de novo para continuar."
    if fim:
        s.status, s.next_allowed_at = "OK", _now() + ESPERA
        s.message = (f"Tudo em dia com a SEFAZ. Pela regra de uso, a próxima busca fica liberada às {_hora(s.next_allowed_at)}.")
    certs.log_use(db, cert, user, "consulta", f"NF-e (DistDFe): {counts['novas']} nota(s), {counts['completadas']} completada(s), "
                  f"{counts['eventos']} evento(s)", company_id=company.id, success=s.status != "ERRO")
    _log(s, counts)
    if user is not None:
        audit(db, user, "nfe.buscar", "company", company.id, company_id=company.id,
              after={"ultimo_nsu": s.ult_nsu, "situacao": s.status, **{k: v for k, v in counts.items() if k != "erros"}})
    pend = resumos_pendentes(db, company)
    return {**counts, "situacao": s.status, "mensagem": s.message, "ultimo_nsu": s.ult_nsu, "concluido": fim,
            "resumos_sem_manifestacao": pend}


def resumos_pendentes(db: Session, company: Company) -> int:
    from sqlalchemy import func
    return db.scalar(select(func.count()).select_from(NfeDocument).where(
        NfeDocument.company_id == company.id, NfeDocument.completo.is_(False), NfeDocument.manifestacao.is_(None),
        NfeDocument.situacao == "AUTORIZADA")) or 0


def _uso_chave(s: NfeSync) -> list[str]:
    limite = _now() - timedelta(hours=1)
    return [t for t in ((s.data or {}).get("consultas_chave") or []) if datetime.fromisoformat(t) > limite]


def fetch_by_key(db: Session, company: Company, user: User, chave: str) -> dict:
    """Consulta uma NF-e pela chave (consChNFe): até 90 dias, só para destinatário, transportador ou autorizado."""
    chave = only_digits(chave)
    if len(chave) != 44:
        raise DomainError("A chave de acesso tem 44 números.")
    if chave[20:22] == "65":
        raise DomainError("NFC-e não é distribuída pela SEFAZ: importe o XML exportado do emissor ou do PDV.")
    if chave[6:20] == company.cnpj:
        raise DomainError("A SEFAZ não devolve ao emitente as próprias notas: importe o XML das notas de saída pelo emissor.")
    s = sync_for(db, company)
    if s.next_allowed_at and s.next_allowed_at > _now() and s.status == "AGUARDANDO":
        raise DomainError(f"A SEFAZ bloqueou as consultas da empresa até {_hora(s.next_allowed_at)}.", status_code=429)
    usos = _uso_chave(s)
    if len(usos) >= MAX_CHAVE_HORA:
        raise DomainError(f"Limite da SEFAZ: {MAX_CHAVE_HORA} consultas por chave por hora. Tente de novo mais tarde.", status_code=429)
    cert = _certificate(db, company, s)
    signer = certs.signer_for(cert)
    s.data = {**(s.data or {}), "consultas_chave": [*usos, _now().isoformat()]}
    try:
        ret = _consultar(db, company, user, signer, s, f"<consChNFe><chNFe>{chave}</chNFe></consChNFe>")
    except DomainError:
        raise
    except Exception as ex:  # noqa: BLE001
        raise DomainError(f"Falha de conexão com a SEFAZ ({type(ex).__name__}: {str(ex)[:200]})", status_code=502) from None
    cstat, motivo = _ctxt(ret, "cStat"), _ctxt(ret, "xMotivo") or ""
    certs.log_use(db, cert, user, "consulta", f"NF-e {chave}: {cstat}", company_id=company.id, success=cstat == "138")
    if cstat == "656":
        s.status, s.next_allowed_at = "AGUARDANDO", _now() + ESPERA
        s.message = f"A SEFAZ bloqueou as consultas da empresa por 1 hora (656 - {motivo})."[:500]
        raise DomainError(s.message, status_code=429)
    if cstat != "138":
        raise DomainError(f"A SEFAZ não devolveu a nota ({cstat} - {motivo}).")
    counts = {"novas": 0, "completadas": 0, "existentes": 0, "eventos": 0, "outras": 0, "erros": []}
    _guardar_lote(db, company, user, ret, counts)
    audit(db, user, "nfe.consultar_chave", "company", company.id, company_id=company.id, after={"chave": chave, **{k: v for k, v in counts.items() if k != "erros"}})
    d = db.scalar(select(NfeDocument).where(NfeDocument.company_id == company.id, NfeDocument.chave == chave))
    return {**counts, "documento_id": d.id if d else None, "completo": bool(d and d.completo)}


# ------------------------------------------------------------------ manifestação do destinatário

def _evento_xml(company: Company, env: int, chave: str, tipo: str, justificativa: str | None, quando: datetime) -> tuple[str, str]:
    codigo, desc = MANIFESTACOES[tipo]
    ident = f"ID{codigo}{chave}01"
    dh = quando.astimezone(BRT).replace(microsecond=0).isoformat()
    det = f'<detEvento versao="1.00"><descEvento>{desc}</descEvento>' + (f"<xJust>{justificativa}</xJust>" if justificativa else "") + "</detEvento>"
    xml = (f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="{ident}"><cOrgao>91</cOrgao><tpAmb>{env}</tpAmb>'
           f"<CNPJ>{company.cnpj}</CNPJ><chNFe>{chave}</chNFe><dhEvento>{dh}</dhEvento><tpEvento>{codigo}</tpEvento>"
           f"<nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento>{det}</infEvento></evento>")
    return xml, ident


def _limpa(texto: str) -> str:
    t = " ".join((texto or "").split())
    return t.replace("&", "e").replace("<", "").replace(">", "").replace('"', "").replace("'", "")


def manifest(db: Session, company: Company, user: User, ids: list[int], tipo: str, justificativa: str | None = None) -> dict:
    """Registra a manifestação do destinatário (ciência, confirmação, desconhecimento ou operação não realizada) no
    Ambiente Nacional, até 20 notas por lote."""
    if tipo not in MANIFESTACOES:
        raise DomainError("Manifestação desconhecida.")
    just = _limpa(justificativa or "") if tipo == "NAO_REALIZADA" else None
    if tipo == "NAO_REALIZADA" and not (15 <= len(just or "") <= 255):
        raise DomainError("Para \"Operação não realizada\" escreva a justificativa (de 15 a 255 caracteres).")
    docs = list(db.scalars(select(NfeDocument).where(NfeDocument.company_id == company.id, NfeDocument.id.in_(ids or [-1]))))
    if not docs:
        raise DomainError("Nenhuma nota escolhida.")
    erros = []
    validos = []
    for d in docs:
        if d.direcao != "ENTRADA" or d.emitente_doc == company.cnpj:
            erros.append(f"NF-e {d.numero}: só o destinatário manifesta (esta nota não foi emitida para a empresa).")
        elif d.modelo != "55":
            erros.append(f"NFC-e {d.numero}: NFC-e não tem manifestação do destinatário.")
        elif d.manifestacao == tipo or (tipo == "CIENCIA" and d.manifestacao):
            erros.append(f"NF-e {d.numero}: já tem a manifestação registrada.")
        elif d.manifestacao in ("CONFIRMADA", "DESCONHECIDA", "NAO_REALIZADA"):
            erros.append(f"NF-e {d.numero}: já tem manifestação conclusiva ({d.manifestacao.lower().replace('_', ' ')}).")
        else:
            validos.append(d)
    s = sync_for(db, company)
    ok = 0
    if validos:
        cert = _certificate(db, company, s)
        signer = certs.signer_for(cert)
        for i in range(0, len(validos), 20):
            grupo = validos[i:i + 20]
            quando = _now() - timedelta(minutes=1)  # dhEvento não pode estar à frente do relógio da SEFAZ
            assinados = []
            for d in grupo:
                xml, ident = _evento_xml(company, s.environment, d.chave, tipo, just, quando)
                signed = signer.sign_sha1(xml.encode("utf-8"), ident).decode("utf-8")
                assinados.append(re.sub(r"^\s*<\?xml[^>]*\?>", "", signed))
            lote = f'<envEvento xmlns="{NS}" versao="1.00"><idLote>{int(time.time() * 1000) % 10**15}</idLote>{"".join(assinados)}</envEvento>'
            try:
                res = _post(signer, URL_EVENTO[s.environment], _soap(lote, WS_EVENTO, None), f"{WS_EVENTO}/nfeRecepcaoEvento")
            except Exception as ex:  # noqa: BLE001
                motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:200]}"
                erros.append(f"Falha de conexão com a SEFAZ ({motivo}).")
                break
            ret = _ret(res.body, "retEnvEvento")
            if res.status != 200 or ret is None:
                erros.append(f"A SEFAZ não respondeu como esperado (HTTP {res.status}): {_fault(res.body)}")
                break
            if _ctxt(ret, "cStat") != "128":
                erros.append(f"A SEFAZ rejeitou o lote ({_ctxt(ret, 'cStat')} - {_ctxt(ret, 'xMotivo')}).")
                break
            por_chave = {}
            for r in ret:
                if isinstance(r.tag, str) and etree.QName(r).localname == "retEvento":
                    inf = _child(r, "infEvento")
                    por_chave[_ctxt(inf, "chNFe")] = inf
            for d in grupo:
                inf = por_chave.get(d.chave)
                cs = _ctxt(inf, "cStat") if inf is not None else None
                if cs in ("135", "136", "573"):  # registrado (573: já estava registrado)
                    codigo, _ = MANIFESTACOES[tipo]
                    _apply_event(d, {"codigo": codigo, "descricao": EVENTOS[codigo], "data": _ctxt(inf, "dhRegEvento") or _now().isoformat(),
                                     "protocolo": _ctxt(inf, "nProt"), "autor": company.cnpj}, company)
                    d.manifestacao = tipo
                    ok += 1
                else:
                    erros.append(f"NF-e {d.numero}: {cs or 'sem resposta'} - {(_ctxt(inf, 'xMotivo') if inf is not None else '') or 'não registrada'}")
        certs.log_use(db, cert, user, "envio", f"Manifestação {tipo}: {ok} nota(s)", company_id=company.id, success=ok > 0)
    audit(db, user, "nfe.manifestar", "company", company.id, company_id=company.id,
          after={"tipo": tipo, "registradas": ok, "notas": [d.chave for d in validos]})
    db.flush()
    return {"registradas": ok, "erros": erros}


# ------------------------------------------------------------------ detalhes

def details(d: NfeDocument) -> dict:
    """Itens, pagamentos, transporte e informações complementares lidos do XML guardado."""
    if not d.completo:
        return {"itens": [], "pagamentos": [], "transporte": None, "informacoes": None, "duplicatas": []}
    doc = _load(d.xml)
    inf = _ln(doc, "infNFe")
    itens = []
    for det in inf:
        if not (isinstance(det.tag, str) and etree.QName(det).localname == "det"):
            continue
        p = _child(det, "prod")
        imp = _child(det, "imposto")
        itens.append({"item": det.get("nItem"), "codigo": _ctxt(p, "cProd"), "descricao": _ctxt(p, "xProd"),
                      "ncm": _ctxt(p, "NCM"), "cfop": _ctxt(p, "CFOP"), "unidade": _ctxt(p, "uCom"),
                      "quantidade": _dec(_ctxt(p, "qCom")), "valor_unitario": _dec(_ctxt(p, "vUnCom")),
                      "valor": _dec(_ctxt(p, "vProd")), "desconto": _dec(_ctxt(p, "vDesc")),
                      "icms": _dec(_txt(_child(imp, "ICMS"), "vICMS")), "ipi": _dec(_txt(_child(imp, "IPI"), "vIPI"))})
    pags = []
    pag = _child(inf, "pag")
    for dp in (pag if pag is not None else []):
        if isinstance(dp.tag, str) and etree.QName(dp).localname == "detPag":
            pags.append({"forma": _ctxt(dp, "tPag"), "valor": _dec(_ctxt(dp, "vPag"))})
    dups = []
    cobr = _child(inf, "cobr")
    for dup in (cobr if cobr is not None else []):
        if isinstance(dup.tag, str) and etree.QName(dup).localname == "dup":
            dups.append({"numero": _ctxt(dup, "nDup"), "vencimento": _ctxt(dup, "dVenc"), "valor": _dec(_ctxt(dup, "vDup"))})
    transp = _child(inf, "transp")
    t = _child(transp, "transporta")
    return {"itens": itens, "pagamentos": pags, "duplicatas": dups,
            "transporte": {"modalidade": _ctxt(transp, "modFrete"), "nome": _ctxt(t, "xNome"), "documento": _doc(t)} if transp is not None else None,
            "informacoes": _txt(_child(inf, "infAdic"), "infCpl")}


def period_summary(rows: list[NfeDocument]) -> dict:
    out = {}
    for dirc in ("ENTRADA", "SAIDA"):
        sel = [d for d in rows if d.direcao == dirc and d.situacao in ("AUTORIZADA", "SEM_PROTOCOLO")]
        out[dirc] = {"quantidade": len(sel), "nfe": sum(1 for d in sel if d.modelo == "55"),
                     "nfce": sum(1 for d in sel if d.modelo == "65"),
                     "valor_total": sum((d.valor_total for d in sel), Decimal("0")),
                     "icms": sum((d.valor_icms or 0 for d in sel), Decimal("0")),
                     "icms_st": sum((d.valor_icms_st or 0 for d in sel), Decimal("0")),
                     "ipi": sum((d.valor_ipi or 0 for d in sel), Decimal("0"))}
    return out

