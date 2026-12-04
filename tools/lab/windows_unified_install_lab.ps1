# Installs and removes the actual candidate on a disposable GitHub-hosted runner.
# Only public release identity and pass/fail evidence may leave the runner.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$CandidateDirectory,
    [Parameter(Mandatory)][string]$PolicyPath,
    [Parameter(Mandatory)][string]$ResultPath,
    [string]$FixtureCodeFile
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
    $manifest.offline_activation -cne 'verified-emergency-permanent' -or
    $manifest.artifact -cne [IO.Path]::GetFileName($manifest.artifact) -or
    $manifest.artifact -notlike '*_Unified_Installer.exe') {
    throw 'Expected a unified HOLD candidate for the current checkout'
}
$installer = (Get-Item -LiteralPath (Join-Path $CandidateDirectory $manifest.artifact)).FullName
$installerHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
if ($installerHash -cne $manifest.artifact_sha256) { throw 'Installer digest mismatch' }
$policy = (Get-Item -LiteralPath $PolicyPath).FullName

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
$fixtureEvidence = $null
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
    # Packaging canonicalizes JSON. Compare validated policies using its installed loader.
    $checkPolicy = @'
import hashlib, hmac, json, sys
from pathlib import Path
from services.emergency_activation import load_policy, policy_path, validate_policy

def digest(policy):
    return hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(',', ':')).encode()).digest()

expected_path = Path(sys.argv[1]) / 'runtime-config' / 'emergency-policy.json'
expected_policy = validate_policy(json.loads(Path(sys.argv[2]).read_bytes()))
if policy_path().resolve() != expected_path.resolve() or not hmac.compare_digest(digest(load_policy()), digest(expected_policy)):
    raise SystemExit('Installed Emergency verifier does not match the approved build input')
'@
    Invoke-LabProcess -Label 'Installed policy check' -Executable $python -WorkingDirectory $program -Environment $environment -TimeoutSeconds 90 -Arguments @('-B', '-c', $checkPolicy, $program, $policy)
    Invoke-LabProcess -Label 'Installed desktop startup' -Executable $python -WorkingDirectory $program -Environment $environment -TimeoutSeconds 180 -Arguments @(
        '-B', (Join-Path $source 'app.py'), '--smoke-test'
    )
    $evidenceFile = [IO.Path]::ChangeExtension($database, '.edition-smoke.json')
    $smoke = Get-Content -LiteralPath $evidenceFile -Raw | ConvertFrom-Json
    if (-not (Test-Path -LiteralPath $database -PathType Leaf) -or
        $smoke.edition -cne 'normal' -or $smoke.offline_checks -cne 'not-applicable') {
        throw 'Installed desktop did not initialize the isolated database and normal edition shell'
    }
    if ($FixtureCodeFile) {
        $flow = Join-Path $PSScriptRoot 'windows_installed_emergency_flow.py'
        $fixtureEvidencePath = Join-Path $lab 'fixture-evidence.json'
        Invoke-LabProcess -Label 'Synthetic installed registration and Emergency flow' -Executable $python -WorkingDirectory $program -Environment $environment -TimeoutSeconds 360 -Arguments @(
            '-I', '-B', $flow, '--app-root', $program, '--work-dir', (Join-Path $lab 'fixture-work'),
            '--fixture-code-file', $FixtureCodeFile, '--evidence', $fixtureEvidencePath
        )
        $checks = Get-Content -LiteralPath $fixtureEvidencePath -Raw | ConvertFrom-Json -AsHashtable
        $fixtureEvidence = [ordered]@{}
        foreach ($name in @('online_registered', 'failure_offered_emergency', 'wrong_code_rejected',
                'masked_input_cleared', 'emergency_accepted', 'restart_offline',
                'no_host_after_activation', 'vault_cleaned')) {
            if ($checks[$name] -isnot [bool] -or -not $checks[$name]) { throw "Synthetic flow failed check $name" }
            $fixtureEvidence[$name] = $true
        }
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
                (Test-Path -LiteralPath (Join-Path $program 'runtime-config\emergency-policy.json')) -or @(Get-ExistingInstallKeys).Count) {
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
    installed_policy_matches = $true
    installed_desktop_startup = $true
    isolated_database_created = $true
    synthetic_installed_flow = $fixtureEvidence
    uninstalled_application = $true
    production_go = $false
} | ConvertTo-Json | Set-Content -LiteralPath $ResultPath -Encoding utf8
