@echo off
setlocal
title Install V45 Subsurface Pipeline
cd /d %~dp0

set PY310=C:\Program Files\Python310\python.exe
if not exist "%PY310%" (
  echo ERROR: Python 3.10 not found at:
  echo   %PY310%
  pause
  exit /b 1
)

echo Installing V45 Python dependencies into Python 3.10...
"%PY310%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%PY310%" -m pip install -r "%~dp0requirements_v45.txt"
if errorlevel 1 goto :fail

echo.
echo Running V45 self-test...
"%PY310%" "%~dp0v45_pipeline.py" --self-test
if errorlevel 1 goto :fail

echo.
echo INSTALL COMPLETE
echo Run RUN_V45_PRODUCTION.bat to start.
pause
exit /b 0

:fail
echo.
echo INSTALL FAILED
pause
exit /b 1
