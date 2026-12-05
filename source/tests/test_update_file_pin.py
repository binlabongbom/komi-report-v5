"""Read-only Windows handles over inert bytes; no installer/process invocation."""
from concurrent.futures import CancelledError
from dataclasses import replace
import hashlib
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from services.update_coordinator import ApplyCoordinator, ApplyReview
from services import update_service as updates
from test_update_coordinator import scenario as scenario, receiver as receiver, _database_digest

_SPEC = importlib.util.spec_from_file_location('update_file_pin_lab',
    Path(__file__).resolve().parents[2] / 'tools/lab/update_file_pin.py')
pin = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = pin
_SPEC.loader.exec_module(pin)


RAW = b'Synthetic read-only package witness\n' * 100
REVIEW = ApplyReview('a' * 64, 'b' * 64, hashlib.sha256(RAW).hexdigest(),
                    'c' * 64, 'd' * 40, '5.3.0', '5.3.1')
WINDOWS = pytest.mark.skipif(sys.platform != 'win32', reason='Actual Windows read-only share handles required')


@pytest.mark.parametrize('review,size', [
    (None, len(RAW)), ({'artifact_sha256': REVIEW.artifact_sha256}, len(RAW)),
    (replace(REVIEW, artifact_sha256='../outside'), len(RAW)),
    (replace(REVIEW, receipt_sha256=''), len(RAW)),
    (replace(REVIEW, policy_sha256='A' * 64), len(RAW)),
    (replace(REVIEW, source_commit='not-a-revision'), len(RAW)),
    (REVIEW, False), (REVIEW, 0), (REVIEW, -1), (REVIEW, 1.0), (REVIEW, 4 * 1024**3 + 1),
])
def test_malformed_request_refuses_before_any_native_or_file_access(monkeypatch, review, size):
    def unexpected():
        pytest.fail('Invalid request reached native/file access')
    monkeypatch.setattr(pin, '_Windows', unexpected)
    with pytest.raises(pin.PinRefused, match='invalid_review_or_size'):
        with pin.pin_readonly_package('unused', review, size):
            pytest.fail('Invalid request handed off')


def test_import_never_provisions_policy_or_native_apply():
    assert updates.TRUSTED_POLICY_SHA256 is None and updates.configured_policy() is None
    with pytest.raises(updates.UpdateBlocked, match='native_coordinator_unavailable'):
        ApplyCoordinator(None).apply(REVIEW, confirmed=True)
    assert not hasattr(pin, 'subprocess') and not hasattr(pin.BorrowedPackage, 'install')


def test_unsupported_platform_does_not_substitute_a_portable_unlocked_reader(tmp_path, monkeypatch):
    monkeypatch.setattr(pin, 'sys', SimpleNamespace(platform='unsupported'))
    with pytest.raises(pin.PinRefused, match='windows_file_pin_unavailable'):
        with pin.pin_readonly_package(tmp_path, REVIEW, len(RAW)):
            pytest.fail('Unsupported platform handed off')


@pytest.fixture
def cache(tmp_path):
    root = tmp_path / 'synthetic-private-cache'
    root.mkdir()
    leaf = root / (REVIEW.artifact_sha256 + '.artifact')
    leaf.write_bytes(RAW)
    return root, leaf


def assert_released(root, leaf):
    leaf.write_bytes(b'after-disposal')
    moved = root.with_name(root.name + '-moved')
    root.rename(moved)
    moved.rename(root)


@WINDOWS
def test_actual_share_handle_binds_bytes_through_borrowed_read_only_handoff(cache, tmp_path):
    root, leaf = cache
    replacement = tmp_path / 'different-inert.artifact'
    replacement.write_bytes(b'not the reviewed bytes')
    with pin.pin_readonly_package(root, REVIEW, len(RAW)) as package:
        evidence = package.verify_same_bytes()
        assert evidence.review == REVIEW and evidence.digest == hashlib.sha256(RAW).hexdigest()
        assert evidence.file_identity.size == len(RAW) and evidence.file_identity.index != 0
        assert evidence.cache_identity.volume == evidence.file_identity.volume
        assert evidence.production_authorized is False
        assert not any(hasattr(package, name) for name in ('path', 'fileno', 'handle', 'install', 'launch'))
        with pytest.raises(AttributeError):
            package.evidence = replace(evidence, production_authorized=True)
        # Ordinary operations on inert files only. Sharing must refuse them
        # before any write, replacement or delete can change verified bytes.
        with pytest.raises(PermissionError):
            with leaf.open('r+b'):
                pytest.fail('Pinned file admitted a writer')
        with pytest.raises(PermissionError):
            replacement.replace(leaf)
        with pytest.raises(PermissionError):
            leaf.unlink()
        assert package.verify_same_bytes() == evidence
        assert leaf.read_bytes() == RAW and replacement.read_bytes() == b'not the reviewed bytes'
    assert package.closed
    with pytest.raises(pin.PinRefused, match='pin_closed'):
        package.verify_same_bytes()
    assert_released(root, leaf)


@WINDOWS
@pytest.mark.parametrize('error', [OSError, CancelledError, KeyboardInterrupt])
def test_consumer_failure_or_cancellation_invalidates_borrowed_reader_and_disposes(cache, error):
    root, leaf = cache
    with pytest.raises(error):
        with pin.pin_readonly_package(root, REVIEW, len(RAW)) as package:
            assert package.verify_same_bytes().digest == REVIEW.artifact_sha256
            raise error('synthetic callback interruption')
    assert package.closed
    with pytest.raises(pin.PinRefused, match='pin_closed'):
        package.verify_same_bytes()
    assert_released(root, leaf)


@WINDOWS
@pytest.mark.parametrize('mismatch', ['digest', 'size'])
def test_mismatched_bytes_never_reach_handoff_and_release_both_handles(cache, mismatch):
    root, leaf = cache
    if mismatch == 'digest':
        leaf.write_bytes(bytes([RAW[0] ^ 1]) + RAW[1:])
    else:
        leaf.write_bytes(RAW + b'extra')
    with pytest.raises(pin.PinRefused, match='artifact_' + mismatch + '_mismatch'):
        with pin.pin_readonly_package(root, REVIEW, len(RAW)):
            pytest.fail('Unverified file handed off')
    assert_released(root, leaf)


@WINDOWS
def test_preexisting_writer_refuses_pin_instead_of_claiming_immutability(cache):
    root, leaf = cache
    with leaf.open('r+b'):
        with pytest.raises(pin.PinRefused, match='file_open_refused'):
            with pin.pin_readonly_package(root, REVIEW, len(RAW)):
                pytest.fail('Existing writable open was ignored')
    assert_released(root, leaf)


@WINDOWS
@pytest.mark.parametrize('fault', ['identity', 'read'])
def test_native_verification_errors_release_handles_before_handoff(cache, monkeypatch, fault):
    root, leaf = cache
    if fault == 'identity':
        original = pin._Windows.info
        def info(self, handle, *, directory):
            if not directory:
                raise pin.PinRefused('synthetic_identity_unavailable')
            return original(self, handle, directory=directory)
        monkeypatch.setattr(pin._Windows, 'info', info)
    else:
        monkeypatch.setattr(pin._Windows, 'digest', lambda *_: (_ for _ in ()).throw(
            pin.PinRefused('synthetic_read_failed')))
    with pytest.raises(pin.PinRefused, match='synthetic_'):
        with pin.pin_readonly_package(root, REVIEW, len(RAW)):
            pytest.fail('Native read/identity error handed off')
    assert_released(root, leaf)


@WINDOWS
def test_cleanup_fault_still_invalidates_borrower_and_attempts_both_closes(cache, monkeypatch):
    root, leaf = cache
    original, closes = pin._Windows.close, []
    def close(self, handle):
        closes.append(handle)
        original(self, handle)
        if len(closes) == 1:
            raise pin.PinRefused('synthetic_disposal_error_after_close')
    monkeypatch.setattr(pin._Windows, 'close', close)
    with pytest.raises(pin.PinRefused, match='synthetic_disposal_error_after_close'):
        with pin.pin_readonly_package(root, REVIEW, len(RAW)) as package:
            assert not package.closed
    assert len(closes) == len(set(closes)) == 2 and package.closed
    assert_released(root, leaf)


@WINDOWS
def test_matching_file_outside_requested_cache_is_not_adopted(cache, tmp_path):
    root, leaf = cache
    outside = tmp_path / leaf.name
    leaf.replace(outside)
    with pytest.raises(pin.PinRefused, match='file_open_refused'):
        with pin.pin_readonly_package(root, REVIEW, len(RAW)):
            pytest.fail('Outside-cache file was adopted')
    assert outside.read_bytes() == RAW
    assert_released(root, leaf)


@WINDOWS
def test_existing_fake_broker_claim_can_borrow_read_witness_without_native_apply(scenario, tmp_path):
    root = tmp_path / 'inert-review-cache'
    root.mkdir()
    review = scenario.review
    raw = (scenario.manager.ready / updates._filename(scenario.manager._prepared_release())).read_bytes()
    leaf = root / (review.artifact_sha256 + '.artifact')
    leaf.write_bytes(raw)
    before = _database_digest(scenario.manager.database)
    with scenario.broker.claim(review, create=True) as claim:
        with pin.pin_readonly_package(root, review, len(raw)) as package:
            evidence = package.verify_same_bytes()
            assert evidence.review == review and evidence.digest == hashlib.sha256(raw).hexdigest()
            assert evidence.production_authorized is False
            claim.event('read_only_witness_verified')
        assert package.closed
    assert scenario.runtime.stop_calls == scenario.runtime.session.install_calls == 0
    assert scenario.runtime.running == {'collector': True, 'web': False}
    assert not scenario.runtime.hold and not scenario.broker.data['installer_entered']
    assert scenario.broker.phase == 'reserved'
    assert _database_digest(scenario.manager.database) == before
    assert_released(root, leaf)


@WINDOWS
@pytest.mark.parametrize('cache', ['relative-cache', r'\\never-contact.invalid\share\cache'])
def test_nonlocal_cache_syntax_is_refused_before_native_access(monkeypatch, cache):
    monkeypatch.setattr(pin, '_Windows', lambda: pytest.fail('Nonlocal syntax reached native access'))
    with pytest.raises(pin.PinRefused, match='fixed_local_cache_required'):
        with pin.pin_readonly_package(cache, REVIEW, len(RAW)):
            pytest.fail('Nonlocal cache handed off')
