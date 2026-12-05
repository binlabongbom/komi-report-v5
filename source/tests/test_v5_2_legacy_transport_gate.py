from __future__ import annotations

from PyQt6.QtCore import QCoreApplication
import pytest

from services.registration_worker import RegistrationCoordinator


class FakeRepository:
    def __init__(self) -> None:
        self.retries = 0

    def manual_retry(self):
        self.retries += 1
        return 1


class FakeProcessor:
    def __init__(self) -> None:
        self.repository = FakeRepository()
        self.recovered = 0
        self.runs = 0

    def recover_after_restart(self):
        self.recovered += 1

    def run_once(self):
        self.runs += 1


@pytest.mark.parametrize("version", ["5.2.17", "5.3.0", "5.3.17"])
def test_v5_2_runtime_cannot_start_or_retry_legacy_production_registration_transport(monkeypatch, version):
    monkeypatch.setattr("services.registration_worker.APP_VERSION", version)
    _app = QCoreApplication.instance() or QCoreApplication([])
    processor = FakeProcessor()
    coordinator = RegistrationCoordinator(processor)  # type: ignore[arg-type]

    try:
        # Fail before dispatch if the version gate regresses, so the failure
        # remains an assertion rather than a late Qt callback after destruction.
        assert coordinator.legacy_transport_enabled is False
        coordinator.start()
        coordinator.tick()
        retried = coordinator.retry_now()

        assert coordinator.timer.isActive() is False
        assert processor.recovered == 0
        assert processor.runs == 0
        assert processor.repository.retries == 0
        assert retried == 0
    finally:
        coordinator.stop()
