@echo off
setlocal enabledelayedexpansion
title ShitCode Local Client Agent
cd /d "%~dp0"

set "CLI_DIR=%~dp0"
if "%CLI_DIR:~-1%"=="\" set "CLI_DIR=%CLI_DIR:~0,-1%"
set "RUNTIME_DIR=%SHITCODE_RUNTIME_DIR%"
if "%RUNTIME_DIR%"=="" set "RUNTIME_DIR=%CLI_DIR%\resources"
set "PY_DIR=%RUNTIME_DIR%\python"
set "PY_EXE=%PY_DIR%\python.exe"
set "DEPS_HASH_FILE=%RUNTIME_DIR%\.deps_hash"
set "REQ_FILE=%CLI_DIR%\requirements.txt"
set "MANIFEST_FILE=%CLI_DIR%\core\runtime_manifest.json"

REM Prevent any bleed from system Python or user-global site-packages
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PYTHONHOME="

if not exist "%RUNTIME_DIR%" mkdir "%RUNTIME_DIR%"

REM Detect architecture (x64 vs arm64)
set "PLAT_KEY=win32-x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PLAT_KEY=win32-arm64"

REM 1. Download & extract isolated Python 3.12 runtime if missing (single source of truth: runtime_manifest.json)
if not exist "%PY_EXE%" (
    echo.
    echo [ShitCode] First-time setup: preparing isolated Python 3.12 runtime ^(%PLAT_KEY%^)...
    echo [ShitCode] Target: %PY_DIR% ^(zero system-wide Python install required^)

    for /f "usebackq tokens=1,2 delims=|" %%A in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "$m = Get-Content -Raw '%MANIFEST_FILE%' | ConvertFrom-Json; $p = $m.platforms.'%PLAT_KEY%'; Write-Output ($p.url + '|' + $p.sha256)"`) do (
        set "PY_URL=%%A"
        set "PY_SHA=%%B"
    )
    if "!PY_URL!"=="" (
        echo [ShitCode] ERROR: Could not read runtime_manifest.json for %PLAT_KEY%.
        pause
        exit /b 1
    )

    set "TMP_DIR=%RUNTIME_DIR%\.tmp-py-%RANDOM%"
    mkdir "!TMP_DIR!"
    set "TAR_FILE=!TMP_DIR!\python.tar.gz"

    where curl.exe >nul 2>nul
    if !ERRORLEVEL! EQU 0 (
        curl.exe -fL --progress-bar -o "!TAR_FILE!" "!PY_URL!"
    ) else (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri '!PY_URL!' -OutFile '!TAR_FILE!'"
    )
    if !ERRORLEVEL! NEQ 0 (
        echo [ShitCode] ERROR: Failed to download Python runtime. Check your internet connection and retry.
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        pause
        exit /b 1
    )

    echo [ShitCode] Verifying SHA-256 checksum...
    set "ACTUAL_SHA="
    for /f "skip=1 tokens=1" %%H in ('certutil -hashfile "!TAR_FILE!" SHA256 ^| findstr /v "CertUtil"') do (
        if not defined ACTUAL_SHA set "ACTUAL_SHA=%%H"
    )
    if /i not "!ACTUAL_SHA!"=="!PY_SHA!" (
        echo [ShitCode] ERROR: Checksum mismatch! Expected !PY_SHA!, got !ACTUAL_SHA!.
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        pause
        exit /b 1
    )

    echo [ShitCode] Extracting isolated Python runtime...
    tar.exe -xzf "!TAR_FILE!" -C "!TMP_DIR!"
    if !ERRORLEVEL! NEQ 0 (
        echo [ShitCode] ERROR: Failed to extract Python archive.
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        pause
        exit /b 1
    )

    if exist "%PY_DIR%" rmdir /s /q "%PY_DIR%" >nul 2>nul
    move "!TMP_DIR!\python" "%PY_DIR%" >nul
    rmdir /s /q "!TMP_DIR!" >nul 2>nul

    if not exist "%PY_EXE%" (
        echo [ShitCode] ERROR: Isolated python.exe not found after extraction.
        pause
        exit /b 1
    )
    echo [ShitCode] Isolated Python 3.12 runtime ready.
)

REM 2. Sync isolated pip dependencies when requirements.txt changes
set "CUR_REQ_HASH="
for /f "skip=1 tokens=1" %%H in ('certutil -hashfile "%REQ_FILE%" SHA256 ^| findstr /v "CertUtil"') do (
    if not defined CUR_REQ_HASH set "CUR_REQ_HASH=%%H"
)
set "SAVED_REQ_HASH="
if exist "%DEPS_HASH_FILE%" set /p SAVED_REQ_HASH=<"%DEPS_HASH_FILE%"

if /i not "!CUR_REQ_HASH!"=="!SAVED_REQ_HASH!" (
    echo.
    echo [ShitCode] Installing/updating isolated local dependencies...
    "%PY_EXE%" -m pip install --no-input --disable-pip-version-check --timeout 30 --retries 3 -r "%REQ_FILE%"
    if !ERRORLEVEL! NEQ 0 (
        echo [ShitCode] ERROR: Dependency installation failed. Check your network and try again.
        pause
        exit /b 1
    )
    >"%DEPS_HASH_FILE%" echo !CUR_REQ_HASH!
    echo [ShitCode] Dependencies installed cleanly inside isolated runtime.
)

REM 3. Launch ShitCode CLI strictly using isolated Python
"%PY_EXE%" "%CLI_DIR%\shitcode.py" %*

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Client exited with error code %ERRORLEVEL%.
    pause
)
