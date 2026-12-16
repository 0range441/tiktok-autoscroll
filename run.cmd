@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python tiktok_bot.py %*
if errorlevel 1 pause
