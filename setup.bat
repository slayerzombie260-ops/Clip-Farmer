@echo off
REM One-time setup. Installs Python 3.12 and FFmpeg via winget, then dependencies.
REM Run this yourself from a terminal, or ask the agent to run it with your OK.

echo Installing Python 3.12...
winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto :fail

echo Installing FFmpeg...
winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto :fail

echo Installing Python dependencies...
py -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto :fail

echo.
echo Setup done. Verify with:
echo   py "%~dp0run.py" farm --help
goto :eof

:fail
echo Setup failed. Try running the steps manually (see README.md).
exit /b 1
