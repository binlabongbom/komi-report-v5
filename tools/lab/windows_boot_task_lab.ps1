param(
    [Parameter(Mandatory = $true)][string]$Python,
    [Parameter(Mandatory = $true)][string]$SourceRoot,
    [Parameter(Mandatory = $true)][string]$ResultPath
)

# Only a disposable GitHub-hosted Windows runner may create this lab account/task.
# This script never installs a service, reboots, touches a printer, or uses a
# real account password. The generated password stays in process memory only.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or
    $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'Boot-task lab requires a disposable GitHub-hosted Windows runner.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Boot-trigger lab registration requires runner administrator authority.'
}

$nonce = [guid]::NewGuid().ToString('N')
$userName = 'komilab' + $nonce.Substring(0, 8)
$taskName = 'KOMI-Boot-Lab-' + $nonce
$labRoot = Join-Path $env:ProgramData ('KOMI-Boot-Lab-' + $nonce)
$accountCreated = $false
$taskCreated = $false
$batchRightGranted = $false
$stage = 'initialization'
$result = [ordered]@{
    status = 'blocked'
    source_commit = $env:GITHUB_SHA
    hosted_disposable_runner = $true
    actual_windows_sid = $false
    actual_credential_manager = $false
    password_batch_logon = $false
    generated_boot_xml_registered = $false
    native_cli_preflight_passed = $false
    permanent_emergency_receipt_verified = $false
    machine_local_emergency_credentials = $false
    interactive_signin_performed = $false
    machine_rebooted = $false
    printer_contacted = $false
    service_installed = $false
    task_removed = $false
    lab_account_removed = $false
}

# Grant the freshly-created standard account exactly the batch-logon right.
# Registration APIs do not reliably assign this policy right automatically.
Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;
public static class KomiLabBatchRight {
    [StructLayout(LayoutKind.Sequential)] struct Attributes {
        public uint Length; public IntPtr Root, Name; public uint Flags;
        public IntPtr Descriptor, Quality;
    }
    [StructLayout(LayoutKind.Sequential)] struct UnicodeText {
        public ushort Length, MaximumLength; public IntPtr Buffer;
    }
    [DllImport("advapi32.dll")] static extern uint LsaOpenPolicy(IntPtr system, ref Attributes attrs, uint access, out IntPtr policy);
    [DllImport("advapi32.dll")] static extern uint LsaAddAccountRights(IntPtr policy, IntPtr sid, UnicodeText[] rights, uint count);
    [DllImport("advapi32.dll")] static extern uint LsaRemoveAccountRights(IntPtr policy, IntPtr sid, [MarshalAs(UnmanagedType.U1)] bool all, IntPtr rights, uint count);
    [DllImport("advapi32.dll")] static extern uint LsaNtStatusToWinError(uint status);
    [DllImport("advapi32.dll")] static extern uint LsaClose(IntPtr policy);
    public static void Set(string sidText, bool grant) {
        var sid = new SecurityIdentifier(sidText);
        var bytes = new byte[sid.BinaryLength]; sid.GetBinaryForm(bytes, 0);
        var memory = Marshal.AllocHGlobal(bytes.Length);
        var text = Marshal.StringToHGlobalUni("SeBatchLogonRight");
        IntPtr policy = IntPtr.Zero;
        try {
            Marshal.Copy(bytes, 0, memory, bytes.Length);
            var attrs = new Attributes(); attrs.Length = (uint)Marshal.SizeOf<Attributes>();
            uint status = LsaOpenPolicy(IntPtr.Zero, ref attrs, 0x810, out policy);
            if (status != 0) throw new Win32Exception((int)LsaNtStatusToWinError(status));
            if (grant) {
                var right = new UnicodeText { Length = 34, MaximumLength = 36, Buffer = text };
                status = LsaAddAccountRights(policy, memory, new [] { right }, 1);
            } else {
                status = LsaRemoveAccountRights(policy, memory, true, IntPtr.Zero, 0);
            }
            if (status != 0) throw new Win32Exception((int)LsaNtStatusToWinError(status));
        } finally {
            if (policy != IntPtr.Zero) LsaClose(policy);
            Marshal.FreeHGlobal(text); Marshal.FreeHGlobal(memory);
        }
    }
}
'@

function Invoke-LabTask {
    $previous = (Get-ScheduledTaskInfo -TaskName $taskName).LastRunTime
    # LastRunTime can have second resolution across rapid re-registration.
    Start-Sleep -Milliseconds 1100
    Start-ScheduledTask -TaskName $taskName
    $deadline = [datetime]::UtcNow.AddSeconds(60)
    do {
        Start-Sleep -Milliseconds 250
        $task = Get-ScheduledTask -TaskName $taskName
        $info = Get-ScheduledTaskInfo -TaskName $taskName
        if ($task.State -eq 'Ready' -and $info.LastTaskResult -notin @(0, 267009, 267011)) {
            $script:result.last_task_result = [long]$info.LastTaskResult
            throw 'Synthetic task launch or action failed.'
        }
        if ($info.LastRunTime -gt $previous -and $task.State -eq 'Ready') {
            if ($info.LastTaskResult -ne 0) {
                $script:result.last_task_result = [long]$info.LastTaskResult
                throw 'Synthetic task action failed.'
            }
            return
        }
    } while ([datetime]::UtcNow -lt $deadline)
    $script:result.last_task_result = [long]$info.LastTaskResult
    $script:result.last_task_state = [string]$task.State
    $script:result.last_run_time_advanced = $info.LastRunTime -gt $previous
    throw 'Synthetic task action did not complete within its bound.'
}

try {
    $stage = 'create_isolated_account'
    $password = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36)) + 'aA1!'
    $securePassword = ConvertTo-SecureString $password -AsPlainText -Force
    $user = New-LocalUser -Name $userName -Password $securePassword -AccountNeverExpires
    $accountCreated = $true
    Add-LocalGroupMember -SID ([Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')) -Member $user
    [KomiLabBatchRight]::Set([string]$user.SID, $true)
    $batchRightGranted = $true
    $account = $env:COMPUTERNAME + '\' + $userName
    New-Item -ItemType Directory -Path $labRoot | Out-Null
    $acl = Get-Acl -LiteralPath $labRoot
    $acl.SetAccessRuleProtection($true, $false)
    $inheritance = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    $propagation = [Security.AccessControl.PropagationFlags]::None
    foreach ($entry in @(
        @($identity.User, [Security.AccessControl.FileSystemRights]::FullControl),
        @([Security.Principal.SecurityIdentifier]::new('S-1-5-18'), [Security.AccessControl.FileSystemRights]::FullControl),
        @($user.SID, [Security.AccessControl.FileSystemRights]::Modify)
    )) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            $entry[0], $entry[1], $inheritance, $propagation, [Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $labRoot -AclObject $acl
    Copy-Item -LiteralPath $SourceRoot -Destination (Join-Path $labRoot 'source') -Recurse
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'emergency_grant_fixture.py') -Destination $labRoot
    $fixture = Join-Path $labRoot 'fixture.py'
    @'
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
from uuid import uuid4

root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'source'))
os.environ['KOMI_DB_PATH'] = str(root / 'synthetic.sqlite3')
os.environ['KOMI_APP_HOME'] = str(root / 'runtime')
os.environ['KOMI_DISCOVERY_DISABLED'] = '1'
from database import init_db
from runtime_config import save_runtime_database_path
from services.device_config import DeviceConfig, DeviceConfigRepository
from services import windows_boot_collector as boot
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from emergency_grant_fixture import public_bundle, signed_grant
from services import build_edition
from services.emergency_activation import device_key_reference, grant_reference, pending_request_reference
from services.installation_identity import installation_private_key_reference
from services.offline_license_keys import PUBLIC_KEYS_FILENAME
from services.registration_vault import platform_registration_secret_store
from services.v5_2_runtime import V52RuntimeCoordinator
from services.v5_2_runtime_state import V52RuntimeStateRepository
from PyQt6.QtCore import QCoreApplication
app = QCoreApplication([])

if sys.argv[2] == 'prepare':
    init_db()
    save_runtime_database_path(root / 'synthetic.sqlite3')
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, 'Synthetic Lab', '192.0.2.10', password=secrets.token_urlsafe(24))])
    identity = str(uuid4())
    V52RuntimeStateRepository().configure('online', 'Synthetic Lab', identity, '2026-12-04T00:00:00Z', '', '',
        registration_devices=[dict(serial_number="LAB-FIXTURE", model="Synthetic printer", selected=True, device_slot=1)])
    runtime = V52RuntimeCoordinator(None)
    signer = Ed25519PrivateKey.generate()
    bundle = public_bundle(signer)
    registry = root / 'runtime-config' / PUBLIC_KEYS_FILENAME
    registry.parent.mkdir()
    registry.write_bytes(bundle)
    # This lab only changes a disposable copy. The next batch logon must load
    # the pinned issuer using the same installed-code path as the first one.
    marker = 'EMERGENCY_TRUST_BUNDLE_SHA256 = ""'
    origin = Path(build_edition.__file__)
    text = origin.read_text(encoding="utf-8")
    if text.count(marker) != 1:
        raise RuntimeError("unexpected fixture trust profile")
    pin = hashlib.sha256(bundle).hexdigest()
    origin.write_text(text.replace(marker, f'EMERGENCY_TRUST_BUNDLE_SHA256 = "{pin}"'), encoding="utf-8")
    build_edition.EMERGENCY_TRUST_BUNDLE_SHA256 = pin
    request = runtime.create_emergency_request(root / 'device.komirequest')
    grant = root / 'device.komilicense'
    grant.write_text(json.dumps(signed_grant(json.loads(request.read_text(encoding="utf-8")), signer)), encoding="utf-8")
    runtime.activate_emergency(grant)
    from keyring.backends.Windows import WinVaultKeyring, win32cred
    backend = WinVaultKeyring()
    for ref in (device_key_reference(identity), pending_request_reference(identity), grant_reference(identity)):
        credential = backend._resolve_credential("KOMI Report V5 Device Authorizations", ref)
        assert credential and credential["UserName"] == ref
        assert credential["Persist"] == win32cred.CRED_PERSIST_LOCAL_MACHINE
    runtime.stop(wait=True)
    raise SystemExit(boot.main(['--export-task', str(root / 'collector.boot-task.xml'),
                               '--database', str(root / 'synthetic.sqlite3')]))
if sys.argv[2] == 'verify':
    runtime = V52RuntimeCoordinator(None, defer_configuration=True)
    try:
        runtime.start()
        assert runtime.usage_eligibility() == (True, 'emergency_offline')
        assert runtime.snapshot()['emergency_active'] is True
        assert not runtime.timer.isActive()
    finally:
        runtime.stop(wait=True)
    raise SystemExit(0)
if sys.argv[2] == 'cleanup':
    DeviceConfigRepository().delete_credential('192.0.2.10')
    vault = platform_registration_secret_store()
    state = V52RuntimeStateRepository().internal()
    ident = state["installation_id"]
    for ref in (grant_reference(ident), device_key_reference(ident), pending_request_reference(ident), installation_private_key_reference(ident)):
        vault.delete(ref)
    raise SystemExit(0)
raise SystemExit(2)
'@ | Set-Content -LiteralPath $fixture -Encoding utf8

    $stage = 'prepare_account_vault_in_batch_logon'
    $prepare = New-ScheduledTaskAction -Execute $Python -Argument ('"' + $fixture + '" "' + $labRoot + '" prepare') -WorkingDirectory $labRoot
    $trigger = New-ScheduledTaskTrigger -Once -At ([datetime]::Now.AddHours(1))
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $taskName -Action $prepare -Trigger $trigger -Settings $settings -User $account -Password $password -RunLevel Limited | Out-Null
    $taskCreated = $true
    Invoke-LabTask
    $result.actual_windows_sid = $true
    $result.actual_credential_manager = $true
    $result.machine_local_emergency_credentials = $true
    $result.password_batch_logon = $true

    $stage = 'import_generated_boot_definition'
    [xml]$definition = Get-Content -LiteralPath (Join-Path $labRoot 'collector.boot-task.xml') -Raw
    $namespace = [Xml.XmlNamespaceManager]::new($definition.NameTable)
    $namespace.AddNamespace('t', 'http://schemas.microsoft.com/windows/2004/02/mit/task')
    $logon = $definition.SelectSingleNode('//t:Principal/t:LogonType', $namespace)
    $owner = $definition.SelectSingleNode('//t:Principal/t:UserId', $namespace)
    $bootTrigger = $definition.SelectSingleNode('//t:BootTrigger', $namespace)
    if ($logon.InnerText -ne 'Password' -or $owner.InnerText -ne [string]$user.SID -or -not $bootTrigger) {
        throw 'Generated task does not bind the expected boot trigger/account.'
    }
    # Register the generated BootTrigger/Password XML. Replace ONLY the action
    # mode with read-only --check: no reboot or printer connection in this lab.
    $arguments = $definition.SelectSingleNode('//t:Exec/t:Arguments', $namespace)
    if ($arguments.InnerText -notmatch '\s--run\s') { throw 'Expected run action missing.' }
    $arguments.InnerText = $arguments.InnerText -replace '\s--run\s', ' --check '
    Register-ScheduledTask -TaskName $taskName -Xml $definition.OuterXml -User $account -Password $password -Force | Out-Null
    $result.generated_boot_xml_registered = $true

    $stage = 'native_cli_vault_check_in_new_batch_logon'
    Invoke-LabTask
    $result.native_cli_preflight_passed = $true

    $stage = 'verify_permanent_emergency_receipt_after_new_logon'
    $verify = New-ScheduledTaskAction -Execute $Python -Argument ('"' + $fixture + '" "' + $labRoot + '" verify') -WorkingDirectory $labRoot
    Register-ScheduledTask -TaskName $taskName -Action $verify -Trigger $trigger -Settings $settings -User $account -Password $password -RunLevel Limited -Force | Out-Null
    Invoke-LabTask
    $result.permanent_emergency_receipt_verified = $true

    $stage = 'delete_synthetic_vault_credential'
    $cleanup = New-ScheduledTaskAction -Execute $Python -Argument ('"' + $fixture + '" "' + $labRoot + '" cleanup') -WorkingDirectory $labRoot
    Register-ScheduledTask -TaskName $taskName -Action $cleanup -Trigger $trigger -Settings $settings -User $account -Password $password -RunLevel Limited -Force | Out-Null
    Invoke-LabTask
    $result.status = 'passed'
} catch {
    # Do not emit exception text, generated account identity or credentials.
    $result.failed_stage = $stage
    $result.error_type = $_.Exception.GetType().FullName
    $result.error_hresult = $_.Exception.HResult
} finally {
    if ($taskCreated) {
        try {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
            $result.task_removed = $true
        } catch { $result.status = 'blocked' }
    }
    if ($accountCreated) {
        if ($batchRightGranted) {
            try { [KomiLabBatchRight]::Set([string]$user.SID, $false) } catch { $result.status = 'blocked' }
        }
        try {
            Remove-LocalUser -SID $user.SID
            $result.lab_account_removed = $true
        } catch { $result.status = 'blocked' }
    }
    if (Test-Path -LiteralPath $labRoot) {
        try { Remove-Item -LiteralPath $labRoot -Recurse -Force } catch { $result.status = 'blocked' }
    }
    $password = $null
    $securePassword = $null
    $destination = [IO.Path]::GetFullPath($ResultPath)
    New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($destination)) -Force | Out-Null
    $result | ConvertTo-Json | Set-Content -LiteralPath $destination -Encoding utf8
}
if ($result.status -ne 'passed') { throw 'Disposable boot-task lab failed; see static result evidence.' }
