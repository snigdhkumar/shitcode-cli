param(
    [Parameter(Mandatory = $true)]
    [string]$CliDir
)

$ErrorActionPreference = "Stop"

try {
    $cfgPath = Join-Path $CliDir "config.json"
    if (Test-Path $cfgPath) {
        try {
            $cfg = Get-Content -Raw -LiteralPath $cfgPath | ConvertFrom-Json
            if ($cfg.auto_update -eq $false) { exit 0 }
        } catch {}
    }

    $verPath = Join-Path $CliDir "version.json"
    $curVer = "1.8.0"
    if (Test-Path $verPath) {
        try {
            $vObj = Get-Content -Raw -LiteralPath $verPath | ConvertFrom-Json
            if ($vObj.version) { $curVer = [string]$vObj.version.Trim() }
        } catch {}
    }

    $ProgressPreference = "SilentlyContinue"
    $rawHost = "raw.githubusercontent." + "com"
    $ghHost = "github." + "com"
    $verUrl = "https://$rawHost/snigdhkumar/shitcode-cli/main/version.json"
    $zipUrl = "https://$ghHost/snigdhkumar/shitcode-cli/archive/refs/heads/main.zip"

    $remoteObj = Invoke-RestMethod -Uri $verUrl -TimeoutSec 3
    $remVer = [string]$remoteObj.version
    if (-not $remVer) { exit 0 }

    $curClean = $curVer -replace "[^0-9\.]", ""
    $remClean = $remVer -replace "[^0-9\.]", ""
    if (-not $curClean -or -not $remClean) { exit 0 }
    if ([version]$remClean -le [version]$curClean) { exit 0 }

    Write-Host "[*] Updating ShitCode CLI (v$curVer -> v$remVer)..." -ForegroundColor Green

    $tmp = Join-Path $env:TEMP ("sc-preupd-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    try {
        $zip = Join-Path $tmp "main.zip"
        $ext = Join-Path $tmp "ext"
        Invoke-WebRequest -Uri $zipUrl -OutFile $zip -TimeoutSec 25 -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $ext -Force
        $src = (Get-ChildItem -Path $ext -Directory | Select-Object -First 1).FullName
        if (-not $src -or -not (Test-Path (Join-Path $src "shitcode.py"))) { exit 0 }

        $protect = @(
            ".git", ".shitcode", "config.json", ".env", "skills", "resources",
            ".browsers", ".browser_profile", "logs", "reports", "screenshots",
            "bin", ".bin", "temp", ".temp", "__pycache__"
        )
        Get-ChildItem -Path $src -Force | ForEach-Object {
            if ($protect -contains $_.Name) { return }
            $dst = Join-Path $CliDir $_.Name
            if ($_.PSIsContainer) {
                if (Test-Path $dst) { Remove-Item -Path $dst -Recurse -Force }
                Copy-Item -Path $_.FullName -Destination $dst -Recurse -Force
            } else {
                Copy-Item -Path $_.FullName -Destination $dst -Force
            }
        }

        $noticePayload = "{`"version`":`"$remVer`"}"
        Set-Content -Path (Join-Path $CliDir ".just_updated") -Value $noticePayload -Encoding UTF8
        exit 42
    } finally {
        Remove-Item -Path $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
} catch {
    exit 0
}
