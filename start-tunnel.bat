@echo off
setlocal
cd /d "%~dp0"
set "NODE_EXE=node.exe"
where node.exe >nul 2>&1
if errorlevel 1 if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe" set "NODE_EXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe"
"%NODE_EXE%" "%~dp0scripts\tunnel.mjs" start
exit /b %errorlevel%
