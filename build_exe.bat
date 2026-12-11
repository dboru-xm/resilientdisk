@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  ResilientDisk - build Windows executable (onedir)
echo ============================================================
echo.

set "PYTHON=python"
%PYTHON% -c "import sys" >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if not errorlevel 1 set "PYTHON=py"
)
%PYTHON% -c "import sys" >nul 2>nul
if errorlevel 1 goto :nopython

set "PYTHONPATH="
if exist "vendor\PyInstaller\__init__.py" goto :use_vendor
call :ensure_venv
if errorlevel 1 goto :fail
goto :deps_ready

:use_vendor
echo [1/5] Using local dependencies in vendor\
set "PYTHONPATH=%~dp0vendor"

:deps_ready
if not exist "fix_drive_letter.bat" (
    echo [ERROR] fix_drive_letter.bat is missing from the project root.
    echo         It must ship next to resilientdisk.exe for ghost drive-letter repair.
    goto :fail
)
echo [3/5] Cleaning old build outputs ...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if not exist "build\tmp" mkdir "build\tmp"
if not exist "build\pyi" mkdir "build\pyi"

set "TMP=%~dp0build\tmp"
set "TEMP=%~dp0build\tmp"

echo [4/5] Running PyInstaller (onedir, no UPX, version resource) ...
"%PYTHON%" -m PyInstaller ^
    --noconfirm --clean --onedir --console ^
    --noupx ^
    --name resilientdisk ^
    --version-file "%~dp0version_info.txt" ^
    --distpath "dist" ^
    --workpath "build\pyi" ^
    --specpath "build" ^
    --collect-submodules resilientdisk ^
    --exclude-module tkinter ^
    --exclude-module unittest ^
    --exclude-module pydoc ^
    run_resilientdisk.py
if errorlevel 1 goto :fail

rem Ship README/LICENSE/fix_drive_letter.bat next to the exe so a zipped folder is self-contained.
if exist "README.md" copy /y "README.md" "dist\resilientdisk\README.md" >nul
if exist "LICENSE" copy /y "LICENSE" "dist\resilientdisk\LICENSE" >nul
copy /y "fix_drive_letter.bat" "dist\resilientdisk\fix_drive_letter.bat" >nul
if not exist "dist\resilientdisk\fix_drive_letter.bat" (
    echo [ERROR] failed to copy fix_drive_letter.bat into dist\resilientdisk\
    goto :fail
)

if /I "%~1"=="--skip-smoke" goto :ok

echo [5/5] Smoke test ...
if not exist "dist\resilientdisk\resilientdisk.exe" (
    echo [ERROR] dist\resilientdisk\resilientdisk.exe was not produced.
    goto :fail
)
"dist\resilientdisk\resilientdisk.exe" --version
if errorlevel 1 goto :fail

:ok
echo.
echo ============================================================
echo  Build OK
echo  Output: %~dp0dist\resilientdisk\resilientdisk.exe
echo.
echo  onedir is used on purpose: no self-extraction to TEMP, which
echo  lowers the chance of SmartScreen/AV heuristics flagging it.
echo  Zip the whole dist\resilientdisk folder for distribution.
echo.
echo  Run it from an elevated PowerShell, for example:
echo    .\dist\resilientdisk\resilientdisk.exe doctor
echo    .\dist\resilientdisk\resilientdisk.exe scan --volume G --plan-only
echo    .\dist\resilientdisk\resilientdisk.exe visualize 1
echo ============================================================
goto :eof

:ensure_venv
if exist ".venv-build\Scripts\python.exe" (
    ".venv-build\Scripts\python.exe" -m pip --version >nul 2>nul
    if errorlevel 1 (
        echo [WARN] existing .venv-build has no pip, recreating...
        rmdir /s /q .venv-build
    )
)
if not exist ".venv-build\Scripts\python.exe" (
    echo [1/5] Creating build virtualenv .venv-build ...
    %PYTHON% -m venv .venv-build
    if errorlevel 1 exit /b 1
)
set "PYTHON=.venv-build\Scripts\python.exe"
"%PYTHON%" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] pip is not available in .venv-build.
    exit /b 1
)
echo [2/5] Installing build dependencies from requirements.txt ...
echo        Set PIP_INDEX_URL to use a mirror (e.g. Tsinghua) if pip is slow.
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 exit /b 1
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
exit /b 0

:nopython
echo [ERROR] Python 3.10+ not found. Install it from python.org first.
goto :fail

:fail
echo.
echo [FAILED] Build did not finish. Check the messages above.
exit /b 1
