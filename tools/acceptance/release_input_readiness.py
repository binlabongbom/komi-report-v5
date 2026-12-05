"""Public-input/source dry-run only. Cannot authorize, build, sign or install.

No credential/environment discovery, key generation, network, DB, vault or native
service access. Reuse the fixed builder's preflight-only entry point in a fresh
profile; a well-formed public bundle alone never establishes issuer authority.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'source'
sys.dont_write_bytecode = True
sys.path.insert(0, str(SOURCE))
from services.offline_license_keys import MAX_PUBLIC_KEYS_BYTES, parse_offline_license_public_keys

REFERENCES = 'docs/v5.3/evidence/published-installer-checksum-references.json'
PUBLIC_INPUT_NAME = 'KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_JSON'  # Name only; never read its value.
BUILD_FILE_NAME = 'KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_BUILD_FILE'


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate_field')
    return result


def ordinary(path):
    path = Path(path).expanduser().absolute()
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError('fixed_local_path_required')
    if '..' in path.parts or str(path).startswith(('\\\\', '//')):
        raise ValueError('plain_local_path_required')
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('plain_local_path_required')
        if item == path and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise ValueError('plain_local_path_required')
    return path.resolve(strict=False)


def inspect_public_bundle(path):
    result = {'format_valid': False, 'authorization': 'not_established', 'public_key_count': None,
              'sha256': None, 'issue': 'public_issuer_bundle_not_provided'}
    if path is None:
        return result
    try:
        path = ordinary(path)
        if path.suffix.casefold() != '.json':
            raise ValueError('public_json_required')
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_PUBLIC_KEYS_BYTES:
            raise ValueError('bounded_public_file_required')
        with path.open('rb') as stream:
            raw = stream.read(MAX_PUBLIC_KEYS_BYTES + 1)
        keys = parse_offline_license_public_keys(raw)
        after = path.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError('public_file_changed')
        result.update(format_valid=True, public_key_count=len(keys), sha256=hashlib.sha256(raw).hexdigest(),
                      issue='owner_approved_public_digest_and_provenance_required')
    except (OSError, ValueError, RecursionError):
        result['issue'] = 'invalid_or_unsafe_public_bundle'
    return result


def literal(root, filename, name):
    tree = ast.parse((root / filename).read_text(encoding='utf8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError('source_constant_unavailable')


def source_authorities(root):
    """Inspect declared pins without importing a policy/config/vault loader."""
    emergency = literal(root, 'source/services/build_edition.py', 'EMERGENCY_TRUST_BUNDLE_SHA256')
    update = literal(root, 'source/services/update_service.py', 'TRUSTED_POLICY_SHA256')
    contract = literal(root, 'source/services/v5_2_contract_metadata.py', 'CONTRACT_SHA256')
    collector = ast.parse((root / 'source/services/collector_activation.py').read_text(encoding='utf8'))
    gate = next(n for n in collector.body if isinstance(n, ast.FunctionDef) and n.name == 'collection_permitted')
    closed = len(gate.body) == 1 and isinstance(gate.body[0], ast.Return) and isinstance(gate.body[0].value, ast.Constant) and gate.body[0].value.value is False
    return {'emergency_source_pin': emergency, 'update_policy_pin': update,
            'collector_closed': closed, 'host_contract_sha256': contract,
            'pins_are_expected_unprovisioned': emergency == '' and update is None and closed}


def workflow_review(root):
    text = (root / '.github/workflows/windows-installer-candidate.yml').read_text(encoding='utf8')
    return {'path': '.github/workflows/windows-installer-candidate.yml',
            'public_variable_name': PUBLIC_INPUT_NAME, 'build_file_variable_name': BUILD_FILE_NAME,
            'public_variable_reference_present': '${{ vars.' + PUBLIC_INPUT_NAME + ' }}' in text,
            'compiler_execution_present': 'Start-Process -FilePath $setup' in text,
            'installer_lab_present': 'windows_unified_install_lab.ps1' in text,
            'customer_profile_requested': '--customer-release' in text,
            'closed_pilot_flag_present': '--closed-update-pilot' in text,
            'safe_to_dispatch_as_dry_run': False}


def require(condition, issue):
    if not condition:
        raise ValueError(issue)


def reference_review(root):
    data = json.loads((root / REFERENCES).read_text(encoding='utf8'), object_pairs_hook=unique)
    catalog = json.loads((root / 'source/services/upgrade_baseline_catalog.json').read_text(encoding='utf8'))
    output = []
    for version in ('5.2.12', '5.2.17'):
        row = data['versions'][version]
        expected = catalog['versions'][version]
        actual = row['installer_assets']
        require(row['release_id'] == expected['release']['id'] and row['tag'] == 'v' + version, 'release_reference_mismatch')
        require(row['installer_bytes_downloaded'] is row['installer_executed'] is row['installed_build_matched'] is False, 'reference_cannot_be_installed_proof')
        require(len(actual) == 2 and len({a['id'] for a in actual}) == 2, 'incomplete_release_references')
        by_id = {a['id']: a for a in expected['installer_assets']}
        for item in actual:
            old = by_id[item['id']]
            require(item['name'] == old['name'] and item['bytes'] == old['bytes'], 'asset_reference_mismatch')
            require(re.fullmatch('[0-9a-f]{64}', item['sha256']) and 'sha256:' + item['sha256'] == old['digest'], 'asset_digest_mismatch')
            require(item['url'] == old['url'], 'asset_reference_url_mismatch')
        output.append({'version': version, 'release_id': row['release_id'], 'asset_references': 2,
                       'catalog_matches': True, 'installer_downloaded': False, 'installed_proof': False})
    return {'file': REFERENCES, 'status': 'reference_only', 'versions': output}


def launch_environment(root, home, temporary, environ=None):
    values = os.environ if environ is None else environ
    env = {k: values[k] for k in ('PATH', 'SystemRoot', 'WINDIR') if k in values}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home/'Roaming'),
               LOCALAPPDATA=str(home/'Local'), TEMP=str(temporary), TMP=str(temporary),
               PYTHONPATH=str(root/'source'), PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1',
               PYTHONNOUSERSITE='1', KOMI_V53_APP_HOME=str(home/'app'),
               KOMI_V53_RUNTIME_CONFIG=str(home/'absent.toml'),
               KOMI_V53_DB_PATH=str(home/'unused.sqlite3'), KOMI_DISCOVERY_DISABLED='1')
    return env


def builder_preflight(root):
    """No public-input path or inherited KOMI setting reaches the builder.

    This only inspects the closed, Unified profile's absent-input failure. An
    optional supplied public bundle is checked separately, never staged as trust.
    """
    with tempfile.TemporaryDirectory(prefix='komi-release-input-dry-run-') as temporary:
        home = Path(temporary) / 'home'
        home.mkdir()
        # Read only OS launch paths, never enumerate environment values/secrets.
        env = launch_environment(root, home, temporary)
        result = subprocess.run([sys.executable, '-B', '-m', 'tools.build_windows_rc',
            '--closed-update-pilot', '--unified', '--preflight-only', '--virtualized'],
            cwd=root/'source', env=env, capture_output=True, text=True, encoding='utf8', timeout=120)
        report = json.loads(result.stdout, object_pairs_hook=unique)
        require(result.returncode == 2 and report['installer_built'] is report['production_go'] is False, 'unsafe_preflight_result')
        require(report['pilot_build_ready'] is False and 'authorized_public_issuer_bundle_required' in report['blockers'], 'missing_issuer_did_not_hold')
        require(report['update_runtime_profile'] == 'closed-pilot', 'wrong_preflight_profile')
        # Export only reviewed metadata, not paths, stderr or inherited settings.
        return {key: report[key] for key in ('source_commit', 'source_state', 'version', 'metadata_contract_ready',
                'windows_x64_host', 'blockers', 'installer_built', 'pilot_build_ready', 'update_runtime')}


def inspect(root=ROOT, *, public_bundle=None):
    root = Path(root)
    bundle = inspect_public_bundle(public_bundle)
    report = {'format': 1, 'purpose': 'internal_pilot_release_inputs_read_only', 'decision': 'HOLD',
              'accepted': False, 'build_authorized': False, 'installer_built': False,
              'native_apply_invoked': False, 'collector_invoked': False,
              'native_apply_enabled': None, 'collector_enabled': None, 'installed_proof': False,
              'emergency_issuer': bundle, 'issues': [bundle['issue'], 'release_owner_build_authorization_required',
                'approved_internal_closed_pilot_workflow_required', 'installed_acceptance_evidence_not_collected'],
              'update_authorization': {'state': 'unprovisioned_closed',
                'required_if_enabled': ['reviewed_compiled_policy_sha256', 'approval_ed25519_public_key',
                  'distinct_admission_ed25519_public_key', 'test_or_pilot_ring_and_expiry_policy',
                  'authenticode_signer_certificate_der_sha256', 'trusted_installed_broker_and_private_delivery'],
                'required_for_closed_build': False},
              'authenticode': {'artifact_checked': False, 'publisher_approval': 'not_established',
                'separate_from_emergency_ed25519': True, 'customer_delivery_allowed': False}}
    for key, read in (('source_authorities', source_authorities), ('workflow', workflow_review),
                      ('historical_references', reference_review), ('builder_preflight', builder_preflight)):
        try:
            report[key] = read(root)
        except (OSError, ValueError, TypeError, SyntaxError, KeyError, StopIteration, subprocess.SubprocessError):
            report['issues'].append(key + '_unverified')
    if not report.get('source_authorities', {}).get('pins_are_expected_unprovisioned'):
        report['issues'].append('closed_runtime_source_drift')
    if 'builder_preflight' in report:
        report['issues'].extend(report['builder_preflight']['blockers'])
    if (report.get('source_authorities', {}).get('pins_are_expected_unprovisioned')
            and report.get('builder_preflight', {}).get('metadata_contract_ready') is True
            and report['builder_preflight']['update_runtime'] == 'closed-pilot-no-policy-no-native-apply'):
        report['native_apply_enabled'] = report['collector_enabled'] = False
    else:
        report['update_authorization']['state'] = 'source_unverified'
    report['issues'] = sorted(set(report['issues']))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-issuer-bundle', type=Path, help='Explicit public-only JSON; no trust is granted')
    parser.add_argument('--output', type=Path, required=True, help='NEW evidence JSON outside the source checkout')
    args = parser.parse_args(argv)
    try:
        destination = ordinary(args.output)
    except (OSError, ValueError):
        parser.error('Use a new plain local evidence file')
    if destination.is_relative_to(ROOT) or destination.exists():
        parser.error('Use a new evidence file outside the source checkout')
    result = inspect(public_bundle=args.public_issuer_bundle)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('x', encoding='utf8') as stream:
        stream.write(json.dumps(result, indent=2, ensure_ascii=True) + '\n')
    print(json.dumps(result, ensure_ascii=True))
    return 2  # HOLD is deliberate; syntax validation is never release permission.


if __name__ == '__main__':
    raise SystemExit(main())
