@echo off
chcp 65001 >nul
title Restaurar backup - Contabil Inteligente
REM Volta o banco de dados para um backup. Feche o sistema (janela do Abrir Contabil) antes.
REM Sem argumento, lista os backups da pasta backups\. Tambem e possivel arrastar um arquivo .dump sobre este atalho.
REM O banco atual nao e apagado: antes e copiado para backups\ e fica guardado com outro nome.
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
where python >/dev/null 2>/dev/null && set "PY=python"
if not defined PY where py >/dev/null 2>/dev/null && set "PY=py"
if not defined PY (
  echo O Python nao foi encontrado neste computador.
  pause
  exit /b 1
)
%PY% scripts\local\contabil_local.py restaurar %1
pause
