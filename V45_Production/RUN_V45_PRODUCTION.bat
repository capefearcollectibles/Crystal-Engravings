@echo off
setlocal
title V45.0.2 UV-First Subsurface Engraving Pipeline
cd /d %~dp0

set PY310=C:\Program Files\Python310\python.exe
if not exist "%PY310%" (
  echo ERROR: Python 3.10 not found at:
  echo   %PY310%
  echo.
  pause
  exit /b 1
)

echo ================================================================
echo V45.0.2 UV-FIRST SUBSURFACE ENGRAVING PIPELINE
echo ================================================================
echo Python: %PY310%
echo Root:   C:\STL
echo.

"%PY310%" "%~dp0v45_hotfix.py"
set RC=%ERRORLEVEL%

echo.
if not "%RC%"=="0" (
  echo V45 FAILED with exit code %RC%
) else (
  echo V45 finished.
)
echo.
pause
exit /b %RC%
