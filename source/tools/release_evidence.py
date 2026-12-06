"""Deterministic evidence and fail-closed contracts for Phase 4 artifacts."""

from __future__ import annotations

import hashlib
import json
import platform
import re
import stat
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from types import MappingProxyType

from services.v5_2_contract_metadata import CONTRACT_SHA256, CONTRACT_VERSION
from tools.release_safety import ReleaseSafetyError, scan_files

WINDOWS_X64_MACHINES = frozenset({"amd64", "x86_64"})
UPDATE_RUNTIME_PATH_TOKENS = frozenset(
    {
        "signed_manifest",
        "update_client",
        "update_manifest",
        "update_service",
        "update_coordinator",
        "update_panel",
        "native_update_broker",
        "update_native_broker",
        "update_delivery",
        "updater",
    }
)
UPDATE_RUNTIME_CODE_MARKERS = (
    "KOMI_UPDATE_",
    "/api/v1/update",
    '"forced_update"',
    '"remote_update"',
    '"silent_update"',
    '"update_check"',
    '"update_event"',
)
# Reviewed closed surface; side-by-side changes preserve absent policy/native adapter. These are build
# authority, never supplied by a payload manifest, environment or preference.
# Canonical LF permits ordinary Windows checkout line endings, not code changes.
CLOSED_PILOT_RUNTIME_SHA256 = MappingProxyType({
    "source/app.py": "fe86ce97d1cd6f45ea1824e0ae32f820167878acf700c96f5a18c1b3e16b9b28",
    "source/ui/settings/page.py": "32af010f1758a2a9998d060010a519f8c63625185e808a838809c9235b8e2014",
    "source/services/update_service.py": "db3fe1184a95b999a55e7169b0acc9bf50180454fcc2b19e18d477adbc4489ad",
    "source/services/update_coordinator.py": "a8f66a3a9e874ce4a02b542f2a45b65d6bc5071d3557d25fabc0412661cd5df6",
    "source/ui/update_panel.py": "e4169a6e381fe0c107d16cec8b1be651a60fecc63ac7de0bf13a6f1f727763f7",
})
PILOT_UPDATE_STATE = "closed-pilot-no-policy-no-native-apply"
REQUIREMENT_RE = re.compile(r"^([A-Za-z0-9_.-]+)==([^\s\\]+)")
NATIVE_DEPENDENCY_ROOTS = (
    "node-runtime/node_modules/",
    "web-runtime-seed/.next/",
    "web-runtime-seed/node_modules/",
)
LOCKED_DEPENDENCY_CODE_ROOTS = NATIVE_DEPENDENCY_ROOTS + (
    "runtime/Lib/site-packages/",
)
DEPENDENCY_CODE_SUFFIXES = frozenset({".js", ".mjs", ".py", ".pyi", ".ts", ".tsx"})
DEPENDENCY_CODE_FALSE_POSITIVES = frozenset(
    {"basic-auth-url", "credential-file", "private-key"}
)


class ReleaseContractError(RuntimeError):
    """A release condition is missing; never downgrade this to a warning."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_joint_e2e_evidence(
    path: Path | None,
    *,
    version: str,
    source_commit: str,
) -> dict[str, object]:
    """Load a sanitized Joint Desktop-Staging E2E release-gate result.

    A missing file is an explicit HOLD state so an unsigned/internal candidate
    can still be assembled. A supplied file is treated as release evidence and
    therefore must match the exact product, source and shared-contract identity;
    malformed or mismatched evidence is rejected instead of being downgraded to
    a warning.

    The input deliberately contains no token, request/response body, customer
    data or endpoint credential. Only the result summary and its SHA-256 are
    copied into artifact manifests.
    """

    base: dict[str, object] = {
        "schema_version": 1,
        "state": "missing-blocked",
        "verified": False,
        "environment": "staging",
        "product_version": version,
        "source_commit": source_commit,
        "contract_version": CONTRACT_VERSION,
        "contract_sha256": CONTRACT_SHA256,
        "evidence_sha256": None,
        "checks": {
            "joint_e2e_passed": False,
            "dashboard_readback_passed": False,
            "cleanup_deactivate_passed": False,
        },
    }
    if path is None:
        return base
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseContractError("Joint E2E evidence is unreadable or invalid JSON") from exc
    if not isinstance(payload, dict):
        raise ReleaseContractError("Joint E2E evidence must be a JSON object")

    expected_identity = {
        "schema_version": 1,
        "product_version": version,
        "source_commit": source_commit,
        "contract_version": CONTRACT_VERSION,
        "contract_sha256": CONTRACT_SHA256,
        "environment": "staging",
    }
    mismatches = [
        key for key, expected in expected_identity.items() if payload.get(key) != expected
    ]
    if mismatches:
        raise ReleaseContractError(
            "Joint E2E evidence identity mismatch: " + ", ".join(sorted(mismatches))
        )

    check_names = (
        "joint_e2e_passed",
        "dashboard_readback_passed",
        "cleanup_deactivate_passed",
    )
    invalid_checks = [name for name in check_names if not isinstance(payload.get(name), bool)]
    if invalid_checks:
        raise ReleaseContractError(
            "Joint E2E evidence check must be boolean: " + ", ".join(invalid_checks)
        )
    checks = {name: bool(payload[name]) for name in check_names}
    verified = all(checks.values())
    return {
        **base,
        "state": "verified" if verified else "failed-blocked",
        "verified": verified,
        "evidence_sha256": hashlib.sha256(raw).hexdigest(),
        "checks": checks,
    }


def require_windows_x64(
    *,
    platform_name: str | None = None,
    machine: str | None = None,
) -> dict[str, str]:
    platform_name = platform_name or sys.platform
    machine = (machine or platform.machine()).strip().casefold()
    if platform_name != "win32" or machine not in WINDOWS_X64_MACHINES:
        raise ReleaseContractError(
            f"Windows x64 target-native build required; got platform={platform_name}, machine={machine or 'unknown'}"
        )
    return {"platform": platform_name, "machine": machine, "evidence_level": "target-native-build"}


def build_environment_label(*, platform_name: str, machine: str, virtualized: bool) -> str:
    machine = machine.strip().casefold()
    if platform_name == "win32" and machine in WINDOWS_X64_MACHINES and not virtualized:
        return "windows-x64-native"
    if platform_name == "win32" and machine in WINDOWS_X64_MACHINES:
        return "windows-x64-vm-preflight"
    if platform_name == "win32":
        return f"windows-{machine or 'unknown'}-vm-preflight"
    return f"{platform_name}-{machine or 'unknown'}-local-preflight"


def _runtime_text_files(root: Path) -> Iterable[Path]:
    allowed = {".cmd", ".js", ".mjs", ".ps1", ".py", ".ts", ".tsx"}
    return (path for path in root.rglob("*") if path.is_file() and path.suffix.casefold() in allowed)


def _update_runtime_findings(root: Path, *, ignored=frozenset(), closed_pilot=False):
    findings: list[str] = []
    for path in root.rglob("*"):
        relative_path = path.relative_to(root)
        relative = relative_path.as_posix()
        if relative in ignored:
            continue
        normalized_parts = {
            re.sub(r"[^a-z0-9_]+", "_", part.casefold()).strip("_")
            for part in (*relative_path.parts, path.stem)
        }
        if normalized_parts.intersection(UPDATE_RUNTIME_PATH_TOKENS):
            findings.append(relative)
        if closed_pilot and path.name.casefold() == "approved-updates.json":
            findings.append(relative)
    for path in _runtime_text_files(root):
        relative = path.relative_to(root).as_posix()
        if relative in ignored:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        markers = UPDATE_RUNTIME_CODE_MARKERS
        if closed_pilot:
            markers += ("TRUSTED_POLICY_SHA256", "services.update_service", "services.update_coordinator")
        if any(marker in text for marker in markers):
            findings.append(relative)
        if (closed_pilot and relative.startswith("source/")
                and re.search(r"\b(?:update_service|update_coordinator|update_panel|UpdatePanel|ReleaseChecks|start_automatic_checks|UpdateManager|UpdatePolicy|ReceiptPolicy|ApplyCoordinator)\b", text)):
            findings.append(relative)
    return findings


def assert_no_update_runtime_paths(root: Path) -> None:
    """Default/production boundary: no Update runtime, including bare modules."""
    findings = _update_runtime_findings(root)
    if findings:
        raise ReleaseContractError(
            "Phase 3 Update runtime path found: " + ", ".join(sorted(set(findings))[:20])
        )


def validate_update_runtime_profile(profile: str, *, customer_release: bool = False) -> None:
    if profile not in {"absent", "closed-pilot"}:
        raise ReleaseContractError("Unknown update runtime build profile")
    if customer_release and profile != "absent":
        raise ReleaseContractError("Closed Update pilot cannot be a customer/production release")


def assert_update_runtime_profile(root: Path, *, profile: str = "absent", customer_release: bool = False) -> str:
    """Allow only the exact reviewed, unprovisioned pilot surface explicitly.

    This build exception authorizes no runtime policy, publisher, delivery,
    broker or installation. New/changed wiring requires another source review.
    Default and customer profiles keep the strict absence gate.
    """
    validate_update_runtime_profile(profile, customer_release=customer_release)
    if profile == "absent":
        assert_no_update_runtime_paths(root)
        return "absent-phase-3-deferred"
    for relative, expected in CLOSED_PILOT_RUNTIME_SHA256.items():
        path = root / relative
        if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (path, *path.parents)):
            raise ReleaseContractError("Closed pilot runtime must use ordinary local source files")
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 128 * 1024:
                raise ReleaseContractError("Closed pilot runtime must use ordinary bounded source files")
            digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        except OSError as error:
            raise ReleaseContractError("Closed pilot reviewed runtime is missing") from error
        if digest != expected:
            raise ReleaseContractError("Closed pilot runtime differs from reviewed fail-closed source: " + relative)
    findings = _update_runtime_findings(root, ignored=frozenset(CLOSED_PILOT_RUNTIME_SHA256), closed_pilot=True)
    if findings:
        raise ReleaseContractError("Closed pilot contains unapproved Update activation: " + ", ".join(sorted(set(findings))[:20]))
    return PILOT_UPDATE_STATE


def assert_registration_fail_closed_payload(root: Path) -> None:
    forbidden_names = {
        "registration-policy.json",
        "registration_policy.json",
        "registration-bootstrap.json",
        "registration_bootstrap.json",
        "komi-registration-bootstrap.dat",
    }
    findings = [
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name.casefold() in forbidden_names
    ]
    if findings:
        raise ReleaseContractError(
            "Release payload must not enable Registration: " + ", ".join(sorted(findings))
        )


def assert_native_payload_safe(root: Path) -> None:
    """Reuse Phase 0 scanning while allowing only bundled production dependencies.

    ``node_modules`` and generated ``dist`` directories are forbidden in source
    artifacts. A self-contained native runtime needs its traced production Node
    dependencies, so only ``forbidden-path`` findings below the two explicit
    runtime roots are filtered. Scanner-name false positives are filtered only
    for locked dependency source code below explicit runtime roots; real token
    patterns, credential files and forbidden file types remain blocking.
    """

    files = [path for path in root.rglob("*") if path.is_file()]
    findings = scan_files(files, root=root)
    blocking = [
        finding
        for finding in findings
        if not (
            finding.category == "forbidden-path"
            and finding.path.startswith(NATIVE_DEPENDENCY_ROOTS)
        )
        and not (
            finding.category in DEPENDENCY_CODE_FALSE_POSITIVES
            and finding.path.startswith(LOCKED_DEPENDENCY_CODE_ROOTS)
            and Path(finding.path).suffix.casefold() in DEPENDENCY_CODE_SUFFIXES
        )
    ]
    if blocking:
        raise ReleaseSafetyError(blocking)


def file_inventory(root: Path) -> list[dict[str, object]]:
    return [
        {
            "path": path.relative_to(root).as_posix(),
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
        }
        for path in sorted(root.rglob("*"), key=lambda item: item.as_posix())
        if path.is_file()
    ]


def _python_components(requirements_lock: Path) -> list[dict[str, str]]:
    components: dict[str, dict[str, str]] = {}
    for line in requirements_lock.read_text(encoding="utf-8").splitlines():
        match = REQUIREMENT_RE.match(line.strip())
        if not match:
            continue
        name, version = match.groups()
        normalized = name.replace("_", "-").casefold()
        components[normalized] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{normalized}@{version}",
        }
    return [components[name] for name in sorted(components)]


def _node_components(package_lock: Path) -> list[dict[str, str]]:
    payload = json.loads(package_lock.read_text(encoding="utf-8"))
    components: dict[str, dict[str, str]] = {}
    for package_path, metadata in payload.get("packages", {}).items():
        if not package_path.startswith("node_modules/") or not isinstance(metadata, dict):
            continue
        name = package_path.removeprefix("node_modules/")
        version = str(metadata.get("version", "")).strip()
        if not name or not version:
            continue
        components[name] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name.replace('@', '%40')}@{version}",
        }
    return [components[name] for name in sorted(components)]


def cyclonedx_sbom(
    *,
    version: str,
    source_commit: str,
    requirements_lock: Path,
    package_lock: Path,
) -> dict[str, object]:
    components = _python_components(requirements_lock) + _node_components(package_lock)
    components.sort(key=lambda item: (str(item["type"]), str(item["name"]), str(item["version"])))
    serial_seed = f"komi-report-v5:{version}:{source_commit}"
    serial = hashlib.sha256(serial_seed.encode("utf-8")).hexdigest()
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{serial[:8]}-{serial[8:12]}-{serial[12:16]}-{serial[16:20]}-{serial[20:32]}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "KOMI Report V5",
                "version": version,
                "properties": [{"name": "source_commit", "value": source_commit}],
            }
        },
        "components": components,
    }


def write_release_evidence(
    *,
    artifact: Path,
    payload_root: Path,
    output_dir: Path,
    version: str,
    source_commit: str,
    source_state: str,
    target: str,
    build_environment: str,
    signing: str,
    requirements_lock: Path,
    package_lock: Path,
    artifact_identity_prefix: str = "komi-report-v5-windows-x64-rc",
    manifest_name: str = "RC_MANIFEST.json",
    registration_runtime: str = "fail-closed-no-policy-artefact",
    update_runtime_profile: str = "absent",
    customer_release: bool = False,
) -> dict[str, object]:
    assert_native_payload_safe(payload_root)
    update_state = assert_update_runtime_profile(payload_root, profile=update_runtime_profile,
                                               customer_release=customer_release)
    assert_registration_fail_closed_payload(payload_root)
    output_dir.mkdir(parents=True, exist_ok=True)

    inventory = file_inventory(payload_root)
    inventory_path = output_dir / "FILE_INVENTORY.json"
    inventory_path.write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")

    sbom = cyclonedx_sbom(
        version=version,
        source_commit=source_commit,
        requirements_lock=requirements_lock,
        package_lock=package_lock,
    )
    sbom_path = output_dir / "SBOM.cdx.json"
    sbom_path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")

    artifact_sha256 = sha256_file(artifact)
    checksums_path = output_dir / "CHECKSUMS.sha256"
    checksums_path.write_text(f"{artifact_sha256}  {artifact.name}\n", encoding="ascii")

    manifest = {
        "schema_version": 1,
        "product": "KOMI Report V5",
        "version": version,
        "contract_version": CONTRACT_VERSION,
        "contract_sha256": CONTRACT_SHA256,
        "artifact": artifact.name,
        "artifact_identity": f"{artifact_identity_prefix}-{version}-{source_commit[:12]}",
        "artifact_sha256": artifact_sha256,
        "source_commit": source_commit,
        "source_state": source_state,
        "target": target,
        "build_environment": build_environment,
        "signing": signing,
        "file_count": len(inventory),
        "file_inventory": inventory_path.name,
        "sbom": sbom_path.name,
        "registration_runtime": registration_runtime,
        "update_runtime": update_state,
        "update_runtime_profile": update_runtime_profile,
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "production_go": False,
    }
    if update_runtime_profile == "closed-pilot":
        manifest.update(release_profile="closed-update-pilot", release_decision="HOLD",
                        installed_acceptance_proven=False)
    (output_dir / manifest_name).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest
