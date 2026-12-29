from __future__ import annotations

import csv
import re
from collections.abc import Callable
from dataclasses import replace
from ipaddress import ip_address
from typing import Protocol

from . import subject_identity as _subject_identity
from .connectors import (
    EMPTY_SUBJECT_DIRECTORY,
    AuthenticatedWebConnectionCounterConnector,
    LegacyAuthenticatedWebConnectionCounterConnector,
    LegacyWebConnectionCounterConnector,
    TlsPolicy,
    WebConnectionAuthenticationError,
    WebConnectionCounterConnector,
    WebConnectionError,
    WebCounterCollection,
)
from .credential_store import (
    PUBLIC_FACTORY_ADMIN_PASSWORDS,
    AdminCredential,
    CredentialStore,
    CredentialStoreError,
)
from .device_profiles import WebMeterProtocol, resolve_device_meter_profile
from .meter_export import (
    MeterCountExportConnector,
    MeterExportKind,
    MeterExportReader,
    MeterExportTable,
    report_serial,
    subject_export_counters,
    subject_name_map,
)
from .models import MeterReading, WebAuthState
from .mono_950i import is_950i_model
from .subject_identity import counter_name_is_placeholder

# คงชื่อที่ตัวอ่านรุ่นก่อนใช้ และให้ทั้งสองทางอ้างถึงฟังก์ชันเดียวกัน
_subject_name_is_placeholder = _subject_identity.subject_name_is_placeholder


def supports_track_directory(model: str, *, web_protocol: str = "auto") -> bool:
    """Use the same verified Account Track capability for scheduling and collection."""
    if not re.search(r"\bC450i\b", model or "", re.IGNORECASE):
        return False
    profile = resolve_device_meter_profile(model, web_protocol=web_protocol)
    return profile.web_scheme == "https" and profile.web_protocol == WebMeterProtocol.MODERN_JSON


class MeterExportReaderLike(Protocol):
    def read(self, host: str, kind: MeterExportKind) -> MeterExportTable: ...


class MeterReader:
    """Select one Administrator read attempt when available, otherwise use the public counter API."""

    def __init__(
        self,
        credential_store: CredentialStore,
        *,
        public_connector: WebConnectionCounterConnector | None = None,
        admin_connector: AuthenticatedWebConnectionCounterConnector | None = None,
        legacy_public_connector: LegacyWebConnectionCounterConnector | None = None,
        legacy_admin_connector: LegacyAuthenticatedWebConnectionCounterConnector | None = None,
        export_reader: MeterExportReaderLike | None = None,
        allow_implicit_name_export: bool = False,
        allow_subject_export_fallback: bool = False,
        tls_policy: TlsPolicy | None = None,
        public_factory_credentials: tuple[AdminCredential, ...] | None = None,
    ) -> None:
        self.credential_store = credential_store
        self.public_connector = public_connector
        self.admin_connector = admin_connector
        self.legacy_public_connector = legacy_public_connector
        self.legacy_admin_connector = legacy_admin_connector
        self.export_reader = export_reader
        self.allow_implicit_name_export = allow_implicit_name_export
        self.allow_subject_export_fallback = allow_subject_export_fallback
        self.tls_policy = tls_policy
        self._subject_name_cache: dict[
            tuple[str, MeterExportKind], tuple[tuple[str, str], frozenset, dict[str, str]]
        ] = {}
        self.public_factory_credentials = (
            tuple(AdminCredential(password=value) for value in PUBLIC_FACTORY_ADMIN_PASSWORDS)
            if public_factory_credentials is None
            else tuple(public_factory_credentials)
        )

    def save_credential(self, host: str, credential: AdminCredential) -> None:
        self.credential_store.save(self._host(host), credential)

    def delete_credential(self, host: str) -> None:
        self.credential_store.delete(self._host(host))


    def read(self, host: str, *, model: str = "", web_protocol: str | None = None,
             serial: str | None = None) -> MeterReading:
        host = self._host(host)
        # A scheduler passes an empty serial when this round did not verify the printer.
        # Standalone callers without SNMP retain model-scoped name enrichment.
        scope = None
        if serial is None or serial.strip():
            scope = (model.strip().casefold(), (serial or "").strip().casefold())
        warnings: list[str] = []
        if web_protocol is None:
            protocol_provider = getattr(self.credential_store, "web_protocol", None)
            web_protocol = protocol_provider(host) if callable(protocol_provider) else "auto"
        profile = resolve_device_meter_profile(model, web_protocol=web_protocol)
        # A 950i counter response identifies users by AuthNo, while its Meter
        # export has names but no registration numbers. Registration numbers
        # can have gaps; export row positions cannot prove that identity join.
        allow_positional_names = re.search(r"(?:\bbizhub\s*|\b)950i\b", model, re.IGNORECASE) is None
        policy_provider = getattr(self.credential_store, "tls_policy", None)
        tls_policy = self.tls_policy or (policy_provider(host) if callable(policy_provider) else TlsPolicy())
        tls_policy = replace(tls_policy, compatibility=profile.tls_compatibility)
        if tls_policy.mode == "insecure":
            warnings.append(
                "คำเตือน: ปิดการตรวจสอบ TLS certificate แบบ explicit compatibility; "
                "ควรเปลี่ยนเป็น trusted certificate หรือ fingerprint pinning"
            )
        public_connector = self.public_connector or WebConnectionCounterConnector(
            tls_policy=tls_policy,
            scheme=profile.web_scheme,
        )
        admin_connector = self.admin_connector or AuthenticatedWebConnectionCounterConnector(
            tls_policy=tls_policy,
            scheme=profile.web_scheme,
            read_user_registration=is_950i_model(model),
            read_track_registration=bool(scope and supports_track_directory(model, web_protocol=web_protocol)),
            mono_950i_model=model if is_950i_model(model) else "",
        )
        credential: AdminCredential | None = None
        try:
            credential = self.credential_store.load(host)
        except CredentialStoreError:
            warnings.append("อ่าน session credential ไม่สำเร็จ จึงใช้ public counter เท่านั้น")
        if profile.web_protocol == WebMeterProtocol.LEGACY_XML_PUBLIC:
            connector = self.legacy_public_connector or LegacyWebConnectionCounterConnector(
                tls_policy=tls_policy,
                scheme=profile.web_scheme,
            )
            result = connector.collect_result(host, scheme=profile.web_scheme)
            legacy_warnings = warnings + list(result.warnings)
            if not any(counter.subject_type for counter in result.counters):
                legacy_warnings.append(
                    "Legacy Web Connection ไม่เปิดเผยสถานะ User Authentication / Account Track ใน snapshot นี้"
                )
            return MeterReading.create(
                host,
                list(result.counters),
                result.source,
                result.auth_state,
                legacy_warnings,
            )
        if profile.web_protocol == WebMeterProtocol.LEGACY_XML_ADMIN:
            if credential is None and not profile.allow_factory_admin_credentials:
                raise WebConnectionAuthenticationError(
                    "รุ่นนี้ใช้ Counter XML แบบ Administrator; กรอกบัญชีในตั้งค่าเครื่องพิมพ์ก่อนทดสอบ "
                    "ยังไม่ได้ลองเข้าสู่ระบบหรือใช้รหัสเริ่มต้น",
                    diagnostic_code="admin_required",
                )
            connector = self.legacy_admin_connector or LegacyAuthenticatedWebConnectionCounterConnector(
                tls_policy=tls_policy,
                scheme=profile.web_scheme,
            )
            if credential is None:
                result = self._read_with_public_factory_credentials(
                    host,
                    lambda candidate: connector.collect_with_credential(
                        host,
                        candidate,
                        scheme=profile.web_scheme,
                    ),
                    warnings,
                )
            else:
                result = connector.collect_with_credential(
                    host,
                    credential,
                    scheme=profile.web_scheme,
                )
            legacy_warnings = warnings + list(result.warnings)
            if not any(counter.subject_type for counter in result.counters):
                legacy_warnings.append(
                    "Legacy Web Connection ไม่เปิดเผยสถานะ User Authentication / Account Track ใน snapshot นี้"
                )
            return MeterReading.create(
                host,
                list(result.counters),
                result.source,
                result.auth_state,
                legacy_warnings,
            )
        admin_failure: WebConnectionError | None = None
        if credential is not None:
            try:
                result = admin_connector.collect_with_credential(host, credential)
                counters = list(result.counters)
                counters, identity_warnings = self._enrich_subject_names(
                    host, counters, tls_policy, scope=scope, allow_positional_names=allow_positional_names,
                )
                notes = warnings + list(result.warnings) + identity_warnings
                if (self.allow_subject_export_fallback and result.missing_subject_exports
                        and result.auth_state == WebAuthState.ADMIN and profile.web_scheme == "https"
                        and serial and serial.strip()):
                    self._recover_subjects(host, serial, result.missing_subject_exports, counters, tls_policy, notes,
                                           track_directory=getattr(result, "track_directory", ()))
                return self._reading_from_collection(
                    host, counters, result, notes,
                )
            except WebConnectionError as err:
                admin_failure = err
                from services.support_diagnostics import diagnostic_report

                warnings.append(
                    "Administrator session ใช้งานไม่ได้หลังลองเพียงหนึ่งครั้ง; ใช้ public fallback เพื่อหลีกเลี่ยง lockout\n"
                    + diagnostic_report(err, stage="WEB / Administrator fallback", target=host)
                )
        try:
            result = public_connector.collect_result(host)
        except WebConnectionAuthenticationError:
            if credential is not None:
                # Public access being disabled does not explain why the
                # administrator read failed. Keep its original diagnostic.
                if admin_failure is not None:
                    raise admin_failure from None
                raise
            result = self._read_with_public_factory_credentials(
                host,
                lambda candidate: admin_connector.collect_with_credential(host, candidate),
                warnings,
            )
            counters = list(result.counters)
            counters, identity_warnings = self._enrich_subject_names(
                host, counters, tls_policy, scope=scope, allow_positional_names=allow_positional_names,
            )
            return self._reading_from_collection(
                host, counters, result, warnings + list(result.warnings) + identity_warnings,
            )
        except WebConnectionError:
            if isinstance(admin_failure, WebConnectionAuthenticationError):
                raise admin_failure from None
            raise
        auth_state = WebAuthState.PUBLIC_FALLBACK if warnings else WebAuthState.PUBLIC
        counters = list(result.counters)
        counters, identity_warnings = self._enrich_subject_names(
            host, counters, tls_policy, scope=scope, allow_positional_names=allow_positional_names,
        )
        reading = MeterReading.create(
            host,
            counters,
            result.source,
            auth_state,
            warnings + list(result.warnings) + identity_warnings,
        )
        return replace(reading, schema_version=result.schema_version)

    @staticmethod
    def _reading_from_collection(host: str, counters: list, result: WebCounterCollection, warnings: list[str]) -> MeterReading:
        reading = MeterReading.create(host, counters, result.source, result.auth_state, warnings)
        return replace(reading, schema_version=result.schema_version)

    def _read_with_public_factory_credentials(
        self,
        host: str,
        read: Callable[[AdminCredential], WebCounterCollection],
        warnings: list[str],
    ) -> WebCounterCollection:
        """Use only explicitly supplied candidates; production embeds none."""

        for candidate in self.public_factory_credentials:
            try:
                result = read(candidate)
            except WebConnectionAuthenticationError:
                continue
            try:
                self.credential_store.save(host, candidate)
            except CredentialStoreError:
                warnings.append(
                    "OS Credential Vault ยังบันทึกไม่ได้; "
                    "รอบถัดไปอาจต้องตรวจใหม่"
                )
            return result
        raise WebConnectionAuthenticationError(
            "กรุณากรอกรหัส Administrator ในตั้งค่าเครื่องพิมพ์", diagnostic_code='admin_required'
        ) from None

    def _export_source(self, tls_policy: TlsPolicy) -> MeterExportReaderLike:
        return self.export_reader or MeterExportReader(
            self.credential_store, connector=MeterCountExportConnector(tls_policy=tls_policy),
        )

    def _recover_subjects(self, host, serial, missing_exports, counters, tls_policy, notes, *, track_directory=()):
        """Keep the successful machine reading if the optional official export is unavailable."""
        source = self._export_source(tls_policy)
        for kind in dict.fromkeys(missing_exports):
            if kind not in {"User", "Track"}:
                continue
            present = {"user"} if kind == "User" else {"account", "track"}
            if any(counter.subject_type in present for counter in counters):
                continue
            try:
                table = source.read(host, kind)
                if table.kind != kind:
                    raise ValueError("Unexpected meter export type")
                recovered = subject_export_counters(table, serial)
                if kind == "Track" and track_directory:
                    recovered = AuthenticatedWebConnectionCounterConnector._attach_track_names(
                        recovered, dict(track_directory))
            except (CredentialStoreError, WebConnectionError, ValueError, OSError, csv.Error) as error:
                notes.append(f"{kind}: อ่านรายงาน Meter Count ไม่สำเร็จ ({type(error).__name__})")
            else:
                counters.extend(recovered)
                # The source is retained per counter. A resolved empty directory
                # must not leave Setup showing an incomplete subject read.
                if EMPTY_SUBJECT_DIRECTORY[kind] in notes:
                    notes.remove(EMPTY_SUBJECT_DIRECTORY[kind])

    def _enrich_subject_names(
        self,
        host: str,
        counters: list,
        tls_policy: TlsPolicy,
        *,
        scope: tuple[str, str] | None,
        allow_positional_names: bool = True,
    ) -> tuple[list, list[str]]:
        kinds: set[MeterExportKind] = set()
        evidence = {"User": set(), "Track": set()}
        for counter in counters:
            if not counter.subject_id or counter.subject_type not in {"user", "account", "track"}:
                continue
            kind = "User" if counter.subject_type == "user" else "Track"
            missing = counter_name_is_placeholder(counter)
            total = counter.count if counter.canonical_field.endswith(".total.total") else None
            evidence[kind].add((counter.subject_id, total, None if missing else counter.subject_name))
            if missing:
                kinds.add(kind)
        # ยกเลิกชื่อที่จำไว้ทันทีเมื่อเปลี่ยนเครื่อง รายชื่อ ยอด หรือชื่อจาก MFP
        # ตรวจเฉพาะเมื่ออ่าน Web อยู่แล้ว ไม่สร้างรอบอ่านเพิ่มหรือใช้ตำแหน่งแถวจับคู่
        for kind, values in evidence.items():
            cache_key = host, kind
            cached = self._subject_name_cache.get(cache_key)
            if cached and (not allow_positional_names or cached[:2] != (scope, frozenset(values))):
                self._subject_name_cache.pop(cache_key, None)
        if not kinds:
            return counters, []
        if scope is None:
            return counters, ["ยังยืนยัน Serial ของเครื่องไม่ได้ จึงแสดง ID ตามผลอ่านโดยตรง"]
        if not allow_positional_names:
            return counters, [
                "950i: ยังไม่ยืนยันคู่ AuthNo/Track ID กับชื่อใน Meter export; "
                "คงเลขบัญชีจากเครื่อง ไม่ใช้ลำดับแถวแทนเลขบัญชี"
            ]

        names_by_type: dict[str, dict[str, str]] = {}
        warnings: list[str] = []
        # The device's normal counter JSON may omit visible names. Long-lived
        # polling callers can opt in to a RAM Meter export. Reuse a positive
        # mapping only while this printer's roster and counters remain unchanged.
        export_reader = self.export_reader
        if export_reader is None and self.allow_implicit_name_export:
            export_reader = self._export_source(tls_policy)
        if export_reader is None:
            return counters, []
        for kind in sorted(kinds):
            subject_type = "user" if kind == "User" else "account"
            cache_key = (host, kind)
            cached = self._subject_name_cache.get(cache_key)
            if cached:
                names_by_type[subject_type] = cached[2]
                continue
            try:
                table = export_reader.read(host, kind)
                if table.kind != kind or (scope and scope[1] and report_serial(table).casefold() != scope[1]):
                    raise ValueError("Export identity does not match the observation")
                names = subject_name_map(table)
            except (CredentialStoreError, WebConnectionError, ValueError, OSError, csv.Error):
                warnings.append(f"อ่านชื่อ {kind} จาก RAM Meter export ไม่สำเร็จ; คง subject ID ไว้")
                continue
            if not names:
                warnings.append(f"RAM Meter export ไม่มีคู่ชื่อและ ID ของ {kind} ที่ยืนยันได้ จึงคง ID เดิม")
                continue
            if scope is not None:
                self._subject_name_cache[cache_key] = (scope, frozenset(evidence[kind]), names)
            names_by_type[subject_type] = names

        enriched = []
        for counter in counters:
            lookup_type = "account" if counter.subject_type == "track" else counter.subject_type
            name = names_by_type.get(lookup_type or "", {}).get(counter.subject_id or "")
            # ห้ามทำเลข 001 และ 1 ให้เป็นบัญชีเดียวกัน หรือใช้ตำแหน่งแถวเป็น ID
            if name and counter_name_is_placeholder(counter):
                counter = replace(counter, subject_name=name, subject_name_source="export")
            enriched.append(counter)
        return enriched, warnings

    @staticmethod
    def _host(value: str) -> str:
        host = value.strip()
        if not host:
            raise ValueError("กรุณาระบุ IP address หรือ hostname")
        try:
            ip_address(host)
        except ValueError:
            if any(char.isspace() for char in host) or "." not in host or "/" in host:
                raise ValueError("hostname ไม่ถูกต้อง") from None
        return host
