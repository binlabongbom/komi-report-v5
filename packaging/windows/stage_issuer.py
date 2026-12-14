"""Prepare a public-only verification bundle for the Windows package."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path


def stage(public_file: Path | None, output: Path) -> str:
    from services.offline_license_keys import (
        MAX_PUBLIC_KEYS_BYTES,
        PUBLIC_KEYS_FILENAME,
        parse_offline_license_public_keys,
    )

    output.mkdir(parents=True, exist_ok=True)
    digest = ""
    if public_file is not None:
        with public_file.open("rb") as src:
            raw = src.read(MAX_PUBLIC_KEYS_BYTES + 1)
        parse_offline_license_public_keys(raw)
        digest = hashlib.sha256(raw).hexdigest()
        (output / PUBLIC_KEYS_FILENAME).write_bytes(raw)
    # PyInstaller compiles this hook into the signed executable. Never trust
    # a sidecar hash supplied with a license or a runtime environment variable.
    (output / "komi_issuer_hook.py").write_text(
        "from services import build_edition\n"
        f"build_edition.EMERGENCY_TRUST_BUNDLE_SHA256 = {digest!r}\n",
        encoding="ascii",
    )
    return digest


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--public-file", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source"))
    print(stage(args.public_file, args.output) or "online-only")
