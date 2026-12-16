@echo off
cd /d "%~dp0"
type nul > STOP
echo Сигнал остановки отправлен. Скрипт допишет видео и выйдет.
timeout /t 3 >nul
