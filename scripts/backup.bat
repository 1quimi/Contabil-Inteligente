@echo off
REM Backup do banco e da chave de criptografia na pasta backups\. Guarde os dois juntos.
cd /d "%~dp0.."
if not exist backups mkdir backups
for /f %%t in ('docker compose exec -T db date +%%Y%%m%%d-%%H%%M%%S') do set STAMP=%%t
docker compose exec -T db pg_dump -U contabil -Fc contabil > "backups\contabil-%STAMP%.dump"
docker compose exec -T api cat /data/chave-criptografia.key > "backups\chave-criptografia-%STAMP%.key"
echo Backup salvo na pasta backups
pause
