@echo off
setlocal enabledelayedexpansion
title ShitCode CLI
set "SHITCODE_CALLER_CWD=%CD%"

set "CLI_DIR=%~dp0"
if "!CLI_DIR:~-1!"=="\" set "CLI_DIR=!CLI_DIR:~0,-1!"
set "RUNTIME_DIR=%SHITCODE_RUNTIME_DIR%"
if "!RUNTIME_DIR!"=="" set "RUNTIME_DIR=!CLI_DIR!\resources"
set "PY_DIR=!RUNTIME_DIR!\python"
set "PY_EXE=!PY_DIR!\python.exe"
set "DEPS_HASH_FILE=!RUNTIME_DIR!\.deps_hash"
set "REQ_FILE=!CLI_DIR!\requirements.txt"
set "MANIFEST_FILE=!CLI_DIR!\core\runtime_manifest.json"
set "LOGS_DIR=!CLI_DIR!\logs"
set "SETUP_LOG=!LOGS_DIR!\setup.log"
if "%PLAYWRIGHT_BROWSERS_PATH%"=="" set "PLAYWRIGHT_BROWSERS_PATH=!CLI_DIR!\.browsers"

REM Prevent any bleed from system Python or user-global site-packages
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PYTHONHOME="

if not exist "!RUNTIME_DIR!" mkdir "!RUNTIME_DIR!"
if not exist "!LOGS_DIR!" mkdir "!LOGS_DIR!"

set "SETUP_ONLY=0"
if /i "%~1"=="--setup-only" set "SETUP_ONLY=1"

REM Detect architecture (x64 vs arm64)
set "PLAT_KEY=win32-x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PLAT_KEY=win32-arm64"

REM 1. Download & extract isolated Python 3.12 runtime if missing
if not exist "!PY_EXE!" (
    call :setup_runtime
    if errorlevel 1 exit /b 1
)

REM 2. Sync isolated dependencies quietly (full details logged to logs\setup.log)
set "CUR_REQ_HASH="
for /f "skip=1 tokens=1" %%H in ('certutil -hashfile "!REQ_FILE!" SHA256 ^| findstr /v "CertUtil"') do (
    if not defined CUR_REQ_HASH set "CUR_REQ_HASH=%%H"
)
set "SAVED_REQ_HASH="
if exist "!DEPS_HASH_FILE!" set /p SAVED_REQ_HASH=<"!DEPS_HASH_FILE!"

if /i not "!CUR_REQ_HASH!"=="!SAVED_REQ_HASH!" (
    call :sync_deps
    if errorlevel 1 exit /b 1
)

REM 3. If --setup-only (called by installer), also install Chromium browser engine quietly
if "!SETUP_ONLY!"=="1" (
    call :setup_browser
    exit /b 0
)

REM 4. Launch ShitCode CLI strictly using isolated runtime
"!PY_EXE!" "!CLI_DIR!\shitcode.py" %*
set "EXIT_CODE=!ERRORLEVEL!"
if !EXIT_CODE! NEQ 0 (
    if "%~1"=="" pause
)
exit /b !EXIT_CODE!

:setup_runtime
echo   [runtime] Setting up isolated runtime (!PLAT_KEY!)...
set "PY_URL="
set "PY_SHA="
for /f "usebackq tokens=1,2 delims=|" %%A in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "$m = Get-Content -Raw -LiteralPath $env:MANIFEST_FILE | ConvertFrom-Json; $p = $m.platforms.($env:PLAT_KEY); Write-Output ($p.url + '|' + $p.sha256)"`) do (
    set "PY_URL=%%A"
    set "PY_SHA=%%B"
)
if "!PY_URL!"=="" (
    echo   [error] Could not read runtime manifest for !PLAT_KEY!.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

set "TMP_DIR=!RUNTIME_DIR!\.tmp-py-%RANDOM%"
mkdir "!TMP_DIR!"
set "TAR_FILE=!TMP_DIR!\python.tar.gz"

where curl.exe >nul 2>nul
if !ERRORLEVEL! EQU 0 (
    curl.exe -fsSL -o "!TAR_FILE!" "!PY_URL!" >>"!SETUP_LOG!" 2>&1
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -Uri $env:PY_URL -OutFile $env:TAR_FILE" >>"!SETUP_LOG!" 2>&1
)
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Failed to download runtime. Check your internet connection.
    rmdir /s /q "!TMP_DIR!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

set "ACTUAL_SHA="
for /f "skip=1 tokens=1" %%H in ('certutil -hashfile "!TAR_FILE!" SHA256 ^| findstr /v "CertUtil"') do (
    if not defined ACTUAL_SHA set "ACTUAL_SHA=%%H"
)
if /i not "!ACTUAL_SHA!"=="!PY_SHA!" (
    echo   [error] Runtime integrity verification failed.
    rmdir /s /q "!TMP_DIR!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

tar.exe -xzf "!TAR_FILE!" -C "!TMP_DIR!" >>"!SETUP_LOG!" 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Failed to extract runtime archive.
    rmdir /s /q "!TMP_DIR!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

if exist "!PY_DIR!" rmdir /s /q "!PY_DIR!" >nul 2>nul
move "!TMP_DIR!\python" "!PY_DIR!" >nul
rmdir /s /q "!TMP_DIR!" >nul 2>nul

if not exist "!PY_EXE!" (
    echo   [error] Runtime binary missing after extraction.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)
exit /b 0

:sync_deps
echo   [deps] Installing local dependencies...
"!PY_EXE!" -m pip install --quiet --no-input --disable-pip-version-check --no-warn-script-location --timeout 45 --retries 3 -r "!REQ_FILE!" >>"!SETUP_LOG!" 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Dependency setup failed. See "!SETUP_LOG!" for details.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)
>"!DEPS_HASH_FILE!" echo !CUR_REQ_HASH!
exit /b 0

:setup_browser
"!PY_EXE!" -c "import os, sys; sys.path.insert(0, os.environ['CLI_DIR']); from core.browser_installer import is_browser_ready; sys.exit(0 if is_browser_ready() else 1)" >nul 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [browser] Installing Chromium automation engine...
    "!PY_EXE!" -m playwright install chromium chromium-headless-shell >>"!SETUP_LOG!" 2>&1
    if !ERRORLEVEL! NEQ 0 (
        "!PY_EXE!" -m playwright install chromium >>"!SETUP_LOG!" 2>&1
    )
)
exit /b 0
