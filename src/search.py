"""Run and reproduce the P02 lattice searches on Windows with Python 3."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue
from time import perf_counter

HERE = Path(__file__).resolve().parent


def save(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def build(directory):
    compiler = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    )
    executable = directory / "p02.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/optimize+", "/platform:x64",
         f"/out:{executable}", str(HERE / "search_engine.cs")],
        check=True,
    )
    return executable


def construction(grid, source, points):
    return {"grid_size": grid, "max_size": len(points), "source": source,
            "points": sorted(points)}


def verify(path):
    process = subprocess.run(
        [sys.executable, str(HERE / "verify.py"), str(path), "--cross-check"],
        capture_output=True, text=True, check=False,
    )
    return {"exit_code": process.returncode, "output": process.stdout + process.stderr}


def decode(grid, mode, line):
    kind, seconds, work, best, details = line.rstrip("\r\n").split("\t")
    event = {"kind": kind, "seconds": float(seconds), "work": int(work), "best": int(best)}
    if kind in {"best", "found"}:
        event["points"] = [list(divmod(int(point), grid)) for point in details.split(",")]
    elif mode == "branch":
        depths, size, distance, roots, status = details.split(";")
        event.update(
            depth_nodes=list(map(int, depths.split(","))),
            size_prunes=int(size), distance_prunes=int(distance), roots_done=int(roots),
        )
        if kind == "done":
            event["status"] = status
    elif mode == "greedy":
        event["histogram"] = list(map(int, details.split(",")))
    elif mode == "anneal":
        minimum, cycles = map(int, details.split(";"))
        event.update(minimum_duplicate_pairs=minimum, cycles=cycles)
    return event


def regression(executable, out):
    results = {}
    for file, points in (
        ("verify_good.json", [[0, 0], [1, 0], [0, 2]]),
        ("verify_bad.json", [[0, 0], [1, 0], [0, 2], [0, 1]]),
    ):
        save(out / file, construction(18, "verifier self-test", points))
        results[file] = verify(out / file)
    if [r["exit_code"] for r in results.values()] != [0, 1]:
        raise RuntimeError(f"verifier self-test failed: {results}")
    if "repeated squared distance" not in results["verify_bad.json"]["output"]:
        raise RuntimeError("the invalid fixture did not fail for the expected reason")
    for mode, target in (("branch", 8), ("branch", 9), ("reference", 9)):
        command = [str(executable), mode, "9", str(target), "0", "-", "0", "2"]
        if mode == "branch":
            command += ["0", "1"]
        process = subprocess.run(command, capture_output=True, text=True, check=True)
        (out / f"regression_{mode}_{target}.log").write_text(process.stdout, encoding="utf-8")
        events = [decode(9, mode, line) for line in process.stdout.splitlines()]
        results[f"{mode}_{target}"] = events[-1]
        found = next((e for e in events if e["kind"] == "found"), None)
        if target == 8 and found:
            path = out / "9x9_solution.json"
            save(path, construction(9, mode, found["points"]))
            results["9x9_verification"] = verify(path)
            if results["9x9_verification"]["exit_code"] != 0:
                raise RuntimeError(results["9x9_verification"])
        elif target == 8 or found:
            raise RuntimeError(f"unexpected {mode} regression result for {target} points")
    results["reference_9"]["status"] = "exhausted"
    if results["branch_9"]["status"] != "exhausted" or results["branch_9"]["roots_done"] != 5:
        raise RuntimeError("branch search did not exhaust the 9x9 regression")
    results["passed"] = True
    results["verified_max_size"] = 8
    save(out / "regression_9x9.json", results)
    print(f"9x9 PASS: 8-point construction, 9-point exclusion in "
          f"{results['branch_9']['work']:,} and {results['reference_9']['work']:,} nodes",
          flush=True)


def read_worker(worker, process, queue):
    for line in process.stdout:
        queue.put((worker, line))
    queue.put((worker, None))


def worker_specs(args, out):
    for i in range(args.branches):
        yield f"branch-{i:02}", "branch", [str(i), str(args.branches)]
    for i in range(args.greedy):
        yield f"greedy-{i:02}", "greedy", [str(args.seed + i), str(out / f"greedy-{i:02}.bin.gz")]
    for i in range(args.anneal):
        yield f"anneal-{i:02}", "anneal", [str(args.seed + 10_000 + i), str(i)]


def sprint(executable, args, stop_file):
    out = args.out
    gate = out / "regression_9x9.json"
    if not gate.exists() or json.loads(gate.read_text(encoding="utf-8")).get("passed") is not True:
        raise RuntimeError(f"run: python search.py regression --out {out}")
    if (out / "sprint_18x18.json").exists() or (out / "sprint_18x18.jsonl").exists():
        raise RuntimeError(f"use a fresh sprint output directory: {out}")
    grid, target = 18, 14
    started = perf_counter()
    started_at = datetime.now(timezone.utc).isoformat()
    latest, summaries, processes, best_by_mode = {}, {}, {}, {}
    queue = Queue()
    winner = None
    verified = None
    next_update = 600
    specs = list(worker_specs(args, out))
    settings = {key: getattr(args, key) for key in
                ("seconds", "interval", "branches", "greedy", "anneal", "seed", "limit")}
    with (out / "sprint_18x18.jsonl").open("w", encoding="utf-8") as log:
        try:
            for worker, mode, extra in specs:
                command = [
                    str(executable), mode, str(grid), str(target), str(args.seconds),
                    str(stop_file), str(args.limit), str(args.interval), *extra,
                ]
                process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
                processes[worker] = process
                threading.Thread(target=read_worker, args=(worker, process, queue), daemon=True).start()
            active = set(processes)
            while active:
                worker, line = queue.get()
                process = processes[worker]
                if line is None:
                    active.remove(worker)
                    if process.wait() or worker not in summaries:
                        raise RuntimeError(f"worker {worker} exited without a result")
                    continue
                mode = worker.split("-")[0]
                event = decode(grid, mode, line)
                event.update(worker=worker, mode=mode, wall_seconds=perf_counter() - started)
                latest[worker] = event
                log.write(json.dumps(event, separators=(",", ":")) + "\n")
                log.flush()
                if event["kind"] in {"best", "found"}:
                    if event["best"] > best_by_mode.get(mode, {}).get("best", 0):
                        best_by_mode[mode] = event
                        print(f"{event['wall_seconds']:.2f}s {mode} best={event['best']}",
                              flush=True)
                    if event["kind"] == "found" and winner is None:
                        stop_file.touch()
                        winner = event
                        solution = out / "18x18_solution.json"
                        save(solution, construction(grid, worker, event["points"]))
                        verified = verify(solution)
                        (out / "verify_18x18.log").write_text(verified["output"], encoding="utf-8")
                        if verified["exit_code"] != 0:
                            raise RuntimeError(verified["output"])
                        print(verified["output"], end="", flush=True)
                if event["kind"] == "done":
                    summaries[worker] = event
                if event["kind"] in {"progress", "done"}:
                    work = Counter()
                    for sample in latest.values():
                        work[sample["mode"]] += sample["work"]
                    if event["wall_seconds"] >= next_update:
                        print(f"{event['wall_seconds']:.1f}s totals {dict(work)}", flush=True)
                        next_update += 600
        finally:
            stop_file.touch()
            for process in processes.values():
                if process.poll() is None:
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    if winner is None:
        best = max(best_by_mode.values(), key=lambda event: event["best"])
        path = out / "18x18_best.json"
        save(path, construction(grid, best["worker"], best["points"]))
        verified = verify(path)
        (out / "verify_18x18.log").write_text(verified["output"], encoding="utf-8")
        if verified["exit_code"] != 0:
            raise RuntimeError(verified["output"])
    totals = Counter()
    for result in summaries.values():
        totals[result["mode"]] += result["work"]
    save(out / "sprint_18x18.json", {
        "grid_size": grid, "target": target, "target_pairs": target * (target - 1) // 2,
        "distance_count": len({x * x + y * y for x in range(grid) for y in range(grid) if x or y}),
        "started_at_utc": started_at, "wall_seconds": perf_counter() - started,
        "settings": settings, "work_totals": dict(totals), "best_by_mode": best_by_mode,
        "winner": winner, "verification": verified, "workers": summaries,
    })
    print(f"Finished: {dict(totals)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("regression", "sprint"))
    parser.add_argument("--out", type=Path, default=HERE / "out")
    parser.add_argument("--seconds", type=float, default=1800)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--branches", type=int, default=9)
    parser.add_argument("--greedy", type=int, default=4)
    parser.add_argument("--anneal", type=int, default=16)
    parser.add_argument("--seed", type=int, default=18001)
    parser.add_argument("--limit", type=int, default=0, help="optional per-worker count cap")
    args = parser.parse_args()
    if not 1 <= args.branches <= 9 or args.greedy < 1 or args.anneal < 0:
        parser.error("require 1-9 branches, at least one greedy worker, and nonnegative anneal workers")
    if args.seconds <= 0 or args.interval <= 0 or args.limit < 0:
        parser.error("require positive time values and a nonnegative work cap")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p02-") as directory:
        directory = Path(directory)
        executable = build(directory)
        if args.mode == "regression":
            regression(executable, args.out)
        else:
            sprint(executable, args, directory / "stop")


if __name__ == "__main__":
    main()
