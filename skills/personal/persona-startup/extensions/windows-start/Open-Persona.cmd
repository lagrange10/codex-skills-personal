@echo off
setlocal
title Persona Local Startup
set "PERSONA_STARTUP=%~dp0start_persona.py"
set "PERSONA_OPEN=--open-browser"
if /i "%~1"=="--check" set "PERSONA_OPEN="

if defined PERSONA_PYTHON (
    "%PERSONA_PYTHON%" "%PERSONA_STARTUP%" --once %PERSONA_OPEN%
) else (
    where py.exe >nul 2>nul
    if errorlevel 1 (
        python "%PERSONA_STARTUP%" --once %PERSONA_OPEN%
    ) else (
        py -3 "%PERSONA_STARTUP%" --once %PERSONA_OPEN%
    )
)

if errorlevel 1 (
    echo.
    echo Persona did not start. See the error above and the startup log below.
    echo Default startup log: "%~dp0.state\startup.log"
    if /i not "%~1"=="--check" pause
    exit /b 1
)

exit /b 0
