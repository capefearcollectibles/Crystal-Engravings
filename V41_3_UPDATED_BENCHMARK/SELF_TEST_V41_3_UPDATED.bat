@echo off
setlocal
title V41.3 Updated Benchmark Self-Test
cd /d %~dp0

set PY310=C:\Program Files\Python310\python.exe
if not exist "%PY310%" (
  echo ERROR: Python 3.10 not found at:
  echo   %PY310%
  echo.
  pause
  exit /b 1
)

"%PY310%" "%~dp0v41_3_updated.py" --self-test
set RC=%ERRORLEVEL%
echo.
pause
exit /b %RC%
