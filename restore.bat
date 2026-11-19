@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    echo Usage: restore.bat PATH_TO_BACKUP_ZIP
    exit /b 2
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\backup-files.ps1" -RestoreFile "%~1"
exit /b %errorlevel%
