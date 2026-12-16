"""NF-e e NFC-e de entrada e saída: arquivos XML, distribuição de DF-e da SEFAZ e manifestação do destinatário.

A SEFAZ é imitada só na chamada HTTP (POST SOAP 1.2 com TLS mútuo), respondendo no formato dos web services
NFeDistribuicaoDFe (retDistDFeInt com docZip em gzip + base64) e NFeRecepcaoEvento4 (retEnvEvento).
"""
import base64
import copy
import gzip
import hashlib
import io
import zipfile
from decimal import Decimal

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree
from sqlalchemy import text

from app.db import get_engine
from app.services import certificates as certs
from app.services.certificates import HttpResult
from tests.conftest import VALID_CNPJ
from tests.test_esocial import make_pfx, upload

NS = "http://www.portalfiscal.inf.br/nfe"
FORN = "11444777000161"
CPF = "12345678909"


def chave(n: int, emit=VALID_CNPJ, modelo="55", serie=1) -> str:
    base = f"3526{12}{emit}{modelo}{serie:03d}{n:09d}1{n:08d}"
    return base + "0"


def nfe_xml(n: int, emit=VALID_CNPJ, dest=FORN, tp_nf="1", modelo="55", valor="1000.00", dia="2026-11-10",
            cfop="5102", prot="100", dest_cpf=False, wrap=True) -> str:
    ch = chave(n, emit, modelo)
    dest_tag = "" if dest is None else (f"<dest><{'CPF' if dest_cpf else 'CNPJ'}>{dest}</{'CPF' if dest_cpf else 'CNPJ'}>"
                                        f"<xNome>Destinatario {dest[:4]}</xNome></dest>")
    inf = (f'<infNFe Id="NFe{ch}" versao="4.00"><ide><cUF>35</cUF><natOp>Venda de mercadoria</natOp><mod>{modelo}</mod>'
           f"<serie>1</serie><nNF>{n}</nNF><dhEmi>{dia}T10:00:00-03:00</dhEmi><tpNF>{tp_nf}</tpNF></ide>"
           f"<emit><CNPJ>{emit}</CNPJ><xNome>Emitente {emit[:4]}</xNome><enderEmit><UF>SP</UF></enderEmit></emit>{dest_tag}"
           f'<det nItem="1"><prod><cProd>A1</cProd><xProd>Produto A</xProd><NCM>84713012</NCM><CFOP>{cfop}</CFOP><uCom>UN</uCom>'
           f"<qCom>2.0000</qCom><vUnCom>{Decimal(valor) / 2}</vUnCom><vProd>{valor}</vProd></prod>"
           f"<imposto><ICMS><ICMS00><vICMS>180.00</vICMS></ICMS00></ICMS></imposto></det>"
           f"<total><ICMSTot><vBC>{valor}</vBC><vICMS>180.00</vICMS><vST>0.00</vST><vProd>{valor}</vProd><vFrete>0.00</vFrete>"
           f"<vDesc>0.00</vDesc><vIPI>0.00</vIPI><vPIS>6.50</vPIS><vCOFINS>30.00</vCOFINS><vNF>{valor}</vNF></ICMSTot></total>"
           f"<transp><modFrete>9</modFrete></transp><pag><detPag><tPag>01</tPag><vPag>{valor}</vPag></detPag></pag>"
           f"<infAdic><infCpl>Pedido 123</infCpl></infAdic></infNFe>")
    if not wrap:
        return f'<NFe xmlns="{NS}">{inf}</NFe>'
    return (f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="{NS}" versao="4.00"><NFe xmlns="{NS}">{inf}</NFe>'
            f'<protNFe versao="4.00"><infProt><tpAmb>1</tpAmb><chNFe>{ch}</chNFe><dhRecbto>{dia}T10:01:00-03:00</dhRecbto>'
            f"<nProt>135260000{n:06d}</nProt><cStat>{prot}</cStat><xMotivo>Autorizado</xMotivo></infProt></protNFe></nfeProc>")


def res_nfe(n: int, emit=FORN, valor="500.00", sit="1") -> str:
    return (f'<resNFe xmlns="{NS}" versao="1.01"><chNFe>{chave(n, emit)}</chNFe><CNPJ>{emit}</CNPJ><xNome>Fornecedor {emit[:4]}</xNome>'
            f"<IE>123</IE><dhEmi>2026-11-20T09:00:00-03:00</dhEmi><tpNF>1</tpNF><vNF>{valor}</vNF><digVal>abc=</digVal>"
            f"<dhRecbto>2026-11-20T09:01:00-03:00</dhRecbto><nProt>135260000999999</nProt><cSitNFe>{sit}</cSitNFe></resNFe>")


def cancel_xml(ch: str, autor=VALID_CNPJ, codigo="110111") -> str:
    return (f'<procEventoNFe xmlns="{NS}" versao="1.00"><evento versao="1.00"><infEvento Id="ID{codigo}{ch}01"><cOrgao>35</cOrgao>'
            f"<tpAmb>1</tpAmb><CNPJ>{autor}</CNPJ><chNFe>{ch}</chNFe><dhEvento>2026-11-11T10:00:00-03:00</dhEvento>"
            f"<tpEvento>{codigo}</tpEvento><nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento><detEvento versao=\"1.00\">"
            f"<descEvento>Cancelamento</descEvento><nProt>1</nProt><xJust>Erro na digitacao da nota</xJust></detEvento></infEvento></evento>"
            f'<retEvento versao="1.00"><infEvento><cStat>135</cStat><nProt>99</nProt></infEvento></retEvento></procEventoNFe>')


def gz(xml: str) -> str:
    return base64.b64encode(gzip.compress(xml.encode())).decode()


def _cert(admin, company):
    data, _ = make_pfx()
    return upload(admin, data, company_id=company)


class FakeSefaz:
    """Fila de DF-e por NSU (50 por consulta) e recepção de eventos do Ambiente Nacional."""

    def __init__(self, docs: list[tuple[str, str]]):
        self.docs = [(i, *d) for i, d in enumerate(docs, 1)]  # (NSU, schema, xml)
        self.calls: list[tuple[str, str, str]] = []
        self.block = False
        self.eventos: list[etree._Element] = []
        self.evento_cstat = "135"

    def add(self, schema: str, xml: str):
        self.docs.append((len(self.docs) + 1, schema, xml))

    def post(self, url, body, headers, ca_bundle, timeout=120):
        b = body.decode()
        self.calls.append((url, headers["Content-Type"], b))
        doc = etree.fromstring(body)
        if "NFeDistribuicaoDFe" in url:
            assert 'action="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe/nfeDistDFeInteresse"' in headers["Content-Type"]
            req = doc.find(f".//{{{NS}}}distDFeInt")
            assert req.findtext(f"{{{NS}}}CNPJ") == VALID_CNPJ and req.get("versao") == "1.01"
            mx = len(self.docs)
            if self.block:
                return HttpResult(200, self._ret("656", "Rejeicao: Consumo Indevido", 0, mx, []))
            ult = req.findtext(f".//{{{NS}}}ultNSU")
            if ult is not None:
                ult = int(ult)
                lote = [d for d in self.docs if d[0] > ult][:50]
                if not lote:
                    return HttpResult(200, self._ret("137", "Nenhum documento localizado", mx, mx, []))
                return HttpResult(200, self._ret("138", "Documento localizado", lote[-1][0], mx, lote))
            ch = req.findtext(f".//{{{NS}}}chNFe")
            achados = [d for d in self.docs if ch in d[2] and d[1].startswith("procNFe")]
            if not achados:
                return HttpResult(200, self._ret("632", "Rejeicao: Solicitacao fora de prazo", 0, mx, []))
            return HttpResult(200, self._ret("138", "Documento localizado", 0, mx, achados[-1:]))
        assert "NFeRecepcaoEvento4" in url
        env = doc.find(f".//{{{NS}}}envEvento")
        rets = []
        for ev in env.findall(f"{{{NS}}}evento"):
            self.eventos.append(ev)
            inf = ev.find(f"{{{NS}}}infEvento")
            rets.append(f'<retEvento versao="1.00"><infEvento><tpAmb>1</tpAmb><cOrgao>91</cOrgao><cStat>{self.evento_cstat}</cStat>'
                        f"<xMotivo>Evento registrado</xMotivo><chNFe>{inf.findtext(f'{{{NS}}}chNFe')}</chNFe>"
                        f"<tpEvento>{inf.findtext(f'{{{NS}}}tpEvento')}</tpEvento><dhRegEvento>2026-12-16T10:00:00-03:00</dhRegEvento>"
                        f"<nProt>891260000000001</nProt></infEvento></retEvento>")
        body = (f'<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body>'
                f'<nfeRecepcaoEventoNFResult xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4">'
                f'<retEnvEvento xmlns="{NS}" versao="1.00"><idLote>1</idLote><tpAmb>1</tpAmb><cOrgao>91</cOrgao><cStat>128</cStat>'
                f"<xMotivo>Lote de evento processado</xMotivo>{''.join(rets)}</retEnvEvento></nfeRecepcaoEventoNFResult></soap:Body></soap:Envelope>")
        return HttpResult(200, body)

    @staticmethod
    def _ret(cstat, motivo, ult, mx, lote):
        docs = "".join(f'<docZip NSU="{n:015d}" schema="{s}">{gz(x)}</docZip>' for n, s, x in lote)
        return (f'<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body>'
                f'<nfeDistDFeInteresseResponse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"><nfeDistDFeInteresseResult>'
                f'<retDistDFeInt xmlns="{NS}" versao="1.01"><tpAmb>1</tpAmb><verAplic>1</verAplic><cStat>{cstat}</cStat>'
                f"<xMotivo>{motivo}</xMotivo><dhResp>2026-12-16T10:00:00-03:00</dhResp><ultNSU>{ult:015d}</ultNSU>"
                f"<maxNSU>{mx:015d}</maxNSU>" + (f"<loteDistDFeInt>{docs}</loteDistDFeInt>" if lote else "")
                + "</retDistDFeInt></nfeDistDFeInteresseResult></nfeDistDFeInteresseResponse></soap:Body></soap:Envelope>")


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def _list(admin, company, direcao, **kw):
    r = admin.get(f"/api/companies/{company}/nfe/documents", params={"start": "2026-01-01", "end": "2026-12-31",
                                                                     "direcao": direcao, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ arquivos XML

def test_import_xml_files_split_into_entries_and_exits(admin, company):
    base = f"/api/companies/{company}/nfe"
    files = [
        ("files", ("saida1.xml", nfe_xml(1).encode(), "text/xml")),  # NF-e de venda emitida pela empresa
        ("files", ("nfce.zip", _zip({"nfce/10.xml": nfe_xml(10, modelo="65", dest=None, valor="35.90"),
                                     "nfce/11.xml": nfe_xml(11, modelo="65", dest=CPF, dest_cpf=True, valor="12.00"),
                                     "nfce/11-canc.xml": cancel_xml(chave(11, modelo="65"), codigo="110111"),
                                     "leia-me.txt": "x"}), "application/zip")),
        ("files", ("compra.xml", nfe_xml(500, emit=FORN, dest=VALID_CNPJ, valor="800.00", cfop="5102").encode(), "text/xml")),
        ("files", ("devolucao.xml", nfe_xml(2, tp_nf="0", valor="100.00", cfop="1202").encode(), "text/xml")),  # entrada própria
        ("files", ("outra.xml", nfe_xml(700, emit=FORN, dest="11222333000262").encode(), "text/xml")),
        ("files", ("cte.xml", b'<cteProc xmlns="http://www.portalfiscal.inf.br/cte"/>', "text/xml")),
        ("files", ("repetida.xml", nfe_xml(1).encode(), "text/xml")),
        ("files", ("sem-protocolo.xml", nfe_xml(3, wrap=False).encode(), "text/xml")),
        ("files", ("foto.jpg", b"\xff\xd8", "image/jpeg")),
    ]
    r = admin.post(f"{base}/files", files=files)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["novas"] == 6 and res["saidas"] == 4 and res["entradas"] == 2 and res["nfce"] == 2
    assert res["existentes"] == 1 and res["outra_empresa"] == 1 and res["eventos"] == 1 and res["ignorados"] == 1
    assert len(res["erros"]) == 1 and "CT-e" in res["erros"][0]

    saidas = _list(admin, company, "SAIDA")
    by = {n["numero"]: n for n in saidas["notas"]}
    assert set(by) == {"1", "3", "10", "11"}
    assert by["1"]["modelo_nome"] == "NF-e" and by["1"]["destinatario"]["documento"] == FORN and by["1"]["cfops"] == ["5102"]
    assert by["1"]["situacao"] == "AUTORIZADA" and by["1"]["protocolo"] == "135260000000001" and by["1"]["valor_icms"] == "180.00"
    assert by["10"]["modelo"] == "65" and by["10"]["destinatario"]["documento"] is None
    assert by["11"]["situacao"] == "CANCELADA" and by["11"]["eventos"][0]["codigo"] == "110111"
    assert by["3"]["situacao"] == "SEM_PROTOCOLO"
    # totais sem a cancelada: 1000 + 35,90 + 1000 (sem protocolo)
    assert Decimal(saidas["totais"]["valor_total"]) == Decimal("2035.90") and saidas["totais"]["nfce"] == 1
    assert {n["numero"] for n in _list(admin, company, "SAIDA", modelo="65")["notas"]} == {"10", "11"}

    entradas = _list(admin, company, "ENTRADA")
    by = {n["numero"]: n for n in entradas["notas"]}
    assert set(by) == {"500", "2"} and by["500"]["emitente"]["nome"] == "Emitente 1144" and by["2"]["tp_nf"] == "0"
    assert _list(admin, company, "ENTRADA", q="Emitente 1144")["notas"][0]["numero"] == "500"
    assert _list(admin, company, "ENTRADA", q=chave(500, FORN)[10:30])["notas"][0]["numero"] == "500"

    det = admin.get(f"{base}/documents/{by['500']['id']}").json()
    assert det["itens"][0]["descricao"] == "Produto A" and det["itens"][0]["cfop"] == "5102" and det["informacoes"] == "Pedido 123"
    assert det["pagamentos"] == [{"forma": "01", "valor": "800.00"}]
    xml = admin.get(f"{base}/documents/{by['500']['id']}/xml")
    assert xml.status_code == 200 and "nfeProc" in xml.text and chave(500, FORN) in xml.headers["content-disposition"]

    # um cancelamento que chega antes da nota fica guardado até a nota chegar
    ch = chave(20)
    admin.post(f"{base}/files", files=[("files", ("canc.xml", cancel_xml(ch).encode(), "text/xml"))])
    assert admin.get(f"{base}/config").json()["eventos_aguardando_nota"] == 1
    admin.post(f"{base}/files", files=[("files", ("n20.xml", nfe_xml(20).encode(), "text/xml"))])
    n20 = next(n for n in _list(admin, company, "SAIDA")["notas"] if n["numero"] == "20")
    assert n20["situacao"] == "CANCELADA"

    # excluir uma nota importada por engano
    assert admin.delete(f"{base}/documents/{by['2']['id']}").status_code == 200
    assert {n["numero"] for n in _list(admin, company, "ENTRADA")["notas"]} == {"500"}
    cfg = admin.get(f"{base}/config").json()
    assert cfg["contagem"] == {"SAIDA_55": 3, "SAIDA_65": 2, "ENTRADA_55": 1}


# ------------------------------------------------------------------ SEFAZ: distribuição, ciência e XML completo

def _verify_sha1(evento: etree._Element, cert_der: bytes):
    # A SEFAZ confere o evento fora do envelope SOAP (sem os namespaces do Envelope).
    evento = copy.deepcopy(evento)
    etree.cleanup_namespaces(evento)
    evento = etree.fromstring(etree.tostring(evento))
    ds = "http://www.w3.org/2000/09/xmldsig#"
    sig = evento.find(f"{{{ds}}}Signature")
    assert sig is not None
    si = sig.find(f"{{{ds}}}SignedInfo")
    assert si.find(f"{{{ds}}}SignatureMethod").get("Algorithm") == ds + "rsa-sha1"
    ref = si.find(f"{{{ds}}}Reference")
    inf = evento.find(f"{{{NS}}}infEvento")
    assert ref.get("URI") == "#" + inf.get("Id")
    assert base64.b64encode(hashlib.sha1(etree.tostring(inf, method="c14n")).digest()).decode() == ref.findtext(f"{{{ds}}}DigestValue")
    cert = x509.load_der_x509_certificate(base64.b64decode(sig.findtext(f".//{{{ds}}}X509Certificate")))
    if cert_der:
        assert cert.public_bytes(serialization.Encoding.DER) == cert_der
    cert.public_key().verify(base64.b64decode(sig.findtext(f"{{{ds}}}SignatureValue")), etree.tostring(si, method="c14n"),
                             padding.PKCS1v15(), hashes.SHA1())


def test_sefaz_distribution_manifest_and_full_xml(admin, company, monkeypatch):
    base = f"/api/companies/{company}/nfe"
    admin.put(f"/api/companies/{company}", json={"razao_social": "Empresa Teste Ltda", "cnpj": VALID_CNPJ,
                                                 "regime_tributario": "SIMPLES_NACIONAL", "uf": "SP"})
    r = admin.post(f"{base}/sync")
    assert r.status_code == 422 and "certificado" in r.json()["detail"].lower()
    other, _ = make_pfx(cnpj=FORN)
    oc = upload(admin, other, label="Outra empresa")
    assert admin.put(f"{base}/config", json={"environment": 1, "certificate_id": oc["id"]}).status_code == 404
    c = _cert(admin, company)
    cfg = admin.get(f"{base}/config").json()
    assert cfg["certificado"]["id"] == c["id"]  # sem escolha: o e-CNPJ da própria empresa

    docs = [("resNFe_v1.01.xsd", res_nfe(n)) for n in range(1, 56)]  # 55 resumos (2 consultas)
    docs += [("resNFe_v1.01.xsd", res_nfe(90, sit="3")),  # já cancelada
             ("procNFe_v4.00.xsd", nfe_xml(91, emit=FORN, dest="99888777000166")),  # a empresa só transporta
             ("resEvento_v1.01.xsd", f'<resEvento xmlns="{NS}" versao="1.01"><cOrgao>35</cOrgao><CNPJ>{FORN}</CNPJ>'
                                     f"<chNFe>{chave(2, FORN)}</chNFe><dhEvento>2026-11-21T10:00:00-03:00</dhEvento><tpEvento>110110</tpEvento>"
                                     f"<nSeqEvento>1</nSeqEvento><xEvento>Carta de Correcao</xEvento><dhRecbto>2026-11-21T10:00:00-03:00</dhRecbto>"
                                     f"<nProt>1</nProt></resEvento>")]
    fake = FakeSefaz(docs)
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    r = admin.post(f"{base}/sync")
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["novas"] == 57 and res["eventos"] == 1 and res["concluido"] and res["ultimo_nsu"] == 58
    assert res["resumos_sem_manifestacao"] == 55
    assert len(fake.calls) == 2 and fake.calls[0][0] == "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx"
    assert "<ultNSU>000000000000000</ultNSU>" in fake.calls[0][2] and "<cUFAutor>35</cUFAutor>" in fake.calls[0][2]
    assert "<ultNSU>000000000000050</ultNSU>" in fake.calls[1][2]

    # fim da fila: a próxima busca só depois de 1 hora (consultar antes dá 656)
    r = admin.post(f"{base}/sync")
    assert r.status_code == 429 and "1 hora" in r.json()["detail"]
    assert len(fake.calls) == 2

    entradas = _list(admin, company, "ENTRADA")["notas"]
    assert len(entradas) == 56
    n1 = next(n for n in entradas if n["numero"] == "1")
    assert n1["completo"] is False and n1["emitente"]["documento"] == FORN and n1["valor_total"] == "500.00" and n1["origem"] == "SEFAZ"
    assert next(n for n in entradas if n["numero"] == "90")["situacao"] == "CANCELADA"
    assert next(n for n in entradas if n["numero"] == "2")["eventos"][0]["codigo"] == "110110"
    assert len(_list(admin, company, "TERCEIRO")["notas"]) == 1

    # ciência da operação em todas as pendentes (lotes de até 20 eventos), assinada com RSA-SHA1
    r = admin.post(f"{base}/manifest", json={"tipo": "CIENCIA", "todas_pendentes": True})
    assert r.status_code == 200, r.text
    assert r.json() == {"registradas": 55, "erros": []}
    ev_calls = [cl for cl in fake.calls if "NFeRecepcaoEvento4" in cl[0]]
    assert len(ev_calls) == 3 and ev_calls[0][0] == "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx"
    ev = fake.eventos[0]
    inf = ev.find(f"{{{NS}}}infEvento")
    assert inf.findtext(f"{{{NS}}}cOrgao") == "91" and inf.findtext(f"{{{NS}}}tpEvento") == "210210"
    assert inf.findtext(f"{{{NS}}}CNPJ") == VALID_CNPJ and inf.findtext(f".//{{{NS}}}descEvento") == "Ciencia da Operacao"
    assert inf.get("Id") == f"ID210210{inf.findtext(f'{{{NS}}}chNFe')}01"
    _verify_sha1(ev, base64.b64decode(c["der"]) if c.get("der") else None)
    n1 = next(n for n in _list(admin, company, "ENTRADA")["notas"] if n["numero"] == "1")
    assert n1["manifestacao"] == "CIENCIA" and n1["eventos"][-1]["codigo"] == "210210"
    r = admin.post(f"{base}/manifest", json={"tipo": "CIENCIA", "ids": [n1["id"]]}).json()
    assert r["registradas"] == 0 and "já tem" in r["erros"][0]
    r = admin.post(f"{base}/manifest", json={"tipo": "NAO_REALIZADA", "ids": [n1["id"]], "justificativa": "curta"})
    assert r.status_code == 422

    # depois da ciência o XML completo entra na fila com NSU novo e completa o resumo
    fake.add("procNFe_v4.00.xsd", nfe_xml(1, emit=FORN, dest=VALID_CNPJ, valor="500.00", dia="2026-11-20"))
    with get_engine().begin() as conn:  # passou a hora de espera
        conn.execute(text("update nfe_syncs set next_allowed_at = now() - interval '1 minute'"))
    r = admin.post(f"{base}/sync").json()
    assert r["completadas"] == 1 and r["novas"] == 0
    n1 = next(n for n in _list(admin, company, "ENTRADA")["notas"] if n["numero"] == "1")
    assert n1["completo"] is True and n1["manifestacao"] == "CIENCIA" and n1["destinatario"]["documento"] == VALID_CNPJ
    assert n1["cfops"] == ["5102"]
    det = admin.get(f"{base}/documents/{n1['id']}").json()
    assert det["itens"][0]["codigo"] == "A1"

    # confirmação da operação depois da ciência
    r = admin.post(f"{base}/manifest", json={"tipo": "CONFIRMADA", "ids": [n1["id"]]}).json()
    assert r["registradas"] == 1
    assert fake.eventos[-1].findtext(f".//{{{NS}}}tpEvento") == "210200"


def test_sefaz_blocks_and_key_lookup(admin, company, monkeypatch):
    base = f"/api/companies/{company}/nfe"
    _cert(admin, company)
    fake = FakeSefaz([("resNFe_v1.01.xsd", res_nfe(1))])
    fake.add("procNFe_v4.00.xsd", nfe_xml(1, emit=FORN, dest=VALID_CNPJ, valor="500.00"))
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    fake.block = True
    r = admin.post(f"{base}/sync").json()
    assert r["situacao"] == "AGUARDANDO" and "656" in r["mensagem"]
    assert admin.post(f"{base}/sync").status_code == 429
    assert admin.post(f"{base}/fetch-key", json={"chave": chave(1, FORN)}).status_code == 429
    fake.block = False
    with get_engine().begin() as conn:
        conn.execute(text("update nfe_syncs set next_allowed_at = null, status = 'OK'"))

    # consulta pela chave: nota própria e NFC-e não existem na distribuição
    r = admin.post(f"{base}/fetch-key", json={"chave": chave(5)})
    assert r.status_code == 422 and "emitente" in r.json()["detail"]
    r = admin.post(f"{base}/fetch-key", json={"chave": chave(5, FORN, modelo="65")})
    assert r.status_code == 422 and "NFC-e" in r.json()["detail"]
    r = admin.post(f"{base}/fetch-key", json={"chave": chave(1, FORN)})
    assert r.status_code == 200, r.text
    assert r.json()["novas"] == 1 and r.json()["completo"] is True
    assert "<consChNFe><chNFe>" in fake.calls[-1][2]
    r = admin.post(f"{base}/fetch-key", json={"chave": chave(8, FORN)})
    assert r.status_code == 422 and "632" in r.json()["detail"]
    assert admin.get(f"{base}/config").json()["consultas_chave_restantes"] == 18
    for _ in range(18):
        admin.post(f"{base}/fetch-key", json={"chave": chave(8, FORN)})
    r = admin.post(f"{base}/fetch-key", json={"chave": chave(8, FORN)})
    assert r.status_code == 429 and "20 consultas" in r.json()["detail"]
