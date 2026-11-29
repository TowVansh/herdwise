@echo off
rem Herdwise demo: opens in the browser at http://localhost:8501
cd /d "%~dp0"
py -m streamlit run app.py --server.headless false --browser.gatherUsageStats false
