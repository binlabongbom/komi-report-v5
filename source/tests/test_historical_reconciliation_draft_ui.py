"""Same checked copy in the real Reports preview and review-only Excel."""

from contextlib import closing
import json

from openpyxl import load_workbook
import pytest
from i18n import set_language
from services import historical_reconciliation_draft as draft
from test_history_preview_ui import copied as copied
from test_history_preview_ui import reports_dialog, check_copy, preview, capture_fixture_ui
from test_history_preview import VERSIONS
from test_historical_reconciliation_draft import choose, wrong
from test_import_preview import fingerprint


@pytest.mark.parametrize("copied", VERSIONS, indirect=True)
@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("kind", ["device", "track"])
def test_reports_preview_old_new_status_agree_with_json_and_review_excel(copied, tmp_path, monkeypatch, language, kind):
    set_language(language)
    wrong(copied, kind)
    before = fingerprint(copied)
    with reports_dialog() as (page, dialog):
        check_copy(dialog, copied, monkeypatch)
        dialog.accounts.setCurrentIndex(
            next(i for i in range(dialog.accounts.count()) if dialog.accounts.itemData(i).kind == kind)
        )
        if kind == "track":
            assert "007" in dialog.accounts.currentText()
        preview(dialog)
        assert [dialog.table.item(0, i).text() for i in (2, 3)] == ["9", "5"]
        assert dialog.view.rows[0].status == "recomputable"
        assert dialog.view.rows[1].status == "matched"
        out = tmp_path.with_name(tmp_path.name + "-draft")
        doc = draft.export(dialog.checked, [choose(kind=kind, subject_id="007" if kind == "track" else "")], out)
        assert [(r["old_value"], r["new_value"]) for r in doc["items"]] == [
            (r.old_value, r.new_value) for r in dialog.view.rows
        ]
        with closing(load_workbook(out / "draft.xlsx", data_only=True)) as book:
            assert [book["Changes"].cell(5, i).value for i in (8, 9, 10)] == [9, 5, -4]
            assert [book["Matched"].cell(5, i).value for i in (8, 9, 10)] == [3, 3, 0]
        assert json.loads((out / "draft.json").read_text()) == doc
        assert not doc["apply_allowed"] and doc["grand_total"] is None
        capture_fixture_ui(page, dialog, f"reconciliation-{dialog.checked.version}-{language}-{kind}")
    assert fingerprint(copied) == before
