@echo off
chcp 65001 >nul
title Contabil Inteligente
REM Inicia o sistema sem Docker. So precisa do Python 3.12+ instalado.
REM Deixe esta janela aberta enquanto usa o sistema; fechar a janela desliga tudo.
set PYTHONUTF8=1
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
  python scripts\local\contabil_local.py %*
) else (
  py scripts\local\contabil_local.py %*
)
if errorlevel 1 (
  echo.
  echo Algo deu errado. Veja as mensagens acima. Se o Python nao estiver instalado: https://www.python.org/downloads/
  pause
)
