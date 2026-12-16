"""Local-first Qt lifecycle coordinator for V5.2 Registration and Meter telemetry."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from database import set_cfg
from komi_snmp_profiler.credential_store import CredentialStoreError
from komi_version import APP_VERSION
from services.build_edition import is_offline_edition
from services.contract_adapters.v1_draft import DraftV1SigningAdapter
from services.device_config import DeviceConfigRepository
from services.emergency_activation import (
    EmergencyActivation,
    EmergencyActivationError,
    create_emergency_request,
    device_identity,
    issuer_keys,
    pending_request_reference,
    validate_emergency_request,
)
from services.installation_identity import (
    InstallationIdentity,
    load_or_create_installation_identity,
)
from services.offline_license import (
    VerifiedOfflineLicense,
    create_offline_request,
    load_offline_license,
    verify_offline_license,
    write_offline_request,
    write_signed_request_file,
)
from services.registration_data_notice import REGISTRATION_NOTICE_VERSION
from services.registration_envelope import runtime_platform
from services.registration_errors import SUPPORT_CODES
from services.registration_vault import (
    RegistrationSecretStore,
    installation_token_reference,
    platform_registration_secret_store,
    registration_state_lock,
)
from services.v5_2_client import V52ContractClient
from services.v5_2_contract import (
    TelemetryPolicy,
    build_meter_payload,
    build_registration_payload,
    build_status_payload,
)
from services.v5_2_outbox import V52OutboxOperation, V52OutboxRepository
from services.v5_2_runtime_state import DENIED_STATUSES, V52Mode, V52RuntimeStateRepository


class V52DeviceRepository(Protocol):
    def list(self, *, enabled_only: bool = False) -> list[object]: ...


class OfflineLicenseConfigurationError(ValueError):
    """Raised when Host verification material has not been supplied."""


class _LazyPlatformVault:
    """Delay OS-vault discovery so read-only Settings can always render safely."""

    def __init__(self) -> None:
        self._store: RegistrationSecretStore | None = None

    def _get(self) -> RegistrationSecretStore:
        if self._store is None:
            self._store = platform_registration_secret_store()
        return self._store

    def save(self, reference: str, secret: str) -> None:
        self._get().save(reference, secret)

    def load(self, reference: str) -> str | None:
        return self._get().load(reference)

    def delete(self, reference: str) -> None:
        self._get().delete(reference)


def _iso(value: datetime) -> str:
    current = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return current.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


_DEACTIVATED_INSTALLATION_ERRORS = frozenset(
    {
        "deactivated",
        "inactive",
        "installation_deactivated",
        "installation_inactive",
        "installation_revoked",
        "revoked",
    }
)


_PHONE_DIGEST = "87296c76c8796ac5f517a2efc3752e13758465e7f703ad16d34c8168a05fe77e"
_UNREACHABLE = frozenset({
    "offline", "dns_error", "connection_timeout", "connection_refused",
    "connection_reset", "network_unreachable",
})


def _outage_scope(state: Mapping[str, object]) -> str:
    """Bind the local exception to this setup, never to a Host token."""
    fields = ("installation_id", "company_name", "registration_inventory_json")
    return hashlib.sha256(repr(tuple(state[k] for k in fields)).encode()).hexdigest()


def _outage_key(state: Mapping[str, object]) -> str:
    return f"komi-report-v5:emergency:outage:{state['installation_id']}"


def _current_notice(state: Mapping[str, object]) -> bool:
    return (state["notice_version"] == REGISTRATION_NOTICE_VERSION
            and _parse(state["notice_accepted_at"]) is not None)


def _outage_marker(state: Mapping[str, object]) -> str:
    # Allow a replacement printer to be submitted for approval on a later
    # launch, but scope local reads to the exact inventory authorized by phone.
    company = hashlib.sha256(str(state["company_name"]).encode()).hexdigest()
    return f"{company}:{_outage_scope(state)}"


def _phone_outage(
    vault: RegistrationSecretStore, state: Mapping[str, object], *, for_registration: bool = False,
) -> bool:
    if (is_offline_edition() or state["mode"] != "offline"
            or state["status"] != "offline_request_required" or state["offline_license_id"]
            or state["last_registered_inventory_json"] != "[]" or not _current_notice(state)):
        return False
    try:
        saved = vault.load(_outage_key(state))
    except CredentialStoreError:
        return False
    if not saved:
        return False
    if saved == _outage_scope(state):  # R9
        return True
    marker = _outage_marker(state)
    return saved == marker or (for_registration and saved.startswith(marker.split(":")[0] + ":"))


class V52RuntimeProcessor:
    """Synchronous business core; all network ability is explicitly injected."""

    def __init__(
        self,
        *,
        client: V52ContractClient | None,
        state_repository: V52RuntimeStateRepository,
        outbox: V52OutboxRepository,
        vault: RegistrationSecretStore,
        device_repository: V52DeviceRepository,
        clock: Callable[[], datetime],
        random_unit: Callable[[], float],
        adapter: DraftV1SigningAdapter,
        policy: TelemetryPolicy | None = None,
    ) -> None:
        self.client = client
        self.registration_outage = ""
        self.registration_attempted = False
        self.state = state_repository
        self.outbox = outbox
        self.vault = vault
        self.devices = device_repository
        self.clock = clock
        self.random_unit = random_unit
        self.adapter = adapter
        self.policy = policy or TelemetryPolicy()

    def recover_after_restart(self) -> int:
        state = self.state.internal()
        if state and _phone_outage(self.vault, state, for_registration=True):
            self.outbox.cancel_unsent(event_types=("status", "meter"), now=self.clock())
            return self.outbox.recover_in_flight(now=self.clock())
        if state is None or state["mode"] != "online":
            return self.outbox.cancel_unsent(now=self.clock()) if state else 0
        if state["status"] in DENIED_STATUSES:
            cancelled = self.outbox.cancel_unsent(
                reason=str(state["status"]), event_types=("register", "meter"), now=self.clock()
            )
            return cancelled + self.outbox.recover_in_flight(now=self.clock())
        return self.outbox.recover_in_flight(now=self.clock())

    def prepare_due(
        self,
        *,
        force_recovery: bool = False,
        force_status_probe: bool = False,
        retry_outage: bool = False,
    ) -> int:
        state = self.state.internal()
        if state is None:
            return 0
        now = self.clock()
        if state["mode"] != "online":
            if not _phone_outage(self.vault, state, for_registration=True):
                return self.outbox.cancel_unsent(now=now)
            if not retry_outage:
                return 0
        if EmergencyActivation(self.vault).active(str(state['installation_id'])):
            return self.outbox.cancel_unsent(now=now)
        deactivated = state["status"] in DENIED_STATUSES
        if deactivated:
            # Keep one status probe eligible: a Host-side activation can then
            # restore collection without re-running local setup. Meter events
            # are terminally closed, including stale queue entries.
            self.outbox.cancel_unsent(
                reason=str(state["status"]), event_types=("register", "meter"), now=now
            )
        if not _current_notice(state):
            self.outbox.cancel_unsent(reason="notice_required", now=now)
            self.state.mark_status("needs_review", error_code="notice_required", now=now)
            return 0
        token = self._token(state)
        if deactivated and not token:
            self.outbox.cancel_unsent(reason=str(state["status"]), now=now)
            return 0
        registration_devices = self._registration_devices()
        if registration_devices and state["registration_inventory_json"] == "[]":
            self.state.seed_legacy_inventory(str(state["installation_id"]), registration_devices, now=now)
        inventory_changed = self.state.registration_inventory_changed(
            registration_devices
        )
        if retry_outage:
            self.state.restore_outage_registration(state, registration_devices, now=now)
        if not deactivated and self.outbox.active_count("register") and not self.state.pending_registration_matches(
            str(state["installation_id"]), registration_devices, str(state["company_name"])
        ):
            self.outbox.cancel_unsent(reason="inventory_changed", event_types=("register",), now=now)
        if not deactivated and (retry_outage or not token or inventory_changed):
            # A pending retry may be many minutes away. Do not send queued
            # telemetry for an older inventory while the new one is unapproved.
            self.outbox.cancel_unsent(reason="registration_required", event_types=("status", "meter"), now=now)
            if self.state.registration_inventory_was_terminal(registration_devices):
                return 0
            queued = 0
            if self.outbox.active_count("register") == 0:
                self.outbox.coalesce(
                    "register",
                    build_registration_payload(
                        identity=self._identity(state),
                        company_name=str(state["company_name"]),
                        first_started_at=str(state["first_started_at"]),
                        app_version=APP_VERSION,
                        devices=registration_devices,
                        platform_name=runtime_platform()[0],
                        architecture=runtime_platform()[1],
                        created_at=_iso(now),
                        adapter=self.adapter,
                    ),
                    now=now,
                )
                queued = 1
            elif force_status_probe or retry_outage:
                # A launch retries the *same* request even during backoff.
                self.outbox.make_due("register", now=now)
            if not token and not retry_outage and queued:
                self.state.mark_status("waiting_for_internet", now=now)
            return queued

        # เมื่อ Host ยังไม่ยืนยันสิทธิ์ ห้ามให้การส่งมิเตอร์สำเร็จมาปลดสถานะรอตรวจ
        # เปิดโปรแกรมหรือกดลองอีกครั้งจึงขอตรวจใหม่ ส่วนงาน retry เดิมยังใช้เวลานัดเดิม
        reviewing = state["status"] == "needs_review"
        if reviewing:
            self.outbox.cancel_unsent(reason="registration_required", event_types=("meter",), now=now)
            if not force_status_probe:
                return 0

        queued = 0
        for event_type in (("status",) if deactivated or reviewing else ("status", "meter")):
            due = _parse(state[f"next_{event_type}_at"])
            startup_status = force_status_probe and event_type == "status"
            recovery_allowed = force_recovery and self.outbox.recovery_send_allowed(
                event_type, now=now
            )
            force_due = startup_status or recovery_allowed
            if (
                (force_recovery or force_status_probe)
                and not force_due
                and (due is None or due > now)
            ):
                continue
            if not force_due and due is not None and due > now:
                continue
            if self.outbox.active_count(event_type) > 0:
                if force_due:
                    self.outbox.make_due(event_type, now=now)
                continue
            if event_type == "status":
                payload = build_status_payload(
                    installation_id=str(state["installation_id"]),
                    app_version=APP_VERSION,
                    platform_name=runtime_platform()[0],
                    architecture=runtime_platform()[1],
                    occurred_at=_iso(now),
                )
            else:
                observations = self._meter_observations(now)
                if not observations:
                    self._schedule(event_type, self.policy.meter_interval_seconds, now)
                    continue
                payload = build_meter_payload(
                    installation_id=str(state["installation_id"]),
                    observations=observations,
                    sent_at=_iso(now),
                )
            self.outbox.coalesce(event_type, payload, now=now)
            queued += 1
        return queued

    def run_once(
        self,
        *,
        force_recovery: bool = False,
        force_status_probe: bool = False,
        retry_outage: bool = False,
    ) -> bool:
        try:
            state = self.state.internal()
            if retry_outage and (not state or not _phone_outage(self.vault, state, for_registration=True)):
                return False
            if (state is not None and state['mode'] == 'online'
                    and EmergencyActivation(self.vault).active(str(state['installation_id']))):
                with registration_state_lock:
                    self.state.set_mode('offline', now=self.clock())
                    self.outbox.cancel_unsent(now=self.clock())
                return False
            queued = self.prepare_due(
                force_recovery=force_recovery,
                force_status_probe=force_status_probe,
                retry_outage=retry_outage,
            )
        except (CredentialStoreError, EmergencyActivationError):
            if retry_outage:
                return False
            self.state.mark_status(
                "needs_review", error_code="vault_unavailable", now=self.clock()
            )
            return False
        state = self.state.internal()
        mode = "offline" if retry_outage else "online"
        if state is None or state["mode"] != mode or not _current_notice(state):
            return False
        if self.client is None:
            if queued:
                # การเข้าคิวโดยไม่มีตัวเชื่อมต่อไม่ใช่การยืนยันสิทธิ์จาก Host
                status = "needs_review" if state["status"] == "needs_review" else "waiting_for_internet"
                self.state.mark_status(status, error_code="client_not_configured", now=self.clock())
            return False
        operation = self.outbox.claim_due(now=self.clock())
        if operation is None:
            return False
        with registration_state_lock:
            current = self.state.internal()
            if (current is None or current["mode"] != mode or not _current_notice(current)
                    or (retry_outage and (operation.event_type != "register"
                        or not _phone_outage(self.vault, current, for_registration=True)))):
                self.outbox.cancel_unsent(now=self.clock())
                return False
            try:
                self._send(operation, current)
            except CredentialStoreError:
                now = self.clock()
                self.outbox.complete_retry(
                    operation,
                    error_code="vault_unavailable",
                    retry_after_seconds=None,
                    random_unit=self.random_unit(),
                    now=now,
                )
                if not retry_outage:
                    self.state.mark_status(
                        "needs_review", error_code="vault_unavailable", now=now
                    )
            except Exception:
                # เมื่อการตรวจสถานะหยุดกลางคัน ให้ลองคำขอเดิมซ้ำได้โดยไม่เก็บข้อความจากข้อผิดพลาด
                if operation.event_type == "status":
                    self.outbox.complete_retry(
                        operation, error_code="registration_worker_error", retry_after_seconds=None,
                        random_unit=self.random_unit(), now=self.clock(),
                    )
                raise
        return True

    def _send(self, operation: V52OutboxOperation, state: Mapping[str, object]) -> None:
        now = self.clock()
        installation_id = str(state["installation_id"])
        from_outage = state["mode"] == "offline"
        if (operation.payload.get("installation_id") != installation_id
                or (state["status"] in DENIED_STATUSES and operation.event_type != "status")):
            self.outbox.complete_terminal(operation, error_code="registration_required", now=now)
            return
        registration_devices: list[dict[str, object]] = []
        if operation.event_type == "register":
            try:
                registration_devices = self._operation_registration_devices(operation)
            except ValueError:
                self.outbox.complete_terminal(
                    operation, error_code="contract_invalid", now=now
                )
                self.state.mark_status(
                    "needs_review", error_code="contract_invalid", now=now
                )
                return
        existing_token = self._token(state)
        request_token = None if operation.event_type == "register" else existing_token
        if is_offline_edition() or EmergencyActivation(self.vault).active(str(state['installation_id'])):
            self.outbox.cancel_unsent(now=self.clock())
            return
        self.registration_outage = ""
        if operation.event_type == "register":
            self.registration_attempted = True
        result = self.client.send(operation, installation_token=request_token)
        current = self.state.internal()
        if (current is None or current["mode"] != state["mode"] or current["installation_id"] != installation_id
                or not _current_notice(current)
                or (from_outage and not _phone_outage(self.vault, current, for_registration=True))):
            self.outbox.complete_terminal(operation, error_code="registration_required", now=now)
            return
        denial = result.error_code.strip().lower()
        if not result.success and denial in _DEACTIVATED_INSTALLATION_ERRORS:
            status = "revoked" if "revoked" in denial else "deactivated"
            if from_outage:
                self.state.set_mode("online", now=now)
            self.state.mark_status(status, error_code=denial, now=now)
            self.outbox.complete_terminal(operation, error_code=denial, now=now)
            self.outbox.cancel_unsent(reason=status, event_types=("register", "meter"), now=now)
            if from_outage:
                self._leave_outage(state)
            return
        if result.success:
            if operation.event_type == "register":
                if result.installation_token:
                    self.vault.save(
                        installation_token_reference(str(state["installation_id"])),
                        result.installation_token,
                    )
                elif not existing_token:
                    self.outbox.complete_terminal(
                        operation, error_code="contract_invalid", now=now
                    )
                    self.state.mark_registration_terminal(
                        registration_devices,
                        error_code="contract_invalid",
                        now=now,
                    )
                    return
                if not self.state.mark_registration_succeeded(
                    registration_devices, installation_id=installation_id, now=now, from_outage=from_outage,
                ):
                    self.outbox.complete_success(operation, observed_at=now)
                    return
                self._schedule("status", 0, now)
                self._schedule("meter", 0, now)
            elif operation.event_type == "status":
                if result.installation_token:
                    self.vault.save(
                        installation_token_reference(str(state["installation_id"])),
                        result.installation_token,
                    )
                self._schedule("status", result.next_status_after_seconds, now)
            else:
                self._schedule("meter", result.next_meter_after_seconds, now)
            self.outbox.complete_success(operation, observed_at=now)
            self.state.mark_status(
                "registered", last_sent_at=_iso(now), now=now,
                confirmed_status_for=installation_id if operation.event_type == "status" else None,
            )
            if from_outage:
                self._leave_outage(state)
            return
        if result.retryable:
            error_code = self._curated_error(result.error_code, retryable=True)
            self.outbox.complete_retry(
                operation,
                error_code=error_code,
                retry_after_seconds=result.retry_after_seconds,
                random_unit=self.random_unit(),
                now=now,
            )
            if (
                operation.event_type == "register" and result.http_status is None
                and error_code in _UNREACHABLE and _outage_scope(state) == _outage_scope(current)
                and not existing_token
            ):
                self.registration_outage = _outage_scope(current)
            retry_status = "offline_request_required" if from_outage else "retrying"
            if operation.event_type == "status" and current["status"] == "needs_review":
                # การเชื่อมต่อสะดุดระหว่างตรวจซ้ำไม่ได้แปลว่า Host คืนสิทธิ์ให้แล้ว
                retry_status = "needs_review"
            self.state.mark_status(retry_status, error_code=error_code, now=now)
        else:
            error_code = (
                "registration_conflict"
                if operation.event_type == "register" and result.http_status == 409
                else self._curated_error(result.error_code, retryable=False)
            )
            if operation.event_type == "status":
                error_code = self._status_error(result.http_status, error_code)
                self.outbox.cancel_unsent(reason="registration_required", event_types=("meter",), now=now)
            self.outbox.complete_terminal(operation, error_code=error_code, now=now)
            if operation.event_type == "register":
                self.state.mark_registration_terminal(
                    registration_devices,
                    error_code=error_code,
                    now=now,
                )
            else:
                self.state.mark_status("needs_review", error_code=error_code, now=now)

    def _leave_outage(self, state: Mapping[str, object]) -> None:
        set_cfg("v52_registration_mode", "online")
        try:
            self.vault.delete(_outage_key(state))
        except CredentialStoreError:
            # Online state already supersedes the marker. Do not retry a
            # registration that has been acknowledged by the Host.
            pass

    @staticmethod
    def _operation_registration_devices(
        operation: V52OutboxOperation,
    ) -> list[dict[str, object]]:
        inventory = operation.payload.get("device_inventory")
        if not isinstance(inventory, Mapping):
            raise ValueError("registration operation missing device inventory")
        devices = inventory.get("devices")
        if not isinstance(devices, list) or any(
            not isinstance(item, Mapping) for item in devices
        ):
            raise ValueError("registration operation devices are invalid")
        return [dict(item) for item in devices]

    def _identity(self, state: Mapping[str, object]) -> InstallationIdentity:
        return load_or_create_installation_identity(self.vault, str(state["installation_id"]))

    def _token(self, state: Mapping[str, object]) -> str | None:
        return self.vault.load(installation_token_reference(str(state["installation_id"])))

    def _registration_devices(self) -> list[dict[str, object]]:
        discovered = self.state.registration_devices()
        if discovered:
            return discovered
        # Additive upgrade fallback: installations created before schema 15
        # only have their selected device table available.
        return [
            {
                "serial_number": str(getattr(device, "serial", "")).strip(),
                "model": str(getattr(device, "model", "") or "Unknown").strip(),
                "selected": True,
                "device_slot": int(device.slot) + 1,
            }
            for device in self.devices.list(enabled_only=True)[:3]
            if str(getattr(device, "serial", "")).strip()
        ]

    def _meter_observations(self, now: datetime) -> list[dict[str, object]]:
        observations: list[dict[str, object]] = []
        for device in self.devices.list(enabled_only=True)[:3]:
            serial = str(getattr(device, "serial", "")).strip()
            if not serial:
                continue
            total = getattr(device, "last_total", None)
            observed_at = (
                _parse(getattr(device, "last_success_at", None))
                or _parse(getattr(device, "last_checked_at", None))
                or now
            )
            observations.append(
                {
                    "serial_number": serial,
                    "model": str(getattr(device, "model", "") or "Unknown").strip(),
                    "device_slot": int(device.slot) + 1,
                    "total_meter": int(total) if type(total) is int and total >= 0 else None,
                    "meter_observed_at": _iso(observed_at),
                    "meter_status": "ok" if type(total) is int and total >= 0 else "unavailable",
                }
            )
        return observations

    def _schedule(self, event_type: str, seconds: int, now: datetime) -> None:
        delay = 0 if seconds <= 0 else self.policy.with_jitter(
            self.policy.clamp_server_interval(seconds), random_unit=self.random_unit()
        )
        self.state.set_schedule(event_type, _iso(now + timedelta(seconds=delay)), now=now)  # type: ignore[arg-type]

    @staticmethod
    def _status_error(http: int | None, fallback: str) -> str:
        # แยก HTTP ที่ถูกปฏิเสธออกจาก 2xx ที่ตรวจโครงสร้างไม่ผ่าน
        # คำสั่งระงับและถอนสิทธิ์มีผลก่อนการจำแนกรหัสนี้เสมอ
        if http is None:
            return fallback
        if 200 <= http < 300:
            return "status_response_invalid"
        if http == 400:
            return "status_bad_request"
        if http == 422:
            return "status_validation_error"
        if http == 401:
            return "status_auth_required"
        if http == 403:
            return "status_forbidden"
        return "status_http_error" if fallback in {"http_error", "contract_invalid"} else fallback

    @staticmethod
    def _curated_error(value: str, *, retryable: bool) -> str:
        allowed = {
            "contract_invalid",
            "http_error",
            "installation_token_unavailable",
            "offline",
            "registration_conflict",
            "request_fingerprint_mismatch",
            "deactivated",
            "inactive",
            "installation_deactivated",
            "installation_inactive",
            "installation_revoked",
            "revoked",
            "validation_error",
        }
        allowed.update(SUPPORT_CODES)
        candidate = value.strip().lower()
        if candidate in allowed:
            return candidate
        return "http_error" if retryable else "contract_invalid"


class V52RuntimeCoordinator(QObject):
    """Qt wrapper. Only phone-based outages can retry a registration offline."""

    status_changed = pyqtSignal(str)
    _work_finished = pyqtSignal()

    def __init__(
        self,
        client: V52ContractClient | None = None,
        *,
        state_repository: V52RuntimeStateRepository | None = None,
        outbox: V52OutboxRepository | None = None,
        vault: RegistrationSecretStore | None = None,
        device_repository: V52DeviceRepository | None = None,
        clock: Callable[[], datetime] | None = None,
        random_unit: Callable[[], float] | None = None,
        adapter: DraftV1SigningAdapter | None = None,
        defer_configuration: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.clock = clock or (lambda: datetime.now(UTC))
        self.state_repository = state_repository or V52RuntimeStateRepository()
        if is_offline_edition() and not defer_configuration:
            with registration_state_lock:
                previous = self.state_repository.internal()
                if previous is not None and previous["mode"] != "offline":
                    self.state_repository.set_mode("offline", now=self.clock())
        self.outbox = outbox or V52OutboxRepository()
        self.vault = vault or _LazyPlatformVault()
        self.device_repository = device_repository or DeviceConfigRepository()
        self.adapter = adapter or DraftV1SigningAdapter()
        self.processor = V52RuntimeProcessor(
            client=None if is_offline_edition() else client,
            state_repository=self.state_repository,
            outbox=self.outbox,
            vault=self.vault,
            device_repository=self.device_repository,
            clock=self.clock,
            random_unit=random_unit or random.SystemRandom().random,
            adapter=self.adapter,
        )
        self.timer = QTimer(self)
        self.timer.setInterval(30_000)
        self.timer.timeout.connect(self.tick)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="komi-v52-runtime")
        self._future: Future | None = None
        self._stopped = False
        self._started = False
        self._work_finished.connect(self._after_work)

    def start(self) -> None:
        if self._stopped:
            raise RuntimeError("registration runtime cannot restart after shutdown")
        if self._started:
            return
        self._started = True
        state = self.state_repository.internal()
        if state is not None and self.emergency_active():
            self.state_repository.set_mode('offline', now=self.clock())
            self.outbox.cancel_unsent(now=self.clock())
            state = self.state_repository.internal()
        if is_offline_edition() and state is not None and state["mode"] != "offline":
            self.set_mode("offline")
        # First setup may already have started a call on this same worker.
        # Never recover that in-flight request as though the process crashed.
        attempted = self.processor.registration_attempted or self._future is not None
        if not attempted:
            self.processor.recover_after_restart()
        snapshot = self.snapshot()
        if snapshot.get("mode") != "online":
            self.timer.stop()
            self.status_changed.emit(str(snapshot["status"]))
            if not attempted and not snapshot.get("emergency_active"):
                self._retry_phone_registration()
            return
        self.timer.start()
        if attempted or self.usage_eligibility() == (True, "registration_pending"):
            self.status_changed.emit(str(snapshot["status"]))
        if attempted:
            return
        # Verify Host lifecycle before Desktop collection can resume. This is
        # intentionally stronger than network-recovery cooldown: closing and
        # reopening after Dashboard deactivation must detect it before stale
        # meter telemetry or a new device read can start.
        self.tick(force_recovery=True, force_status_probe=True)

    def stop(self, *, wait: bool = False) -> int:
        self._stopped = True
        self.timer.stop()
        remaining = int(self._future is not None and not self._future.done())
        self.executor.shutdown(wait=wait, cancel_futures=True)
        return remaining

    def tick(
        self,
        *,
        force_recovery: bool = False,
        force_status_probe: bool = False,
        retry_outage: bool = False,
    ) -> None:
        if self._stopped or (self._future is not None and not self._future.done()):
            return
        self._future = self.executor.submit(
            self.processor.run_once,
            force_recovery=force_recovery,
            force_status_probe=force_status_probe,
            retry_outage=retry_outage,
        )
        self._future.add_done_callback(lambda _future: self._work_finished.emit())

    def configuration_changed(self) -> None:
        if self._stopped:
            return
        if self.snapshot().get("mode") != "online":
            self.timer.stop()
            return
        if not self.timer.isActive():
            self.timer.start()
        self.retry_now()

    def meter_observed(self, _slot: int) -> None:
        """Record the lifecycle signal only; the 6-hour batch reads latest totals.

        DeviceConfigRepository is updated before this signal is emitted.  Do not
        enqueue or send here, otherwise active printers could exceed the normal
        request budget.
        """

    def network_recovered(self) -> int:
        if self._stopped:
            return 0
        state = self.state_repository.internal()
        if state is None or state["mode"] != "online":
            return 0
        now = self.clock()
        queued = 0
        for event_type in ("register", "status", "meter"):
            if self.outbox.recovery_send_allowed(event_type, now=now):
                queued += self.outbox.make_due(event_type, now=now)
        self.tick(force_recovery=True)
        return queued

    def _retry_phone_registration(self) -> int:
        state = self.state_repository.internal()
        if (not state or self.processor.client is None or self.emergency_active()
                or (self._future is not None and not self._future.done())
                or not _phone_outage(self.vault, state, for_registration=True)):
            return 0
        self.tick(retry_outage=True)
        return 1

    def retry_now(self) -> int:
        if self._stopped:
            return 0
        snapshot = self.snapshot()
        if snapshot.get("mode") != "online":
            return self._retry_phone_registration()
        if snapshot.get("request_in_progress"):
            return 0
        # คำขอที่จบด้วยข้อผิดพลาดไม่มีคิวค้างให้เลื่อนเวลา สั่งตรวจสิทธิ์ใหม่ได้ทันที
        if snapshot["status"] == "needs_review":
            state = self.state_repository.internal()
            if state and state["last_registered_inventory_json"] != "[]" and _current_notice(state):
                self.tick(force_status_probe=True)
                return 1
        changed = self.outbox.make_due(now=self.clock())
        self.tick()
        return changed

    def set_mode(self, mode: V52Mode) -> None:
        if is_offline_edition() and mode != "offline":
            raise ValueError("Offline edition requires Offline License activation")
        with registration_state_lock:
            if mode == 'online' and self.emergency_active():
                raise ValueError('Emergency mode is active')
            previous = self.state_repository.internal()
            if mode == "online" and previous and previous["mode"] == "offline":
                if self.vault.load(_outage_key(previous)):
                    self.vault.delete(_outage_key(previous))
            self.processor.registration_outage = ""
            self.state_repository.set_mode(mode, now=self.clock())
            if mode == "offline":
                self.outbox.cancel_unsent(now=self.clock())
        if mode == "online":
            if not self.timer.isActive():
                self.timer.start()
            self.tick()
        else:
            self.timer.stop()
        self.status_changed.emit(str(self.snapshot()["status"]))

    def accept_notice(self, version: str, accepted_at: str) -> None:
        if version != REGISTRATION_NOTICE_VERSION:
            raise ValueError("Registration Data Notice version is not current")
        self.state_repository.accept_notice(version, accepted_at, now=self.clock())
        self.retry_now()

    def snapshot(self) -> dict[str, object]:
        snapshot = self.state_repository.snapshot(now=self.clock())
        if self.emergency_active():
            snapshot.update(mode='offline', status='emergency_offline', emergency_active=True,
                            support_code='none', next_attempt_at='', offline_license=None)
        elif snapshot.get("mode") == "offline" and self.outage_active():
            snapshot.update(status="outage_offline", support_code="", next_attempt_at="")
        elif snapshot.get("mode") == "online" and snapshot.get("status") == "registered":
            eligible, reason = self.usage_eligibility()
            if not eligible:
                snapshot.update(status="needs_review", support_code=reason, last_error_code=reason)
        elif snapshot.get("mode") == "offline" and snapshot.get("status") == "offline_license":
            eligible, reason = self.usage_eligibility()
            if not eligible:
                snapshot.update(status=reason, support_code=reason)
        snapshot["request_in_progress"] = bool(self._future is not None and not self._future.done())
        return snapshot

    def can_use_outage(self) -> bool:
        state = self.state_repository.internal()
        return bool(
            state and not is_offline_edition() and not self._stopped
            and (self._future is None or self._future.done())
            and state["mode"] == "online" and state["status"] == "retrying"
            and state["last_error_code"] in _UNREACHABLE
            and state["notice_version"] == REGISTRATION_NOTICE_VERSION
            and state["notice_accepted_at"] and state["registration_inventory_json"] != "[]"
            and not state["offline_license_id"]
            and state["last_registered_inventory_json"] == "[]"
            and state["last_registration_terminal_inventory_json"] == "[]"
            and self.processor.registration_outage == _outage_scope(state)
        )

    def activate_outage(self, phone: str) -> str:
        # Public contact number is a convenience check, not proof of registration.
        if hashlib.sha256(phone.strip().encode()).hexdigest() != _PHONE_DIGEST:
            return "wrong_number"
        if not registration_state_lock.acquire(blocking=False):
            return "busy"
        try:
            if not self.can_use_outage():
                return "unavailable"
            state = self._configured_state()
            key = _outage_key(state)
            self.vault.save(key, _outage_marker(state))
            try:
                self.state_repository.set_mode("offline", now=self.clock())
            except Exception:
                self.vault.delete(key)
                raise
            self.processor.registration_outage = ""
            self.timer.stop()
            self.outbox.cancel_unsent(event_types=("meter", "status"), now=self.clock())
        finally:
            registration_state_lock.release()
        self.status_changed.emit("outage_offline")
        return "outage_offline"

    def outage_active(self) -> bool:
        state = self.state_repository.internal()
        return bool(state and _phone_outage(self.vault, state))

    def emergency_active(self) -> bool:
        state = self.state_repository.internal()
        if state is None:
            return False
        try:
            return EmergencyActivation(self.vault).active(str(state['installation_id']))
        except (CredentialStoreError, EmergencyActivationError):
            return False

    def activate_emergency(self, grant_path: Path) -> None:
        """May run on a worker. No Qt timer is touched outside its owner thread."""
        # Existing sends hold this same lock; activation waits for their drain.
        with registration_state_lock:
            state = self._configured_state()
            EmergencyActivation(self.vault).activate(str(state['installation_id']), grant_path)
            self.state_repository.set_mode('offline', now=self.clock())
            self.outbox.cancel_unsent(now=self.clock())
        self.status_changed.emit('emergency_offline')

    def usage_eligibility(self) -> tuple[bool, str]:
        """Permit new, consented installs to collect locally while registration is pending."""
        if self.emergency_active():
            return True, 'emergency_offline'
        eligible, reason = self.state_repository.usage_eligibility(now=self.clock())
        if not eligible:
            if reason == "offline_license_required" and self.outage_active():
                return True, "outage_offline"
            if reason == "registration_required" and not is_offline_edition() and self.processor.client is not None:
                state = self._configured_state()
                if (state["mode"] == "online" and _current_notice(state)
                        and state["last_registered_inventory_json"] == "[]"
                        and state["registration_inventory_json"] != "[]"
                        and state["status"] in {"waiting_for_internet", "retrying"}):
                    return True, "registration_pending"
            return False, reason
        state = self._configured_state()
        if state["mode"] == "offline":
            # The historical database retained only unsigned metadata. Reimport
            # the signed v1 license to prove a time-limited grant after upgrade.
            try:
                identity = load_or_create_installation_identity(self.vault, str(state["installation_id"]), create_if_missing=False)
                stored = self.state_repository.signed_offline_record()
                if not stored:
                    return False, "offline_license_required"
                verified = verify_offline_license(stored["license"], identity=identity,
                    request_payload=stored["request"], host_public_keys=issuer_keys(),
                    now=self.clock(), adapter=self.adapter)
            except (ValueError, OSError, TypeError, AttributeError, KeyError, RecursionError, CredentialStoreError):
                return False, "offline_license_required"
            if verified.license_id != state["offline_license_id"]:
                return False, "offline_license_required"
            return True, "offline_license"
        if is_offline_edition():
            return False, "offline_license_required"
        try:
            token = self.vault.load(
                installation_token_reference(str(state["installation_id"]))
            )
        except CredentialStoreError:
            return False, "vault_unavailable"
        if not token:
            return False, "installation_token_unavailable"
        return True, reason

    def create_emergency_request(self, path: Path) -> Path:
        with registration_state_lock:
            install_id = str(self._configured_state()["installation_id"])
            identity = device_identity(self.vault, install_id, create_if_missing=True)
            request = create_emergency_request(identity, request_id=str(uuid4()), created_at=_iso(self.clock()))
            written = write_signed_request_file(path, request, validate=validate_emergency_request)
            digest = hashlib.sha256(self.adapter.canonical_bytes(request)).hexdigest()
            self.vault.save(pending_request_reference(install_id), digest)
            return written

    def create_offline_request(self, path: Path) -> Path:
        state = self._configured_state()
        identity = self.processor._identity(state)
        registration_devices = self.processor._registration_devices()
        if not self.state_repository.registration_devices() and registration_devices:
            # Additive-upgrade installations may only have the selected device
            # table. Persist that exact inventory before issuing a bound
            # request so the imported license can be enforced after restart.
            self.state_repository.update_registration_devices(
                registration_devices, now=self.clock()
            )
        payload = create_offline_request(
            identity=identity,
            company_name=str(state["company_name"]),
            app_version=APP_VERSION,
            platform_name=runtime_platform()[0],
            architecture=runtime_platform()[1],
            selected_devices=[
                {
                    "serial_number": item["serial_number"],
                    "model": item["model"],
                    "device_slot": item["device_slot"],
                }
                for item in registration_devices
                if bool(item.get("selected"))
            ],
            request_id=str(uuid4()),
            created_at=_iso(self.clock()),
            adapter=self.adapter,
        )
        written = write_offline_request(path, payload)
        self.state_repository.save_offline_request(payload, now=self.clock())
        return written

    def import_offline_license(
        self,
        path: Path,
        host_public_keys: Mapping[str, str],
    ) -> VerifiedOfflineLicense:
        if not host_public_keys:
            raise OfflineLicenseConfigurationError(
                "Host Offline License verification key is not configured"
            )
        state = self._configured_state()
        request = self.state_repository.offline_request()
        if request is None:
            raise ValueError("Create an Offline License request before importing a license")
        try:
            trusted = issuer_keys()
        except EmergencyActivationError:
            raise OfflineLicenseConfigurationError("Offline License issuer is not configured") from None
        # Legacy callers provide a key map; it cannot introduce trust anchors.
        keys = {kid: key for kid, key in trusted.items() if host_public_keys.get(kid) == key}
        payload = load_offline_license(path)
        identity = load_or_create_installation_identity(self.vault, str(state["installation_id"]), create_if_missing=False)
        verified = verify_offline_license(payload, identity=identity, request_payload=request,
            host_public_keys=keys, now=self.clock(), adapter=self.adapter)
        devices = request.get("selected_devices")
        with registration_state_lock:
            self.state_repository.save_offline_license(
                license_id=verified.license_id,
                expires_at=verified.expires_at,
                kid=verified.kid,
                bound_devices=list(devices) if isinstance(devices, list) else [],
                signed_record={"request": request, "license": payload},
                now=self.clock(),
            )
            self.outbox.cancel_unsent(now=self.clock())
        self.status_changed.emit("offline_license")
        return verified

    def _configured_state(self) -> dict[str, object]:
        state = self.state_repository.internal()
        if state is None:
            raise ValueError("V5.2 runtime is not configured")
        return state

    def _after_work(self) -> None:
        if self._stopped:
            return
        future = self._future
        if future is not None:
            try:
                future.result()
            except Exception:
                self.state_repository.mark_status(
                    "needs_review", error_code="registration_worker_error", now=self.clock()
                )
        snapshot = self.snapshot()
        if self._started and snapshot.get("mode") == "online" and not self.timer.isActive():
            self.timer.start()
        self.status_changed.emit(str(snapshot["status"]))
