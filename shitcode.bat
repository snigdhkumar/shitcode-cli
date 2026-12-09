@echo off
setlocal
title ShitCode CLI
set "SHITCODE_CALLER_CWD=%CD%"

set "CLI_DIR=%~dp0"
if "%CLI_DIR:~-1%"=="\" set "CLI_DIR=%CLI_DIR:~0,-1%"
setlocal enabledelayedexpansion
set "RUNTIME_DIR=%SHITCODE_RUNTIME_DIR%"
if "!RUNTIME_DIR!"=="" set "RUNTIME_DIR=!CLI_DIR!\resources"
set "PY_DIR=!RUNTIME_DIR!\python"
set "PY_EXE=!PY_DIR!\python.exe"
set "RUNTIME_ID_FILE=!RUNTIME_DIR!\.runtime_id"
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

REM 0. Pre-Python self-healing auto-update (uses native Windows TLS before Python starts)
if "!SETUP_ONLY!"=="0" if not "%SHITCODE_NO_AUTO_UPDATE%"=="1" if not "%SHITCODE_ALREADY_AUTO_UPDATED%"=="1" (
    set "SUB1=%~1"
    if /i not "!SUB1!"=="--no-auto-update" if /i not "!SUB1!"=="--ipc-stdio" if /i not "!SUB1!"=="uninstall" if /i not "!SUB1!"=="help" if /i not "!SUB1!"=="-h" if /i not "!SUB1!"=="--help" if /i not "!SUB1!"=="version" if /i not "!SUB1!"=="-v" if /i not "!SUB1!"=="--version" if /i not "!SUB1!"=="path" if /i not "!SUB1!"=="open" if /i not "!SUB1!"=="config" (
        call :pre_python_update
        if "!SHITCODE_REEXEC!"=="1" (
            set "SHITCODE_ALREADY_AUTO_UPDATED=1"
            if exist "!CLI_DIR!\shitcode.bat.new" (
                move /y "!CLI_DIR!\shitcode.bat.new" "%~f0" >nul 2>nul
            )
            "%~f0" %*
            exit /b !ERRORLEVEL!
        )
    )
)

REM Detect architecture (x64 vs arm64)
set "PLAT_KEY=win32-x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PLAT_KEY=win32-arm64"

REM 1. Read expected runtime_id from manifest and replace legacy/missing runtime with official PSF-signed Python 3.12
set "EXPECTED_RUNTIME_ID="
for /f "usebackq delims=" %%R in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "$m = Get-Content -Raw -LiteralPath $env:MANIFEST_FILE | ConvertFrom-Json; Write-Output $m.platforms.($env:PLAT_KEY).runtime_id"`) do (
    if not defined EXPECTED_RUNTIME_ID set "EXPECTED_RUNTIME_ID=%%R"
)

set "SAVED_RUNTIME_ID="
if exist "!RUNTIME_ID_FILE!" set /p SAVED_RUNTIME_ID=<"!RUNTIME_ID_FILE!"

set "NEED_RUNTIME_SETUP=0"
if not exist "!PY_EXE!" set "NEED_RUNTIME_SETUP=1"
if defined EXPECTED_RUNTIME_ID (
    if /i not "!SAVED_RUNTIME_ID!"=="!EXPECTED_RUNTIME_ID!" set "NEED_RUNTIME_SETUP=1"
)

if "!NEED_RUNTIME_SETUP!"=="1" (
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

REM 3. If --setup-only (called by installer), stop after essential runtime & dependencies; Chromium downloads in background inside TUI
if "!SETUP_ONLY!"=="1" (
    exit /b 0
)

REM 4. Launch ShitCode CLI strictly using isolated PSF-signed runtime
"!PY_EXE!" "!CLI_DIR!\shitcode.py" %*
set "EXIT_CODE=!ERRORLEVEL!"
if !EXIT_CODE! NEQ 0 (
    if "%~1"=="" pause
)
exit /b !EXIT_CODE!

:pre_python_update
set "SHITCODE_REEXEC=0"
set "PRE_UPD_PS1=!CLI_DIR!\scripts\pre_update.ps1"
if not exist "!PRE_UPD_PS1!" exit /b 0
powershell -NoProfile -ExecutionPolicy Bypass -File "!PRE_UPD_PS1!" -CliDir "!CLI_DIR!"
if !ERRORLEVEL! EQU 42 set "SHITCODE_REEXEC=1"
exit /b 0

:setup_runtime
echo   [runtime] Setting up official PSF-signed Python 3.12 runtime (!PLAT_KEY!)...
set "PY_URL="
set "PY_SHA="
set "PY_ARCH_TYPE="
set "PY_RUNTIME_ID="
set "GET_PIP_URL="
for /f "usebackq tokens=1,2,3,4,5 delims=|" %%A in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "$m = Get-Content -Raw -LiteralPath $env:MANIFEST_FILE | ConvertFrom-Json; $p = $m.platforms.($env:PLAT_KEY); $gp = if ($m.get_pip_url) { $m.get_pip_url } else { 'https://bootstrap.pypa.io/get-pip.py' }; Write-Output ($p.url + '|' + $p.sha256 + '|' + $p.archive_type + '|' + $p.runtime_id + '|' + $gp)"`) do (
    set "PY_URL=%%A"
    set "PY_SHA=%%B"
    set "PY_ARCH_TYPE=%%C"
    set "PY_RUNTIME_ID=%%D"
    set "GET_PIP_URL=%%E"
)
if "!PY_URL!"=="" (
    echo   [error] Could not read runtime manifest for !PLAT_KEY!.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

set "BOOTSTRAP_LOCK=!RUNTIME_DIR!\.bootstrap.lock"
>"!BOOTSTRAP_LOCK!" echo %RANDOM%
set "TMP_DIR=!RUNTIME_DIR!\.tmp-py-%RANDOM%"
mkdir "!TMP_DIR!"
if /i "!PY_ARCH_TYPE!"=="zip" (
    set "ARC_FILE=!TMP_DIR!\python.zip"
) else (
    set "ARC_FILE=!TMP_DIR!\python.tar.gz"
)

where curl.exe >nul 2>nul
if !ERRORLEVEL! EQU 0 (
    curl.exe -fsSL -o "!ARC_FILE!" "!PY_URL!" >>"!SETUP_LOG!" 2>&1
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -Uri $env:PY_URL -OutFile $env:ARC_FILE -UseBasicParsing" >>"!SETUP_LOG!" 2>&1
)
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Failed to download Python runtime. Check your internet connection.
    rmdir /s /q "!TMP_DIR!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

set "ACTUAL_SHA="
for /f "skip=1 tokens=1" %%H in ('certutil -hashfile "!ARC_FILE!" SHA256 ^| findstr /v "CertUtil"') do (
    if not defined ACTUAL_SHA set "ACTUAL_SHA=%%H"
)
if /i not "!ACTUAL_SHA!"=="!PY_SHA!" (
    echo   [error] Runtime integrity verification failed.
    rmdir /s /q "!TMP_DIR!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

if /i "!PY_ARCH_TYPE!"=="zip" (
    mkdir "!TMP_DIR!\python" >nul 2>nul
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Expand-Archive -Path $env:ARC_FILE -DestinationPath (Join-Path $env:TMP_DIR 'python') -Force" >>"!SETUP_LOG!" 2>&1
    if !ERRORLEVEL! NEQ 0 (
        echo   [error] Failed to extract PSF Python runtime archive.
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        if "!SETUP_ONLY!"=="0" pause
        exit /b 1
    )
    REM Enable site-packages in python312._pth
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$pySub = Join-Path $env:TMP_DIR 'python'; Get-ChildItem -Path $pySub -Filter 'python*._pth' | ForEach-Object { $txt = Get-Content -Raw $_.FullName; $txt = $txt -replace '#\s*import site', 'import site'; Set-Content -Path $_.FullName -Value $txt -Encoding ASCII }" >>"!SETUP_LOG!" 2>&1

    REM Bootstrap pip via get-pip.py inside the PSF-signed runtime
    set "GET_PIP_FILE=!TMP_DIR!\get-pip.py"
    where curl.exe >nul 2>nul
    if !ERRORLEVEL! EQU 0 (
        curl.exe -fsSL -o "!GET_PIP_FILE!" "!GET_PIP_URL!" >>"!SETUP_LOG!" 2>&1
    ) else (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -Uri $env:GET_PIP_URL -OutFile $env:GET_PIP_FILE -UseBasicParsing" >>"!SETUP_LOG!" 2>&1
    )
    "!TMP_DIR!\python\python.exe" "!GET_PIP_FILE!" setuptools wheel --no-warn-script-location --disable-pip-version-check >>"!SETUP_LOG!" 2>&1
    if !ERRORLEVEL! NEQ 0 (
        echo   [error] Failed to initialize pip in PSF Python runtime. See "!SETUP_LOG!".
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        if "!SETUP_ONLY!"=="0" pause
        exit /b 1
    )
) else (
    tar.exe -xzf "!ARC_FILE!" -C "!TMP_DIR!" >>"!SETUP_LOG!" 2>&1
    if !ERRORLEVEL! NEQ 0 (
        echo   [error] Failed to extract runtime archive.
        rmdir /s /q "!TMP_DIR!" >nul 2>nul
        if "!SETUP_ONLY!"=="0" pause
        exit /b 1
    )
)

if exist "!PY_DIR!" rmdir /s /q "!PY_DIR!" >nul 2>nul
move "!TMP_DIR!\python" "!PY_DIR!" >nul
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Could not move new Python runtime into place. Close any running shitcode processes and retry.
    if exist "!BOOTSTRAP_LOCK!" del /f /q "!BOOTSTRAP_LOCK!" >nul 2>nul
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)
rmdir /s /q "!TMP_DIR!" >nul 2>nul
if exist "!BOOTSTRAP_LOCK!" del /f /q "!BOOTSTRAP_LOCK!" >nul 2>nul

if not exist "!PY_EXE!" (
    echo   [error] Runtime binary missing after extraction.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)

if defined PY_RUNTIME_ID (
    >"!RUNTIME_ID_FILE!" echo !PY_RUNTIME_ID!
)
if exist "!DEPS_HASH_FILE!" del /f /q "!DEPS_HASH_FILE!" >nul 2>nul
exit /b 0

:sync_deps
echo   [deps] Installing local dependencies...
"!PY_EXE!" -m pip install --quiet --no-input --disable-pip-version-check --no-warn-script-location --no-build-isolation --timeout 45 --retries 3 -r "!REQ_FILE!" >>"!SETUP_LOG!" 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Dependency setup failed. See "!SETUP_LOG!" for details.
    if "!SETUP_ONLY!"=="0" pause
    exit /b 1
)
"!PY_EXE!" -c "import websockets, httpx, mss, textual" >>"!SETUP_LOG!" 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [error] Core dependency verification failed. Re-running pip install...
    "!PY_EXE!" -m pip install --no-input --disable-pip-version-check --no-warn-script-location --no-build-isolation --timeout 45 --retries 3 -r "!REQ_FILE!" >>"!SETUP_LOG!" 2>&1
    "!PY_EXE!" -c "import websockets, httpx, mss, textual" >>"!SETUP_LOG!" 2>&1
    if !ERRORLEVEL! NEQ 0 (
        echo   [error] Core dependencies are still missing. See "!SETUP_LOG!" for details.
        if "!SETUP_ONLY!"=="0" pause
        exit /b 1
    )
)
>"!DEPS_HASH_FILE!" echo !CUR_REQ_HASH!
exit /b 0

:setup_browser
"!PY_EXE!" -c "import os, sys; sys.path.insert(0, os.environ['CLI_DIR']); from core.browser_installer import is_browser_ready; sys.exit(0 if is_browser_ready() else 1)" >nul 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo   [browser] Installing Chromium browser engine...
    "!PY_EXE!" -c "import os, sys; sys.path.insert(0, os.environ['CLI_DIR']); from core.browser_installer import ensure_browser_installed; ok, msg = ensure_browser_installed(interactive=False); print('  [browser]', msg if ok else 'Notice: ' + msg)"
)
exit /b 0
