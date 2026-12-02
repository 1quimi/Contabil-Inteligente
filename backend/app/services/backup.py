"""Backups do banco de dados com o pg_dump (formato custom, compactado), agendados ou sob demanda.

Cada backup é conferido depois de gravado (pg_restore --list lê o arquivo inteiro) e recebe um SHA-256.
A chave de criptografia é copiada junto quando a opção estiver ligada: sem ela, os dados criptografados do backup
(certificados, senhas de SMTP, CPF...) não podem ser lidos. A restauração é feita com o sistema desligado,
pelo atalho "Restaurar backup.bat" (scripts/local/contabil_local.py restaurar).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BackupRun, BackupSettings, Role, User
from app.services.common import DomainError, audit

log = logging.getLogger("contabil.backup")
PREFIX = "contabil-"
_lock = threading.Lock()


def settings(db: Session) -> BackupSettings:
    s = db.scalar(select(BackupSettings).order_by(BackupSettings.id).limit(1))
    if s is None:
        s = BackupSettings(enabled=True, hour=12, keep=14, include_key=True)
        db.add(s)
        db.flush()
    return s


def default_folder() -> Path:
    cfg = get_settings().backup_dir
    if cfg:
        return Path(cfg)
    return Path(__file__).resolve().parents[3] / "backups"


def folder_of(s: BackupSettings) -> Path:
    return Path(s.folder) if s.folder else default_folder()


def _exe(name: str) -> str:
    pg_bin = get_settings().pg_bin
    if pg_bin:
        p = Path(pg_bin) / (name + (".exe" if os.name == "nt" else ""))
        if p.exists():
            return str(p)
    found = shutil.which(name)
    if not found:
        raise DomainError(f"Programa {name} não encontrado. Na instalação do Windows ele vem com o banco embutido; "
                          "abra o sistema pelo atalho Abrir Contabil.", code="pg_dump_ausente")
    return found


def _libpq_uri() -> str:
    url = get_settings().database_url
    return re.sub(r"^postgresql\+\w+://", "postgresql://", url)


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: nada de janela piscando no Windows
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)


def validate_folder(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise DomainError("Informe o caminho completo da pasta (por exemplo D:\\Backups\\Contabil).")
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".teste-gravacao"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as ex:
        raise DomainError(f"Não foi possível gravar na pasta {p}: {ex.strerror or ex}.") from None
    return p


def run_backup(db: Session, kind: str, user: User | None = None) -> BackupRun:
    """Faz um backup agora. Só um por vez."""
    if not _lock.acquire(blocking=False):
        raise DomainError("Já existe um backup em andamento. Aguarde terminar.", status_code=409)
    try:
        s = settings(db)
        folder = folder_of(s)
        run = BackupRun(kind=kind, status="EXECUTANDO", folder=str(folder), user_id=user.id if user else None)
        db.add(run)
        db.commit()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            name = f"{PREFIX}{stamp}-{run.id}.dump"
            target = folder / name
            partial = folder / (name + ".parcial")
            r = _run([_exe("pg_dump"), "-Fc", "-Z", "6", "--no-owner", "--no-privileges", "-f", str(partial),
                      "-d", _libpq_uri()], timeout=3600)
            if r.returncode != 0:
                raise RuntimeError("pg_dump: " + r.stderr.decode(errors="replace").strip()[-500:])
            chk = _run([_exe("pg_restore"), "--list", str(partial)], timeout=600)
            if chk.returncode != 0:
                raise RuntimeError("Conferência do arquivo falhou: " + chk.stderr.decode(errors="replace").strip()[-300:])
            partial.replace(target)
            h = hashlib.sha256()
            with open(target, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            run.file_name, run.size, run.sha256 = name, target.stat().st_size, h.hexdigest()
            key_file = get_settings().key_file
            if s.include_key and key_file and Path(key_file).exists():
                kname = f"chave-criptografia-{stamp}-{run.id}.key"
                shutil.copy2(key_file, folder / kname)
                run.key_file = kname
            run.status, run.message = "OK", None
        except (OSError, RuntimeError, subprocess.SubprocessError, DomainError) as ex:
            msg = ex.message if isinstance(ex, DomainError) else str(ex)
            run.status, run.message = "ERRO", msg[:1000]
            log.warning("Backup falhou: %s", msg[:200])
            with _suppress():
                (folder / (run.file_name or "x")).with_suffix(".dump.parcial").unlink(missing_ok=True)
        run.finished_at = datetime.now(timezone.utc)
        db.flush()
        if run.status == "OK":
            apply_retention(db, s)
        db.commit()
        return run
    finally:
        _lock.release()


class _suppress:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return True


def apply_retention(db: Session, s: BackupSettings) -> None:
    """Mantém os `keep` backups automáticos mais novos da pasta atual. Backups manuais nunca são apagados."""
    keep = max(int(s.keep or 0), 1)
    autos = db.scalars(select(BackupRun).where(BackupRun.kind == "AUTOMATICO", BackupRun.status == "OK",
                                               BackupRun.removed_at.is_(None)).order_by(BackupRun.id.desc())).all()
    for old in autos[keep:]:
        folder = Path(old.folder or "")
        for fname in (old.file_name, old.key_file):
            if fname:
                with _suppress():
                    (folder / fname).unlink(missing_ok=True)
        old.removed_at = datetime.now(timezone.utc)


def due(db: Session, now: datetime | None = None) -> bool:
    s = settings(db)
    if not s.enabled:
        return False
    local = (now or datetime.now(timezone.utc)).astimezone()
    if local.hour < s.hour:
        return False
    start_today = local.replace(hour=s.hour, minute=0, second=0, microsecond=0)
    last = db.scalar(select(BackupRun).where(BackupRun.kind == "AUTOMATICO").order_by(BackupRun.started_at.desc()).limit(1))
    if last is None:
        return True
    last_local = last.started_at.astimezone()
    if last.status == "ERRO" and last_local >= start_today:
        # tenta de novo a cada 2 horas no mesmo dia
        return local - last_local >= timedelta(hours=2)
    return last_local < start_today


def run_if_due() -> None:
    """Chamado periodicamente pela API. Também cobre o caso do computador desligado no horário: roda assim que abrir."""
    from app.db import get_db

    gen = get_db()
    db = next(gen)
    try:
        if not due(db):
            db.commit()
            return
        run = run_backup(db, "AUTOMATICO")
        if run.status == "ERRO":
            from app.services import alerts
            for office_id in {u.office_id for u in db.scalars(select(User).where(User.role == Role.ADMIN))}:
                alerts.raise_alert(db, office_id, "backup_falhou", f"O backup automático falhou: {run.message}",
                                   severity="CRITICO", email_user=False, email_admins=True)
            db.commit()
    finally:
        gen.close()


def recover_interrupted(db: Session) -> None:
    for r in db.scalars(select(BackupRun).where(BackupRun.status == "EXECUTANDO")):
        r.status, r.message, r.finished_at = "ERRO", "Interrompido: o sistema foi fechado durante o backup.", datetime.now(timezone.utc)
    db.commit()


def out(r: BackupRun) -> dict:
    exists = bool(r.file_name and r.folder and (Path(r.folder) / r.file_name).exists())
    return {"id": r.id, "tipo": r.kind, "situacao": r.status, "inicio": r.started_at, "fim": r.finished_at, "pasta": r.folder,
            "arquivo": r.file_name, "tamanho": r.size, "sha256": r.sha256, "chave": r.key_file, "mensagem": r.message,
            "removido_em": r.removed_at, "disponivel": exists and r.removed_at is None}


def file_path(r: BackupRun) -> Path:
    if r.status != "OK" or not r.file_name or r.removed_at is not None:
        raise DomainError("Backup não disponível.", status_code=404)
    p = Path(r.folder or "") / r.file_name
    if not p.exists():
        raise DomainError("O arquivo do backup não está mais na pasta.", status_code=404)
    return p


def audit_settings(db: Session, user: User, before: dict, s: BackupSettings, ip: str | None) -> None:
    audit(db, user, "backup.configurar", "backup_settings", s.id, ip=ip, before=before,
          after={"ativo": s.enabled, "hora": s.hour, "manter": s.keep, "pasta": s.folder, "copiar_chave": s.include_key})
