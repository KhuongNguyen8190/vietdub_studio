@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1

cd /d "%~dp0"

set PY_EXE=
if exist "runtime\python.exe" set PY_EXE=runtime\python.exe
if "%PY_EXE%"=="" if exist ".venv\Scripts\python.exe" set PY_EXE=.venv\Scripts\python.exe

if "%PY_EXE%"=="" (
    echo [VietDub Studio] Khong tim thay runtime\python.exe hoac .venv\Scripts\python.exe!
    echo Vui long cai dat lai bang VietDubStudio_Setup.exe.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo [VietDub Studio] Da tao file .env tu .env.example. Hay dien GEMINI_API_KEY vao .env neu can.
    )
)

echo [VietDub Studio] Dang khoi dong ung dung...
"%PY_EXE%" main.py
if errorlevel 1 (
    echo.
    echo [VietDub Studio] Ung dung dung lai voi ma loi %ERRORLEVEL%.
    pause
)
