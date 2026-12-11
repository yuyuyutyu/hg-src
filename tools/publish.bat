@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "URL=%~1"
if "%URL%"=="" set /p URL=Site URL (e.g. https://www.example.com): 
if "%URL%"=="" (
  echo no url, abort.
  pause
  exit /b 1
)

where python >nul 2>nul
if errorlevel 1 (
  echo python not found. install Python 3.8+ and add to PATH.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0publish.ps1" -Url "%URL%"
echo.
pause