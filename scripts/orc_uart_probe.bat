@echo off
rem Diagnostico do link UART do ORC (modo teste). Rode com a workstation FECHADA.
rem Uso: orc_uart_probe.bat              (todas as portas, 115200 baud)
rem      orc_uart_probe.bat COM7         (uma porta)
rem      orc_uart_probe.bat COM7 115200  (porta e baud)
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERRO] Python do venv nao encontrado: "%PY%"
    echo Crie o venv da workstation antes de rodar o probe.
    goto :fim
)
echo Feche a workstation antes de continuar (a COM nao pode estar aberta).
echo.
"%PY%" "%ROOT%\scripts\orc_uart_probe.py" %*
echo.
echo Codigo de saida: %ERRORLEVEL%
:fim
endlocal
pause
