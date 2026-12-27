@echo off
setlocal

:: Resolve paths relative to this .bat file (placed inside ComfyUI-AudioCrossfadeLoop)
set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
set "SCRIPT=%SCRIPT_DIR%\capture_preset_gui.py"

:: Walk up 3 levels for ComfyUI_windows_portable (python_embeded), 2 levels for standard venv
for %%I in ("%SCRIPT_DIR%\..\..\..") do set "PORTABLE_ROOT=%%~fI"
for %%I in ("%SCRIPT_DIR%\..\..") do set "COMFY_ROOT=%%~fI"

if not exist "%SCRIPT%" (
    echo ERROR: Could not find %SCRIPT%
    pause
    exit /b 1
)

cd /d "%SCRIPT_DIR%"

if exist "%PORTABLE_ROOT%\python_embeded\python.exe" (
    "%PORTABLE_ROOT%\python_embeded\python.exe" "%SCRIPT%"
) else if exist "%COMFY_ROOT%\venv\Scripts\python.exe" (
    "%COMFY_ROOT%\venv\Scripts\python.exe" "%SCRIPT%"
) else (
    python.exe "%SCRIPT%"
)

if errorlevel 1 (
    echo.
    echo Primary Python failed. Trying system Python...
    python.exe "%SCRIPT%"
)

pause