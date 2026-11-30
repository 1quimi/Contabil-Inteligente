from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import OTHER_CNPJ, PASSWORD, accounts_by_key, create_company, setup_admin


def test_setup_only_once_and_requires_strong_password(client):
    assert client.get("/api/auth/status").json() == {"configurado": False}
    r = client.post("/api/auth/setup", json={"office_name": "X", "name": "A", "email": "a@a.com", "password": "fraca"})
    assert r.status_code == 422
    setup_admin(client)
    r = client.post("/api/auth/setup", json={"office_name": "Escritório X", "name": "Admin", "email": "b@a.com", "password": PASSWORD})
    assert r.status_code == 409


def test_login_logout_and_lockout(client):
    setup_admin(client)
    c = TestClient(app)
    assert c.get("/api/auth/me").status_code == 401
    for _ in range(5):
        assert c.post("/api/auth/login", json={"email": "admin@escritorio.com.br", "password": "errada123"}).status_code == 401
    r = c.post("/api/auth/login", json={"email": "admin@escritorio.com.br", "password": PASSWORD})
    assert r.status_code == 423
    actions = [a["acao"] for a in client.get("/api/audit").json()]
    assert "login.bloqueio_aplicado" in actions and "login.falha" in actions
    # Senha nunca aparece na auditoria
    assert PASSWORD not in str(client.get("/api/audit").json())


def test_session_cookie_is_httponly_and_logout_revokes(client):
    c = TestClient(app)
    r = c.post("/api/auth/setup", json={"office_name": "Escritório E", "name": "Admin", "email": "x@x.com", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = c.cookies.get("ci_session")
    assert c.post("/api/auth/logout").status_code == 200
    c2 = TestClient(app)
    c2.cookies.set("ci_session", token)
    assert c2.get("/api/auth/me").status_code == 401


def _user(admin, email, role, temp="Temporaria123"):
    r = admin.post("/api/users", json={"name": email, "email": email, "role": role, "temporary_password": temp})
    assert r.status_code == 201, r.text
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"email": email, "password": temp}).json()["must_change_password"] is True
    return r.json()["id"], c


def test_permissions_by_company_and_role(admin, company):
    other = create_company(admin, cnpj=OTHER_CNPJ, razao_social="Outra Empresa SA")
    uid, cli = _user(admin, "cliente@empresa.com", "AUXILIAR")
    # Sem acesso liberado, a empresa "não existe" para o usuário
    assert cli.get(f"/api/companies/{company}/accounts").status_code == 404
    assert admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "CLIENTE"}]).status_code == 200
    assert cli.get(f"/api/companies/{company}/accounts").status_code == 200
    assert cli.get(f"/api/companies/{other}/accounts").status_code == 404
    k = accounts_by_key(admin, company)
    r = cli.post(f"/api/companies/{company}/entries", json={"date": "2026-01-01", "history": "x", "lines": [
        {"account_id": k["caixa"]["id"], "debit": "1"}, {"account_id": k["capital_social"]["id"], "credit": "1"}]})
    assert r.status_code == 403
    assert cli.get("/api/users").status_code == 403
    me = cli.get("/api/auth/me").json()
    assert [e["id"] for e in me["empresas"]] == [company]


def test_offices_are_isolated(client):
    a = setup_admin(client)
    company_a = create_company(a)
    # Segundo escritório (cliente separado), criado diretamente no banco
    from app.db import get_db
    from app.models import Office, Role, User
    from app.security import hash_password
    db = next(get_db())
    o = Office(name="Outro escritório")
    db.add(o)
    db.flush()
    db.add(User(office_id=o.id, name="B", email="b@outro.com", password_hash=hash_password(PASSWORD), role=Role.ADMIN, is_active=True))
    db.commit()
    db.close()
    b = TestClient(app)
    assert b.post("/api/auth/login", json={"email": "b@outro.com", "password": PASSWORD}).status_code == 200
    assert b.get(f"/api/companies/{company_a}").status_code == 404
    assert b.get("/api/companies").json() == []
    assert b.get("/api/audit").json() == [] or all(x["empresa_id"] != company_a for x in b.get("/api/audit").json())
    # Mesmo CNPJ pode existir em escritórios diferentes, com dados separados
    assert b.post("/api/companies", json={"razao_social": "Cópia", "cnpj": "11222333000181", "regime_tributario": "LUCRO_PRESUMIDO"}).status_code == 201


def test_company_validation_and_sensitive_fields(admin):
    r = admin.post("/api/companies", json={"razao_social": "X", "cnpj": "11222333000182", "regime_tributario": "MEI"})
    assert r.status_code == 422 and "CNPJ" in r.json()["detail"]
    cid = create_company(admin, responsavel_cpf="529.982.247-25", responsavel_nome="Fulano", uf="sp", cep="01310-100")
    c = admin.get(f"/api/companies/{cid}").json()
    assert c["responsavel_cpf"] == "***.982.247-**" and c["uf"] == "SP"
    from app.db import get_db
    from sqlalchemy import text
    db = next(get_db())
    raw = db.execute(text("select responsavel_cpf from companies where id = :i"), {"i": cid}).scalar()
    db.close()
    assert "52998224725" not in raw  # criptografado em repouso
    assert "52998224725" not in str(admin.get("/api/audit").json())
