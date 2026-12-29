from __future__ import annotations

import json
import logging
import sqlite3
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
from time import monotonic

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from database import get_cfg, set_cfg
from komi_snmp_profiler.connectors import (
    WebConnectionSessionBusyError,
    WebConnectionUnsupportedError,
)
from komi_snmp_profiler.meter import MeterReader, supports_track_directory
from komi_snmp_profiler.models import WebAuthState
from services import collector_activation
from services.activity_timeline import record_event
from services.computer_names import local_computer_name
from services.daily_cache import DailyCacheStore
from services.device_config import DatabaseCredentialStore, DeviceConfig, DeviceConfigRepository
from services.live_meter_service import meter_reading_to_report
from services.observation_time import compare_observation_time, observation_stamp
from services.parser_mapping import apply_parser_mapping_overrides
from services.pipeline_log import pipeline_log
from services.polling import DevicePollState, PollDecision, PollingStateMachine
from services.raw_counter_history import RawCounterHistoryStore
from services.reconciliation import reconcile_web_counters
from services.runtime_snapshots import runtime_snapshots
from services.slot_runtime import serial_issue, usable_serial
from services.snmp_probe import SnmpTotalProbe
from services.subject_history import SubjectDailyCacheStore
from services.sync_schedule import schedule_policy
from services.web_observations import WebObservationStore
from services.web_recovery import AUTH_HOLD, WebRecovery, WebRetryDeferred, fallback_rejection, is_web_diagnostic

log = logging.getLogger(__name__)


class BackgroundPollingCoordinator(QObject):
    device_updated = pyqtSignal(int)
    reading_saved = pyqtSignal(int)
    subject_renamed = pyqtSignal(object)
    activity_changed = pyqtSignal()
    shared_settings_applied = pyqtSignal()

    def __init__(
        self,
        repository: DeviceConfigRepository | None = None,
        *,
        probe: SnmpTotalProbe | None = None,
        reader: MeterReader | None = None,
        cache: DailyCacheStore | None = None,
        subject_cache: SubjectDailyCacheStore | None = None,
        raw_counter_history: RawCounterHistoryStore | None = None,
        observations: WebObservationStore | None = None,
        peer_history=None,
        shared_reads=None,
        clock=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.repository = repository or DeviceConfigRepository()
        self.probe = probe or SnmpTotalProbe()
        self.reader = reader or MeterReader(
            DatabaseCredentialStore(self.repository),
            allow_implicit_name_export=True,
            allow_subject_export_fallback=True,
        )
        self.cache = cache or DailyCacheStore()
        self.subject_cache = subject_cache or SubjectDailyCacheStore()
        self.raw_counter_history = raw_counter_history or RawCounterHistoryStore()
        self.observations = observations or WebObservationStore()
        # Attached only by a verified member/session provider. Discovery alone
        # never suppresses local collection or authorizes shared observations.
        self.shared_reads = shared_reads
        self.peer_settings = None
        self.peer_network = None
        self.peer_web_view = None
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.machine = PollingStateMachine()
        self.snmp_interval = timedelta(minutes=5)
        self.executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="komi-meter")
        self.states: dict[int, DevicePollState] = {}
        self._poll_scopes = {}
        self._slot_days: dict[int, date] = {}
        self.last_poll: dict[int, datetime] = {}
        self.active: set[int] = set()
        self._futures: dict[int, Future] = {}
        self._started_at: dict[int, float] = {}
        self._poll_operations: dict[int, str] = {}
        self._manual_requested: set[int] = set()
        self._web_attempted: set[int] = set()
        self._scheduled_joined: dict[int, datetime] = {}
        self._lock = threading.RLock()
        self._rollover_lock = threading.RLock()
        self._paused_reason = ""
        self._started = False
        self._scheduler_initialized = False
        self._stopped = False
        self.timer = QTimer(self)
        self.timer.setInterval(30_000)
        self.timer.timeout.connect(self.tick)
        from services.peer_history_runtime import PeerHistoryRuntime
        self.peer_history = peer_history if peer_history is not None else PeerHistoryRuntime(self)
        from services.peer_network_runtime import PeerNetworkRuntime
        self.peer_network_runtime = PeerNetworkRuntime(self)
        from services.archive_maintenance import ArchiveMaintenance
        self.archive_maintenance = ArchiveMaintenance(self, busy=self._archive_busy)
        self.archive_maintenance.reports_indexed.connect(self._shared_reports_indexed)

    def _shared_reports_indexed(self):
        from services.report_scope import report_slots
        for slot in report_slots():
            self.device_updated.emit(slot)
        with self._lock:
            if self._scheduler_initialized and not self._stopped:
                self.executor.submit(self._post_verified_meter_gaps)

    def _archive_busy(self):
        with self._lock:
            return bool(self.active) or self.peer_history.busy or self._stopped

    def active_slots(self):
        with self._lock:
            return tuple(sorted(self.active))

    def bind_verified_settings(self, *, authorize, authorize_epoch):
        """Called on the Qt owner thread by the verified membership adapter."""
        if not collector_activation.desktop_peers_permitted():
            raise RuntimeError(collector_activation.HOLD_REASON)
        from services.peer_settings_runtime import PeerSettingsRuntime
        if self.peer_settings is not None:
            self.peer_settings.stop()
        self.peer_settings = PeerSettingsRuntime(self, authorize=authorize, authorize_epoch=authorize_epoch)
        self.peer_settings.applied.connect(self.shared_settings_applied.emit)
        self.peer_settings.notify()
        return self.peer_settings

    def bind_peer_network(self, node, *, address, context, members):
        """Install the enrolled network as one unit on the Qt owner thread.

        Enrollment must wait for existing local meter jobs to finish. A failed
        bind leaves the local collector intact and does not attach half a set
        of sessions. Desktop and Agent both use this same owner boundary.
        """
        if not collector_activation.desktop_peers_permitted():
            raise RuntimeError(collector_activation.HOLD_REASON)
        from pathlib import Path

        from services.peer_network import PeerNetworkNode
        if not isinstance(node, PeerNetworkNode):
            raise TypeError('An authenticated peer network is required')
        if Path(node.path).resolve() != Path(self.observations.path).resolve():
            raise ValueError('Peer network belongs to another database')
        if self._stopped or self.active_slots() or self.peer_network is not None:
            raise RuntimeError('Wait for idle collection before binding peer membership')
        sessions = [node.session(member) for member in sorted(set(members)) if member != node.member_id]
        try:
            bound = node.start(address, context=context)
            self.bind_verified_settings(authorize=node.authorize_settings, authorize_epoch=node.authorize_epoch)
            for session in sessions:
                self.peer_history.attach(session)
        except BaseException:
            for session in sessions:
                self.peer_history.detach(session.member)
            if self.peer_settings is not None:
                self.peer_settings.stop()
                self.peer_settings = None
            node.stop(wait=True)
            raise
        self.peer_network = node
        self.shared_reads = node.shared_reads
        from services.peer_web_view import PeerWebViewRuntime
        self.peer_web_view = PeerWebViewRuntime(self)
        node.on_data = self.peer_web_view.notify
        self.peer_web_view.notify()
        self.activity_changed.emit()
        return bound

    def start(self) -> None:
        if not collector_activation.desktop_collection_permitted():
            self.pause(collector_activation.HOLD_REASON)
            return
        if self._stopped:
            raise RuntimeError("background polling cannot start after shutdown")
        if self._started:
            return
        self._started = True
        if collector_activation.desktop_scope is None:
            if collector_activation.desktop_peers_permitted() and self.peer_network_runtime.enabled:
                self.peer_history.start()
                self.peer_network_runtime.start()
            self.archive_maintenance.start()
        if self.is_paused:
            log.info("background polling start deferred while paused: %s", self._paused_reason)
            return
        self._activate_scheduler()

    def _activate_scheduler(self) -> None:
        """Initialize once, then start scheduling after start or resume."""
        if not collector_activation.desktop_collection_permitted():
            self.pause(collector_activation.HOLD_REASON)
            return
        self.reload_policy()
        if not self._scheduler_initialized:
            repaired = self.cache.repair_pending_ledger() if collector_activation.desktop_scope is None else 0
            if repaired:
                pipeline_log.append(
                    stage="DB",
                    action="Pending billing ledger repaired",
                    target="billing_ledger",
                    value=f"{repaired} daily records",
                    detail="startup idempotency repair",
                    status="ok",
                )
            # Use the same business-day clock at restart and on subsequent ticks.
            self._finalize_before(self.clock().date())
            pipeline_log.append(
                stage="POLICY",
                action="Background started",
                target="scheduler",
                value=f"SNMP ทุก {int(self.snmp_interval.total_seconds() // 60)} นาที",
                detail=(
                    f"Web ปกติ {int(self.machine.policy.web_interval.total_seconds() // 60)} นาที · "
                    f"Peak {int(self.machine.policy.peak_web_interval.total_seconds() // 60)} นาที"
                ),
                status="ok",
            )
            self._scheduler_initialized = True
            self._gap_posting_start = self.clock().date()
            self.executor.submit(self._post_verified_meter_gaps)
        for device in self.collectable_devices():
            self.states.setdefault(device.slot, self._initial_state(device))
        self.timer.start()
        QTimer.singleShot(250, self.tick)

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return bool(self._paused_reason)

    def pause(self, reason: str = "registration_ineligible") -> int:
        """Pause future device reads without shutting down the worker executor.

        A device read already executing is allowed to finish its current atomic
        cache transaction. Queued reads are cancelled and every later timer or
        manual-read request becomes a no-op until :meth:`resume` is called.
        """
        self.timer.stop()
        with self._lock:
            self._paused_reason = reason.strip() or "registration_ineligible"
            # ปล่อยทุกช่องทันที แม้ไม่มีเครื่องอื่นมาถามระหว่างพัก
            # ผลการเลือกที่เริ่มก่อนพักจะกลับมาตั้งเครื่องนี้เป็นผู้อ่านไม่ได้
            if self.peer_network is not None:
                self.peer_network.election.invalidate()
            cancelled = sum(future.cancel() for future in list(self._futures.values()))
        log.info(
            "background polling paused: %s",
            self._paused_reason,
            extra={
                "event": "polling_paused",
                "operation": "registration_gate",
                "cancelled_queued_polls": cancelled,
            },
        )
        return cancelled

    def resume(self) -> None:
        """Resume an already-started scheduler after a temporary pause."""
        if not collector_activation.desktop_collection_permitted():
            self.pause(collector_activation.HOLD_REASON)
            return
        if self._stopped:
            raise RuntimeError("background polling cannot resume after shutdown")
        with self._lock:
            was_paused = bool(self._paused_reason)
            self._paused_reason = ""
        if not was_paused or not self._started:
            return
        if self.peer_network is not None:
            self.peer_network_runtime.refresh_roles()
        self._activate_scheduler()
        log.info("background polling resumed")

    def stop(self, *, wait: bool = False) -> int:
        """Stop scheduling new work and cancel queued polls where possible.

        A running device read is allowed to finish its transaction/cache write;
        returning the remaining count makes shutdown state observable without
        blocking Qt's UI event loop.
        """
        self.timer.stop()
        # Serialize shutdown against submission, but release both locks before
        # draining workers (their completion callbacks also acquire _lock).
        with self._rollover_lock:
            with self._lock:
                self._stopped = True
                remaining = sum(not future.done() for future in self._futures.values())
                for future in list(self._futures.values()):
                    future.cancel()
        # Close incoming requests and fence in-flight grants before releasing
        # process ownership. Repeated stop(wait=True) drains the same listener.
        remaining += self.peer_network_runtime.stop(wait=wait)
        if self.peer_web_view is not None:
            remaining += self.peer_web_view.stop(wait=wait)
        if self.peer_network is not None:
            remaining += self.peer_network.stop(wait=wait)
        self.executor.shutdown(wait=wait, cancel_futures=True)
        if self.peer_settings is not None:
            self.peer_settings.stop()
            self.peer_settings = None
        remaining += self.peer_history.stop(wait=wait)
        remaining += self.archive_maintenance.stop(wait=wait)
        log.info(
            "background polling stopped",
            extra={"event": "polling_stopped", "operation": "shutdown", "remaining_polls": remaining},
        )
        return remaining

    def network_recovered(self):
        if not collector_activation.desktop_peers_permitted() or not self.peer_network_runtime.enabled:
            return
        self.peer_network_runtime.network_recovered()
        self.peer_history.network_recovered()

    def tick(self) -> None:
        if not collector_activation.desktop_collection_permitted() or self._stopped or self.is_paused:
            return
        now = self.clock()
        self._finalize_before(now.date())
        interval = self.machine.policy.snmp_interval_at(now, self.snmp_interval)
        if interval is None:
            return
        for device in self.collectable_devices():
            last = self.last_poll.get(device.slot)
            scope = self._poll_scopes.get(device.slot)
            replaced = scope is not None and scope[:2] != (device.host, device.serial)
            if replaced or last is None or now - last >= interval:
                self._submit(device, force_web=False)

    def reload_policy(self) -> None:
        self.snmp_interval = timedelta(minutes=max(1, int(get_cfg("snmp_interval_minutes", "5") or 5)))
        self.machine = PollingStateMachine(schedule_policy(get_cfg))

    def collectable_devices(self):
        devices = self.repository.list(enabled_only=True)
        scope = collector_activation.desktop_scope
        return devices if scope is None else [device for device in devices if scope.matches(device)]

    def _current_desktop_device(self, device) -> DeviceConfig | None:
        current = self.repository.get(device.slot)
        if (current is None or not current.enabled
                or (current.host, current.serial) != (device.host, device.serial)):
            return None
        scope = collector_activation.desktop_scope
        if scope is None:
            return None if collector_activation.desktop_exclusive_requested else current
        return current if scope.active() and scope.matches(device) and scope.matches(current) else None

    def _desktop_scope_matches(self, device) -> bool:
        return self._current_desktop_device(device) is not None

    def poll_now(self, slot: int | None = None, *, automatic=False, for_update=False) -> None:
        if not collector_activation.desktop_collection_permitted() or self._stopped or self.is_paused:
            return
        automatic = automatic or for_update
        for device in self.collectable_devices():
            if slot is None or device.slot == slot:
                if automatic and not for_update and (self.shared_reads is not None or
                        supports_track_directory(device.model, web_protocol=device.web_protocol)):
                    # Startup and the initial timer share one scheduled grant. A receiver
                    # starting its app must not request a manual grant from the reader.
                    if (device.slot not in self.last_poll
                            and self.machine.policy.snmp_interval_at(self.clock(), self.snmp_interval) is not None):
                        self._submit(device, force_web=False)
                    continue
                # การเปิดโปรแกรมและการขอหลักฐานอัปเดตไม่ใช่คำยืนยันให้ลองบัญชีซ้ำ
                recovery = self._initial_state(device).web_recovery
                if recovery and not automatic and not recovery.permits(
                        self.clock(), manual=True, total=device.last_total, periodic=False):
                    log.info("Manual Web read deferred", extra={"event": "poll_deferred",
                                                              "operation": "auth_cooldown"})
                    continue
                if automatic and recovery and recovery.code in AUTH_HOLD:
                    log.info("Automatic Web read deferred", extra={"event": "poll_deferred",
                                                                 "operation": "web_auth_hold"})
                force = not automatic or recovery is None
                if for_update and recovery:
                    state = self.states.get(device.slot)
                    previous = state.web_recovery if state else None
                    if previous and (previous.code, previous.after) == (recovery.code, recovery.after):
                        recovery = previous
                    force = recovery.verification_due(self.clock(), self.machine.policy)
                if not automatic and self.shared_reads is not None:
                    self._submit(device, force_web=True, owner_only=True)
                else:
                    self._submit(device, force_web=force)

    @staticmethod
    def _oid_key(slot: int) -> str:
        return f"snmp_total_oid_{slot}"

    @staticmethod
    def _model_key(slot: int) -> str:
        return f"snmp_total_oid_model_{slot}"

    def _preferred_total_oid(self, device: DeviceConfig) -> str:
        oid = get_cfg(self._oid_key(device.slot), "") or ""
        mapped_model = get_cfg(self._model_key(device.slot), "") or ""
        if oid and mapped_model and device.model and mapped_model != device.model:
            return ""
        return oid

    def _calibrate_total_oid(self, device: DeviceConfig, probe_result, reading, *, at: datetime) -> str:
        web_total = next(
            (
                int(counter.count)
                for counter in reading.counters
                if counter.subject_type is None and counter.canonical_field == "counter.total.total"
            ),
            None,
        )
        if web_total is None or probe_result is None:
            pipeline_log.append(
                stage="POLICY",
                action="SNMP Total OID calibration pending",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="SNMP candidates ↔ Web counter.total.total",
                value="ยังไม่มีค่าครบทั้งสองฝั่ง",
                status="warning",
                at=at,
            )
            return ""

        matches = [oid for oid, value in probe_result.total_candidates if int(value) == web_total]
        current = self._preferred_total_oid(device)
        if matches:
            selected = current if current in matches else (
                SnmpTotalProbe.PRIMARY_TOTAL_OID if SnmpTotalProbe.PRIMARY_TOTAL_OID in matches else matches[0]
            )
            model = probe_result.model or device.model
            set_cfg(self._oid_key(device.slot), selected)
            set_cfg(self._model_key(device.slot), model)
            pipeline_log.append(
                stage="POLICY",
                action="SNMP Total OID calibrated",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=selected,
                value=f"SNMP={web_total} · Web={web_total}",
                detail=f"model={model} · candidates matched={len(matches)}",
                status="ok",
                at=at,
            )
            return selected

        set_cfg(self._oid_key(device.slot), "")
        set_cfg(self._model_key(device.slot), probe_result.model or device.model)
        pipeline_log.append(
            stage="POLICY",
            action="SNMP Total OID calibration failed",
            device_slot=device.slot,
            device_name=device.name,
            host=device.host,
            target="SNMP candidates ↔ Web counter.total.total",
            value=f"Web Total={web_total}",
            detail="ไม่มี SNMP candidate ค่าเท่ากัน; ไม่บันทึก mapping และจะเทียบใหม่รอบถัดไป",
            status="warning",
            at=at,
        )
        return ""

    def _finalize_before(self, today: date) -> None:
        with self._rollover_lock:
            self._finalize_before_locked(today)

    def _begin_poll_day(self, slot: int, day: date) -> None:
        # One worker owns this slot. A manual/queued read may reach the new
        # date before the next scheduler tick, or complete Web after midnight.
        if self._slot_days.get(slot) != day:
            with self._rollover_lock:
                self.cache.finalize_before(day, only_slot=slot)
                self.subject_cache.finalize_before(day, only_slot=slot)
                self._slot_days[slot] = day

    def _finalize_before_locked(self, today: date) -> None:
        # A worker can start shortly before midnight and still be writing the
        # previous day's cache when the first next-day timer fires. Never seal
        # that slot until its in-flight poll has completed.
        with self._lock:
            active_slots = frozenset(self.active)
        scope = collector_activation.desktop_scope
        slots = (None,) if scope is None else tuple(device.slot for device in self.collectable_devices())
        for slot in slots:
            self._finalize_slot_rollups(today, active_slots, slot)

    def _finalize_slot_rollups(self, today: date, active_slots: frozenset[int], slot: int | None) -> None:
        try:
            records = self.cache.finalize_before(today, exclude_slots=active_slots, only_slot=slot)
        except Exception as exc:
            log.exception("daily cache rollover failed; evidence left in cache")
            pipeline_log.append(
                stage="DB",
                action="Daily rollup failed",
                target=today.isoformat(),
                value=type(exc).__name__,
                detail="เก็บ cache เดิมไว้และจะลองใหม่รอบถัดไป",
                status="error",
            )
            records = []
        for record in records:
            pipeline_log.append(
                stage="DB",
                action="Daily rollup saved",
                device_slot=record.device_slot,
                target=record.record_date,
                value=f"{record.sample_count} Web samples",
                detail=f"errors={record.error_count} · incomplete={record.incomplete}",
                status="warning" if record.incomplete else "ok",
            )
        if active_slots:
            return
        try:
            subject_records = self.subject_cache.finalize_before(today, only_slot=slot)
        except Exception as exc:
            log.exception("subject cache rollover failed; evidence left in cache")
            pipeline_log.append(
                stage="DB",
                action="User/Account daily rollup failed",
                target=today.isoformat(),
                value=type(exc).__name__,
                detail="เก็บไฟล์ cache เดิมไว้และจะลองใหม่รอบถัดไป",
                status="error",
            )
            return
        if subject_records:
            pipeline_log.append(
                stage="DB",
                action="User/Account daily rollup saved",
                target=today.isoformat(),
                value=f"{len(subject_records)} append-only records",
                detail="Total Counter only · not used for Billing",
                status="warning" if any(record.reset_count for record in subject_records) else "ok",
            )

    def _submit(self, device: DeviceConfig, *, force_web: bool, owner_only=False, owner_job=None) -> None:
        if not collector_activation.desktop_collection_permitted():
            return
        # The first timer tick can beat membership loading. Don't start an
        # independent read (or advance last_poll) until standalone is confirmed.
        if self.shared_reads is None and self.peer_network_runtime.state != "not_enrolled":
            return
        if collector_activation.desktop_scope is not None and not self._desktop_scope_matches(device):
            return
        with self._rollover_lock:
            with self._lock:
                if self._stopped or self._paused_reason:
                    return
                if device.slot in self.active:
                    if force_web:
                        self._manual_requested.add(device.slot)
                    else:
                        now = self.clock()
                        self.last_poll[device.slot] = now
                        state = self.states.get(device.slot)
                        if state is not None and self.machine.scheduled_web_due(state, now):
                            self._scheduled_joined.setdefault(device.slot, now)
                    return
                self.active.add(device.slot)
                self._manual_requested.discard(device.slot)
                self._web_attempted.discard(device.slot)
                self._scheduled_joined.pop(device.slot, None)
                if not force_web:
                    self.last_poll[device.slot] = self.clock()
                self._started_at[device.slot] = monotonic()
            pipeline_log.append(
                stage="POLICY",
                action="เริ่มรอบอ่านทันที" if force_web else "เริ่มรอบตาม Schedule",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="SNMP → Web → RAM Cache",
                value="force Web" if force_web else "ตามกฎ Total/throttle",
                status="info",
            )
            route = {"owner_only": True, "owner_job": owner_job} if owner_only else {}
            future = self.executor.submit(self._poll_device, device, force_web, **route)
            with self._lock:
                self._futures[device.slot] = future
            future.add_done_callback(lambda item, slot=device.slot: self._finished(slot, item, device))
            self.activity_changed.emit()

    def _poll_result(self, slot: int, operation: str, *, saved: bool = False) -> bool:
        # หนึ่งช่องมีงานเดียว เก็บเฉพาะรหัสผลลัพธ์จน callback ดึงออกในล็อกเดียวกับ active
        # คงค่า bool ที่ใช้ตัดสินการบันทึกและการอ่านซ้ำ ไม่ใส่ข้อมูลเครื่องลงใน log
        with self._lock:
            if slot in self.active:
                self._poll_operations[slot] = operation
        return saved

    def _finished(self, slot: int, future: Future, polled_device=None) -> None:
        try:
            saved = bool(future.result())
        except Exception as error:
            log.exception("background device poll failed: slot=%s", slot)
            saved = False
            # Preparation failures happen before the SNMP/Web handlers. Keep
            # their cause for the reader status and manual-read feedback too.
            try:
                device = self.repository.get(slot)
                if device and (polled_device is None or
                        (device.host, device.serial, device.enabled) ==
                        (polled_device.host, polled_device.serial, polled_device.enabled)):
                    from services.support_diagnostics import diagnostic_report
                    report = diagnostic_report(error, stage='POLICY / Meter preparation',
                                               target=device.host, device=device.name)
                    self.repository.update_runtime(slot, status='checking',
                        checked_at=self.clock().isoformat(timespec='seconds'),
                        error=None if self._initial_state(device).web_recovery else report)
            except Exception:
                log.exception('Could not record failed meter preparation: slot=%s', slot)
        with self._lock:
            joined = self._scheduled_joined.pop(slot, None)
            if saved and joined is not None and slot in self.states:
                state = self.states[slot]
                state.last_scheduled_web_at = joined
                state.scheduled_clock_initialized = True
            # A manual request that raced the SNMP-only early return needs
            # one real Web read, not an old snapshot and not a retry loop.
            retry_manual = slot in self._manual_requested and slot not in self._web_attempted and not saved
            self._manual_requested.discard(slot)
            self._web_attempted.discard(slot)
            self.active.discard(slot)
            self._futures.pop(slot, None)
            started = self._started_at.pop(slot, None)
            operation = self._poll_operations.pop(slot, None)
        duration_ms = round((monotonic() - started) * 1000) if started is not None else None
        log.info(
            "background device poll finished",
            extra={
                "event": "poll_finished",
                "device_slot": slot,
                "operation": operation or ("device_read" if saved else "poll_failed"),
                "duration_ms": duration_ms,
            },
        )
        self.device_updated.emit(slot)
        self.activity_changed.emit()
        if saved:
            self._post_verified_meter_gaps()
            self.reading_saved.emit(slot)
        elif retry_manual:
            device = self.repository.get(slot)
            if device is not None and device.enabled:
                self.poll_now(slot)

    def _post_verified_meter_gaps(self):
        if self._stopped or self.is_paused or not collector_activation.desktop_collection_permitted():
            return
        from services.shared_billing import SharedBillingService
        try:
            service = SharedBillingService()
            today = self.clock().date()
            service.enable_automatic_gaps(getattr(self, '_gap_posting_start', today))
            scope = collector_activation.desktop_scope
            posted = service.post_verified_gaps(today, allowed=scope.identities if scope else None)
        except Exception:
            log.exception("Automatic meter gap posting failed; the next read will retry")
            return
        for slot, day, ledger_id in posted:
            pipeline_log.append(stage="DB", action="บันทึกยอดมิเตอร์ข้ามวันอัตโนมัติ",
                                device_slot=slot, target=day, value=f"Ledger #{ledger_id}", status="ok")
            self.device_updated.emit(slot)

    def _hold_printer(self, device, reason, *, prepared=None):
        from services.support_diagnostics import Diagnostic

        if prepared is not None and prepared.job["can_read"]:
            try:
                self.shared_reads.fail_probe(prepared, cancelled=lambda: self._stopped or self.is_paused)
            except (ConnectionError, TimeoutError, PermissionError):
                # ถ้าติดต่อผู้ให้สิทธิ์ไม่ได้ ให้สิทธิ์หมดอายุตามเดิม ห้ามเริ่มงาน Web แทน
                log.warning("Cannot return SNMP grant", extra={"event": "probe_release_failed", "device_slot": device.slot})
        current = self._current_desktop_device(device)
        if current is None:
            return self._poll_result(device.slot, "poll_skipped_inactive")
        now = self.clock()
        previous = current.last_error or ""
        # เก็บเหตุเดิมที่ Web ปฏิเสธการเข้าสู่ระบบไว้เป็นรายงานแรก เพื่อคงช่วงพักแม้เปิดโปรแกรมใหม่
        web = previous.partition("\n\nKOMI Diagnostic")[0] if is_web_diagnostic(previous) else ""
        issue = Diagnostic(reason)
        report = issue.report(stage="SNMP / Probe", target=device.host, device=device.name,
                              at=now.isoformat(timespec="seconds"))
        self.repository.update_runtime(device.slot, status="checking", checked_at=now.isoformat(timespec="seconds"),
                                       error="\n\n".join(filter(None, (web, report))))
        record_event("snmp_error", device, at=now)
        pipeline_log.append(stage="SNMP", action=issue.summary, device_slot=device.slot, device_name=device.name,
                            host=device.host, target="Printer-MIB", value=report, status="warning", at=now)
        return self._poll_result(device.slot, reason)

    def _snmp_round(self, device, state, now, preferred_oid):
        snmp_error = ""
        probe_result = None
        marker_root = getattr(self.probe, "MARKER_LIFE_ROOT", "1.3.6.1.2.1.43.10.2.1.4")
        model_root = getattr(self.probe, "MODEL_ROOT", "1.3.6.1.2.1.25.3.2.1.3")
        serial_root = getattr(self.probe, "SERIAL_ROOT", "1.3.6.1.2.1.43.5.1.1.17")
        pipeline_log.append(
            stage="SNMP",
            action="ส่ง Printer-MIB probe",
            device_slot=device.slot,
            device_name=device.name,
            host=device.host,
            target="; ".join((marker_root, model_root, serial_root)),
            value="port 161",
            status="request",
        )
        try:
            probe = (
                self.probe.read(device.host, preferred_oid=preferred_oid)
                if isinstance(self.probe, SnmpTotalProbe)
                else self.probe.read(device.host)
            )
            scope = collector_activation.desktop_scope
            # Settings can replace or disable a slot while the network call is in flight.
            if not self._desktop_scope_matches(device):
                return None, "", None
            # IP เดิมอาจเป็นเครื่องใหม่ อย่าเขียน Serial หรือมิเตอร์ทับก่อนตรวจสอบและยืนยันในตัวช่วย
            observed = usable_serial(probe.serial)
            expected = usable_serial(device.serial)
            if not observed:
                return None, "snmp_serial_missing", None
            if expected and observed.casefold() != expected.casefold():
                return None, "snmp_serial_changed", None
            if scope is not None and str(probe.serial or "").strip().casefold() != device.serial.casefold():
                raise ValueError("Exclusive collector could not verify the approved printer")
            if probe.serial != (expected or observed):
                probe = replace(probe, serial=expected or observed)
            probe_result = probe
            record_event("snmp", device, at=self.clock(), amount=probe.total)
            decision = self.machine.snmp_success(state, probe.total, now)
            error = ""
            if state.web_recovery and probe.serial == device.serial:
                # Serial กลับมาตรงแล้ว ลบเฉพาะคำเตือน SNMP และคงเหตุ Web ที่ยังไม่หาย
                error = None
                if serial_issue(device.last_error) and is_web_diagnostic(device.last_error):
                    error = device.last_error.partition("\n\nKOMI Diagnostic")[0]
            self.repository.update_runtime(
                device.slot,
                status="online",
                checked_at=now.isoformat(timespec="seconds"),
                total=probe.total,
                error=error,
                model=probe.model,
                serial=probe.serial,
            )
            toner = dict(probe.toner)
            paper_trays = tuple(getattr(probe, "paper_trays", ()))
            paper_alerts = tuple(getattr(probe, "paper_alerts", ()))
            paper = [tray.to_cache() for tray in paper_trays]
            paper_summary = SnmpTotalProbe.summarize_paper(paper_trays, paper_alerts)
            heartbeat = self.cache.record_heartbeat(
                device.slot,
                total=probe.total,
                toner=toner,
                paper=paper,
                paper_alerts=list(paper_alerts),
                at=now,
            )
            if probe.oid_values:
                for oid, value in probe.oid_values:
                    is_total = oid == (probe.total_oid or f"{marker_root}.1.1")
                    pipeline_log.append(
                        stage="SNMP",
                        action="Total Meter response" if is_total else "OID response",
                        device_slot=device.slot,
                        device_name=device.name,
                        host=device.host,
                        target=oid,
                        value=value,
                        status="ok",
                        at=now,
                    )
            else:
                pipeline_log.append(
                    stage="SNMP",
                    action="Probe response",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target=marker_root,
                    value=probe.total,
                    detail=f"model={probe.model} · serial={probe.serial}",
                    status="ok",
                    at=now,
                )
            pipeline_log.append(
                stage="SNMP",
                action="Toner response",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="Printer-MIB supplies",
                value=(" · ".join(f"{color}={toner[color]}%" for color in ("C", "Y", "M", "K") if color in toner) or "ไม่พบค่า"),
                status="ok" if toner else "warning",
                at=now,
            )
            pipeline_log.append(
                stage="SNMP",
                action="Paper status response",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="Printer-MIB input trays",
                value=(
                    f"state={paper_summary.state}"
                    + (f" · trays={', '.join(paper_summary.trays)}" if paper_summary.trays else "")
                ),
                detail=(
                    "SNMP input/alert tables are optional; empty is emitted only from level=0 "
                    "or an explicit paper-empty alert"
                ),
                status="warning" if paper_summary.state in {"empty", "attention"} else "ok",
                at=now,
            )
            pipeline_log.append(
                stage="RAM",
                action="SNMP heartbeat cached",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=f"runtime-cache/device-{device.slot + 1}/{now.date().isoformat()}.json",
                value=f"Total={probe.total}",
                        detail=(
                            f"heartbeat_count={heartbeat.get('heartbeat_count', 0)} · "
                            f"Web Total ล่าสุด={heartbeat.get('latest', {}).get('counter.total.total', 'ยังไม่มี')} · "
                            f"ตรงกัน={heartbeat.get('latest', {}).get('counter.total.total') == probe.total}"
                        ),
                        status=(
                            "ok"
                            if heartbeat.get("latest", {}).get("counter.total.total") in (None, probe.total)
                            else "warning"
                        ),
                        at=now,
                    )
        except Exception as exc:
            from services.support_diagnostics import diagnostic_report
            if probe_result is None:
                # หลังพบเครื่องเปลี่ยน ต้องเห็น Serial เดิมหรือผ่านการยืนยันฐานใหม่ก่อนใช้ Web อีกครั้ง
                if issue := serial_issue(device.last_error):
                    return None, issue, None
                record_event("snmp_error", device, at=self.clock())
            snmp_error = diagnostic_report(exc, stage='SNMP / Probe', target=device.host, device=device.name)
            decision = self.machine.snmp_failure(state, now)
            pipeline_log.append(
                stage="SNMP",
                action="Probe failed",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="Printer-MIB",
                value=snmp_error,
                status="error",
                at=now,
            )

        return decision, snmp_error, probe_result

    def _initial_state(self, device):
        # An SNMP total can have been stored before a failed or interrupted Web read.
        last = None
        if device.last_success_at:
            try:
                stamp = datetime.fromisoformat(device.last_success_at.replace("Z", "+00:00"))
                if stamp.tzinfo and stamp <= self.clock():
                    last = stamp
            except (TypeError, ValueError, AttributeError):
                pass
        return DevicePollState(last_snmp_total=device.last_total,
                               roster_checked_at=last,
                               web_recovery=WebRecovery.restore(device, self.clock(), self.machine.policy.retry_interval),
                               pending_detail=bool(device.last_error) or not device.last_success_at)

    def _align_poll_scope(self, device, *, manual=True):
        from services.slot_runtime import polling_scope
        scope = polling_scope(device)
        with self._lock:
            previous = self._poll_scopes.get(device.slot, scope)
            self._poll_scopes[device.slot] = scope
            if previous != scope:
                self.states[device.slot] = DevicePollState()
                if manual:
                    self.last_poll.pop(device.slot, None)
                runtime_snapshots.clear(device.slot)
        return scope[3]

    def _newer_recorded_web_success(self, device, serial, epoch_id, observed_at):
        """Read bounded scope proof after restart; a slot's scalar time is insufficient.

        Never reconstruct a Web reading from normalized cache/ledger counters.
        An existing actual cache or frozen source can protect its success time.
        """
        if not serial or device.serial != serial or not device.last_success_at:
            return None
        try:
            prior = datetime.fromisoformat(device.last_success_at.replace('Z', '+00:00'))
            day = prior.astimezone(observed_at.tzinfo).date()
        except (AttributeError, TypeError, ValueError):
            return None

        def matches(source):
            identity = source.get('device_identity')
            if not isinstance(identity, dict) or identity.get('serial') != serial:
                return False
            captured = source.get('slot_epoch')
            if isinstance(captured, dict):
                keys = [captured[name] for name in ('id', 'epoch_id') if name in captured]
                if not keys or any(not isinstance(value, str) or value != keys[0] for value in keys):
                    return False
                captured = keys[0]
            return captured == epoch_id

        candidates = []
        read_cache = getattr(self.cache, 'read_pending_review', None)
        if read_cache is not None:
            cached = read_cache(device.slot, day, identity={'serial': serial})
            if cached and cached.get('sample_count') and matches(cached):
                candidates.append(cached.get('last_success'))
        try:
            from database import _open
            with _open(commit=False) as connection:
                row = connection.execute('''SELECT source_json,last_success FROM daily_meter_records
                    WHERE device_slot=? AND record_date=?''', (device.slot, day.isoformat())).fetchone()
            if row:
                source = json.loads(row[0])
                if isinstance(source, dict) and matches(source):
                    candidates.append(row[1])
        except (OSError, TypeError, ValueError, sqlite3.Error):
            pass  # An unreadable source is not scope proof.
        newer = []
        for text in candidates:
            try:
                if compare_observation_time(observed_at, text) < 0:
                    newer.append((datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(), text))
            except (AttributeError, TypeError, ValueError):
                continue
        return max(newer)[1] if newer else None

    def _poll_device(self, device: DeviceConfig, force_web: bool, *, owner_only=False, owner_job=None) -> bool:
        # A future queued before deactivation may start after pause() raced
        # with ThreadPoolExecutor. Do not let it issue its first SNMP/Web read.
        # งานที่ค้างในคิวอาจถูกสร้างก่อนรอบที่พบ Serial ผิด ต้องใช้สถานะล่าสุดใน Slot นี้
        current = None if self.is_paused else self._current_desktop_device(device)
        if current is None:
            return self._poll_result(device.slot, "poll_skipped_inactive")
        device = current
        reviewed_serial = self._align_poll_scope(device, manual=force_web)
        if reviewed_serial and reviewed_serial != device.serial:
            return self._hold_printer(device, "snmp_serial_changed")
        prepared = None
        if owner_only and self.shared_reads is None:
            return self._poll_result(device.slot, "poll_skipped_role")
        if self.shared_reads is not None:
            import uuid
            if owner_job is not None:
                prepared = self.shared_reads.queued_read(*owner_job, cancelled=lambda: self._stopped or self.is_paused)
            else:
                prepared = self.shared_reads.prepare(device.slot, manual=force_web, probe_only=not force_web,
                    request_id=uuid.uuid4().hex, cancelled=lambda: self._stopped or self.is_paused,
                    **({"owner_only": True} if owner_only else {}))
            if prepared is None:
                return self._poll_result(device.slot, "poll_skipped_role")
        now = self.clock()
        manual_round = force_web
        round_started_at = now
        self._begin_poll_day(device.slot, now.date())
        state = self.states.setdefault(device.slot, self._initial_state(device))
        previous_total = state.last_snmp_total
        roster_term = None
        roster_reason = ""
        snmp_error = ""
        probe_result = None
        preferred_oid = self._preferred_total_oid(device)
        if prepared is not None and not prepared.job["can_read"]:
            decision = PollDecision(True, "waiting", "รับผลจากงานอ่านที่เริ่มก่อน")
        else:
            decision, snmp_error, probe_result = self._snmp_round(device, state, now, preferred_oid)
            if decision is None:
                if snmp_error:
                    return self._hold_printer(device, snmp_error, prepared=prepared)
                return self._poll_result(device.slot, "poll_skipped_inactive")
            if probe_result is not None and probe_result.serial and probe_result.serial != device.serial:
                device = replace(device, serial=probe_result.serial)
                self._align_poll_scope(device, manual=force_web)
                state = self.states[device.slot]
                previous_total = state.last_snmp_total
                decision = self.machine.snmp_success(state, probe_result.total, now)

        if collector_activation.desktop_scope is not None and probe_result is None:
            return False
        if (probe_result is None or collector_activation.desktop_scope is not None) and not self._desktop_scope_matches(device):
            return self._poll_result(device.slot, "poll_skipped_inactive")

        with self._lock:
            user_requested = manual_round or device.slot in self._manual_requested
        roster_capable = bool(probe_result and probe_result.serial and supports_track_directory(
            probe_result.model or device.model, web_protocol=device.web_protocol))
        if roster_capable:
            if prepared is not None and prepared.authority == prepared.job["reader_id"]:
                election = self.shared_reads.router.election
                roster_term = (election.boot_id, election.authority_term(device.slot))
            if not manual_round and state.web_retry_due(now):
                roster_reason = self.machine.roster_reason(
                    state, now, previous=previous_total, total=probe_result.total, term=roster_term)
                if roster_reason:
                    decision = PollDecision(True, decision.status, roster_reason)
        recovery = state.web_recovery
        may_read = True
        if recovery:
            window = self.machine.policy.window_at(now)
            elapsed = now - (recovery.after - self.machine.policy.retry_interval)
            periodic = bool(window and window.periodic_web and elapsed >= window.web_interval
                            and self.machine.scheduled_web_due(state, now))
            # A failed directory check cannot trigger a new login every SNMP tick.
            hourly_retry = bool(roster_reason and elapsed >= timedelta(hours=1))
            may_read = recovery.permits(now, manual=user_requested, total=state.last_snmp_total,
                                        periodic=periodic or hourly_retry or bool(snmp_error))
        if recovery and (prepared is None or prepared.job["can_read"]):
            if not may_read:
                decision = PollDecision(False, decision.status, "พักการอ่าน Web หลังเกิดข้อผิดพลาด")
            elif recovery.retry and not user_requested and state.web_retry_due(now):
                decision = PollDecision(True, decision.status, "ลองอ่าน Web อีกครั้งหลังเครือข่ายขัดข้อง")
        calibration_needed = may_read and not preferred_oid and probe_result is not None and state.web_retry_due(now)
        scheduled_read = not manual_round and (decision.request_web or calibration_needed)
        if prepared is not None and not prepared.job["can_read"]:
            scheduled_read = scheduled_read and self.machine.scheduled_web_due(state, now)
        force_web = user_requested and may_read
        if prepared is not None and prepared.job["can_read"] and not manual_round:
            prepared = self.shared_reads.finish_probe(prepared,
                request_web=bool(force_web or decision.request_web or calibration_needed),
                cancelled=lambda: self._stopped or self.is_paused)
            if prepared is not None:
                # A peer may have joined the SNMP grant while the probe ran.
                # Its manual request requires Web without moving this PC's
                # original scheduled Web anchor when Web was not due.
                force_web = True
        pipeline_log.append(
            stage="POLICY",
            action="เรียก Web Connection" if force_web or decision.request_web or calibration_needed else "ข้าม Web Connection",
            device_slot=device.slot,
            device_name=device.name,
            host=device.host,
            target="PollingStateMachine",
            value=(
                "ผู้ใช้กดอ่านทันที (force Web)"
                if force_web and not scheduled_read
                else "ยังไม่มี OID mapping; ใช้ Web เทียบ SNMP candidates"
                if calibration_needed
                else decision.reason
            ),
            detail=f"status={decision.status} · pending_detail={state.pending_detail}",
            status="request" if force_web or decision.request_web or calibration_needed else "skip",
            at=now,
        )

        if not (force_web or decision.request_web or calibration_needed):
            if owner_job is not None:
                self.shared_reads.fail_probe(prepared, cancelled=lambda: self._stopped or self.is_paused)
            if snmp_error:
                self.repository.update_runtime(
                    device.slot,
                    status=decision.status,
                    checked_at=now.isoformat(timespec="seconds"),
                    error=None if recovery else snmp_error,
                )
                return False
            # แยกตัวนับคงเดิมออกจากรอบที่ยังรอ Web โดยไม่เทียบข้อความบนหน้าจอ
            if not may_read or not state.web_retry_due(now):
                return self._poll_result(device.slot, "poll_skipped_web_retry")
            if state.pending_detail:
                return self._poll_result(device.slot, "poll_skipped_web_throttle")
            return self._poll_result(device.slot, "poll_skipped_meter_unchanged")

        # On-change schedules only expect Web when the real policy asks for it.
        if scheduled_read and (prepared is None or prepared.job["can_read"]):
            record_event("web_due", device, at=round_started_at)
        web_received = False
        saving_web = False
        local_attempt = False
        local_reading = None
        try:
            with self._lock:
                self._web_attempted.add(device.slot)
            pipeline_log.append(
                stage="WEB",
                action="เริ่ม Web Connection read",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=f"https://{device.host}/wcd",
                value="Administrator → public fallback",
                status="request",
                at=now,
            )
            # Pin the reviewed epoch before reading Web. A confirmation that
            # races this read cannot silently bind the result to a new baseline.
            from services.slot_epoch_store import SlotEpochStore
            observed_serial = (probe_result.serial if probe_result is not None else "") or device.serial
            epoch = SlotEpochStore().head(device.slot)
            read_epoch_id = (epoch["id"] if epoch and
                epoch["document"]["baseline_event"]["payload"]["serial"] == observed_serial else None)
            def read_printer():
                nonlocal local_attempt, local_reading
                # ระหว่างรอสมาชิกอาจเปลี่ยนสิทธิ์ให้เครื่องนี้เป็นคนอ่าน ตรวจซ้ำตรงจุดก่อนส่งคำขอ
                if not may_read:
                    raise WebRetryDeferred()
                if self._stopped or self.is_paused or not self._desktop_scope_matches(device):
                    raise WebRetryDeferred()
                local_attempt = True
                if isinstance(self.reader, MeterReader):
                    from services.raw_meter_archive import capture_downloads
                    model = (probe_result.model if probe_result is not None else "") or device.model
                    with capture_downloads(self.observations.path, device, observed_serial, model):
                        local_reading = self.reader.read(
                            device.host, model=model,
                            serial=(probe_result.serial if probe_result is not None else "") or "",
                        )
                else:
                    local_reading = self.reader.read(device.host)
                return local_reading
            shared_result = None
            if self.shared_reads is not None:
                import uuid
                scope = self.shared_reads.current_scope(device.slot)
                if (scope.serial, scope.epoch_id) != (observed_serial, read_epoch_id):
                    raise ValueError("Printer identity or baseline differs from shared read scope")
                shared_result = self.shared_reads.collect(device.slot, manual=force_web,
                    request_id=uuid.uuid4().hex, read=read_printer, printer_name=device.name, prepared=prepared,
                    cancelled=lambda: self._stopped or self.is_paused)
                if shared_result is None:
                    return self._poll_result(device.slot, "poll_skipped_role")
                reading = shared_result.reading
            else:
                reading = read_printer()
            if not self._desktop_scope_matches(device):
                return self._poll_result(device.slot, "poll_skipped_inactive")
            # Report the actual Web observation time, including a read that
            # crosses midnight. Scheduling retains its separate round anchor.
            observed_at = datetime.fromisoformat(reading.collected_at.replace("Z", "+00:00"))
            if observed_at.tzinfo is None:
                raise ValueError("Web observation requires an explicit timezone")
            now = observed_at.astimezone(round_started_at.tzinfo)
            web_received = True
            if shared_result is None:
                # Record the read independently of the subsequent database write.
                web_count = sum(c.subject_type is None for c in reading.counters)
                users = {(c.subject_type, c.subject_id or c.subject_name)
                         for c in reading.counters if c.subject_type}
                if web_count:
                    record_event("web", device, at=now, amount=web_count)
                if users:
                    record_event("user", device, at=now, amount=len(users))
            self._begin_poll_day(device.slot, now.date())
            from komi_snmp_profiler.models import PUBLIC_USER_DISABLED_MARKER
            from services.support_diagnostics import safe_text

            for warning in reading.warnings:
                if warning == PUBLIC_USER_DISABLED_MARKER:
                    continue  # A confirmed disabled mode is evidence, not a read failure.
                pipeline_log.append(
                    stage="WEB", action="Web read warning", device_slot=device.slot,
                    device_name=device.name, host=device.host, target=reading.source,
                    value=safe_text(warning), detail=f"auth={reading.auth_state.value}",
                    status="warning", at=now,
                )
            raw_reconciliation = reconcile_web_counters(
                {
                    counter.canonical_field: counter.count
                    for counter in reading.counters
                    if counter.subject_type is None
                }
            )
            if raw_reconciliation.needs_review:
                for issue in raw_reconciliation.issues:
                    pipeline_log.append(
                        stage="WEB",
                        action="Reconciliation warning",
                        device_slot=device.slot,
                        device_name=device.name,
                        host=device.host,
                        target=issue.code,
                        value=issue.message(),
                        detail=(
                            "Web Connection Device Meter · Needs Review · ยังไม่ควรใช้คิดเงิน"
                            + (f" · {issue.breakdown()}" if issue.breakdown() else "")
                            + f" · profile={raw_reconciliation.profile_id}"
                        ),
                        status="warning",
                        at=now,
                    )
            elif raw_reconciliation.checked_count:
                pipeline_log.append(
                    stage="WEB",
                    action="Reconciliation passed",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target="Web Connection Device Meter",
                    value=f"ตรวจ {raw_reconciliation.checked_count} จุด · ผลรวมตรงกัน",
                    status="ok",
                    at=now,
                )
            observed_serial = (probe_result.serial if probe_result is not None else "") or device.serial
            saved_event = shared_result.event if shared_result is not None else None
            if observed_serial and shared_result is None:
                saving_web = True
                saved_event = self.observations.record(device.slot, reading, serial=observed_serial,
                    printer_name=device.name,
                    epoch_id=read_epoch_id,
                    at=datetime.fromisoformat(reading.collected_at.replace("Z", "+00:00")))
                saving_web = False
            elif not observed_serial:
                record_event("db_error", device, at=self.clock())
                pipeline_log.append(stage="DB", action="Web observation identity unavailable",
                    device_slot=device.slot, device_name=device.name, host=device.host,
                    target="web_observations", value="Missing printer Serial",
                    detail="Local report only; no shareable Web observation queued", status="warning", at=now)
            saved_success = self._newer_recorded_web_success(device, observed_serial, read_epoch_id, now)
            if saved_success is not None:
                ram_snapshot = runtime_snapshots.get(device.slot)
                if ram_snapshot is not None and (ram_snapshot.serial, ram_snapshot.epoch_id) != (observed_serial, read_epoch_id or ''):
                    runtime_snapshots.clear(device.slot)
                    ram_snapshot = None
            else:
                ram_snapshot = runtime_snapshots.update(device.slot, reading, serial=observed_serial,
                    epoch_id=read_epoch_id, event_id=saved_event['id'] if saved_event else '')
            subject_state = self.subject_cache.update_reading(device.slot, reading, at=now)
            try:
                raw_counter_count = self.raw_counter_history.update_reading(
                    device.slot,
                    reading,
                    at=now,
                )
            except Exception as exc:
                raw_counter_count = 0
                log.exception("raw counter history update failed; normalized polling continues")
                pipeline_log.append(
                    stage="DB",
                    action="Legacy raw counter history failed",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target="daily_raw_counter_records",
                    value=type(exc).__name__,
                    detail="ข้อมูล Billing/History ปกติยังทำงานต่อ; จะลองเก็บ Legacy ใหม่รอบถัดไป",
                    status="warning",
                    at=now,
                )
            pipeline_log.append(
                stage="RAM",
                action="Web/User snapshot stored in RAM",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="runtime_snapshots",
                value=f"Web={len(ram_snapshot.web_rows) if ram_snapshot else 0} · User/Track={len(ram_snapshot.subject_rows) if ram_snapshot else 0}",
                detail=(
                    f"source={reading.source} · collected_at={ram_snapshot.collected_at if ram_snapshot else 'newer saved observation retained'} · "
                    f"subject daily cache={len(subject_state.get('subjects', {}))} · "
                    f"raw counters={raw_counter_count}"
                ),
                status="ok",
                at=now,
            )
            for counter in reading.counters:
                pipeline_log.append(
                    stage="WEB",
                    action="Counter response",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target=counter.source_path,
                    value=counter.count,
                    detail=f"{counter.canonical_field} · {counter.label}",
                    status="ok",
                    at=now,
                )
            calibrated_oid = self._calibrate_total_oid(device, probe_result, reading, at=now)
            if calibrated_oid:
                web_total = next(
                    (
                        int(counter.count)
                        for counter in reading.counters
                        if counter.subject_type is None and counter.canonical_field == "counter.total.total"
                    ),
                    None,
                )
                if web_total is not None:
                    state.last_snmp_total = web_total
            normalized_reading = apply_parser_mapping_overrides(
                reading,
                device.serial,
            )
            normalized_reconciliation = reconcile_web_counters(
                {
                    counter.canonical_field: counter.count
                    for counter in normalized_reading.counters
                    if counter.subject_type is None
                }
            )
            if normalized_reading is not reading:
                pipeline_log.append(
                    stage="MAP",
                    action="Parser mapping applied",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target="future normalized records",
                    value=f"raw={len(reading.counters)} · normalized={len(normalized_reading.counters)}",
                    detail="Raw/Legacy history and existing Billing Ledger were not changed",
                    status="ok",
                    at=now,
                )
                if not normalized_reconciliation.billing_safe:
                    pipeline_log.append(
                        stage="MAP",
                        action="Mapped counter reconciliation held",
                        device_slot=device.slot,
                        device_name=device.name,
                        host=device.host,
                        target="normalized daily cache",
                        value=(
                            f"issues={len(normalized_reconciliation.issues)} · "
                            f"checked={normalized_reconciliation.checked_count}"
                        ),
                        detail=(
                            "Parser mapping เปลี่ยนชุด Counter; "
                            "ไม่ใช้ผล billing-safe จาก Raw snapshot เดิม"
                        ),
                        status="warning",
                        at=now,
                    )
            cache_state = self.cache.update_reading(
                device.slot,
                normalized_reading,
                at=now,
                reconciliation=normalized_reconciliation,
            )
            if not normalized_reconciliation.billing_safe:
                pipeline_log.append(
                    stage="POLICY",
                    action="Billing evidence held for review",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target="Daily Cache reconciliation",
                    value=(
                        f"issues={len(normalized_reconciliation.issues)} · "
                        f"checked={normalized_reconciliation.checked_count}"
                    ),
                    detail=(
                        f"profile={normalized_reconciliation.profile_id} · "
                        "billing_safe=false"
                    ),
                    status="warning",
                    at=now,
                )
            for key, value in sorted(cache_state.get("latest", {}).items()):
                pipeline_log.append(
                    stage="RAM",
                    action="Normalized counter cached",
                    reader_name=local_computer_name(),
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target=key,
                    value=value,
                    detail=f"daily delta={cache_state.get('delta', {}).get(key, 0)}",
                    status="ok",
                    at=now,
                )
            pipeline_log.append(
                stage="RAM",
                action="Daily cache updated",
                reader_name=local_computer_name(),
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=f"runtime-cache/device-{device.slot + 1}/{now.date().isoformat()}.json",
                value=f"Web sample #{cache_state.get('sample_count', 0)}",
                detail=(
                    f"heartbeat={cache_state.get('heartbeat_count', 0)} · "
                    f"latest Total={cache_state.get('latest', {}).get('counter.total.total', '—')} · "
                    f"delta Total={cache_state.get('delta', {}).get('counter.total.total', 0)}"
                ),
                status="ok",
                at=now,
            )
            report = meter_reading_to_report(reading, machine_name=device.name)
            total = int(report.get("total_counter", state.last_snmp_total or 0))
            stale_view = saved_success is not None or (
                ram_snapshot is not None and datetime.fromisoformat(ram_snapshot.collected_at.replace('Z', '+00:00')) > now)
            if not stale_view:
                state.last_snmp_total = max(state.last_snmp_total or 0, total)
            success_at = saved_success or observation_stamp(now)
            accepted_at = datetime.fromisoformat(success_at.replace('Z', '+00:00')).astimezone(now.tzinfo)
            self.machine.web_success(state, accepted_at, scheduled=scheduled_read, scheduled_at=round_started_at)
            # ข้อมูลจากสมาชิกหรือการเล่นงานเดิมซ้ำใช้ทำรายงานได้ แต่ไม่ยืนยันสิทธิ์ Web ของคอมนี้
            warning = None if recovery else ""
            if (reading is local_reading and not stale_view and (shared_result is None or shared_result.local)):
                if roster_capable:
                    state.roster_checked_at = now
                    state.roster_term = roster_term
                    # A calibrated Web total can lag SNMP. The same observed
                    # increase must not repeatedly bypass the normal throttle.
                    state.roster_probe_total = probe_result.total
                if reading.auth_state == WebAuthState.PUBLIC_FALLBACK:
                    rejection = fallback_rejection(reading.warnings)
                    if rejection:
                        warning = rejection.report(stage="WEB / Meter", target=device.host,
                                                   device=device.name, at=now.isoformat())
                        state.web_recovery = WebRecovery.failed(warning, now, self.machine.policy.retry_interval, state)
                elif (reading.auth_state == WebAuthState.ADMIN or
                      (reading.auth_state == WebAuthState.PUBLIC and recovery and recovery.code not in AUTH_HOLD)):
                    warning = ""
            self.repository.update_runtime(
                device.slot,
                status="online",
                checked_at=max(round_started_at, now).isoformat(timespec="seconds"),
                success_at=success_at,
                error=warning,
                total=state.last_snmp_total,
            )
            if warning == "":
                state.web_recovery = None
            if shared_result is not None and not shared_result.local:
                return self._poll_result(device.slot, "peer_read_received", saved=True)
            # read_printer() เท่านั้นที่ตั้ง local_reading การอ่านซ้ำหลังเปิดโปรแกรมหรือรับจากเพื่อนไม่แจ้งซ้ำ
            if saved_event and reading is local_reading and not stale_view and raw_counter_count:
                try:
                    from services.subject_rename_notice import committed_renames
                    changes = committed_renames(self.observations.path, saved_event)
                    if changes:
                        self.subject_renamed.emit(changes)
                except Exception:
                    log.warning("Unable to show the saved account rename notice")
            return True
        except WebRetryDeferred:
            return self._poll_result(device.slot, "poll_skipped_web_retry")
        except (WebConnectionSessionBusyError, WebConnectionUnsupportedError) as exc:
            if not self._desktop_scope_matches(device):
                return False
            record_event("web_error", device, at=self.clock())
            from services.support_diagnostics import diagnostic_report
            now = self.clock()
            failure_report = diagnostic_report(exc, stage='WEB / Meter', target=device.host, device=device.name,
                                               at=now.isoformat())
            state.next_web_retry_at = now + self.machine.policy.retry_interval
            if local_attempt:
                state.web_recovery = WebRecovery.failed(exc, now, self.machine.policy.retry_interval, state)
            status = "checking" if snmp_error else "online"
            action = (
                "Web Connection session busy"
                if isinstance(exc, WebConnectionSessionBusyError)
                else "Web Connection endpoint unsupported"
            )
            pipeline_log.append(
                stage="WEB",
                action=action,
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="read-only Meter profile",
                value=failure_report,
                detail="ไม่เพิ่ม Web failure counter และไม่ใช้เป็นหลักฐานว่าเครื่อง offline",
                status="warning",
                at=now,
            )
            self.repository.update_runtime(
                device.slot,
                status=status,
                checked_at=now.isoformat(timespec="seconds"),
                error=None if recovery and state.web_recovery is recovery else failure_report,
            )
            return False
        except Exception as exc:
            if not self._desktop_scope_matches(device):
                return False
            if saving_web or not web_received:
                record_event("db_error" if saving_web else "web_error", device, at=self.clock())
            now = self.clock()
            web_decision = self.machine.web_failure(state, now)
            from services.support_diagnostics import diagnostic_report
            message = diagnostic_report(exc, stage='WEB / Meter', target=device.host, device=device.name,
                                        at=now.isoformat())
            if local_attempt and local_reading is None and not web_received and not saving_web:
                state.web_recovery = WebRecovery.failed(exc, now, self.machine.policy.retry_interval, state)
            if snmp_error:
                message += '\n\n' + snmp_error
            error_state = self.cache.record_error(device.slot, now.date(), message, at=now)
            pipeline_log.append(
                stage="WEB",
                action="Web Connection failed",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=f"https://{device.host}/wcd",
                value=message,
                detail=f"{web_decision.reason} · error_count={error_state.get('error_count', 0)}",
                status="error",
                at=now,
            )
            self.repository.update_runtime(
                device.slot,
                status=web_decision.status,
                checked_at=now.isoformat(timespec="seconds"),
                error=None if recovery and state.web_recovery is recovery else message,
            )
            return False
