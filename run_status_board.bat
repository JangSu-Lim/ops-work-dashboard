@echo off
cd /d "%~dp0"

set "BOARD_PORT=8765"

rem -- kill previous server on this port --
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":%BOARD_PORT% .*LISTENING"') do taskkill /f /pid %%p >nul 2>&1

rem -- start server in background --
start "" /min .venv\Scripts\pythonw.exe status_board.py

rem -- wait up to 10s until server responds --
setlocal enabledelayedexpansion
set "READY="
for /l %%i in (1,1,10) do (
    if not defined READY (
        timeout /t 1 /nobreak >nul
        curl -s -o nul "http://127.0.0.1:%BOARD_PORT%/api/status" && set "READY=1"
    )
)

if not defined READY (
    echo.
    echo [!] Server not responding. Run manually to see the error:
    echo     .venv\Scripts\python.exe status_board.py
    echo.
    pause
    exit /b 1
)

rem -- open in default browser (normal tab) --
start "" "http://127.0.0.1:%BOARD_PORT%"

endlocal