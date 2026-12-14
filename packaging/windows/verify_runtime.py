"""Fail before freezing a Windows build with stale installed dependencies."""

import json
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from packaging.specifiers import SpecifierSet


def verify_python(lock: Path) -> None:
    pins = dict(re.findall(r"^([\w.-]+)==(\S+)", lock.read_text(encoding="utf-8"), re.MULTILINE))
    if not {"pyasn1", "pysnmp", "pyqt6", "fastapi"} <= pins.keys():
        raise SystemExit(f"Missing required runtime pins in {lock}")
    errors = []
    for name, expected in pins.items():
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = "missing"
        if actual != expected:
            errors.append(f"{name}: expected {expected}, got {actual}")
    if errors:
        raise SystemExit("Runtime differs from requirements.lock.txt\n" + "\n".join(errors))
    print(f"Python {sys.version.split()[0]}: {len(pins)} locked packages verified")


def verify_web(web: Path, node: Path, lock: Path) -> None:
    standalone = web / ".next" / "standalone"
    manifest = json.loads((standalone / "package.json").read_bytes())
    expected = json.loads(lock.read_bytes())["packages"]
    if manifest["dependencies"] != expected[""]["dependencies"]:
        raise SystemExit("Stale Web build. Rebuild the locked web project before packaging.")
    for name, version in manifest["dependencies"].items():
        actual = json.loads((standalone / "node_modules" / name / "package.json").read_bytes())["version"]
        if version != actual or actual != expected[f"node_modules/{name}"]["version"]:
            raise SystemExit(f"Unexpected Web dependency {name} {actual}")
    runtime = subprocess.check_output([str(node), "--version"], text=True, timeout=15).strip().removeprefix("v")
    bounds = expected[""]["engines"]["node"]
    if runtime not in SpecifierSet(",".join(bounds.split())):
        raise SystemExit(f"Unexpected Node.js {runtime}, expected {bounds}")
    print(f"Node.js {runtime} and Web dependencies verified")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    verify_python(root / "source" / "requirements.lock.txt")
    verify_web(Path(sys.argv[1]), Path(sys.argv[2]), root / "web" / "package-lock.json")
