"""Full desktop regression shards, reusing the isolated non-release runner."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

import run_desktop_tests as runner

ROOT = Path(__file__).resolve().parents[2]
PLAN = Path(__file__).with_name("integration_candidate_plan.json")


def load_plan(path=PLAN):
    plan = json.loads(path.read_text(encoding="utf8"))
    shards = plan["shards"]
    files = [name for shard in shards for name in shard["files"]]
    available = {p.relative_to(runner.TESTS).as_posix() for p in runner.discover_files()}
    if (plan["schema_version"] != 1 or [s["index"] for s in shards] != list(range(8))
            or any(not s["files"] or type(s["expected_collected"]) is not int or s["expected_collected"] <= 0 for s in shards) or len(files) != len(set(files)) or set(files) != available):
        raise ValueError("Candidate plan must include every desktop file exactly once")
    return shards


def verify(directory, *, expected_head):
    shards = load_plan()
    states = []
    nodeids = []
    counts = Counter()
    subtests = Counter()
    for shard in shards:
        matches = list(directory.rglob(f"shard-{shard['index']}/results.json"))
        if len(matches) != 1:
            raise ValueError("Missing or repeated shard evidence")
        state = json.loads(matches[0].read_text(encoding="utf8"))
        collection = json.loads(matches[0].with_name("collection.json").read_text(encoding="utf8"))["nodeids"]
        expected = {"source/tests/" + name for name in shard["files"]}
        executed = [node for batch in state["results"] for node in batch["outcomes"]["executed_nodeids"]]
        if (state["source_commit"] != expected_head or not state["complete"] or not state["successful"]
                or set(state["files"]) != expected or state["collected"] != len(collection)
                or state["collected"] != shard["expected_collected"]
                or set(executed) != set(collection) or len(executed) != len(set(executed))
                or any(not row["successful"] or row["exit_code"] != 0 for row in state["results"])):
            raise ValueError("Incomplete, failed or different-head shard")
        states.append({"index": shard["index"], "collected": state["collected"], "counts": state["counts"],
                       "subtest_counts": state["subtest_counts"]})
        counts.update(state["counts"])
        subtests.update(state["subtest_counts"])
        nodeids.extend(collection)
    if len(nodeids) != len(set(nodeids)):
        raise ValueError("Repeated test cases across shards")
    return {"head": expected_head, "collected": len(nodeids), "counts": dict(counts),
            "subtest_counts": dict(subtests), "shards": states,
            "all_desktop_files_included": True, "expected_collected": sum(s["expected_collected"] for s in shards), "excluded_release_files": runner.EXCLUDED_FILES,
            "installer_built": False, "installed_acceptance_proven": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, choices=range(8))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args(argv)
    if args.verify is not None:
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        result = verify(args.verify, expected_head=head)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2), encoding="utf8")
        print(json.dumps(result))
        return 0
    if args.shard is None:
        parser.error("Select one shard or --verify")
    shard = load_plan()[args.shard]
    return runner.main(["--output-dir", str(args.output / f"shard-{args.shard}"), "--batch-size", "1",
                        "--files", *shard["files"]])


if __name__ == "__main__":
    raise SystemExit(main())
