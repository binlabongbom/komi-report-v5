"""Export/check a review-only historical draft; never apply or approve it."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "source"))
from services.history_preview_model import CopySelection, inspect_copy
from services import historical_reconciliation_draft as draft
from services.import_preview import PreviewBlocked


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise PreviewBlocked("draft_arguments_invalid")


def main(argv=None):
    try:
        p = Parser(description=__doc__)
        p.add_argument("command", choices=("export", "check"))
        p.add_argument("--source-root", type=Path, required=True)
        p.add_argument("--database", required=True)
        p.add_argument("--provenance", required=True)
        p.add_argument("--selection-file", type=Path)
        p.add_argument("--output", type=Path, required=True)
        p.add_argument("--sanitized-copy", action="store_true")
        args = p.parse_args(argv)
        source = CopySelection(args.source_root, args.database, args.provenance)
        if args.command == "export":
            if args.selection_file is None:
                raise PreviewBlocked("draft_selection_required")
            chosen = draft.read_json(args.selection_file)
            checked = inspect_copy(source, acknowledged=args.sanitized_copy)
            doc = draft.export(checked, chosen, args.output)
            result = {
                "status": "exported_for_review_only",
                "draft_sha256": doc["draft_sha256"],
                "changes": sum(g["changes"] for g in doc["groups"]),
                "excluded": sum(g["excluded"] for g in doc["groups"]),
                "matched": sum(g["matched"] for g in doc["groups"]),
                "apply_allowed": False,
                "approval_evidence": False,
            }
        else:
            if args.selection_file is not None:
                raise PreviewBlocked("draft_check_uses_bound_selection")
            result = draft.recheck(
                source, args.output, acknowledged=args.sanitized_copy
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        RecursionError,
        sqlite3.Error,
    ) as e:
        result = {
            "status": "blocked",
            "issues": [
                str(e) if isinstance(e, PreviewBlocked) else "draft_unavailable"
            ],
            "apply_allowed": False,
            "approval_evidence": False,
        }
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 2 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
