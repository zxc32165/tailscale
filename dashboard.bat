@echo off
setlocal
cd /d "%~dp0"

echo.
echo ============================================================
echo   JoseObesoDados - Dashboard Web (sem Chrome)
echo ============================================================
echo.
echo   Abra no browser: http://localhost:9000/
echo   Ctrl+C pra encerrar.
echo.

python server.py %*

set ERR=%ERRORLEVEL%
echo.
if not "%ERR%"=="0" (
    echo [ERRO] server.py saiu com codigo %ERR%.
    echo.
    echo Verifique:
    echo   1. Python instalado e no PATH (python --version)
    echo   2. Dependencias instaladas: pip install -r requirements.txt
    echo   3. Pasta Crash_Lab-main ultimo existe na Area de Trabalho
    echo.
)
pause
endlocal
