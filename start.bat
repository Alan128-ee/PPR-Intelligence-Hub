@echo off
setlocal
cd /d "%~dp0"
docker compose --profile manual-live up -d --build --wait
if errorlevel 1 exit /b %errorlevel%
echo http://127.0.0.1:3000
