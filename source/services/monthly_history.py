from __future__ import annotations

import calendar
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from database import _open, get_billing_day, get_waste_paper_pct
from services.billing_ledger import recorded_meter_charge
from services.billing_periods import billing_month_range
from services.daily_cache import DailyCacheStore
from services.pricing import (
    PricingRepository,
    provisional_quantity_cost,
)
from services.usage import default_usage_groups


@dataclass(frozen=True)
class HeldUsageEvidence:
    day: date
    reason: str
    observed_total: int | None


def _observed_total(delta_json: str) -> int | None:
    """Use only the explicit meter total, never infer it from partial counters."""
    try:
        deltas = json.loads(delta_json)
    except (TypeError, ValueError):
        return None
    total = deltas.get("counter.total.total") if isinstance(deltas, dict) else None
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        return None
    return total


@dataclass(frozen=True)
class MonthlyUsage:
    device_slot: int
    period_start: date
    period_end: date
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
    held_days: int = 0
    device_identity: str = ""
    device_name_snapshot: str = ""
    device_serial_snapshot: str = ""
    print_color: float = 0.0
    print_bw: float = 0.0
    copy_color: float = 0.0
    copy_bw: float = 0.0
    provisional_total: float = 0.0
    provisional_a3_color: float = 0.0
    provisional_a3_bw: float = 0.0
    provisional_a4_color: float = 0.0
    provisional_a4_bw: float = 0.0
    provisional_print_color: float = 0.0
    provisional_print_bw: float = 0.0
    provisional_copy_color: float = 0.0
    provisional_copy_bw: float = 0.0
    provisional_scan: float = 0.0
    provisional_gross_cost: float = 0.0
    provisional_net_cost: float = 0.0
    provisional_days: int = 0
    provisional_cost_available: bool = True
    print_a3_color: float = 0.0
    print_a4_color: float = 0.0
    print_a3_bw: float = 0.0
    print_a4_bw: float = 0.0
    copy_a3_color: float = 0.0
    copy_a4_color: float = 0.0
    copy_a3_bw: float = 0.0
    copy_a4_bw: float = 0.0
    print_other: float = 0.0
    copy_other: float = 0.0
    provisional_print_a3_color: float = 0.0
    provisional_print_a4_color: float = 0.0
    provisional_print_a3_bw: float = 0.0
    provisional_print_a4_bw: float = 0.0
    provisional_copy_a3_color: float = 0.0
    provisional_copy_a4_color: float = 0.0
    provisional_copy_a3_bw: float = 0.0
    provisional_copy_a4_bw: float = 0.0
    provisional_print_other: float = 0.0
    provisional_copy_other: float = 0.0
    print_available: bool = False
    copy_available: bool = False
    remarks: tuple[str, ...] = ()
    held_evidence: tuple[HeldUsageEvidence, ...] = ()
    recorded_category_cents: tuple[tuple[str, int, int], ...] = ()


HistoryGranularity = Literal["daily", "weekly", "monthly", "quarterly", "yearly"]


@dataclass(frozen=True)
class _LedgerDay:
    source_daily_record_id: int
    device_slot: int
    record_date: date
    latest_kind: str
    period_start: date
    period_end: date
    billing_day: int
    delta_json: str
    gross_cents: int
    net_cents: int
    device_identity: str
    device_name_snapshot: str
    device_serial_snapshot: str
    hold_reason: str | None
    remarks: tuple[str, ...] = ()


def _ledger_remarks(raw):
    try:
        proof = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    while isinstance(proof, dict):
        amendment = proof.get("web_allocation")
        if isinstance(amendment, dict):
            remarks = ["ฉบับแก้ไขการแบ่งยอดตามหลักฐาน Web · เก็บรายการเดิมไว้ในประวัติบัญชี"]
            remarks.extend(item["remark"] for item in amendment.get("intervals", [])
                           if isinstance(item, dict) and isinstance(item.get("remark"), str) and item["remark"])
            return tuple(dict.fromkeys(remarks))
        proof = proof.get("original_attestation")
    return ()


def _billing_period_ending_in(year: int, month: int, billing_day: int) -> tuple[date, date]:
    end = date(year, month, min(billing_day, calendar.monthrange(year, month)[1]))
    return billing_month_range(end, billing_day)


def history_period_range(
    day: date,
    billing_day: int,
    granularity: HistoryGranularity,
) -> tuple[date, date]:
    """Return a reporting bucket aligned to the configured billing cycle."""
    cycle_start, cycle_end = billing_month_range(day, billing_day)
    if granularity == "daily":
        return day, day
    if granularity == "weekly":
        week_start = cycle_start + timedelta(days=((day - cycle_start).days // 7) * 7)
        return week_start, min(week_start + timedelta(days=6), cycle_end)
    if granularity == "monthly":
        return cycle_start, cycle_end
    if granularity == "quarterly":
        first_month = ((cycle_end.month - 1) // 3) * 3 + 1
        start, _ = _billing_period_ending_in(cycle_end.year, first_month, billing_day)
        _, end = _billing_period_ending_in(cycle_end.year, first_month + 2, billing_day)
        return start, end
    if granularity == "yearly":
        start, _ = _billing_period_ending_in(cycle_end.year, 1, billing_day)
        _, end = _billing_period_ending_in(cycle_end.year, 12, billing_day)
        return start, end
    raise ValueError(f"unsupported history granularity: {granularity}")
def _group_value(groups: dict[str, float | None], label: str) -> float:
    return float(groups.get(label) or 0.0)


def _identity_snapshot(value: object, slot: int) -> tuple[str, str, str]:
    """Return a stable report identity without falling back to current slot metadata."""
    source = value if isinstance(value, dict) else {}
    captured = source.get("device_identity") if isinstance(source, dict) else None
    if not isinstance(captured, dict):
        captured = {}
    name = str(captured.get("name") or "")
    serial = str(captured.get("serial") or "").strip()
    host = str(captured.get("host") or "").strip()
    identity = f"serial:{serial}" if serial else (f"host:{host}" if host else f"unattributed:slot:{slot}")
    return identity, name, serial


def _source_identity(source_json: str, slot: int) -> tuple[str, str, str]:
    try:
        source = json.loads(source_json)
    except (TypeError, json.JSONDecodeError):
        source = {}
    return _identity_snapshot(source, slot)


def _cache_meter_is_safe(state: dict) -> bool:
    """Allow current-day presentation only from explicitly safe Web evidence."""
    source = state.get("source")
    reconciliation = source.get("reconciliation") if isinstance(source, dict) else None
    return bool(
        state.get("first_success")
        and isinstance(state.get("delta"), dict)
        and isinstance(reconciliation, dict)
        and reconciliation.get("billing_safe") is True
        and not state.get("identity_conflict")
        and not state.get("identity_baseline_mismatch")
        and not state.get("resets")
        and not state.get("out_of_order")
        and not state.get("unsafe_reconciliation_seen")
        and not state.get("cache_corruption")
    )


def _provisional_cost(
    slot: int,
    day: date,
    deltas: dict[str, float],
    state: dict,
) -> tuple[float, float, bool]:
    """Estimate today's cost without creating or mutating a Ledger entry."""
    with _open(commit=False) as conn:
        price_exists = conn.execute(
            """SELECT 1 FROM price_history
               WHERE device_slot=? AND effective_date<=?
               ORDER BY effective_date DESC LIMIT 1""",
            (slot, day.isoformat()),
        ).fetchone()
    if price_exists is None:
        return 0.0, 0.0, False

    source = state.get("source") if isinstance(state.get("source"), dict) else {}
    counter_sources = (
        source.get("counter_sources")
        if isinstance(source.get("counter_sources"), dict)
        else {}
    )
    pricing = PricingRepository()
    counter_metadata = {}
    for key in deltas:
        evidence = counter_sources.get(key)
        evidence = evidence if isinstance(evidence, dict) else {}
        counter_metadata[key] = (
            str(evidence.get("label") or ""),
            str(evidence.get("source_path") or ""),
        )
    categories = pricing.get_categories(slot, day, counter_metadata)
    gross, net = provisional_quantity_cost(deltas, categories, pricing.get_prices(slot, day), get_waste_paper_pct())
    return gross, net, True


def _ledger_period_range(day: date, ledger: _LedgerDay, granularity: HistoryGranularity) -> tuple[date, date]:
    if granularity == "daily":
        return day, day
    if granularity == "weekly":
        week_start = ledger.period_start + timedelta(days=((day - ledger.period_start).days // 7) * 7)
        return week_start, min(week_start + timedelta(days=6), ledger.period_end)
    if granularity == "monthly":
        return ledger.period_start, ledger.period_end
    return history_period_range(day, ledger.billing_day, granularity)


def _within_date_bounds(day, start, end):
    return (start is None or day >= start) and (end is None or day <= end)


def _date_bounds_sql(start, end, *, column="record_date"):
    clauses, values = [], []
    if start is not None:
        clauses.append(f" AND {column}>=?")
        values.append(start.isoformat())
    if end is not None:
        clauses.append(f" AND {column}<=?")
        values.append(end.isoformat())
    return "".join(clauses), values


def _load_ledger_days(slots: list[int], *, period_start=None, period_end=None) -> dict[int, _LedgerDay]:
    if not slots:
        return {}
    with _open(commit=False) as conn:
        rows = _ledger_rows(conn, slots, period_start, period_end)
    return _summarize_ledger(rows, period_start, period_end)


def _ledger_rows(conn, slots, period_start, period_end):
    placeholders = ",".join("?" for _ in slots)
    scope, parameters = "", list(slots)
    if period_start is not None or period_end is not None:
        bounds, dates = _date_bounds_sql(period_start, period_end)
        # A correction's creation time is not its usage date. Keep every
        # posting/reversal/replacement for each selected source day.
        scope = f""" AND source_daily_record_id IN (
            SELECT source_daily_record_id FROM billing_ledger
            WHERE device_slot IN ({placeholders}) {bounds})"""
        parameters.extend([*slots, *dates])
    return conn.execute(
        f"""SELECT id,entry_kind,source_daily_record_id,device_slot,record_date,
                   period_start,period_end,billing_day,
                   delta_json,gross_cents,net_cents,device_identity,device_name_snapshot,
                   device_serial_snapshot,hold_reason,attestation_json
            FROM billing_ledger
            WHERE device_slot IN ({placeholders}) AND source_daily_record_id IS NOT NULL {scope}
            ORDER BY id""",
        parameters,
    ).fetchall()


def _summarize_ledger(rows, period_start, period_end) -> dict[int, _LedgerDay]:
    accumulated: dict[int, dict] = {}
    for (
        _entry_id,
        kind,
        source_id,
        slot,
        record_date,
        ledger_period_start,
        ledger_period_end,
        billing_day,
        delta_json,
        gross,
        net,
        device_identity,
        device_name,
        device_serial,
        hold_reason,
        attestation_json,
    ) in rows:
        item = accumulated.setdefault(source_id, {"gross": 0, "net": 0})
        if kind in {"posting", "replacement", "reversal"}:
            item["gross"] += int(gross)
            item["net"] += int(net)
        item.update(
            {
                "latest_kind": kind,
                "source_daily_record_id": int(source_id),
                "device_slot": int(slot),
                "record_date": date.fromisoformat(record_date),
                "period_start": date.fromisoformat(ledger_period_start),
                "period_end": date.fromisoformat(ledger_period_end),
                "billing_day": int(billing_day),
                "delta_json": delta_json,
                "device_identity": str(device_identity),
                "device_name_snapshot": str(device_name or ""),
                "device_serial_snapshot": str(device_serial or ""),
                "hold_reason": hold_reason,
                "remarks": _ledger_remarks(attestation_json),
            }
        )
    return {
        int(source_id): _LedgerDay(
            source_daily_record_id=item["source_daily_record_id"],
            device_slot=item["device_slot"],
            record_date=item["record_date"],
            latest_kind=item["latest_kind"],
            period_start=item["period_start"],
            period_end=item["period_end"],
            billing_day=item["billing_day"],
            delta_json=item["delta_json"],
            gross_cents=item["gross"],
            net_cents=item["net"],
            device_identity=item["device_identity"],
            device_name_snapshot=item["device_name_snapshot"],
            device_serial_snapshot=item["device_serial_snapshot"],
            hold_reason=item["hold_reason"],
            remarks=item["remarks"],
        )
        for source_id, item in accumulated.items()
        if _within_date_bounds(item["record_date"], period_start, period_end)
    }


def _closed_usage_days(slots):
    """Read only overlap boundaries, including days outside a selected range."""
    if not slots:
        return set()
    placeholders = ",".join("?" for _ in slots)
    with _open(commit=False) as conn:
        # Match the full loader's latest ledger row per source id, including
        # frozen days whose mutable operational row has moved or disappeared.
        ledger = {source_id: (int(slot), date.fromisoformat(day)) for source_id, slot, day in conn.execute(
            f"""SELECT source_daily_record_id,device_slot,record_date FROM billing_ledger
                WHERE device_slot IN ({placeholders}) AND source_daily_record_id IS NOT NULL
                ORDER BY id""", slots)}
        closed = set(ledger.values())
        closed.update((int(slot), date.fromisoformat(day)) for source_id, slot, day in conn.execute(
            f"SELECT id,device_slot,record_date FROM daily_meter_records WHERE device_slot IN ({placeholders})",
            slots) if source_id not in ledger)
    return closed


def _observed_zero(rows, day: date) -> bool:
    """แสดงศูนย์เฉพาะช่วงที่มีรอบอ่านจริงต่างเวลากันในวันเดียวของเครื่องเดิม"""
    from services.shared_billing import _verified_shared_deltas

    deltas = _verified_shared_deltas(rows, day)
    if not deltas or "counter.total.total" not in deltas or any(deltas.values()):
        return False
    first = rows[0]
    if not first.serial or not first.epoch_id or first.count < 2:
        return False
    if any(
        row.gaps or row.opening is None or row.opening != row.closing
        or len(set(row.evidence_ids)) < 2
        or (row.slot, row.first_at, row.last_at, row.count)
        != (first.slot, first.first_at, first.last_at, first.count)
        for row in rows
    ):
        return False
    try:
        start = datetime.fromisoformat(first.first_at)
        end = datetime.fromisoformat(first.last_at)
    except (TypeError, ValueError):
        return False
    return (start.tzinfo is not None and end.tzinfo is not None
            and start.date() == day == end.date() and start < end)


def load_usage_history(
    slots: list[int],
    *,
    granularity: HistoryGranularity = "monthly",
    today: date | None = None,
    cache: DailyCacheStore | None = None,
    graph: bool = False,
    period_start: date | None = None,
    period_end: date | None = None,
) -> tuple[MonthlyUsage, ...]:
    bounded = period_start is not None or period_end is not None
    if bounded and granularity != "daily":
        raise ValueError("Date bounds are supported only for daily history")
    if period_start is not None and period_end is not None and period_start > period_end:
        raise ValueError("Invalid daily history date range")
    current = today or date.today()
    cache_store = cache or DailyCacheStore()
    billing_day = get_billing_day()
    buckets: dict[tuple[int, str, date, date], dict] = {}
    finalized: set[tuple[int, date]] = set()
    posted_values = {}

    if slots:
        placeholders = ",".join("?" for _ in slots)
        bounds, dates = _date_bounds_sql(period_start, period_end, column="d.record_date")
        parameters = [*slots, *dates]
        # Skip ledger-backed payloads in SQLite, including unbounded reports.
        # Their source_json can contain years of redundant counter snapshots.
        ledger_guard = f""" AND d.id NOT IN (SELECT source_daily_record_id FROM billing_ledger
            WHERE source_daily_record_id IS NOT NULL AND device_slot IN ({placeholders}))"""
        parameters.extend(slots)
        with _open(commit=False) as conn:
            # One SQLite snapshot prevents a concurrent posting falling
            # between the ledger read and the daily-record exclusion.
            conn.execute("BEGIN")
            ledger_rows = _ledger_rows(conn, slots, period_start, period_end)
            rows = conn.execute(
                f"""SELECT id,device_slot,record_date,incomplete,source_json,delta_json
                    FROM daily_meter_records d WHERE device_slot IN ({placeholders}) {bounds} {ledger_guard}
                    ORDER BY record_date""",
                parameters,
            ).fetchall()
        ledger_days = _summarize_ledger(ledger_rows, period_start, period_end)
    else:
        ledger_days = {}
        rows = []

    def bucket_for(
        slot: int,
        identity: tuple[str, str, str],
        start: date,
        end: date,
    ) -> dict:
        device_identity, device_name, device_serial = identity
        return buckets.setdefault(
            (slot, device_identity, start, end),
            {
                "counters": {},
                "provisional_counters": {},
                "gross_cents": 0,
                "net_cents": 0,
                "provisional_gross_cost": 0.0,
                "provisional_net_cost": 0.0,
                "provisional_days": 0,
                "provisional_cost_available": True,
                "days": 0,
                "incomplete": 0,
                "held": 0,
                "held_evidence": [],
                "remarks": set(),
                "recorded_category_cents": (),
                "device_name_snapshot": device_name,
                "device_serial_snapshot": device_serial,
            },
        )

    def add_usage(bucket: dict, deltas: dict, gross_cents: int, net_cents: int) -> None:
        for key, value in deltas.items():
            bucket["counters"][key] = bucket["counters"].get(key, 0.0) + max(0.0, float(value))
        bucket["gross_cents"] += gross_cents
        bucket["net_cents"] += net_cents
        bucket["days"] += 1

    def add_day(slot: int, day: date, deltas: dict, incomplete: bool, ledger: _LedgerDay) -> None:
        start, end = _ledger_period_range(day, ledger, granularity)
        bucket = bucket_for(slot, (ledger.device_identity, ledger.device_name_snapshot,
                                   ledger.device_serial_snapshot), start, end)
        add_usage(bucket, deltas, ledger.gross_cents, ledger.net_cents)
        bucket["incomplete"] += int(incomplete)
        bucket["remarks"].update(ledger.remarks)

    def add_recorded(slot: int, day: date, deltas: dict, identity: tuple, charge: dict) -> None:
        start, end = history_period_range(day, charge["billing_day"], granularity)
        bucket = bucket_for(slot, identity, start, end)
        add_usage(bucket, deltas, charge["gross_cents"], charge["net_cents"])
        if granularity == "daily":
            audit = charge["quantity_pricing"]
            bucket["recorded_category_cents"] = tuple(
                (category, int(quantity) * charge["price_cents"][category], audit["category_net_cents"][category])
                for category, quantity in audit["raw_category_pages"].items()
            )

    def add_provisional(
        slot: int,
        day: date,
        deltas: dict[str, float],
        state: dict,
    ) -> None:
        start, end = history_period_range(day, billing_day, granularity)
        bucket = bucket_for(slot, _identity_snapshot(state, slot), start, end)
        for key, value in deltas.items():
            bucket["provisional_counters"][key] = (
                bucket["provisional_counters"].get(key, 0.0)
                + max(0.0, float(value))
            )
        gross, net, cost_available = _provisional_cost(slot, day, deltas, state)
        bucket["provisional_gross_cost"] += gross
        bucket["provisional_net_cost"] += net
        bucket["provisional_days"] += 1
        bucket["provisional_cost_available"] = (
            bucket["provisional_cost_available"] and cost_available
        )

    def hold_day(
        slot: int,
        day: date,
        incomplete: bool,
        ledger: _LedgerDay | None = None,
        *,
        source_json: str = "{}",
        delta_json: str = "{}",
        reason: str = "not_posted",
        identity: tuple[str, str, str] | None = None,
    ) -> None:
        start, end = (
            _ledger_period_range(day, ledger, granularity)
            if ledger is not None
            else history_period_range(day, billing_day, granularity)
        )
        snapshot = (
            (
                ledger.device_identity,
                ledger.device_name_snapshot,
                ledger.device_serial_snapshot,
            )
            if ledger is not None
            else identity or _source_identity(source_json, slot)
        )
        bucket = bucket_for(slot, snapshot, start, end)
        bucket["held"] += int(reason != "pending_rollover")
        bucket["incomplete"] += int(incomplete)
        # Reversals are intentional removals, not unposted usage to display.
        evidence = ledger.delta_json if ledger is not None and ledger.latest_kind == "hold" else delta_json
        bucket["held_evidence"].append(
            HeldUsageEvidence(day, (ledger.hold_reason if ledger else None) or reason, _observed_total(evidence))
        )

    # Ledger is the canonical reporting source.  A posted/replaced day remains
    # reportable even if its mutable operational daily row is later changed or
    # removed.  Daily rows are consulted below only for never-ledgered evidence.
    for ledger in ledger_days.values():
        slot = ledger.device_slot
        day = ledger.record_date
        incomplete = ledger.hold_reason == "incomplete_day"
        if ledger.latest_kind in {"posting", "replacement"}:
            try:
                raw_deltas = json.loads(ledger.delta_json)
                if not isinstance(raw_deltas, dict):
                    raise TypeError("ledger delta is not an object")
                deltas = {key: float(value) for key, value in raw_deltas.items()}
            except (TypeError, ValueError, json.JSONDecodeError):
                hold_day(slot, day, incomplete, ledger, reason="invalid_ledger_delta")
            else:
                add_day(slot, day, deltas, incomplete, ledger)
                for field, amount in deltas.items():
                    posted_values[slot, day, field] = posted_values.get((slot, day, field), 0.0) + amount
        else:
            hold_day(slot, day, incomplete, ledger, reason=ledger.latest_kind)
        finalized.add((slot, day))

    for record_id, slot, record_date, incomplete, source_json, delta_json in rows:
        if int(record_id) in ledger_days:
            continue
        day = date.fromisoformat(record_date)
        hold_day(slot, day, bool(incomplete), source_json=source_json, delta_json=delta_json)
        finalized.add((slot, day))

    closed_days = _closed_usage_days(slots) if bounded else set(finalized)
    finalized.update(closed_days)
    from services.group_meter_scope import group_epoch_covers_day
    with _open(commit=False) as conn:
        grouped_current_slots = {
            slot for slot in slots if group_epoch_covers_day(conn, slot, current)
        }
    for slot in slots:
        if (slot, current) in finalized:
            continue
        state = cache_store.load(slot, current)
        if state and state.get("delta"):
            if slot in grouped_current_slots:
                # Local openings differ across members. The group epoch and
                # journal are the common source; keep local cache as evidence.
                continue
            finalized.add((slot, current))
            if not _within_date_bounds(current, period_start, period_end):
                # Keep the overlap boundary but do not price or display an
                # out-of-range provisional cache day.
                continue
            charge = recorded_meter_charge(state)
            if charge is not None:
                add_recorded(slot, current, state["delta"], _identity_snapshot(state, slot), charge)
            elif _cache_meter_is_safe(state):
                add_provisional(
                    slot,
                    current,
                    {key: float(value) for key, value in state["delta"].items()},
                    state,
                )
            else:
                hold_day(
                    slot,
                    current,
                    False,
                    delta_json=json.dumps(state["delta"]),
                    reason="unverified_current_read",
                    identity=_identity_snapshot(state, slot),
                )

    # Imported evidence can fill a missing report even before this PC has ever
    # collected locally. It remains explicitly provisional until accounting
    # reconciliation creates an original/reviewed ledger entry. A gap spanning
    # an existing closed day cannot add a second allocation on an empty day.
    from services.group_meter_receipts import resolve
    from services.shared_billing import recorded_shared_meter_charge
    from services.shared_report_history import load_shared_counter_days
    from services.web_evidence_report import review_labels
    with _open(commit=False) as conn:
        shared = load_shared_counter_days(conn, slots, start=period_start, end=period_end,
                                          kind='device', graph=graph, report_only=True)
    shared_days = {}
    shared_counts = Counter((row.slot, row.day) for row in shared)
    for row in shared:
        if any((row.slot, day) in finalized for day in row.covered_days):
            if row.delta and any((row.slot, day) in closed_days for day in row.covered_days) and (
                    posted_values.get((row.slot, row.day, row.field)) != float(row.delta)):
                start, end = history_period_range(row.day, billing_day, granularity)
                bucket = bucket_for(row.slot, (f'serial:{row.serial}', row.metadata['printer_name'], row.serial), start, end)
                bucket['remarks'].add('พบหลักฐาน Web เพิ่มในช่วงรายงานที่ปิดแล้ว กรุณาตรวจฉบับแก้ไขก่อนเปลี่ยนยอดเดิม')
            continue
        shared_days.setdefault((row.slot, row.epoch_id, row.day), []).append(row)
    for (slot, _epoch, day), values in shared_days.items():
        # หากมีการเปลี่ยนเครื่องหรือเริ่มนับใหม่ในวันเดียวกัน หรือกันบางแถวไว้ให้บัญชีที่ปิดแล้ว
        # อย่าใช้ตัวนับที่เหลือเพียงบางส่วนสรุปว่าผลต่างเป็นศูนย์
        has_delta = any(r.delta for r in values)
        if not has_delta and (len(values) != shared_counts[slot, day] or not _observed_zero(values, day)):
            continue
        first = values[0]
        deltas = {r.field: float(r.delta) for r in values}
        # ผลต่างศูนย์ที่ยังไม่ลงบัญชีเป็นเพียงข้อมูลการอ่าน ห้ามยืนยันค่าบริการจากแคช
        if has_delta:
            state = cache_store.load(slot, day) or {}
            charge = recorded_shared_meter_charge(state, values, day)
            with _open(commit=False) as conn:
                charge = resolve(conn, values, day, charge, state)
            if charge is not None:
                add_recorded(slot, day, deltas, (f"serial:{first.serial}", first.metadata["printer_name"], first.serial), charge)
                continue
        flags = {flag for r in values for flag in r.issues}
        if not all(r.billing_safe for r in values):
            flags.add('shared_evidence_not_reconciled')
        state = {'device_identity': {'serial': first.serial, 'name': first.metadata['printer_name']},
                 'source': {'counter_sources': {r.field: r.metadata for r in values}}}
        start, end = history_period_range(day, billing_day, granularity)
        bucket = bucket_for(slot, _identity_snapshot(state, slot), start, end)
        # Show conserved page deltas with provenance. Unknown price boundaries
        # and counter review flags do not acquire a made-up billable cost.
        for key, value in deltas.items():
            bucket['provisional_counters'][key] = bucket['provisional_counters'].get(key, 0.0) + value
        gross, net, available = (0.0, 0.0, False) if flags else _provisional_cost(slot, day, deltas, state)
        bucket['provisional_gross_cost'] += gross
        bucket['provisional_net_cost'] += net
        bucket['provisional_days'] += 1
        bucket['provisional_cost_available'] &= available
        bucket['remarks'].update(note for r in values for note in r.remarks)
        bucket['remarks'].add('ยอดจากหลักฐานร่วมที่ยังไม่ได้ลงบัญชี')
        if flags:
            bucket['incomplete'] += 1
            bucket['remarks'].add(review_labels(flags))
        if any(r.estimated for r in values):
            bucket['remarks'].add('ค่าเฉลี่ยประมาณการเฉพาะวันที่ไม่มีข้อมูล Web')

    # Historical cache evidence is read-only and kept outside all totals/exports.
    # Limit the exact date lookup so callbacks never scan an arbitrary cache tree.
    if not graph and isinstance(cache_store, DailyCacheStore) and slots and cache_store.root.is_dir():
        oldest = max(period_start or date.min, current - timedelta(days=31))
        newest = min(period_end or date.max, current - timedelta(days=1))
        if oldest <= newest:
            placeholders = ", ".join("?" for _ in slots)
            with _open(commit=False) as conn:
                identities = {
                    int(slot): {"serial": serial}
                    for slot, serial in conn.execute(
                        f"SELECT slot,serial FROM devices WHERE slot IN ({placeholders})", slots)
                    if serial
                }
                # Exclude mutable local days even if a frozen ledger has moved.
                local_closed = {
                    (int(slot), date.fromisoformat(day)) for slot, day in conn.execute(
                        f"SELECT device_slot,record_date FROM daily_meter_records "
                        f"WHERE device_slot IN ({placeholders}) AND record_date BETWEEN ? AND ?",
                        (*slots, oldest.isoformat(), newest.isoformat()),
                    )
                }
                shared_covered = {(row.slot, day) for row in shared for day in row.covered_days}
                occupied = finalized | local_closed | shared_covered
                for slot, identity in identities.items():
                    for offset in range((newest - oldest).days + 1):
                        day = oldest + timedelta(days=offset)
                        if (slot, day) in occupied:
                            continue
                        state = cache_store.read_pending_review(slot, day, identity=identity)
                        if not state or not _cache_meter_is_safe(state):
                            continue
                        if state.get("finalization_conflict") or group_epoch_covers_day(conn, slot, day):
                            continue
                        total = state["delta"].get("counter.total.total")
                        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
                            continue
                        hold_day(slot, day, False, identity=_identity_snapshot(state, slot),
                                 delta_json=json.dumps({"counter.total.total": total}), reason="pending_rollover")

    result: list[MonthlyUsage] = []
    for (slot, device_identity, start, end), bucket in buckets.items():
        groups = default_usage_groups(bucket["counters"]) if bucket["counters"] else {}
        provisional_groups = default_usage_groups(bucket["provisional_counters"]) if bucket["provisional_counters"] else {}
        print_labels = (
            "A3 Color (Print)", "A4 Color (Print)",
            "A3 B&W (Print)", "A4 B&W (Print)", "Other size (Print)",
        )
        copy_labels = (
            "A3 Color (Copy)", "A4 Color (Copy)",
            "A3 B&W (Copy)", "A4 B&W (Copy)", "Other size (Copy)",
        )
        print_available = any(groups.get(label) is not None for label in print_labels) or any(
            provisional_groups.get(label) is not None for label in print_labels
        )
        copy_available = any(groups.get(label) is not None for label in copy_labels) or any(
            provisional_groups.get(label) is not None for label in copy_labels
        )
        a3_color = _group_value(groups, "A3 Color (Print)") + _group_value(groups, "A3 Color (Copy)")
        a3_bw = _group_value(groups, "A3 B&W (Print)") + _group_value(groups, "A3 B&W (Copy)")
        a4_color = _group_value(groups, "A4 Color (Print)") + _group_value(groups, "A4 Color (Copy)")
        a4_bw = _group_value(groups, "A4 B&W (Print)") + _group_value(groups, "A4 B&W (Copy)")
        print_color = _group_value(groups, "A3 Color (Print)") + _group_value(groups, "A4 Color (Print)")
        print_bw = _group_value(groups, "A3 B&W (Print)") + _group_value(groups, "A4 B&W (Print)")
        copy_color = _group_value(groups, "A3 Color (Copy)") + _group_value(groups, "A4 Color (Copy)")
        copy_bw = _group_value(groups, "A3 B&W (Copy)") + _group_value(groups, "A4 B&W (Copy)")
        total = bucket["counters"].get("counter.total.total")
        if total is None:
            total = (
                a3_color
                + a3_bw
                + a4_color
                + a4_bw
                + _group_value(groups, "Other size (Print)")
                + _group_value(groups, "Other size (Copy)")
            )
        provisional_a3_color = _group_value(provisional_groups, "A3 Color (Print)") + _group_value(
            provisional_groups, "A3 Color (Copy)"
        )
        provisional_a3_bw = _group_value(provisional_groups, "A3 B&W (Print)") + _group_value(
            provisional_groups, "A3 B&W (Copy)"
        )
        provisional_a4_color = _group_value(provisional_groups, "A4 Color (Print)") + _group_value(
            provisional_groups, "A4 Color (Copy)"
        )
        provisional_a4_bw = _group_value(provisional_groups, "A4 B&W (Print)") + _group_value(
            provisional_groups, "A4 B&W (Copy)"
        )
        provisional_print_color = _group_value(
            provisional_groups, "A3 Color (Print)"
        ) + _group_value(provisional_groups, "A4 Color (Print)")
        provisional_print_bw = _group_value(
            provisional_groups, "A3 B&W (Print)"
        ) + _group_value(provisional_groups, "A4 B&W (Print)")
        provisional_copy_color = _group_value(
            provisional_groups, "A3 Color (Copy)"
        ) + _group_value(provisional_groups, "A4 Color (Copy)")
        provisional_copy_bw = _group_value(
            provisional_groups, "A3 B&W (Copy)"
        ) + _group_value(provisional_groups, "A4 B&W (Copy)")
        provisional_total = bucket["provisional_counters"].get("counter.total.total")
        if provisional_total is None:
            provisional_total = (
                provisional_a3_color
                + provisional_a3_bw
                + provisional_a4_color
                + provisional_a4_bw
                + _group_value(provisional_groups, "Other size (Print)")
                + _group_value(provisional_groups, "Other size (Copy)")
            )
        result.append(
            MonthlyUsage(
                device_slot=slot,
                period_start=start,
                period_end=end,
                total=float(total),
                a3_color=a3_color,
                a3_bw=a3_bw,
                a4_color=a4_color,
                a4_bw=a4_bw,
                scan=_group_value(groups, "SCAN"),
                gross_cost=bucket["gross_cents"] / 100,
                net_cost=bucket["net_cents"] / 100,
                day_count=bucket["days"],
                incomplete_days=bucket["incomplete"],
                held_days=bucket["held"],
                held_evidence=tuple(bucket["held_evidence"]),
                recorded_category_cents=bucket["recorded_category_cents"],
                remarks=tuple(sorted(bucket["remarks"])),
                device_identity=device_identity,
                device_name_snapshot=bucket["device_name_snapshot"],
                device_serial_snapshot=bucket["device_serial_snapshot"],
                print_color=print_color,
                print_bw=print_bw,
                copy_color=copy_color,
                copy_bw=copy_bw,
                provisional_total=float(provisional_total),
                provisional_a3_color=provisional_a3_color,
                provisional_a3_bw=provisional_a3_bw,
                provisional_a4_color=provisional_a4_color,
                provisional_a4_bw=provisional_a4_bw,
                provisional_print_color=provisional_print_color,
                provisional_print_bw=provisional_print_bw,
                provisional_copy_color=provisional_copy_color,
                provisional_copy_bw=provisional_copy_bw,
                provisional_scan=_group_value(provisional_groups, "SCAN"),
                provisional_gross_cost=bucket["provisional_gross_cost"],
                provisional_net_cost=bucket["provisional_net_cost"],
                provisional_days=bucket["provisional_days"],
                provisional_cost_available=bucket["provisional_cost_available"],
                print_a3_color=_group_value(groups, "A3 Color (Print)"),
                print_a4_color=_group_value(groups, "A4 Color (Print)"),
                print_a3_bw=_group_value(groups, "A3 B&W (Print)"),
                print_a4_bw=_group_value(groups, "A4 B&W (Print)"),
                copy_a3_color=_group_value(groups, "A3 Color (Copy)"),
                copy_a4_color=_group_value(groups, "A4 Color (Copy)"),
                copy_a3_bw=_group_value(groups, "A3 B&W (Copy)"),
                copy_a4_bw=_group_value(groups, "A4 B&W (Copy)"),
                print_other=_group_value(groups, "Other size (Print)"),
                copy_other=_group_value(groups, "Other size (Copy)"),
                provisional_print_a3_color=_group_value(provisional_groups, "A3 Color (Print)"),
                provisional_print_a4_color=_group_value(provisional_groups, "A4 Color (Print)"),
                provisional_print_a3_bw=_group_value(provisional_groups, "A3 B&W (Print)"),
                provisional_print_a4_bw=_group_value(provisional_groups, "A4 B&W (Print)"),
                provisional_copy_a3_color=_group_value(provisional_groups, "A3 Color (Copy)"),
                provisional_copy_a4_color=_group_value(provisional_groups, "A4 Color (Copy)"),
                provisional_copy_a3_bw=_group_value(provisional_groups, "A3 B&W (Copy)"),
                provisional_copy_a4_bw=_group_value(provisional_groups, "A4 B&W (Copy)"),
                provisional_print_other=_group_value(
                    provisional_groups, "Other size (Print)"
                ),
                provisional_copy_other=_group_value(
                    provisional_groups, "Other size (Copy)"
                ),
                print_available=print_available,
                copy_available=copy_available,
            )
        )
    return tuple(
        sorted(
            result,
            key=lambda item: (item.period_start, item.device_slot, item.device_identity),
            reverse=True,
        )
    )


def load_monthly_usage(
    slots: list[int],
    *,
    today: date | None = None,
    cache: DailyCacheStore | None = None,
) -> tuple[MonthlyUsage, ...]:
    """Backward-compatible monthly billing-cycle view."""
    return load_usage_history(slots, granularity="monthly", today=today, cache=cache)
