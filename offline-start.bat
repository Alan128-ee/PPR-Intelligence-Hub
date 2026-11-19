@echo off
setlocal
cd /d "%~dp0"
docker compose -f compose.yaml -f compose.offline.yaml up -d --no-build --pull never --wait
if errorlevel 1 exit /b %errorlevel%
echo http://127.0.0.1:3000
