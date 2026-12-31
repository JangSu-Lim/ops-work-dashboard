
@echo off
cd /d "%~dp0"
 
echo  Stopping status board...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8765" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
    echo   stopped PID %%a
)
 
timeout /t 1 >nul
 
echo  Starting...
start "StatusBoard" /min cmd /c "run_status_board.bat"
 
timeout /t 2 >nul
start "" "http://127.0.0.1:8765"
exit
 