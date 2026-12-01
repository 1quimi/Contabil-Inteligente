@echo off
chcp 65001 >nul
REM Backup do banco e da chave de criptografia (instalacao sem Docker) na pasta backups\.
cd /d "%~dp0..\.."
where python >nul 2>nul
if %errorlevel%==0 (python scripts\local\contabil_local.py backup) else (py scripts\local\contabil_local.py backup)
pause
