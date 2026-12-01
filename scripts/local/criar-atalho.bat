@echo off
REM Cria o atalho "Contabil Inteligente" na Area de Trabalho, apontando para "Abrir Contabil.bat".
cd /d "%~dp0..\.."
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Contabil Inteligente.lnk')); $s.TargetPath=(Join-Path (Get-Location) 'Abrir Contabil.bat'); $s.WorkingDirectory=(Get-Location).Path; $s.IconLocation='shell32.dll,43'; $s.Save()"
echo Atalho "Contabil Inteligente" criado na Area de Trabalho.
pause
