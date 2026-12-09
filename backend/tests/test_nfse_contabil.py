"""Contabilização das NFS-e importadas e configuração do emissor a partir do XML de uma nota."""
from decimal import Decimal

from tests.conftest import VALID_CNPJ
from tests.test_nfse_fator_r import NS, OUTRO, chave, event_xml

TOMADOR = "11222333000181"


def nota(n: int, *, emit=VALID_CNPJ, toma=OUTRO, serv="10000.00", iss="200.00", tp_ret_iss="2", irrf="150.00",
         pis="65.00", cofins="300.00", csll="100.00", tp_pc="3", desc="0", liq=None, op_simp="1", serie="7", ndps=None,
         comp="2026-03") -> str:
    fed = float(irrf or 0) + float(pis or 0) + float(cofins or 0) + float(csll or 0)
    iss_ret = float(iss) if tp_ret_iss in ("2", "3") else 0
    tot_ret = fed + iss_ret
    liq = liq or f"{float(serv) - float(desc) - tot_ret:.2f}"
    pc = (f"<piscofins><CST>01</CST><vBCPisCofins>{serv}</vBCPisCofins><pAliqPis>0.65</pAliqPis><pAliqCofins>3.00</pAliqCofins>"
          f"<vPis>{pis}</vPis><vCofins>{cofins}</vCofins><tpRetPisCofins>{tp_pc}</tpRetPisCofins></piscofins>") if pis else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?><NFSe xmlns="{NS}" versao="1.01"><infNFSe Id="NFS{chave(n)}">'
            f"<xLocEmi>São Paulo</xLocEmi><nNFSe>{n}</nNFSe><cLocIncid>3550308</cLocIncid><dhProc>{comp}-11T10:00:00-03:00</dhProc>"
            f"<emit><CNPJ>{emit}</CNPJ><xNome>Prestador {emit[:4]}</xNome></emit>"
            f"<valores><vBC>{serv}</vBC><pAliqAplic>2.00</pAliqAplic><vISSQN>{iss}</vISSQN><vTotalRet>{tot_ret:.2f}</vTotalRet>"
            f"<vLiq>{liq}</vLiq></valores>"
            f'<DPS versao="1.01"><infDPS Id="DPS{n:042d}"><tpAmb>1</tpAmb><dhEmi>{comp}-10T09:00:00-03:00</dhEmi>'
            f"<verAplic>X</verAplic><serie>{serie}</serie><nDPS>{ndps or n}</nDPS><dCompet>{comp}-10</dCompet><tpEmit>1</tpEmit>"
            f"<cLocEmi>3550308</cLocEmi><prest><CNPJ>{emit}</CNPJ><IM>12345</IM><regTrib><opSimpNac>{op_simp}</opSimpNac>"
            f"{'<regApTribSN>1</regApTribSN>' if op_simp == '3' else ''}<regEspTrib>0</regEspTrib></regTrib></prest>"
            f"<toma><CNPJ>{toma}</CNPJ><xNome>Tomador {toma[:4]}</xNome></toma>"
            f"<serv><locPrest><cLocPrestacao>3550308</cLocPrestacao></locPrest><cServ><cTribNac>171901</cTribNac>"
            f"<cTribMun>001</cTribMun><xDescServ>Consultoria em gestão empresarial</xDescServ><cNBS>118064000</cNBS></cServ></serv>"
            f"<valores><vServPrest><vServ>{serv}</vServ></vServPrest>"
            f"{f'<vDescCondIncond><vDescIncond>{desc}</vDescIncond></vDescCondIncond>' if desc != '0' else ''}"
            f"<trib><tribMun><tribISSQN>1</tribISSQN><pAliq>2.00</pAliq><tpRetISSQN>{tp_ret_iss}</tpRetISSQN></tribMun>"
            f"<tribFed>{pc}{f'<vRetIRRF>{irrf}</vRetIRRF>' if irrf else ''}{f'<vRetCSLL>{csll}</vRetCSLL>' if csll else ''}</tribFed>"
            f"<totTrib><indTotTrib>0</indTotTrib></totTrib></trib></valores></infDPS></DPS></infNFSe></NFSe>")


def send(admin, company, *xmls):
    r = admin.post(f"/api/companies/{company}/nfse/files",
                   files=[("files", (f"{i}.xml", x.encode(), "text/xml")) for i, x in enumerate(xmls)])
    assert r.status_code == 200, r.text
    return r.json()


def docs(admin, company):
    r = admin.get(f"/api/companies/{company}/nfse/documents", params={"start": "2026-01-01", "end": "2026-12-31"})
    return {d["numero"]: d for d in r.json()["notas"]}


def entry(admin, company, eid):
    e = admin.get(f"/api/companies/{company}/entries/{eid}").json()
    return e, {(p["codigo"], p["historico"]): (Decimal(p["debito"]), Decimal(p["credito"])) for p in e["partidas"]}


def test_imported_notes_generate_entries_and_titles(admin, company):
    c = f"/api/companies/{company}"
    res = send(admin, company,
               nota(1, toma=TOMADOR),  # prestado, com ISS e federais retidos pelo tomador
               nota(2, emit=OUTRO, toma=VALID_CNPJ, serv="2000.00", iss="100.00", irrf="30.00", pis="13.00",
                    cofins="60.00", csll="20.00", tp_ret_iss="2", desc="50.00"),  # tomado, com retenções e desconto
               nota(3, toma=TOMADOR, serv="5000.00", iss="250.00", tp_ret_iss="1", irrf=None, pis=None, cofins=None,
                    csll=None))  # prestado sem retenção: ISS próprio (não optante)
    assert res["novas"] == 3
    d = docs(admin, company)
    assert all(d[n]["contabil"]["situacao"] == "LANCADA" for n in ("1", "2", "3")), d

    e, lines = entry(admin, company, d["1"]["contabil"]["lancamento_id"])
    assert e["origem"] == "FISCAL" and e["data"] == "2026-03-10" and e["documento"] == "NFS-e nº 1"
    assert lines[("1.1.2.01", "A receber de Tomador 1122")] == (Decimal("9185.00"), 0)
    assert lines[("1.1.4.03", "IRRF retido pelo tomador")] == (Decimal("150.00"), 0)
    assert lines[("1.1.4.03", "PIS retido pelo tomador")] == (Decimal("65.00"), 0)
    assert lines[("1.1.4.03", "COFINS retido pelo tomador")] == (Decimal("300.00"), 0)
    assert lines[("1.1.4.03", "CSLL retido pelo tomador")] == (Decimal("100.00"), 0)
    assert lines[("3.2.03", "ISS retido pelo tomador")] == (Decimal("200.00"), 0)
    assert lines[("3.1.02", "Serviço prestado a Tomador 1122")] == (0, Decimal("10000.00"))
    assert len(lines) == 7

    e, lines = entry(admin, company, d["2"]["contabil"]["lancamento_id"])
    assert lines[("4.2.2.07", "Serviço tomado de Prestador 1144")] == (Decimal("2000.00"), 0)
    assert lines[("2.1.1.01", "A pagar a Prestador 1144")] == (0, Decimal("1727.00"))
    assert lines[("2.1.3.99", "IRRF retido de Prestador 1144")] == (0, Decimal("30.00"))
    assert lines[("2.1.3.03", "ISS retido de Prestador 1144")] == (0, Decimal("100.00"))
    assert lines[("3.3.03", "Descontos na nota")] == (0, Decimal("50.00"))

    e, lines = entry(admin, company, d["3"]["contabil"]["lancamento_id"])
    assert lines[("3.1.02", "Serviço prestado a Tomador 1122")] == (0, Decimal("5000.00"))
    assert lines[("3.2.03", "ISS próprio sobre o serviço")] == (Decimal("250.00"), 0)
    assert lines[("2.1.3.03", "ISS próprio a recolher")] == (0, Decimal("250.00"))

    rec = admin.get(f"{c}/titles", params={"kind": "RECEBER"}).json()["itens"]
    pag = admin.get(f"{c}/titles", params={"kind": "PAGAR"}).json()["itens"]
    assert sorted(Decimal(t["valor"]) for t in rec) == [Decimal("5000.00"), Decimal("9185.00")]
    assert [Decimal(t["valor"]) for t in pag] == [Decimal("1727.00")]
    assert rec[0]["vencimento"] == "2026-04-09"  # emissão + 30 dias (padrão)
    parties = admin.get(f"{c}/parties").json()
    assert {p["documento"] for p in parties} >= {TOMADOR, OUTRO}

    # cancelamento: título cancelado e lançamento estornado
    assert send(admin, company, event_xml(3))["eventos"] == 1
    d = docs(admin, company)
    assert d["3"]["situacao"] == "CANCELADA" and d["3"]["contabil"]["situacao"] == "ESTORNADA"
    e, _ = entry(admin, company, d["3"]["contabil"]["lancamento_id"])
    assert e["status"] == "ESTORNADO"
    assert admin.get(f"{c}/titles/{d['3']['contabil']['titulo_id']}").json()["status"] == "CANCELADO"

    # cancelamento de nota com título já recebido: fica para o usuário resolver
    t1 = d["1"]["contabil"]["titulo_id"]
    r = admin.post(f"{c}/titles/{t1}/settlements", json={"date": "2026-04-05", "principal": "9185.00"})
    assert r.status_code == 201, r.text
    send(admin, company, event_xml(1))
    d = docs(admin, company)
    assert d["1"]["contabil"]["situacao"] == "ATENCAO" and "baixa" in d["1"]["contabil"]["mensagem"]


def test_missing_accounts_then_post_pending_and_ignore(admin, company):
    c = f"/api/companies/{company}"
    cfg = admin.get(f"{c}/nfse/accounting").json()
    contas = {x["funcao"]: x["conta_id"] for x in cfg["contas"]}
    assert all(contas.values()) and cfg["prazo_receber"] == 30
    accounts = admin.get(f"{c}/accounts").json()
    sint = next(a for a in accounts if a["codigo"] == "3.1")
    r = admin.put(f"{c}/nfse/accounting", json={"contas": {**contas, "receita": sint["id"]}})
    assert r.status_code == 422 and "analítica" in r.json()["detail"]
    receita = next(a for a in accounts if a["codigo"] == "3.1.02")
    assert admin.patch(f"{c}/accounts/{receita['id']}", json={"is_active": False}).status_code == 200
    out = admin.put(f"{c}/nfse/accounting", json={"contas": {**contas, "receita": None}, "prazo_receber": 15}).json()
    assert next(x for x in out["contas"] if x["funcao"] == "receita")["conta_id"] is None  # padrão inativo: sem conta

    # sem a conta de receita, as notas ficam guardadas e "não lançadas", com o motivo
    assert send(admin, company, nota(10, toma=TOMADOR), nota(11, toma=TOMADOR, comp="2026-04"))["novas"] == 2
    d = docs(admin, company)
    assert d["10"]["contabil"]["situacao"] == "ERRO" and "Receita de prestação de serviços" in d["10"]["contabil"]["mensagem"]
    assert d["10"]["contabil"]["lancamento_id"] is None
    assert admin.get(f"{c}/nfse/config").json()["contab_pendentes"] == 2
    assert admin.get(f"{c}/titles", params={"kind": "RECEBER"}).json()["itens"] == []

    r = admin.post(f"{c}/nfse/documents/{d['11']['id']}/ignore", json={"motivo": "Receita já lançada pelo extrato"})
    assert r.status_code == 200 and r.json()["contabil"]["situacao"] == "IGNORADA"
    assert admin.post(f"{c}/nfse/documents/{d['11']['id']}/ignore", json={"motivo": "de novo"}).status_code == 409

    admin.patch(f"{c}/accounts/{receita['id']}", json={"is_active": True})
    admin.put(f"{c}/nfse/accounting", json={"contas": contas, "prazo_receber": 15})
    res = admin.post(f"{c}/nfse/accounting/post", json={"start": "2026-01-01", "end": "2026-12-31"}).json()
    assert res == {"lancadas": 1, "erros": 0, "sem_lancamento": 0, "mensagens": []}
    d = docs(admin, company)
    assert d["10"]["contabil"]["situacao"] == "LANCADA" and d["11"]["contabil"]["situacao"] == "IGNORADA"
    t = admin.get(f"{c}/titles", params={"kind": "RECEBER"}).json()["itens"]
    assert [x["vencimento"] for x in t] == ["2026-03-25"]  # prazo de 15 dias

    # estorno manual do lançamento em Lançamentos: a nota acompanha
    r = admin.post(f"{c}/entries/{d['10']['contabil']['lancamento_id']}/reverse", json={"reason": "Lançado em duplicidade"})
    assert r.status_code == 201, r.text
    assert docs(admin, company)["10"]["contabil"]["situacao"] == "ESTORNADA"


def test_emitter_settings_from_xml(admin, company):
    c = f"/api/companies/{company}/nfse/emit-config/from-xml"
    r = admin.post(c)
    assert r.status_code == 404 and "Nenhuma NFS-e emitida" in r.json()["detail"]
    r = admin.post(c, files={"file": ("n.xml", nota(1, emit=OUTRO, toma=VALID_CNPJ).encode(), "text/xml")})
    assert r.status_code == 422 and "prestadora" in r.json()["detail"]
    send(admin, company, nota(5, ndps=41), nota(6, ndps=42, comp="2026-04"))
    x = nota(7, ndps=40, op_simp="3", comp="2026-02")
    r = admin.post(c, files={"file": ("n.xml", x.encode(), "text/xml")})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["c_trib_nac"] == "171901" and s["c_trib_mun"] == "001" and s["c_nbs"] == "118064000"
    assert s["op_simp_nac"] == "3" and s["reg_ap_trib_sn"] == "1" and s["reg_esp_trib"] == "0" and s["aliquota"] == "2.00"
    assert s["serie"] == "7" and s["ultimo_numero"] == 40 and s["proximo_numero"] == 43  # maior já importado: 42
    assert s["descricao"] == "Consultoria em gestão empresarial" and s["municipio"] == "3550308"
    last = admin.post(c).json()  # sem arquivo: a última nota emitida importada
    assert last["ultimo_numero"] == 42 and last["op_simp_nac"] == "1" and last["proximo_numero"] == 43


def test_reimport_old_notes(admin, company, db):
    """Notas importadas antes da contabilização automática: reimportar relê o XML e lança (uma a uma ou em lote)."""
    from sqlalchemy import update
    from app.models import NfseDocument
    c = f"/api/companies/{company}"
    assert send(admin, company, nota(20, toma=TOMADOR), nota(21, toma=TOMADOR), nota(22, toma=TOMADOR))["novas"] == 3
    d = docs(admin, company)
    # simula o estado deixado pela migração 0009: sem lançamento e com dados desatualizados
    for n in ("20", "21", "22"):
        r = admin.post(f"{c}/entries/{d[n]['contabil']['lancamento_id']}/reverse", json={"reason": "Teste de reimportação"})
        assert r.status_code == 201, r.text
    db.execute(update(NfseDocument).where(NfseDocument.id.in_([d[n]["id"] for n in ("20", "21", "22")])).values(
        contab_status="PENDENTE", contab_message="Importada antes da contabilização automática.", entry_id=None,
        title_id=None, tomador_nome=None, descricao=None))
    db.commit()
    d = docs(admin, company)
    assert d["20"]["contabil"]["situacao"] == "PENDENTE" and d["20"]["tomador"]["nome"] is None

    r = admin.post(f"{c}/nfse/documents/{d['20']['id']}/reimport")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["contabil"]["situacao"] == "LANCADA" and out["contabil"]["lancamento_id"]
    assert out["tomador"]["nome"] == "Tomador 1122" and out["descricao"] == "Consultoria em gestão empresarial"
    assert admin.post(f"{c}/nfse/documents/{d['20']['id']}/reimport").status_code == 409  # já lançada

    # marcada para não lançar: reimportar desfaz a escolha
    admin.post(f"{c}/nfse/documents/{d['21']['id']}/ignore", json={"motivo": "Receita já lançada pelo extrato"})
    assert admin.post(f"{c}/nfse/documents/{d['21']['id']}/reimport").json()["contabil"]["situacao"] == "LANCADA"

    # em lote, pelo período
    res = admin.post(f"{c}/nfse/accounting/post", json={"start": "2026-03-01", "end": "2026-03-31"}).json()
    assert res["lancadas"] == 1
    d = docs(admin, company)
    assert d["22"]["contabil"]["situacao"] == "LANCADA" and d["22"]["tomador"]["nome"] == "Tomador 1122"


def test_rebuild_after_deleting_all_entries(admin, company):
    """Cenário do usuário: notas lançadas e baixadas pelo extrato, depois "Excluir todos os lançamentos". A rotina relança
    as notas, o extrato baixa os títulos de novo e Clientes fica só com o que está em aberto; o razão pode ocultar os pares."""
    from tests.conftest import ofx
    c = f"/api/companies/{company}"
    admin.post(f"{c}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"})
    simples = dict(toma=TOMADOR, tp_ret_iss="1", irrf=None, pis=None, cofins=None, csll=None, op_simp="3", comp="2025-12")
    send(admin, company, nota(40, serv="5000.00", iss="100.00", **simples), nota(41, serv="1000.00", iss="20.00", **simples))
    admin.post(f"{c}/ofx-imports", files={"file": ("x.ofx", ofx("itau_sgml.ofx"))})
    clientes = next(a for a in admin.get(f"{c}/accounts").json() if a["codigo"] == "1.1.2.01")
    q = {"start": "2025-12-01", "end": "2026-01-31"}
    razao = admin.get(f"{c}/reports/ledger/{clientes['id']}", params=q).json()
    assert razao["saldo_final"] == {"valor": "1000.00", "dc": "D"}  # a nota 40 foi recebida pelo extrato, a 41 não

    r = admin.post(f"{c}/entries/reverse-all", json={"reason": "Refazer tudo", "confirmacao": "EXCLUIR"}).json()
    assert r["nao_estornados"] == 0
    assert admin.get(f"{c}/reports/ledger/{clientes['id']}", params=q).json()["saldo_final"]["valor"] == "0.00"
    notas = admin.get(f"{c}/nfse/documents", params={"start": "2025-12-01", "end": "2025-12-31"}).json()["notas"]
    assert {d["contabil"]["situacao"] for d in notas} == {"ESTORNADA"}

    # sem a opção, a rotina não relança; com ela, relança e o extrato baixa de novo
    assert admin.post(f"{c}/nfse/accounting/post", json={}).json()["lancadas"] == 0
    assert admin.post(f"{c}/nfse/accounting/post", json={"relancar_estornadas": True}).json()["lancadas"] == 2
    razao = admin.get(f"{c}/reports/ledger/{clientes['id']}", params=q).json()
    assert razao["saldo_final"] == {"valor": "1000.00", "dc": "D"}
    limpo = admin.get(f"{c}/reports/ledger/{clientes['id']}", params={**q, "ocultar_estornados": True}).json()
    assert limpo["saldo_final"] == razao["saldo_final"] and limpo["omitidos"] > 0
    assert len(limpo["movimentos"]) == 3  # nota 40, recebimento da nota 40 e nota 41
    assert not any(m["estorno"] for m in limpo["movimentos"])
    assert all(m["historico"].startswith("Estorno do lançamento") for m in razao["movimentos"] if m["estorno"])
    # Apagar estornos: o razão fica só com os lançamentos atuais, mesmo saldo, e as notas continuam lançadas
    r = admin.post(f"{c}/entries/purge-reversals", json={"reason": "Limpar o livro", "confirmacao": "APAGAR"})
    assert r.status_code == 200 and r.json()["bloqueados"] == 0, r.text
    final = admin.get(f"{c}/reports/ledger/{clientes['id']}", params=q).json()
    assert final["saldo_final"] == razao["saldo_final"] and len(final["movimentos"]) == 3 and final["omitidos"] == 0
    notas = admin.get(f"{c}/nfse/documents", params={"start": "2025-12-01", "end": "2025-12-31"}).json()["notas"]
    assert {d["contabil"]["situacao"] for d in notas} == {"LANCADA"}
    assert admin.post(f"{c}/nfse/accounting/post", json={"relancar_estornadas": True}).json()["lancadas"] == 0
