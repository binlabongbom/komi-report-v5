"""Read-only LAN API for KOMI Report V5 Web Edition.

The API reuses the desktop database and reporting services.  It exposes only
report-safe fields, never printer credentials, and never implements a second
billing formula.
"""

from __future__ import annotations

import logging
import os
import re
from collections import OrderedDict, defaultdict
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from threading import Lock
from time import monotonic
from typing import Literal, NamedTuple
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, RootModel

from config import PACKAGE_VERSION
from database import get_cfg, get_db_path, init_db, report_read_database
from observability import configure_logging
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.monthly_history import HistoryGranularity, load_usage_history
from services.peer_sync_authorization import (
    PeerSyncAuthorizationError,
    claim_pairing_window,
    consume_pairing_token,
)
from services.polling import PollingPolicy
from services.pricing import PricingRepository
from services.report_scope import report_slots
from services.report_snapshot import report_last_sync
from services.report_source_consistency import ReportSourceAmbiguity, read_group_report, read_with_projection_retry
from services.report_subject_names import build_subject_name_index, printer_user_key
from services.report_user_counters import load_user_counter_history
from services.reporting_facade import ReportReadService
from services.roaming_report import usage_evidence
from services.secondary_setup import (
    PEER_SYNC_TOKEN_HEADER,
    primary_discovery_payload,
    primary_setup_snapshot,
)
from services.subject_history import load_subject_history
from services.sync_schedule import build_daily_timeline, load_schedule_windows
from services.usage import current_device_identity
from ui.web_read_status import web_error_code

log = logging.getLogger(__name__)
MAX_PAGE_LIMIT = 500
_user_pages_lock = Lock()
_USER_PAGE_TTL = 120.0


class _ReportRows(NamedTuple):
    created: float
    period: tuple[date, date] | None
    users: list[dict]
    history: list[dict] | None


_user_pages: OrderedDict[str, _ReportRows] = OrderedDict()


def _user_page_snapshot(token: str | None, selected, payload, *, history=None, read_history=False):
    """Keep paged report rows from one immutable read for a bounded interval."""
    now = monotonic()
    with _user_pages_lock:
        for key, rows in tuple(_user_pages.items()):
            if now - rows.created > _USER_PAGE_TTL:
                _user_pages.pop(key, None)
        if token:
            saved = _user_pages.get(token)
            if saved is None:
                raise HTTPException(status_code=410, detail="Report page expired; refresh the report")
            if selected is not None and selected != saved.period:
                raise HTTPException(status_code=400, detail="Report period does not match page")
            if read_history and saved.history is None:
                raise HTTPException(status_code=400, detail="No daily chart in this report page")
            _user_pages.move_to_end(token)
            return token, saved.period, saved.history if read_history else saved.users
        token = uuid4().hex
        _user_pages[token] = _ReportRows(now, selected, payload, history)
        while len(_user_pages) > 4:
            _user_pages.popitem(last=False)
        return token, selected, payload


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(ApiModel):
    status: str
    server_time: str
    device_count: int
    online_count: int


class DeviceOut(ApiModel):
    slot: int
    name: str
    host: str
    model: str
    serial: str
    status: str
    last_checked_at: str | None
    last_success_at: str | None
    last_total: int | None
    status_detail: str


class DeviceListResponse(ApiModel):
    items: list[DeviceOut]


class PeerDiscoveryResponse(ApiModel):
    contract: str
    ready: bool
    company_name: str
    printer_count: int
    version: str


class PeerContactDocument(ApiModel):
    format: Literal['komi.lan.member.v1']
    group_id: str = Field(pattern='^[0-9a-f]{64}$')
    member_id: str = Field(min_length=1, max_length=256)
    origin: str = Field(min_length=1, max_length=256)
    public_key: str = Field(min_length=43, max_length=44)
    certificate: str = Field(min_length=1, max_length=16384)
    url: str = Field(min_length=1, max_length=300)
    generation: int = Field(ge=1, lt=2**63)


class PeerContactResponse(ApiModel):
    document: PeerContactDocument
    signature: str = Field(min_length=86, max_length=88)
    proof: str = Field(pattern='^[0-9a-f]{64}$')


class PeerPriceOut(ApiModel):
    a3_color: float
    a3_bw: float
    a4_color: float
    a4_bw: float


class PeerDeviceOut(ApiModel):
    slot: int
    name: str
    host: str
    model: str
    serial: str
    tls_mode: str
    tls_fingerprint: str
    prices: PeerPriceOut


class PeerOrganizationOut(ApiModel):
    company_name: str
    first_started_at: str
    primary_installation_id: str


class PeerSettingsOut(ApiModel):
    pricing_mode: str
    billing_day: int
    waste_paper_pct: float
    work_start: str
    work_end: str
    sync_schedule_windows: str = ""


class PeerClaimRequest(ApiModel):
    token: str


class PeerClaimResponse(ApiModel):
    accepted: bool
    expires_in_seconds: int


class PeerSetupSnapshotResponse(ApiModel):
    contract: str
    generated_at: str
    organization: PeerOrganizationOut
    settings: PeerSettingsOut
    devices: list[PeerDeviceOut]


class PeriodOut(ApiModel):
    start: str
    end: str


class PeerSharedOrganizationOut(ApiModel):
    company_name: str
    first_started_at: str


class PeerSharedSettingsOut(ApiModel):
    organization: PeerSharedOrganizationOut
    settings: PeerSettingsOut
    devices: list[PeerDeviceOut]


class PeerSharedDeviceOut(ApiModel):
    slot: int
    name: str
    host: str
    model: str
    serial: str
    tls_mode: str
    tls_fingerprint: str


class PeerDatedPriceOut(PeerPriceOut):
    # Preserve JSON number representation: it participates in the revision hash.
    a3_color: float | int
    a3_bw: float | int
    a4_color: float | int
    a4_bw: float | int
    slot: int
    effective_date: str


class PeerSharedSettingsV2Out(ApiModel):
    format_version: Literal[2]
    organization: PeerSharedOrganizationOut
    settings: PeerSettingsOut
    devices: list[PeerSharedDeviceOut]
    price_history: list[PeerDatedPriceOut]


class PeerSlotEpochReference(ApiModel):
    slot: int = Field(ge=0, le=2)
    epoch_id: str


class PeerSharedSettingsV3Out(PeerSharedSettingsV2Out):
    format_version: Literal[3]
    slot_epochs: list[PeerSlotEpochReference]


class PeerSettingsRevisionOut(ApiModel):
    parents: list[str]
    payload: PeerSharedSettingsV3Out | PeerSharedSettingsV2Out | PeerSharedSettingsOut
    actor: str
    created_at: str
    reason: str


class PeerSettingsHistoryResponse(ApiModel):
    contract: Literal["komi-peer-settings-history/v1"]
    head: str
    revisions: dict[str, PeerSettingsRevisionOut]


class PeerSettingsPageResponse(ApiModel):
    contract: Literal["komi-peer-settings-page/v1"]
    head: str
    offset: int
    next_offset: int | None
    revisions: dict[str, PeerSettingsRevisionOut]


class PeriodListResponse(ApiModel):
    billing_day: int
    items: list[PeriodOut]


class UsageOut(ApiModel):
    remarks: list[str] = Field(default_factory=list)
    device_slot: int
    period_start: str
    period_end: str
    total: float
    a3_color: float
    a3_bw: float
    a4_color: float
    a4_bw: float
    scan: float
    gross_cost: float
    net_cost: float
    day_count: int
    incomplete_days: int
    held_days: int
    device_identity: str
    device_name_snapshot: str
    device_serial_snapshot: str
    color: float
    bw: float
    confirmed_total: float
    confirmed_gross_cost: float
    confirmed_net_cost: float
    provisional_total: float
    provisional_a3_color: float
    provisional_a3_bw: float
    provisional_a4_color: float
    provisional_a4_bw: float
    provisional_print_color: float
    provisional_print_bw: float
    provisional_copy_color: float
    provisional_copy_bw: float
    provisional_scan: float
    provisional_gross_cost: float
    provisional_net_cost: float
    provisional_days: int
    provisional_cost_available: bool
    print_a3_color: float
    print_a4_color: float
    print_a3_bw: float
    print_a4_bw: float
    print_other: float
    copy_a3_color: float
    copy_a4_color: float
    copy_a3_bw: float
    copy_a4_bw: float
    copy_other: float
    provisional_print_a3_color: float
    provisional_print_a4_color: float
    provisional_print_a3_bw: float
    provisional_print_a4_bw: float
    provisional_print_other: float
    provisional_copy_a3_color: float
    provisional_copy_a4_color: float
    provisional_copy_a3_bw: float
    provisional_copy_a4_bw: float
    provisional_copy_other: float
    print_available: bool
    copy_available: bool


class DeviceUsageOut(DeviceOut):
    device_identity: str
    is_current_identity: bool
    usage: UsageOut


class OverviewTotals(ApiModel):
    usage: float
    color: float
    bw: float
    scan: float
    print_color: float
    print_bw: float
    copy_color: float
    copy_bw: float
    print_available: bool
    copy_available: bool
    gross_cost: float
    net_cost: float
    incomplete_days: int
    held_days: int
    confirmed_usage: float
    confirmed_net_cost: float
    provisional_usage: float
    provisional_net_cost: float
    provisional_days: int
    provisional_cost_available: bool


class TopUserOut(ApiModel):
    name: str
    type: str
    usage: float
    usage_available: bool = True
    needs_review: bool
    device_identities: list[str]


class DataQualityOut(ApiModel):
    status: str
    incomplete_days: int
    held_days: int
    subject_warnings: int
    mixed_identity_slots: list[int]
    historical_identity_slots: list[int]
    provisional_days: int


class OverviewResponse(ApiModel):
    period: PeriodOut | None
    billing_day: int
    waste_pct: float
    last_sync_at: str | None
    totals: OverviewTotals
    devices: list[DeviceUsageOut]
    top_users: list[TopUserOut]
    data_quality: DataQualityOut
    empty: bool


class HistoryItemOut(ApiModel):
    remarks: list[str] = Field(default_factory=list)
    period_start: str
    period_end: str
    usage: float
    color: float
    bw: float
    scan: float
    net_cost: float
    incomplete_days: int
    held_days: int
    device_identities: list[str]
    mixed_identity_slots: list[int]
    provisional_usage: float
    provisional_net_cost: float
    provisional_days: int
    provisional_cost_available: bool


class HistoryResponse(ApiModel):
    granularity: HistoryGranularity
    total: int
    limit: int
    offset: int
    next_offset: int | None
    items: list[HistoryItemOut]


class UserOut(ApiModel):
    device_slot: int
    device_identity: str
    device_name_snapshot: str
    device_serial_snapshot: str
    subject_type: str
    subject_id: str
    subject_name: str
    report_user_key: str = ""
    report_device_identity: str = ""
    usage: float
    usage_available: bool = True
    interval_usage: float | None = None
    latest_total: float | None
    needs_review: bool
    warnings: list[str]
    gap_intervals: list[tuple[str, str, float, str]] = Field(default_factory=list)


class UserGroupOut(ApiModel):
    report_user_key: str
    subject_type: str
    subject_name: str
    usage: float
    usage_available: bool
    needs_review: bool
    sources: list[UserOut]


class UserReportResponse(ApiModel):
    period_start: str | None
    period_end: str | None
    total: int
    limit: int
    offset: int
    next_offset: int | None
    snapshot_token: str
    items: list[UserOut | UserGroupOut]


class BrowserReport(ApiModel):
    overview: OverviewResponse
    history: HistoryResponse
    devices: DeviceListResponse
    users: UserReportResponse


class BrowserOverviewResponse(RootModel[OverviewResponse | BrowserReport]):
    pass


class SyncDeviceOut(ApiModel):
    slot: int
    name: str
    host: str
    status: str
    last_checked_at: str | None
    last_success_at: str | None
    next_poll_at: str | None
    sample_count_today: int
    heartbeat_count_today: int
    last_cache_status: str
    status_detail: str


class TimelineOut(ApiModel):
    time_range: str
    mode: str
    snmp: str
    web: str
    ram: str
    database: str
    note: str


class SyncStatusResponse(ApiModel):
    server_time: str
    snmp_interval_minutes: int
    devices: list[SyncDeviceOut]
    timeline: list[TimelineOut]


class PriceOut(ApiModel):
    a3_color: float
    a3_bw: float
    a4_color: float
    a4_bw: float


class DevicePriceOut(ApiModel):
    slot: int
    name: str
    prices: PriceOut


class SettingsResponse(ApiModel):
    mode: Literal["read_only"] = "read_only"
    billing_day: int
    waste_pct: float
    work_start: str
    work_end: str
    snmp_interval_minutes: int
    web_interval_minutes: int
    peak_web_interval_minutes: int
    device_prices: list[DevicePriceOut]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    init_db()
    responder = None
    if os.environ.get("KOMI_DISCOVERY_DISABLED") != "1" and os.environ.get("KOMI_V53_WEB_PORT"):
        from database import _open
        from services.lan_discovery import DiscoveryResponder
        from services.secondary_setup import _active_ipv4_subnets
        with _open(commit=False) as conn:
            ready = bool(get_cfg("company_name", "") and conn.execute(
                "SELECT 1 FROM devices WHERE enabled=1 LIMIT 1").fetchone())
        responder = DiscoveryResponder(lambda: [network for _, network in _active_ipv4_subnets()],
            https_port=lambda: os.environ["KOMI_V53_WEB_PORT"], ready=lambda: ready)
        responder.start()
    try:
        yield
    finally:
        if responder is not None:
            responder.stop()


app = FastAPI(
    title="KOMI Report V5 LAN API",
    version=PACKAGE_VERSION,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    """Return a correlation ID for support without changing route payloads."""

    request_id = request.headers.get("X-Request-ID") or uuid4().hex
    try:
        response = await call_next(request)
    except Exception:
        log.exception(
            "api request failed",
            extra={"event": "api_request_failed", "request_id": request_id, "operation": request.url.path},
        )
        raise
    response.headers["X-Request-ID"] = request_id
    return response


def _devices() -> list:
    return DeviceConfigRepository().list(enabled_only=True)


def _report_service() -> ReportReadService:
    """Keep route presentation separate from report storage/query details."""

    return ReportReadService(
        usage_loader=load_usage_history,
        subject_loader=load_subject_history,
        slots_loader=report_slots,
    )


def _page(items: list[dict], *, limit: int, offset: int) -> dict:
    total = len(items)
    next_offset = offset + limit if offset + limit < total else None
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": next_offset,
        "items": items[offset : offset + limit],
    }


def _redact_status_detail(value: str, *, secrets: tuple[str, ...] = ()) -> str:
    # ส่งเฉพาะรหัสสาธารณะ ไม่ส่งหลักฐานดิบ ชื่อบัญชี หรือตำแหน่งไฟล์ไปยังเบราว์เซอร์
    from services.error_codes import ERROR_CODES
    from services.slot_runtime import serial_issue
    if issue := serial_issue(value):
        return f"SNMP / Serial [{ERROR_CODES[issue]}]"
    if code := web_error_code(value):
        return f"WEB / Meter [{code}]"
    text = str(value or "")
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    patterns = (
        r"(?i)\b(basic|bearer)\s+[A-Za-z0-9._~+/=-]+",
        r"(?i)(password|passwd|pwd|community|authorization)\s*[:=]\s*(?:(?:basic|bearer)\s+)?[^\s,;]+",
        r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@",
    )
    for pattern in patterns:
        text = re.sub(pattern, lambda match: match.group(0).split("=", 1)[0] + "=[redacted]" if "=" in match.group(0) else "[redacted]", text)
    return text[:240]


def _device_payload(device) -> dict:
    return {
        "slot": device.slot,
        "name": device.name,
        "host": device.host,
        "model": device.model,
        "serial": device.serial,
        "status": device.connection_status,
        "last_checked_at": device.last_checked_at,
        "last_success_at": device.last_success_at,
        "last_total": device.last_total,
        "status_detail": _redact_status_detail(device.last_error, secrets=(device.password, device.username)),
    }


def _usage_payload(record) -> dict:
    # Only publish Web fields. Desktop evidence and per-category ledger details
    # can grow independently without changing the API or deep-copying history.
    result = {name: getattr(record, name) for name in UsageOut.model_fields if hasattr(record, name)}
    result["period_start"] = record.period_start.isoformat()
    result["period_end"] = record.period_end.isoformat()
    result["confirmed_total"] = record.total
    result["confirmed_gross_cost"] = record.gross_cost
    result["confirmed_net_cost"] = record.net_cost
    result["total"] = record.total + record.provisional_total
    result["color"] = (
        record.a3_color
        + record.a4_color
        + record.provisional_a3_color
        + record.provisional_a4_color
    )
    result["bw"] = (
        record.a3_bw
        + record.a4_bw
        + record.provisional_a3_bw
        + record.provisional_a4_bw
    )
    result["scan"] = record.scan + record.provisional_scan
    result["gross_cost"] = record.gross_cost + record.provisional_gross_cost
    result["net_cost"] = record.net_cost + record.provisional_net_cost
    return result


def _device_usage_payload(record, current_device) -> dict:
    is_current = (
        current_device is not None
        and record.device_identity == current_device_identity(record.device_slot)
    )
    if is_current:
        payload = _device_payload(current_device)
    else:
        historical_host = (
            record.device_identity.removeprefix("host:")
            if record.device_identity.startswith("host:")
            else ""
        )
        payload = {
            "slot": record.device_slot,
            "name": record.device_name_snapshot or f"Historical device {record.device_slot + 1}",
            "host": historical_host,
            "model": "",
            "serial": record.device_serial_snapshot,
            "status": "historical",
            "last_checked_at": None,
            "last_success_at": None,
            "last_total": None,
            "status_detail": "Frozen historical identity; not the device currently configured in this slot.",
        }
    return {
        **payload,
        "device_identity": record.device_identity,
        "is_current_identity": is_current,
        "usage": _usage_payload(record),
    }


def _integer_cfg(key: str, default: int) -> int:
    try:
        return max(1, int(get_cfg(key, str(default)) or default))
    except (TypeError, ValueError):
        return default


def _clock_cfg(key: str, fallback: time) -> time:
    try:
        hour, minute = (int(part) for part in get_cfg(key, fallback.strftime("%H:%M")).split(":", 1))
        return time(hour, minute)
    except (TypeError, ValueError):
        return fallback


def _policy() -> PollingPolicy:
    return PollingPolicy(
        web_interval=timedelta(minutes=_integer_cfg("web_interval_minutes", 15)),
        peak_web_interval=timedelta(minutes=_integer_cfg("peak_web_interval_minutes", 5)),
        work_start=_clock_cfg("work_start", time(8, 0)),
        work_end=_clock_cfg("work_end", time(17, 0)),
        schedule_windows=load_schedule_windows(get_cfg("sync_schedule_windows", "")),
    )


@app.get("/api/v1/health", response_model=HealthResponse)
@app.get("/api/health", response_model=HealthResponse)
def health() -> dict:
    devices = _devices()
    return {
        "status": "ok",
        "server_time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "device_count": len(devices),
        "online_count": sum(device.connection_status.casefold() == "online" for device in devices),
    }


@app.get("/api/v1/devices", response_model=DeviceListResponse)
@app.get("/api/devices", response_model=DeviceListResponse)
def devices() -> dict:
    return {"items": [_device_payload(device) for device in _devices()]}


@app.get("/api/v1/peer/discovery", response_model=PeerDiscoveryResponse)
def peer_discovery() -> dict:
    """Minimal LAN beacon used by a Secondary Desktop."""

    return primary_discovery_payload()


@app.get('/api/v1/peer/contact', response_model=PeerContactResponse)
def peer_public_contact() -> dict:
    """Public installation proof for already-enrolled LAN address recovery."""
    from database import get_db_path
    from services.peer_contact_discovery import public_contact
    try:
        packet = public_contact(get_db_path())
    except (ValueError, TypeError, KeyError):
        packet = None
    if packet is None:
        raise HTTPException(status_code=404, detail='Peer contact unavailable')
    return packet


def _peer_requester_ip(request: Request) -> str:
    """Return the address injected by the local HTTPS edge, not a client hint."""

    remote = request.headers.get("x-komi-remote-address", "").strip()
    if remote:
        return remote.removeprefix("::ffff:")
    return str(request.client.host if request.client is not None else "")


@app.post(
    "/api/v1/peer/claim",
    response_model=PeerClaimResponse,
    status_code=202,
)
def peer_claim(request: Request, body: PeerClaimRequest) -> dict:
    """Claim an approval window; this endpoint never returns setup data."""

    try:
        remaining = claim_pairing_window(body.token, _peer_requester_ip(request))
    except PeerSyncAuthorizationError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    return {"accepted": True, "expires_in_seconds": remaining}


@app.get("/api/v1/peer/setup-snapshot", response_model=PeerSetupSnapshotResponse)
def peer_setup_snapshot(request: Request) -> dict:
    """Consume one approved capability before returning the allow-list."""

    _authorize_peer_snapshot(request)
    return primary_setup_snapshot()


class PeerEnrollmentRequest(ApiModel):
    operation: Literal['begin', 'settings', 'origins', 'epoch', 'finish']
    data: dict


class PeerEnrollmentInvitation(ApiModel):
    format: Literal['komi.lan.enrollment.v1']
    group_id: str
    company: str
    primary_id: str
    capability: str


class PeerEnrollmentStart(ApiModel):
    invitation: PeerEnrollmentInvitation
    source: PeerContactResponse
    head: str


class PeerEnrollmentOrigins(ApiModel):
    contacts: list[PeerContactResponse]
    after: str
    more: bool


class PeerEnrollmentEpoch(ApiModel):
    # Signed/hash-addressed documents retain their JSON number representation.
    # SlotEpochExchange validates their exact schema and proof before export.
    epoch: dict[str, object]
    parent_evidence: list[dict[str, object]]


class PeerEnrollmentReceipt(ApiModel):
    member_id: str
    committed: Literal[True]


class PeerEnrollmentResponse(RootModel[PeerEnrollmentStart | PeerSettingsPageResponse |
        PeerEnrollmentOrigins | PeerEnrollmentEpoch | PeerEnrollmentReceipt]):
    pass


@app.post('/api/v3/peer/enrollment', response_model=PeerEnrollmentResponse)
def peer_enrollment(request: Request, body: PeerEnrollmentRequest) -> dict:
    from services.initial_slot_baselines import InitialBaselineRequired
    from services.peer_enrollment import EnrollmentSource
    from services.peer_transport_factory import local_membership
    try:
        return EnrollmentSource(local_membership()).call(
            request.headers.get(PEER_SYNC_TOKEN_HEADER, ''), _peer_requester_ip(request),
            body.operation, body.data)
    except (PermissionError, PeerSyncAuthorizationError) as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except InitialBaselineRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail='เข้ากลุ่มยังไม่สำเร็จ ข้อมูลต้นทางเปลี่ยนหรือไม่สมบูรณ์ กรุณาดึงการตั้งค่าใหม่') from exc


def _authorize_peer_snapshot(request: Request, *, history_transfer=False) -> None:

    token = request.headers.get(PEER_SYNC_TOKEN_HEADER, "")
    try:
        consume_pairing_token(
            token,
            _peer_requester_ip(request),
            get_cfg("installation_id", ""),
            history_transfer=history_transfer,
        )
    except PeerSyncAuthorizationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@app.get("/api/v2/peer/settings-history", response_model=PeerSettingsHistoryResponse)
def peer_settings_history(request: Request) -> dict:
    """Versioned history through the existing single-use approved capability."""
    from services.peer_settings_history import SettingsHistory

    _authorize_peer_snapshot(request)
    history = SettingsHistory()
    try:
        history.observe_current()
        return history.export()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/v2/peer/settings-history/page", response_model=PeerSettingsPageResponse)
def peer_settings_history_page(request: Request, head: str | None = None, offset: int = 0, limit: int = 64) -> dict:
    from services.peer_settings_history import SettingsHistory
    from services.peer_sync_authorization import history_transfer_head
    token = request.headers.get(PEER_SYNC_TOKEN_HEADER, "")
    requester, installation = _peer_requester_ip(request), get_cfg("installation_id", "")
    try:
        bound_head = history_transfer_head(token, requester, installation)
    except PeerSyncAuthorizationError as exc:
        if head is not None or offset != 0:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        _authorize_peer_snapshot(request, history_transfer=True)
        bound_head = ""
    if head is not None and head != bound_head:
        raise HTTPException(status_code=401, detail="History transfer does not authorize this revision")
    history = SettingsHistory()
    try:
        selected = bound_head or history.observe_current()
        history_transfer_head(token, requester, installation, bind_head=selected)
        return history.export_page(head=selected, offset=offset, limit=limit)
    except PeerSyncAuthorizationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/v1/reports/periods", response_model=PeriodListResponse)
@app.get("/api/reports/periods", response_model=PeriodListResponse)
def report_periods() -> dict:
    records = _report_service().usage()
    periods = sorted({(item.period_start, item.period_end) for item in records}, reverse=True)
    return {
        "billing_day": int(get_cfg("billing_day", "31") or 31),
        "items": [{"start": start.isoformat(), "end": end.isoformat()} for start, end in periods],
    }


@app.get("/api/v1/reports/overview", response_model=OverviewResponse)
def report_overview(
    period_start: date | None = None,
    period_end: date | None = None,
) -> dict:
    devices = _devices()
    by_slot = {device.slot: device for device in devices}
    reports = _report_service()
    records = reports.usage()
    available = sorted(
        {(record.period_start, record.period_end) for record in records},
        reverse=True,
    )
    if period_start is not None and period_end is not None:
        selected = (period_start, period_end)
    elif period_start is not None:
        selected = next(
            (period for period in available if period[0] == period_start),
            None,
        )
    else:
        selected = available[0] if available else None
    exact_records = [
        record
        for record in records
        if selected
        and record.period_start == selected[0]
        and record.period_end == selected[1]
    ]
    selected_records = exact_records
    if selected and not selected_records:
        selected_records = [
            record
            for record in reports.usage(granularity="daily")
            if record.period_start >= selected[0]
            and record.period_end <= selected[1]
        ]
    selected_subjects = (
        reports.subjects(period_start=selected[0], period_end=selected[1])
        if selected
        else ()
    )

    totals = {
        "usage": sum(
            item.total + item.provisional_total for item in selected_records
        ),
        "color": sum(
            item.a3_color
            + item.a4_color
            + item.provisional_a3_color
            + item.provisional_a4_color
            for item in selected_records
        ),
        "bw": sum(
            item.a3_bw
            + item.a4_bw
            + item.provisional_a3_bw
            + item.provisional_a4_bw
            for item in selected_records
        ),
        "scan": sum(
            item.scan + item.provisional_scan for item in selected_records
        ),
        "print_color": sum(
            item.print_color + item.provisional_print_color
            for item in selected_records
        ),
        "print_bw": sum(
            item.print_bw + item.provisional_print_bw
            for item in selected_records
        ),
        "copy_color": sum(
            item.copy_color + item.provisional_copy_color
            for item in selected_records
        ),
        "copy_bw": sum(
            item.copy_bw + item.provisional_copy_bw
            for item in selected_records
        ),
        "print_available": any(item.print_available for item in selected_records),
        "copy_available": any(item.copy_available for item in selected_records),
        "gross_cost": round(
            sum(
                item.gross_cost + item.provisional_gross_cost
                for item in selected_records
            ),
            2,
        ),
        "net_cost": round(
            sum(
                item.net_cost + item.provisional_net_cost
                for item in selected_records
            ),
            2,
        ),
        "incomplete_days": sum(item.incomplete_days for item in selected_records),
        "held_days": sum(item.held_days for item in selected_records),
        "confirmed_usage": sum(item.total for item in selected_records),
        "confirmed_net_cost": round(
            sum(item.net_cost for item in selected_records), 2
        ),
        "provisional_usage": sum(
            item.provisional_total for item in selected_records
        ),
        "provisional_net_cost": round(
            sum(item.provisional_net_cost for item in selected_records), 2
        ),
        "provisional_days": sum(
            item.provisional_days for item in selected_records
        ),
        "provisional_cost_available": all(
            item.provisional_cost_available
            for item in selected_records
            if item.provisional_days
        ),
    }

    subject_totals: dict[tuple[str, str, str], dict] = {}
    for item in selected_subjects:
        key = (item.device_identity, item.subject_type, item.subject_id)
        entry = subject_totals.setdefault(
            key,
            {
                "name": item.subject_name,
                "type": item.subject_type,
                "usage": 0.0,
                "usage_available": True,
                "needs_review": False,
                "device_identities": [item.device_identity],
            },
        )
        amount, available, _ = usage_evidence(item)
        entry["usage"] += amount
        entry["usage_available"] = bool(entry["usage"] or (entry["usage_available"] and available))
        entry["needs_review"] = entry["needs_review"] or item.needs_review

    last_sync = report_last_sync(devices)
    identities_by_slot: dict[int, set[str]] = defaultdict(set)
    for item in selected_records:
        identities_by_slot[item.device_slot].add(item.device_identity)
    mixed_identity_slots = sorted(
        slot for slot, identities in identities_by_slot.items() if len(identities) > 1
    )
    historical_identity_slots = sorted(
        slot
        for slot, identities in identities_by_slot.items()
        if any(identity != current_device_identity(slot) for identity in identities)
    )
    has_quality_warning = bool(
        totals["incomplete_days"]
        or totals["held_days"]
        or mixed_identity_slots
        or historical_identity_slots
    )
    return {
        "period": {
            "start": selected[0].isoformat(),
            "end": selected[1].isoformat(),
        } if selected else None,
        "billing_day": int(get_cfg("billing_day", "31") or 31),
        "waste_pct": float(get_cfg("waste_paper_pct", "2") or 2),
        "last_sync_at": last_sync,
        "totals": totals,
        "devices": [
            _device_usage_payload(item, by_slot.get(item.device_slot))
            for item in selected_records
        ],
        "top_users": sorted(subject_totals.values(), key=lambda item: item["usage"], reverse=True)[:8],
        "data_quality": {
            "status": (
                "needs_review"
                if has_quality_warning
                else ("provisional" if totals["provisional_days"] else "complete")
            ),
            "incomplete_days": totals["incomplete_days"],
            "held_days": totals["held_days"],
            "subject_warnings": sum(bool(item.needs_review) for item in selected_subjects),
            "mixed_identity_slots": mixed_identity_slots,
            "historical_identity_slots": historical_identity_slots,
            "provisional_days": totals["provisional_days"],
        },
        "empty": not selected_records,
    }


@app.get("/api/v1/reports/history", response_model=HistoryResponse)
@app.get("/api/reports/history", response_model=HistoryResponse)
def report_history(
    granularity: HistoryGranularity = "monthly",
    period_start: date | None = None,
    period_end: date | None = None,
    device_identity: str | None = Query(default=None, min_length=1, max_length=256),
    limit: int = Query(default=100, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    snapshot_token: str | None = None,
) -> dict:
    if snapshot_token:
        if granularity != "daily" or device_identity is not None or bool(period_start) != bool(period_end):
            raise HTTPException(status_code=400, detail="Report scope does not match daily chart")
        requested = (period_start, period_end) if period_start else None
        _, _, items = _user_page_snapshot(snapshot_token, requested, None, read_history=True)
    else:
        items = _history_items(granularity, period_start, period_end, device_identity)
    return {"granularity": granularity, **_page(items, limit=limit, offset=offset)}


def _history_items(granularity, period_start, period_end, device_identity):
    records = _report_service().usage(granularity=granularity)
    # A report period is an inclusive date range.  Keep records that overlap it
    # so the Web timeline cannot silently plot a different period from its KPI.
    if period_start is not None:
        records = tuple(record for record in records if record.period_end >= period_start)
    if period_end is not None:
        records = tuple(record for record in records if record.period_start <= period_end)
    if device_identity is not None:
        records = tuple(
            record
            for record in records
            if record.device_identity == device_identity
        )
    grouped: dict[tuple[date, date], dict] = defaultdict(
        lambda: {
            "usage": 0.0,
            "color": 0.0,
            "bw": 0.0,
            "scan": 0.0,
            "net_cost": 0.0,
            "incomplete_days": 0,
            "held_days": 0,
            "provisional_usage": 0.0,
            "provisional_net_cost": 0.0,
            "provisional_days": 0,
            "provisional_cost_available": True,
            "device_identities": set(),
            "identities_by_slot": defaultdict(set),
            "remarks": set(),
        }
    )
    for record in records:
        item = grouped[(record.period_start, record.period_end)]
        item["usage"] += record.total + record.provisional_total
        item["color"] += (
            record.a3_color
            + record.a4_color
            + record.provisional_a3_color
            + record.provisional_a4_color
        )
        item["bw"] += (
            record.a3_bw
            + record.a4_bw
            + record.provisional_a3_bw
            + record.provisional_a4_bw
        )
        item["scan"] += record.scan + record.provisional_scan
        item["net_cost"] += record.net_cost + record.provisional_net_cost
        item["incomplete_days"] += record.incomplete_days
        item["held_days"] += record.held_days
        item["provisional_usage"] += record.provisional_total
        item["provisional_net_cost"] += record.provisional_net_cost
        item["provisional_days"] += record.provisional_days
        item["provisional_cost_available"] = (
            item["provisional_cost_available"]
            and record.provisional_cost_available
        )
        item["device_identities"].add(record.device_identity)
        item["remarks"].update(record.remarks)
        item["identities_by_slot"][record.device_slot].add(record.device_identity)
    items = [
            {
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "usage": round(values["usage"], 2),
                "color": round(values["color"], 2),
                "bw": round(values["bw"], 2),
                "scan": round(values["scan"], 2),
                "net_cost": round(values["net_cost"], 2),
                "incomplete_days": int(values["incomplete_days"]),
                "held_days": int(values["held_days"]),
                "provisional_usage": round(values["provisional_usage"], 2),
                "provisional_net_cost": round(
                    values["provisional_net_cost"], 2
                ),
                "provisional_days": int(values["provisional_days"]),
                "provisional_cost_available": bool(
                    values["provisional_cost_available"]
                ),
                "device_identities": sorted(values["device_identities"]),
                "remarks": sorted(values["remarks"]),
                "mixed_identity_slots": sorted(
                    slot
                    for slot, identities in values["identities_by_slot"].items()
                    if len(identities) > 1
                ),
            }
            for (start, end), values in sorted(grouped.items())
        ]
    return items


def _user_view(payload, group_by):
    # ไม่ระบุโหมดให้คงรูปแบบเดิม เก็บทุก ID ใน snapshot ก่อนจัดกลุ่มและแบ่งหน้า
    if group_by is None:
        return payload
    if group_by == "device":
        return [dict(row, report_user_key=printer_user_key(
            row["device_slot"], row["report_device_identity"], row["subject_type"], row["subject_id"]
        )) for row in payload]
    groups = {}
    for row in payload:
        groups.setdefault(row["report_user_key"], []).append(row)
    result = []
    for key, sources in groups.items():
        amount = sum(row["usage"] for row in sources if row["usage_available"])
        result.append(dict(report_user_key=key, subject_type=sources[0]["subject_type"],
                           subject_name=sources[0]["subject_name"], usage=amount,
                           usage_available=amount > 0 or all(row["usage_available"] for row in sources),
                           needs_review=any(row["needs_review"] for row in sources), sources=sources))
    return result


def _user_rows(period_start, period_end):
    reports = _report_service()
    if period_start is not None and period_end is not None:
        selected = (period_start, period_end)
    else:
        records = reports.subjects()
        available = sorted(
            {(record.period_start, record.period_end) for record in records},
            reverse=True,
        )
        if period_start is not None:
            selected = next(
                (period for period in available if period[0] == period_start),
                None,
            )
        else:
            selected = available[0] if available else None
    items = (
        reports.subjects(period_start=selected[0], period_end=selected[1])
        if selected
        else ()
    )
    # Resolve the full selection once, before any page is sliced. Subsequent
    # pages reuse this payload so their names and grouping keys cannot drift.
    counters = load_user_counter_history(
        sorted({int(item.device_slot) for item in items}),
        period_start=selected[0], period_end=selected[1], incremental=True,
    ) if items else ()
    names = build_subject_name_index(items, counters)
    payload = []
    for item in items:
        amount, available, interval = usage_evidence(item)
        payload.append(
            {
                "device_slot": item.device_slot,
                "device_identity": item.device_identity,
                "device_name_snapshot": item.device_name_snapshot,
                "device_serial_snapshot": item.device_serial_snapshot,
                "subject_type": item.subject_type,
                "subject_id": item.subject_id,
                "subject_name": names.name(item),
                "report_user_key": names.group_key(item),
                "report_device_identity": names.key(item)[1],
                "usage": amount,
                "usage_available": available,
                "interval_usage": interval,
                "gap_intervals": list(getattr(item, "gap_intervals", ())),
                "latest_total": item.latest_total,
                "needs_review": item.needs_review,
                "warnings": list(item.warnings),
            }
        )
    return selected, payload


def _read_browser_report(start, end):
    overview = report_overview(start, end)
    period = overview["period"]
    if period:
        start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
    daily = _history_items("daily", start, end, None)
    printers = devices()
    selected, payload = _user_rows(start, end) if period else (None, [])
    return overview, daily, printers, selected, payload


def _browser_page(overview, daily, printers, selected, payload):
    users = _publish_user_page(selected, payload, None, MAX_PAGE_LIMIT, 0, history=daily)
    return {
        "overview": overview,
        "history": {"granularity": "daily", **_page(daily, limit=MAX_PAGE_LIMIT, offset=0)},
        "devices": printers,
        "users": users,
    }


@app.get("/api/reports/overview", response_model=BrowserOverviewResponse)
def browser_overview(
    period_start: date | None = None,
    period_end: date | None = None,
    include_details: bool = False,
) -> dict:
    if not include_details:
        return report_overview(period_start, period_end)
    # Same read-only fields as the four individual routes. Share expensive
    # validation only for this HTTP request and discard it on every retry.
    try:
        with report_read_database(get_db_path()):
            data = read_group_report(lambda _: read_with_projection_retry(
                lambda: _read_browser_report(period_start, period_end)
            ))
        return _browser_page(*data)
    except ReportSourceAmbiguity as exc:
        raise HTTPException(status_code=409, detail=exc.diagnostic_code) from exc


@app.get("/api/v1/reports/users", response_model=UserReportResponse)
@app.get("/api/reports/users", response_model=UserReportResponse)
def report_users(
    period_start: date | None = None,
    period_end: date | None = None,
    limit: int = Query(default=100, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    snapshot_token: str | None = None,
    group_by: Literal["name", "device"] | None = None,
) -> dict:
    if snapshot_token:
        requested = (period_start, period_end) if period_start and period_end else None
        token, selected, payload = _user_page_snapshot(snapshot_token, requested, None)
        return {
            "period_start": selected[0].isoformat() if selected else None,
            "period_end": selected[1].isoformat() if selected else None,
            "snapshot_token": token,
            **_page(_user_view(payload, group_by), limit=limit, offset=offset),
        }

    # สร้างทั้งหน้าใหม่เมื่อแคชรายวันตามทัน ไม่เก็บหน้าที่อ่านได้เพียงบางส่วน
    try:
        with report_read_database(get_db_path()):
            selected, payload = read_with_projection_retry(
                lambda: read_group_report(lambda _: _user_rows(period_start, period_end))
            )
    except ReportSourceAmbiguity as exc:
        raise HTTPException(status_code=409, detail=exc.diagnostic_code) from exc
    return _publish_user_page(selected, payload, group_by, limit, offset)


def _publish_user_page(selected, payload, group_by, limit, offset, *, history=None):
    token, selected, payload = _user_page_snapshot(None, selected, payload, history=history)
    return {
        "period_start": selected[0].isoformat() if selected else None,
        "period_end": selected[1].isoformat() if selected else None,
        "snapshot_token": token,
        **_page(_user_view(payload, group_by), limit=limit, offset=offset),
    }


@app.get("/api/v1/sync/status", response_model=SyncStatusResponse)
@app.get("/api/sync/status", response_model=SyncStatusResponse)
def sync_status() -> dict:
    now = datetime.now().astimezone()
    interval_minutes = _integer_cfg("snmp_interval_minutes", 5)
    cache = DailyCacheStore()
    device_items = []
    for device in _devices():
        state = cache.load(device.slot, now.date()) or {}
        try:
            checked = datetime.fromisoformat(device.last_checked_at) if device.last_checked_at else None
            next_poll = checked + timedelta(minutes=interval_minutes) if checked else None
        except ValueError:
            next_poll = None
        device_items.append(
            {
                "slot": device.slot,
                "name": device.name,
                "host": device.host,
                "status": device.connection_status,
                "last_checked_at": device.last_checked_at,
                "last_success_at": device.last_success_at,
                "next_poll_at": next_poll.isoformat(timespec="seconds") if next_poll else None,
                "sample_count_today": int(state.get("sample_count", 0)),
                "heartbeat_count_today": int(state.get("heartbeat_count", 0)),
                "last_cache_status": str(state.get("last_status", "ยังไม่มี Cache วันนี้")),
                "status_detail": _redact_status_detail(device.last_error, secrets=(device.password, device.username)),
            }
        )
    timeline = [
        {field: getattr(item, field) for field in TimelineOut.model_fields}
        for item in build_daily_timeline(_policy(), snmp_minutes=interval_minutes)
    ]
    return {
        "server_time": now.isoformat(timespec="seconds"),
        "snmp_interval_minutes": interval_minutes,
        "devices": device_items,
        "timeline": timeline,
    }


@app.get("/api/v1/settings", response_model=SettingsResponse)
@app.get("/api/settings", response_model=SettingsResponse)
def settings() -> dict:
    devices = _devices()
    pricing = PricingRepository()
    policy = _policy()
    today = date.today()
    return {
        "mode": "read_only",
        "billing_day": int(get_cfg("billing_day", "31") or 31),
        "waste_pct": float(get_cfg("waste_paper_pct", "2") or 2),
        "work_start": policy.work_start.strftime("%H:%M"),
        "work_end": policy.work_end.strftime("%H:%M"),
        "snmp_interval_minutes": _integer_cfg("snmp_interval_minutes", 5),
        "web_interval_minutes": int(policy.web_interval.total_seconds() // 60),
        "peak_web_interval_minutes": int(policy.peak_web_interval.total_seconds() // 60),
        "device_prices": [
            {"slot": device.slot, "name": device.name, "prices": asdict(pricing.get_prices(device.slot, today))}
            for device in devices
        ],
    }
