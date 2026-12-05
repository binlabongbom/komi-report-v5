"""Private metadata comparisons only; no task/DB/vault/service operation."""
import hashlib
import json
import ntpath
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'acceptance'))
import boot_task_contract as contract


@pytest.fixture
def recipe():
    expected = {'format': 1, 'owner_sid': 'S-1-5-21-100-200-300-1001',
                'executable': r'C:\Fixture Private\Program\runtime\python.exe',
                'entry_script': r'C:\Fixture Private\Program\source\services\windows_boot_collector.py',
                'working_directory': r'C:\Fixture Private\Program\source',
                'database': r'D:\Fixture Private\Data\KOMI_Report_V5_3.db'}
    uri = '\\KOMI Report V5.3\\Boot Collector ' + hashlib.sha256(ntpath.normcase(expected['database']).encode()).hexdigest()[:16]
    root = ET.fromstring('''<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task" version="1.4">
<RegistrationInfo><URI/></RegistrationInfo>
<Triggers><BootTrigger><Enabled>false</Enabled><Delay>PT30S</Delay></BootTrigger></Triggers>
<Principals><Principal id="CollectorOwner"><UserId/><LogonType>Password</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Settings><Enabled>false</Enabled><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure></Settings>
<Actions Context="CollectorOwner"><Exec><Command/><Arguments/><WorkingDirectory/></Exec></Actions></Task>''')
    root.find('t:RegistrationInfo/t:URI', contract.NS).text = uri
    root.find('t:Principals/t:Principal/t:UserId', contract.NS).text = expected['owner_sid']
    root.find('t:Actions/t:Exec/t:Command', contract.NS).text = expected['executable']
    root.find('t:Actions/t:Exec/t:WorkingDirectory', contract.NS).text = expected['working_directory']
    root.find('t:Actions/t:Exec/t:Arguments', contract.NS).text = subprocess.list2cmdline([
        expected['entry_script'], '--run', '--database', expected['database'], '--owner-sid', expected['owner_sid']])
    return root, expected


def raw(root):
    return ET.tostring(root, encoding='utf-16')


def test_matching_disabled_task_still_leaves_installed_and_batch_evidence_unknown(recipe):
    root, expected = recipe
    result = contract.inspect_task(raw(root), expected)
    assert result['contract_status'] == 'matching_disabled' and not result['accepted']
    assert all(result['checks'].values())
    assert result['declared_batch_database_matches'] is None
    assert 'batch_profile_database_resolution' in result['unproven']
    assert 'batch_logon_vault_access' in result['unproven']
    assert 'boot_before_interactive_signin' in result['unproven']
    assert not result['collector_enabled_in_task']
    rendered = json.dumps(result)
    assert 'Fixture Private' not in rendered and expected['owner_sid'] not in rendered


@pytest.mark.parametrize('field,text,issue', [
    ('t:Principals/t:Principal/t:UserId', 'S-1-5-18', 'principal_matches_expected_sid_mismatch'),
    ('t:Principals/t:Principal/t:UserId', 'S-1-5-21-100-200-300-1002', 'principal_matches_expected_sid_mismatch'),
    ('t:Principals/t:Principal/t:LogonType', 'InteractiveToken', 'single_password_principal_mismatch'),
    ('t:Principals/t:Principal/t:RunLevel', 'HighestAvailable', 'least_privilege_mismatch'),
    ('t:Actions/t:Exec/t:Command', r'C:\Foreign\python.exe', 'executable_matches_expected_mismatch'),
    ('t:Actions/t:Exec/t:WorkingDirectory', r'C:\Foreign\source', 'working_directory_matches_expected_mismatch'),
    ('t:RegistrationInfo/t:URI', r'\KOMI Report V5\Boot Collector old', 'v53_xml_uri_matches_database_mismatch'),
    ('t:Settings/t:MultipleInstancesPolicy', 'Parallel', 'single_writer_task_policy_mismatch'),
])
def test_mismatch_is_specific_and_redacted(recipe, field, text, issue):
    root, expected = recipe
    root.find(field, contract.NS).text = text
    result = contract.inspect_task(raw(root), expected)
    assert result['contract_status'] == 'mismatch' and issue in result['issues']
    assert not result['accepted']
    assert 'Foreign' not in json.dumps(result) and 'S-1-5-' not in json.dumps(result)


@pytest.mark.parametrize('damage', ['database', 'owner', 'entry', 'extra_argument'])
def test_substring_flags_cannot_hide_wrong_entry_bindings(recipe, damage):
    root, expected = recipe
    args = root.find('t:Actions/t:Exec/t:Arguments', contract.NS)
    if damage == 'database':
        args.text = args.text.replace('KOMI_Report_V5_3.db', 'other.db')
    elif damage == 'owner':
        args.text = args.text.replace('1001', '1002')
    elif damage == 'entry':
        args.text = args.text.replace('services\\windows_boot_collector.py', 'foreign\\windows_boot_collector.py')
    else:
        args.text += ' --unexpected PRIVATE_SENTINEL'
    result = contract.inspect_task(raw(root), expected)
    assert 'canonical_entry_database_and_owner_arguments_mismatch' in result['issues']
    assert not result['accepted'] and 'PRIVATE_SENTINEL' not in json.dumps(result)


def test_batch_profile_resolution_is_separate_from_task_database_binding(recipe):
    root, expected = recipe
    expected['batch_resolved_database'] = r'C:\Windows\System32\config\systemprofile\KOMI Report V5.3\KOMI_Report_V5_3.db'
    result = contract.inspect_task(raw(root), expected)
    assert result['checks']['canonical_entry_database_and_owner_arguments']
    assert result['declared_batch_database_matches'] is False
    assert 'declared_batch_profile_database_mismatch' in result['issues']
    expected['batch_resolved_database'] = expected['database']
    result = contract.inspect_task(raw(root), expected)
    assert result['declared_batch_database_matches'] and not result['accepted']
    assert 'running_process_principal' in result['unproven']


@pytest.mark.parametrize('damage', ['entity', 'duplicate_action', 'missing_flag', 'interactive_trigger'])
def test_untrusted_or_ambiguous_xml_cannot_be_a_match(recipe, damage):
    root, expected = recipe
    if damage == 'entity':
        with pytest.raises(ValueError, match='entities_forbidden'):
            contract.inspect_task(b'<!DOCTYPE Task [<!ENTITY x "PRIVATE_SENTINEL">]><Task/>', expected)
        return
    if damage == 'duplicate_action':
        root.find('t:Actions', contract.NS).append(ET.Element('{' + contract.NS['t'] + '}Exec'))
    elif damage == 'missing_flag':
        root.find('t:Settings', contract.NS).remove(root.find('t:Settings/t:Enabled', contract.NS))
    else:
        root.find('t:Triggers/t:BootTrigger', contract.NS).tag = '{' + contract.NS['t'] + '}LogonTrigger'
    result = contract.inspect_task(raw(root), expected)
    assert result['issues'] and not result['accepted']


def test_cli_does_not_read_referenced_targets_or_overwrite_evidence(recipe, tmp_path):
    root, expected = recipe
    xml, settings, output = (tmp_path / n for n in ('task.xml', 'expectations.json', 'result.json'))
    xml.write_bytes(raw(root))
    settings.write_text(json.dumps(expected))
    before = {p: p.read_bytes() for p in (xml, settings)}
    assert contract.main(['--task-xml', str(xml), '--expectations', str(settings), '--output', str(output)]) == 0
    result = output.read_bytes()
    assert json.loads(result)['contract_status'] == 'matching_disabled'
    # The private expected Windows paths do not exist on this isolated runner.
    assert {p: p.read_bytes() for p in before} == before
    assert contract.main(['--task-xml', str(xml), '--expectations', str(settings), '--output', str(output)]) == 2
    assert output.read_bytes() == result


def test_cli_rejects_unknown_private_fields_without_echo(recipe, tmp_path, capsys):
    root, expected = recipe
    xml, settings, output = (tmp_path / n for n in ('task.xml', 'expectations.json', 'result.json'))
    xml.write_bytes(raw(root))
    expected['credential'] = 'PRIVATE_SENTINEL'
    settings.write_text(json.dumps(expected))
    assert contract.main(['--task-xml', str(xml), '--expectations', str(settings), '--output', str(output)]) == 2
    assert not output.exists()
    assert 'PRIVATE_SENTINEL' not in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != 'win32', reason='Production Windows path encoding requires hosted Windows')
def test_real_windows_exporter_matches_private_contract_without_registering_task(tmp_path, monkeypatch):
    from services import windows_boot_collector as boot, collector_activation
    monkeypatch.setattr(collector_activation, 'collection_permitted', lambda: False)
    database = tmp_path / 'KOMI_Report_V5_3.db'
    sid = 'S-1-5-21-100-200-300-1001'
    expected = {'format': 1, 'owner_sid': sid, 'executable': sys.executable,
                'entry_script': str(Path(boot.__file__).resolve()), 'working_directory': str(boot.SOURCE_ROOT),
                'database': str(database)}
    xml = boot.task_xml(database, sid)
    result = contract.inspect_task(xml.encode('utf-16'), expected)
    assert result['contract_status'] == 'matching_disabled'
    assert not result['issues'] and not result['accepted']
    assert not database.exists()


def test_operator_subprocess_entry_emits_only_redacted_comparison(recipe, tmp_path):
    root, expected = recipe
    xml, settings, output = (tmp_path / n for n in ('task.xml', 'expectations.json', 'result.json'))
    xml.write_bytes(raw(root))
    settings.write_text(json.dumps(expected))
    before = {p.name: p.read_bytes() for p in (xml, settings)}
    result = subprocess.run([sys.executable, '-B', contract.__file__, '--task-xml', str(xml),
                             '--expectations', str(settings), '--output', str(output)],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['accepted'] is False
    assert 'Fixture Private' not in result.stdout + result.stderr + output.read_text()
    assert {p.name: p.read_bytes() for p in (xml, settings)} == before


def test_untrusted_network_metadata_path_is_refused_before_any_stat(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Network metadata path must be refused before filesystem access')
    monkeypatch.setattr(contract, 'ordinary', forbidden)
    with pytest.raises(ValueError, match='local_metadata'):
        contract._read(Path('//fixture.invalid/share/task.xml'))
