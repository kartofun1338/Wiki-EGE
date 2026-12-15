@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Запуск Вики-ЕГЭ: окружение, зависимости, база, сайт в браузере.
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 run.py %*
) else (
    python run.py %*
)
if errorlevel 1 (
    echo.
    echo Запуск не удался. Нужен Python 3.10+ с https://www.python.org/downloads/ ^(при установке отметьте "Add Python to PATH"^).
)
pause
