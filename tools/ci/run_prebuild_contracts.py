"""Run only reviewed metadata nodes from release suites, without artifact builds.

The fixed selection excludes installer/executable/archive creation and download
fixtures. Reuse the desktop runner's fresh homes, loopback guard and outcomes.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import tempfile

import run_desktop_tests as runner

SELECTION = {
    "test_phase4_release_candidate.py": (
        "test_windows_rc_requires_target_native_x64_environment",
        "test_environment_labels_never_promote_vm_or_arm_to_native",
        "test_update_runtime_gate_is_specific_and_fail_closed",
        "test_registration_policy_artefact_is_never_packaged",
        "test_legacy_registration_bootstrap_is_never_packaged",
        "test_inventory_is_sorted_and_hashes_each_payload_file",
        "test_sbom_covers_locked_python_and_web_dependencies",
        "test_installer_is_per_user_stable_and_preserves_user_data",
        "test_rc_launcher_seeds_web_runtime_and_runs_canonical_source_layout",
    ),
    "test_release_builder.py": (
        "test_release_versions_are_aligned_to_5_2_5",
        "test_release_builder_uses_semantic_version_bumps",
        "test_macos_bundle_disables_runtime_bytecode_writes",
        "test_macos_archive_keeps_secret_scanning_enabled",
        "test_windows_portable_launchers_support_unc_redirected_folders",
    ),
    "test_phase6_customer_release.py": (
        "test_windows_customer_profile_is_not_labelled_pilot_or_lab",
        "test_macos_customer_builder_records_real_distribution_checks",
    ),
}


def main(argv=None, *, selection=SELECTION, suite="reviewed-release-metadata-only"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / "results.json"
    if manifest.exists():
        parser.error("Use a fresh evidence directory")
    selected = [f"tests/{file}::{node}" for file, nodes in selection.items() for node in nodes]
    state = {"source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=runner.ROOT, text=True).strip(),
             "suite": suite, "planned_nodeids": selected,
             "installer_built": False, "complete": False, "results": []}
    with tempfile.TemporaryDirectory(prefix="komi-metadata-ci-") as temporary:
        runtime = Path(temporary)
        collection_path = output / "collection.json"
        env = runner.isolated_environment(runtime / "collection")
        env["KOMI_CI_COLLECTION"] = str(collection_path)
        collection = runner.run_pytest([*selected, "--collect-only", "-q"], output / "collection.log", env, 120)
        collected = json.loads(collection_path.read_text(encoding="utf8"))["nodeids"] if collection_path.exists() else []
        if collection["exit_code"] != 0 or collected != selected:
            state["collection_failed"] = True
            manifest.write_text(json.dumps(state, indent=2), encoding="utf8")
            raise RuntimeError("Metadata selection missing, repeated or changed; see collection.log")
        state["collected"] = len(collected)
        for index, node in enumerate(selected, 1):
            prefix = f"batch-{index:03}"
            outcomes = output / f"{prefix}.json"
            env = runner.isolated_environment(runtime / prefix)
            env["KOMI_CI_OUTCOMES"] = str(outcomes)
            result = runner.run_pytest([node, "-q", "--tb=short"], output / f"{prefix}.log", env, 120)
            outcome = json.loads(outcomes.read_text(encoding="utf8")) if outcomes.exists() else {}
            result.update(planned_nodeids=[node], outcomes=outcome, successful=runner.batch_complete([node], result, outcome))
            state["results"].append(result)
            print(f"{index}/{len(selected)}: exit={result['exit_code']}; {outcome.get('counts', {})}", flush=True)
            if not result["successful"]:
                print((output / f"{prefix}.log").read_text(encoding="utf8", errors="replace"), flush=True)
        counts = Counter()
        for row in state["results"]:
            counts.update(row["outcomes"].get("counts", {}))
        state.update(complete=True, counts=dict(counts), successful=all(row["successful"] for row in state["results"]))
        manifest.write_text(json.dumps(state, indent=2), encoding="utf8")
        print(json.dumps({key: state[key] for key in ("suite", "collected", "counts", "complete", "successful")}))
        return 0 if state["successful"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
