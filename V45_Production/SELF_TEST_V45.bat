@echo off
setlocal
title V45 Self Test
cd /d %~dp0
set PY310=C:\Program Files\Python310\python.exe
if not exist "%PY310%" (
  echo ERROR: Python 3.10 not found at %PY310%
  pause
  exit /b 1
)
"%PY310%" "%~dp0v45_pipeline.py" --self-test
set RC=%ERRORLEVEL%
echo.
pause
exit /b %RC%
