import os
from pathlib import Path

from cryptography.fernet import Fernet

os.environ.setdefault("CI_DATABASE_URL", os.environ.get("CI_TEST_DATABASE_URL",
                      "postgresql+psycopg://contabil:contabil@localhost:5432/contabil_test"))
os.environ["CI_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["CI_ESOCIAL_POLL_SECONDS"] = "0"
os.environ["CI_ESOCIAL_IMPORT_SYNC"] = "1"
os.environ["CI_BACKUP_CHECK_SECONDS"] = "0"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import get_db, get_engine  # noqa: E402
from app.main import app  # noqa: E402

get_settings.cache_clear()
BASE = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PASSWORD = "SenhaForte123"
VALID_CNPJ = "11222333000181"
OTHER_CNPJ = "11444777000161"
OFFICIAL_TABLES: list[dict] = []


@pytest.fixture(scope="session", autouse=True)
def migrated():
    eng = get_engine()
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(str(BASE / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE / "alembic"))
    command.upgrade(cfg, "head")
    with eng.connect() as c:  # tabelas legais oficiais semeadas pela migração (preservadas entre testes)
        OFFICIAL_TABLES[:] = [dict(r._mapping) for r in c.execute(text(
            "select kind::text as kind, valid_from, data::text as data, source from tax_tables where office_id is null"))]
    yield


@pytest.fixture(autouse=True)
def clean():
    eng = get_engine()
    with eng.begin() as c:
        tables = [r[0] for r in c.execute(text(
            "select tablename from pg_tables where schemaname='public' and tablename <> 'alembic_version'"))]
        c.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
        for row in OFFICIAL_TABLES:
            c.execute(text("insert into tax_tables (kind, valid_from, data, source) "
                           "values (CAST(:kind AS tax_table_kind), :valid_from, CAST(:data AS JSONB), :source)"), row)
    yield


@pytest.fixture
def db():
    gen = get_db()
    s = next(gen)
    yield s
    s.rollback()
    s.close()


@pytest.fixture
def client():
    return TestClient(app)


def setup_admin(client, email="admin@escritorio.com.br", office="Escritório Teste"):
    r = client.post("/api/auth/setup", json={"office_name": office, "name": "Admin", "email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return client


def create_company(client, cnpj=VALID_CNPJ, **extra):
    body = {"razao_social": "Empresa Teste Ltda", "cnpj": cnpj, "regime_tributario": "SIMPLES_NACIONAL", **extra}
    r = client.post("/api/companies", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def admin(client):
    return setup_admin(client)


@pytest.fixture
def company(admin):
    return create_company(admin)


def accounts_by_key(client, company_id):
    return {a["funcao"]: a for a in client.get(f"/api/companies/{company_id}/accounts").json() if a["funcao"]}


def accounts_by_code(client, company_id):
    return {a["codigo"]: a for a in client.get(f"/api/companies/{company_id}/accounts").json()}


def post_entry(client, company_id, date, history, lines, expect=201):
    r = client.post(f"/api/companies/{company_id}/entries", json={"date": date, "history": history, "lines": lines})
    assert r.status_code == expect, r.text
    return r.json()


def ofx(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()
