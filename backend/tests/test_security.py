"""Fase 5: MFA (TOTP + códigos de recuperação), política de MFA, recuperação de senha por e-mail e alertas."""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import mailer, mfa
from tests.conftest import PASSWORD, create_company

EMAIL = "admin@escritorio.com.br"


class FakeSMTP:
    sent: list = []

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(mailer, "_connect", lambda s: FakeSMTP())
    return FakeSMTP


def configure_smtp(client):
    r = client.put("/api/system/settings/email", json={"endereco_sistema": "http://localhost:3000", "servidor": "smtp.exemplo.com.br",
                                                       "porta": 587, "seguranca": "STARTTLS", "usuario": "envio@exemplo.com.br",
                                                       "senha": "senha-do-smtp", "remetente": "envio@exemplo.com.br"})
    assert r.status_code == 200, r.text
    return r.json()


def enable_mfa(client) -> str:
    r = client.post("/api/auth/mfa/setup", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["uri"].startswith("otpauth://totp/") and "<svg" in body["qr_svg"]
    secret = body["segredo"].replace(" ", "")
    r = client.post("/api/auth/mfa/enable", json={"code": "000000" if mfa.code_at(secret, mfa.current_step()) != "000000" else "111111"})
    assert r.status_code == 422
    r = client.post("/api/auth/mfa/enable", json={"code": mfa.code_at(secret, mfa.current_step())})
    assert r.status_code == 200, r.text
    codes = r.json()["codigos_recuperacao"]
    assert len(codes) == 10 and all(re.fullmatch(r"[A-Z2-9]{5}-[A-Z2-9]{5}", c) for c in codes)
    return secret, codes


def fresh(ua="pytest-browser"):
    c = TestClient(app)
    c.headers["user-agent"] = ua
    return c


def test_mfa_login_flow_replay_and_recovery(admin):
    secret, codes = enable_mfa(admin)
    assert admin.get("/api/auth/me").json()["mfa_ativo"] is True

    c = fresh("testclient")
    r = c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200 and r.json()["mfa_required"] is True
    assert c.get("/api/auth/me").status_code == 401  # ainda sem sessão
    ch = r.json()["challenge"]
    assert c.post("/api/auth/login/mfa", json={"challenge": ch, "code": "123456"}).status_code == 401
    # o código usado na ativação não vale de novo; o do intervalo seguinte vale
    used = mfa.code_at(secret, mfa.current_step())
    if used != mfa.code_at(secret, mfa.current_step() + 1):
        assert c.post("/api/auth/login/mfa", json={"challenge": ch, "code": used}).status_code == 401
    nxt = mfa.code_at(secret, mfa.current_step() + 1)
    r = c.post("/api/auth/login/mfa", json={"challenge": ch, "code": nxt})
    assert r.status_code == 200, r.text
    assert c.get("/api/auth/me").status_code == 200
    # desafio não pode ser reaproveitado
    assert fresh().post("/api/auth/login/mfa", json={"challenge": ch, "code": nxt}).status_code == 401

    # código de recuperação: vale uma vez e gera alerta
    c2 = fresh("testclient")
    ch2 = c2.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["challenge"]
    assert c2.post("/api/auth/login/mfa", json={"challenge": ch2, "code": codes[0].lower()}).status_code == 200
    c3 = fresh("testclient")
    ch3 = c3.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["challenge"]
    assert c3.post("/api/auth/login/mfa", json={"challenge": ch3, "code": codes[0]}).status_code == 401
    st = admin.get("/api/auth/mfa").json()
    assert st["ativo"] and st["codigos_restantes"] == 9
    kinds = [a["tipo"] for a in admin.get("/api/auth/alerts").json()]
    assert "mfa_recuperacao" in kinds

    # desativar exige senha e código
    assert admin.post("/api/auth/mfa/disable", json={"password": "errada123456", "code": codes[1]}).status_code == 403
    assert admin.post("/api/auth/mfa/disable", json={"password": PASSWORD, "code": codes[1]}).status_code == 200
    assert admin.get("/api/auth/me").json()["mfa_ativo"] is False
    assert "mfa_desativado" in [a["tipo"] for a in admin.get("/api/auth/alerts").json()]


def test_mfa_failures_lock_account(admin):
    enable_mfa(admin)
    c = fresh()
    for i in range(5):
        r = c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        if r.status_code == 423:
            break
        assert c.post("/api/auth/login/mfa", json={"challenge": r.json()["challenge"], "code": "000001"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 423
    alerts = admin.get("/api/system/alerts").json()
    assert any(a["tipo"] == "bloqueio" and a["gravidade"] == "CRITICO" for a in alerts)


def test_mfa_policy_blocks_users_without_mfa(admin):
    create_company(admin)
    r = admin.post("/api/users", json={"name": "Contador", "email": "contador@escritorio.com.br", "role": "CONTADOR",
                                       "temporary_password": "Temporaria123"})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert admin.put("/api/system/settings/security", json={"mfa_obrigatorio": True}).status_code == 422  # admin sem MFA
    enable_mfa(admin)
    assert admin.put("/api/system/settings/security", json={"mfa_obrigatorio": True}).status_code == 200

    u = fresh()
    assert u.post("/api/auth/login", json={"email": "contador@escritorio.com.br", "password": "Temporaria123"}).status_code == 200
    me = u.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["mfa_obrigatorio"] is True
    r = u.get("/api/companies")
    assert r.status_code == 403 and r.json()["code"] == "mfa_obrigatorio"
    # depois de ativar, libera
    s = u.post("/api/auth/mfa/setup", json={"password": "Temporaria123"}).json()["segredo"].replace(" ", "")
    assert u.post("/api/auth/mfa/enable", json={"code": mfa.code_at(s, mfa.current_step())}).status_code == 200
    assert u.get("/api/companies").status_code == 200
    # com a política ligada, o usuário não desativa sozinho; o administrador redefine
    assert u.post("/api/auth/mfa/disable", json={"password": "Temporaria123", "code": "000000"}).status_code == 422
    r = admin.post(f"/api/users/{uid}/reset-mfa")
    assert r.status_code == 200 and r.json()["mfa_ativo"] is False
    assert u.get("/api/auth/me").status_code == 401  # sessões encerradas


def test_new_browser_and_lockout_alerts(admin, smtp):
    configure_smtp(admin)
    fresh("Mozilla/5.0 (Windows NT 10.0) Chrome/130.0 Safari/537.36").post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    alerts = admin.get("/api/auth/alerts").json()
    novo = [a for a in alerts if a["tipo"] == "novo_acesso"]
    assert novo and "Chrome no Windows" in novo[0]["mensagem"] and novo[0]["enviado_por_email"]
    assert any("Novo acesso" in m.get_content() or "Novo acesso" in str(m) for m in smtp.sent)
    # mesmo navegador de novo: sem novo alerta
    fresh("Mozilla/5.0 (Windows NT 10.0) Chrome/130.0 Safari/537.36").post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert len([a for a in admin.get("/api/auth/alerts").json() if a["tipo"] == "novo_acesso"]) == 1
    assert admin.get("/api/auth/me").json()["alertas_nao_lidos"] >= 1
    assert admin.post("/api/auth/alerts/read").status_code == 200
    assert admin.get("/api/auth/me").json()["alertas_nao_lidos"] == 0


def test_forgot_password_requires_smtp_and_resets(admin, smtp):
    r = fresh().post("/api/auth/forgot-password", json={"email": EMAIL})
    assert r.status_code == 422 and r.json()["code"] == "smtp_nao_configurado"
    out = configure_smtp(admin)
    assert out["email"]["senha_configurada"] is True and "senha-do-smtp" not in str(out)
    assert admin.post("/api/system/settings/email/test").status_code == 200
    smtp.sent.clear()

    anon = fresh()
    r = anon.post("/api/auth/forgot-password", json={"email": "ninguem@exemplo.com.br"})
    assert r.status_code == 200 and not smtp.sent  # mesma resposta, nada enviado
    r = anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert r.status_code == 200 and len(smtp.sent) == 1
    body = smtp.sent[0].get_content()
    token = re.search(r"redefinir-senha\?token=([\w-]+)", body).group(1)
    assert smtp.sent[0]["To"] == EMAIL

    assert anon.post("/api/auth/reset-password", json={"token": token, "new_password": "curta"}).status_code == 422
    assert anon.post("/api/auth/reset-password", json={"token": token, "new_password": "NovaSenha2026"}).status_code == 200
    assert anon.post("/api/auth/reset-password", json={"token": token, "new_password": "OutraSenha2026"}).status_code == 422
    assert admin.get("/api/auth/me").status_code == 401  # sessões encerradas
    assert fresh().post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 401
    c = fresh()
    assert c.post("/api/auth/login", json={"email": EMAIL, "password": "NovaSenha2026"}).status_code == 200
    assert "senha_redefinida" in [a["tipo"] for a in c.get("/api/auth/alerts").json()]

    # limite de 3 pedidos por hora
    for _ in range(4):
        anon.post("/api/auth/forgot-password", json={"email": EMAIL})
    assert len([m for m in smtp.sent if "Redefinição" in m["Subject"]]) == 3


def test_admin_only_system_settings(admin):
    create_company(admin)
    r = admin.post("/api/users", json={"name": "Aux", "email": "aux@escritorio.com.br", "role": "CONTADOR",
                                       "temporary_password": "Temporaria123"})
    assert r.status_code == 201
    u = fresh()
    u.post("/api/auth/login", json={"email": "aux@escritorio.com.br", "password": "Temporaria123"})
    assert u.get("/api/system/settings").status_code == 403
    assert u.get("/api/system/backups").status_code == 403
    assert u.get("/api/system/alerts").status_code == 403


def test_forgot_password_smtp_failure_is_generic(admin, monkeypatch):
    configure_smtp(admin)

    def fail(s):
        raise OSError("sem rede")
    monkeypatch.setattr(mailer, "_connect", fail)
    r = fresh().post("/api/auth/forgot-password", json={"email": EMAIL})
    assert r.status_code == 200 and "Se o e-mail estiver cadastrado" in r.json()["mensagem"]
    assert any(a["tipo"] == "email_falhou" for a in admin.get("/api/system/alerts").json())
