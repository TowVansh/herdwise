@echo off
rem One-time setup on a new laptop: installs the Python packages the demo needs, then runs the smoke test.
cd /d "%~dp0"
py -m pip install -r requirements.txt
py smoke_test.py
echo.
echo If the last line says "ok", double-click run_demo.bat.
pause
