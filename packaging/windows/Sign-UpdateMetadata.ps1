# Offline only. Use the approved build account. No publication or trust changes.
[CmdletBinding(DefaultParameterSetName='Release')]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z][a-z0-9-]{0,39}$')][string]$Group,
    [Parameter(Mandatory)][ValidatePattern('^[a-z][a-z0-9-]{0,39}$')][string]$Channel,

    [Parameter(Mandatory)][string]$OutputFile,
    [Parameter(Mandatory,ParameterSetName='Enrollment')][string]$MachineDigest,
    [Parameter(Mandatory,ParameterSetName='Release')][string]$BuildFolder,
    [Parameter(Mandatory,ParameterSetName='Release')][string]$ReviewedCommit
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Origin = 'https://github.com/binlabongbom/komi-report-v5'
if ($Channel -cnotmatch '\A[a-z][a-z0-9-]{0,39}\z' -or $Group -cnotmatch '\A[a-z][a-z0-9-]{0,39}\z') { throw 'Invalid rollout' }
$pin = '0ced52361edc4289243a3a466c28557e3a531bd92a9d85e5bb1339604d4443b6'
$sha = [Security.Cryptography.HashAlgorithmName]::SHA256
$padding = [Security.Cryptography.RSASignaturePadding]::Pkcs1
$cert = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
    $_.HasPrivateKey -and $_.NotBefore -le (Get-Date) -and $_.NotAfter -gt (Get-Date) -and
    $_.GetCertHashString($sha) -eq $pin
})
if ($cert.Count -ne 1) { throw 'Expected exactly one approved QA signer' }
$cert = $cert[0]
$doc = [ordered]@{channel=$Channel; publisher=$pin; group=$Group}
$pub = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
try {
    if ($PSCmdlet.ParameterSetName -eq 'Enrollment') {
        if ($MachineDigest -cnotmatch '\A[0-9a-f]{64}\z') { throw 'Invalid machine binding' }
        $doc.kind='enrollment'
        $doc.origin=$Origin
        $doc.machine=$MachineDigest
    } else {
        $m = Get-Content -LiteralPath (Join-Path $BuildFolder 'WINDOWS_MANIFEST.json') -Raw | ConvertFrom-Json
        if ($ReviewedCommit -cnotmatch '\A[0-9a-f]{40}\z' -or $m.source_commit -cne $ReviewedCommit -or
            $m.version -cnotmatch '\A5\.3\.[1-9][0-9]{0,3}\z' -or $m.publisher -cne $pin -or
            $m.production_go -isnot [bool] -or $m.production_go -or $m.release_decision -cne 'HOLD' -or
            $m.tag -cne "v$($m.version)-qa.cbc0b67") { throw 'Unreviewed QA build' }
        $name = 'KOMI_Report_V' + $m.version.Replace('.','_') + '_Windows_x64_Unified_Installer.exe'
        $setup = Join-Path $BuildFolder "staging\$name"
        $app = Join-Path $BuildFolder 'build\dist\KOMI Report V5.3\KOMI Report V5.3.exe'
        $locks = @()
        try {
            foreach ($file in @($setup,$app)) {
                $locks += [IO.File]::OpenRead($file)
                $s = Get-AuthenticodeSignature -LiteralPath $file
                if ($file -eq $setup) {
                    $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($file)
                    $version = '{0}.{1}.{2}' -f $info.ProductMajorPart,$info.ProductMinorPart,$info.ProductBuildPart
                    if ($version -cne $m.version -or $info.ProductName.Trim() -cne 'KOMI Report V5.3') {
                        throw 'Installer product identity mismatch'
                    }
                }
                if ($s.Status -ne 'Valid' -or $s.SignerCertificate.GetCertHashString($sha) -ne $pin) {
                    throw 'Invalid Authenticode or product identity'
                }
            }
            $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
            $line = (Get-Content -LiteralPath "$setup.release.txt" -Raw).Trim()
            if ($hash -cne $m.artifact_sha256 -or $name -cne $m.artifact -or $locks[0].Length -ne $m.bytes -or
                (Get-FileHash -LiteralPath $app -Algorithm SHA256).Hash -ne $m.app_sha256 -or
                $line -cnotmatch '\AKOMI-SHA256-RSA: ([A-Za-z0-9+/]{512})\z') { throw 'Package mismatch' }
            $signature = $Matches[1]
            if (-not $pub.VerifyData($locks[0],[Convert]::FromBase64String($signature),$sha,$padding)) {
                throw 'Invalid installer signature'
            }
            $doc.kind='release'
            $doc.version=$version
            $doc.commit=$ReviewedCommit
            $doc.name=$name
            $doc.url="$Origin/releases/download/v$version-$Channel.$Group/$name"
            $doc.size=$locks[0].Length
            $doc.sha256=$hash
            $doc.signature=$signature
            $doc.policy='authenticode-valid-and-pinned-v1'
            $doc.issued=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
            $doc.expires=$doc.issued+604800
        } finally { foreach ($lock in $locks) { $lock.Dispose() } }
    }
    $data=[Text.Encoding]::UTF8.GetBytes(($doc | ConvertTo-Json -Compress))
    $rsa=[Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)
    try { $sig=$rsa.SignData($data,$sha,$padding) } finally { $rsa.Dispose() }
    if (-not $pub.VerifyData($data,$sig,$sha,$padding)) { throw 'Metadata signature failed' }
    $packet=@{cert=[Convert]::ToBase64String($cert.RawData); payload=[Convert]::ToBase64String($data)
              signature=[Convert]::ToBase64String($sig)} | ConvertTo-Json -Compress
    $out=[IO.File]::Open($OutputFile,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try { $bytes=[Text.Encoding]::UTF8.GetBytes($packet); $out.Write($bytes,0,$bytes.Length) }
    finally { $out.Dispose() }
} finally { $pub.Dispose() }
