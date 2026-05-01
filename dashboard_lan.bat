@echo off
setlocal
cd /d "%~dp0"

echo.
echo ============================================================
echo   JoseObesoDados - Modo REDE (acesso de outras maquinas)
echo ============================================================
echo.
echo   Local:     http://localhost:9000/
echo   Tailscale: http://SEU-IP-TAILSCALE:9000/
echo   LAN:      http://SEU-IP-LOCAL:9000/
echo.
echo   Ctrl+C pra encerrar.
echo.
echo   Descobrir seu IP Tailscale: abre o app Tailscale ou roda
echo   'tailscale ip' no PowerShell. Vai ser tipo 100.64.x.x
echo.
echo   Se firewall do Windows pedir, libere o python.exe.
echo.

python server.py --host 0.0.0.0 %*

set ERR=%ERRORLEVEL%
echo.
if not "%ERR%"=="0" (
    echo [ERRO] server.py saiu com codigo %ERR%.
    echo.
)
pause
endlocal
