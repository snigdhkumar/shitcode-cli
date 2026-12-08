# ShitCode CLI Uninstaller for Windows
param(
    [switch]$Yes,
    [switch]$KeepData
)

$ErrorActionPreference = "Stop"

$InstallDir = if ($PSScriptRoot) { $PSScriptRoot } else { Join-Path $env:LOCALAPPDATA "shitcode-cli" }
$BinDir = Join-Path $InstallDir "bin"
$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ShitCodeCLI"

Write-Host ""
Write-Host "ShitCode CLI Uninstaller" -ForegroundColor Yellow
Write-Host "Install folder: $InstallDir" -ForegroundColor DarkGray
Write-Host ""

if (-not $Yes) {
    $ans = Read-Host "Completely remove ShitCode CLI, its Python runtime, browsers, and all local data? [y/N]"
    if ($ans -notmatch "^(y|yes)$") {
        Write-Host "Uninstall cancelled." -ForegroundColor DarkGray
        exit 0
    }
}

# 0. Stop any running Python processes hosted inside $InstallDir so locked .pyd/.exe files can be deleted
#    Exclude the current PowerShell process and its ancestor chain (e.g. parent python.exe when run via `shitcode uninstall`)
try {
    $normInst = $InstallDir.TrimEnd("\").ToLowerInvariant()
    $allProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    $procParentMap = @{}
    foreach ($p in $allProcs) {
        $procParentMap[[int]$p.ProcessId] = [int]$p.ParentProcessId
    }
    $skipPids = New-Object System.Collections.Generic.HashSet[int]
    $curPid = [int]$PID
    while ($curPid -gt 0 -and $skipPids.Add($curPid)) {
        if ($procParentMap.ContainsKey($curPid)) {
            $curPid = $procParentMap[$curPid]
        } else {
            break
        }
    }
    $allProcs | Where-Object {
        -not $skipPids.Contains([int]$_.ProcessId) -and
        $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($normInst)
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
} catch {}

# 1. Remove bin directory from User PATH
try {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($userPath) {
        $parts = $userPath -split ";" | Where-Object {
            $_ -and ($_.TrimEnd("\") -ine $BinDir.TrimEnd("\"))
        }
        [Environment]::SetEnvironmentVariable("Path", ($parts -join ";"), "User")
    }
    Write-Host "[+] Removed shitcode-cli from User PATH." -ForegroundColor Green
} catch {
    Write-Host "[!] Could not update User PATH: $_" -ForegroundColor Yellow
}

# 2. Remove Windows Settings -> Installed Apps entry
try {
    if (Test-Path $RegPath) {
        Remove-Item -Path $RegPath -Recurse -Force
        Write-Host "[+] Removed Windows Apps & Features entry." -ForegroundColor Green
    }
} catch {
    Write-Host "[!] Could not remove registry entry: $_" -ForegroundColor Yellow
}

# 3. Remove installation directory completely (runtime, dependencies, browsers, profiles, config, logs)
if (Test-Path $InstallDir) {
    if ($KeepData) {
        $keepSet = @("config.json", "skills", ".shitcode")
        Get-ChildItem -Path $InstallDir -Force | ForEach-Object {
            if ($keepSet -notcontains $_.Name) {
                Remove-Item -Path $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        Write-Host "[+] Uninstalled ShitCode CLI (kept config.json, skills/, and .shitcode/ in $InstallDir)." -ForegroundColor Green
    } else {
        # Schedule a detached cleanup script from TEMP so every file & folder in $InstallDir is wiped cleanly after exit
        $cleanupPs = Join-Path $env:TEMP ("sc-cleanup-" + [guid]::NewGuid().ToString("N").Substring(0, 8) + ".cmd")
        $cmdContent = "@echo off`r`nchcp 65001 >nul 2>&1`r`nping -n 3 127.0.0.1 >nul`r`nrmdir /s /q `"$InstallDir`" 2>nul`r`nif exist `"$InstallDir`" (`r`n  ping -n 3 127.0.0.1 >nul`r`n  rmdir /s /q `"$InstallDir`" 2>nul`r`n)`r`ndel /f /q `"%~f0`" >nul 2>&1`r`n"
        [System.IO.File]::WriteAllText($cleanupPs, $cmdContent, (New-Object System.Text.UTF8Encoding $false))
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "`"$cleanupPs`"" -WorkingDirectory $env:TEMP -WindowStyle Hidden
        Write-Host "[+] ShitCode CLI and all local data/dependencies have been scheduled for complete removal." -ForegroundColor Green
    }
} else {
    Write-Host "[*] Install folder already removed." -ForegroundColor DarkGray
}

Write-Host "Reopen your terminal for PATH changes to take effect." -ForegroundColor DarkGray
Write-Host ""
