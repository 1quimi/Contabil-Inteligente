"""NFS-e do padrão nacional: distribuição pelo Ambiente de Dados Nacional (ADN) e leitura de arquivos XML.

API do contribuinte (manual "APIs ADN - Contribuintes", gov.br/nfse):
  GET {base}/contribuintes/DFe/{NSU}?cnpjConsulta={CNPJ}&lote=true, com TLS mútuo e o certificado ICP-Brasil da empresa
  (o ADN aceita certificado com a mesma raiz de CNPJ da empresa consultada).
  Resposta JSON: StatusProcessamento (DOCUMENTOS_LOCALIZADOS, NENHUM_DOCUMENTO_LOCALIZADO, REJEICAO), LoteDFe[] (NSU,
  ChaveAcesso, TipoDocumento, TipoEvento, ArquivoXml em gzip + base64, DataHoraGeracao), Alertas e Erros.
  Até 50 documentos por consulta; HTTP 404 = nada novo; HTTP 429 = limite de consultas excedido.

A consulta não altera nada no ADN. As notas guardadas alimentam o faturamento do Fator R e geram os lançamentos
contábeis e os títulos no financeiro (veja nfse_contabil).
"""
from __future__ import annotations

import base64
import gzip
import io
import json
import re
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Certificate, Company, NfseDocument, NfseSync, User
from app.services import certificates as certs
from app.services.common import DomainError, audit, only_digits

BASES = {1: "https://adn.nfse.gov.br", 2: "https://adn.producaorestrita.nfse.gov.br"}
AMBIENTES = {1: "Produção", 2: "Produção restrita (testes)"}
# Eventos que tiram a nota do faturamento: cancelamento, cancelamento por substituição, cancelamento deferido em análise
# fiscal e cancelamento de ofício.
CANCELAMENTOS = {"101101": "CANCELADA", "105102": "SUBSTITUIDA", "105104": "CANCELADA", "305101": "CANCELADA"}
EVENTOS = {"101101": "Cancelamento", "105102": "Cancelamento por substituição", "101103": "Solicitação de análise fiscal para cancelamento",
           "105104": "Cancelamento deferido por análise fiscal", "105105": "Cancelamento indeferido por análise fiscal",
           "305101": "Cancelamento de ofício"}
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
LOTE = 50
MAX_CONSULTAS = 40  # por clique; o restante continua na próxima sincronização
TEMPO_MAX = 110  # segundos por clique
ESPERA_429 = timedelta(hours=1)
MAX_ZIP = 50 * 1024 * 1024
MAX_DESCOMPACTADO = 300 * 1024 * 1024


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


def _txt(el, name) -> str | None:
    e = _ln(el, name)
    return (e.text or "").strip() or None if e is not None else None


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
    for tag in ("CNPJ", "CPF", "NIF"):
        c = _child(el, tag)
        if c is not None and (c.text or "").strip():
            return only_digits(c.text) or c.text.strip()[:14]
    return None


def _dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.strip())
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone(timedelta(hours=-3)))


def parse(xml: str) -> dict:
    """NFS-e (infNFSe) ou evento (pedRegEvento) do padrão nacional."""
    try:
        doc = etree.fromstring(xml.encode("utf-8"), parser=PARSER)
    except etree.XMLSyntaxError as ex:
        raise DomainError(f"XML inválido: {ex}") from None
    inf = _ln(doc, "infNFSe") if etree.QName(doc).localname != "infNFSe" else doc
    if inf is not None:
        dps = _ln(inf, "infDPS")
        val = _child(inf, "valores")
        chave = (inf.get("Id") or "")
        chave = chave[3:] if chave.startswith("NFS") else chave
        emit = _child(inf, "emit")
        prest = _ln(dps, "prest")
        toma = _ln(dps, "toma")
        dcomp = _txt(dps, "dCompet")
        return {
            "tipo": "NFSE", "chave": only_digits(chave) or None, "numero": _txt(inf, "nNFSe"),
            "emissao": _dt(_txt(dps, "dhEmi") or _txt(inf, "dhProc")),
            "competencia": date.fromisoformat(dcomp[:10]) if dcomp else None,
            "valor_servicos": _dec(_txt(_ln(dps, "vServPrest"), "vServ") or _txt(dps, "vServ")) or Decimal("0"),
            "valor_liquido": _dec(_txt(val, "vLiq")), "valor_iss": _dec(_txt(val, "vISSQN")),
            "emitente_doc": _doc(emit) or _doc(prest), "emitente_nome": _txt(emit, "xNome") or _txt(prest, "xNome"),
            "tomador_doc": _doc(toma), "tomador_nome": _txt(toma, "xNome"),
            "municipio": _txt(inf, "cLocIncid") or _txt(dps, "cLocPrestacao"),
            "descricao": _txt(dps, "xDescServ"),
        }
    ped = _ln(doc, "infPedReg")
    if ped is not None:
        code = next((etree.QName(c).localname[1:] for c in ped if isinstance(c.tag, str)
                     and re.fullmatch(r"e\d{6}", etree.QName(c).localname)), None)
        return {"tipo": "EVENTO", "chave": only_digits(_txt(ped, "chNFSe")) or None, "codigo": code,
                "data": _txt(ped, "dhEvento"), "descricao": EVENTOS.get(code or "", f"Evento {code}")}
    raise DomainError("O arquivo não é uma NFS-e do padrão nacional (nem um evento de NFS-e).")


# ------------------------------------------------------------------ armazenamento

def sync_for(db: Session, company: Company) -> NfseSync:
    s = db.get(NfseSync, company.id)
    if s is None:
        s = NfseSync(company_id=company.id, environment=1, ult_nsu=0, status="NUNCA", data={})
        db.add(s)
        db.flush()
    return s


def _apply_event(d: NfseDocument, ev: dict) -> None:
    if any(e.get("codigo") == ev.get("codigo") and e.get("data") == ev.get("data") for e in d.eventos or []):
        return
    d.eventos = [*(d.eventos or []), {k: ev.get(k) for k in ("codigo", "descricao", "data", "nsu")}]
    if ev.get("codigo") in CANCELAMENTOS:
        d.situacao = CANCELAMENTOS[ev["codigo"]]


def _fill(d: NfseDocument, info: dict) -> None:
    """Campos da nota lidos do XML (número, datas, valores, partes, descrição)."""
    d.numero = (info["numero"] or "")[:20] or None
    d.emissao = info["emissao"]
    d.competencia = info["competencia"] or (info["emissao"].date() if info["emissao"] else None)
    d.valor_servicos, d.valor_liquido, d.valor_iss = info["valor_servicos"], info["valor_liquido"], info["valor_iss"]
    d.emitente_doc = info["emitente_doc"]
    d.emitente_nome = (info["emitente_nome"] or "")[:200] or None
    d.tomador_doc = (info["tomador_doc"] or "")[:14] or None
    d.tomador_nome = (info["tomador_nome"] or "")[:200] or None
    d.municipio = (info["municipio"] or "")[:7] or None
    d.descricao = (info["descricao"] or "")[:500] or None


def refresh(company: Company, d: NfseDocument) -> None:
    """Relê o XML guardado da nota e atualiza os campos (a chave, a situação e os eventos ficam como estão)."""
    info = parse(d.xml)
    if info["tipo"] != "NFSE" or info.get("chave") != d.chave:
        raise DomainError("O XML guardado não corresponde a esta nota.")
    _fill(d, info)
    d.direcao = ("EMITIDA" if info["emitente_doc"] == company.cnpj else
                 "RECEBIDA" if info["tomador_doc"] == company.cnpj else "TERCEIRO")


def store(db: Session, company: Company, user: User | None, xml: str, nsu: int | None, origem: str) -> str:
    """Guarda uma NFS-e ou aplica um evento. Devolve NOVA, EXISTENTE, EVENTO, EVENTO_PENDENTE ou OUTRA_EMPRESA."""
    info = parse(xml)
    if not info.get("chave"):
        raise DomainError("Documento sem chave de acesso.")
    s = sync_for(db, company)
    if info["tipo"] == "EVENTO":
        ev = {**info, "nsu": nsu}
        d = db.scalar(select(NfseDocument).where(NfseDocument.company_id == company.id, NfseDocument.chave == info["chave"]))
        if d is None:  # o evento pode chegar antes da nota: fica guardado até ela chegar
            pend = dict((s.data or {}).get("eventos_pendentes") or {})
            pend[info["chave"]] = [*pend.get(info["chave"], []), {k: ev.get(k) for k in ("codigo", "descricao", "data", "nsu")}]
            s.data = {**(s.data or {}), "eventos_pendentes": pend}
            return "EVENTO_PENDENTE"
        antes = d.situacao
        _apply_event(d, ev)
        if antes == "NORMAL" and d.situacao != "NORMAL":
            from app.services import nfse_contabil
            nfse_contabil.on_cancel(db, company, user, d)
        return "EVENTO"
    if db.scalar(select(NfseDocument.id).where(NfseDocument.company_id == company.id, NfseDocument.chave == info["chave"])):
        return "EXISTENTE"
    direcao = ("EMITIDA" if info["emitente_doc"] == company.cnpj else
               "RECEBIDA" if info["tomador_doc"] == company.cnpj else "TERCEIRO")
    if direcao == "TERCEIRO" and origem == "ARQUIVO":
        return "OUTRA_EMPRESA"
    d = NfseDocument(company_id=company.id, chave=info["chave"][:60], nsu=nsu, origem=origem, direcao=direcao,
                     situacao="NORMAL", eventos=[], xml=xml, created_by=user.id if user else None)
    _fill(d, info)
    db.add(d)
    pend = dict((s.data or {}).get("eventos_pendentes") or {})
    for ev in pend.pop(info["chave"], []):
        _apply_event(d, ev)
    s.data = {**(s.data or {}), "eventos_pendentes": pend}
    db.flush()
    from app.services import nfse_contabil
    nfse_contabil.post(db, company, user, d)
    return "NOVA"


def read_files(db: Session, company: Company, user: User, files: list[tuple[str, bytes]]) -> dict:
    """XMLs de NFS-e do padrão nacional (avulsos ou em .zip), por exemplo baixados do Emissor Nacional."""
    res = {"novas": 0, "existentes": 0, "eventos": 0, "outra_empresa": 0, "erros": []}

    def one(name: str, data: bytes):
        try:
            r = store(db, company, user, data.decode("utf-8-sig"), None, "ARQUIVO")
        except (DomainError, UnicodeDecodeError) as ex:
            res["erros"].append(f"{name}: {ex.message if isinstance(ex, DomainError) else 'arquivo não está em UTF-8'}")
            return
        key = {"NOVA": "novas", "EXISTENTE": "existentes", "EVENTO": "eventos", "EVENTO_PENDENTE": "eventos",
               "OUTRA_EMPRESA": "outra_empresa"}[r]
        res[key] += 1

    for name, data in files:
        if name.lower().endswith(".zip"):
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
        else:
            one(name, data)
    audit(db, user, "nfse.importar_arquivos", "company", company.id, company_id=company.id,
          after={k: v for k, v in res.items() if k != "erros"})
    return res


# ------------------------------------------------------------------ distribuição pelo ADN

def _errors(body: dict) -> str:
    out = []
    for e in (body.get("Erros") or []) + (body.get("Alertas") or []):
        if isinstance(e, dict):
            out.append(" - ".join(str(v) for v in e.values() if v))
        else:
            out.append(str(e))
    return "; ".join(out)[:400]


def _certificate(db: Session, company: Company, s: NfseSync) -> Certificate:
    from app.services import esocial as es
    from app.models import NfseEmitConfig
    emit_cfg = db.get(NfseEmitConfig, company.id)
    cid = s.certificate_id or es.config_for(db, company).certificate_id or (emit_cfg.certificate_id if emit_cfg else None)
    cert = db.get(Certificate, cid) if cid else None
    from app.services import certificates as certs
    if not certs.usable_by(cert, company):
        cert = certs.own_certificate(db, company)  # nenhum escolhido: o e-CNPJ da própria empresa
    if cert is None:
        raise DomainError("Escolha o certificado A1 da empresa para consultar as NFS-e no Ambiente Nacional.")
    if cert.holder_doc and len(cert.holder_doc) == 14 and cert.holder_doc[:8] != company.cnpj[:8]:
        raise DomainError("O Ambiente Nacional da NFS-e só aceita o certificado da própria empresa (mesma raiz de CNPJ). "
                          f"O certificado escolhido é de {cert.holder_name}.")
    if cert.holder_doc and len(cert.holder_doc) == 11:
        raise DomainError("O certificado escolhido é de pessoa física (e-CPF). Para as NFS-e use o e-CNPJ da empresa.")
    return cert


def synchronize(db: Session, company: Company, user: User | None, *, clock=time.monotonic) -> dict:
    """Busca no ADN os documentos novos (a partir do último NSU lido), até 50 por consulta."""
    s = sync_for(db, company)
    if s.next_allowed_at and s.next_allowed_at > _now():
        raise DomainError(f"O Ambiente Nacional limitou as consultas. Tente de novo após {s.next_allowed_at.astimezone(timezone(timedelta(hours=-3))):%H:%M}.",
                          status_code=429)
    cert = _certificate(db, company, s)
    signer = certs.signer_for(cert)
    ca = get_settings().nfse_ca_bundle or get_settings().esocial_ca_bundle or None
    counts = {"novas": 0, "existentes": 0, "eventos": 0, "consultas": 0, "erros": []}
    start, done, conn_fail = clock(), False, False
    s.last_run_at, s.updated_by = _now(), user.id if user else None
    while counts["consultas"] < MAX_CONSULTAS and clock() - start < TEMPO_MAX:
        url = f"{BASES[s.environment]}/contribuintes/DFe/{s.ult_nsu}?cnpjConsulta={company.cnpj}&lote=true"
        counts["consultas"] += 1
        try:
            res = signer.get(url, ca)
        except Exception as ex:  # rede, TLS, Windows
            motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:200]}"
            s.status, s.message = "ERRO", f"Falha de conexão com o Ambiente Nacional ({motivo})"[:500]
            certs.log_use(db, cert, user, "consulta", f"NFS-e nacional: falha de conexão ({type(ex).__name__})",
                          company_id=company.id, success=False)
            conn_fail = True
            break
        try:
            body = json.loads(res.body) if res.body.strip() else {}
        except ValueError:
            body = {}
        status = body.get("StatusProcessamento") if isinstance(body, dict) else None
        if res.status == 429:
            s.status, s.next_allowed_at = "AGUARDANDO", _now() + ESPERA_429
            s.message = "O Ambiente Nacional limitou as consultas (muitas em pouco tempo). A busca continua de onde parou na próxima tentativa."
            break
        if res.status == 404 or status == "NENHUM_DOCUMENTO_LOCALIZADO":
            done = True
            break
        if res.status in (401, 403):
            s.status, s.message = "ERRO", ("O Ambiente Nacional recusou o certificado (HTTP {}). Confira se é o e-CNPJ da empresa e se está "
                                           "dentro da validade.").format(res.status)
            break
        if res.status != 200 or status == "REJEICAO" or not isinstance(body, dict):
            s.status = "ERRO"
            s.message = (f"O Ambiente Nacional rejeitou a consulta (HTTP {res.status})"
                         + (f": {_errors(body)}" if isinstance(body, dict) and _errors(body) else "."))[:500]
            break
        lote = body.get("LoteDFe") or []
        top = s.ult_nsu
        for item in lote:
            nsu = int(item.get("NSU") or 0)
            try:
                xml = gzip.decompress(base64.b64decode(item.get("ArquivoXml") or "")).decode("utf-8-sig")
                r = store(db, company, user, xml, nsu, "ADN")
                counts[{"NOVA": "novas", "EXISTENTE": "existentes"}.get(r, "eventos")] += 1
            except Exception as ex:  # noqa: BLE001 - um documento ilegível não impede os demais
                counts["erros"].append(f"NSU {nsu}: {ex.message if isinstance(ex, DomainError) else type(ex).__name__}")
            top = max(top, nsu)
        db.flush()
        if top <= s.ult_nsu:  # nenhum NSU novo: fim da fila
            done = True
            break
        s.ult_nsu = top
        if len(lote) < LOTE:
            done = True
            break
    else:
        s.status, s.message = "OK", "Ainda há documentos no Ambiente Nacional: clique em Buscar de novo para continuar."
    if done:
        s.status, s.message, s.next_allowed_at = "OK", "Tudo em dia com o Ambiente Nacional.", None
    if not conn_fail:
        certs.log_use(db, cert, user, "consulta", f"NFS-e nacional: {counts['novas']} nota(s) e {counts['eventos']} evento(s)",
                      company_id=company.id, success=s.status != "ERRO")
    log = [*((s.data or {}).get("log") or [])][-29:] + [{"em": _now().isoformat(), "situacao": s.status, "mensagem": s.message,
                                                         **{k: v for k, v in counts.items() if k != "erros"}}]
    s.data = {**(s.data or {}), "log": log}
    if user is not None:
        audit(db, user, "nfse.buscar", "company", company.id, company_id=company.id,
              after={"ultimo_nsu": s.ult_nsu, "situacao": s.status, **{k: v for k, v in counts.items() if k != "erros"}})
    return {**counts, "situacao": s.status, "mensagem": s.message, "ultimo_nsu": s.ult_nsu, "concluido": done}


# ------------------------------------------------------------------ consultas

def monthly_revenue(db: Session, company: Company, first: date, last: date) -> dict[date, Decimal]:
    """Serviços prestados (NFS-e emitidas e não canceladas) por competência."""
    out: dict[date, Decimal] = {}
    for d in db.scalars(select(NfseDocument).where(NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA",
                                                   NfseDocument.situacao == "NORMAL", NfseDocument.competencia >= first,
                                                   NfseDocument.competencia <= last)):
        k = d.competencia.replace(day=1)
        out[k] = out.get(k, Decimal("0")) + d.valor_servicos
    return out


# ------------------------------------------------------------------ DANFSe (PDF oficial)

def _environment_of(xml: str, default: int) -> int:
    try:
        amb = _txt(etree.fromstring(xml.encode("utf-8"), parser=PARSER), "tpAmb")
    except etree.XMLSyntaxError:
        amb = None
    return int(amb) if amb in ("1", "2") else default


def danfse_pdf(db: Session, company: Company, user: User | None, doc: NfseDocument) -> tuple[bytes, str]:
    """PDF da nota: o DANFSe oficial do Ambiente Nacional; se o serviço falhar, o gerado pelo sistema a partir do XML
    autorizado. Devolve (pdf, origem), com origem OFICIAL ou SISTEMA."""
    from app.services import danfse as local
    try:
        return danfse(db, company, user, doc), "OFICIAL"
    except DomainError as ex:  # serviço fora do ar, nota não encontrada lá ou sem certificado: usa o XML autorizado
        pdf = local.render(doc.xml, doc.situacao)
        audit(db, user, "nfse.danfse_local", "nfse_document", doc.id, company_id=company.id,
              after={"motivo": ex.message[:300]})
        return pdf, "SISTEMA"


def danfse(db: Session, company: Company, user: User | None, doc: NfseDocument) -> bytes:
    """Baixa do Ambiente Nacional o DANFSe (PDF oficial) da nota, com o certificado da empresa: GET {ADN}/danfse/{chave}."""
    s = sync_for(db, company)
    cert = _certificate(db, company, s)
    signer = certs.signer_for(cert)
    ca = get_settings().nfse_ca_bundle or get_settings().esocial_ca_bundle or None
    url = f"{BASES[_environment_of(doc.xml, s.environment)]}/danfse/{doc.chave}"
    try:
        res = signer.get_binary(url, ca)
    except Exception as ex:  # rede, TLS, Windows
        motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:200]}"
        raise DomainError(f"Não foi possível baixar o PDF no Ambiente Nacional ({motivo}).", status_code=503) from None
    certs.log_use(db, cert, user, "consulta", f"DANFSe {doc.chave}: HTTP {res.status}", company_id=company.id,
                  success=res.status == 200)
    if res.status == 200 and res.content[:5] == b"%PDF-":
        return res.content
    detalhe = ""
    try:
        detalhe = _errors(json.loads(res.content.decode("utf-8", "replace") or "{}"))
    except ValueError:
        detalhe = re.sub(r"<[^>]+>", " ", res.content[:300].decode("utf-8", "replace"))
        detalhe = " ".join(detalhe.split())[:200]
    if res.status == 404:
        raise DomainError("O Ambiente Nacional não encontrou o PDF desta nota" + (f": {detalhe}" if detalhe else ".")
                          , status_code=404)
    raise DomainError(f"O Ambiente Nacional não devolveu o PDF (HTTP {res.status}){': ' + detalhe if detalhe else ''}.",
                      status_code=502)
