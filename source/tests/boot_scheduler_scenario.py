"""Child process for synthetic unattended boot/restart tests. No live endpoints."""
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
import secrets
import sys

from PyQt6.QtCore import QTimer

from komi_snmp_profiler import credential_store
from komi_snmp_profiler.models import WebCounterValue
from services import background_agent, device_config, v5_2_runtime, windows_boot_collector as boot
from services.registration_vault import SessionRegistrationSecretStore, installation_token_reference
from test_background_polling import FakeProbe, FakeReader


@dataclass(frozen=True)
class Round:
    started: str
    meter: int | None = None
    observed: str | None = None
    snmp_available: bool = True

    def clock(self):
        return datetime.fromisoformat(self.started + "+07:00")


ROUNDS = {
    "midnight": [
        Round("2026-12-04T23:40", 100),
        Round("2026-12-04T23:50", 104),
        Round("2026-12-04T23:59", 107, "2026-12-05T00:01"),
        Round("2026-12-05T17:10", 109),
    ],
    "restart": [
        Round("2026-12-06T00:01", snmp_available=False),
        Round("2026-12-06T00:06", 112, snmp_available=False),
        Round("2026-12-06T17:10", 115),
    ],
    "seal": [Round("2026-12-07T00:01")],
}


class SyntheticProbe(FakeProbe):
    def read(self, host):
        if not current.snmp_available:
            raise TimeoutError("Synthetic SNMP outage")
        result = super().read(host)
        return replace(result, total=current.meter, total_candidates=((result.total_oid, current.meter),))


class SyntheticReader(FakeReader):
    def read(self, host):
        if current.meter is None:
            raise TimeoutError("Synthetic Web outage")
        result = super().read(host)
        observed = datetime.fromisoformat(current.observed + "+07:00") if current.observed else current.clock()
        # Complete, internally consistent B&W-only readings exercise posted
        # report quantities, rather than a deliberately held total-only row.
        def fields(total):
            return {'total.total': total, 'print.total': total, 'print.bw_total': total,
                'print.bw_large': 0, 'print.full_color_total': 0, 'print.full_color_large': 0,
                'copy.total': 0, 'copy.bw_total': 0, 'copy.bw_large': 0,
                'copy.full_color_total': 0, 'copy.full_color_large': 0,
                'paper.bw.a4': total, 'paper.bw.a3': 0, 'paper.full_color.a4': 0,
                'paper.full_color.a3': 0, 'scan_fax.document_read_total': 0}
        counters = tuple(WebCounterValue('counter.' + prefix + field, field, value,
            kind or 'Device', 'fixture.' + prefix + field,
            subject_type=kind or None, subject_id='1' if kind else None,
            subject_name='User 1' if kind else None)
            for kind, prefix, total in (('', '', current.meter), ('user', 'user.', current.meter - 90))
            for field, value in fields(total).items())
        return replace(result, collected_at=observed.astimezone(UTC).isoformat(), counters=counters)


class PrinterVault:
    def load(self, reference):
        return credential_store.AdminCredential(password=secrets.token_urlsafe(20))


class LabAgent(background_agent.BackgroundAgent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.polling.probe = SyntheticProbe()
        self.polling.reader = SyntheticReader()
        self.polling.clock = lambda: current.clock()
        self.polling.device_updated.connect(self.next_round)

    def start(self):
        if phase == "seal":
            # Seal only after the real Agent startup status gate has allowed
            # scheduler activation/rollover, not while its probe is pending.
            self.registration.status_changed.connect(self.seal_when_ready)
        super().start()
        # Completion is signal-driven. This is only a failure watchdog; parallel
        # hosted Windows disk/event-loop work can exceed the old 8-second cap.
        QTimer.singleShot(60000, self.stop)

    def seal_when_ready(self, _status):
        if not self.polling.is_paused:
            QTimer.singleShot(0, self.finish)

    def next_round(self, slot):
        global current
        next_round = next(rounds, None)
        if next_round is None:
            QTimer.singleShot(0, self.finish)
        else:
            current = next_round
            QTimer.singleShot(0, self.polling.tick)

    def finish(self):
        print(f"finished {phase}", flush=True)
        self.stop()


if __name__ == "__main__":
    from services import collector_activation
    collector_activation.collection_permitted = lambda: True  # Explicit fake authority in isolated child.
    path, owner_sid, phase = sys.argv[1:]
    rounds = iter(ROUNDS[phase])
    current = next(rounds)
    boot.current_user_sid = lambda: owner_sid
    credential_store.platform_credential_store = device_config.platform_credential_store = PrinterVault
    registration_vault = SessionRegistrationSecretStore()
    registration_vault.save(installation_token_reference("55555555-5555-4555-8555-555555555555"), secrets.token_urlsafe(32))
    v5_2_runtime.platform_registration_secret_store = lambda: registration_vault
    background_agent.V52ContractClient = lambda config: None  # Host disconnected, locally registered.
    if sys.platform != "win32":
        # Cloud blocks local listeners. Native Windows exercises the real server.
        class NoSocketServer(background_agent.QLocalServer):
            def listen(self, name):
                return True
        background_agent.QLocalServer = NoSocketServer
    background_agent.BackgroundAgent = LabAgent
    raise SystemExit(boot.main(["--run", "--database", str(Path(path)), "--owner-sid", owner_sid]))
