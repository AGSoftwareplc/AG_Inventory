@echo off
REM Load the demo businesses (or reset them to fresh demo data). Your own shop is not changed.
REM To delete them again:  .venv\Scripts\python demo.py --remove
cd /d "%~dp0"
.venv\Scripts\python demo.py %*
pause
