"""Offline, redacted comparison of exported task metadata; NEVER admission.

No task/service/process/DB/config/vault is queried or changed. Expectations are
private operator assertions, not trusted runtime policy or installed provenance.
"""
import argparse
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import sys
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'source'))
from services.import_preview import PreviewBlocked, ordinary, read_file

NS = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
SID = re.compile(r'S-1-5-21-(?:\d+-){3}\d+')
REQUIRED = {'format', 'owner_sid', 'executable', 'entry_script', 'working_directory', 'database'}
UNPROVEN = ['installed_revision_and_provenance', 'batch_logon_vault_access',
            'running_process_principal', 'registered_task_path_and_name',
            'independently_observed_batch_database', 'boot_before_interactive_signin', 'collector_cutover_authority']
LIMIT = 131072


def _path(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096:
        raise ValueError('windows_path_required')
    path = PureWindowsPath(value)
    if (not re.fullmatch(r'[A-Za-z]:', path.drive) or not path.is_absolute()
            or any(p in {'.', '..'} or p.endswith(('.', ' ')) or re.search(r'[<>:"|?*\x00-\x1f]', p)
                   for p in path.parts[1:])):
        raise ValueError('canonical_fixed_windows_path_required')
    return str(path)


def _same(left, right):
    try:
        return ntpath.normcase(_path(left)) == ntpath.normcase(_path(right))
    except ValueError:
        return False


def _quote(value):
    # Reuse Python's Windows argv encoding, as the production task exporter does.
    from subprocess import list2cmdline
    return list2cmdline(value)


def inspect_task(raw, expected):
    if (not isinstance(expected, dict) or not REQUIRED <= set(expected)
            or set(expected) - REQUIRED - {'batch_resolved_database'}
            or type(expected['format']) is not int or expected['format'] != 1
            or not isinstance(expected['owner_sid'], str) or not SID.fullmatch(expected['owner_sid'])):
        raise ValueError('invalid_private_expectations')
    expected = dict(expected)
    for key in REQUIRED - {'format', 'owner_sid'}:
        expected[key] = _path(expected[key])
    if expected.get('batch_resolved_database') is not None:
        expected['batch_resolved_database'] = _path(expected['batch_resolved_database'])
    entry = PureWindowsPath(expected['working_directory']) / 'services' / 'windows_boot_collector.py'
    if not _same(expected['entry_script'], str(entry)):
        raise ValueError('expected_entry_layout_inconsistent')
    if not isinstance(raw, bytes) or not 0 < len(raw) <= LIMIT:
        raise ValueError('bounded_task_xml_required')
    text = raw.decode('utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
    if '\x00' in text or re.search(r'<!\s*(DOCTYPE|ENTITY)\b', text, re.I):
        raise ValueError('task_xml_entities_forbidden')
    root = ET.fromstring(text)
    if root.tag != '{' + NS['t'] + '}Task':
        raise ValueError('task_namespace_required')
    def nodes(path):
        return root.findall(path, NS)
    def one(path):
        found = nodes(path)
        return found[0].text if len(found) == 1 else None
    principal = nodes('t:Principals/t:Principal')
    actions = nodes('t:Actions')
    all_actions = list(actions[0]) if len(actions) == 1 else []
    triggers = nodes('t:Triggers')
    all_triggers = list(triggers[0]) if len(triggers) == 1 else []
    digest = hashlib.sha256(ntpath.normcase(expected['database']).encode()).hexdigest()[:16]
    args = _quote([expected['entry_script'], '--run', '--database', expected['database'],
                   '--owner-sid', expected['owner_sid']])
    enabled = one('t:Settings/t:Enabled')
    boot_enabled = one('t:Triggers/t:BootTrigger/t:Enabled')
    checks = {
        'single_password_principal': len(principal) == 1 and one('t:Principals/t:Principal/t:LogonType') == 'Password',
        'principal_matches_expected_sid': one('t:Principals/t:Principal/t:UserId') == expected['owner_sid'],
        'least_privilege': one('t:Principals/t:Principal/t:RunLevel') == 'LeastPrivilege',
        'single_boot_trigger': len(all_triggers) == 1 and len(nodes('t:Triggers/t:BootTrigger')) == 1,
        'boot_delay': one('t:Triggers/t:BootTrigger/t:Delay') == 'PT30S',
        'single_bound_exec_action': len(all_actions) == 1 and len(nodes('t:Actions/t:Exec')) == 1
            and len(principal) == 1 and actions[0].get('Context') == principal[0].get('id')
            and bool(principal[0].get('id')),
        'executable_matches_expected': _same(one('t:Actions/t:Exec/t:Command'), expected['executable']),
        'canonical_entry_database_and_owner_arguments': one('t:Actions/t:Exec/t:Arguments') == args,
        'working_directory_matches_expected': _same(one('t:Actions/t:Exec/t:WorkingDirectory'), expected['working_directory']),
        'v53_xml_uri_matches_database': one('t:RegistrationInfo/t:URI') == '\\KOMI Report V5.3\\Boot Collector ' + digest,
        'single_writer_task_policy': one('t:Settings/t:MultipleInstancesPolicy') == 'IgnoreNew',
        'network_does_not_block_start': one('t:Settings/t:RunOnlyIfNetworkAvailable') == 'false',
        'unlimited_runtime': one('t:Settings/t:ExecutionTimeLimit') == 'PT0S',
        'bounded_restart_policy': one('t:Settings/t:RestartOnFailure/t:Interval') == 'PT1M'
            and one('t:Settings/t:RestartOnFailure/t:Count') == '999',
        'enabled_flags_consistent': enabled in {'true', 'false'} and enabled == boot_enabled,
    }
    issues = sorted(key + '_mismatch' for key, value in checks.items() if not value)
    comparison = None
    if expected.get('batch_resolved_database') is not None:
        comparison = _same(expected['batch_resolved_database'], expected['database'])
        if not comparison:
            issues.append('declared_batch_profile_database_mismatch')
    unproven = list(UNPROVEN)
    if comparison is None:
        unproven.append('batch_profile_database_resolution')
    return {'format': 1, 'mode': 'offline_task_contract_only', 'accepted': False,
            'contract_status': 'mismatch' if issues else 'matching_enabled' if enabled == 'true' else 'matching_disabled',
            'checks': checks, 'issues': sorted(issues), 'unproven': unproven,
            'declared_batch_database_matches': comparison,
            'collector_enabled_in_task': enabled == 'true',
            'task_xml_sha256': hashlib.sha256(raw).hexdigest()}


def _local(path):
    path = Path(path).absolute()
    if '..' in path.parts or str(path).startswith(('\\\\', '//')):
        raise ValueError('local_metadata_path_required')
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise ValueError('fixed_local_metadata_required')
    for parent in path.parents:
        info = ordinary(parent, directory=True)
        if getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('reparse_metadata_path_forbidden')
    return path


def _read(path):
    # Reuse the inactive-copy module's bounded ordinary-file / stable-read checks;
    # its import is stdlib-only and does not open application config or SQLite.
    path = _local(path)
    info = ordinary(path)
    if getattr(info, 'st_file_attributes', 0) & 0x400 or info.st_size > LIMIT:
        raise ValueError('input_limit_exceeded')
    proof = read_file(path)
    raw = path.read_bytes()
    if len(raw) > LIMIT or hashlib.sha256(raw).hexdigest() != proof['sha256']:
        raise ValueError('source_changed')
    return raw


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate_expectation_field')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task-xml', required=True, type=Path)
    parser.add_argument('--expectations', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        raw = _read(args.task_xml)
        expected = json.loads(_read(args.expectations), object_pairs_hook=_unique)
        result = inspect_task(raw, expected)
        output = _local(args.output)
        with output.open('x', encoding='utf8') as stream:
            json.dump(result, stream, indent=2)
            stream.write('\n')
        print(json.dumps({'accepted': False, 'contract_status': result['contract_status'],
                          'unproven_count': len(result['unproven'])}))
        return 2 if result['issues'] else 0
    except (OSError, ValueError, ET.ParseError, PreviewBlocked, RecursionError):
        print('{"accepted":false,"contract_status":"blocked","code":"invalid_input_or_new_output_required"}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
