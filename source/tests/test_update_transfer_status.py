"""Local receiver retry/reopen through Settings; no network transfer or apply."""
from pathlib import Path

import pytest
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QWidget
from types import SimpleNamespace

import database
from i18n import set_language
from services import update_service as updates
from test_update_receipt_admission import receiver as receiver, panel_for, click
from test_update_test_ring import ring, snapshot


class InterruptedRead:
    def __init__(self, stream, kind):
        self.stream, self.kind, self.first = stream, kind, True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def read(self, size):
        if self.first:
            self.first = False
            return self.stream.read(max(1, size // 2))
        if self.kind == 'eof':
            return b''
        raise OSError('synthetic interrupted local copy')


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('kind', ['eof', 'io_error'])
def test_interrupted_copy_reopen_and_complete_retry_use_one_backup_and_no_apply(
    receiver, monkeypatch, tmp_path, language, kind
):
    set_language(language)
    database.set_cfg('uat.update.pages', '10')
    manager = receiver.manager
    artifact = manager.policy.manifest.parent / updates._filename({'version': ring.TARGET})
    original_inputs = snapshot(receiver.root)
    original_db = manager.database.read_bytes()
    path_open, backup = Path.open, updates.backup_database
    fault, verified, interrupted, backups, applied = [kind], [False], [], [], []
    publisher_check = ring.check_test_publisher

    def publisher(path, fingerprint):
        if path == artifact:
            verified[0] = False
        publisher_check(path, fingerprint)
        if path == artifact:
            verified[0] = True

    def opened(path, *args, **kwargs):
        stream = path_open(path, *args, **kwargs)
        mode = args[0] if args else kwargs.get('mode', 'r')
        if path == artifact and mode == 'rb' and fault[0] and verified[0]:
            # Digest AND synthetic publisher check completed on real bytes.
            # Inject only the subsequent source-copy read, not verification.
            verified[0] = False
            interrupted.append(True)
            return InterruptedRead(stream, fault[0])
        return stream

    def snapshot_after_complete(*args, **kwargs):
        assert fault[0] is None, 'incomplete copy reached backup'
        backups.append(True)
        return backup(*args, **kwargs)

    monkeypatch.setattr(Path, 'open', opened)
    monkeypatch.setattr(ring, 'check_test_publisher', publisher)
    monkeypatch.setattr(updates, 'backup_database', snapshot_after_complete)
    monkeypatch.setattr(updates.UpdateManager, 'apply', lambda *a, **k: applied.append(True))
    for launch in range(2):
        panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path / f'launch-{launch}')
        try:
            expected = 'incomplete_artifact' if kind == 'eof' else 'failed'
            assert click(panel) == [expected, False]
            assert not backups and not applied and not manager.ready.exists()
            assert not list(manager.root.rglob('*'))  # No prepared/pending/backup files.
            assert manager.database.read_bytes() == original_db
            assert snapshot(receiver.root) == original_inputs
            assert len(interrupted) == launch + 1
            assert database.get_cfg('uat.update.pages') == '10'
            assert managers[-1].current == ring.CURRENT
            assert ('ลองตรวจอีกครั้ง' if language == 'th' else 'Check again') in panel.status.text()
            if launch == 1:
                fault[0] = None
                assert click(panel) == ['5.3.1', True]
                prepared = snapshot(manager.ready)
                assert len(backups) == 1 and not applied
                assert click(panel) == ['5.3.1', True]
                assert snapshot(manager.ready) == prepared and len(backups) == 1
                assert managers[-1].current == ring.CURRENT
                assert manager.database.read_bytes() == original_db
        finally:
            panel.close()


@pytest.mark.parametrize('language', ['th', 'en'])
def test_same_not_newer_package_after_settings_reopen_requests_new_approval(
    receiver, monkeypatch, tmp_path, language
):
    from ui import update_panel
    set_language(language)
    before = receiver.manager.database.read_bytes(), snapshot(receiver.root)
    monkeypatch.setattr(updates, 'backup_database', lambda *a, **k: pytest.fail('obsolete package reached backup'))
    for launch in range(2):
        panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path / f'current-{launch}')
        factory = update_panel.UpdateManager
        def current_version(*args):
            result = factory(*args)
            result.current = ring.TARGET  # Synthetic installed-version input; no promotion.
            return result
        monkeypatch.setattr(update_panel, 'UpdateManager', current_version)
        try:
            assert click(panel) == ['expired_or_not_newer', False]
            assert not receiver.manager.root.exists()
            assert (receiver.manager.database.read_bytes(), snapshot(receiver.root)) == before
            assert managers[-1].current == ring.TARGET
            assert ('รุ่นที่ใหม่กว่า' if language == 'th' else 'newer approved release') in panel.status.text()
            assert ('ลองตรวจอีกครั้ง' if language == 'th' else 'Check again') not in panel.status.text()
        finally:
            panel.close()


def test_actual_automatic_timer_rejects_same_partial_local_file_without_preparation(receiver, monkeypatch, tmp_path):
    """Timer diagnostics only; no shipped connection to the Settings status is implied."""
    from ui import update_panel
    manager = receiver.manager
    artifact = manager.policy.manifest.parent / updates._filename({'version': ring.TARGET})
    artifact.write_bytes(artifact.read_bytes()[:20])
    before = manager.database.read_bytes(), snapshot(receiver.root)
    panel, managers, _ = panel_for(receiver, monkeypatch, tmp_path)
    monkeypatch.setattr(updates, 'backup_database', lambda *a, **k: pytest.fail('partial local file reached backup'))
    window = QWidget()
    window.registration = SimpleNamespace(snapshot=lambda: {'mode': 'online'})
    update_panel.start_automatic_checks(window)
    timer = window._approved_release_timer
    completed = QSignalSpy(timer.parent().completed)
    try:
        if not completed:
            assert completed.wait(10000)
        timer.timeout.emit()  # Deterministic next scheduled poll, same bytes.
        if len(completed) < 2:
            assert completed.wait(10000)
        assert [list(item) for item in completed] == [['artifact_digest_mismatch', False]] * 2
        assert len(managers) == 2 and all(m.current == ring.CURRENT for m in managers)
        assert not manager.root.exists()
        assert (manager.database.read_bytes(), snapshot(receiver.root)) == before
    finally:
        timer.stop()
        window.close()
        panel.close()
