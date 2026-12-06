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
    "S-1299": ("evtFechaEvPer", 3), "S-1280": ("evtInfoComplPer", 3), "S-1298": ("evtReabreEvPer", 3),
    "S-2205": ("evtAltCadastral", 2), "S-2210": ("evtCAT", 2), "S-2220": ("evtMonit", 2), "S-2240": ("evtExpRisco", 2),
    "S-2300": ("evtTSVInicio", 2), "S-2399": ("evtTSVTermino", 2), "S-3000": ("evtExclusao", 2),
}
NOMES = {
    "S-1000": "Informações do empregador", "S-1005": "Estabelecimentos", "S-1010": "Rubricas", "S-1020": "Lotações tributárias",
    "S-2200": "Admissão", "S-2206": "Alteração contratual", "S-2230": "Afastamento temporário", "S-2299": "Desligamento",
    "S-1200": "Remuneração", "S-1210": "Pagamentos", "S-1299": "Fechamento dos eventos periódicos",
    "S-1280": "Informações complementares aos periódicos", "S-1298": "Reabertura dos eventos periódicos",
    "S-2205": "Alteração de dados cadastrais", "S-2210": "Comunicação de acidente de trabalho (CAT)",
    "S-2220": "Monitoramento da saúde do trabalhador (ASO)", "S-2240": "Condições ambientais do trabalho (agentes nocivos)",
    "S-2300": "Trabalhador sem vínculo: início", "S-2399": "Trabalhador sem vínculo: término", "S-3000": "Exclusão de eventos",
}
# Eventos que admitem retificação (indRetif=2 com o recibo do evento retificado). Tabelas usam alteração; S-1298, S-1299
# e S-3000 não se retificam.
RETIFICAVEIS = {"S-2200", "S-2205", "S-2206", "S-2210", "S-2220", "S-2230", "S-2240", "S-2299", "S-2300", "S-2399", "S-1200",
                "S-1210", "S-1280"}
EXCLUIVEIS = RETIFICAVEIS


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


def ide_evento(amb: int, extra: list | None = None, *, retif: bool = True, recibo: str | None = None) -> list:
    """indRetif=1 (original) ou 2 (retificação, com o nrRecibo do evento retificado)."""
    base = [("indRetif", 2 if recibo else 1), ("nrRecibo", recibo)] if retif else []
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
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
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
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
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
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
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
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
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
        ("ideEvento", ide_evento(amb, [("indApuracao", d["indApuracao"]), ("perApur", d["perApur"])], recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideTrabalhador", ide_trab),
        *dm,
    ])


def s1210(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1210", evt_id, [
        ("ideEvento", ide_evento(amb, [("perApur", d["perApur"])], recibo=d.get("nrRecibo"))),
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
                      ("evtContratAvNP", False), ("evtInfoComplPer", d.get("evtInfoComplPer", False)),
                      ("transDCTFWeb", "S" if d.get("transDCTFWeb") else None)]),
    ])


# ------------------------------------------------------------------ trabalhador: cadastro e sem vínculo

def _dependentes(deps: list[dict], *, tsv: bool) -> list:
    out = []
    for x in deps:
        spec = [("tpDep", x["tpDep"]), ("nmDep", x["nome"]), ("dtNascto", x["dtNascto"]), ("cpfDep", x.get("cpf"))]
        if not tsv:
            spec.append(("sexoDep", x.get("sexo")))
        spec += [("depIRRF", x["irrf"]), ("depSF", False), ("incTrab", False if tsv else None)]
        out.append(("dependente", spec))
    return out


def _endereco_opt(e: dict | None) -> list | None:
    return _endereco(e) if e and e.get("logradouro") and e.get("cep") and e.get("codMunic") and e.get("uf") else None


def s2205(evt_id, amb, emp, d) -> bytes:
    t = d["trabalhador"]
    return envelope("S-2205", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideTrabalhador", [("cpfTrab", t["cpf"])]),
        ("alteracao", [
            ("dtAlteracao", d["dtAlteracao"]),
            ("dadosTrabalhador", [
                ("nmTrab", t["nome"]), ("sexo", t["sexo"]), ("racaCor", t["racaCor"]), ("estCiv", t.get("estCiv")),
                ("grauInstr", t["grauInstr"]), ("paisNac", t.get("paisNac") or "105"),
                ("endereco", _endereco_opt(t.get("endereco"))),
                *_dependentes(t["dependentes"], tsv=False),
                ("contato", [("fonePrinc", t.get("telefone")), ("emailPrinc", t.get("email"))]),
            ]),
        ]),
    ])


def s2300(evt_id, amb, emp, d) -> bytes:
    t = d["trabalhador"]
    compl = [
        ("cargoFuncao", [("nmCargo", d.get("cargo")), ("CBOCargo", d.get("cbo"))]),
        ("remuneracao", [("vrSalFx", d["salario"]), ("undSalFixo", 5)] if d.get("salario") else None),
        ("FGTS", [("dtOpcFGTS", d["dtOpcFGTS"])] if d.get("dtOpcFGTS") else None),
    ]
    return envelope("S-2300", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("trabalhador", [
            ("cpfTrab", t["cpf"]), ("nmTrab", t["nome"]), ("sexo", t["sexo"]), ("racaCor", t["racaCor"]),
            ("estCiv", t.get("estCiv")), ("grauInstr", t["grauInstr"]),
            ("nascimento", [("dtNascto", t["dtNascto"]), ("paisNascto", t.get("paisNascto") or "105"),
                            ("paisNac", t.get("paisNac") or "105")]),
            ("endereco", _endereco_opt(t.get("endereco"))),
            *_dependentes(t["dependentes"], tsv=True),
            ("contato", [("fonePrinc", t.get("telefone")), ("emailPrinc", t.get("email"))]),
        ]),
        ("infoTSVInicio", [
            ("cadIni", d.get("cadIni", False)), ("matricula", d.get("matricula")), ("codCateg", d["codCateg"]),
            ("dtInicio", d["dtInicio"]), ("infoComplementares", compl),
        ]),
    ])


def s2399(evt_id, amb, emp, d) -> bytes:
    return envelope("S-2399", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideTrabSemVinculo", [("cpfTrab", d["cpf"]), ("matricula", d.get("matricula")),
                               ("codCateg", None if d.get("matricula") else d["codCateg"])]),
        ("infoTSVTermino", [("dtTerm", d["dtTerm"]), ("mtvDesligTSV", d.get("mtvDesligTSV"))]),
    ])


# ------------------------------------------------------------------ saúde e segurança do trabalho (SST)

def _ide_vinculo_sst(d: dict) -> list:
    return [("cpfTrab", d["cpf"]), ("matricula", d.get("matricula")), ("codCateg", None if d.get("matricula") else d.get("codCateg"))]


def s2210(evt_id, amb, emp, d) -> bytes:
    c, loc, at = d["cat"], d["local"], d["atestado"]
    return envelope("S-2210", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", _ide_vinculo_sst(d)),
        ("cat", [
            ("dtAcid", c["dtAcid"]), ("tpAcid", c["tpAcid"]), ("hrAcid", c.get("hrAcid")), ("hrsTrabAntesAcid", c.get("hrsTrabAntesAcid")),
            ("tpCat", c["tpCat"]), ("indCatObito", c["indCatObito"]), ("dtObito", c.get("dtObito")),
            ("indComunPolicia", c["indComunPolicia"]), ("codSitGeradora", c["codSitGeradora"]), ("iniciatCAT", c.get("iniciatCAT", 1)),
            ("obsCAT", c.get("obsCAT")), ("ultDiaTrab", c.get("ultDiaTrab")), ("houveAfast", c.get("houveAfast")),
            ("localAcidente", [
                ("tpLocal", loc["tpLocal"]), ("dscLocal", loc.get("dscLocal")), ("tpLograd", loc.get("tpLograd")),
                ("dscLograd", loc["dscLograd"]), ("nrLograd", loc.get("nrLograd") or "S/N"), ("complemento", loc.get("complemento")),
                ("bairro", loc.get("bairro")), ("cep", loc.get("cep")), ("codMunic", loc.get("codMunic")), ("uf", loc.get("uf")),
                ("ideLocalAcid", [("tpInsc", 1), ("nrInsc", loc["cnpjLocal"])] if loc.get("cnpjLocal") else None),
            ]),
            ("parteAtingida", [("codParteAting", c["codParteAting"]), ("lateralidade", c["lateralidade"])]),
            ("agenteCausador", [("codAgntCausador", c["codAgntCausador"])]),
            ("atestado", [
                ("dtAtendimento", at["dtAtendimento"]), ("hrAtendimento", at["hrAtendimento"]), ("indInternacao", at["indInternacao"]),
                ("durTrat", at["durTrat"]), ("indAfast", at["indAfast"]), ("dscLesao", at["dscLesao"]),
                ("dscCompLesao", at.get("dscCompLesao")), ("diagProvavel", at.get("diagProvavel")), ("codCID", at["codCID"]),
                ("observacao", at.get("observacao")),
                ("emitente", [("nmEmit", at["nmEmit"]), ("ideOC", at["ideOC"]), ("nrOC", at["nrOC"]), ("ufOC", at.get("ufOC"))]),
            ]),
            ("catOrigem", [("nrRecCatOrig", c["nrRecCatOrig"])] if c.get("nrRecCatOrig") else None),
        ]),
    ])


def s2220(evt_id, amb, emp, d) -> bytes:
    a = d["aso"]
    return envelope("S-2220", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", _ide_vinculo_sst(d)),
        ("exMedOcup", [
            ("tpExameOcup", a["tpExameOcup"]),
            ("aso", [
                ("dtAso", a["dtAso"]), ("resAso", a.get("resAso")),
                *[("exame", [("dtExm", x["dtExm"]), ("procRealizado", x["procRealizado"]), ("obsProc", x.get("obsProc")),
                             ("ordExame", x.get("ordExame")), ("indResult", x.get("indResult"))]) for x in a["exames"]],
                ("medico", [("nmMed", a["nmMed"]), ("nrCRM", a.get("nrCRM")), ("ufCRM", a.get("ufCRM"))]),
            ]),
            ("respMonit", [("cpfResp", a.get("cpfResp")), ("nmResp", a["nmResp"]), ("nrCRM", a["crmResp"]), ("ufCRM", a["ufCrmResp"])]
             if a.get("nmResp") else None),
        ]),
    ])


def s2240(evt_id, amb, emp, d) -> bytes:
    r = d["risco"]
    agentes = []
    for g in r["agentes"]:
        epc = None
        if g.get("utilizEPC") is not None:
            epc = [("utilizEPC", g["utilizEPC"]), ("eficEpc", g.get("eficEpc")), ("utilizEPI", g.get("utilizEPI", 0)),
                   ("eficEpi", g.get("eficEpi"))]
        agentes.append(("agNoc", [("codAgNoc", g["codAgNoc"]), ("dscAgNoc", g.get("dscAgNoc")), ("tpAval", g.get("tpAval")),
                                  ("intConc", g.get("intConc")), ("limTol", g.get("limTol")), ("unMed", g.get("unMed")),
                                  ("tecMedicao", g.get("tecMedicao")), ("epcEpi", epc)]))
    return envelope("S-2240", evt_id, [
        ("ideEvento", ide_evento(amb, recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("ideVinculo", _ide_vinculo_sst(d)),
        ("infoExpRisco", [
            ("dtIniCondicao", r["dtIniCondicao"]), ("dtFimCondicao", r.get("dtFimCondicao")),
            ("infoAmb", [("localAmb", r.get("localAmb", 1)), ("dscSetor", r["dscSetor"]), ("tpInsc", 1), ("nrInsc", r["cnpjAmb"])]),
            ("infoAtiv", [("dscAtivDes", r["dscAtivDes"])]),
            *agentes,
            *[("respReg", [("cpfResp", x["cpf"]), ("ideOC", x.get("ideOC")), ("dscOC", x.get("dscOC")), ("nrOC", x.get("nrOC")),
                           ("ufOC", x.get("ufOC"))]) for x in r["responsaveis"]],
            ("obs", [("obsCompl", r["obs"])] if r.get("obs") else None),
        ]),
    ])


# ------------------------------------------------------------------ complementares, reabertura e exclusão

def s1280(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1280", evt_id, [
        ("ideEvento", ide_evento(amb, [("indApuracao", d["indApuracao"]), ("perApur", d["perApur"])], recibo=d.get("nrRecibo"))),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoSubstPatr", [("indSubstPatr", d["indSubstPatr"]), ("percRedContrib", d.get("percRedContrib") or Decimal("0"))]
         if d.get("indSubstPatr") else None),
        ("infoAtivConcom", [("fatorMes", d["fatorMes"]), ("fator13", d.get("fator13") or Decimal("0"))]
         if d.get("fatorMes") is not None else None),
    ])


def s1298(evt_id, amb, emp, d) -> bytes:
    return envelope("S-1298", evt_id, [
        ("ideEvento", [("indApuracao", d["indApuracao"]), ("perApur", d["perApur"]), ("tpAmb", amb), ("procEmi", 1),
                       ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
    ])


def s3000(evt_id, amb, emp, d) -> bytes:
    folha = None
    if d.get("perApur"):
        folha = [("indApuracao", d.get("indApuracao")), ("perApur", d["perApur"])]
    return envelope("S-3000", evt_id, [
        ("ideEvento", [("tpAmb", amb), ("procEmi", 1), ("verProc", VER_PROC)]),
        ("ideEmpregador", ide_empregador(emp)),
        ("infoExclusao", [("tpEvento", d["tpEvento"]), ("nrRecEvt", d["nrRecEvt"]),
                          ("ideTrabalhador", [("cpfTrab", d["cpf"])] if d.get("cpf") else None),
                          ("ideFolhaPagto", folha)]),
    ])


BUILDERS = {"S-1000": s1000, "S-1005": s1005, "S-1010": s1010, "S-1020": s1020, "S-2200": s2200, "S-2206": s2206,
            "S-2230": s2230, "S-2299": s2299, "S-1200": s1200, "S-1210": s1210, "S-1299": s1299, "S-2205": s2205,
            "S-2300": s2300, "S-2399": s2399, "S-2210": s2210, "S-2220": s2220, "S-2240": s2240, "S-1280": s1280,
            "S-1298": s1298, "S-3000": s3000}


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
