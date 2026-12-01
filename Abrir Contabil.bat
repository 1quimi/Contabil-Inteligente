@echo off
chcp 65001 >nul
title Contabil Inteligente
REM Inicia o sistema sem Docker. So precisa do Python 3.12+ instalado.
REM Deixe esta janela aberta enquanto usa o sistema; fechar a janela desliga tudo.
REM Ctrl+C e cliques nesta janela sao ignorados de proposito (nao derrubam o banco).
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY goto sem_python
%PY% scripts\local\contabil_local.py %*
if errorlevel 1 goto erro
exit /b 0

:sem_python
echo.
echo O Python nao foi encontrado neste computador.
echo Instale o Python 3.12 ou mais novo: https://www.python.org/downloads/
echo (na instalacao, marque "Add python.exe to PATH") e abra este atalho de novo.
pause
exit /b 1

:erro
echo.
echo O sistema parou com erro. Veja as mensagens acima.
echo Seus dados continuam salvos. Feche esta janela e abra o atalho de novo.
echo Se o erro repetir, tire um print desta janela e envie ao suporte.
pause
exit /b 1
