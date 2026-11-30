@echo off
rem Rebuilds every result from the latest recordings (needs ../herd/data). Takes about 10 minutes per day of data.
cd /d "%~dp0"
py ..\herd\analyze.py --out ..\herd\report_latest || goto :fail
py extract.py || goto :fail
py impact.py || goto :fail
py router.py || goto :fail
py herds.py || goto :fail
py forecast.py || goto :fail
py real_herds.py || goto :fail
py smoke_test.py || goto :fail
echo All results rebuilt.
pause
exit /b 0
:fail
echo A step failed; the results above it are rebuilt, the rest are from the previous run.
pause
exit /b 1
