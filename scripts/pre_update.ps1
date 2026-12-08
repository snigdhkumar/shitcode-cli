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

    $curClean = ($curVer -replace "-.*$", "") -replace "[^0-9\.]", ""
    $remClean = ($remVer -replace "-.*$", "") -replace "[^0-9\.]", ""
    if (-not $curClean -or -not $remClean) { exit 0 }
    if ($curClean -notmatch "\.") { $curClean = "$curClean.0" }
    if ($remClean -notmatch "\.") { $remClean = "$remClean.0" }
    $curParts = ($curClean -split "\.") | Select-Object -First 4
    $remParts = ($remClean -split "\.") | Select-Object -First 4
    if ([version]($remParts -join ".") -le [version]($curParts -join ".")) { exit 0 }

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
        $bakDir = Join-Path $tmp "bak"
        New-Item -ItemType Directory -Path $bakDir -Force | Out-Null
        $swapped = @()
        try {
            Get-ChildItem -Path $src -Force | ForEach-Object {
                if ($protect -contains $_.Name) { return }
                $dst = Join-Path $CliDir $_.Name
                if ($_.Name -ieq "shitcode.bat") {
                    # Do not overwrite shitcode.bat in-place while cmd.exe is executing it
                    Copy-Item -Path $_.FullName -Destination (Join-Path $CliDir "shitcode.bat.new") -Force
                    return
                }
                if ($_.PSIsContainer) {
                    $bakItem = Join-Path $bakDir $_.Name
                    if (Test-Path $dst) {
                        Move-Item -Path $dst -Destination $bakItem -Force
                        $swapped += @{ Dst = $dst; Bak = $bakItem }
                    }
                    Copy-Item -Path $_.FullName -Destination $dst -Recurse -Force
                } else {
                    Copy-Item -Path $_.FullName -Destination $dst -Force
                }
            }
        } catch {
            # Roll back any moved directories so the install is never left half-deleted
            foreach ($s in $swapped) {
                if (Test-Path $s.Dst) { Remove-Item -Path $s.Dst -Recurse -Force -ErrorAction SilentlyContinue }
                if (Test-Path $s.Bak) { Move-Item -Path $s.Bak -Destination $s.Dst -Force -ErrorAction SilentlyContinue }
            }
            throw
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
