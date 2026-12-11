@echo off
setlocal
title Persona Local Startup
set "PERSONA_STARTUP=%~dp0start_persona.py"

if defined PERSONA_PYTHON (
    "%PERSONA_PYTHON%" "%PERSONA_STARTUP%" --once
) else (
    where py.exe >nul 2>nul
    if errorlevel 1 (
        python "%PERSONA_STARTUP%" --once
    ) else (
        py -3 "%PERSONA_STARTUP%" --once
    )
)

if errorlevel 1 (
    echo.
    echo Persona did not start. See the error above and the startup log below.
    echo Default startup log: "%~dp0.state\startup.log"
    if /i not "%~1"=="--check" pause
    exit /b 1
)

if /i "%~1"=="--check" exit /b 0
start "" "http://127.0.0.1:18766/"
