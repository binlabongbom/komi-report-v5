"""Public syntax/source/read-only CLI checks. No keys are generated or signed."""
from contextlib import redirect_stdout
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'tools/acceptance/release_input_readiness.py'
spec = importlib.util.spec_from_file_location('release_input_readiness', SCRIPT)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)
# Existing public-only parser fixture (32 repeated 0x07 bytes). No private key.
PUBLIC_FIXTURE = 'BwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc'


def bundle():
    return {'schema_version': 1, 'algorithm': 'Ed25519',
            'keys': [{'kid': 'public-parser-fixture', 'public_key_base64url': PUBLIC_FIXTURE}]}


class PublicInputInspection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='komi-release-readiness-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root/'public-only.json'

    def write(self, value=None):
        self.path.write_text(json.dumps(bundle() if value is None else value), encoding='utf8')
        return self.path

    def test_absent_bundle_is_not_assumed_to_exist_in_repository_variables(self):
        value = kit.inspect_public_bundle(None)
        self.assertFalse(value['format_valid'])
        self.assertEqual(value['authorization'], 'not_established')

    def test_public_fixture_format_is_valid_but_never_authorized(self):
        path = self.write()
        before = path.read_bytes()
        result = kit.inspect_public_bundle(path)
        self.assertTrue(result['format_valid'])
        self.assertEqual(result['sha256'], hashlib.sha256(before).hexdigest())
        self.assertEqual(result['public_key_count'], 1)
        self.assertEqual(result['authorization'], 'not_established')
        self.assertNotIn(PUBLIC_FIXTURE, json.dumps(result))
        self.assertEqual(path.read_bytes(), before)

    def test_private_unknown_duplicate_and_oversized_input_is_rejected_without_echo(self):
        cases = [b'{', b'{}', b' '*(kit.MAX_PUBLIC_KEYS_BYTES+1),
                 b'{"schema_version":1,"schema_version":1}',
                 json.dumps(dict(bundle(), private_key='SYNTHETIC_DO_NOT_ECHO')).encode()]
        altered = bundle()
        altered['keys'][0]['private_key'] = 'SYNTHETIC_DO_NOT_ECHO'
        cases.append(json.dumps(altered).encode())
        for raw in cases:
            with self.subTest(length=len(raw)):
                self.path.write_bytes(raw)
                result = kit.inspect_public_bundle(self.path)
                self.assertFalse(result['format_valid'])
                self.assertNotIn('SYNTHETIC_DO_NOT_ECHO', json.dumps(result))
                self.assertEqual(self.path.read_bytes(), raw)

    def test_symlink_hardlink_and_parent_alias_are_not_followed(self):
        source = self.write()
        before = source.read_bytes()
        symlink, hardlink = self.root/'alias.json', self.root/'linked.json'
        symlink.symlink_to(source)
        os.link(source, hardlink)
        alias = self.root/'parent-alias'
        directory = self.root/'directory'
        directory.mkdir()
        (directory/'public.json').write_bytes(before)
        alias.symlink_to(directory, target_is_directory=True)
        for path in (symlink, hardlink, alias/'public.json'):
            self.assertFalse(kit.inspect_public_bundle(path)['format_valid'])
        self.assertEqual(source.read_bytes(), before)

    def test_non_json_key_container_is_refused_before_content_read(self):
        path = self.root/'not-public.pfx'
        path.write_bytes(b'SYNTHETIC_DO_NOT_READ')
        with patch.object(Path, 'open', side_effect=AssertionError('content must not be read')):
            value = kit.inspect_public_bundle(path)
        self.assertFalse(value['format_valid'])
        self.assertNotIn('SYNTHETIC_DO_NOT_READ', json.dumps(value))

    def test_environment_values_are_not_enumerated_or_used_as_public_inputs(self):
        class LaunchPaths(dict):
            def __iter__(self):
                raise AssertionError('Environment must not be enumerated')
            def __getitem__(self, key):
                if key not in {'PATH', 'SystemRoot', 'WINDIR'}:
                    raise AssertionError('Non-launch setting read')
                return super().__getitem__(key)
        values = LaunchPaths(PATH='test-path', KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_BUILD_FILE='SYNTHETIC_SECRET_PATH',
                             KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_JSON='SYNTHETIC_DO_NOT_ECHO')
        result = kit.launch_environment(ROOT, self.root, self.root, values)
        self.assertNotIn('SYNTHETIC', str(result))
        self.assertNotIn(kit.BUILD_FILE_NAME, result)
        self.assertNotIn(kit.PUBLIC_INPUT_NAME, result)
        self.assertEqual(result['KOMI_V53_APP_HOME'], str(self.root/'app'))

    def test_current_source_declares_no_issuer_update_pin_or_collection_authority(self):
        actual = kit.source_authorities(ROOT)
        self.assertTrue(actual['pins_are_expected_unprovisioned'])
        self.assertEqual(actual['emergency_source_pin'], '')
        self.assertIsNone(actual['update_policy_pin'])
        self.assertTrue(actual['collector_closed'])

    def test_current_installer_workflow_is_not_a_readiness_entry_point(self):
        actual = kit.workflow_review(ROOT)
        self.assertTrue(actual['compiler_execution_present'])
        self.assertTrue(actual['installer_lab_present'])
        self.assertTrue(actual['customer_profile_requested'])
        self.assertFalse(actual['closed_pilot_flag_present'])
        self.assertFalse(actual['safe_to_dispatch_as_dry_run'])

    def test_live_metadata_reference_matches_existing_catalog_without_proving_installation(self):
        actual = kit.reference_review(ROOT)
        self.assertEqual(actual['status'], 'reference_only')
        self.assertEqual([r['version'] for r in actual['versions']], ['5.2.12', '5.2.17'])
        self.assertTrue(all(r['catalog_matches'] and not r['installed_proof'] for r in actual['versions']))

    def fake_reference_root(self):
        for relative in (kit.REFERENCES, 'source/services/upgrade_baseline_catalog.json'):
            target = self.root/relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/relative, target)
        return self.root/kit.REFERENCES

    def test_reference_digest_drift_or_installed_promotion_is_rejected(self):
        path = self.fake_reference_root()
        original = json.loads(path.read_text())
        for kind in ('digest', 'installed', 'asset_id'):
            value = copy.deepcopy(original)
            row = value['versions']['5.2.12']
            if kind == 'digest':
                row['installer_assets'][0]['sha256'] = '0'*64
            elif kind == 'installed':
                row['installed_build_matched'] = True
            else:
                row['installer_assets'][0]['id'] = -1
            path.write_text(json.dumps(value))
            with self.assertRaises((ValueError, KeyError)):
                kit.reference_review(self.root)

    def test_unverified_source_cannot_be_reported_as_closed_or_ready(self):
        with patch.object(kit, 'source_authorities', side_effect=ValueError('SYNTHETIC_DO_NOT_ECHO')), \
             patch.object(kit, 'builder_preflight', side_effect=ValueError('SYNTHETIC_DO_NOT_ECHO')):
            value = kit.inspect()
        self.assertEqual(value['decision'], 'HOLD')
        self.assertIsNone(value['collector_enabled'])
        self.assertIsNone(value['native_apply_enabled'])
        self.assertIn('closed_runtime_source_drift', value['issues'])
        self.assertNotIn('SYNTHETIC_DO_NOT_ECHO', json.dumps(value))

    def test_format_valid_public_bundle_never_promotes_to_build_authority(self):
        stub = {'metadata_contract_ready': True, 'update_runtime': 'closed-pilot-no-policy-no-native-apply',
                'blockers': ['authorized_public_issuer_bundle_required']}
        with patch.object(kit, 'builder_preflight', return_value=stub):
            value = kit.inspect(public_bundle=self.write())
        self.assertTrue(value['emergency_issuer']['format_valid'])
        self.assertFalse(value['build_authorized'])
        self.assertFalse(value['accepted'])
        self.assertFalse(value['installer_built'])
        self.assertEqual(value['decision'], 'HOLD')

    def test_output_refuses_existing_file_without_invoking_inspection(self):
        output = self.root/'existing.json'
        output.write_bytes(b'keep')
        with patch.object(kit, 'inspect', side_effect=AssertionError('must not inspect')):
            with self.assertRaises(SystemExit) as result, redirect_stdout(io.StringIO()):
                kit.main(['--output', str(output)])
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(output.read_bytes(), b'keep')

    def test_output_refuses_source_checkout_without_inspection(self):
        with patch.object(kit, 'inspect', side_effect=AssertionError('must not inspect')):
            with self.assertRaises(SystemExit) as result, redirect_stdout(io.StringIO()):
                kit.main(['--output', str(ROOT/'must-not-create-readiness.json')])
        self.assertEqual(result.exception.code, 2)
        self.assertFalse((ROOT/'must-not-create-readiness.json').exists())

    def test_real_cli_reuses_preflight_only_and_preserves_source(self):
        selected = ['source/migrations.py', 'source/database.py', 'source/services/build_edition.py',
                    'source/services/update_service.py', 'packaging/windows/KOMI_Report_V5.iss']
        before = {p: (ROOT/p).read_bytes() for p in selected}
        output = self.root/'evidence.json'
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), '--output', str(output)],
                                capture_output=True, text=True, encoding='utf8', timeout=150)
        self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
        actual = json.loads(output.read_text())
        self.assertEqual(actual['decision'], 'HOLD')
        self.assertFalse(actual['accepted'])
        self.assertFalse(actual['native_apply_enabled'])
        self.assertFalse(actual['collector_enabled'])
        self.assertIn('authorized_public_issuer_bundle_required', actual['builder_preflight']['blockers'])
        self.assertEqual(actual['builder_preflight']['version'], '5.3.0')
        self.assertEqual(json.loads(result.stdout), actual)
        self.assertEqual({p: (ROOT/p).read_bytes() for p in selected}, before)
        self.assertEqual([p.name for p in self.root.iterdir()], ['evidence.json'])


if __name__ == '__main__':
    unittest.main()
