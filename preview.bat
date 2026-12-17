@echo off
cd /d "%~dp0"
set PY=python
if not exist "%PY%" set PY=python
"%PY%" preview.py %*
pause
