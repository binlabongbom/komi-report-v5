param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$WebRoot,
    [Parameter(Mandatory)][string]$NodeExe,
    [Parameter(Mandatory)][string]$BuildRoot,
    [Parameter(Mandatory)][string]$Output,
    [switch]$HostedQaStage,
    [string]$PrinterCertificates,
    [string]$IssuerPublicKeys = $env:KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_FILE,
    [string]$Compiler = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
)
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path "$PSScriptRoot\..\..\source").Path
& $Python -I "$PSScriptRoot\verify_runtime.py" $WebRoot $NodeExe
if ($LASTEXITCODE -ne 0) { throw 'Windows runtime dependency verification failed' }
$version = & $Python -I -c "import sys; sys.path.insert(0,sys.argv[1]); from komi_version import require_current_release; print(require_current_release())" $source
if ($LASTEXITCODE -ne 0) { throw 'Cannot determine the release version' }
if ($HostedQaStage) {
    if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
        $env:GITHUB_REPOSITORY -ne 'binlabongbom/komi-report-v5' -or
        $env:GITHUB_REF -ne 'refs/heads/codex/komi-v537-private-qa' -or
        $env:GITHUB_EVENT_NAME -ne 'workflow_dispatch' -or $IssuerPublicKeys -or $PrinterCertificates) {
        throw 'Only the hosted QA checkout can stage a disposable online payload'
    }
    foreach ($dir in @($BuildRoot,$Output)) {
        if (-not ([IO.Path]::GetFullPath($dir)).StartsWith(($env:RUNNER_TEMP + '\'), [StringComparison]::OrdinalIgnoreCase) -or (Test-Path -LiteralPath $dir)) {
            throw 'Fresh runner temp directories required'
        }
    }
} else {
    $cert = Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
        $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) -and
        $_.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256) -eq '0CED52361EDC4289243A3A466C28557E3A531BD92A9D85E5BB1339604D4443B6'
    } | Select-Object -First 1
    if (-not $cert) { throw 'Missing KOMI V5.3 signing key' }
}
if (-not (Test-Path -LiteralPath "$WebRoot\.next\standalone\.next\BUILD_ID")) { throw 'Missing Web build' }
New-Item -ItemType Directory -Force -Path $BuildRoot,$Output | Out-Null
$issuer = Join-Path $BuildRoot 'issuer'
$publicName = 'public-verification-keys.json'
$stageArguments = @('--output', $issuer)
if ($IssuerPublicKeys) {
    $stageArguments += @('--public-file', (Resolve-Path -LiteralPath $IssuerPublicKeys).Path)
}
$issuerDigest = & $Python -I -B "$PSScriptRoot\stage_issuer.py" @stageArguments
if ($LASTEXITCODE -ne 0 -or !$issuerDigest) { throw 'Invalid issuer verification bundle' }
$issuerOptions = @('--runtime-hook', "$issuer\komi_issuer_hook.py")
if ($IssuerPublicKeys) {
    $issuerOptions += @('--add-data', "$issuer\$($publicName):runtime-config")
} else {
    Write-Warning 'Online registration only. No public issuer verification keys were supplied.'
}
$printerOptions = @()
if ($PrinterCertificates) {
    $printerHook = Join-Path $BuildRoot 'komi_printer_trust.py'
    & $Python -I -B "$PSScriptRoot\stage_printer_trust.py" --certificates $PrinterCertificates --hook $printerHook
    if ($LASTEXITCODE -ne 0) { throw 'Invalid printer certificate bundle' }
    $printerOptions += @('--runtime-hook', $printerHook)
    Write-Warning 'Company-specific build with printer certificates. Keep this installer private.'
}
& $Python -m PyInstaller @issuerOptions @printerOptions --noconfirm --name 'KOMI Report V5.3' --onedir --windowed --noupx @(
    '--icon', "$source\Logo.ico",
    '--add-data', "$source/logo.png:.", '--add-data', "$source/Logo.ico:.",
    '--add-data', "$source/../docs/web-connection-ssl-setting-c554e.png:docs",
    '--add-data', "$source/tools/default_profiles.json:tools",
    '--add-data', "$source/services/upgrade_baseline_catalog.json:services",
    '--collect-submodules', 'pysnmp', '--collect-submodules', 'uvicorn',
    '--hidden-import', 'web_api', '--hidden-import', 'tools.check_parser',
    '--runtime-hook', "$source\runtime_hooks\no_bytecode.py",
    '--exclude-module', 'tkinter', '--exclude-module', 'pytest', '--exclude-module', 'PyQt6.QtWebEngineCore',
    '--specpath', $BuildRoot, '--distpath', "$BuildRoot\dist", '--workpath', "$BuildRoot\build",
    "$source\app.py"
)
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
$packagedKeys = Join-Path $BuildRoot "dist\KOMI Report V5.3\_internal\runtime-config\$publicName"
if ($IssuerPublicKeys) {
    if ((Get-FileHash -LiteralPath $packagedKeys -Algorithm SHA256).Hash -ne $issuerDigest) {
        throw 'Packaged issuer public keys do not match the embedded SHA-256'
    }
} elseif (Test-Path -LiteralPath $packagedKeys) {
    throw 'Unexpected verification bundle in online-only package'
}
if ($HostedQaStage) {
    # No Setup is produced before the program has been signed.
    $app = Join-Path $BuildRoot 'dist\KOMI Report V5.3\KOMI Report V5.3.exe'
    if (-not (Test-Path -LiteralPath $app -PathType Leaf)) { throw 'Missing frozen application' }
    $receipt = [ordered]@{
        version = $version
        source_commit = $env:GITHUB_SHA
        app_sha256 = (Get-FileHash -LiteralPath $app -Algorithm SHA256).Hash
        issuer_digest = $issuerDigest
        phase = 'unsigned-payload-only'
        production_go = $false
        release_decision = 'HOLD'
    }
    $receipt | ConvertTo-Json | Set-Content -Encoding ascii -LiteralPath (Join-Path $Output 'stage.json')
    return
}
function Set-KomiSignature([string]$File) {
    $signed = Set-AuthenticodeSignature -LiteralPath $File -Certificate $cert -HashAlgorithm SHA256
    if ($signed.SignerCertificate.Thumbprint -ne $cert.Thumbprint -or $signed.Status -notin @('Valid','NotTrusted')) { throw "Signing failed for $File" }
}
Set-KomiSignature "$BuildRoot\dist\KOMI Report V5.3\KOMI Report V5.3.exe"
& $Compiler "/DVersion=$version" "/DBuildRoot=$BuildRoot" "/DWebRoot=$WebRoot" "/DNodeExe=$NodeExe" "/DOutput=$Output" "$PSScriptRoot\KOMI_Report_V53.iss"
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
$file = Join-Path $Output ("KOMI_Report_V" + $version.Replace('.', '_') + "_Windows_x64_Unified_Installer.exe")
Set-KomiSignature $file
$rsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)
$stream = [IO.File]::OpenRead($file)
try {
    $bytes = $rsa.SignData($stream, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $line = 'KOMI-SHA256-RSA: ' + [Convert]::ToBase64String($bytes)
    Set-Content -LiteralPath "$file.release.txt" -Value $line -Encoding ascii
} finally {
    $stream.Dispose()
    $rsa.Dispose()
}
Get-FileHash -LiteralPath $file -Algorithm SHA256
