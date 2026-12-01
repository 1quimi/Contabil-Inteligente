"""Montagem dos XML dos eventos do eSocial (leiaute S-1.3) e dos lotes, com validação pelos XSD oficiais.

Funções puras: recebem dicionários já preparados (ver app/services/esocial.py) e devolvem bytes. Os XSD ficam em
app/esocial/xsd (pacote oficial de leiautes S-1.3 e de comunicação v1.5.0).
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree

VERSAO = "v_S_01_03_00"
VER_PROC = "ContabilInteligente1"  # verProc (até 20 caracteres)
XSD_DIR = Path(__file__).resolve().parent / "xsd"
NS_LOTE = "http://www.esocial.gov.br/schema/lote/eventos/envio/v1_1_1"
NS_CONSULTA = "http://www.esocial.gov.br/schema/lote/eventos/envio/consulta/retornoProcessamento/v1_0_0"

# tipo -> (elemento raiz, arquivo XSD, grupo do lote: 1 tabelas, 2 não periódicos, 3 periódicos)
EVENTOS = {
    "S-1000": ("evtInfoEmpregador", 1), "S-1005": ("evtTabEstab", 1), "S-1010": ("evtTabRubrica", 1),
    "S-1020": ("evtTabLotacao", 1), "S-2200": ("evtAdmissao", 2), "S-2206": ("evtAltContratual", 2),
    "S-2230": ("evtAfastTemp", 2), "S-2299": ("evtDeslig", 2), "S-1200": ("evtRemun", 3), "S-1210": ("evtPgtos", 3),
    "S-1299": ("evtFechaEvPer", 3),
}
NOMES = {
    "S-1000": "Informações do empregador", "S-1005": "Estabelecimentos", "S-1010": "Rubricas", "S-1020": "Lotações tributárias",
    "S-2200": "Admissão", "S-2206": "Alteração contratual", "S-2230": "Afastamento temporário", "S-2299": "Desligamento",
    "S-1200": "Remuneração", "S-1210": "Pagamentos", "S-1299": "Fechamento dos eventos periódicos",
}


class XsdError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors[:3]))
        self.errors = errors


# ------------------------------------------------------------------ utilidades

def fmt(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return "S" if v else "N"
    if isinstance(v, Decimal):
        return f"{v.quantize(Decimal('0.01'))}"
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def node(parent, tag: str, spec):
    """spec: valor simples, lista de (tag, spec) ou None. Grupos vazios não são criados."""
    if spec is None:
        return None
    if isinstance(spec, list):
        el = etree.Element(tag) if parent is None else etree.SubElement(parent, tag)
        for child_tag, child in spec:
            node(el, child_tag, child)
        if parent is not None and len(el) == 0:
            parent.remove(el)
            return None
        return el
    text = fmt(spec)
    if text is None:
        return None
    el = etree.SubElement(parent, tag)
    el.text = text
    return el


def event_id(tp_insc: int, nr_insc: str, when: datetime, seq: int) -> str:
    """ID{tpInsc}{nrInsc com 14 posições}{AAAAMMDDHHMMSS}{sequencial de 5 dígitos} (36 caracteres)."""
    return f"ID{tp_insc}{nr_insc.ljust(14, '0')}{when:%Y%m%d%H%M%S}{seq:05d}"


def ide_empregador(emp: dict) -> list:
    return [("tpInsc", emp["tpInsc"]), ("nrInsc", emp["nrInsc"])]


def ide_evento(amb: int, extra: list | None = None, *, retif: bool = True) -> list:
    base = [("indRetif", 1)] if retif else []
    return base + (extra or []) + [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]


def envelope(event_type: str, evt_id: str, body: list) -> bytes:
    root_name, _ = EVENTOS[event_type]
    ns = f"http://www.esocial.gov.br/schema/evt/{root_name}/{VERSAO}"
    root = etree.Element("eSocial", nsmap={None: ns})
    evt = etree.SubElement(root, root_name, Id=evt_id)
    for tag, spec in body:
        node(evt, tag, spec)
    for el in root.iter():  # todos os elementos no namespace do evento
        if isinstance(el.tag, str) and not el.tag.startswith("{"):
            el.tag = f"{{{ns}}}{el.tag}"
    return etree.tostring(root, encoding="UTF-8", xml_declaration=False)


@lru_cache
def _schema(path: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(XSD_DIR / path)))


def validate(xml: bytes, xsd: str) -> list[str]:
    schema = _schema(xsd)
    doc = etree.fromstring(xml)
    if schema.validate(doc):
        return []
    return [f"{e.path}: {e.message}" for e in schema.error_log][:30]


def validate_event(event_type: str, xml: bytes, signed: bool = False) -> list[str]:
    """Valida pelo XSD. Antes da assinatura, o XSD exige <Signature>: valida com uma assinatura vazia de molde."""
    root_name, _ = EVENTOS[event_type]
    if not signed:
        doc = etree.fromstring(xml)
        ds = "http://www.w3.org/2000/09/xmldsig#"
        doc.append(_signature_placeholder(ds))
        xml = etree.tostring(doc)
    errors = validate(xml, f"eventos/{root_name}.xsd")
    return errors


def _signature_placeholder(ds: str):
    s = etree.Element(f"{{{ds}}}Signature", nsmap={None: ds})
    si = etree.SubElement(s, f"{{{ds}}}SignedInfo")
    etree.SubElement(si, f"{{{ds}}}CanonicalizationMethod", Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315")
    etree.SubElement(si, f"{{{ds}}}SignatureMethod", Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256")
    ref = etree.SubElement(si, f"{{{ds}}}Reference", URI="")
    tr = etree.SubElement(ref, f"{{{ds}}}Transforms")
    etree.SubElement(tr, f"{{{ds}}}Transform", Algorithm="http://www.w3.org/2000/09/xmldsig#enveloped-signature")
    etree.SubElement(ref, f"{{{ds}}}DigestMethod", Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    etree.SubElement(ref, f"{{{ds}}}DigestValue").text = "AAAA"
    etree.SubElement(s, f"{{{ds}}}SignatureValue").text = "AAAA"
    ki = etree.SubElement(s, f"{{{ds}}}KeyInfo")
    x5 = etree.SubElement(ki, f"{{{ds}}}X509Data")
    etree.SubElement(x5, f"{{{ds}}}X509Certificate").text = "AAAA"
    return s


# ------------------------------------------------------------------ eventos de tabela

def s1000(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1000", evt_id, [
        ("ideEvento", [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoEmpregador", [("inclusao", [
            ("idePeriodo", [("iniValid", d["iniValid"])]),
            ("infoCadastro", [("classTrib", d["classTrib"]), ("indDesFolha", d["indDesFolha"]),
                              ("indOptRegEletron", d.get("indOptRegEletron"))]),
        ])]),
    ])


def s1005(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1005", evt_id, [
        ("ideEvento", [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoEstab", [("inclusao", [
            ("ideEstab", [("tpInsc", 1), ("nrInsc", d["cnpj"]), ("iniValid", d["iniValid"])]),
            ("dadosEstab", [("cnaePrep", d["cnae"]),
                            ("aliqGilrat", [("aliqRat", d.get("aliqRat")), ("fap", d.get("fap"))])]),
        ])]),
    ])


def s1010(evt_id, amb, emp, d) -> bytes:
    r = d["rubrica"]
    return envelope("S-1010", evt_id, [
        ("ideEvento", [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoRubrica", [("inclusao", [
            ("ideRubrica", [("codRubr", r.codigo), ("ideTabRubr", d["ideTabRubr"]), ("iniValid", d["iniValid"])]),
            ("dadosRubrica", [("dscRubr", r.descricao), ("natRubr", r.natureza), ("tpRubr", r.tipo), ("codIncCP", r.cp),
                              ("codIncIRRF", r.irrf), ("codIncFGTS", r.fgts)]),
        ])]),
    ])


def s1020(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1020", evt_id, [
        ("ideEvento", [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoLotacao", [("inclusao", [
            ("ideLotacao", [("codLotacao", d["codLotacao"]), ("iniValid", d["iniValid"])]),
            ("dadosLotacao", [("tpLotacao", "01"), ("fpasLotacao", [("fpas", d["fpas"]), ("codTercs", d["codTercs"])])]),
        ])]),
    ])


# ------------------------------------------------------------------ não periódicos

def _endereco(e: dict) -> list:
    return [("brasil", [("tpLograd", e.get("tpLograd")), ("dscLograd", e["logradouro"]), ("nrLograd", e.get("numero") or "S/N"),
                        ("complemento", e.get("complemento")), ("bairro", e.get("bairro")), ("cep", e["cep"]),
                        ("codMunic", e["codMunic"]), ("uf", e["uf"])])]


def _contrato(d: dict, *, admissao: bool) -> list:
    c = [("nmCargo", d["cargo"]), ("CBOCargo", d.get("cbo"))]
    if admissao:
        c.append(("dtIngrCargo", None))
    c += [("codCateg", d["codCateg"]),
          ("remuneracao", [("vrSalFx", d["salario"]), ("undSalFixo", 5)]),
          ("duracao", [("tpContr", d["tpContr"]), ("dtTerm", d.get("dtTerm"))] if admissao else
           [("tpContr", d["tpContr"]), ("dtTerm", d.get("dtTerm"))]),
          ("localTrabalho", [("localTrabGeral", [("tpInsc", 1), ("nrInsc", d["cnpjEstab"])])]),
          ("horContratual", [("qtdHrsSem", d.get("qtdHrsSem")), ("tpJornada", d["tpJornada"]), ("tmpParc", d.get("tmpParc", 0)),
                             ("dscJorn", d["dscJorn"])])]
    return c


def s2200(evt_id, amb, emp, d) -> bytes:
    t = d["trabalhador"]
    return envelope("S-2200", evt_id, [
        ("ideEvento", ide_evento(amb)),
        ("ideEmpregador", ide_empregador(emp)),
        ("trabalhador", [
            ("cpfTrab", t["cpf"]), ("nmTrab", t["nome"]), ("sexo", t["sexo"]), ("racaCor", t["racaCor"]),
            ("estCiv", t.get("estCiv")), ("grauInstr", t["grauInstr"]),
            ("nascimento", [("dtNascto", t["dtNascto"]), ("paisNascto", t.get("paisNascto") or "105"),
                            ("paisNac", t.get("paisNac") or "105")]),
            ("endereco", _endereco(t["endereco"])),
            *[("dependente", [("tpDep", x["tpDep"]), ("nmDep", x["nome"]), ("dtNascto", x["dtNascto"]), ("cpfDep", x.get("cpf")),
                              ("sexoDep", x.get("sexo")), ("depIRRF", x["irrf"]), ("depSF", False)]) for x in t["dependentes"]],
            ("contato", [("fonePrinc", t.get("telefone")), ("emailPrinc", t.get("email"))]),
        ]),
        ("vinculo", [
            ("matricula", d["matricula"]), ("tpRegTrab", 1), ("tpRegPrev", 1), ("cadIni", d.get("cadIni", False)),
            ("infoRegimeTrab", [("infoCeletista", [
                ("dtAdm", d["dtAdm"]), ("tpAdmissao", 1), ("indAdmissao", 1), ("tpRegJor", d.get("tpRegJor", 1)),
                ("natAtividade", 1), ("dtBase", d.get("dtBase")), ("cnpjSindCategProf", d["cnpjSindicato"]),
                ("aprend", [("indAprend", 1), ("cnpjEntQual", d.get("cnpjEntQual"))] if d.get("aprendiz") else None),
            ])]),
            ("infoContrato", _contrato(d, admissao=True)),
        ]),
    ])


def s2206(evt_id, amb, emp, d) -> bytes:
    return envelope("S-2206", evt_id, [
        ("ideEvento", ide_evento(amb)),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", [("cpfTrab", d["cpf"]), ("matricula", d["matricula"])]),
        ("altContratual", [
            ("dtAlteracao", d["dtAlteracao"]), ("dtEf", d.get("dtEf")), ("dscAlt", d.get("dscAlt")),
            ("vinculo", [
                ("tpRegPrev", 1),
                ("infoRegimeTrab", [("infoCeletista", [
                    ("tpRegJor", d.get("tpRegJor", 1)), ("natAtividade", 1), ("dtBase", d.get("dtBase")),
                    ("cnpjSindCategProf", d["cnpjSindicato"]),
                    ("aprend", [("indAprend", 1), ("cnpjEntQual", d.get("cnpjEntQual"))] if d.get("aprendiz") else None),
                ])]),
                ("infoContrato", _contrato(d, admissao=False)),
            ]),
        ]),
    ])


def s2230(evt_id, amb, emp, d) -> bytes:
    info = ([("iniAfastamento", [("dtIniAfast", d["data"]), ("codMotAfast", d["codMotAfast"]), ("observacao", d.get("observacao"))])]
            if d["inicio"] else [("fimAfastamento", [("dtTermAfast", d["data"])])])
    return envelope("S-2230", evt_id, [
        ("ideEvento", ide_evento(amb)),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", [("cpfTrab", d["cpf"]), ("matricula", d["matricula"])]),
        ("infoAfastamento", info),
    ])


def _itens(itens: list[dict], tag: str) -> list:
    return [(tag, [("codRubr", i["codRubr"]), ("ideTabRubr", i["ideTabRubr"]), ("qtdRubr", i.get("qtdRubr")),
                   ("vrRubr", i["vrRubr"]), ("indApurIR", 0)]) for i in itens]


def s2299(evt_id, amb, emp, d) -> bytes:
    lot = d["estabLot"]
    verbas = None
    if d["itens"]:
        verbas = [("dmDev", [("ideDmDev", d["ideDmDev"]),
                             ("infoPerApur", [("ideEstabLot", [("tpInsc", 1), ("nrInsc", lot["cnpj"]), ("codLotacao", lot["codLotacao"]),
                                                               *_itens(d["itens"], "detVerbas"),
                                                               ("infoSimples", [("indSimples", d["indSimples"])] if d.get("indSimples") else None)])])])]
    return envelope("S-2299", evt_id, [
        ("ideEvento", ide_evento(amb)),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", [("cpfTrab", d["cpf"]), ("matricula", d["matricula"])]),
        ("infoDeslig", [
            ("mtvDeslig", d["mtvDeslig"]), ("dtDeslig", d["dtDeslig"]), ("dtAvPrv", d.get("dtAvPrv")),
            ("indPagtoAPI", d["indPagtoAPI"]), ("dtProjFimAPI", d.get("dtProjFimAPI")), ("pensAlim", 0),
            ("verbasResc", verbas),
        ]),
    ])


# ------------------------------------------------------------------ periódicos

def s1200(evt_id, amb, emp, d) -> bytes:
    lot = d["estabLot"]
    dm = []
    for dev in d["demonstrativos"]:
        dm.append(("dmDev", [
            ("ideDmDev", dev["ideDmDev"]), ("codCateg", dev["codCateg"]),
            ("infoPerApur", [("ideEstabLot", [
                ("tpInsc", 1), ("nrInsc", lot["cnpj"]), ("codLotacao", lot["codLotacao"]),
                ("remunPerApur", [("matricula", dev.get("matricula")), ("indSimples", d.get("indSimples")),
                                  *_itens(dev["itens"], "itensRemun")]),
            ])]),
            ("infoComplCont", None),
        ]))
    ide_trab = [("cpfTrab", d["cpf"])]
    if d.get("infoComplem"):
        ide_trab.append(("infoComplem", [("nmTrab", d["infoComplem"]["nome"]), ("dtNascto", d["infoComplem"]["dtNascto"])]))
    return envelope("S-1200", evt_id, [
        ("ideEvento", ide_evento(amb, [("indApuracao", d["indApuracao"]), ("perApur", d["perApur"])])),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideTrabalhador", ide_trab),
        *dm,
    ])


def s1210(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1210", evt_id, [
        ("ideEvento", ide_evento(amb, [("perApur", d["perApur"])])),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideBenef", [("cpfBenef", d["cpf"]),
                      *[("infoPgto", [("dtPgto", p["dtPgto"]), ("tpPgto", p["tpPgto"]), ("perRef", p["perRef"]),
                                      ("ideDmDev", p["ideDmDev"]), ("vrLiq", p["vrLiq"])]) for p in d["pagamentos"]]]),
    ])


def s1299(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1299", evt_id, [
        ("ideEvento", [("indApuracao", d["indApuracao"]), ("perApur", d["perApur"]), ("tpAmb", amb), ("procEmi", 1),
                       ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoFech", [("evtRemun", d["evtRemun"]), ("evtPgtos", d["evtPgtos"]), ("evtComProd", False),
                      ("evtContratAvNP", False), ("evtInfoComplPer", False)]),
    ])


BUILDERS = {"S-1000": s1000, "S-1005": s1005, "S-1010": s1010, "S-1020": s1020, "S-2200": s2200, "S-2206": s2206,
            "S-2230": s2230, "S-2299": s2299, "S-1200": s1200, "S-1210": s1210, "S-1299": s1299}


# ------------------------------------------------------------------ lote (comunicação)

def lote(grupo: int, emp: dict, transmissor: dict, eventos: list[tuple[str, bytes]]) -> bytes:
    """<eSocial><envioLoteEventos> com até 50 eventos assinados."""
    if not 1 <= len(eventos) <= 50:
        raise ValueError("Um lote deve ter de 1 a 50 eventos.")
    root = etree.Element(f"{{{NS_LOTE}}}eSocial", nsmap={None: NS_LOTE})
    env = etree.SubElement(root, f"{{{NS_LOTE}}}envioLoteEventos", grupo=str(grupo))
    for tag, src in (("ideEmpregador", emp), ("ideTransmissor", transmissor)):
        g = etree.SubElement(env, f"{{{NS_LOTE}}}{tag}")
        etree.SubElement(g, f"{{{NS_LOTE}}}tpInsc").text = str(src["tpInsc"])
        etree.SubElement(g, f"{{{NS_LOTE}}}nrInsc").text = src["nrInsc"]
    evs = etree.SubElement(env, f"{{{NS_LOTE}}}eventos")
    for evt_id, xml in eventos:
        e = etree.SubElement(evs, f"{{{NS_LOTE}}}evento", Id=evt_id)
        e.append(etree.fromstring(xml))
    return etree.tostring(root, encoding="UTF-8")


def consulta(protocolo: str) -> bytes:
    root = etree.Element(f"{{{NS_CONSULTA}}}eSocial", nsmap={None: NS_CONSULTA})
    c = etree.SubElement(root, f"{{{NS_CONSULTA}}}consultaLoteEventos")
    etree.SubElement(c, f"{{{NS_CONSULTA}}}protocoloEnvio").text = protocolo
    return etree.tostring(root, encoding="UTF-8")
