"""Fixed source-only migration of an owned inactive copy; no application launch."""

from pathlib import Path
import json
import os
import re
import socket
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def upgrade(root):
    from services.copy_import import _json, projection, schema_contract, verify_retention

    request = _json(root / "upgrade-request.json", 65536)
    target = root / "data/database.sqlite3"
    expected, definitions = schema_contract()
    if request.get("target_schema") != expected or request.get("schema_definitions") != list(definitions):
        return 2
    import database

    if Path(database.get_db_path()).absolute() != target or os.environ.get("KOMI_V53_APP_HOME") != str(root / "runtime"):
        return 2
    before = _json(root / "source-projection.json")
    database.init_db(_inactive_copy_sha256=request.get("database_sha256"))
    verify_retention(before, projection(target, before))
    if schema_contract() != (expected, definitions):
        return 2
    with database._open(commit=False) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] != expected:
            return 2
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            return 2
    print(
        json.dumps(
            {
                "status": "copy_upgraded",
                "target_schema": expected,
                "all_original_rows_retained": True,
                "app_activated": False,
            }
        )
    )
    return 0


def main():
    from services.copy_import import PREFIX, _json, operation_lock
    from services.import_preview import ordinary

    if len(sys.argv) != 2:
        return 2
    root = Path(sys.argv[1]).absolute()
    ordinary(root, directory=True)
    if not re.fullmatch(re.escape(PREFIX) + "[0-9a-f]{32}", root.name):
        return 2
    owner = _json(root / "owner.json", 65536)
    request = _json(root / "upgrade-request.json", 65536)
    if (
        owner.get("kind") != "komi_inactive_copy_staging"
        or request.get("kind") != "fixed_copy_upgrade"
        or owner.get("nonce") != request.get("nonce")
        or root.name != PREFIX + owner["nonce"]
    ):
        return 2
    ordinary(root / "data/database.sqlite3")

    def deny(*args, **kwargs):
        raise RuntimeError("offline_staging_worker_network_disabled")

    socket.socket.connect = deny
    socket.socket.connect_ex = deny
    socket.create_connection = deny
    socket.getaddrinfo = deny
    lease = operation_lock(root, "worker")
    try:
        return upgrade(root)
    finally:
        lease.unlock()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit(2) from None
