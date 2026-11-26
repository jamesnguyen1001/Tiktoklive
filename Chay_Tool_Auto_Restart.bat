@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title TikTok LIVE Studio Auto-Restart Tool
cd /d "%~dp0"

set "PYTHON_EXE="
set "PYTHONW_EXE="

call :FIND_PYTHON
if defined PYTHON_EXE goto :LAUNCH

echo =======================================================================
echo   CHUA CO PYTHON 3 HOAC THIEU GIAO DIEN TKINTER TREN MAY NAY
echo =======================================================================
echo.
echo [1/3] Dang tu dong tai Python 3.12 chinh chu tu python.org (~25 MB)...
echo       (Chi can tai va cai dat 1 lan duy nhat, lan sau mo la chay ngay)
echo.

set "PY_URL=https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe"
set "PY_INSTALLER=%TEMP%\python-3.12.9-amd64.exe"

powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%PY_URL%' -OutFile '%PY_INSTALLER%'" >nul 2>&1

if exist "%PY_INSTALLER%" (
    echo [2/3] Dang cai dat Python 3.12 (khong can quyen Admin, cho 15-40 giay)...
    "%PY_INSTALLER%" /passive InstallAllUsers=0 PrependPath=1 Include_tcltk=1 Include_test=0
    del /f /q "%PY_INSTALLER%" >nul 2>&1
) else (
    echo [!] Khong tai truc tiep duoc tu python.org, dang thu cai qua Winget...
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements --silent
    )
)

echo [3/3] Dang kiem tra lai moi truong Python...
call :FIND_PYTHON
if defined PYTHON_EXE goto :LAUNCH

echo.
echo =======================================================================
echo   [LOI] KHONG THE TU DONG CAI DAT PYTHON 3!
echo   Vui long kiem tra mang Internet hoac tai thu cong tai:
echo   https://www.python.org/downloads/
echo   (Nho tich chon "Add python.exe to PATH" khi cai dat)
echo =======================================================================
pause
exit /b 1

:LAUNCH
if defined PYTHONW_EXE (
    start "" "%PYTHONW_EXE%" "%~dp0tiktok_auto_restart.py"
) else (
    start "" "%PYTHON_EXE%" "%~dp0tiktok_auto_restart.py"
)
exit /b 0

:FIND_PYTHON
set "PYTHON_EXE="
set "PYTHONW_EXE="

rem 1. Kiem tra thu muc cai dat per-user (moi cai xong se nam o day ngay lap tuc)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%~D\python.exe" (
        call :CHECK_PY "%%~D\python.exe"
        if defined PYTHON_EXE exit /b 0
    )
)

rem 2. Kiem tra thu muc cai dat toan he thong
for /d %%D in ("C:\Program Files\Python3*") do (
    if exist "%%~D\python.exe" (
        call :CHECK_PY "%%~D\python.exe"
        if defined PYTHON_EXE exit /b 0
    )
)

rem 3. Kiem tra Python Launcher (py -3)
where py >nul 2>&1
if !errorlevel! equ 0 (
    for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable)" 2^>nul`) do (
        call :CHECK_PY "%%~P"
        if defined PYTHON_EXE exit /b 0
    )
)

rem 4. Kiem tra python trong PATH (bo qua WindowsApps dummy stub)
for /f "usebackq delims=" %%P in (`where python 2^>nul`) do (
    echo "%%~P" | find /i "WindowsApps" >nul
    if !errorlevel! neq 0 (
        call :CHECK_PY "%%~P"
        if defined PYTHON_EXE exit /b 0
    )
)
exit /b 1

:CHECK_PY
set "CAND=%~1"
if not exist "%CAND%" exit /b 1
"%CAND%" -c "import tkinter; import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>&1
if !errorlevel! neq 0 exit /b 1
set "PYTHON_EXE=%CAND%"
for %%F in ("%CAND%") do set "CAND_DIR=%%~dpF"
if exist "%CAND_DIR%pythonw.exe" (
    set "PYTHONW_EXE=%CAND_DIR%pythonw.exe"
) else (
    set "PYTHONW_EXE=%CAND%"
)
exit /b 0
