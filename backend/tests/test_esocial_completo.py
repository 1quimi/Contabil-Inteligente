"""eSocial: retificação e exclusão (S-3000) de eventos aceitos, reabertura (S-1298), S-1280, S-2205, sócios sem vínculo
(S-2300/S-2399) e SST (S-2210, S-2220, S-2240). A aceitação é marcada direto no banco: o envio real é testado em
test_esocial.py com respostas do eSocial simuladas no transporte."""
from lxml import etree
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_engine
from app.models import ESocialEvent
from app.services import esocial as svc
from tests.test_esocial import ESOCIAL_DATA, _all_valid, _company_ready, _config, _employee, _gen

NS = {"e": "*"}


def _accept(ev_id: int, receipt: str) -> None:
    """Marca o evento como aceito (como faria a consulta do lote) e aplica o efeito sobre o evento referenciado."""
    with Session(get_engine()) as db:
        ev = db.get(ESocialEvent, ev_id)
        ev.status, ev.receipt = svc.ESocialStatus.ACEITO, receipt
        svc._on_accepted(db, ev)
        db.commit()


def _xml(ev_id: int) -> etree._Element:
    with get_engine().connect() as conn:
        return etree.fromstring(conn.execute(text("select xml from esocial_events where id = :i"), {"i": ev_id}).scalar().encode())


def _val(root, tag):
    r = root.xpath(f"//*[local-name()='{tag}']")
    return r[0].text if r else None


def _ready(admin, company):
    _company_ready(admin, company)
    _config(admin, company)
    _gen(admin, company, tipo="TABELAS")


def _event(admin, company, ev_id):
    return admin.get(f"/api/companies/{company}/esocial/events/{ev_id}").json()


def test_rectify_and_exclude_accepted_event(admin, company):
    _ready(admin, company)
    e = _employee(admin, company)
    base = f"/api/companies/{company}/esocial"
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    adm = _gen(admin, company, tipo="S-2200", id=e["id"])["eventos"][0]
    assert _val(_xml(adm["id"]), "indRetif") == "1"

    # Pendente ainda não pode ser retificado nem excluído
    assert admin.post(f"{base}/events/{adm['id']}/rectify").status_code == 422
    _accept(adm["id"], "1.1.0000000000000000001")
    ev = _event(admin, company, adm["id"])
    assert ev["pode_retificar"] and ev["pode_excluir"]

    # Gerar de novo não duplica: pede retificação
    r = _gen(admin, company, expect=409, tipo="S-2200", id=e["id"])
    assert "Retificar" in r["detail"]

    # Retificação: indRetif=2 com o recibo do aceito; o aceito continua valendo até a retificação ser aceita
    admin.patch(f"/api/companies/{company}/employees/{e['id']}", json={"name": "Maria Souza Lima"})
    r = admin.post(f"{base}/events/{adm['id']}/rectify")
    assert r.status_code == 201, r.text
    ret = r.json()
    assert ret["situacao"] == "PENDENTE" and ret["retificacao"] and ret["recibo_referenciado"] == "1.1.0000000000000000001"
    x = _xml(ret["id"])
    assert _val(x, "indRetif") == "2" and _val(x, "nrRecibo") == "1.1.0000000000000000001" and _val(x, "nmTrab") == "Maria Souza Lima"
    assert _event(admin, company, adm["id"])["situacao"] == "ACEITO"
    _accept(ret["id"], "1.1.0000000000000000002")
    assert _event(admin, company, adm["id"])["situacao"] == "RETIFICADO"

    # Nova retificação usa o recibo da última versão aceita
    r2 = admin.post(f"{base}/events/{ret['id']}/rectify").json()
    assert _val(_xml(r2["id"]), "nrRecibo") == "1.1.0000000000000000002"

    # Exclusão (S-3000) do evento aceito
    r = admin.post(f"{base}/events/{ret['id']}/exclude")
    assert r.status_code == 201, r.text
    exc = r.json()
    assert exc["tipo"] == "S-3000" and exc["situacao"] == "PENDENTE", exc
    x = _xml(exc["id"])
    assert _val(x, "tpEvento") == "S-2200" and _val(x, "nrRecEvt") == "1.1.0000000000000000002" and _val(x, "cpfTrab") == "52998224725"
    assert admin.post(f"{base}/events/{ret['id']}/exclude").status_code == 201  # regerar substitui o pendente
    _accept(exc["id"] + 1, "1.1.0000000000000000003")
    assert _event(admin, company, ret["id"])["situacao"] == "EXCLUIDO"
    # Excluída a admissão, ela volta às pendências e pode ser enviada de novo como original
    pend = admin.get(f"{base}/pending").json()["pendentes"]
    assert any(p["tipo"] == "S-2200" and p["id"] == e["id"] for p in pend)
    novo = _gen(admin, company, tipo="S-2200", id=e["id"])["eventos"][0]
    assert _val(_xml(novo["id"]), "indRetif") == "1"

    # Tabelas não se retificam nem se excluem pelo S-3000
    s1000 = admin.get(f"{base}/events", params={"tipo": "S-1000"}).json()["eventos"][0]
    _accept(s1000["id"], "1.1.0000000000000000009")
    assert admin.post(f"{base}/events/{s1000['id']}/rectify").status_code == 422
    assert admin.post(f"{base}/events/{s1000['id']}/exclude").status_code == 422


def test_registration_change_after_admission(admin, company):
    _ready(admin, company)
    e = _employee(admin, company)
    base = f"/api/companies/{company}/esocial"
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    # Antes da admissão transmitida, alterações não geram S-2205 (o S-2200 leva o cadastro atual)
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json={**ESOCIAL_DATA, "grau_instr": "10"})
    adm = _gen(admin, company, tipo="S-2200", id=e["id"])["eventos"][0]
    assert not [p for p in admin.get(f"{base}/pending").json()["pendentes"] if p["tipo"] == "S-2205"]
    _accept(adm["id"], "1.1.0000000000000000011")

    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json={**ESOCIAL_DATA, "grau_instr": "10", "cep": "20040-020",
                                                                             "cod_municipio": "3304557", "uf": "RJ"})
    admin.post(f"/api/companies/{company}/employees/{e['id']}/dependents",
               json={"name": "Ana Souza", "relation": "FILHO", "birth_date": "2020-03-01"})
    pend = [p for p in admin.get(f"{base}/pending").json()["pendentes"] if p["tipo"] == "S-2205"]
    assert len(pend) == 1  # a última alteração cobre as anteriores
    ev = _gen(admin, company, tipo="S-2205", id=pend[0]["id"])
    _all_valid(ev)
    x = _xml(ev["eventos"][0]["id"])
    assert _val(x, "uf") == "RJ" and _val(x, "nmDep") == "Ana Souza"
    assert not [p for p in admin.get(f"{base}/pending").json()["pendentes"] if p["tipo"] == "S-2205"]


def test_partner_start_and_end(admin, company):
    _ready(admin, company)
    base = f"/api/companies/{company}/esocial"
    s = _employee(admin, company, registration="900", name="Carlos Sócio", cpf="390.533.447-05", kind="SOCIO",
                  job_title="Sócio administrador", salary="5000", admission_date="2020-01-01")
    r = _gen(admin, company, expect=422, tipo="S-2300", id=s["id"])
    assert "sexo" in r["detail"]
    admin.put(f"/api/companies/{company}/employees/{s['id']}/esocial", json={"sexo": "M", "raca_cor": "1", "grau_instr": "09"})
    ev = _gen(admin, company, tipo="S-2300", id=s["id"])
    _all_valid(ev)
    x = _xml(ev["eventos"][0]["id"])
    assert _val(x, "codCateg") == "723" and _val(x, "dtInicio") == "2020-01-01" and _val(x, "nmCargo") == "Sócio administrador"
    assert _val(x, "vrSalFx") is None  # remuneração no S-2300 só para diretores (721/722)

    # Término: sem S-2300 aceito não há S-2399 a gerar
    r = admin.post(f"/api/companies/{company}/employees/{s['id']}/tsv-end", json={"data": "2026-04-30", "motivo": "99"})
    assert r.status_code == 200, r.text
    assert _gen(admin, company, expect=422, tipo="S-2399", id=s["id"])["detail"].startswith("O início")
    _accept(ev["eventos"][0]["id"], "1.1.0000000000000000021")
    pend = admin.get(f"{base}/pending").json()["pendentes"]
    assert any(p["tipo"] == "S-2399" and p["id"] == s["id"] for p in pend)
    end = _gen(admin, company, tipo="S-2399", id=s["id"])
    _all_valid(end)
    x = _xml(end["eventos"][0]["id"])
    assert _val(x, "dtTerm") == "2026-04-30" and _val(x, "mtvDesligTSV") == "99" and _val(x, "codCateg") == "723"


def test_reopening_and_complementary_info(admin, company):
    _company_ready(admin, company)
    _config(admin, company, class_trib="03", ind_simples=3)
    base = f"/api/companies/{company}/esocial"
    comp = {"fator_mes": "35.5", "fator_13": "30"}
    ev = _gen(admin, company, tipo="S-1280", periodo="2026-03", complementar=comp)
    _all_valid(ev)
    x = _xml(ev["eventos"][0]["id"])
    assert _val(x, "fatorMes") == "35.50" and _val(x, "perApur") == "2026-03"
    _accept(ev["eventos"][0]["id"], "1.1.0000000000000000031")
    fech = _gen(admin, company, tipo="S-1299", periodo="2026-03")["eventos"][0]
    assert _val(_xml(fech["id"]), "evtInfoComplPer") == "S"
    # Sem fechamento aceito não há reabertura
    assert _gen(admin, company, expect=422, tipo="S-1298", periodo="2026-03")["detail"].startswith("O período")
    _accept(fech["id"], "1.1.0000000000000000032")

    # Período fechado: retificar, excluir ou gerar periódicos exige a reabertura
    s1280 = ev["eventos"][0]["id"]
    assert admin.post(f"{base}/events/{s1280}/rectify").status_code == 409
    assert admin.post(f"{base}/events/{s1280}/exclude").status_code == 409
    assert _gen(admin, company, expect=409, tipo="S-1299", periodo="2026-03")
    reab = _gen(admin, company, tipo="S-1298", periodo="2026-03")
    _all_valid(reab)
    _accept(reab["eventos"][0]["id"], "1.1.0000000000000000033")

    # Reaberto: retificação do S-1280 com os dados guardados e novo fechamento
    r = admin.post(f"{base}/events/{s1280}/rectify")
    assert r.status_code == 201, r.text
    x = _xml(r.json()["id"])
    assert _val(x, "indRetif") == "2" and _val(x, "fatorMes") == "35.50"
    fech2 = _gen(admin, company, tipo="S-1299", periodo="2026-03")["eventos"][0]
    assert fech2["situacao"] == "PENDENTE"
    # Fatores de atividades concomitantes só valem para a classificação 03
    _config(admin, company, class_trib="99")
    assert _gen(admin, company, expect=422, tipo="S-1280", periodo="2026-04", complementar=comp)


ASO = {"tpExameOcup": 1, "dtAso": "2026-03-10", "resAso": 1,
       "exames": [{"dtExm": "2026-03-10", "procRealizado": "0295"}],
       "nmMed": "Dra. Paula Reis", "nrCRM": "123456", "ufCRM": "SP",
       "nmResp": "Dr. João Prado", "crmResp": "654321", "ufCrmResp": "SP"}
RISCO = {"dtIniCondicao": "2026-01-01", "dscSetor": "Administrativo", "dscAtivDes": "Atividades administrativas em escritório",
         "agentes": [{"codAgNoc": "09.01.001"}], "responsaveis": [{"cpf": "390.533.447-05", "ideOC": 4, "nrOC": "5060", "ufOC": "SP"}]}
CAT = {"cat": {"dtAcid": "2026-03-15", "tpAcid": 1, "hrAcid": "1030", "hrsTrabAntesAcid": "0230", "tpCat": 1,
               "codSitGeradora": "200004300", "codParteAting": "753030000", "lateralidade": 2, "codAgntCausador": "302010300",
               "houveAfast": True, "ultDiaTrab": "2026-03-15"},
       "local": {"tpLocal": 1, "dscLograd": "Rua das Flores", "nrLograd": "100", "cep": "01001000", "codMunic": "3550308",
                 "uf": "SP", "cnpjLocal": None},
       "atestado": {"dtAtendimento": "2026-03-15", "hrAtendimento": "1130", "indInternacao": False, "durTrat": 7, "indAfast": True,
                    "dscLesao": "702000000", "codCID": "S610", "nmEmit": "Dr. Carlos Lima", "ideOC": 1, "nrOC": "11111", "ufOC": "SP"}}


def test_sst_records_generate_valid_events(admin, company):
    _ready(admin, company)
    e = _employee(admin, company)
    base = f"/api/companies/{company}/esocial"
    ids = []
    for tipo, key, body in (("S-2220", "aso", ASO), ("S-2240", "risco", RISCO), ("S-2210", "cat", CAT)):
        r = admin.post(f"{base}/sst", json={"employee_id": e["id"], "tipo": tipo, key: body})
        assert r.status_code == 201, r.text
        ids.append((tipo, r.json()["id"]))
    bad = admin.post(f"{base}/sst", json={"employee_id": e["id"], "tipo": "S-2240", "risco": {**RISCO, "agentes": [{"codAgNoc": "9.1"}]}})
    assert bad.status_code == 422
    pend = [p for p in admin.get(f"{base}/pending").json()["pendentes"] if p["tipo"] in ("S-2210", "S-2220", "S-2240")]
    assert sorted(p["tipo"] for p in pend) == ["S-2210", "S-2220", "S-2240"]
    for tipo, rid in ids:
        ev = _gen(admin, company, tipo=tipo, id=rid)
        _all_valid(ev)
        x = _xml(ev["eventos"][0]["id"])
        assert _val(x, "cpfTrab") == "52998224725" and _val(x, "matricula") == "001"
    x = _xml(ev["eventos"][0]["id"])  # CAT
    assert _val(x, "codCID") == "S610" and _val(x, "indCatObito") == "N"

    # Correção depois de aceito: edita o registro e retifica
    aso_id = ids[0][1]
    rec = next(r for r in admin.get(f"{base}/sst").json()["registros"] if r["id"] == aso_id)
    _accept(rec["evento"]["id"], "1.1.0000000000000000041")
    r = admin.put(f"{base}/sst/{aso_id}", json={"employee_id": e["id"], "tipo": "S-2220", "aso": {**ASO, "resAso": 2}})
    assert r.status_code == 200 and r.json()["evento"]["situacao"] == "ACEITO"
    r = admin.post(f"{base}/events/{rec['evento']['id']}/rectify")
    assert r.status_code == 201, r.text
    x = _xml(r.json()["id"])
    assert _val(x, "indRetif") == "2" and _val(x, "resAso") == "2"
