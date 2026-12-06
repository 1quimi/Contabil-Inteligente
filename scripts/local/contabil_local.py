"""Inicia o Contábil Inteligente no Windows sem Docker.

Só precisa do Python 3.12+ instalado. Na primeira vez, este script prepara tudo dentro da
pasta `.local` do projeto (nada é instalado no sistema):
  - ambiente Python da API (`.local/venv`), com um PostgreSQL embutido (pacote pgserver);
  - Node.js portátil (`.local/node`), baixado de nodejs.org e conferido pelo SHA-256;
  - build das telas (Next.js).
Depois sobe banco, API e telas, e abre o navegador. Fechar esta janela desliga o sistema.

Uso:  python scripts/local/contabil_local.py                       (iniciar)
      python scripts/local/contabil_local.py backup                (cópia do banco + chave em backups/)
      python scripts/local/contabil_local.py restaurar [arquivo]   (volta o banco para um backup; com o sistema fechado)

Com o sistema aberto, os backups automáticos são feitos pela própria API (horário e pasta em Administração ›
Segurança e sistema).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
VENV = LOCAL / "venv"
VENV_PY = VENV / "Scripts" / "python.exe" if os.name == "nt" else VENV / "bin" / "python"
NODE_DIR = LOCAL / "node"
PGDATA = LOCAL / "pgdata"
KEY_FILE = LOCAL / "chave-criptografia.key"
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
API_PORT = int(os.environ.get("CI_API_PORT", "8765"))
WEB_PORT = int(os.environ.get("PORTA", "3000"))
DB_NAME = "contabil"
NODE_MAJOR = "22"


def say(msg: str) -> None:
    print(f"> {msg}", flush=True)


# Flags do Windows para criar processos (valem 0 fora dele).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def protect_console() -> None:
    """Deixa a janela preta à prova de toques acidentais (só no Windows).

    - Ctrl+C passa a ser ignorado por este processo e por todos os que ele abrir (a marca é herdada). Antes,
      um Ctrl+C (por exemplo, ao tentar copiar um texto da janela) derrubava o banco no meio de uma consulta.
    - O "modo de edição rápida" é desligado: clicar ou selecionar texto na janela congelava o sistema até
      alguém apertar uma tecla.
    Para desligar o sistema, basta fechar a janela.
    """
    if os.name != "nt":
        return
    import ctypes

    k32 = ctypes.windll.kernel32
    k32.SetConsoleCtrlHandler(None, True)
    handle = k32.GetStdHandle(-10)  # entrada do console
    mode = ctypes.c_uint32()
    if k32.GetConsoleMode(handle, ctypes.byref(mode)):
        ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080
        k32.SetConsoleMode(handle, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)


_console_handler = None  # referência mantida viva enquanto o processo existir


def on_console_close(callback) -> None:
    """Chama `callback` quando a janela é fechada ou o Windows desliga/encerra a sessão.

    O Windows dá poucos segundos ao programa nessa hora; o callback precisa ser rápido.
    """
    global _console_handler
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event: int) -> bool:
        if event in (2, 5, 6):  # fechar a janela, sair da sessão, desligar o Windows
            try:
                callback()
            except Exception:
                pass
        return True  # Ctrl+C / Ctrl+Break também são ignorados aqui

    _console_handler = handler
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)


def run(cmd: list, **kw) -> None:
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def file_hash(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(str(p.relative_to(ROOT)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


# ---------- etapa 1: ambiente Python ----------
def ensure_venv() -> None:
    req = BACKEND / "requirements.txt"
    stamp = LOCAL / "venv.stamp"
    want = file_hash([req]) + "+pgserver"
    if VENV_PY.exists() and stamp.exists() and stamp.read_text() == want:
        return
    say("Preparando o ambiente Python (só na primeira vez, alguns minutos)...")
    if not VENV_PY.exists():
        run([sys.executable, "-m", "venv", VENV])
    run([VENV_PY, "-m", "pip", "install", "-q", "--upgrade", "pip"])
    run([VENV_PY, "-m", "pip", "install", "-q", "-r", req, "pgserver==0.1.4"])
    stamp.write_text(want)


# ---------- etapa 2: Node.js portátil ----------
def node_bin() -> tuple[Path, Path]:
    return NODE_DIR / "node.exe", NODE_DIR / "npm.cmd"


def ensure_node() -> None:
    node, _ = node_bin()
    if node.exists():
        return
    if os.name != "nt":
        sys.exit("Fora do Windows, instale o Node.js 20+ e use a instalação manual do README.")
    say(f"Baixando o Node.js {NODE_MAJOR} portátil de nodejs.org...")
    with urllib.request.urlopen("https://nodejs.org/dist/index.json", timeout=60) as r:
        releases = json.load(r)
    rel = next(x for x in releases if x["version"].startswith(f"v{NODE_MAJOR}.") and "win-x64-zip" in x["files"])
    ver = rel["version"]
    name = f"node-{ver}-win-x64"
    base = f"https://nodejs.org/dist/{ver}/"
    with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=60) as r:
        sums = r.read().decode()
    expected = next(line.split()[0] for line in sums.splitlines() if line.endswith(f" {name}.zip"))
    LOCAL.mkdir(exist_ok=True)
    zpath = LOCAL / f"{name}.zip"
    urllib.request.urlretrieve(base + f"{name}.zip", zpath)
    if hashlib.sha256(zpath.read_bytes()).hexdigest() != expected:
        zpath.unlink()
        sys.exit("O download do Node.js não confere (SHA-256). Tente de novo.")
    tmp = LOCAL / "node-tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(tmp)
    shutil.rmtree(NODE_DIR, ignore_errors=True)
    (tmp / name).rename(NODE_DIR)
    shutil.rmtree(tmp, ignore_errors=True)
    zpath.unlink()


def node_env() -> dict:
    env = os.environ.copy()
    env["PATH"] = str(NODE_DIR) + os.pathsep + env.get("PATH", "")
    env["NEXT_TELEMETRY_DISABLED"] = "1"
    env["API_URL"] = f"http://127.0.0.1:{API_PORT}"
    return env


# ---------- etapa 3: build das telas ----------
def ensure_frontend_build() -> None:
    sources = [p for p in FRONTEND.rglob("*") if p.is_file()
               and "node_modules" not in p.parts and ".next" not in p.parts]
    stamp = LOCAL / "frontend.stamp"
    want = file_hash(sources) + f"|api={API_PORT}"
    if (FRONTEND / ".next" / "BUILD_ID").exists() and stamp.exists() and stamp.read_text() == want:
        return
    _, npm = node_bin()
    env = node_env()
    say("Instalando as dependências das telas (só na primeira vez ou após atualizar)...")
    run([npm, "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=FRONTEND, env=env)
    say("Montando as telas (build)...")
    run([npm, "run", "build"], cwd=FRONTEND, env=env)
    stamp.write_text(want)


def prestart_db() -> None:
    """Liga o PostgreSQL embutido com paciência antes de entregar ao pgserver.

    O pgserver espera só 10 segundos pelo `pg_ctl start`. Depois de a janela ser fechada sem desligar o banco
    (ou com antivírus examinando os arquivos), o PostgreSQL precisa de mais tempo para se recuperar e a
    abertura falhava com TimeoutExpired. Aqui esperamos até 3 minutos; o pgserver encontra o banco já ligado.
    """
    from pgserver._commands import POSTGRES_BIN_PATH
    from pgserver.utils import PostmasterInfo, find_suitable_port

    ext = ".exe" if os.name == "nt" else ""
    if not (PGDATA / "PG_VERSION").exists():
        # Criamos o banco nós mesmos (mesmas opções do pgserver) para que ele nunca seja ligado com o log
        # dentro da pasta de dados (ver abaixo).
        shutil.rmtree(PGDATA, ignore_errors=True)
        run([POSTGRES_BIN_PATH / f"initdb{ext}", "-D", PGDATA, "--auth=trust", "--auth-local=trust",
             "--encoding=utf8", "-U", "postgres"], stdout=subprocess.DEVNULL)

    pid_file = PGDATA / "postmaster.pid"
    info = PostmasterInfo.read_from_pgdata(PGDATA)
    if info is not None and info.is_running():
        try:
            name = info.process.name().lower()
        except Exception:
            name = ""
        if name.startswith("postgres"):
            return  # já está ligado
    if pid_file.exists():
        # Arquivo de uma execução que não foi desligada direito; o número do processo pode até ter sido
        # reaproveitado pelo Windows para outro programa. Sem um postgres vivo, o arquivo é lixo.
        pid_file.unlink()
    # Sobras de uma execução interrompida (processos do banco sem o processo principal) seguram os arquivos
    # e a memória do banco e impedem que ele ligue de novo.
    killed = kill_orphan_postgres(POSTGRES_BIN_PATH)
    if killed:
        say(f"Encerrados {killed} processo(s) do banco que tinham ficado de uma execução interrompida.")
        time.sleep(2)
    port = find_suitable_port("127.0.0.1")
    exe = POSTGRES_BIN_PATH / f"pg_ctl{ext}"
    # O log fica FORA da pasta de dados. Dentro dela (como o pgserver faz), quando a janela era fechada no meio
    # de uma consulta o PostgreSQL entrava em recuperação, tentava sincronizar o próprio arquivo de log que ele
    # mesmo mantinha aberto e, no Windows, ficava preso em "sharing violation" para sempre.
    log = LOCAL / "postgres.log"
    (PGDATA / "log").unlink(missing_ok=True)
    # A saída do pg_ctl vai para um arquivo (ler por "pipe" pode travar no Windows). O banco roda num console
    # próprio e invisível (NO_WINDOW): Ctrl+C, cliques ou o fechamento desta janela não chegam mais direto a ele;
    # quem o desliga com calma é este script (ver serve()).
    ctl_log = LOCAL / "pg_ctl.log"
    with open(ctl_log, "w", encoding="utf-8") as out:
        code = subprocess.call([str(exe), "-D", str(PGDATA), "-w", "-t", "180", "-o", '-h "127.0.0.1"', "-o",
                                f"-p {port}", "-l", str(log), "start"], stdout=out, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if code != 0:
        tail = log.read_text(errors="replace").splitlines()[-15:] if log.exists() else []
        ctl = ctl_log.read_text(errors="replace").strip() if ctl_log.exists() else ""
        say("O banco de dados não conseguiu iniciar.")
        if ctl:
            print(ctl)
        print(f"Últimas mensagens do banco ({log}):")
        print("\n".join(tail))
        say("Tente abrir de novo. Se repetir, reinicie o computador e abra de novo.")
        raise SystemExit(1)
    for _ in range(60):  # o postmaster.pid pode demorar um instante para mostrar "ready"
        info = PostmasterInfo.read_from_pgdata(PGDATA)
        if info is not None and info.is_running() and info.status == "ready":
            return
        time.sleep(1)


def kill_orphan_postgres(bin_dir) -> int:
    """Encerra processos postgres deste programa (binários dentro do nosso venv) sem servidor ativo.

    Só é chamada quando não há um banco ligado e saudável para a nossa pasta de dados; como os binários ficam
    dentro de `.local/venv`, nenhum outro PostgreSQL do computador é afetado.
    """
    import psutil

    bin_dir = Path(bin_dir).resolve()
    killed = 0
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            name = (proc.info["name"] or "").lower()
            exe = proc.info["exe"]
            if name.startswith("postgres") and exe and Path(exe).resolve().parent == bin_dir:
                proc.kill()
                killed += 1
        except (psutil.Error, OSError):
            continue
    return killed


def stop_db_now() -> None:
    """Desligamento rápido do banco (usado quando a janela está sendo fechada e há poucos segundos)."""
    from pgserver._commands import POSTGRES_BIN_PATH

    ext = ".exe" if os.name == "nt" else ""
    subprocess.call([str(POSTGRES_BIN_PATH / f"pg_ctl{ext}"), "-D", str(PGDATA), "-m", "fast", "-w", "-t", "4",
                     "stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                    creationflags=NO_WINDOW)


# ---------- etapa 4: banco ----------
def start_db():
    import pgserver  # instalado no venv; este script roda com o Python do venv a partir daqui

    say("Iniciando o banco de dados...")
    prestart_db()
    srv = pgserver.get_server(PGDATA, cleanup_mode="stop")
    exists = srv.psql(f"SELECT 1 FROM pg_database WHERE datname = '{DB_NAME}';")
    if "(1 row)" not in exists:
        srv.psql(f"CREATE DATABASE {DB_NAME};")
    uri = srv.get_uri(DB_NAME).replace("postgresql://", "postgresql+psycopg://", 1)
    return srv, uri


def encryption_key() -> str:
    if os.environ.get("CI_ENCRYPTION_KEY"):
        return os.environ["CI_ENCRYPTION_KEY"]
    if not KEY_FILE.exists() or not KEY_FILE.read_text().strip():
        from cryptography.fernet import Fernet

        say(f"Gerando a chave de criptografia em {KEY_FILE} (faça backup dela junto com o banco).")
        KEY_FILE.write_text(Fernet.generate_key().decode())
    return KEY_FILE.read_text().strip()


def wait_http(url: str, seconds: int) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=3):
                return True
        except Exception:
            time.sleep(1)
    return False


def serve() -> None:
    web_url = f"http://localhost:{WEB_PORT}"
    if wait_http(f"{web_url}/api/health", 1):
        say(f"O sistema já está aberto em outra janela: {web_url}")
        webbrowser.open(web_url)
        return

    srv, db_uri = start_db()
    env = os.environ.copy()
    from pgserver._commands import POSTGRES_BIN_PATH

    env.update(CI_DATABASE_URL=db_uri, CI_ENCRYPTION_KEY=encryption_key(), CI_COOKIE_SECURE="false",
               CI_CORS_ORIGINS=json.dumps([web_url]), PYTHONUTF8="1", CI_PUBLIC_URL=web_url,
               CI_PG_BIN=str(POSTGRES_BIN_PATH), CI_BACKUP_DIR=str(ROOT / "backups"), CI_KEY_FILE=str(KEY_FILE))

    say("Atualizando a estrutura do banco...")
    run([VENV_PY, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env)

    say("Iniciando a API e as telas...")
    # Grupo de processos próprio: Ctrl+C na janela não derruba a API nem as telas (fechar a janela, sim).
    procs = [
        subprocess.Popen([str(VENV_PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                          "--port", str(API_PORT), "--log-level", "warning"], cwd=BACKEND, env=env,
                         creationflags=NEW_GROUP),
        subprocess.Popen([str(node_bin()[0]), str(FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"),
                          "start", "-p", str(WEB_PORT), "-H", "127.0.0.1"], cwd=FRONTEND, env=node_env(),
                         creationflags=NEW_GROUP),
    ]
    lock = threading.Lock()
    done = threading.Event()

    def shutdown(closing: bool) -> None:
        with lock:
            if done.is_set():
                return
            say("Desligando...")
            for p in procs:
                if p.poll() is None:
                    p.terminate()
            for p in procs:
                try:
                    p.wait(1 if closing else 10)
                except subprocess.TimeoutExpired:
                    p.kill()
            if closing:
                stop_db_now()  # o Windows encerra este processo em poucos segundos
            else:
                srv.cleanup()
            done.set()

    on_console_close(lambda: shutdown(closing=True))
    try:
        if wait_http(f"{web_url}/api/health", 120):
            print()
            say(f"Pronto! Abrindo {web_url}")
            say("Deixe esta janela aberta enquanto usa o sistema. Para desligar, feche a janela.")
            webbrowser.open(web_url)
        else:
            say("O sistema não respondeu a tempo. Veja as mensagens acima.")
        while all(p.poll() is None for p in procs):
            time.sleep(1)
        say("Um dos serviços parou. Veja as mensagens acima.")
    except KeyboardInterrupt:
        pass
    finally:
        shutdown(closing=False)


def _pg(name: str) -> Path:
    from pgserver._commands import POSTGRES_BIN_PATH

    return Path(POSTGRES_BIN_PATH) / (f"{name}.exe" if os.name == "nt" else name)


def backup() -> None:
    import pgserver

    prestart_db()
    srv = pgserver.get_server(PGDATA, cleanup_mode=None)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = ROOT / "backups"
    out.mkdir(exist_ok=True)
    run([_pg("pg_dump"), "-Fc", "--no-owner", "--no-privileges", "-f", out / f"contabil-{stamp}.dump", "-d", srv.get_uri(DB_NAME)])
    if KEY_FILE.exists():
        shutil.copy2(KEY_FILE, out / f"chave-criptografia-{stamp}.key")
    say(f"Backup salvo em {out} (banco + chave; guarde os dois juntos).")


def restore(arg: str | None) -> None:
    """Volta o banco para um backup. O banco atual não é apagado: fica guardado com outro nome e ainda é copiado antes."""
    import pgserver

    web_url = f"http://localhost:{WEB_PORT}"
    if wait_http(f"{web_url}/api/health", 1) or wait_http(f"http://127.0.0.1:{API_PORT}/api/health", 1):
        say("O sistema está aberto. Feche a janela do Contábil Inteligente e rode a restauração de novo.")
        raise SystemExit(1)
    if arg:
        dump = Path(arg.strip('"'))
    else:
        found = sorted((ROOT / "backups").glob("contabil-*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
        if not found:
            say(f"Nenhum backup em {ROOT / 'backups'}. Arraste o arquivo .dump sobre o atalho Restaurar backup.")
            raise SystemExit(1)
        print("Backups encontrados (mais novo primeiro):")
        for i, p in enumerate(found, 1):
            print(f"  {i:2d}) {p.name}  {time.strftime('%d/%m/%Y %H:%M', time.localtime(p.stat().st_mtime))}  "
                  f"{p.stat().st_size / 1048576:.1f} MB")
        choice = input("Número do backup a restaurar (Enter cancela): ").strip()
        if not choice.isdigit() or not 1 <= int(choice) <= len(found):
            say("Cancelado.")
            return
        dump = found[int(choice) - 1]
    if not dump.exists():
        say(f"Arquivo não encontrado: {dump}")
        raise SystemExit(1)
    key = dump.with_name(dump.name.replace("contabil-", "chave-criptografia-", 1).replace(".dump", ".key"))
    print()
    say(f"Restaurar {dump.name}. Tudo o que foi feito no sistema depois desse backup deixa de aparecer.")
    say("O banco atual não é apagado: antes, é feita uma cópia em backups/ e ele fica guardado com outro nome.")
    if input('Digite RESTAURAR para continuar: ').strip().upper() != "RESTAURAR":
        say("Cancelado.")
        return

    prestart_db()
    srv = pgserver.get_server(PGDATA, cleanup_mode="stop")
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (ROOT / "backups").mkdir(exist_ok=True)
        exists = "(1 row)" in srv.psql(f"SELECT 1 FROM pg_database WHERE datname = '{DB_NAME}';")
        if exists:
            say("Copiando o banco atual antes de restaurar...")
            run([_pg("pg_dump"), "-Fc", "--no-owner", "--no-privileges", "-f",
                 ROOT / "backups" / f"antes-da-restauracao-{stamp}.dump", "-d", srv.get_uri(DB_NAME)])
        tmp = f"{DB_NAME}_restaurando_{stamp.replace('-', '_')}"
        srv.psql(f"CREATE DATABASE {tmp};")
        say("Restaurando (pode levar alguns minutos)...")
        try:
            run([_pg("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error", "-d", srv.get_uri(tmp), dump])
        except subprocess.CalledProcessError:
            say(f"A restauração falhou; o banco atual continua como estava. O banco parcial ficou como {tmp}.")
            raise SystemExit(1)
        if exists:
            old = f"{DB_NAME}_antes_{stamp.replace('-', '_')}"
            srv.psql(f"ALTER DATABASE {DB_NAME} RENAME TO {old};")
            say(f"O banco anterior ficou guardado como {old}.")
        srv.psql(f"ALTER DATABASE {tmp} RENAME TO {DB_NAME};")
        if key.exists() and (not KEY_FILE.exists() or KEY_FILE.read_text().strip() != key.read_text().strip()):
            if KEY_FILE.exists():
                shutil.copy2(KEY_FILE, LOCAL / f"chave-criptografia-antes-{stamp}.key")
            shutil.copy2(key, KEY_FILE)
            say("A chave de criptografia do backup foi colocada no lugar (a anterior ficou guardada em .local).")
        elif not key.exists():
            say("Atenção: a chave de criptografia deste backup não estava ao lado do arquivo. Se o backup veio de outra "
                f"instalação, copie a chave dela para {KEY_FILE}.")
        say("Pronto. Abra o sistema pelo atalho Abrir Contabil.")
    finally:
        srv.cleanup()


def main() -> None:
    LOCAL.mkdir(exist_ok=True)
    protect_console()
    if Path(sys.executable).resolve() != VENV_PY.resolve():
        # Primeira etapa roda com o Python do sistema; o resto com o do venv.
        ensure_venv()
        if not (len(sys.argv) > 1 and sys.argv[1] in ("backup", "restaurar")):
            ensure_node()
            ensure_frontend_build()
        # Ctrl+C é ignorado (ver protect_console); quem desliga tudo com calma é o filho, ao fechar a janela.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        sys.exit(subprocess.call([str(VENV_PY), __file__, *sys.argv[1:]]))
    if len(sys.argv) > 1 and sys.argv[1] == "backup":
        backup()
    elif len(sys.argv) > 1 and sys.argv[1] == "restaurar":
        restore(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        serve()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"Falhou: {' '.join(map(str, e.cmd))}")
    except KeyboardInterrupt:
        sys.exit("Interrompido. Abra de novo pelo atalho; os dados não foram afetados.")
