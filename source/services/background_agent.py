"""Lightweight headless runtime used by OS Auto-start.

The default entry point uses QCoreApplication. Optional --tray mode loads only
the small tray surface, never app.py, pages.py, charts, or report views. It owns
scheduled printer collection only while the desktop GUI is closed.
"""

from __future__ import annotations

import hashlib
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

# Diagnostic mode imports definitions only; never construct/start a collector.
if __name__ == "__main__" and "--sqlite-runtime-diagnostic" in sys.argv:
    sys.dont_write_bytecode = True
    from services.sqlite_runtime_diagnostics import entry_main
    raise SystemExit(entry_main("agent"))
else:
    from PyQt6.QtCore import QCoreApplication, QLockFile, QObject, QTimer
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket, QNetworkInformation

    from database import get_cfg, get_db_path, init_db
    from services.background_polling import BackgroundPollingCoordinator
    from services.build_edition import is_offline_edition
    from services.device_config import DeviceConfigRepository
    from services.peer_sync_authorization import PeerSyncAuthorizationError, ensure_pairing_default
    from services.v5_2_client import V52ContractClient, V52RuntimeConfig
    from services.v5_2_runtime import V52RuntimeCoordinator
    from services.web_service import web_service_manager

log = logging.getLogger(__name__)


def _identity(path: Path) -> str:
    canonical = str(path.expanduser().resolve(strict=False))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def agent_server_name(database_path: Path | None = None) -> str:
    path = database_path or Path(get_db_path())
    return f"komi-report-v53-agent-{_identity(path)}"


def agent_lock_path(database_path: Path | None = None) -> Path:
    path = database_path or Path(get_db_path())
    return path.with_suffix(".v53.background-agent.lock")


def desktop_lock_path(database_path: Path | None = None) -> Path:
    path = database_path or Path(get_db_path())
    return path.with_suffix(".v53.instance.lock")


def stop_running_background_agent(database_path: Path | None = None, *, timeout_ms: int = 10_000) -> bool:
    """Return true only when the agent has released ownership.

    The caller must hold the desktop lock to prevent another agent starting.
    An IPC acknowledgement means receipt, not that in-flight reads have ended.
    """

    socket = QLocalSocket()
    socket.connectToServer(agent_server_name(database_path))
    if socket.waitForConnected(350):
        socket.write(b"stop")
        socket.flush()
        socket.waitForBytesWritten(350)
        socket.waitForReadyRead(1_500)
        socket.disconnectFromServer()
    lock = QLockFile(str(agent_lock_path(database_path)))
    lock.setStaleLockTime(30_000)
    if not lock.tryLock(timeout_ms):
        log.warning("background agent still owns the runtime; desktop startup deferred")
        return False
    lock.unlock()
    return True


class BackgroundAgent(QObject):
    """Coordinate collection services without constructing any desktop UI."""

    def __init__(self, server: QLocalServer, parent=None) -> None:
        super().__init__(parent)
        self.server = server
        self.server.newConnection.connect(self._on_connection)
        self.repository = DeviceConfigRepository()
        self.registration = V52RuntimeCoordinator(
            None
            if is_offline_edition()
            else V52ContractClient(
                V52RuntimeConfig(
                    base_url="https://www.dmskm.com",
                    environment="production",
                )
            ),
            device_repository=self.repository,
            # Handoff constructors run while the desktop still owns writes.
            # start() applies edition configuration after that owner drains.
            defer_configuration=True,
            parent=self,
        )
        self.polling = BackgroundPollingCoordinator(repository=self.repository, parent=self)
        self.web_service = web_service_manager()
        self.polling.reading_saved.connect(self.registration.meter_observed)
        applied = getattr(self.polling, 'shared_settings_applied', None)
        if applied is not None:
            applied.connect(self.registration.configuration_changed)
        self._registration_collection_ready = False
        self.registration.status_changed.connect(self._registration_status_changed)
        self._stopping = False
        # Offline registration intentionally has no Host timer. A transient
        # boot-time vault failure must still get another local eligibility
        # check without needing a user session or a network-change signal.
        self._collection_gate_retry = QTimer(self)
        self._collection_gate_retry.setSingleShot(True)
        self._collection_gate_retry.setInterval(30_000)
        self._collection_gate_retry.timeout.connect(self._apply_collection_gate)
        self._network_information = None
        self._last_network_reachability = QNetworkInformation.Reachability.Unknown

    def start(self) -> None:
        # Match Desktop startup: persisted eligibility can be stale while the
        # first status probe is in flight. Its completion opens this gate.
        self._registration_collection_ready = False
        self._collection_gate_retry.stop()
        self.polling.pause("registration_status_pending")
        # The coordinator owns the launch attempt and any existing outbox entry.
        self.registration.start()
        self.polling.start()
        self._install_network_recovery_monitor()
        self._apply_collection_gate()
        if get_cfg("web_service_enabled", "1") != "0":
            try:
                ensure_pairing_default(
                    get_cfg("installation_id", ""),
                    continuous=True,
                )
            except PeerSyncAuthorizationError:
                log.warning("Peer Sync authorization requires local review")
            self.web_service.start()
        log.info("headless background agent started")

    def _install_network_recovery_monitor(self):
        if self._network_information is not None:
            return
        try:
            QNetworkInformation.loadDefaultBackend()
            information = QNetworkInformation.instance()
            if information is not None:
                self._network_information = information
                self._last_network_reachability = information.reachability()
                information.reachabilityChanged.connect(self._network_reachability_changed)
        except (RuntimeError, TypeError):
            log.info("OS network recovery monitor is unavailable for Agent")

    def _network_reachability_changed(self, reachability):
        if self._stopping:
            return
        previous = self._last_network_reachability
        self._last_network_reachability = reachability
        connected = {QNetworkInformation.Reachability.Local,
                     QNetworkInformation.Reachability.Site,
                     QNetworkInformation.Reachability.Online}
        if reachability in connected and previous not in connected:
            self.registration.network_recovered()
            self.polling.network_recovered()

    def _registration_status_changed(self, _status: str) -> None:
        if self._stopping:
            return
        self._registration_collection_ready = True
        self._apply_collection_gate()

    def _apply_collection_gate(self, _status: str = "") -> None:
        if self._stopping:
            self._collection_gate_retry.stop()
            return
        if not self._registration_collection_ready:
            self._collection_gate_retry.stop()
            self.polling.pause("registration_status_pending")
            return
        try:
            eligible, reason = self.registration.usage_eligibility()
        except Exception:
            log.exception("cannot verify registration eligibility for agent polling")
            self.polling.pause("registration_unavailable")
            self._collection_gate_retry.start()
            return
        if eligible:
            self._collection_gate_retry.stop()
            self.polling.resume()
        else:
            self.polling.pause(reason or "registration_ineligible")
            self._collection_gate_retry.start()

    def _on_connection(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is None:
                continue
            # A named-pipe connection can precede its command. Accumulate the
            # four-byte command asynchronously; do not block collection/Qt.
            socket.setProperty("command", b"")
            timer = QTimer(socket)
            timer.setSingleShot(True)
            socket.readyRead.connect(self._on_command)
            timer.timeout.connect(self._on_command)
            timer.start(1000)
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read_command(socket)

    def _on_command(self) -> None:
        # ระบุสายจากสัญญาณ Qt โดยตรง เพื่อรอคำสั่งที่แบ่งมาหลายช่วงได้
        source = self.sender()
        expired = isinstance(source, QTimer)
        client = source.parent() if expired else source
        if isinstance(client, QLocalSocket):
            self._read_command(client, expired=expired)

    def _read_command(self, socket: QLocalSocket, *, expired: bool = False) -> None:
        if socket.property("handled"):
            return
        command = bytes(socket.property("command") or b"") + bytes(socket.read(33))
        socket.setProperty("command", command)
        if not expired and len(command) < 4 and b"stop".startswith(command):
            return
        socket.setProperty("handled", True)
        valid = command == b"stop"
        socket.write(b"ok" if valid else b"error")
        socket.flush()
        socket.disconnectFromServer()
        if valid:
            QTimer.singleShot(0, self.stop)

    def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._collection_gate_retry.stop()
        self.polling.stop()
        self.registration.stop()
        self.web_service.stop()
        self.server.close()
        QLocalServer.removeServer(self.server.serverName())
        log.info("headless background agent stopped")
        QCoreApplication.instance().quit()


def main(
    *, initialize_database: bool = True, startup_check: Callable[[], object] | None = None
) -> int:
    """Start the admitted agent; the internal boot check raises on stale proof.

    It is run read-only under both ownership locks, before initialization or
    agent construction. It is not a configuration, admission or trust override.
    """
    from services.collector_activation import HOLD_REASON, collection_permitted
    if not collection_permitted():
        log.warning(HOLD_REASON)
        return 3
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    with_tray = "--tray" in sys.argv
    if with_tray:
        from PyQt6.QtWidgets import QApplication, QSystemTrayIcon
        application = QApplication(sys.argv)
        application.setQuitOnLastWindowClosed(False)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.error("Agent tray requested but no system tray is available")
            return 2
    else:
        application = QCoreApplication(sys.argv)
    application.setApplicationName("KOMI Report V5.3 Background Agent")
    handoff = None
    if "--handoff" in sys.argv:
        position = sys.argv.index("--handoff")
        # Boot revalidation is a separate entry contract, never a tray handoff.
        if startup_check is not None or not with_tray or position + 1 >= len(sys.argv):
            return 2
        handoff = Path(sys.argv[position + 1])
        if not handoff.is_dir():
            return 2

    # Do not start beside an already-running full desktop.
    desktop_lock = QLockFile(str(desktop_lock_path()))
    desktop_lock.setStaleLockTime(30_000)
    if handoff is None and not desktop_lock.tryLock(0):
        return 0
    lock = QLockFile(str(agent_lock_path()))
    lock.setStaleLockTime(30_000)
    if not lock.tryLock(0):
        if handoff is None:
            desktop_lock.unlock()
        return 0
    # The agent lock remains held during handoff and until all workers finish.
    from services.maintenance_admission import MaintenancePending, require_writer_admission
    try:
        require_writer_admission(get_db_path())
    except MaintenancePending:
        log.warning("database startup held for maintenance recovery")
        lock.unlock()
        if handoff is None:
            desktop_lock.unlock()
        return 3
    # Revalidate the boot entry's read-only proof under both existing locks:
    # configuration/schema/vault readiness may have changed since preflight.
    # Duplicate launches return above without checking or initializing anything.
    # A tray handoff initializes only after the desktop has drained its workers.
    if handoff is None:
        try:
            if startup_check is not None:
                startup_check()
            if initialize_database:
                init_db()
        except BaseException:
            lock.unlock()
            desktop_lock.unlock()
            raise
    # Publish ownership before letting the desktop request takeover.
    if handoff is None:
        desktop_lock.unlock()

    server_name = agent_server_name()
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(server_name):
        lock.unlock()
        return 1

    agent = BackgroundAgent(server)
    tray = None
    if with_tray:
        from ui.agent_tray import AgentTray
        tray = AgentTray(agent.stop, parent=agent)
        from ui.rename_notice import RenameNotice
        tray.rename_notice = RenameNotice(tray, tray.tray)
        agent.polling.subject_renamed.connect(tray.rename_notice.show)
        tray.tray.show()
    application.aboutToQuit.connect(agent.stop)
    wait_timer = QTimer()
    if handoff is None:
        QTimer.singleShot(0, agent.start)
    else:
        from services.agent_handoff import clean_rendezvous
        # Constructors and tray must succeed before the desktop is asked to exit.
        (handoff / "ready").touch()
        deadline = monotonic() + 45
        def receive_handoff():
            if agent._stopping:
                wait_timer.stop()
                return
            committed = (handoff / "commit").is_file()
            if (handoff / "cancel").exists() or (not committed and monotonic() >= deadline):
                wait_timer.stop()
                agent.stop()
            elif committed and desktop_lock.tryLock(0):
                wait_timer.stop()
                # The parent releases this only after all old workers drain.
                desktop_lock.unlock()
                clean_rendezvous(handoff)
                if initialize_database:
                    init_db()
                agent.start()
        wait_timer.setInterval(100)
        wait_timer.timeout.connect(receive_handoff)
        wait_timer.start()
    try:
        return application.exec()
    finally:
        wait_timer.stop()
        if handoff is not None:
            clean_rendezvous(handoff)
        if tray is not None:
            tray.close()
        # Keep ownership until writes/Host requests have really finished.
        # This runs outside the UI event loop and must not release the lock early.
        agent.polling.stop(wait=True)
        agent.registration.stop(wait=True)
        server.close()
        QLocalServer.removeServer(server_name)
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
