@echo off
setlocal
cd /d "%~dp0"

set CSC="C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist %CSC% (
    echo [ERROR] Khong tim thay .NET Framework csc.exe tai %CSC%
    exit /b 1
)

if not exist "assets\vietdub.ico" (
    echo [ERROR] Khong tim thay assets\vietdub.ico
    exit /b 1
)

%CSC% /nologo /target:winexe /platform:x64 /optimize+ /win32icon:assets\vietdub.ico /r:System.Windows.Forms.dll /out:VietDubStudio.exe launcher\VietDubStudioLauncher.cs
if errorlevel 1 (
    echo [ERROR] Bien dich VietDubStudio.exe that bai!
    exit /b 1
)

echo [OK] Da tao thanh cong VietDubStudio.exe!
