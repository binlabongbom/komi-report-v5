from datetime import date

import web_api
from services.monthly_history import MonthlyUsage


def test_web_overview_keeps_recorded_costs_without_desktop_only_details():
    usage = MonthlyUsage(
        device_slot=0, period_start=date(2026, 12, 1), period_end=date(2026, 12, 11),
        total=10, a3_color=0, a3_bw=0, a4_color=10, a4_bw=0, scan=0,
        gross_cost=20, net_cost=19, day_count=2, incomplete_days=0,
        recorded_category_cents=(("print_a4_color", 2000, 1900),),
        provisional_total=1, provisional_gross_cost=2, provisional_net_cost=1.9,
    )
    payload = web_api._usage_payload(usage)
    assert {"held_evidence", "recorded_category_cents"}.isdisjoint(payload)
    result = web_api.UsageOut.model_validate(payload)
    assert (result.confirmed_total, result.total) == (10, 11)
    assert (result.confirmed_net_cost, result.net_cost) == (19, 20.9)
