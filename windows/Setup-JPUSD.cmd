@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup-JPUSD.ps1"
if errorlevel 1 (
  echo.
  echo JP-USD installation failed. Review the error above.
  pause
  exit /b 1
)
echo.
echo JP-USD installed successfully.
exit /b 0
