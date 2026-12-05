"""Bounded native presentation of service-owned copy review; no HTML/file loader."""

from dataclasses import dataclass
from pathlib import Path

from services import copy_import
from services.history_preview_model import CopySelection
from services.import_preview import PreviewBlocked, MAX_FILES, relative_name


@dataclass(frozen=True)
class InventoryRow:
    path: str
    size: int | None
    state: str


@dataclass(frozen=True)
class CopyReview:
    plan: copy_import.ImportPlan | None
    rows: tuple[InventoryRow, ...]
    issues: tuple[str, ...]
    review_items: tuple[str, ...]
    unresolved_links: int | None


def inspect_copy(source: CopySelection, *, acknowledged=False):
    plan, report = copy_import.review_copy(source, acknowledged=acknowledged)
    inventory = report.get("inventory", [])
    missing = report.get("missing_or_changed_files", [])
    if (
        not isinstance(inventory, list)
        or not isinstance(missing, list)
        or len(inventory) + len(missing) > MAX_FILES * 2
    ):
        raise PreviewBlocked("invalid_preview_model")
    changed = {relative_name(p) for p in missing}
    rows = {}
    for item in inventory:
        if not isinstance(item, dict) or type(item.get("bytes")) is not int or item["bytes"] < 0:
            raise PreviewBlocked("invalid_preview_model")
        path = relative_name(item.get("path"))
        if path in rows:
            raise PreviewBlocked("invalid_preview_model")
        rows[path] = InventoryRow(
            path, item["bytes"], "missing_or_changed" if path in changed else "checked" if plan else "unconfirmed"
        )
    for path in changed - rows.keys():
        rows[path] = InventoryRow(path, None, "missing_or_changed")
    if len(rows) > MAX_FILES:
        raise PreviewBlocked("invalid_preview_model")
    # Version comes only from an admitted plan. A rejected record's asserted
    # version/name, raw DB values, rich content or external paths never reach UI.
    return CopyReview(
        plan,
        tuple(rows[p] for p in sorted(rows)),
        tuple(report["issues"]),
        tuple(report["review_items"]),
        report.get("unresolved_imported_links"),
    )


def destination(plan, parent, name):
    if not name or "/" in name or "\\" in name:
        raise PreviewBlocked("invalid_staging_destination")
    relative_name(name)
    return copy_import.validate_staging_destination(plan, Path(parent) / name)
