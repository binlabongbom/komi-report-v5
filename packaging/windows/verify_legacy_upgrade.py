"""Isolated Windows setup QA. Always use a new test directory, never a customer profile."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

LEGACY = ("5.2.12", "5.2.17")
PROBE = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from komi_version import APP_VERSION
import database
from services import autostart
profile, app, expected = (Path(p) for p in sys.argv[3:])
assert Path.home() == profile and database.get_db_path() == expected
assert APP_VERSION == sys.argv[2] and Path(database.__file__).parent == Path(sys.argv[1])
database.init_db()
if APP_VERSION == "5.2.17":
    autostart.launch_command = lambda: [str(app / "runtime/pythonw.exe"), str(app / "source/services/background_agent.py")]
    assert autostart.configure_autostart(True, apply=False).is_relative_to(profile)
    autostart.configure_autostart(True)
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def seed(source):
    day = "2026-12-10"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany(
            "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
            [
                ("db_path", str(source)),
                ("language", "th"),
                ("qa_key", "preserve history"),
            ],
        )
        for i in range(3):
            db.execute(
                "INSERT INTO devices(slot,name,host,serial,last_total,updated_at) VALUES (?,?,?,?,?,?)",
                (i, f"QA{i}", f"192.0.2.{i + 1}", f"SERIAL{i}", 100 + i, day),
            )
            db.execute(
                "INSERT INTO readings(slot,data_json) VALUES (?,?)",
                (i, json.dumps({"total": 100 + i})),
            )
            db.execute(
                "INSERT INTO price_history(device_slot,effective_date,a4_bw,created_at) VALUES (?,?,?,?)",
                (i, day, 1.25 + i, day),
            )
            db.execute(
                """INSERT INTO daily_meter_records(device_slot,record_date,opening_json,closing_json,delta_json,
                        created_at) VALUES(?,?,?,?,?,?)""",
                (i, day, "{}", "{}", json.dumps({"total": 8 + i}), day),
            )
        evidence = b"QA snapshot only"
        write(source.parent / "archives/web-observations/qa.bin", evidence)
        db.execute(
            "INSERT INTO web_observation_archives VALUES('qa','qa.bin',?,1,2026,?)",
            (hashlib.sha256(evidence).hexdigest(), day),
        )
    state = {
        "device_slot": 0,
        "record_date": "2026-12-11",
        "opening": {},
        "latest": {},
        "delta": {},
        "source": {},
        "device_identity": {"serial": "SERIAL0"},
        "sample_count": 1,
    }
    write(
        source.parent / "runtime-cache/device-1/2026-12-11.json",
        json.dumps(state).encode(),
    )


def verify(path, schema):
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
        assert db.execute("PRAGMA user_version").fetchone() == (schema,)
        opts = dict(db.execute("SELECT key,value FROM settings"))
        assert (
            opts["db_path"] == str(path)
            and opts["qa_key"] == "preserve history"
            and opts["language"] == "th"
        )
        assert db.execute(
            "SELECT slot,serial,last_total FROM devices ORDER BY slot"
        ).fetchall() == [(i, f"SERIAL{i}", 100 + i) for i in range(3)]
        assert db.execute(
            "SELECT slot,data_json FROM readings ORDER BY slot"
        ).fetchall() == [(i, json.dumps({"total": 100 + i})) for i in range(3)]
        assert db.execute(
            "SELECT device_slot,a4_bw FROM price_history ORDER BY device_slot"
        ).fetchall() == [(i, 1.25 + i) for i in range(3)]
        assert db.execute(
            "SELECT device_slot,delta_json FROM daily_meter_records ORDER BY device_slot"
        ).fetchall() == [(i, json.dumps({"total": 8 + i})) for i in range(3)]
        if schema == 35:
            assert (
                db.execute("SELECT web_protocol FROM devices").fetchall()
                == [("auto",)] * 3
            )
        if path.name == "KOMI_Report_V5_3.db":
            for table in (
                "activity_timeline",
                "account_print_snapshots",
                "synced_printer_status",
            ):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
            marker = json.loads(
                path.with_name(path.name + ".v53-owner.json").read_text(encoding="utf8")
            )
            assert marker == {
                "format": 1,
                "namespace": "komi-report-v53",
                "path_sha256": hashlib.sha256(
                    os.path.normcase(str(path)).encode()
                ).hexdigest(),
            }


def trial():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installer", type=Path)
    parser.add_argument(
        "folder", type=Path, help="New absolute folder with a plain local parent"
    )
    parser.add_argument("version", choices=LEGACY)
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="Trusted V5.2 source directory with komi_version.py and database.py",
    )
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Only exercise both fixture creation and validation",
    )
    parser.add_argument("--conflict", action="store_true")
    parser.add_argument(
        "--corrupt", action="store_true", help="Expect migration failure with rollback"
    )
    parser.add_argument(
        "--custom",
        action="store_true",
        help="Use runtime.toml with a non-default DB path",
    )
    parser.add_argument("--sha256", help="Require an exact SHA-256 installer digest")
    args = parser.parse_args()
    if args.corrupt and args.conflict:
        parser.error("Use one failure scenario at a time")
    source_root = args.source.resolve(strict=True)
    if (
        not (source_root / "database.py").is_file()
        or not (source_root / "komi_version.py").is_file()
    ):
        parser.error("Invalid legacy source")
    if not __debug__ or os.name != "nt":
        raise RuntimeError("Requires non-optimized Python on Windows")
    installer = args.installer.resolve()
    if not args.prepare_only:
        if not installer.is_file() or installer.suffix.lower() != ".exe":
            raise ValueError("Provide a local installer executable")
        installer_hash = digest(installer)
        if args.sha256 and installer_hash != args.sha256.lower():
            raise ValueError("Wrong installer digest")
    root = args.folder
    if (
        not root.is_absolute()
        or ".." in root.parts
        or str(root).startswith("\\\\")
        or any(p.lstat().st_file_attributes & 0x400 for p in root.parents)
    ):
        raise ValueError("Use an absolute local new folder and plain existing parents")
    root.mkdir(exist_ok=False)
    root = root.resolve()
    home, app = root / "profile", root / "KOMI Report V5"
    roaming, local, temp = (
        home / "AppData/Roaming",
        home / "AppData/Local",
        root / "temp",
    )
    for path in (roaming, local, temp, app):
        path.mkdir(parents=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("KOMI_", "PYTHON", "_PYI_"))
    }
    env.update(
        USERPROFILE=str(home),
        HOME=str(home),
        HOMEDRIVE=home.drive,
        HOMEPATH=str(home)[2:],
        APPDATA=str(roaming),
        LOCALAPPDATA=str(local),
        TMP=str(temp),
        TEMP=str(temp),
        KOMI_UPGRADE_TEST_ROOT=str(root),
        KOMI_DISCOVERY_DISABLED="1",
    )
    startup = roaming / "Microsoft/Windows/Start Menu/Programs/Startup"
    oldcmd, newcmd = startup / "KOMI Report V5.cmd", startup / "KOMI Report V5.3.cmd"
    legacy = {
        "source/komi_version.py": f'APP_VERSION = "{args.version}"\r\n'.encode(),
        "source/app.py": b"# QA stub only",
        "source/services/background_agent.py": b"# QA background stub only",
        "START_KOMI_REPORT.vbs": b"' legacy fixture",
        "runtime/pythonw.exe": b"Non-executable QA stub",
        "runtime/python.exe": b"Non-executable QA stub",
        "node-runtime/node.exe": b"Non-executable QA stub",
    }
    for name, content in legacy.items():
        write(app / name, content)
    write(app / "keep.txt", b"Unrelated file")
    base = home / "KOMI Report V5"
    source = base / "KOMI_Report_V5.db"
    if args.custom:
        source = home / "Accounting Folder" / "different.db"
        write(base / "runtime.toml", f"[runtime]\ndb_path = '{source}'\n".encode())
    final = home / "KOMI Report V5.3/KOMI_Report_V5_3.db"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            PROBE,
            str(source_root),
            args.version,
            str(home),
            str(app),
            str(source),
        ],
        env=env,
        cwd=root,
        check=True,
    )
    seed(source)
    verify(source, 34 if args.version == "5.2.12" else 35)
    was_enabled = args.version == "5.2.17"
    assert oldcmd.is_file() == was_enabled and not newcmd.exists()
    oldscript = oldcmd.read_bytes() if was_enabled else None
    if args.corrupt:
        with source.open("r+b") as stream:
            stream.write(b"Invalid SQLite header")
    if args.conflict:
        write(final, b"pre-existing v53 content")
    originals = {p: digest(p) for p in home.rglob("*") if p.is_file() and p != oldcmd}
    print(
        f"Fixture {args.version} verified in {root}  startup={was_enabled}  custom={args.custom}  "
        f"corrupt={args.corrupt}  source_sha256={originals[source]}",
        flush=True,
    )
    if args.prepare_only:
        return

    log = root / "setup.log"
    print("Installer SHA256", installer_hash, flush=True)
    run = subprocess.run(
        [
            str(installer),
            "/KomiTest=1",
            "/KomiLegacyTest=1",
            f"/DIR={app}",
            "/VERYSILENT",
            "/NOICONS",
            "/NOCLOSEAPPLICATIONS",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            f"/LOG={log}",
        ],
        cwd=root,
        env=env,
        timeout=210,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    print(f"Inno exit={run.returncode}, log={log}", flush=True)
    assert digest(installer) == installer_hash and log.is_file()
    assert all(digest(path) == sha for path, sha in originals.items())
    assert not (app / ".komi-v53-pending").exists() and not any(
        home.glob(".komi-52-upgrade-*")
    )
    assert (
        not list(app.glob("unins*.exe"))
        and (app / "keep.txt").read_bytes() == b"Unrelated file"
    )
    exe = app / "KOMI Report V5.3.exe"
    if args.corrupt or args.conflict:
        assert run.returncode != 0
        assert (
            "KOMI V5.2 migration error 11"
            if args.conflict
            else "KOMI V5.2 migration error 13"
        ) in log.read_text(encoding="utf-8-sig", errors="replace")
        assert (
            not exe.exists() and final.exists() == args.conflict and not newcmd.exists()
        )
        assert all(
            (app / name).read_bytes() == content for name, content in legacy.items()
        )
        assert (oldcmd.read_bytes() if oldcmd.exists() else None) == oldscript
        print(
            "PASS: migration rejected, original DB, launcher, source and Startup restored"
        )
        return
    assert run.returncode == 0 and exe.is_file() and not oldcmd.exists()
    backup = app / ".komi-v53-previous-1"
    assert (backup / "marker").read_bytes() == b"KOMIReportV52"
    assert all(
        (backup / name).read_bytes() == content and not (app / name).exists()
        for name, content in legacy.items()
    )
    if was_enabled:
        assert (backup / "KOMI Report V5.cmd.disabled").read_bytes() == oldscript
        expected = f'start "" "{str(exe).replace("%", "%%")}" "--background"'
        assert newcmd.read_text(encoding="utf8").strip().splitlines()[-1] == expected
    else:
        assert not newcmd.exists()
    verify(final, 35)
    for relative in (
        "archives/web-observations/qa.bin",
        "runtime-cache/device-1/2026-12-11.json",
    ):
        assert digest(final.parent / relative) == originals[source.parent / relative]
    env.update(QT_QPA_PLATFORM="offscreen")
    check = subprocess.run(
        [str(exe), "--smoke-test"],
        cwd=app,
        env=env,
        timeout=75,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert check.returncode == 0, check.returncode
    record = json.loads(
        final.with_suffix(".edition-smoke.json").read_text(encoding="utf8")
    )
    target_version = next(
        line.split('"')[1]
        for line in (Path(__file__).resolve().parents[2] / "source/komi_version.py")
        .read_text(encoding="utf8")
        .splitlines()
        if line.startswith("APP_VERSION = ")
    )
    assert record["version"] == target_version and record["github_updates"]
    assert digest(source) == originals[source]
    verify(final, 35)
    print(f"Isolated {target_version} startup OK after migration")
    print(
        f"PASS: 3 printers, 3 daily records, 3 readings, 3 prices, history, settings, owner, cache, "
        f"archive, startup and backups. Target SHA256={digest(final)}"
    )


if __name__ == "__main__":
    trial()
