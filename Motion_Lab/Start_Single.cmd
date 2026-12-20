@echo off
setlocal
title Motion Lab
cd /d "%~dp0"
python -B "app\monitor.py" --single %*
set "CODE=%ERRORLEVEL%"
if /I not "%~1"=="--check" pause
exit /b %CODE%
