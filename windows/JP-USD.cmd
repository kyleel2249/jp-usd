@echo off
setlocal
set "APP=%~dp0desktop\JPUSD.Desktop.exe"
if not exist "%APP%" (
  echo JP-USD portable application is incomplete.
  echo Expected: "%APP%"
  pause
  exit /b 2
)
start "" "%APP%"
exit /b 0
