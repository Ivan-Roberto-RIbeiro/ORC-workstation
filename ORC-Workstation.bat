@echo off
rem Abre a ORC Workstation (C:\ORC-workstation) sem deixar janela do CMD na barra de tarefas.
setlocal
set "ROOT=C:\ORC-workstation"
set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PYW%" (
    echo [ERRO] Python do venv nao encontrado em "%ROOT%\.venv\Scripts".
    pause
    exit /b 1
)
set "PYTHONPATH=%ROOT%\src"
cd /d "%ROOT%"
start "" "%PYW%" -m tiresias_workstation %*
endlocal
exit /b 0
