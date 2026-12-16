import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from decimal import Decimal

import fastapi.encoders
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.config import get_settings
from app.routers import (accounting, assistant, auth, banking, certificates, companies, esocial, finance, fiscal, nfe, payroll, reports,
                         system, users)
from app.services.common import DomainError

# Valores monetários trafegam como texto ("1234.56") para não perder precisão em float.
fastapi.encoders.ENCODERS_BY_TYPE[Decimal] = lambda d: format(d, "f")

log = logging.getLogger("contabil")


async def _esocial_poller(seconds: int):
    """Consulta periodicamente os lotes enviados ao eSocial até que sejam processados."""
    from app.services.esocial import poll_pending_batches
    from app.services.esocial_import import resume_due_jobs

    while True:
        await asyncio.sleep(seconds)
        try:
            await asyncio.to_thread(poll_pending_batches)
        except Exception as ex:  # nunca derruba o servidor; o usuário pode consultar manualmente
            log.warning("Consulta automática do eSocial falhou: %s", type(ex).__name__)
        try:
            await asyncio.to_thread(resume_due_jobs)  # buscas pausadas pelo limite diário ou pelos dias 1 a 7
        except Exception as ex:  # noqa: BLE001
            log.warning("Retomada da busca no eSocial falhou: %s", type(ex).__name__)


async def _backup_scheduler(seconds: int):
    """Backups automáticos: confere de tempos em tempos se o backup do dia já foi feito."""
    from app.services.backup import run_if_due

    while True:
        await asyncio.sleep(seconds)
        try:
            await asyncio.to_thread(run_if_due)
        except Exception as ex:  # noqa: BLE001  nunca derruba o servidor
            log.warning("Backup automático: %s", type(ex).__name__)


def _recover_backups():
    from app.db import get_db
    from app.services.backup import recover_interrupted

    gen = get_db()
    try:
        recover_interrupted(next(gen))
    finally:
        gen.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    backup_seconds = get_settings().backup_check_seconds
    if backup_seconds > 0:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(_recover_backups)
    backup_task = asyncio.create_task(_backup_scheduler(backup_seconds)) if backup_seconds > 0 else None
    seconds = get_settings().esocial_poll_seconds
    if seconds > 0:
        from app.services.esocial_import import recover_interrupted_jobs

        with contextlib.suppress(Exception):
            await asyncio.to_thread(recover_interrupted_jobs)
    task = asyncio.create_task(_esocial_poller(seconds)) if seconds > 0 else None
    yield
    for t in (task, backup_task):
        if t:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t


app = FastAPI(title="Contábil Inteligente API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code, **({"extra": exc.extra} if exc.extra else {})})


DB_MESSAGES = {
    "CI_PARTIDAS_DOBRADAS": "Partidas dobradas: débitos e créditos devem ser iguais.",
    "CI_PERIODO_ENCERRADO": "O período está encerrado.",
    "CI_IMUTAVEL": "Registros contabilizados não podem ser alterados ou excluídos; utilize estorno.",
    "CI_CONTA_SINTETICA": "Lançamentos só podem ser feitos em contas analíticas.",
    "CI_CONTA_INATIVA": "Conta inativa.",
    "CI_EMPRESA": "Partida pertence a outra empresa.",
}


@app.exception_handler(DBAPIError)
async def db_error(request: Request, exc: DBAPIError):
    msg = str(exc.orig) if exc.orig else str(exc)
    for k, v in DB_MESSAGES.items():
        if k in msg:
            return JSONResponse(status_code=409, content={"detail": v, "code": k.lower()})
    if isinstance(exc, IntegrityError):
        return JSONResponse(status_code=409, content={"detail": "Registro duplicado ou referência inválida.", "code": "integridade"})
    raise exc


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    errs = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e["loc"] if x != "body")
        msg = e["msg"].replace("Value error, ", "")
        errs.append(f"{loc}: {msg}" if loc else msg)
    return JSONResponse(status_code=422, content={"detail": "; ".join(errs), "code": "validacao"})


for r in (auth.router, users.router, companies.router, accounting.router, banking.router, finance.router, payroll.router, reports.router,
          certificates.router, esocial.router, fiscal.router, nfe.router, system.router, assistant.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"status": "ok"}
