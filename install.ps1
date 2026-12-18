<#
.SYNOPSIS
    One-command standalone bootstrap installer for C64U Studio on Windows.
.EXAMPLE
    irm https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install.ps1 | iex
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$InstallerArgs
)

$ErrorActionPreference = "Stop"
$RawInstallerUrl = "https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install_c64u_studio.py"

$PyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PyCmd) {
    $PyCmd = Get-Command py -ErrorAction SilentlyContinue
}
if (-not $PyCmd) {
    Write-Host "[C64U Studio] Python 3 not found — installing Python 3.13 via winget..." -ForegroundColor Cyan
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id Python.Python.3.13 -e --accept-package-agreements --accept-source-agreements
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
        $PyCmd = Get-Command python -ErrorAction SilentlyContinue
    }
}
if (-not $PyCmd) {
    throw "Python 3.10+ is required. Install Python from https://www.python.org/downloads/ and re-run."
}

$LocalScript = if ($PSScriptRoot) { Join-Path $PSScriptRoot "install_c64u_studio.py" } else { "" }
if ($LocalScript -and (Test-Path $LocalScript)) {
    & $PyCmd.Source $LocalScript @InstallerArgs
    exit $LASTEXITCODE
}

$TmpScript = Join-Path $env:TEMP "install_c64u_studio.py"
Invoke-WebRequest -Uri $RawInstallerUrl -OutFile $TmpScript -UseBasicParsing
try {
    & $PyCmd.Source $TmpScript @InstallerArgs
    exit $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $TmpScript -Force -ErrorAction SilentlyContinue
}
