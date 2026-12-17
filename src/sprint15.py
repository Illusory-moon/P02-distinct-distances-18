"""Round 02: race anchored branches and seeded repair, audit every improvement."""

import argparse
import json
import os
import subprocess
import tempfile
import threading
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import combinations, product
from math import comb
from pathlib import Path
from queue import Queue
from time import perf_counter

from search import HERE, build, construction, decode, read_worker, save, verify
from verify import pair_distances, read_points


def profile(n, points):
    pts = {tuple(p) for p in points}
    if len(pts) != len(points) or any(not (0 <= x < n and 0 <= y < n) for x, y in pts):
        raise ValueError("invalid point list")
    edges = defaultdict(list)
    for (x, y), (u, v) in combinations(sorted(pts), 2):
        edges[(x-u)**2 + (y-v)**2].append([[x, y], [u, v]])
    counts = Counter({d: len(pairs) for d, pairs in edges.items()})
    # Independent shell histogram, counting one orientation of each displacement.
    shifted = Counter()
    for dx in range(n):
        for dy in range(1-n if dx else 1, n):
            shifted[dx*dx + dy*dy] += sum((x+dx, y+dy) in pts for x, y in pts)
    if counts != shifted:
        raise ValueError("squared-distance multiplicities disagree")
    return dict(pairs=comb(len(points), 2), distinct=len(counts),
                conflicts=sum(comb(m, 2) for m in counts.values()),
                repeats=[dict(squared_distance=d, multiplicity=m, edges=edges[d])
                         for d, m in sorted(counts.items()) if m > 1])


def save_candidate(out, n, event):
    path = out / f"candidate_{n}x{n}_15.json"
    pts = event["points"]
    removable = [p for i, p in enumerate(pts) if len(pair_distances(pts[:i] + pts[i+1:])) == 91]
    save(path, dict(grid_size=n, max_size=len(pts), label="HEURISTIC", source=event["worker"],
                    deletions_yielding_legal14=removable,
                    **{k:event[k] for k in ("points","pairs","distinct","conflicts","repeats")}))
    return path


def publish_15(out, n, source, points):
    if len(points) != 15 or profile(n, points)["conflicts"]:
        raise ValueError("invalid 15-point witness")
    path = out / f"{n}x{n}_15.json"
    with tempfile.TemporaryDirectory(dir=out, prefix="verify15-") as directory:
        staged = Path(directory) / path.name
        save(staged, construction(n, source, points))
        checked = verify(staged)
        if checked["exit_code"]:
            raise ValueError(checked)
        # A concurrent worker may already have published a checked witness.
        try:
            os.link(staged, path)
        except FileExistsError:
            existing_grid, existing_points = read_points(path)
            checked = verify(path)
            if existing_grid != n or len(existing_points) != 15 or checked["exit_code"]:
                raise ValueError(f"invalid existing witness at {path}")
        proof = Path(directory) / "verification.log"
        proof.write_text(checked["output"], encoding="utf-8")
        proof.replace(out / f"verify_{n}x{n}_15.log")
    return checked


def run(exe, scratch, args):
    n, out = args.grid, args.out
    _, points = read_points(HERE / "out" / "18x18_solution.json")
    if len(points) != 14 or profile(n, points)["conflicts"]:
        raise ValueError("invalid round-01 seed")
    encoded = ",".join(str(x*n+y) for x, y in points)
    specs = [(f"branch-{i:02}", [i, args.branches]) for i in range(args.branches)]
    specs += [(f"repair-{i:02}", [args.seed+i, i, encoded]) for i in range(args.repair)]
    specs += [(f"neighborhood-{i:02}", [args.seed+1000+i, encoded]) for i in range(args.neighborhood)]
    tabu_center = encoded
    if args.center_event:
        worker, w = args.center_event.split(":")
        with (HERE/"out"/f"sprint15_{n}x{n}.jsonl").open(encoding="utf-8") as source:
            e = next(e for line in source if (e:=json.loads(line)).get("worker")==worker
                     and e["kind"]=="candidate" and e["work"]==int(w))
        if len(e["points"]) != 15 or profile(n,e["points"])["conflicts"] != e["conflicts"]:
            raise ValueError("invalid tabu center")
        tabu_center = ",".join(str(x*n+y) for x,y in e["points"])
    specs += [(f"tabu-{i:02}", [args.seed+i, i, tabu_center]) for i in range(args.tabu)]
    stem = f"sprint15_{n}x{n}"
    stop = scratch / "stop"
    q, jobs, done, work = Queue(), {}, {}, Counter()
    best, legal = None, 14
    started = perf_counter()
    utc = datetime.now(timezone.utc).isoformat()
    def totals():
        return {mode: sum(w for name, w in work.items() if name.startswith(mode+"-"))
                for mode in ("branch", "repair", "neighborhood", "tabu")
                if any(name.startswith(mode+"-") for name, _ in specs)}
    with (out / (stem+".jsonl")).open("x", encoding="utf-8") as log:
        def emit(kind, **fields):
            e = dict(kind=kind, wall_seconds=perf_counter()-started, **fields)
            log.write(json.dumps(e, separators=(",", ":"))+"\n")
            log.flush()
            return e
        emit("start", grid_size=n, target=15, seed_points=points, started_at_utc=utc,
             distance_count=len({x*x+y*y for x,y in product(range(n),repeat=2)})-1,
             time_cap_seconds=args.seconds, seed=args.seed, workers=dict(specs))
        next_report = 600
        winner = None
        try:
            for name, extra in specs:
                mode = name.split("-")[0]
                cmd = [exe, mode, n, 15, args.seconds, stop, 0, args.interval, *extra]
                p = subprocess.Popen(list(map(str, cmd)), stdout=subprocess.PIPE, text=True)
                jobs[name] = p
                threading.Thread(target=read_worker, args=(name,p,q), daemon=True).start()
            while len(done) < len(jobs):
                name, line = q.get()
                if line is None:
                    if jobs[name].wait() or name not in done:
                        raise RuntimeError(f"{name} exited without a done event")
                    continue
                mode = name.split("-")[0]
                if line.startswith("candidate\t"):
                    kind, sec, w, _, details = line.strip().split("\t")
                    score, ids = details.split(";")
                    pts = [divmod(int(i), n) for i in ids.split(",")]
                    hist = profile(n, pts)
                    if len(pts) != 15 or hist["conflicts"] != int(score):
                        raise ValueError(f"{name} invalid candidate score")
                    event = dict(kind=kind, seconds=float(sec), work=int(w),
                                 points=sorted(pts), **hist)
                elif mode in ("neighborhood", "tabu") and not line.startswith("found\t"):
                    kind, sec, w, size, details = line.strip().split("\t")
                    minimum, cycles, extra = map(int, details.split(";"))
                    event = dict(kind=kind, seconds=float(sec), work=int(w), best=int(size),
                                 minimum_duplicate_pairs=minimum, cycles=cycles)
                    event["insertion_scans" if mode == "neighborhood" else "site_trials"] = extra
                else:
                    event = decode(n, "anneal" if mode == "repair" else mode, line)
                    if event["kind"] in {"best", "found"}:
                        pts = event["points"]
                        if len(pts) != event["best"] or profile(n, pts)["conflicts"]:
                            raise ValueError(f"{name} invalid legal set")
                        legal = max(legal, len(pts))
                work[name] = event["work"]
                entry = emit(worker=name, **event)
                if event["kind"] == "candidate" and (best is None or entry["conflicts"] < best["conflicts"]):
                    best = entry
                    if best["conflicts"]:
                        save_candidate(out, n, best)
                    print(f"{n}x{n} {entry['wall_seconds']:.2f}s conflicts={best['conflicts']}", flush=True)
                if event["kind"] == "found" and winner is None:
                    check = publish_15(out, n, name, event["points"])
                    winner = emit("verified", path=f"{n}x{n}_15.json", **check)
                    print(check["output"], flush=True)
                    stop.touch()
                if event["kind"] == "done":
                    done[name] = entry
                if entry["wall_seconds"] >= next_report:
                    tick = emit("checkpoint", best_legal=legal, minimum_conflicts=0 if winner else best["conflicts"],
                                work=totals())
                    print(tick, flush=True)
                    next_report += 600
            for name, p in jobs.items():
                if p.wait():
                    raise RuntimeError(f"{name} failed")
        finally:
            stop.touch()
            for p in jobs.values():
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        summary = emit("finish", best_legal=legal, winner=winner, minimum_conflicts=0 if winner else best["conflicts"],
                       best_scored_candidate=best, work=totals(),
                       roots_exhausted=sum(e.get("roots_done",0) for e in done.values()))
        save(out / (stem+".json"), summary)
        print(f"{n}x{n} end, legal={legal}, min={summary['minimum_conflicts']}, work={totals()}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--grid", type=int, choices=[18, 19], required=True)
    p.add_argument("--seconds", type=float, default=5400)
    p.add_argument("--interval", type=float, default=10)
    p.add_argument("--branches", type=int, default=5)
    p.add_argument("--repair", type=int, default=4)
    p.add_argument("--neighborhood", type=int, default=3)
    p.add_argument("--tabu", type=int, default=0)
    p.add_argument("--center-event", help="tabu seed from the main grid log, WORKER:WORK")
    p.add_argument("--seed", type=int, default=21500)
    p.add_argument("--out", type=Path, default=HERE / "out")
    a = p.parse_args()
    if not (0 < a.seconds <= 5400 and a.interval > 0 and
            0 <= a.branches <= (a.grid+1)//2 and min(a.repair,a.neighborhood,a.tabu) >= 0
            and a.repair+a.neighborhood+a.tabu >= 1):
        p.error("invalid time budget or worker counts")
    a.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="p02-r2-") as tmp:
        scratch = Path(tmp)
        run(build(scratch), scratch, a)


if __name__ == "__main__":
    main()
