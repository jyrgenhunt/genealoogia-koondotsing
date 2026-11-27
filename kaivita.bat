@echo off
chcp 65001 >nul
cd /d "%~dp0"
python koondotsing.py || py koondotsing.py
pause
