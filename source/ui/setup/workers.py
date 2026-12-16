"""Workers UI; owns its widgets and their lifecycle."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed
from concurrent.futures import wait as wait_futures
from dataclasses import dataclass, field, replace
from threading import Event

from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

from komi_snmp_profiler.connectors import (
    TlsPolicy,
    WebConnectionAuthenticationError,
    WebConnectionCertificateError,
    WebConnectionSessionBusyError,
    server_certificate_fingerprint,
)
from komi_snmp_profiler.credential_store import (
    AdminCredential,
    CredentialStore,
    CredentialStoreError,
    SessionCredentialStore,
)
from komi_snmp_profiler.device_profiles import WebMeterProtocol, resolve_device_meter_profile
from komi_snmp_profiler.meter import MeterReader
from komi_snmp_profiler.models import WebAuthState
from services.device_config import DeviceConfig
from services.pipeline_log import pipeline_log
from services.secondary_setup import SecondaryPeerCandidate, SecondaryPeerClient
from services import setup_lab_default
from services.setup_connectivity import SetupConnectivityReport, check_setup_connectivity
from services.snmp_probe import SnmpTotalProbe


def is_konica_minolta(model: str) -> bool:
    return any(token in (model or "").casefold() for token in ("konica", "minolta", "bizhub"))


def device_test_key(device: DeviceConfig) -> str:
    """Bind a test to its connection settings without retaining plaintext secrets."""
    values = (device.host, device.serial, device.username, device.password, device.tls_mode,
              device.tls_fingerprint, device.web_protocol)
    return hashlib.sha256(json.dumps(values).encode("utf-8")).hexdigest()


def setup_account_ref(host: str, serial: str, policy: TlsPolicy) -> str:
    """Stable, local vault key independent of the database and printer slot."""
    serial = (serial or "").strip().upper()
    if not host or serial in {"", "—", "-", "UNKNOWN", "N/A"} or policy.mode not in {"system", "fingerprint"}:
        return ""
    identity = (host.strip().lower(), serial, policy.mode, policy.fingerprint_sha256)
    return "komi-v53:setup:" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


@dataclass(frozen=True)
class DeviceTestResult:
    """One immutable device-test result bound to a scan endpoint and test run."""

    generation: int
    host: str
    slot: int
    payload: dict
    connection_key: str = ""
    restored_account: AdminCredential | None = field(default=None, repr=False, compare=False)
    used_factory: bool = False


class DeviceTestWorker(QObject):
    result = pyqtSignal(object)
    finished = pyqtSignal()

    def __init__(
        self,
        devices: list[DeviceConfig],
        *,
        snmp_port: int = 161,
        web_port: int = 443,
        endpoint_ports: dict[str, tuple[int, int]] | None = None,
        generation: int = 0,
        restore_account: Callable[[], CredentialStore] | None = None,
        restore_hosts: frozenset[str] = frozenset(),
        lab_factory_host: str | None = None,
        use_factory: bool = False,
    ) -> None:
        super().__init__()
        self.devices = devices
        self.snmp_port = snmp_port
        self.web_port = web_port
        self.endpoint_ports = endpoint_ports or {}
        self.generation = generation
        self.restore_account = restore_account
        self.restore_hosts = restore_hosts
        self.lab_factory_host = lab_factory_host
        self.use_factory = use_factory
        self._restored = SessionCredentialStore()

    def _remembered_account(self, device, probe_result, policy, profile) -> AdminCredential | None:
        if (self.restore_account is None or device.host not in self.restore_hosts
                or profile.web_scheme != "https" or profile.web_protocol == WebMeterProtocol.LEGACY_XML_PUBLIC
                or probe_result is None or not probe_result.serial
                or (device.serial and device.serial.strip() != probe_result.serial.strip())):
            return None
        reference = setup_account_ref(device.host, probe_result.serial, policy)
        if not reference:
            return None
        try:
            account = self.restore_account().load(reference)
        except CredentialStoreError:
            return None
        if account and policy.mode == "fingerprint":
            actual = server_certificate_fingerprint(device.host, tls_policy=policy)
            if actual != policy.fingerprint_sha256:
                error = WebConnectionCertificateError("ใบรับรองของเครื่องพิมพ์เปลี่ยนไป")
                error.diagnostic_code = "certificate_pin"
                raise error
        return account

    def _test(self, device: DeviceConfig) -> dict:
        snmp_port, web_port = self.endpoint_ports.get(
            device.host, (self.snmp_port, self.web_port)
        )
        probe_result = None
        reading = None
        errors: list[str] = []
        tls_mode = device.tls_mode
        tls_fingerprint = device.tls_fingerprint
        credential_required = False
        session_busy = False
        public_only = False
        identity_changed = False
        account_supplied = bool(device.password)
        pipeline_log.append(
            stage="POLICY",
            action="Setup Test All",
            device_slot=device.slot,
            device_name=device.name,
            host=device.host,
            target="SNMP + Web Connection",
            value="concurrent test",
            status="request",
        )
        try:
            pipeline_log.append(
                stage="SNMP",
                action="Setup probe request",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target="Printer-MIB Total / Model / Serial",
                status="request",
            )
            probe_result = SnmpTotalProbe(port=snmp_port).read(device.host)
            for oid, value in probe_result.oid_values:
                pipeline_log.append(
                    stage="SNMP",
                    action="Setup Total Meter response" if oid == probe_result.total_oid else "Setup OID response",
                    device_slot=device.slot,
                    device_name=device.name,
                    host=device.host,
                    target=oid,
                    value=value,
                    status="ok",
                )
        except Exception as exc:
            from services.support_diagnostics import diagnostic_report
            errors.append(diagnostic_report(exc, stage='SNMP / Setup', target=f'{device.host}:{snmp_port}', device=device.name))
            pipeline_log.append(
                stage="SNMP",
                action="Setup probe failed",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                value=exc,
                status="error",
            )
        try:
            web_host = device.host if web_port == 443 else f"{device.host}:{web_port}"
            self._restored.delete(device.host)
            pipeline_log.append(
                stage="WEB",
                action="Setup Web read request",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=f"https://{web_host}/wcd",
                status="request",
            )
            if web_port != 443 and device.host in {"127.0.0.1", "localhost", "::1"}:
                tls_policy = TlsPolicy(mode="insecure")
            else:
                tls_policy = TlsPolicy(
                    mode=tls_mode,
                    fingerprint_sha256=tls_fingerprint,
                )
            meter_model = (probe_result.model if probe_result is not None else "") or device.model
            profile = resolve_device_meter_profile(meter_model, web_protocol=device.web_protocol)
            public_only = profile.web_scheme != "https" or profile.web_protocol == WebMeterProtocol.LEGACY_XML_PUBLIC
            if self.use_factory:
                # A user chose the preset for one selected printer. Recheck the
                # same SNMP filter as discovery before using the account.
                if (len(self.devices) != 1 or (snmp_port, web_port) != (161, 443)
                        or public_only or device.web_protocol != "auto" or device.password
                        or tls_policy.mode not in {"system", "fingerprint"} or probe_result is None
                        or not is_konica_minolta(probe_result.model)
                        or (device.serial and device.serial.strip() != probe_result.serial)):
                    identity_changed = True
                    raise ValueError("ยืนยันเครื่องพิมพ์ที่เลือกไม่ได้ กรุณาตรวจสอบเครื่องอีกครั้ง")
            if device.host == self.lab_factory_host:
                # Do not send a candidate without a fresh identity match and a pre-approved HTTPS pin.
                if (public_only or tls_policy.mode != "fingerprint" or not tls_fingerprint
                        or probe_result is None or not probe_result.serial
                        or not device.serial or device.serial.strip() != probe_result.serial.strip()
                        or "c450i" not in str(probe_result.model or "").lower()):
                    identity_changed = True
                    raise ValueError("ยังยืนยันเครื่องทดสอบไม่ได้ ไม่ได้ส่งรหัส")
            if (device.password and device.serial and probe_result is not None and probe_result.serial
                    and device.serial.strip() != probe_result.serial.strip()):
                identity_changed = True
                raise ValueError("Serial ของเครื่องพิมพ์เปลี่ยนไป กรุณายืนยันเครื่องอีกครั้งก่อนใช้บัญชี")

            def read_with_policy(policy: TlsPolicy):
                nonlocal account_supplied
                store = SessionCredentialStore()
                restored = None
                if self.use_factory:
                    restored = AdminCredential(password=setup_lab_default.PUBLIC_DEFAULT)
                    store.save(web_host, restored)
                elif device.password and not public_only:
                    store.save(web_host, AdminCredential(username=device.username, password=device.password))
                elif web_port == 443 and snmp_port == 161:
                    # Never reuse the system-trust credential on a certificate fallback.
                    restored = self._remembered_account(device, probe_result, policy, profile)
                    if restored:
                        store.save(web_host, restored)
                account_supplied |= restored is not None
                reader = MeterReader(
                    store,
                    tls_policy=policy,
                    allow_implicit_name_export=True,
                    allow_subject_export_fallback=True,
                )
                try:
                    result = reader.read(web_host, model=meter_model, web_protocol=device.web_protocol,
                                         serial=probe_result.serial if probe_result is not None else "")
                    if restored and result.auth_state == WebAuthState.ADMIN:
                        self._restored.save(device.host, restored)
                    return result
                except Exception as error:
                    error.diagnostic_profile = profile.profile_id
                    error.diagnostic_protocol = profile.web_protocol.value
                    raise

            try:
                reading = read_with_policy(tls_policy)
            except WebConnectionCertificateError:
                if tls_policy.mode != "system" or self.use_factory:
                    raise
                compatibility_policy = replace(
                    tls_policy,
                    compatibility=profile.tls_compatibility,
                )
                tls_fingerprint = (
                    server_certificate_fingerprint(web_host)
                    if profile.profile_id == "generic"
                    else server_certificate_fingerprint(
                        web_host,
                        tls_policy=compatibility_policy,
                    )
                )
                tls_mode = "fingerprint"
                reading = read_with_policy(
                    TlsPolicy(
                        mode="fingerprint",
                        fingerprint_sha256=tls_fingerprint,
                        compatibility=profile.tls_compatibility,
                    )
                )

            # Virtual printer endpoints use a separate Web port. Bind verified
            # evidence to the configured device host, keeping unexpected hosts
            # untouched so baseline validation can reject them.
            if web_host != device.host and reading.host == web_host:
                reading = replace(reading, host=device.host)
            pipeline_log.append(
                stage="WEB",
                action="Setup Web read complete",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                target=reading.source,
                value=f"{len(reading.counters)} counters",
                detail=f"auth={reading.auth_state.value}",
                status="ok",
            )
        except WebConnectionAuthenticationError as exc:
            credential_required = True
            from services.support_diagnostics import diagnostic_report
            errors.append(diagnostic_report(exc, stage='WEB / Setup', target=web_host, device=device.name))
            pipeline_log.append(
                stage="WEB",
                action="Setup Web credential required",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                value=exc,
                status="warning",
            )
        except WebConnectionSessionBusyError as exc:
            session_busy = True
            from services.support_diagnostics import diagnostic_report
            errors.append(diagnostic_report(exc, stage='WEB / Setup', target=web_host, device=device.name))
            pipeline_log.append(
                stage="WEB",
                action="Setup Web Connection session busy",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                value=exc,
                status="warning",
            )
        except Exception as exc:
            from services.support_diagnostics import diagnostic_report
            errors.append(diagnostic_report(exc, stage='WEB / Setup', target=device.host, device=device.name))
            pipeline_log.append(
                stage="WEB",
                action="Setup Web read failed",
                device_slot=device.slot,
                device_name=device.name,
                host=device.host,
                value=exc,
                status="error",
            )
        from komi_snmp_profiler.models import PUBLIC_USER_DISABLED_MARKER
        from services.support_diagnostics import safe_text

        web_warnings = tuple(
            safe_text(warning) for warning in (reading.warnings if reading is not None else ())
            if warning != PUBLIC_USER_DISABLED_MARKER
        )
        return {
            "online": probe_result is not None or reading is not None,
            "snmp_ok": probe_result is not None,
            "model": probe_result.model if probe_result else "",
            "serial": probe_result.serial if probe_result else "",
            "total": probe_result.total if probe_result else None,
            "web_ok": reading is not None,
            "meter_reading": reading,
            "error": "\n\n".join(errors),
            "tls_mode": tls_mode,
            "tls_fingerprint": tls_fingerprint,
            "web_auth_state": reading.auth_state.value if reading is not None else "",
            "public_only": public_only,
            "identity_changed": identity_changed,
            "web_warnings": web_warnings,
            "credential_required": credential_required,
            "account_supplied": account_supplied,
            "session_busy": session_busy,
        }

    @pyqtSlot()
    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {executor.submit(self._test, device): device for device in self.devices}
            for future in as_completed(futures):
                device = futures[future]
                try:
                    payload = future.result()
                except Exception as exc:
                    payload = {"online": False, "model": "", "serial": "", "total": None, "web_ok": False, "error": str(exc)}
                restored = self._restored.load(device.host) if payload.get("web_ok") else None
                self._restored.delete(device.host)
                self.result.emit(
                    DeviceTestResult(
                        generation=self.generation,
                        host=device.host,
                        slot=device.slot,
                        payload=payload,
                        connection_key=device_test_key(device),
                        restored_account=restored,
                        used_factory=self.use_factory,
                    )
                )
        self.finished.emit()


class NetworkDiscoveryWorker(QObject):
    """Find Konica Minolta devices on the active /24 without blocking the wizard."""

    result = pyqtSignal(object)
    progress = pyqtSignal(str)
    progress_count = pyqtSignal(int, int)
    finished = pyqtSignal()

    def __init__(self, hosts: list[str] | None = None, *, snmp_port: int = 161) -> None:
        super().__init__()
        self.hosts = hosts
        self.snmp_port = snmp_port
        self._cancel_requested = Event()

    def cancel(self) -> None:
        """Cancel queued discovery immediately without waiting for SNMP timeout."""
        self._cancel_requested.set()

    def _is_cancelled(self) -> bool:
        return (
            self._cancel_requested.is_set()
            or QThread.currentThread().isInterruptionRequested()
        )

    @staticmethod
    def _local_network() -> ipaddress.IPv4Network:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.connect(("8.8.8.8", 80))
            address = client.getsockname()[0]
        return ipaddress.ip_network(f"{address}/24", strict=False)

    def _probe(self, host: str) -> dict | None:
        try:
            result = SnmpTotalProbe(timeout=0.6, retries=0, port=self.snmp_port).read(host)
        except Exception:
            return None
        model = result.model.strip()
        if not is_konica_minolta(model):
            return None
        return {"host": host, "model": model, "serial": result.serial.strip(), "total": result.total}

    @pyqtSlot()
    def run(self) -> None:
        executor: ThreadPoolExecutor | None = None
        futures = []
        try:
            if self.hosts is None:
                network = self._local_network()
                hosts = [str(host) for host in network.hosts()]
                scope = network.with_prefixlen
            else:
                hosts = self.hosts
                scope = f"IP {hosts[0]} – {hosts[-1]}" if hosts else "ช่วง IP ว่าง"
            if not hosts:
                raise ValueError("ไม่พบ IP สำหรับสแกน")
            self.progress.emit(f"กำลังสแกน Konica Minolta ใน {scope}…")
            total_hosts = len(hosts)
            completed_hosts = 0
            self.progress_count.emit(completed_hosts, total_hosts)
            # Keep only a bounded batch in flight. Submitting an entire /24 at
            # once made cancellation race with ThreadPoolExecutor while it was
            # still creating workers, which could leave dozens of probes alive
            # after the Wizard had already reported cancellation.
            max_workers = 16
            executor = ThreadPoolExecutor(max_workers=max_workers)
            host_iter = iter(hosts)
            pending = set()

            def fill_queue() -> None:
                while len(pending) < max_workers and not self._is_cancelled():
                    try:
                        host = next(host_iter)
                    except StopIteration:
                        break
                    future = executor.submit(self._probe, host)
                    futures.append(future)
                    pending.add(future)

            fill_queue()
            while pending and not self._is_cancelled():
                done, pending = wait_futures(
                    pending,
                    timeout=0.05,
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    completed_hosts += 1
                    self.progress_count.emit(completed_hosts, total_hosts)
                    if not self._is_cancelled():
                        found = future.result()
                        if found:
                            self.result.emit(found)
                fill_queue()
            if self._is_cancelled():
                self.progress.emit("ยกเลิกการค้นหาแล้ว")
            else:
                self.progress.emit("สแกนเครือข่ายเสร็จแล้ว")
        except Exception as exc:
            if not self._is_cancelled():
                self.progress.emit(f"สแกนอัตโนมัติไม่ได้: {exc}")
        finally:
            if executor is not None:
                for future in futures:
                    future.cancel()
                executor.shutdown(wait=False, cancel_futures=True)
            self.finished.emit()


class SecondaryPeerDiscoveryWorker(QObject):
    """Discover configured KOMI Primary Desktops without blocking first run."""

    finished = pyqtSignal(object, str)

    def __init__(self, hosts: list[str] | None = None, *, port: int = 3083) -> None:
        super().__init__()
        self.hosts = hosts
        self.port = port

    @pyqtSlot()
    def run(self) -> None:
        try:
            client = SecondaryPeerClient(port=self.port)
            candidates = client.discover(list(self.hosts)) if self.hosts is not None else client.discover_lan()
            self.finished.emit(candidates, "")
        except Exception as exc:
            self.finished.emit([], str(exc))


class SetupConnectivityWorker(QObject):
    """Run first-page Host checks without blocking the Wizard UI."""

    finished = pyqtSignal(object, str)

    def __init__(self, probe: Callable[[], SetupConnectivityReport] | None = None) -> None:
        super().__init__()
        self.probe = probe or check_setup_connectivity

    @pyqtSlot()
    def run(self) -> None:
        try:
            self.finished.emit(self.probe(), "")
        except Exception as exc:
            # Keep diagnostics free of arbitrary exception text, which could
            # contain a proxy URL or another environment-specific secret.
            self.finished.emit(None, type(exc).__name__)


class SecondarySnapshotWorker(QObject):
    """Fetch the allow-listed setup snapshot after the user confirms Sync."""

    finished = pyqtSignal(object, str)

    def __init__(self, candidate: SecondaryPeerCandidate) -> None:
        super().__init__()
        self.candidate = candidate
        self.cancelled = Event()

    @pyqtSlot()
    def run(self) -> None:
        try:
            preview = SecondaryPeerClient().prepare_enrollment(self.candidate, cancelled=self.cancelled.is_set)
            self.finished.emit(preview, "")
        except Exception as exc:
            self.finished.emit({}, str(exc))


class EnrollmentCommitWorker(QObject):
    finished = pyqtSignal(str)

    def __init__(self, preview, settings, repository, devices):
        super().__init__()
        self.preview, self.settings = preview, settings
        self.repository, self.devices = repository, devices

    @pyqtSlot()
    def run(self):
        try:
            self.preview.commit(local_settings=self.settings, repository=self.repository, devices=self.devices)
            self.finished.emit('')
        except Exception as error:
            self.finished.emit(str(error))
