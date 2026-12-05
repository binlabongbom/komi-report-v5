"""Executable handoff contract oracle using inert local fixtures ONLY.

No production adapter exists. These in-memory observations are not signed
approvals, an input format, Authenticode evidence or permission to deliver.
The unittest entry point accepts no artifact/evidence/credential arguments.
"""
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'source'))
from tools.release_evidence import sha256_file

AT = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)  # Explicit synthetic clock.
SOURCE = 'f6bdf0e6910328917c0f13524f4383fda2d85a35'
UNSIGNED = b'KOMI CLOSED PILOT HANDOFF INERT FIXTURE v1\npre-sign-byte-state\n'
FINAL = UNSIGNED + b'POST-SIGN BYTE CHANGE FIXTURE ONLY; NO SIGNATURE\n'
FRESHNESS = timedelta(minutes=15)  # Fixture assumption, not production policy.


@dataclass(frozen=True)
class ExpectedFixture:
    revision: str
    manifest_sha256: str
    final_sha256: str
    final_bytes: int
    destination: str = 'fixture-private-destination'
    audience: str = 'fixture-reviewers'
    acl_revision: str = 'fixture-acl-1'
    recipients: tuple = ('fixture-reader-a', 'fixture-reader-b')


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'))+'\n').encode('utf8')


def _identity(expected):
    return {'source_commit': expected.revision, 'manifest_sha256': expected.manifest_sha256,
            'artifact_sha256': expected.final_sha256, 'artifact_bytes': expected.final_bytes}


def _observations(expected):
    join = {**_identity(expected), 'destination': expected.destination,
            'audience': expected.audience, 'acl_revision': expected.acl_revision,
            'visibility': 'private',
            'observed_at': AT-timedelta(minutes=1), 'expires_at': AT+timedelta(minutes=9)}
    return {
        'post_sign': {**_identity(expected), 'stage': 'inert-post-sign-byte-state'},
        'destination': {**join, 'unauthenticated_denied': True,
                        'authenticated_nonmember_denied': True,
                        'authorized_download_sha256': expected.final_sha256},
        'recipients': {**join, 'members': list(expected.recipients), 'membership_observed': True},
    }


def _make_fixture(root):
    """Only test-created .fixture bytes; never build or sign an executable."""
    artifact = root/'final-payload.fixture'
    artifact.write_bytes(FINAL)
    manifest = {'artifact': artifact.name, 'artifact_sha256': hashlib.sha256(FINAL).hexdigest(),
                'source_commit': SOURCE, 'source_state': 'clean', 'version': '5.3.0',
                'release_profile': 'closed-update-pilot', 'release_decision': 'HOLD',
                'production_go': False, 'signing': 'fixture-only-no-Authenticode'}
    raw = _json_bytes(manifest)
    (root/'RC_MANIFEST.json').write_bytes(raw)
    expected = ExpectedFixture(SOURCE, hashlib.sha256(raw).hexdigest(),
                               hashlib.sha256(FINAL).hexdigest(), len(FINAL))
    return expected, _observations(expected)


def _fresh(record, at):
    observed, expires = record.get('observed_at'), record.get('expires_at')
    if not all(isinstance(t, datetime) and t.utcoffset() is not None for t in (observed, expires, at)):
        return False
    return observed <= at < expires <= observed+FRESHNESS


def _assess_fixture(root, expected, observations, at=AT):
    """Test oracle only; positive consistency ALWAYS leaves delivery on HOLD."""
    errors = set()
    path = root/'final-payload.fixture'  # Never use a path supplied by manifest.
    manifest_path = root/'RC_MANIFEST.json'
    actual = None
    try:
        for item in (root, path, manifest_path):
            info = item.lstat()
            if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                    or (item != root and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))):
                raise ValueError('ordinary_test_fixture_required')
        before = path.stat()
        if not 0 < before.st_size <= 4096 or not 0 < manifest_path.stat().st_size <= 4096:
            raise ValueError('bounded_test_fixture_required')
        # Reuse the actual build evidence hasher; do not hash a recorded digest.
        actual = sha256_file(path)
        after = path.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            errors.add('final_file_changed_during_check')
        if actual != expected.final_sha256 or after.st_size != expected.final_bytes:
            errors.add('final_file_mismatch')
        raw = manifest_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected.manifest_sha256:
            errors.add('manifest_bytes_mismatch')
        manifest = json.loads(raw)
        fields = {'artifact': path.name, 'artifact_sha256': actual, 'source_commit': expected.revision,
                  'source_state': 'clean', 'version': '5.3.0', 'release_profile': 'closed-update-pilot',
                  'release_decision': 'HOLD', 'signing': 'fixture-only-no-Authenticode'}
        if (not isinstance(manifest, dict) or any(manifest.get(k) != v for k, v in fields.items())
                or manifest.get('production_go') is not False):
            errors.add('manifest_identity_mismatch')
    except (OSError, ValueError, TypeError):
        errors.add('fixture_file_unavailable_or_invalid')

    identity = _identity(expected)
    post = observations.get('post_sign')
    if not isinstance(post, dict):
        errors.add('post_sign_observation_unavailable')
    elif post != {**identity, 'stage': 'inert-post-sign-byte-state'} or type(post.get('artifact_bytes')) is not int:
        errors.add('post_sign_observation_mismatch')

    for role in ('destination', 'recipients'):
        record = observations.get(role)
        if not isinstance(record, dict):
            errors.add(role+'_evidence_unavailable')
            continue
        required = {**identity, 'destination': expected.destination, 'audience': expected.audience,
                    'acl_revision': expected.acl_revision}
        if (any(record.get(k) != v for k, v in required.items())
                or type(record.get('artifact_bytes')) is not int):
            errors.add(role+'_join_mismatch')
        if not _fresh(record, at):
            errors.add(role+'_evidence_not_current')
        if record.get('visibility') != 'private':
            errors.add(role+'_not_private')
        if role == 'destination':
            if any(record.get(k) is not True for k in ('unauthenticated_denied', 'authenticated_nonmember_denied')):
                errors.add('destination_access_unverified')
            if record.get('authorized_download_sha256') != actual:
                errors.add('authorized_download_mismatch')
        else:
            members = record.get('members')
            if (not isinstance(members, list) or not all(isinstance(m, str) for m in members)
                    or sorted(members) != list(expected.recipients) or record.get('membership_observed') is not True):
                errors.add('recipient_set_unverified')
    return {'fixture_consistent': not errors, 'errors': sorted(errors), 'decision': 'HOLD',
            'delivery_authorized': False, 'authenticode_verified': False, 'uploaded': False}


class ClosedPilotHandoffMatrix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='komi-handoff-matrix-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.expected, self.observations = _make_fixture(self.root)
        self.artifact = self.root/'final-payload.fixture'
        self.manifest = self.root/'RC_MANIFEST.json'

    def assess(self, code=None, at=AT):
        before = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        result = _assess_fixture(self.root, self.expected, self.observations, at)
        after = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        self.assertEqual(before, after, 'Assessment must not rewrite evidence')
        self.assertEqual(result['decision'], 'HOLD')
        self.assertFalse(result['delivery_authorized'])
        self.assertFalse(result['authenticode_verified'])
        self.assertFalse(result['uploaded'])
        if code is None:
            self.assertTrue(result['fixture_consistent'], result['errors'])
        else:
            self.assertFalse(result['fixture_consistent'])
            self.assertIn(code, result['errors'])
        return result

    def update_manifest(self, **changes):
        body = json.loads(self.manifest.read_bytes())
        body.update(changes)
        self.manifest.write_bytes(_json_bytes(body))

    def test_final_fixture_hash_and_join_are_consistent_but_never_authorized(self):
        self.assertNotEqual(hashlib.sha256(UNSIGNED).hexdigest(), self.expected.final_sha256)
        self.assertEqual(sha256_file(self.artifact), hashlib.sha256(FINAL).hexdigest())
        self.assertFalse(self.artifact.read_bytes().startswith(b'MZ'))
        self.assess()
        self.assess()  # Repeated review neither increments nor promotes anything.

    def test_pre_sign_hash_is_not_final_file_hash(self):
        self.update_manifest(artifact_sha256=hashlib.sha256(UNSIGNED).hexdigest())
        self.assess('manifest_identity_mismatch')

    def test_missing_final_file_or_manifest_never_produces_a_consistent_result(self):
        for path in (self.artifact, self.manifest):
            with self.subTest(file=path.name):
                original = path.read_bytes()
                path.unlink()
                self.assess('fixture_file_unavailable_or_invalid')
                path.write_bytes(original)

    def test_rebound_manifest_and_observations_do_not_override_fixed_expectation(self):
        changed = FINAL[:-1]+b'!'
        self.artifact.write_bytes(changed)
        digest = hashlib.sha256(changed).hexdigest()
        self.update_manifest(artifact_sha256=digest)
        raw_digest = hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        for record in self.observations.values():
            record.update(artifact_sha256=digest, manifest_sha256=raw_digest)
        self.observations['destination']['authorized_download_sha256'] = digest
        self.assess('final_file_mismatch')

    def test_change_after_success_requires_a_new_final_check(self):
        self.assess()
        self.artifact.write_bytes(FINAL+b'changed-after-review')
        self.assess('final_file_mismatch')

    def test_change_during_hash_is_not_a_stable_observation(self):
        original_hasher = sha256_file
        def change(path):
            digest = original_hasher(path)
            path.write_bytes(FINAL+b'changed-during-hash')
            return digest
        with patch(__name__+'.sha256_file', side_effect=change):
            result = _assess_fixture(self.root, self.expected, self.observations)
        self.assertIn('final_file_changed_during_check', result['errors'])
        self.assertFalse(result['fixture_consistent'])

    def test_source_revision_cannot_be_a_branch_short_sha_or_other_commit(self):
        for revision in ('main', SOURCE[:8], 'a'*40, SOURCE.upper(), None):
            with self.subTest(revision=revision):
                self.update_manifest(source_commit=revision)
                self.assess('manifest_identity_mismatch')

    def test_every_observation_joins_exact_revision_manifest_and_final_bytes(self):
        original = copy.deepcopy(self.observations)
        changes = {'source_commit': 'a'*40, 'manifest_sha256': 'b'*64,
                   'artifact_sha256': 'c'*64, 'artifact_bytes': True}
        for role in original:
            for field, value in changes.items():
                with self.subTest(role=role, field=field):
                    self.observations = copy.deepcopy(original)
                    self.observations[role][field] = value
                    self.assess('post_sign_observation_mismatch' if role == 'post_sign' else role+'_join_mismatch')

    def test_semantically_equal_manifest_bytes_still_need_new_pinned_review(self):
        self.manifest.write_text(json.dumps(json.loads(self.manifest.read_bytes()), indent=2), encoding='utf8')
        self.assess('manifest_bytes_mismatch')

    def test_manifest_cannot_promote_switch_profile_or_select_another_file(self):
        original = self.manifest.read_bytes()
        for field, value in (('production_go', True), ('production_go', 0), ('release_decision', 'GO'),
                             ('release_profile', 'customer-production-behavior'), ('version', '5.3.1'),
                             ('artifact', '../unrelated-file'), ('source_state', 'dirty')):
            with self.subTest(field=field, value=value):
                self.manifest.write_bytes(original)
                self.update_manifest(**{field: value})
                self.assess('manifest_identity_mismatch')

    def test_missing_evidence_never_assumes_a_private_destination_or_recipient(self):
        for role in ('post_sign', 'destination', 'recipients'):
            with self.subTest(role=role):
                original = self.observations.pop(role)
                self.assess('post_sign_observation_unavailable' if role == 'post_sign' else role+'_evidence_unavailable')
                self.observations[role] = original

    def test_unknown_and_public_destination_labels_are_rejected(self):
        for visibility in ('public', 'internal', '', None, True):
            with self.subTest(visibility=visibility):
                self.observations['destination']['visibility'] = visibility
                self.assess('destination_not_private')

    def test_recipient_evidence_cannot_be_public_or_have_unknown_visibility(self):
        for visibility in ('public', 'internal', '', None, True):
            with self.subTest(visibility=visibility):
                self.observations['recipients']['visibility'] = visibility
                self.assess('recipients_not_private')

    def test_private_label_without_authenticated_nonmember_denial_is_insufficient(self):
        for field in ('unauthenticated_denied', 'authenticated_nonmember_denied'):
            for value in (None, False, 1, 'true'):
                with self.subTest(field=field, value=value):
                    original = self.observations['destination'][field]
                    self.observations['destination'][field] = value
                    self.assess('destination_access_unverified')
                    self.observations['destination'][field] = original

    def test_recipient_evidence_is_exact_and_not_a_subset_superset_or_assertion(self):
        original = copy.deepcopy(self.observations['recipients'])
        for members in (None, [], ['fixture-reader-a'], ['fixture-reader-a', 'fixture-reader-b', 'extra'],
                        ['fixture-reader-a', 'fixture-reader-a'], ['fixture-reader-a', 1]):
            with self.subTest(members=members):
                self.observations['recipients'] = {**original, 'members': members}
                self.assess('recipient_set_unverified')
        self.observations['recipients'] = {**original, 'membership_observed': 1}
        self.assess('recipient_set_unverified')

    def test_mixed_destination_audience_or_acl_revision_is_rejected(self):
        original = copy.deepcopy(self.observations)
        for role in ('destination', 'recipients'):
            for field in ('destination', 'audience', 'acl_revision'):
                with self.subTest(role=role, field=field):
                    self.observations = copy.deepcopy(original)
                    self.observations[role][field] = 'different-fixture-scope'
                    self.assess(role+'_join_mismatch')

    def test_authorized_download_must_match_final_bytes_not_pre_sign_file(self):
        for digest in (None, hashlib.sha256(UNSIGNED).hexdigest(), 'a'*64):
            with self.subTest(digest=digest):
                self.observations['destination']['authorized_download_sha256'] = digest
                self.assess('authorized_download_mismatch')

    def test_evidence_is_current_at_both_boundaries_with_bounded_fixture_lifetime(self):
        original = copy.deepcopy(self.observations)
        for role in ('destination', 'recipients'):
            for changes in ({'expires_at': AT}, {'observed_at': AT+timedelta(seconds=1)},
                            {'expires_at': AT+timedelta(days=1)}, {'observed_at': AT.replace(tzinfo=None)},
                            {'expires_at': None}):
                with self.subTest(role=role, changes=changes):
                    self.observations = copy.deepcopy(original)
                    self.observations[role].update(changes)
                    self.assess(role+'_evidence_not_current')
        self.observations = original
        self.assess(at=AT-timedelta(minutes=1))  # Inclusive observation instant.
        self.assess('destination_evidence_not_current', at=AT+timedelta(minutes=9))  # Exclusive expiry.

    def test_naive_review_clock_cannot_establish_fresh_access_evidence(self):
        self.assess('destination_evidence_not_current', at=AT.replace(tzinfo=None))

    def test_genuine_signature_cannot_be_inferred_from_a_fixture_observation(self):
        self.observations['post_sign']['stage'] = 'Authenticode-Valid'
        self.assess('post_sign_observation_mismatch')

    def test_fixture_hasher_is_reused_from_build_evidence(self):
        self.assertEqual(sha256_file.__module__, 'tools.release_evidence')


if __name__ == '__main__':
    unittest.main()
