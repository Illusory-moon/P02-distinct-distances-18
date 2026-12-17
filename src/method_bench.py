"""Measure the round-03 branch variants and write reproducible records."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import mean, stdev
from time import perf_counter

HERE = Path(__file__).resolve().parent


def compile_engine(directory):
    compiler = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    )
    executable = directory / "p02-r3.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/optimize+", "/platform:x64",
         f"/out:{executable}", str(HERE / "search_engine.cs")],
        check=True,
    )
    return executable


def parse_branch(line, mode, grid):
    kind, seconds, work, best, details = line.split("\t")
    fields = details.split(";")
    result = {
        "kind": kind,
        "seconds": float(seconds),
        "work": int(work),
        "best": int(best),
        "mode": mode,
    }
    if kind in {"found", "best"}:
        result["points"] = [list(divmod(int(value), grid))
                             for value in fields[-1].split(",")]
    else:
        result["depth_nodes"] = [int(value) for value in fields[0].split(",")]
        result["size_prunes"] = int(fields[1])
        result["distance_prunes"] = int(fields[2])
        result["roots_done"] = int(fields[3])
        result["status"] = fields[4]
    return result


def run_branch(executable, mode, target, out):
    started = perf_counter()
    process = subprocess.run(
        [str(executable), mode, "9", str(target), "0", "-", "0", "2", "0", "1"],
        capture_output=True, text=True, check=True,
    )
    elapsed = perf_counter() - started
    log = out / f"method_{mode}_{target}.log"
    log.write_text(process.stdout, encoding="utf-8")
    events = [parse_branch(line, mode, 9)
              for line in process.stdout.splitlines() if line.strip()]
    done = next(event for event in reversed(events) if event["kind"] == "done")
    found = next((event for event in events if event["kind"] == "found"), None)
    record = {
        "mode": mode,
        "grid_size": 9,
        "target": target,
        "wall_seconds": elapsed,
        "nodes": done["work"],
        "nodes_per_second": done["work"] / done["seconds"] if done["seconds"] else 0,
        "done": done,
        "found": found,
        "log": str(log),
    }
    if found:
        path = out / f"method_{mode}_{target}_solution.json"
        path.write_text(json.dumps({
            "grid_size": 9, "max_size": len(found["points"]),
            "source": f"round-03 {mode} regression", "points": found["points"],
        }, indent=2) + "\n", encoding="utf-8")
        verify = subprocess.run(
            [sys.executable, os.fspath(HERE / "verify.py"), os.fspath(path),
             "--cross-check"],
            capture_output=True, text=True, check=False,
        )
        record["verification_exit_code"] = verify.returncode
        record["verification_output"] = verify.stdout + verify.stderr
        record["solution"] = str(path)
    return record


def run_sample(executable, out):
    process = subprocess.run(
        [str(executable), "sample", "10", "10", "0", "-", "0", "0",
         "10310", "40", "250"], capture_output=True, text=True, check=True,
    )
    log = out / "method_sample_10.log"
    log.write_text(process.stdout, encoding="utf-8")
    estimates = []
    total_work = 0
    for line in process.stdout.splitlines():
        match = re.match(r"block\t(\d+)\t(\d+)\t([0-9.eE+-]+)$", line)
        if match:
            total_work = int(match.group(2))
            estimates.append(float(match.group(3)))
    return {
        "label": "HEURISTIC",
        "grid_size": 10,
        "target": 10,
        "blocks": len(estimates),
        "samples_per_block": 250,
        "estimated_nodes_mean": mean(estimates),
        "estimated_nodes_standard_error": stdev(estimates) / len(estimates) ** 0.5,
        "worker_nodes": total_work,
        "log": str(log),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=HERE / "out")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    modes = ["branch", "branch-mod", "branch-clique", "branch-combo"]
    with tempfile.TemporaryDirectory(prefix="p02-r3-") as directory:
        executable = compile_engine(Path(directory))
        branch = {mode: {
            "target_8": run_branch(executable, mode, 8, args.out),
            "target_9": run_branch(executable, mode, 9, args.out),
        } for mode in modes}
        sample = run_sample(executable, args.out)
    result = {
        "status": "DONE",
        "grid_size_9": {
            "baseline_nodes": branch["branch"]["target_9"]["nodes"],
            "variants": branch,
        },
        "grid_size_10_sample": sample,
    }
    (args.out / "method_bench.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
