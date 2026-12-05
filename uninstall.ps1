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
    $ans = Read-Host "Remove ShitCode CLI from your PC? [y/N]"
    if ($ans -notmatch "^(y|yes)$") {
        Write-Host "Uninstall cancelled." -ForegroundColor DarkGray
        exit 0
    }
}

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

# 3. Remove installation directory (optionally preserving config.json, skills/, .shitcode/)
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
        # Schedule a short detached cleanup so locked files in $InstallDir are removed cleanly after exit
        $cmdLine = "timeout /t 2 /nobreak >nul & rmdir /s /q `"$InstallDir`""
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c", $cmdLine -WindowStyle Hidden
        Write-Host "[+] ShitCode CLI has been uninstalled." -ForegroundColor Green
    }
} else {
    Write-Host "[*] Install folder already removed." -ForegroundColor DarkGray
}

Write-Host "Reopen your terminal for PATH changes to take effect." -ForegroundColor DarkGray
Write-Host ""
