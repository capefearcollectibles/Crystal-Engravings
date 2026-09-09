@echo off
setlocal
title V41.3 Updated Benchmark Production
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
echo V41.3 UPDATED BENCHMARK PRODUCTION
echo ================================================================
echo This runs the original C:\STL\v41_production.py unchanged.
echo It snapshots and validates the V41.3 runtime before/after the run.
echo No V42/V43/V44/V45 processing code is used.
echo.

"%PY310%" "%~dp0v41_3_updated.py"
set RC=%ERRORLEVEL%

echo.
if not "%RC%"=="0" (
  echo V41.3 UPDATED BENCHMARK FAILED with exit code %RC%
) else (
  echo V41.3 UPDATED BENCHMARK finished.
)
echo.
pause
exit /b %RC%
