# Installs and removes the actual candidate on a disposable GitHub-hosted runner.
# Only public release identity and pass/fail evidence may leave the runner.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$CandidateDirectory,
    [Parameter(Mandatory)][string]$IssuerKeysPath,
    [Parameter(Mandatory)][string]$ResultPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (-not $IsWindows -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or
    $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or -not $env:RUNNER_TEMP) {
    throw 'This installation lab requires a disposable GitHub-hosted Windows runner'
}

$manifest = Get-Content -LiteralPath (Join-Path $CandidateDirectory 'WINDOWS_MANIFEST.json') -Raw | ConvertFrom-Json
if ($env:GITHUB_SHA -notmatch '^[0-9a-f]{40}$' -or $manifest.source_commit -cne $env:GITHUB_SHA -or
    $manifest.production_go -ne $false -or $manifest.release_decision -cne 'HOLD' -or
    $manifest.unified_installer -ne $true -or $manifest.edition -cne 'normal' -or
    $manifest.offline_activation -cne 'issuer-signed-device-grant' -or
    $manifest.artifact -cne [IO.Path]::GetFileName($manifest.artifact) -or
    $manifest.artifact -notlike '*_Unified_Installer.exe') {
    throw 'Expected a unified HOLD candidate for the current checkout'
}
$installer = (Get-Item -LiteralPath (Join-Path $CandidateDirectory $manifest.artifact)).FullName
$installerHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
if ($installerHash -cne $manifest.artifact_sha256) { throw 'Installer digest mismatch' }
$issuerKeys = (Get-Item -LiteralPath $IssuerKeysPath).FullName

$appId = '{9C32D937-21A5-4A3A-90AE-F0662E60F24A}_is1'
$uninstallKeys = foreach ($hive in @('HKCU:', 'HKLM:')) {
    foreach ($node in @('Software', 'Software\Wow6432Node')) {
        "$hive\$node\Microsoft\Windows\CurrentVersion\Uninstall\$appId"
    }
}
function Get-ExistingInstallKeys {
    $uninstallKeys | Where-Object { Test-Path -LiteralPath $_ }
}
if (@(Get-ExistingInstallKeys).Count) { throw 'Runner already has a registered KOMI installation' }

function Invoke-LabProcess {
    param(
        [string]$Label,
        [string]$Executable,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [int]$TimeoutSeconds,
        [hashtable]$Environment = @{}
    )
    $start = [Diagnostics.ProcessStartInfo]::new($Executable)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $WorkingDirectory
    foreach ($argument in $Arguments) { $start.ArgumentList.Add($argument) }
    foreach ($name in $Environment.Keys) { $start.Environment[$name] = $Environment[$name] }
    $process = [Diagnostics.Process]::Start($start)
    try {
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            $process.Kill($true)
            if (-not $process.WaitForExit(30000)) { throw "$Label could not be stopped" }
            throw "$Label timed out"
        }
        if ($process.ExitCode -ne 0) { throw "$Label exited with code $($process.ExitCode)" }
    } finally {
        $process.Dispose()
    }
}

$lab = (New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP ('komi-install-' + [guid]::NewGuid().ToString('N')))).FullName
$program = Join-Path $lab 'Installed KOMI'
$profile = Join-Path $lab 'profile'
$database = Join-Path $profile 'synthetic.sqlite3'
$source = Join-Path $program 'source'
$python = Join-Path $program 'runtime\python.exe'
$uninstaller = Join-Path $program 'unins000.exe'
$defaultInstall = Join-Path $env:LOCALAPPDATA 'Programs\KOMI Report V5'
$uninstalled = $false
try {
    if (Test-Path -LiteralPath $defaultInstall) { throw 'Expected a clean runner profile' }
    $null = New-Item -ItemType Directory -Path $profile
    Invoke-LabProcess -Label 'Unified setup' -Executable $installer -WorkingDirectory $lab -TimeoutSeconds 900 -Arguments @(
        '/CURRENTUSER', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/NOICONS', '/MERGETASKS=!desktopicon', "/DIR=$program"
    )
    if (-not (Test-Path -LiteralPath $uninstaller -PathType Leaf) -or -not @(Get-ExistingInstallKeys).Count) {
        throw 'Setup did not register the installation and its uninstaller'
    }

    $environment = @{
        KOMI_APP_HOME = $profile
        KOMI_DB_PATH = $database
        KOMI_RUNTIME_CONFIG = (Join-Path $profile 'runtime.toml')
        KOMI_V46_DATABASE = (Join-Path $profile 'absent.sqlite3')
        KOMI_LOG_DIR = (Join-Path $profile 'logs')
        KOMI_DISCOVERY_DISABLED = '1'
        APPDATA = (Join-Path $profile 'Roaming')
        LOCALAPPDATA = (Join-Path $profile 'Local')
        USERPROFILE = $profile
        PYTHONDONTWRITEBYTECODE = '1'
        PYTHONPATH = ''
        QT_QPA_PLATFORM = 'offscreen'
    }
    $checkKeys = @'
import hashlib, sys
from pathlib import Path
from services.build_edition import EMERGENCY_TRUST_BUNDLE_SHA256
from services.offline_license_keys import PUBLIC_KEYS_FILENAME, parse_offline_license_public_keys

root, expected = map(Path, sys.argv[1:])
raw = (root / 'runtime-config' / PUBLIC_KEYS_FILENAME).read_bytes()
if raw != expected.read_bytes() or hashlib.sha256(raw).hexdigest() != EMERGENCY_TRUST_BUNDLE_SHA256:
    raise SystemExit('Installed issuer keys do not match the authorized trust anchor')
parse_offline_license_public_keys(raw)
'@
    Invoke-LabProcess -Label 'Installed issuer trust' -Executable $python -WorkingDirectory $program -Environment $environment -TimeoutSeconds 90 -Arguments @('-B', '-c', $checkKeys, $program, $issuerKeys)
    Invoke-LabProcess -Label 'Installed desktop startup' -Executable $python -WorkingDirectory $program -Environment $environment -TimeoutSeconds 180 -Arguments @(
        '-B', (Join-Path $source 'app.py'), '--smoke-test'
    )
    $evidenceFile = [IO.Path]::ChangeExtension($database, '.edition-smoke.json')
    $smoke = Get-Content -LiteralPath $evidenceFile -Raw | ConvertFrom-Json
    if (-not (Test-Path -LiteralPath $database -PathType Leaf) -or
        $smoke.edition -cne 'normal' -or $smoke.offline_checks -cne 'not-applicable') {
        throw 'Installed desktop did not initialize the isolated database and normal edition shell'
    }
} finally {
    try {
        if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
            Invoke-LabProcess -Label 'Unified uninstall' -Executable $uninstaller -WorkingDirectory $lab -TimeoutSeconds 600 -Arguments @(
                '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
            )
            # Inno may finish deleting its original uninstaller in a helper process.
            $deadline = [DateTime]::UtcNow.AddSeconds(60)
            while ((Test-Path -LiteralPath $uninstaller) -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 250
            }
            if ((Test-Path -LiteralPath $uninstaller) -or (Test-Path -LiteralPath $python) -or
                (Test-Path -LiteralPath (Join-Path $source 'app.py')) -or
                (Test-Path -LiteralPath (Join-Path $program 'runtime-config\public-verification-keys.json')) -or @(Get-ExistingInstallKeys).Count) {
                throw 'Uninstaller left installed program files or registration on the runner'
            }
            $uninstalled = $true
        }
    } finally {
        Remove-Item -LiteralPath $lab -Recurse -Force
    }
}
if (-not $uninstalled) { throw 'Uninstall was not verified' }
[ordered]@{
    source_commit = $env:GITHUB_SHA
    installer_sha256 = $installerHash
    installed_application = $true
    installed_issuer_trust_matches = $true
    installed_desktop_startup = $true
    isolated_database_created = $true
    uninstalled_application = $true
    production_go = $false
} | ConvertTo-Json | Set-Content -LiteralPath $ResultPath -Encoding utf8
