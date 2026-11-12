@echo off
cd /d "%~dp0"
echo Iniciando REXORA Web en http://127.0.0.1:8090
python app.py %*
pause
