"""Assistente de IA: conversas por empresa, com consultas somente leitura e propostas que o usuário confirma."""
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, company_role, current_user
from app.models import AiAction, AiConversation, Company, User
from app.services import assistant
from app.services.common import DomainError, audit
from app.services.permissions import has_permission

router = APIRouter(prefix="/api/assistant", tags=["assistente"])


def _company(db: Session, user: User, company_id: int):
    c = db.get(Company, company_id)
    role = company_role(db, user, c) if c else None
    if c is None or role is None:
        raise HTTPException(404, "Empresa não encontrada.")
    if not has_permission(role, "assistente.usar"):
        raise HTTPException(403, "Seu perfil nesta empresa não permite usar o assistente.")
    return c, role


def _conv(db: Session, user: User, conv_id: int) -> AiConversation:
    conv = db.get(AiConversation, conv_id)
    if conv is None or conv.user_id != user.id:
        raise HTTPException(404, "Conversa não encontrada.")
    return conv


def _conv_out(c: AiConversation) -> dict:
    return {"id": c.id, "titulo": c.title, "empresa_id": c.company_id, "criada_em": c.created_at, "atualizada_em": c.updated_at}


@router.get("/status")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = assistant.settings(db, user.office_id)
    db.commit()
    return {"disponivel": assistant.available(st), "modelo": st.ai_model or assistant.DEFAULT_MODEL}


@router.get("/conversations")
def conversations(company_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _company(db, user, company_id)
    rows = db.scalars(select(AiConversation).where(AiConversation.user_id == user.id, AiConversation.company_id == company_id)
                      .order_by(AiConversation.updated_at.desc()).limit(50))
    return [_conv_out(c) for c in rows]


class NewConvIn(BaseModel):
    company_id: int
    texto: str = Field(min_length=1, max_length=assistant.MAX_USER_CHARS)


class MessageIn(BaseModel):
    texto: str = Field(min_length=1, max_length=assistant.MAX_USER_CHARS)


@router.post("/conversations", status_code=201)
def new_conversation(body: NewConvIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    company, role = _company(db, user, body.company_id)
    st = assistant.settings(db, user.office_id)
    if not assistant.available(st):
        raise DomainError("O assistente de IA não está ativado. O administrador ativa em Administração › Segurança e sistema.",
                          code="ia_desativada")
    title = " ".join(body.texto.split())[:80]
    conv = AiConversation(office_id=user.office_id, user_id=user.id, company_id=company.id, title=title)
    db.add(conv)
    db.flush()
    out = assistant.send(db, user, company, role, conv, body.texto)
    db.commit()
    return {"conversa": _conv_out(conv), **out}


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, user, conv_id)
    _company(db, user, conv.company_id)
    return {"conversa": _conv_out(conv), "mensagens": assistant.messages_out(db, conv)}


@router.post("/conversations/{conv_id}/messages")
def send_message(conv_id: int, body: MessageIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conv(db, user, conv_id)
    company, role = _company(db, user, conv.company_id)
    out = assistant.send(db, user, company, role, conv, body.texto)
    db.commit()
    return {"conversa": _conv_out(conv), **out}


def _action(db: Session, user: User, action_id: int) -> AiAction:
    a = db.get(AiAction, action_id)
    if a is None or a.user_id != user.id:
        raise HTTPException(404, "Proposta não encontrada.")
    if a.status != "PENDENTE":
        raise DomainError("Esta proposta já foi decidida.", status_code=409)
    return a


@router.post("/actions/{action_id}/confirm")
def confirm_action(action_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = _action(db, user, action_id)
    _, role = _company(db, user, a.company_id)
    try:
        with db.begin_nested():
            out = assistant.confirm(db, user, role, a)
    except DomainError as ex:
        a.status, a.result, a.decided_at = "FALHOU", {"mensagem": ex.message}, dt.datetime.now(dt.timezone.utc)
        audit(db, user, "assistente.falhou", "ai_action", a.id, company_id=a.company_id, ip=client_ip(request),
              after={"mensagem": ex.message})
        db.commit()
        raise
    db.commit()
    return out


@router.post("/actions/{action_id}/discard")
def discard_action(action_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = _action(db, user, action_id)
    a.status, a.decided_at = "DESCARTADA", dt.datetime.now(dt.timezone.utc)
    audit(db, user, "assistente.descartar", "ai_action", a.id, company_id=a.company_id, ip=client_ip(request))
    db.commit()
    return assistant.action_out(a)
