@echo off
chcp 65001 >nul
title Lyrics Display
cd /d "%~dp0"

python -c "import serial, PIL, winrt.windows.media.control, winrt.windows.storage.streams" 2>nul || (
  echo Installing the Python packages this app needs...
  python -m pip install --disable-pip-version-check -r requirements.txt || goto :error
)

python lyrics_bridge.py %*
if errorlevel 1 goto :error
exit /b 0

:error
echo.
echo Something went wrong - see the message above.
pause
