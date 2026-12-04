<# Read metadata only. Never start/register tasks/services or open a KOMI DB/vault.
   Private task/service/file names are parameters, never exported or printed.
   A capture, including a complete one, is not product acceptance. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$TaskName,
    [string]$TaskPath = '\',
    [string]$ServiceName,
    [Parameter(Mandatory=$true)][string]$ExecutablePath,
    [Parameter(Mandatory=$true)][string]$LogPath,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Get-LocalPlainFile([string]$Value, [long]$Limit) {
    if ($Value -notmatch '^[A-Za-z]:[\\/]') { throw 'local_file_required' }
    $item = Get-Item -LiteralPath $Value -ErrorAction Stop
    if ($item.PSIsContainer -or $item.Length -gt $Limit) { throw 'bounded_file_required' }
    if ([IO.DriveInfo]::new($item.PSDrive.Root).DriveType.ToString() -ne 'Fixed') { throw 'fixed_drive_required' }
    $current = $item
    while ($null -ne $current) {
        if ($current.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'plain_file_required' }
        if ($current -is [IO.DirectoryInfo]) { $current = $current.Parent } else { $current = $current.Directory }
    }
    return $item
}
function Get-ReadonlySha256([string]$Value) {
    # Windows PowerShell launched by another host may not discover Get-FileHash.
    # Use the existing framework directly; no module/policy configuration change.
    $stream = [IO.File]::Open($Value, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    $algorithm = $null
    try {
        $algorithm = [Security.Cryptography.SHA256]::Create()
        return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        if ($null -ne $algorithm) { $algorithm.Dispose() }
        $stream.Dispose()
    }
}
$result = [ordered]@{
    format = 1
    captured_at = [DateTimeOffset]::UtcNow.ToString('o')
    probe = 'native_windows_metadata_only'
    accepted = $false
    capture_status = 'incomplete'
    boot_at = $null
    task = $null
    service = @{ status = 'not_requested' }
    executable = $null
    log = $null
    issues = @()
}
try {
    if ($env:OS -ne 'Windows_NT') { throw 'unsupported' }
    if ($TaskName -match '[*?\[\]]' -or $ServiceName -match '[*?\[\]]') { throw 'wildcard' }
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $result.boot_at = ([DateTimeOffset]$os.LastBootUpTime).ToUniversalTime().ToString('o')
    } catch { $result.issues += 'boot_time_unavailable' }
    try {
        $task = Get-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -ErrorAction Stop
        if (@($task).Count -ne 1) { throw 'ambiguous' }
        $info = Get-ScheduledTaskInfo -InputObject $task -ErrorAction Stop
        $bootTriggers = @($task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskBootTrigger' -and $_.Enabled })
        $entry = @($task.Actions | Where-Object {
            $_.Arguments -match 'windows_boot_collector\.py' -and $_.Arguments -match '--run' -and
            $_.Arguments -match '--database' -and $_.Arguments -match '--owner-sid'
        })
        $last = $null
        if ($info.LastRunTime.Year -gt 2000) { $last = ([DateTimeOffset]$info.LastRunTime).ToUniversalTime().ToString('o') }
        $result.task = @{
            enabled = [bool]$task.Settings.Enabled
            boot_trigger_enabled = ($bootTriggers.Count -ge 1)
            password_logon = ($task.Principal.LogonType.ToString() -eq 'Password')
            least_privilege = ($task.Principal.RunLevel.ToString() -eq 'Limited')
            expected_entrypoint_flags = ($entry.Count -eq 1 -and @($task.Actions).Count -eq 1)
            last_run_at = $last
            last_result_code = [long]$info.LastTaskResult
            currently_running = ($task.State.ToString() -eq 'Running')
            same_account_and_database = 'requires_private_operator_verification'
        }
        foreach ($field in @('enabled','boot_trigger_enabled','password_logon','least_privilege','expected_entrypoint_flags')) {
            if (-not $result.task[$field]) { $result.issues += ('task_' + $field + '_unverified') }
        }
        if ($null -eq $last) { $result.issues += 'task_has_no_recorded_run' }
    } catch { $result.issues += 'task_unavailable' }
    if ($ServiceName) {
        try {
            $service = Get-Service -Name $ServiceName -ErrorAction Stop
            if (@($service).Count -ne 1) { throw 'ambiguous' }
            $result.service = @{ status = 'captured'; running = ($service.Status.ToString() -eq 'Running'); starts_automatically = ($service.StartType.ToString() -eq 'Automatic') }
        } catch { $result.service = @{status = 'unavailable'}; $result.issues += 'service_unavailable' }
    }
    try {
        $exe = Get-LocalPlainFile $ExecutablePath 1073741824
        $version = $exe.VersionInfo.FileVersion
        if ($version -notmatch '^\d+\.\d+\.\d+(?:\.\d+)?$') { throw 'version_missing' }
        $hash = Get-ReadonlySha256 $ExecutablePath
        $after = Get-Item -LiteralPath $ExecutablePath -ErrorAction Stop
        if ($exe.Length -ne $after.Length -or $exe.LastWriteTimeUtc -ne $after.LastWriteTimeUtc) { throw 'changed' }
        $result.executable = @{ file_version = $version; sha256 = $hash; bytes = $exe.Length; last_write_at = $exe.LastWriteTimeUtc.ToString('o') }
    } catch {
        $result.issues += 'executable_metadata_unavailable'
        $result.issues += ('executable_capture_line_' + [int]$_.InvocationInfo.ScriptLineNumber)
        $result.issues += ('executable_failure_type_' + $_.Exception.GetType().Name)
        if ($_.Exception.Message -in @('local_file_required','bounded_file_required','fixed_drive_required','plain_file_required','version_missing','changed')) {
            $result.issues += ('executable_' + $_.Exception.Message)
        }
    }
    try {
        $log = Get-LocalPlainFile $LogPath 10485760
        $hash = Get-ReadonlySha256 $LogPath
        $after = Get-Item -LiteralPath $LogPath -ErrorAction Stop
        if ($log.Length -ne $after.Length -or $log.LastWriteTimeUtc -ne $after.LastWriteTimeUtc) { throw 'changed' }
        $result.log = @{ sha256 = $hash; bytes = $log.Length; last_write_at = $log.LastWriteTimeUtc.ToString('o'); content_exported = $false }
    } catch {
        $result.issues += 'stable_bounded_log_unavailable'
        $result.issues += ('log_capture_line_' + [int]$_.InvocationInfo.ScriptLineNumber)
        $result.issues += ('log_failure_type_' + $_.Exception.GetType().Name)
        if ($_.Exception.Message -in @('local_file_required','bounded_file_required','fixed_drive_required','plain_file_required','changed')) {
            $result.issues += ('log_' + $_.Exception.Message)
        }
    }
    if ($result.issues.Count -eq 0) { $result.capture_status = 'complete' }
} catch { $result.issues += 'probe_unavailable' }
try {
    $json = $result | ConvertTo-Json -Depth 8
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes($json + [Environment]::NewLine)
    $stream = [IO.File]::Open($OutputPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
} catch {
    [Console]::Error.WriteLine('{"capture_status":"blocked","accepted":false,"code":"new_output_required"}')
    exit 2
}
[Console]::Out.WriteLine(('{{"capture_status":"{0}","accepted":false}}' -f $result.capture_status))
if ($result.capture_status -ne 'complete') { exit 2 }
exit 0
