@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Dong Goi Tool Gui Ban (Portable ZIP)
cd /d "%~dp0"

set "PY_CMD="
where python >nul 2>&1
if %errorlevel% equ 0 set "PY_CMD=python"
if not defined PY_CMD (
    where py >nul 2>&1
    if %errorlevel% equ 0 set "PY_CMD=py -3"
)

if not defined PY_CMD (
    echo [LOI] Khong tim thay Python tren may!
    pause
    exit /b 1
)

echo Dang dong goi file ZIP sach de gui cho ban be...
echo.
%PY_CMD% -m core.updater --package
if %errorlevel% neq 0 (
    echo.
    echo [LOI] Dong goi that bai!
    pause
    exit /b 1
)

echo.
echo Ban chi can gui file .zip trong thu muc dist\ cho ban be.
echo Ban be tai ve -^> giai nen -^> bam Chay_Tool_Auto_Restart.bat la xong!
echo.
if exist "%~dp0dist" explorer "%~dp0dist"
pause
