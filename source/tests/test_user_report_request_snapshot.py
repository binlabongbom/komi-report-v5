from datetime import date
from types import SimpleNamespace

from database import report_read_components
import web_api


def test_user_reports_do_not_reuse_projection_across_requests(monkeypatch):
    components_seen = []

    def subjects(**period):
        components = report_read_components()
        assert components == {}
        components["sentinel"] = period
        components_seen.append(components)
        return ()

    monkeypatch.setattr(web_api, "_report_service", lambda: SimpleNamespace(subjects=subjects))
    day = date(2026, 12, 19)
    first = web_api.report_users(day, day, 25, 0)
    second = web_api.report_users(day, day, 25, 0)
    assert first["items"] == second["items"] == []
    assert report_read_components() is None
    assert len(components_seen) == 2 and components_seen[0] is not components_seen[1]
    assert components_seen[0]["sentinel"] == {"period_start": day, "period_end": day}
