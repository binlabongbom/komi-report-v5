"""Static fixtures for a held proposal; never build, dispatch or approve inputs."""
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / 'docs/v5.3/proposals/closed-pilot-build-only.yml.example'
# Reviewed exact 5e4f76c8 app inventory: integrated source and scheduler-independent lab fixture; defaults/trust unchanged.
# Works in shallow checkouts without fetching unrelated local-only commits.
PROTECTED_INVENTORY_SHA256 = '65e2ac7f01a01eecde99bfc126d556cad116465f8bac74295edd7a3f1437b96d'
PINS = {
    'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1',
    'actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97',
}
INPUTS = {'source_revision', 'private_destination_id', 'access_review_id',
          'issuer_review_id', 'issuer_bundle_sha256', 'publisher_der_sha256'}


def inspect_proposal(value):
    """Regression guard for THIS disabled example, not a production admission API."""
    problems = set()
    if set(value['on']) != {'workflow_dispatch'}:
        problems.add('manual_only')
    inputs = value['on']['workflow_dispatch']['inputs']
    if set(inputs) != INPUTS or any(v.get('required') is not True or
                                  v.get('type') != 'string' or 'default' in v
                                  for v in inputs.values()):
        problems.add('untrusted_selectors_only')
    if value['permissions'] != {'contents': 'read'}:
        problems.add('read_only_permissions')
    if value['concurrency'] != {'group': 'closed-pilot-build-only', 'cancel-in-progress': False}:
        problems.add('serialized_no_mid_build_cancellation')
    if set(value['jobs']) != {'closed-pilot'}:
        problems.add('single_build_job')
    job = value['jobs']['closed-pilot']
    if job.get('if') != '${{ false }}':
        problems.add('permanent_job_hold')
    if job.get('runs-on') != 'windows-latest' or job.get('environment') != 'closed-pilot-build':
        problems.add('isolated_private_environment_proposal')
    if job.get('permissions') or job.get('uses') or job.get('needs') or job.get('outputs'):
        problems.add('no_extra_authority_or_continuation')
    if job.get('defaults') != {'run': {'shell': 'pwsh', 'working-directory': 'candidate'}}:
        problems.add('fixed_candidate_directory')
    steps = job['steps']
    first = steps[0]
    if not first.get('run', '').startswith("throw 'PROPOSAL ONLY:") or first.get('if'):
        problems.add('permanent_first_step_hold')
    holds = [s for s in steps if s.get('run', '').startswith('throw ')]
    if len(holds) != 3 or any(s.get('if') for s in holds):
        problems.add('missing_adapters_remain_hold')
    used = [s['uses'] for s in steps if 'uses' in s]
    admission = next((i for i, s in enumerate(steps)
                      if s.get('name', '').startswith('HOLD - reviewed input')), len(steps))
    first_action = next((i for i, s in enumerate(steps) if 'uses' in s), len(steps))
    if admission >= first_action:
        problems.add('trusted_admission_before_candidate_setup')
    if set(used) != PINS or len(used) != 2:
        problems.add('only_pinned_setup_actions_no_artifact_or_cache')
    checkout = next((s for s in steps if s.get('uses', '').startswith('actions/checkout@')), {})
    if checkout.get('with') != {
            'repository': 'binlabongbom/komi-report-v5', 'ref': '${{ inputs.source_revision }}',
            'path': 'candidate', 'persist-credentials': False, 'fetch-depth': 0}:
        problems.add('exact_source_without_credentials')
    if any('cache' in s.get('with', {}) for s in steps):
        problems.add('no_build_cache')
    scripts = '\n'.join(s.get('run', '') for s in steps)
    # Dispatch values may be mapped to env / action arguments, never shell source.
    if '${{' in scripts:
        problems.add('no_dispatch_shell_interpolation')
    if "if ($env:REPOSITORY_PRIVATE -cne 'true')" not in scripts:
        problems.add('reject_public_control_plane')
    if "'\\A[0-9a-f]{40}\\z'" not in scripts or "'\\A[0-9a-f]{64}\\z'" not in scripts:
        problems.add('exact_revision_and_public_digests')
    for s in steps:
        if s.get('if') or s.get('continue-on-error'):
            problems.add('no_error_bypass')
    commands = [line for line in scripts.splitlines() if line.startswith('python -m tools.build_windows_rc ')]
    if len(commands) != 2 or any('--closed-update-pilot --unified --virtualized' not in c for c in commands):
        problems.add('existing_closed_builder_only')
    if len(commands) == 2 and ('--preflight-only' not in commands[0] or '--preflight-only' in commands[1]):
        problems.add('preflight_before_build')
    if any(flag in scripts for flag in ('--customer-release', '--allow-dirty-preflight',
                                       '--allow-arm64-vm-preflight', '--source-commit')):
        problems.add('no_customer_or_source_override')
    if 'RC_MANIFEST.json' not in scripts or 'WINDOWS_MANIFEST.json' in scripts:
        problems.add('non_customer_manifest')
    for evidence in ("$m.release_profile -cne 'closed-update-pilot'", '$m.production_go -ne $false',
                     "$m.release_decision -cne 'HOLD'", '$m.source_commit -cne $env:EXPECTED_REVISION'):
        if evidence not in scripts:
            problems.add('hold_manifest_bound_to_source')
    for forbidden in ('windows_unified_install_lab', 'Start-Process', 'Stop-Service',
                      'Start-Service', 'schtasks', 'gh release', 'gh workflow',
                      'Invoke-WebRequest', 'Invoke-RestMethod', 'curl ', 'upload-artifact',
                      'actions/cache', 'ExecutionPolicy Bypass', 'TRUSTED_POLICY_SHA256='):
        if forbidden.casefold() in scripts.casefold():
            problems.add('no_install_publish_or_update_continuation')
    if any(s.get('working-directory') not in (None, '${{ github.workspace }}') for s in steps):
        problems.add('no_untrusted_working_directory')
    return sorted(problems)


class ClosedPilotProposal(unittest.TestCase):
    def setUp(self):
        self.value = json.loads(EXAMPLE.read_text(encoding='utf8'))
        self.job = self.value['jobs']['closed-pilot']
        self.steps = self.job['steps']

    def test_actual_proposal_is_held_and_structurally_build_only(self):
        self.assertEqual(inspect_proposal(self.value), [])
        self.assertEqual(EXAMPLE.suffix, '.example')
        self.assertNotIn('.github/workflows', EXAMPLE.relative_to(ROOT).as_posix())

    def test_automatic_and_reusable_triggers_are_rejected(self):
        for event in ('push', 'pull_request', 'workflow_run', 'workflow_call', 'release', 'schedule'):
            with self.subTest(event=event):
                changed = copy.deepcopy(self.value)
                changed['on'][event] = {}
                self.assertIn('manual_only', inspect_proposal(changed))

    def test_missing_job_hold_cannot_be_unblocked_by_dispatch_approval(self):
        for condition in (None, True, '${{ inputs.approved }}', '${{ github.event.repository.private }}'):
            with self.subTest(condition=condition):
                self.job['if'] = condition
                self.assertIn('permanent_job_hold', inspect_proposal(self.value))

    def test_first_hold_and_missing_adapter_holds_cannot_be_skipped(self):
        for index, step in enumerate(self.steps):
            if step.get('run', '').startswith('throw '):
                with self.subTest(step=index):
                    changed = copy.deepcopy(self.value)
                    changed['jobs']['closed-pilot']['steps'][index]['if'] = '${{ false }}'
                    self.assertIn('missing_adapters_remain_hold', inspect_proposal(changed))
        self.steps.pop(0)
        self.assertIn('permanent_first_step_hold', inspect_proposal(self.value))

    def test_public_upload_cache_and_unknown_actions_are_rejected(self):
        for action in ('actions/upload-artifact@v7.0.1', 'actions/cache@v5', 'other/upload@main'):
            with self.subTest(action=action):
                changed = copy.deepcopy(self.value)
                changed['jobs']['closed-pilot']['steps'].append({'uses': action})
                self.assertIn('only_pinned_setup_actions_no_artifact_or_cache', inspect_proposal(changed))

    def test_admission_cannot_follow_candidate_checkout_or_setup(self):
        admission = self.steps.pop(next(i for i, s in enumerate(self.steps)
                                        if s['name'].startswith('HOLD - reviewed input')))
        self.steps.append(admission)
        self.assertIn('trusted_admission_before_candidate_setup', inspect_proposal(self.value))

    def test_setup_cache_is_not_private_storage(self):
        setup = next(s for s in self.steps if s.get('uses', '').startswith('actions/setup-python@'))
        setup['with']['cache'] = 'pip'
        self.assertIn('no_build_cache', inspect_proposal(self.value))

    def test_writable_token_and_extra_job_authority_are_rejected(self):
        self.value['permissions']['contents'] = 'write'
        self.assertIn('read_only_permissions', inspect_proposal(self.value))
        self.job['permissions'] = {'id-token': 'write'}
        self.assertIn('no_extra_authority_or_continuation', inspect_proposal(self.value))

    def test_added_install_or_reusable_job_is_rejected(self):
        for job in ({'uses': './.github/workflows/windows-installer-candidate.yml'},
                    {'runs-on': 'windows-latest', 'needs': 'closed-pilot', 'steps': []}):
            changed = copy.deepcopy(self.value)
            changed['jobs']['continuation'] = job
            self.assertIn('single_build_job', inspect_proposal(changed))

    def test_persistent_runner_and_environment_change_are_rejected(self):
        self.job['runs-on'] = ['self-hosted', 'Windows', 'X64']
        self.assertIn('isolated_private_environment_proposal', inspect_proposal(self.value))

    def test_unpinned_actions_and_symbolic_checkout_are_rejected(self):
        checkout = next(s for s in self.steps if s.get('uses', '').startswith('actions/checkout@'))
        checkout['uses'] = 'actions/checkout@v7.0.1'
        checkout['with']['ref'] = 'main'
        checkout['with']['persist-credentials'] = True
        problems = inspect_proposal(self.value)
        self.assertIn('only_pinned_setup_actions_no_artifact_or_cache', problems)
        self.assertIn('exact_source_without_credentials', problems)

    def test_public_execution_guard_and_full_revision_checks_must_remain(self):
        guard = next(s for s in self.steps if 'REPOSITORY_PRIVATE' in s.get('env', {}))
        guard['run'] = 'Write-Host OK'
        self.assertIn('reject_public_control_plane', inspect_proposal(self.value))
        self.assertIn('exact_revision_and_public_digests', inspect_proposal(self.value))

    def test_approval_boolean_defaults_credentials_and_urls_are_not_inputs(self):
        for name in ('approved', 'token', 'private_key', 'upload_url', 'command', 'installer_path'):
            with self.subTest(name=name):
                changed = copy.deepcopy(self.value)
                changed['on']['workflow_dispatch']['inputs'][name] = {'type': 'string', 'required': True}
                self.assertIn('untrusted_selectors_only', inspect_proposal(changed))
        self.value['on']['workflow_dispatch']['inputs']['source_revision']['default'] = 'main'
        self.assertIn('untrusted_selectors_only', inspect_proposal(self.value))

    def test_dispatch_interpolation_cannot_become_shell_code(self):
        self.steps[1]['run'] += '\nWrite-Host "${{ inputs.source_revision }}"'
        self.assertIn('no_dispatch_shell_interpolation', inspect_proposal(self.value))

    def test_customer_and_source_override_flags_are_rejected(self):
        for flag in ('--customer-release', '--allow-dirty-preflight', '--allow-arm64-vm-preflight', '--source-commit'):
            with self.subTest(flag=flag):
                changed = copy.deepcopy(self.value)
                changed['jobs']['closed-pilot']['steps'].append({'run': 'python example.py ' + flag})
                self.assertIn('no_customer_or_source_override', inspect_proposal(changed))

    def test_old_customer_manifest_does_not_validate_closed_build(self):
        evidence = next(s for s in self.steps if 'RC_MANIFEST.json' in s.get('run', ''))
        evidence['run'] = evidence['run'].replace('RC_MANIFEST.json', 'WINDOWS_MANIFEST.json')
        self.assertIn('non_customer_manifest', inspect_proposal(self.value))

    def test_zero_exit_code_never_substitutes_for_hold_evidence(self):
        evidence = next(s for s in self.steps if 'RC_MANIFEST.json' in s.get('run', ''))
        evidence['run'] = 'Write-Host OK'
        self.assertIn('hold_manifest_bound_to_source', inspect_proposal(self.value))

    def test_install_network_publish_and_updater_commands_are_rejected(self):
        for command in ('Start-Process app.exe', 'Start-Service collector', 'gh release create v5.3',
                        'Invoke-WebRequest https://example.invalid', 'gh workflow run installer',
                        'tools/lab/windows_unified_install_lab.ps1', 'TRUSTED_POLICY_SHA256=example'):
            with self.subTest(command=command):
                changed = copy.deepcopy(self.value)
                changed['jobs']['closed-pilot']['steps'].append({'run': command})
                self.assertIn('no_install_publish_or_update_continuation', inspect_proposal(changed))

    def test_cancel_and_continue_on_error_cannot_skip_admission(self):
        self.value['concurrency']['cancel-in-progress'] = True
        self.steps[0]['continue-on-error'] = True
        problems = inspect_proposal(self.value)
        self.assertIn('serialized_no_mid_build_cancellation', problems)
        self.assertIn('no_error_bypass', problems)

    def test_build_commands_reuse_real_flags_and_preflight_without_customer_profile(self):
        scripts = '\n'.join(s.get('run', '') for s in self.steps)
        commands = [line for line in scripts.splitlines() if line.startswith('python -m tools.build_windows_rc ')]
        source = (ROOT/'source/tools/build_windows_rc.py').read_text(encoding='utf8')
        for flag in ('--closed-update-pilot', '--unified', '--virtualized', '--preflight-only', '--iscc', '--output'):
            self.assertIn(flag, source)
        self.assertEqual(len(commands), 2)
        self.assertIn('--preflight-only', commands[0])
        self.assertNotIn('--preflight-only', commands[1])
        self.assertIn('"RC_MANIFEST.json"', source)
        self.assertIn('manifest["release_decision"] = "HOLD"', source)

    def test_source_schema_runtime_signing_and_actual_workflows_are_unchanged(self):
        paths = ['source', 'packaging/windows', 'web', 'tools/issuer', 'tools/lab', 'tools/updates',
                 '.github/workflows', '.python-version', '.node-version', 'LICENSE']
        inventory = subprocess.check_output(['git', 'ls-tree', '-r', 'HEAD', '--', *paths], cwd=ROOT)
        self.assertEqual(hashlib.sha256(inventory).hexdigest(), PROTECTED_INVENTORY_SHA256)
        result = subprocess.run(['git', 'diff', '--exit-code', 'HEAD', '--', *paths], cwd=ROOT,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, 'Protected source/workflow changed: ' + result.stderr)

    def test_no_example_registered_as_actual_workflow(self):
        for path in (ROOT/'.github/workflows').glob('*'):
            if path.suffix in {'.yml', '.yaml'}:
                self.assertNotIn('closed-pilot-build-only', path.read_text(encoding='utf8'))

    def test_all_action_refs_are_exact_full_immutable_hashes(self):
        for action in PINS:
            self.assertRegex(action, re.compile(r'\Aactions/[a-z-]+@[0-9a-f]{40}\Z'))


if __name__ == '__main__':
    unittest.main()
