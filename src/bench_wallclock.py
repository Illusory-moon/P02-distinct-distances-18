"""Reproduce the round-04 end-to-end timings, certificates and bounded pilots."""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean, median, stdev
from time import perf_counter

from method_bench import HERE, compile_engine, parse_branch


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def compile_cpp(directory):
    # vswhere also finds Community/Professional installations outside PATH.
    vswhere = (Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio"
               / "Installer" / "vswhere.exe")
    install = subprocess.check_output([
        str(vswhere), "-latest", "-products", "*", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property",
        "installationPath"], text=True).strip()
    vcvars = Path(install) / "VC/Auxiliary/Build/vcvars64.bat"
    build = directory / "build.cmd"
    build.write_text(f'@call "{vcvars}" >nul\n@if errorlevel 1 exit /b 1\n'
                     f'@cl /nologo /O2 /EHsc /std:c++20 /arch:AVX2 '
                     f'"{HERE / "search_engine.cpp"}" /Fe:worker.exe\n')
    subprocess.run(["cmd", "/d", "/c", "build.cmd"], cwd=directory, check=True)
    return directory / "worker.exe"


def timed(args):
    start = perf_counter()
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True, check=True)
    return result.stdout, perf_counter() - start


def cpp_run(exe, mode, n, k, cap=0, prefix=(-1, -1, -1)):
    output, wall = timed([exe, mode, n, k, cap, *prefix])
    row = json.loads(output)
    row.update(wall_seconds=wall, nodes_per_second=row["nodes"]/wall)
    return row


def cs_run(exe, n, k):
    output, wall = timed([exe, "branch", n, k, 0, "-", 0, 600, 0, 1])
    events = [parse_branch(line, "branch", n) for line in output.splitlines()]
    done = events[-1]
    points = next((e["points"] for e in events if e["kind"] == "found"), [])
    return dict(status=done["status"], nodes=done["work"], depth_nodes=done["depth_nodes"],
                roots_done=done["roots_done"], engine_seconds=done["seconds"],
                point_ids=[x*n+y for x, y in points], wall_seconds=wall,
                nodes_per_second=done["work"]/wall)


def witness(out, n, k, mode, points):
    if len(points) != k:
        raise ValueError(f"{mode} has the wrong number of points")
    path = out / f"bench_{mode}_{n}_{k}_solution.json"
    save(path, dict(grid_size=n, max_size=k, source=f"round-04 {mode}", points=points))
    log, _ = timed([sys.executable, "-B", HERE/"verify.py", path, "--cross-check"])
    return dict(solution=path.name, verification=log.strip())


def small(cpp, cs, out, repeats):
    for n, k in [(9, 8), (9, 9), (10, 10)]:
        modes = ["cs_branch", "branch", "mask"]
        rows = {m: [] for m in modes}
        # Alternate A/B order and rotate the position of the C# control.
        for rep in range(repeats):
            order = modes if rep % 2 == 0 else modes[::-1]
            offset = (rep//2) % 3
            for mode in order[offset:]+order[:offset]:
                row = cs_run(cs, n, k) if mode == "cs_branch" else cpp_run(cpp, mode, n, k)
                expected = "found" if k == 8 else "exhausted"
                if (row["status"] != expected or sum(row["depth_nodes"]) != row["nodes"]
                        or (k != 8 and row["roots_done"] != (n+1)//2)):
                    raise ValueError((mode, n, k, row))
                rows[mode].append(row)
        result = {}
        for mode, runs in rows.items():
            first = runs[0]
            if any(r["depth_nodes"] != first["depth_nodes"] or
                   r["point_ids"] != first["point_ids"] for r in runs):
                raise ValueError("nondeterministic traversal")
            wall = median(r["wall_seconds"] for r in runs)
            summary = dict(wall_seconds=wall, nodes=first["nodes"],
                           nodes_per_second=first["nodes"]/wall, runs=runs)
            if k == 8:
                summary.update(witness(out, n, k, mode, [divmod(p, n) for p in first["point_ids"]]))
            result[mode] = summary
        if (rows["branch"][0]["depth_nodes"] != rows["cs_branch"][0]["depth_nodes"]
                or ((n,k) == (9,9) and result["branch"]["nodes"] != 663153)):
            raise ValueError("the baseline traversal changed")
        save(out / f"bench_grid_{n}_{k}.json", dict(grid_size=n, target=k, modes=result,
             aggregate="median outer process wall_seconds", repeats=repeats,
             host=platform.platform(), cpu=platform.processor(), python=platform.python_version()))
        print(n, k, {m: round(r["wall_seconds"], 5) for m,r in result.items()}, flush=True)


def sat_suite(out):
    for n, k in [(9, 8), (9, 9), (10, 10)]:
        rows = []
        for action in ["solve", "solve", "solve", "certify"]:
            raw, wall = timed([sys.executable, "-B", HERE/"sat_wallclock.py", action, n, k, out])
            row = json.loads(raw)
            row["wall_seconds"] = wall
            if row["status"] != ("SAT" if k == 8 else "UNSAT"):
                raise ValueError("unexpected SAT result")
            rows.append(row)
        cert = rows.pop()
        if any([(c["diameter"], c["status"]) for c in r["cases"]] !=
               [(c["diameter"], c["status"]) for c in cert["cases"]] for r in rows):
            raise ValueError("decision and certificate runs disagree")
        typical = sorted(rows, key=lambda r: r["wall_seconds"])[1]
        result = dict(grid_size=n, target=k, status=typical["status"], nodes=None,
                      nodes_per_second=None, wall_seconds=typical["wall_seconds"],
                      solve_seconds=typical["solve_seconds"], conflicts=typical["conflicts"],
                      derived_nonempty_clauses=cert["derived_nonempty_clauses"],
                      decision_runs=rows, certificate_run=cert)
        if k == 8:
            if any(r["points"] != cert["points"] for r in rows):
                raise ValueError("different witnesses in calibration runs")
            result.update(witness(out, n, k, "sat", cert["points"]))
        else:
            log, wall = timed([sys.executable, "-B", HERE/"sat_wallclock.py", "replay", n, k, out])
            result["replay"] = dict(output=log.strip(), wall_seconds=wall)
        save(out / f"bench_sat_{n}_{k}.json", result)
        print(n, k, result["status"], result["wall_seconds"], flush=True)


def sample(cs, n, k):
    seed, blocks, sweeps = 40000+n, 48, 250
    raw, wall = timed([cs, "sample-mask", n, k, 0, "-", 0, 0, seed, blocks, sweeps])
    estimates = [float(line.split("\t")[3]) for line in raw.splitlines() if line.startswith("block\t")]
    if len(estimates) != blocks:
        raise ValueError("incomplete sample")
    return dict(mode="mask", grid_size=n, target=k, seed=seed, blocks=blocks,
                sweeps_per_block=sweeps, block_estimates=estimates, estimate=mean(estimates),
                standard_error=stdev(estimates)/blocks**0.5, wall_seconds=wall)


def pilots(cpp, cs, out):
    # Identical disjoint depth-three slices at every concurrency. Some finish
    # before the cap. A common job queue includes launch and tail imbalance.
    jobs = [(r, a, b) for r in range(9) for a,b in
            [(0, 0), (12, 35), (25, 95), (40, 65), (75, 35), (95, 55)]]
    cap = 3000000
    samples = [sample(cs, n, k) for n,k in [(9,9), (10,10), (18,15)]]
    prior = json.loads((HERE/"out/tree_sample_18.json").read_text())
    estimates = {"branch": prior, "mask": samples[-1]}
    results = []
    for workers in [4, 6, 8]:
        for mode in ["branch", "mask"]:
            def work(prefix):
                r = cpp_run(cpp, mode, 18, 15, cap, prefix)
                if r["status"] == "found":
                    r.update(witness(out, 18, 15, mode, [divmod(p, 18) for p in r["point_ids"]]))
                return dict(prefix=prefix, **r)
            start = perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                runs = list(pool.map(work, jobs))
            wall = perf_counter()-start
            nodes = sum(r["nodes"] for r in runs)
            rate = nodes/wall
            estimate = estimates[mode]["estimate"]
            results.append(dict(mode=mode, workers=workers, wall_seconds=wall, nodes=nodes,
                                nodes_per_second=rate, worker_runs=runs,
                                estimated_wall_seconds=estimate/rate,
                                days=estimate/rate/86400,
                                required_rate_7_days=estimate/(7*86400),
                                required_rate_10_days=estimate/(10*86400)))
            print(workers, mode, wall, results[-1]["days"], flush=True)
    save(out/"bench_pilot_18_15.json", dict(label="HEURISTIC", grid_size=18, target=15,
         per_slice_node_cap=cap, samples=samples, baseline_tree_file="out/tree_sample_18.json",
         branch_estimate=prior["estimate"], branch_standard_error=prior["standard_error"],
         batches=results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE/"out")
    parser.add_argument("--suite", choices=["all", "small", "sat", "pilot"], default="all")
    parser.add_argument("--repeats", type=int, default=9)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p02-r4-") as tmp:
        if args.suite != "sat":
            cpp, cs = compile_cpp(Path(tmp)), compile_engine(Path(tmp))
        if args.suite in ("all", "small"):
            small(cpp, cs, out, args.repeats)
        if args.suite in ("all", "pilot"):
            pilots(cpp, cs, out)
        if args.suite in ("all", "sat"):
            sat_suite(out)


if __name__ == "__main__":
    main()
