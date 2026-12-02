"""Fase 5: backups com pg_dump (conferência, retenção, agenda) e assistente de IA com ferramentas e propostas confirmadas."""
import datetime as dt
import hashlib
import shutil
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import BackupRun, JournalEntry
from app.services import assistant, backup
from tests.conftest import accounts_by_key

pg_dump = pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump não instalado")


@pg_dump
def test_backup_now_verified_and_retention(admin, tmp_path, db):
    folder = tmp_path / "bk"
    r = admin.put("/api/system/backups/settings", json={"ativo": True, "hora": 12, "manter": 2, "pasta": str(folder),
                                                        "copiar_chave": True})
    assert r.status_code == 200, r.text
    r = admin.put("/api/system/backups/settings", json={"ativo": True, "hora": 12, "manter": 2, "pasta": "relativa/nao"})
    assert r.status_code == 422
    r = admin.post("/api/system/backups/run")
    assert r.status_code == 200, r.text
    b = r.json()
    f = folder / b["arquivo"]
    assert b["situacao"] == "OK" and f.exists() and b["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
    assert f.read_bytes()[:5] == b"PGDMP"
    d = admin.get(f"/api/system/backups/{b['id']}/download")
    assert d.status_code == 200 and d.content == f.read_bytes()

    for _ in range(3):
        backup.run_backup(db, "AUTOMATICO")
    runs = db.scalars(select(BackupRun).where(BackupRun.kind == "AUTOMATICO").order_by(BackupRun.id)).all()
    assert [r.removed_at is not None for r in runs] == [True, False, False]
    assert not (folder / runs[0].file_name).exists() and (folder / runs[2].file_name).exists()
    assert f.exists()  # backup manual nunca é apagado pela retenção
    listed = admin.get("/api/system/backups").json()
    assert listed["pasta_atual"] == str(folder) and len(listed["execucoes"]) == 4


def test_backup_failure_recorded_and_schedule(admin, db, monkeypatch, tmp_path):
    s = backup.settings(db)
    s.folder, s.hour = str(tmp_path), 9
    db.commit()
    monkeypatch.setattr(backup, "_exe", lambda name: "/bin/false")
    run = backup.run_backup(db, "AUTOMATICO")
    assert run.status == "ERRO" and run.message
    local = dt.datetime.now().astimezone()
    # antes da hora marcada não roda; depois roda (falhou hoje há menos de 2 h: espera)
    before = local.replace(hour=8, minute=0)
    assert backup.due(db, before) is False or local.hour < 9
    run.started_at = (local - dt.timedelta(days=1)).astimezone(dt.timezone.utc)
    db.commit()
    assert backup.due(db, local.replace(hour=10)) is True
    s.enabled = False
    db.commit()
    assert backup.due(db, local.replace(hour=10)) is False


# ------------------------------------------------------------------ assistente


class FakeMessages:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def block(**kw):
    return SimpleNamespace(**kw)


def resp(blocks, stop="end_turn"):
    usage = SimpleNamespace(model_dump=lambda **k: {"input_tokens": 10, "output_tokens": 5})
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage, model="claude-opus-5-5")


@pytest.fixture
def ai(admin, monkeypatch):
    r = admin.put("/api/system/settings/ai", json={"ativo": True, "chave": "sk-ant-teste", "aceite": False})
    assert r.status_code == 422  # precisa do aceite
    r = admin.put("/api/system/settings/ai", json={"ativo": True, "chave": "sk-ant-teste", "aceite": True})
    assert r.status_code == 200 and r.json()["assistente"]["disponivel"] and "sk-ant-teste" not in r.text
    holder = {}

    def factory(key):
        assert key == "sk-ant-teste"
        return SimpleNamespace(messages=holder["m"])
    monkeypatch.setattr(assistant, "_client_factory", factory)
    return holder


def test_assistant_reads_with_tools_and_proposes(admin, company, ai):
    k = accounts_by_key(admin, company)
    caixa, capital = k["caixa"], k["capital_social"]
    ai["m"] = FakeMessages([
        resp([block(type="thinking", thinking="", signature="sig1"),
              block(type="tool_use", id="tu1", name="plano_de_contas", input={"busca": caixa["nome"]}),
              block(type="tool_use", id="tu2", name="inexistente", input={})], "tool_use"),
        resp([block(type="tool_use", id="tu3", name="propor_lancamento", input={
            "data": "2026-03-10", "historico": "Integralização de capital",
            "partidas": [{"conta_codigo": caixa["codigo"], "debito": "1000"}, {"conta_codigo": capital["codigo"], "credito": "1000"}]})],
            "tool_use"),
        resp([block(type="text", text="Preparei a proposta de lançamento; confirme na tela.")]),
    ])
    r = admin.post("/api/assistant/conversations", json={"company_id": company, "texto": "Lance a integralização de R$ 1.000"})
    assert r.status_code == 201, r.text
    out = r.json()
    calls = ai["m"].calls
    assert len(calls) == 3 and calls[0]["model"] == "claude-opus-5-5"
    names = {t["name"] for t in calls[0]["tools"]}
    assert {"balancete", "propor_lancamento", "propor_titulo"} <= names
    # 2ª chamada leva o pensamento, as chamadas e os resultados das ferramentas
    hist = calls[1]["messages"]
    assert hist[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig1"}
    results = {x["tool_use_id"]: x for x in hist[2]["content"]}
    assert caixa["codigo"] in results["tu1"]["content"] and results["tu2"]["is_error"]

    msgs = out["mensagens"]
    assert msgs[0]["papel"] == "usuario"
    prop = [p for m in msgs if m["papel"] == "assistente" for p in m["propostas"]]
    assert len(prop) == 1 and prop[0]["situacao"] == "PENDENTE"
    assert msgs[-1]["texto"].startswith("Preparei")
    assert not admin.get(f"/api/companies/{company}/entries").json()["itens"]  # nada gravado ainda

    r = admin.post(f"/api/assistant/actions/{prop[0]['id']}/confirm")
    assert r.status_code == 200, r.text
    assert r.json()["situacao"] == "CONFIRMADA"
    entries = admin.get(f"/api/companies/{company}/entries").json()["itens"]
    assert len(entries) == 1 and Decimal(entries[0]["total"]) == Decimal("1000.00")
    assert admin.post(f"/api/assistant/actions/{prop[0]['id']}/confirm").status_code == 409

    # próxima pergunta leva o aviso de confirmação ao modelo
    ai["m"] = FakeMessages([resp([block(type="text", text="Ok.")])])
    conv = out["conversa"]["id"]
    assert admin.post(f"/api/assistant/conversations/{conv}/messages", json={"texto": "E agora?"}).status_code == 200
    last_user = ai["m"].calls[0]["messages"][-1]["content"]
    assert last_user[0]["text"].startswith("[Sistema] A proposta") and "confirmada" in last_user[0]["text"]
    view = admin.get(f"/api/assistant/conversations/{conv}").json()["mensagens"]
    assert not any("[Sistema]" in m["texto"] for m in view)


def test_assistant_respects_permissions(admin, company, ai):
    r = admin.post("/api/users", json={"name": "Cliente", "email": "cliente@empresa.com.br", "role": "CLIENTE",
                                       "temporary_password": "Temporaria123"})
    uid = r.json()["id"]
    admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "CLIENTE"}])
    c = TestClient(app)
    c.post("/api/auth/login", json={"email": "cliente@empresa.com.br", "password": "Temporaria123"})
    assert c.post("/api/assistant/conversations", json={"company_id": company, "texto": "oi"}).status_code == 403

    r = admin.post("/api/users", json={"name": "DP", "email": "dp@escritorio.com.br", "role": "DP", "temporary_password": "Temporaria123"})
    admin.put(f"/api/users/{r.json()['id']}/access", json=[{"company_id": company, "role": "DP"}])
    dp = TestClient(app)
    dp.post("/api/auth/login", json={"email": "dp@escritorio.com.br", "password": "Temporaria123"})
    ai["m"] = FakeMessages([
        resp([block(type="tool_use", id="x1", name="lancamentos", input={"inicio": "2026-01-01", "fim": "2026-01-31"}),
              block(type="tool_use", id="x2", name="propor_titulo", input={})], "tool_use"),
        resp([block(type="text", text="Não tenho acesso a esses dados.")]),
    ])
    r = dp.post("/api/assistant/conversations", json={"company_id": company, "texto": "Qual o saldo de caixa?"})
    assert r.status_code == 201, r.text
    tools = {t["name"] for t in ai["m"].calls[0]["tools"]}
    assert "folha_totais" in tools and "lancamentos" not in tools and "propor_titulo" not in tools and "titulos" not in tools
    res = ai["m"].calls[1]["messages"][-1]["content"]
    assert all(x["is_error"] and "Sem permissão" in x["content"] for x in res)
    # conversa de outro usuário não aparece
    conv = r.json()["conversa"]["id"]
    assert admin.get(f"/api/assistant/conversations/{conv}").status_code == 404


def test_assistant_disabled_and_api_errors(admin, company, monkeypatch):
    r = admin.post("/api/assistant/conversations", json={"company_id": company, "texto": "oi"})
    assert r.status_code == 422 and r.json()["code"] == "ia_desativada"
    admin.put("/api/system/settings/ai", json={"ativo": True, "chave": "sk-ant-teste", "aceite": True})
    import anthropic
    import httpx

    def boom(**kw):
        raise anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=httpx.Request("POST", "https://x")), body=None)
    monkeypatch.setattr(assistant, "_client_factory", lambda key: SimpleNamespace(messages=SimpleNamespace(create=boom)))
    r = admin.post("/api/assistant/conversations", json={"company_id": company, "texto": "oi"})
    assert r.status_code == 502 and r.json()["code"] == "ia_chave"


def test_mask_cpf():
    assert assistant.mask_doc("12345678901") == "***.456.789-**"
    assert assistant.mask_doc("11222333000181") == "11222333000181"
    assert Path(backup.default_folder()).name == "backups"


def test_every_read_tool_runs(admin, company, db):
    from app.models import AiConversation, Company, Role, User
    from tests.conftest import post_entry
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2026-01-10", "Integralização", [{"account_id": k["caixa"]["id"], "debit": "100"},
                                                                {"account_id": k["capital_social"]["id"], "credit": "100"}])
    user = db.scalar(select(User))
    co = db.get(Company, company)
    conv = AiConversation(office_id=user.office_id, user_id=user.id, company_id=company, title="t")
    db.add(conv)
    db.flush()
    c = assistant.Ctx(db, user, co, Role.ADMIN, conv)
    per = {"inicio": "2026-01-01", "fim": "2026-03-31"}
    args = {"balancete": per, "dre": per, "lancamentos": per, "fluxo_de_caixa": per, "folha_totais": per, "nfse_totais": per,
            "titulos": {"tipo": "PAGAR"}, "inadimplencia": {"tipo": "RECEBER"}, "fator_r": {"periodo_apuracao": "2026-03"}}
    for name, t in assistant.TOOLS.items():
        if t.get("proposal"):
            continue
        out, err = assistant.run_tool(c, name, args.get(name, {}), "id")
        assert not err, (name, out)
    out, _ = assistant.run_tool(c, "lancamentos", per, "id")
    assert "Integralização" in out
    out, err = assistant.run_tool(c, "balancete", {"inicio": "2026-03-01", "fim": "2026-01-01"}, "id")
    assert err and "maior" in out
