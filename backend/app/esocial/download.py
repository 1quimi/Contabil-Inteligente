"""Consulta de identificadores e download de eventos do eSocial ("download cirúrgico").

Requisições (assinadas com o certificado do empregador ou do procurador) e leitura dos eventos baixados. A leitura é
tolerante a versões de leiaute (2.5 e S-1.x): procura os campos pelo nome local, sem depender do namespace.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

from app.esocial.eventos import validate

NS_EMPREGADOR = "http://www.esocial.gov.br/schema/consulta/identificadores-eventos/empregador/v1_0_0"
NS_TABELA = "http://www.esocial.gov.br/schema/consulta/identificadores-eventos/tabela/v1_0_0"
NS_TRABALHADOR = "http://www.esocial.gov.br/schema/consulta/identificadores-eventos/trabalhador/v1_0_0"
NS_DOWNLOAD_ID = "http://www.esocial.gov.br/schema/download/solicitacao/id/v1_0_0"
NS_DOWNLOAD_REC = "http://www.esocial.gov.br/schema/download/solicitacao/nrRecibo/v1_0_0"

WS_CONSULTA = "http://www.esocial.gov.br/servicos/empregador/consulta/identificadores-eventos/v1_0_0"
WS_DOWNLOAD = "http://www.esocial.gov.br/servicos/empregador/download/solicitacao/v1_0_0"

URLS = {
    1: {"identificadores": "https://webservices.download.esocial.gov.br/servicos/empregador/dwlcirurgico/WsConsultarIdentificadoresEventos.svc",
        "download": "https://webservices.download.esocial.gov.br/servicos/empregador/dwlcirurgico/WsSolicitarDownloadEventos.svc"},
    2: {"identificadores": "https://webservices.producaorestrita.esocial.gov.br/servicos/empregador/dwlcirurgico/WsConsultarIdentificadoresEventos.svc",
        "download": "https://webservices.producaorestrita.esocial.gov.br/servicos/empregador/dwlcirurgico/WsSolicitarDownloadEventos.svc"},
}

# operação -> (namespace do serviço, parâmetro do corpo SOAP, XSD da requisição)
OPERACOES = {
    "ConsultarIdentificadoresEventosEmpregador": (WS_CONSULTA, "consultaEventosEmpregador",
                                                  "comunicacao/ConsultaIdentificadoresEventosEmpregador-v1_0_0.xsd"),
    "ConsultarIdentificadoresEventosTabela": (WS_CONSULTA, "consultaEventosTabela",
                                              "comunicacao/ConsultaIdentificadoresEventosTabela-v1_0_0.xsd"),
    "ConsultarIdentificadoresEventosTrabalhador": (WS_CONSULTA, "consultaEventosTrabalhador",
                                                   "comunicacao/ConsultaIdentificadoresEventosTrabalhador-v1_0_0.xsd"),
    "SolicitarDownloadEventosPorId": (WS_DOWNLOAD, "solicitacao", "comunicacao/SolicitacaoDownloadEventosPorId-v1_0_0.xsd"),
    "SolicitarDownloadEventosPorNrRecibo": (WS_DOWNLOAD, "solicitacao",
                                            "comunicacao/SolicitacaoDownloadEventosPorNrRecibo-v1_0_0.xsd"),
}
SVC = {WS_CONSULTA: "ServicoConsultarIdentificadoresEventos", WS_DOWNLOAD: "ServicoSolicitarDownloadEventos"}
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)  # XML de terceiros: sem entidades externas
MAX_IDS_DOWNLOAD = 50  # eventos por solicitação de download (manual, seção 7.8.12: id 1..50)

# elemento raiz do evento -> tipo
TIPOS = {
    "evtInfoEmpregador": "S-1000", "evtTabEstab": "S-1005", "evtTabRubrica": "S-1010", "evtTabLotacao": "S-1020",
    "evtRemun": "S-1200", "evtPgtos": "S-1210", "evtReabreEvPer": "S-1298", "evtFechaEvPer": "S-1299",
    "evtAdmissao": "S-2200", "evtAltCadastral": "S-2205", "evtAltContratual": "S-2206", "evtAfastTemp": "S-2230",
    "evtDeslig": "S-2299", "evtTSVInicio": "S-2300", "evtTSVTermino": "S-2399", "evtExclusao": "S-3000",
    "evtCAT": "S-2210", "evtMonit": "S-2220", "evtExpRisco": "S-2240", "evtCdBenPrRP": "S-2400",
}
IMPORTAVEIS = {"S-1000", "S-1005", "S-1010", "S-1020", "S-2200", "S-2206", "S-2230", "S-2299", "S-2300", "S-2399", "S-1200",
               "S-1210", "S-1299"}


def action(op: str) -> str:
    ns = OPERACOES[op][0]
    return f"{ns}/{SVC[ns]}/{op}"


def _req(ns: str, outer: str, emp: dict, inner_tag: str, children: list[tuple[str, str]]) -> bytes:
    root = etree.Element(f"{{{ns}}}eSocial", nsmap={None: ns})
    o = etree.SubElement(root, f"{{{ns}}}{outer}")
    ide = etree.SubElement(o, f"{{{ns}}}ideEmpregador")
    etree.SubElement(ide, f"{{{ns}}}tpInsc").text = str(emp["tpInsc"])
    etree.SubElement(ide, f"{{{ns}}}nrInsc").text = emp["nrInsc"]
    inner = etree.SubElement(o, f"{{{ns}}}{inner_tag}")
    for tag, val in children:
        if val is not None:
            etree.SubElement(inner, f"{{{ns}}}{tag}").text = val
    return etree.tostring(root, encoding="UTF-8")


def _dt(v: datetime | date) -> str:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M:%S")
    return f"{v:%Y-%m-%d}T00:00:00"


def consulta_empregador(emp: dict, tp_evt: str, per_apur: str) -> bytes:
    return _req(NS_EMPREGADOR, "consultaIdentificadoresEvts", emp, "consultaEvtsEmpregador",
                [("tpEvt", tp_evt), ("perApur", per_apur)])


def consulta_tabela(emp: dict, tp_evt: str, dt_ini: datetime | None = None, dt_fim: datetime | None = None) -> bytes:
    return _req(NS_TABELA, "consultaIdentificadoresEvts", emp, "consultaEvtsTabela",
                [("tpEvt", tp_evt), ("dtIni", _dt(dt_ini) if dt_ini else None), ("dtFim", _dt(dt_fim) if dt_fim else None)])


def consulta_trabalhador(emp: dict, cpf: str, dt_ini: datetime | date, dt_fim: datetime | date) -> bytes:
    return _req(NS_TRABALHADOR, "consultaIdentificadoresEvts", emp, "consultaEvtsTrabalhador",
                [("cpfTrab", cpf), ("dtIni", _dt(dt_ini)), ("dtFim", _dt(dt_fim))])


def download_por_id(emp: dict, ids: list[str]) -> bytes:
    ns = NS_DOWNLOAD_ID
    root = etree.Element(f"{{{ns}}}eSocial", nsmap={None: ns})
    d = etree.SubElement(root, f"{{{ns}}}download")
    ide = etree.SubElement(d, f"{{{ns}}}ideEmpregador")
    etree.SubElement(ide, f"{{{ns}}}tpInsc").text = str(emp["tpInsc"])
    etree.SubElement(ide, f"{{{ns}}}nrInsc").text = emp["nrInsc"]
    s = etree.SubElement(d, f"{{{ns}}}solicDownloadEvtsPorId")
    for i in ids:
        etree.SubElement(s, f"{{{ns}}}id").text = i
    return etree.tostring(root, encoding="UTF-8")


def validate_request(op: str, signed_xml: bytes) -> list[str]:
    return validate(signed_xml, OPERACOES[op][2])


# ------------------------------------------------------------------ respostas

def _ln(el, name):
    r = el.xpath(f".//*[local-name()='{name}']")
    return r[0] if r else None


def txt(el, *path: str) -> str | None:
    """Texto do primeiro elemento que casa com o caminho de nomes locais (descendentes, em ordem)."""
    cur = el
    for name in path:
        if cur is None:
            return None
        cur = _ln(cur, name)
    return cur.text.strip() if cur is not None and cur.text and cur.text.strip() else None


def all_ln(el, name) -> list:
    return el.xpath(f".//*[local-name()='{name}']")


def parse_soap(text: str):
    try:
        return etree.fromstring(text.encode("utf-8"), parser=PARSER)
    except etree.XMLSyntaxError:
        return None


def parse_identificadores(root) -> dict:
    """Retorno da consulta: status, total e até 50 identificadores (id, recibo)."""
    ret = _ln(root, "retornoConsultaIdentificadoresEvts")
    if ret is None:
        raise ValueError("Resposta da consulta sem retornoConsultaIdentificadoresEvts.")
    status = _ln(ret, "status")
    out = {"codigo": txt(status, "cdResposta"), "mensagem": txt(status, "descResposta"), "total": 0, "ultimo": None, "eventos": []}
    tot = txt(ret, "qtdeTotEvtsConsulta")
    out["total"] = int(tot) if tot and tot.isdigit() else 0
    out["ultimo"] = txt(ret, "dhUltimoEvtRetornado")
    for i in all_ln(ret, "identificadorEvt"):
        out["eventos"].append({"id": txt(i, "id"), "recibo": txt(i, "nrRec")})
    return out


def parse_download(root) -> dict:
    """Retorno do download: status geral e, por arquivo, o XML do evento e o recibo."""
    d = None
    for el in all_ln(root, "download"):
        if _ln(el, "status") is not None:
            d = el
            break
    if d is None:
        raise ValueError("Resposta do download sem o elemento download.")
    status = _ln(d, "status")
    out = {"codigo": txt(status, "cdResposta"), "mensagem": txt(status, "descResposta"), "arquivos": []}
    for a in all_ln(d, "arquivo"):
        st = _ln(a, "status")
        evt, rec = _ln(a, "evt"), _ln(a, "rec")
        item = {"codigo": txt(st, "cdResposta"), "mensagem": txt(st, "descResposta"), "id": evt.get("Id") if evt is not None else None,
                "xml": None, "recibo": rec.get("nrRec") if rec is not None else None}
        if evt is not None and len(evt):
            item["xml"] = etree.tostring(evt[0], encoding="unicode")
        if item["recibo"] is None and rec is not None:
            item["recibo"] = txt(rec, "nrRecibo")
        out["arquivos"].append(item)
    return out


# ------------------------------------------------------------------ eventos

def event_root(doc):
    """Elemento evtXxx do documento (o primeiro com Id e nome conhecido)."""
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        name = etree.QName(el).localname
        if name in TIPOS and el.get("Id"):
            return el
    return None


def split_file(data: bytes) -> list[dict]:
    """Eventos contidos num arquivo XML: evento avulso, evento com retorno (recibo), lote ou retorno de download."""
    try:
        doc = etree.fromstring(data, parser=PARSER)
    except etree.XMLSyntaxError as ex:
        raise ValueError(f"XML inválido: {ex}")
    out, seen = [], set()
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        name = etree.QName(el).localname
        if name in TIPOS and el.get("Id") and el.get("Id") not in seen:
            seen.add(el.get("Id"))
            container = el.getparent() if el.getparent() is not None and etree.QName(el.getparent()).localname == "eSocial" else el
            recibo = None
            # recibo guardado junto do evento (mesmo <arquivo>, <evento> ou documento): sobe enquanto o escopo tiver só este evento
            scope = container
            while scope is not None and recibo is None:
                if sum(1 for x in scope.iter() if isinstance(x.tag, str) and etree.QName(x).localname in TIPOS and x.get("Id")) > 1:
                    break
                for r in all_ln(scope, "nrRecibo") + all_ln(scope, "rec"):
                    v = r.get("nrRec") if etree.QName(r).localname == "rec" else (r.text or "").strip()
                    if v:
                        recibo = v
                        break
                scope = scope.getparent()
            out.append({"id": el.get("Id"), "tipo": TIPOS[name], "xml": etree.tostring(container, encoding="unicode"), "recibo": recibo})
    return out


def d(v: str | None) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v[:10])
    except ValueError:
        return None


def dec(v: str | None) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(v.replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None


def read_event(xml: str) -> dict:
    """Campos usados na importação, por tipo de evento."""
    doc = etree.fromstring(xml.encode("utf-8"), parser=PARSER)
    ev = event_root(doc)
    if ev is None:
        raise ValueError("Evento do eSocial não encontrado no XML.")
    tipo = TIPOS[etree.QName(ev).localname]
    r: dict = {"tipo": tipo, "id": ev.get("Id"), "exclusao": _ln(ev, "exclusao") is not None,
               "empregador": txt(ev, "ideEmpregador", "nrInsc")}
    if tipo == "S-1000":
        r.update(ini_valid=txt(ev, "iniValid"), class_trib=txt(ev, "classTrib"), ind_des_folha=txt(ev, "indDesFolha"),
                 ind_opt_reg_eletron=txt(ev, "indOptRegEletron"))
    elif tipo == "S-1005":
        r.update(nr_insc=txt(ev, "ideEstab", "nrInsc"), cnae=txt(ev, "cnaePrep"), rat=txt(ev, "aliqRat"), fap=txt(ev, "fap"))
    elif tipo == "S-1010":
        r.update(cod=txt(ev, "codRubr"), tabela=txt(ev, "ideTabRubr"), descricao=txt(ev, "dscRubr"), natureza=txt(ev, "natRubr"),
                 tp=txt(ev, "tpRubr"), cp=txt(ev, "codIncCP"), irrf=txt(ev, "codIncIRRF"), fgts=txt(ev, "codIncFGTS"),
                 ini_valid=txt(ev, "iniValid"))
    elif tipo == "S-1020":
        r.update(cod=txt(ev, "codLotacao"), fpas=txt(ev, "fpas"), cod_tercs=txt(ev, "codTercs"), ini_valid=txt(ev, "iniValid"))
    elif tipo == "S-2200":
        t = _ln(ev, "trabalhador")
        end = _ln(t, "endereco") if t is not None else None
        ct = _ln(ev, "infoContrato")
        r.update(
            cpf=txt(ev, "cpfTrab"), nome=txt(ev, "nmTrab"), sexo=txt(ev, "sexo"), raca_cor=txt(ev, "racaCor"), est_civ=txt(ev, "estCiv"),
            grau_instr=txt(ev, "grauInstr"), nascimento=d(txt(ev, "dtNascto")), pais_nascto=txt(ev, "paisNascto"),
            pais_nac=txt(ev, "paisNac"), matricula=txt(ev, "vinculo", "matricula") or txt(ev, "matricula"),
            admissao=d(txt(ev, "dtAdm")), cargo=txt(ct, "nmCargo") if ct is not None else None,
            cbo=txt(ct, "CBOCargo") if ct is not None else None, cod_categ=txt(ev, "codCateg"),
            salario=dec(txt(ct, "vrSalFx")) if ct is not None else None, und_salario=txt(ct, "undSalFixo") if ct is not None else None,
            tp_contr=txt(ev, "tpContr"), dt_term=d(txt(ev, "dtTerm")), qtd_hrs_sem=dec(txt(ev, "qtdHrsSem")),
            tp_jornada=txt(ev, "tpJornada"), dsc_jorn=txt(ev, "dscJorn"), email=txt(ev, "emailPrinc"), telefone=txt(ev, "fonePrinc"),
            cnpj_sindicato=txt(ev, "cnpjSindCategProf"), data_base=txt(ev, "dtBase"),
            endereco={"logradouro": txt(end, "dscLograd"), "numero": txt(end, "nrLograd"), "complemento": txt(end, "complemento"),
                      "bairro": txt(end, "bairro"), "cep": txt(end, "cep"), "cod_municipio": txt(end, "codMunic"),
                      "uf": txt(end, "uf")} if end is not None else {},
            dependentes=[{"tp_dep": txt(x, "tpDep"), "nome": txt(x, "nmDep"), "nascimento": d(txt(x, "dtNascto")),
                          "cpf": txt(x, "cpfDep"), "irrf": txt(x, "depIRRF") == "S"} for x in all_ln(ev, "dependente")],
        )
    elif tipo == "S-2206":
        ct = _ln(ev, "infoContrato")
        r.update(cpf=txt(ev, "cpfTrab"), matricula=txt(ev, "matricula"), data=d(txt(ev, "dtAlteracao")),
                 cargo=txt(ct, "nmCargo") if ct is not None else None, cbo=txt(ct, "CBOCargo") if ct is not None else None,
                 salario=dec(txt(ct, "vrSalFx")) if ct is not None else None, und_salario=txt(ct, "undSalFixo") if ct is not None else None,
                 qtd_hrs_sem=dec(txt(ev, "qtdHrsSem")), descricao=txt(ev, "dscAlt"),
                 cnpj_sindicato=txt(ev, "cnpjSindCategProf"), data_base=txt(ev, "dtBase"))
    elif tipo == "S-2230":
        r.update(cpf=txt(ev, "cpfTrab"), matricula=txt(ev, "matricula"), inicio=d(txt(ev, "dtIniAfast")),
                 motivo=txt(ev, "codMotAfast"), fim=d(txt(ev, "dtTermAfast")), observacao=txt(ev, "observacao"))
    elif tipo == "S-2299":
        r.update(cpf=txt(ev, "cpfTrab"), matricula=txt(ev, "matricula"), motivo=txt(ev, "mtvDeslig"), data=d(txt(ev, "dtDeslig")))
    elif tipo == "S-2300":
        cf = _ln(ev, "cargoFuncao")
        rm = _ln(ev, "remuneracao")
        r.update(cpf=txt(ev, "cpfTrab"), nome=txt(ev, "nmTrab"), sexo=txt(ev, "sexo"), raca_cor=txt(ev, "racaCor"),
                 est_civ=txt(ev, "estCiv"), grau_instr=txt(ev, "grauInstr"), nascimento=d(txt(ev, "dtNascto")),
                 matricula=txt(ev, "matricula"), cod_categ=txt(ev, "codCateg"), inicio=d(txt(ev, "dtInicio")),
                 cargo=(txt(cf, "nmCargo") or txt(cf, "nmFuncao")) if cf is not None else None,
                 cbo=(txt(cf, "CBOCargo") or txt(cf, "CBOFuncao")) if cf is not None else None,
                 salario=dec(txt(rm, "vrSalFx")) if rm is not None else None,
                 und_salario=txt(rm, "undSalFixo") if rm is not None else None,
                 email=txt(ev, "emailPrinc"), telefone=txt(ev, "fonePrinc"))
    elif tipo == "S-2399":
        r.update(cpf=txt(ev, "cpfTrab"), matricula=txt(ev, "matricula"), cod_categ=txt(ev, "codCateg"), data=d(txt(ev, "dtTerm")))
    elif tipo == "S-1200":
        devs = []
        for dm in all_ln(ev, "dmDev"):
            itens = [{"codigo": txt(i, "codRubr"), "tabela": txt(i, "ideTabRubr"), "qtd": txt(i, "qtdRubr"),
                      "valor": txt(i, "vrRubr")} for i in all_ln(dm, "itensRemun")]
            devs.append({"id": txt(dm, "ideDmDev"), "categoria": txt(dm, "codCateg"), "itens": itens,
                         "matricula": txt(dm, "matricula"), "cbo": txt(dm, "codCBO")})
        r.update(cpf=txt(ev, "ideTrabalhador", "cpfTrab"), periodo=txt(ev, "ideEvento", "perApur"), nome=txt(ev, "nmTrab"),
                 nascimento=d(txt(ev, "dtNascto")), demonstrativos=devs)
    elif tipo == "S-1210":
        pags = [{"data": txt(p, "dtPgto"), "tipo": txt(p, "tpPgto"), "referencia": txt(p, "perRef"), "dm_dev": txt(p, "ideDmDev"),
                 "liquido": txt(p, "vrLiq")} for p in all_ln(ev, "infoPgto")]
        r.update(cpf=txt(ev, "cpfBenef"), periodo=txt(ev, "ideEvento", "perApur"), pagamentos=pags)
    elif tipo == "S-1299":
        r.update(periodo=txt(ev, "ideEvento", "perApur"))
    return r
