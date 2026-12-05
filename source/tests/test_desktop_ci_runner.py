"""Prevent false-green CI results and accidental printer/Internet traffic."""

import base64
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUPPORT = ROOT / "tools" / "ci"
SPEC = importlib.util.spec_from_file_location("desktop_ci_runner", SUPPORT / "run_desktop_tests.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_batch_plan_preserves_every_case_without_repeating_qt_state():
    cases = [f"tests/test_sample.py::test_case[{index}]" for index in range(29)]
    plan = runner.batches(cases, 12)
    assert list(map(len, plan)) == [12, 12, 5]
    assert [node for batch in plan for node in batch] == cases
    with pytest.raises(ValueError):
        runner.batches([], 12)
    with pytest.raises(ValueError):
        runner.batches([cases[0], cases[0]], 12)


@pytest.mark.parametrize("process_code, report_code, executed, failed, expected", [
    (0, 0, ["first", "second"], 0, True),
    (0, 0, ["first"], 0, False),
    (0, 0, ["first", "second", "unplanned"], 0, False),
    (1, 0, ["first", "second"], 0, False),
    ("timeout", 0, ["first", "second"], 0, False),
    (0, 1, ["first", "second"], 0, False),
    (0, 0, ["first", "second"], 1, False),
])
def test_ci_does_not_pass_missing_crashed_or_failed_cases(process_code, report_code, executed, failed, expected):
    outcomes = {"exit_code": report_code, "executed_nodeids": executed, "counts": {"failed": failed}}
    assert runner.batch_complete(["first", "second"], {"exit_code": process_code}, outcomes) is expected


def test_custom_selection_cannot_escape_the_test_directory_or_include_release_builders():
    assert runner.discover_files(["test_report_models"])[0].name == "test_report_models.py"
    for selection in ("../../app", "test_release_builder", "missing_test"):
        with pytest.raises(ValueError):
            runner.discover_files([selection])
    with pytest.raises(ValueError):
        runner.discover_files(["test_report_models", "test_report_models.py"])


def test_runner_overrides_production_paths_before_collection(tmp_path, monkeypatch):
    monkeypatch.setenv("KOMI_V53_DB_PATH", "production.sqlite3")
    monkeypatch.setenv("KOMI_V53_APP_HOME", "production-home")
    monkeypatch.setenv("KOMI_V46_DATABASE", "production-legacy.sqlite3")
    monkeypatch.setenv("KOMI_UNEXPECTED_OVERRIDE", "production-value")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k only_one_case")
    monkeypatch.setenv("PYTEST_PLUGINS", "untrusted_developer_plugin")
    env = runner.isolated_environment(tmp_path / "synthetic")
    assert "KOMI_V53_DB_PATH" not in env
    config = tomllib.loads(Path(env["KOMI_V53_RUNTIME_CONFIG"]).read_text(encoding="utf8"))
    assert Path(config["runtime"]["db_path"]).parent == tmp_path / "synthetic"
    assert Path(env["KOMI_V53_APP_HOME"]) == tmp_path / "synthetic"
    assert env["KOMI_DISCOVERY_DISABLED"] == "1"
    assert env["KOMI_CI_NETWORK"] == "loopback"
    assert env["KOMI_PROJECT_ROOT"] == str(ROOT)
    assert Path(env["KOMI_V46_DATABASE"]).parent == tmp_path / "synthetic"
    assert not Path(env["KOMI_V46_DATABASE"]).exists()
    for name in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        assert Path(env[name]).is_relative_to(tmp_path / "synthetic")
        assert Path(env[name]).is_dir()
    for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "KOMI_UNEXPECTED_OVERRIDE"):
        assert name not in env
    assert os.environ["KOMI_V53_DB_PATH"] == "production.sqlite3"
    assert os.environ["PYTEST_ADDOPTS"] == "-k only_one_case"


def test_network_guard_allows_loopback_but_blocks_external_dns_and_connections(tmp_path):
    script = """
import socket
with socket.socket() as listener:
    listener.bind(('127.0.0.1', 0))
    listener.listen()
    with socket.create_connection(listener.getsockname(), timeout=1) as client:
        connection, _ = listener.accept()
        connection.close()
for operation in (
    lambda: socket.getaddrinfo('printer.example.invalid', 443),
    lambda: socket.create_connection(('198.51.100.1', 443), timeout=1),
    lambda: socket.socket().bind(('198.51.100.1', 0)),
    lambda: socket.socket(type=socket.SOCK_DGRAM).sendto(b'test', ('198.51.100.1', 443)),
):
    try:
        operation()
    except PermissionError:
        pass
    else:
        raise AssertionError('Non-loopback traffic was not blocked')
"""
    result = subprocess.run(
        [sys.executable, "-c", script], env=runner.isolated_environment(tmp_path / "network"),
        capture_output=True, text=True, encoding="utf8", timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_wildcard_udp_bind_is_restricted_to_loopback_and_local_discovery_still_works(tmp_path):
    script = """
import ipaddress
import socket
from local_network import install
install()  # Repeated installation must not recursively wrap bind.
addresses = [(socket.AF_INET, '0.0.0.0'), (socket.AF_INET, '')]
if socket.has_ipv6:
    addresses.extend([(socket.AF_INET6, '::'), (socket.AF_INET6, '')])
for family, host in addresses:
    with socket.socket(family, socket.SOCK_DGRAM) as listener:
        listener.bind((host, 0))
        listener.settimeout(1)
        assert ipaddress.ip_address(listener.getsockname()[0]).is_loopback
        with socket.socket(family, socket.SOCK_DGRAM) as sender:
            sender.sendto(b'local-only', listener.getsockname())
        assert listener.recvfrom(128)[0] == b'local-only'
"""
    result = subprocess.run(
        [sys.executable, "-c", script], env=runner.isolated_environment(tmp_path / "wildcard"),
        capture_output=True, text=True, encoding="utf8", timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_inherited_pytest_filters_cannot_hide_cases_from_collection_or_execution(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k selected")
    monkeypatch.setenv("PYTEST_PLUGINS", "nonexistent_developer_plugin")
    case = tmp_path / "test_unfiltered.py"
    case.write_text("def test_selected(): pass\ndef test_other(): pass\n", encoding="utf8")
    collection = tmp_path / "collection.json"
    outcomes = tmp_path / "outcomes.json"
    env = runner.isolated_environment(tmp_path / "unfiltered")
    env["KOMI_CI_COLLECTION"] = str(collection)
    env["KOMI_CI_OUTCOMES"] = str(outcomes)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "desktop_ci_plugin", str(case), "-q"],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf8", timeout=40,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    planned = json.loads(collection.read_text(encoding="utf8"))["nodeids"]
    evidence = json.loads(outcomes.read_text(encoding="utf8"))
    assert len(planned) == evidence["counts"]["passed"] == 2
    assert set(planned) == set(evidence["executed_nodeids"])


def test_pytest_evidence_distinguishes_pass_skip_xfail_failure_and_setup_error(tmp_path):
    case = tmp_path / "test_outcomes.py"
    case.write_text("""
import pytest
def test_pass(): pass
def test_skip(): pytest.skip('synthetic skip')
@pytest.mark.xfail(strict=True)
def test_xfail(): assert False
def test_failure(): assert False
@pytest.fixture
def broken(): raise RuntimeError('synthetic setup error')
def test_setup_error(broken): pass
""", encoding="utf8")
    outcome = tmp_path / "outcomes.json"
    env = runner.isolated_environment(tmp_path / "runtime")
    env["KOMI_CI_OUTCOMES"] = str(outcome)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "desktop_ci_plugin", str(case), "-q"],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf8", timeout=40,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    evidence = json.loads(outcome.read_text(encoding="utf8"))
    assert evidence["counts"] == {"passed": 1, "failed": 1, "skipped": 1, "error": 1, "xfailed": 1, "xpassed": 0}
    assert len(evidence["executed_nodeids"]) == 5


@pytest.mark.parametrize("fail", [False, True])
def test_pytest_subtest_evidence_keeps_top_level_and_subtest_outcomes_separate(tmp_path, fail):
    case = tmp_path / "test_subtest_outcomes.py"
    case.write_text(f"""
import unittest
class Cases(unittest.TestCase):
    def test_subcases(self):
        for value in (1, 2):
            with self.subTest(value=value):
                assert not ({fail!r} and value == 2)
""", encoding="utf8")
    outcome = tmp_path / "outcomes.json"
    env = runner.isolated_environment(tmp_path / "subtests")
    env["KOMI_CI_OUTCOMES"] = str(outcome)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "desktop_ci_plugin", str(case), "-qq"],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf8", timeout=40,
    )
    assert result.returncode == int(fail), result.stdout + result.stderr
    evidence = json.loads(outcome.read_text(encoding="utf8"))
    # unittest reports its containing method as passed even when a subTest
    # failed; retain that fact, while the separate subtest failure fails CI.
    assert evidence["counts"]["passed"] == 1
    assert evidence["counts"]["failed"] == 0
    assert evidence["subtest_counts"]["passed"] == 2 - int(fail)
    assert evidence["subtest_counts"]["failed"] == int(fail)
    assert len(evidence["executed_nodeids"]) == 1
    assert runner.batch_complete(
        evidence["executed_nodeids"], {"exit_code": result.returncode}, evidence,
    ) is not fail


def test_release_suite_is_explicit_complete_and_separate_from_desktop():
    desktop = runner.discover_files()
    release = runner.discover_files(suite="release")
    assert {path.name for path in release} == set(runner.EXCLUDED_FILES)
    assert len(release) == 5
    assert not set(desktop) & set(release)
    assert runner.discover_files(["test_release_builder"], suite="release")[0].name == "test_release_builder.py"
    for selection in ("../../app", "test_report_models", "missing_test"):
        with pytest.raises(ValueError):
            runner.discover_files([selection], suite="release")
    with pytest.raises(ValueError):
        runner.discover_files(suite="unrecognized")


def test_release_suite_cannot_silently_omit_missing_contract_file(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "TESTS", tmp_path)
    for name in list(runner.EXCLUDED_FILES)[1:]:
        (tmp_path / name).write_text("def test_contract(): pass\n", encoding="utf8")
    with pytest.raises(ValueError, match="Missing release test files"):
        runner.discover_files(suite="release")


def test_candidate_requires_desktop_web_and_release_validation():
    workflow = (ROOT / ".github/workflows/desktop-regression.yml").read_text(encoding="utf8")
    assert "needs: [windows-desktop, web-validation, release-validation]" in workflow
    assert "contents: read" in workflow
    assert "self-hosted" not in workflow
    assert "--suite release" in workflow
    assert "test:security test:numeric test:report-users lint build" in workflow
    assert "npm --prefix web audit --json" in workflow
    assert "pip_audit --disable-pip --no-deps" in workflow
    assert "Installer builds require the full regression selection" in workflow


def test_inno_checksum_and_signature_checks_precede_compiler_setup():
    workflow = (ROOT / ".github/workflows/windows-installer-candidate.yml").read_text(encoding="utf8")
    assert "5ad54ca3def786f8f4212552e54cc6d8d61329e2d24a1cfee0571d42c2684ff1" in workflow
    execute = workflow.index("Start-Process -FilePath $setup")
    assert workflow.index("if ($actual -ne $expected)") < execute
    assert workflow.index("if ($signature.Status -ne 'Valid')") < execute
    assert "release_decision -ne 'HOLD'" in workflow
    assert "production_go -ne $false" in workflow

@pytest.mark.parametrize("kind", ["valid", "empty", "invalid", "private"])
def test_candidate_prepares_only_valid_public_issuer_keys(tmp_path, kind):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    public = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    row = {"kid": "synthetic", "public_key_base64url": base64.urlsafe_b64encode(public).rstrip(b"=").decode()}
    if kind == "private":
        row["private_key"] = "unsupported"
    bundle = json.dumps({"schema_version": 1, "algorithm": "Ed25519", "keys": [row]})
    inputs = {"empty": "", "invalid": "{}", "valid": bundle, "private": bundle}
    workflow = (ROOT / ".github/workflows/windows-installer-candidate.yml").read_text(encoding="utf8")
    script = textwrap.dedent(workflow.split("@'\n", 1)[1].split("'@ | python -", 1)[0])
    outputs = tmp_path / "env"
    env = dict(os.environ, RUNNER_TEMP=str(tmp_path), GITHUB_ENV=str(outputs), ISSUER_PUBLIC_KEYS=inputs[kind])
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT / "source", env=env,
                            capture_output=True, text=True, timeout=30)
    keys = tmp_path / "komi-issuer-public-keys.json"
    if kind == "valid":
        assert result.returncode == 0 and keys.read_bytes() == bundle.encode()
        assert outputs.read_text().strip() == f"KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_BUILD_FILE={keys}"
    else:
        assert result.returncode != 0 and not keys.exists() and not outputs.exists()


def test_branch_push_runs_feature_tests_without_creating_an_installer():
    regression = (ROOT / ".github/workflows/desktop-regression.yml").read_text(encoding="utf8")
    job = regression.split("  installer-candidate:\n", 1)[1].split("  windows-desktop:\n", 1)[0]
    assert "    if: github.event_name == 'workflow_dispatch' && inputs.build_installer\n" in job
    assert "secrets:" not in job
    candidate = (ROOT / ".github/workflows/windows-installer-candidate.yml").read_text(encoding="utf8")
    assert "workflow_dispatch:" not in candidate and "secrets." not in candidate
    assert candidate.count("actions/upload-artifact@") == 1
    assert candidate.index("windows_unified_install_lab.ps1") < candidate.index("actions/upload-artifact@")
