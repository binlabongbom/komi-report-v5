# Only ask the installed background agent to drain. The foreground user exits via the UI.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$InstallDir)
$ErrorActionPreference = 'Stop'
try {
    $base = [IO.Path]::GetFullPath($InstallDir)
    $runtimes = @((Join-Path $base 'runtime\python.exe'), (Join-Path $base 'runtime\pythonw.exe'))
    $active = @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
        Where-Object { $_.ExecutablePath -in $runtimes })
    if (!$active.Count) { exit 0 }
    $agent = Join-Path $base 'source\services\background_agent.py'
    if ($active.Count -ne 1 -or !$active[0].CommandLine -or
        $active[0].CommandLine.IndexOf($agent, [StringComparison]::OrdinalIgnoreCase) -lt 0) { exit 1 }
    $home52 = Join-Path $env:USERPROFILE 'KOMI Report V5'
    $config = if ($env:KOMI_RUNTIME_CONFIG) { $env:KOMI_RUNTIME_CONFIG } else { Join-Path $home52 'runtime.toml' }
    $database = $env:KOMI_DB_PATH
    if (!$database -and (Test-Path -LiteralPath $config -PathType Leaf)) {
        # First-run Setup writes the TOML path as a JSON-quoted string.
        $content = [IO.File]::ReadAllText($config)
        if ($content -match '(?m)^\s*db_path\s*=\s*(".*")\s*$') {
            $database = ConvertFrom-Json -InputObject $Matches[1]
        } elseif ($content -match '(?m)^\s*(app_home|db_path)\s*=') { exit 1 }
    }
    if (!$database) {
        if ($env:KOMI_APP_HOME) { $home52 = $env:KOMI_APP_HOME }
        $database = Join-Path $home52 'KOMI_Report_V5.db'
    }
    if ($database -notmatch '^[A-Za-z]:\\') { exit 1 }
    $database = (Get-Item -LiteralPath $database).FullName
    if (Test-Path -LiteralPath ([IO.Path]::ChangeExtension($database, 'instance.lock'))) { exit 1 }
    $lock = [IO.Path]::ChangeExtension($database, 'background-agent.lock')
    if ((Get-Content -LiteralPath $lock -TotalCount 1) -ne [string]$active[0].ProcessId) { exit 1 }
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $digest = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($database)) }
    finally { $hash.Dispose() }
    $key = [BitConverter]::ToString($digest).Replace('-','').Substring(0,20).ToLowerInvariant()
    $pipe = [IO.Pipes.NamedPipeClientStream]::new('.', "komi-report-v5-agent-$key", [IO.Pipes.PipeDirection]::InOut)
    try {
        $pipe.Connect(1200)
        $pipe.Write([Text.Encoding]::ASCII.GetBytes('stop'),0,4)
        $pipe.Flush()
    } finally { $pipe.Dispose() }
    $process = Get-Process -Id $active[0].ProcessId -ErrorAction SilentlyContinue
    if ($process -and !$process.WaitForExit(20000)) { exit 1 }
    exit 0
} catch { exit 1 }
