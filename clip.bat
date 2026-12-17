@echo off
cd /d "%~dp0"
set "PY=python"
if not exist "%PY%" set "PY=python"
if not "%~1"=="" goto run
set /p "URL=Paste the live stream link and press Enter: "
"%PY%" clipper.py "%URL%"
goto end
:run
"%PY%" clipper.py %*
:end
pause
