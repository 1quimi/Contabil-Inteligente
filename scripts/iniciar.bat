@echo off
REM Sobe o Contabil Inteligente no seu computador (Windows). Requer Docker Desktop aberto.
cd /d "%~dp0.."
where docker >nul 2>nul || (echo Instale o Docker Desktop: https://www.docker.com/products/docker-desktop/ & pause & exit /b 1)
docker compose up -d --build || (pause & exit /b 1)
echo Aguardando o sistema iniciar...
for /l %%i in (1,1,60) do (
  curl -fs http://localhost:3000/api/health >nul 2>nul && (echo Pronto: http://localhost:3000 & start "" http://localhost:3000 & exit /b 0)
  timeout /t 2 /nobreak >nul
)
echo O sistema nao respondeu a tempo. Veja: docker compose logs
pause
