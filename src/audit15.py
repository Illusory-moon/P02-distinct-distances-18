"""Reproduce the round-02 tree-size audit and distance conflict evidence."""

import argparse
import json
import math
import statistics
import subprocess
import tempfile
from pathlib import Path

from analyze import distance_collision_rates, model
from search import HERE, build, decode, save, verify
from sprint15 import profile, publish_15, save_candidate


def shells(out, n, worker, work, radius, seconds, reference, logpath):
    logpath = logpath or out / f"sprint15_{n}x{n}.jsonl"
    out.mkdir(parents=True,exist_ok=True)
    with logpath.open(encoding="utf-8") as log:
        center = next(e for line in log if (e:=json.loads(line)).get("worker") == worker
                      and e.get("work") == work and e["kind"] == "candidate")
    points = center["points"]
    if len(points) != 15 or profile(n, points)["conflicts"] != center["conflicts"]:
        raise ValueError("invalid center")
    path = out / f"shell_{n}_{worker}_{work}.json"
    if reference:
        primary = json.loads(path.read_text(encoding="utf-8"))
        path = path.with_stem(path.stem+"_reference")
    result = dict(center=points, worker=worker, center_work=work, grid_size=n,
                  center_conflicts=center["conflicts"], radii=[])
    ids = ",".join(str(x*n+y) for x,y in points)
    with tempfile.TemporaryDirectory(prefix="p02-shell-") as tmp:
        exe = build(Path(tmp))
        for r in range(1, radius+1):
            cmd = [exe, "reference-shell" if reference else "shell", n, 15, seconds, "-", 0, 30, r, ids]
            run = subprocess.run(list(map(str,cmd)), capture_output=True, text=True, check=True)
            lines = run.stdout.splitlines()
            label, duration, count, got, detail = lines[-1].split()
            if reference:
                legal, status = detail.split(";")
                prior = primary["radii"][r-1]
                if label != "reference_shell" or prior["status"] != status or prior["legal_cores"] != int(legal):
                    raise ValueError("shell enumerations disagree")
                subsets = prior["cores"]
            else:
                subsets, legal, status = detail.split(";")
            if int(got) != r or (status=="exhausted" and int(subsets)!=math.comb(15,r)):
                raise ValueError("invalid shell completion")
            row = dict(radius=r, nodes=int(count), seconds=float(duration), cores=int(subsets),
                       legal_cores=int(legal), status=status)
            result["radii"].append(row)
            save(path,result)
            print(f"{n}x{n} r={r} nodes={count} time={duration}s {status}", flush=True)
            if status == "found":
                winner = next(decode(n,"branch",l) for l in lines if l.startswith("found\t"))
                publish_15(out,n,"local shell search",winner["points"])
            if status != "exhausted":
                break


def sample(out, n, blocks, samples, seed):
    rows = []
    with tempfile.TemporaryDirectory(prefix="p02-sample-") as tmp:
        exe = build(Path(tmp))
        target = 9 if n == 9 else 15
        cmd = [exe, "sample", n, target, 0, "-", 0, 0, seed, blocks, samples]
        with subprocess.Popen(list(map(str, cmd)), stdout=subprocess.PIPE, text=True) as proc:
            for line in proc.stdout:
                if line.startswith("found\t"):
                    event = decode(n, "branch", line)
                    if n == 9:
                        raise ValueError("unexpected solution on the exact control tree")
                    check = publish_15(out,n,"tree-size sample",event["points"])
                    print(check["output"], flush=True)
                    continue
                label, idx, work, estimate = line.split()
                if label != "block" or int(idx) != len(rows):
                    raise ValueError(line)
                rows.append(dict(block=int(idx), cumulative_calls=int(work), estimated_nodes=float(estimate)))
                if len(rows) == 1 or len(rows) % 10 == 0:
                    print(f"{n}x{n} {len(rows)}/{blocks} blocks, mean {statistics.mean(r['estimated_nodes'] for r in rows):.4g}", flush=True)
            if proc.wait() or len(rows) != blocks:
                raise RuntimeError("tree sampler incomplete")
    values = [r["estimated_nodes"] for r in rows]
    save(out / f"tree_sample_{n}.json", dict(grid_size=n, target=target, seed=seed, blocks=blocks,
         sweeps_per_block=samples, anchors_per_sweep=(n+1)//2, rows=rows,
         estimate=statistics.mean(values), standard_error=statistics.stdev(values)/math.sqrt(blocks),
         first_half=statistics.mean(values[:blocks//2]), second_half=statistics.mean(values[blocks//2:])))


def audit_run(root, n):
    stem = f"sprint15_{n}x{n}"
    events = [json.loads(line) for line in (root / (stem+".jsonl")).read_text().splitlines()]
    final = json.loads((root / (stem+".json")).read_text())
    if final != events[-1] or final["kind"] != "finish":
        raise ValueError(f"{root}/{stem} incomplete")
    done = [e for e in events if e["kind"] == "done"]
    if sorted(e["worker"] for e in done) != sorted(events[0]["workers"]):
        raise ValueError("missing worker")
    for mode, work in final["work"].items():
        if sum(e["work"] for e in done if e["worker"].startswith(mode+"-")) != work:
            raise ValueError("worker total mismatch")
    candidates = [e for e in events if e["kind"] == "candidate"]
    for e in candidates:
        h = profile(n, e["points"])
        if len(e["points"]) != 15 or any(e[key] != value for key, value in h.items()):
            raise ValueError("saved candidate mismatch")
    best = min(candidates, key=lambda e:e["conflicts"])
    if best != final["best_scored_candidate"] or (not final["winner"] and best["conflicts"] != final["minimum_conflicts"]):
        raise ValueError("best score mismatch")
    latest_work = {}
    next_tick = 600
    best_legal = len(events[0]["seed_points"])
    best_conflicts = math.inf
    for event in events:
        kind = event["kind"]
        if "worker" in event:
            latest_work[event["worker"]] = event["work"]
        if kind in ("best", "found"):
            if len(event["points"]) != event["best"] or profile(n, event["points"])["conflicts"]:
                raise ValueError("invalid reported legal prefix")
            best_legal = max(best_legal, event["best"])
        if kind == "candidate":
            best_conflicts = min(best_conflicts, event["conflicts"])
        if kind == "verified":
            best_conflicts = 0
        if kind == "checkpoint":
            totals = {mode: sum(work for name, work in latest_work.items() if name.startswith(mode + "-"))
                      for mode in final["work"]}
            if (event["work"] != totals or event["best_legal"] != best_legal
                    or event["minimum_conflicts"] != best_conflicts
                    or not next_tick <= event["wall_seconds"] < next_tick + 600):
                raise ValueError("ten-minute checkpoint mismatch")
            next_tick += 600
    if final["wall_seconds"] >= next_tick or final["best_legal"] != best_legal:
        raise ValueError("missing ten-minute checkpoint or incorrect final legal size")
    if final["winner"]:
        witness = root / f"{n}x{n}_15.json"
        if len(json.loads(witness.read_text())["points"]) != 15 or verify(witness)["exit_code"]:
            raise ValueError(f"invalid witness {witness}")
    return events, final, done


def audit_restricted_searches(out, grid):
    def read(name):
        return json.loads((out / (name + ".json")).read_text(encoding="utf-8"))

    center = "repair-00_613079848" if grid == 18 else "neighborhood-00_84996482"
    shell_name = f"shell_{grid}_{center}"
    primary = read(shell_name)
    reference = read(shell_name + "_reference")
    if reference["center"] != primary["center"] or len(primary["center"]) != 15:
        raise ValueError(f"{shell_name}: inconsistent centers")
    conflicts = profile(grid, primary["center"])["conflicts"]
    if not conflicts or any(run["center_conflicts"] != conflicts for run in (primary, reference)):
        raise ValueError(f"{shell_name}: incorrect center score")
    legal = []
    for run in (primary, reference):
        radii = run["radii"]
        if [row["radius"] for row in radii] != list(range(1, 9)):
            raise ValueError(f"{shell_name}: missing radius")
        if any(row["status"] != "exhausted" or row["cores"] != math.comb(15, row["radius"])
               for row in radii):
            raise ValueError(f"{shell_name}: incomplete layer")
        legal.append([row["legal_cores"] for row in radii])
    if legal[0] != legal[1]:
        raise ValueError(f"{shell_name}: legal core counts disagree")

    edges = {}
    for size in ([7, 6] if grid == 18 else [7]):
        suffix = "_exact" if size == 6 else ""
        names = [f"edge15_{grid}_{size}_{mode}{suffix}" for mode in ("cores", "reference-cores")]
        results = [read(name) for name in names]
        if results[0]["cores_by_larger_side"] != results[1]["cores_by_larger_side"]:
            raise ValueError(f"{names}: boundary core counts disagree")
        for name, result in zip(names, results):
            shards = result["workers"]
            total = result["total_cores"]
            if (result["grid_size"] != grid or result["target"] != 15 or result["occupancy"] != size
                    or bool(result.get("exact_occupancy")) != (size == 6)
                    or sum(result["cores_by_larger_side"].values()) != total
                    or sum(row["cores"] for row in shards) != total
                    or sum(row["nodes"] for row in shards) != result["nodes"]):
                raise ValueError(f"{name}: coverage totals disagree")
            complete = all(row["status"] == "exhausted" and row["cores_done"] == row["cores"]
                           for row in shards)
            if result["exhausted"] != complete:
                raise ValueError(f"{name}: incorrect exhaustion flag")
            edges[name] = dict(cores=total, completed=sum(row["cores_done"] for row in shards),
                               nodes=result["nodes"], exhausted=complete)
    return dict(shell=shell_name, checked_radii=8, boundary=edges)


def audit(out):
    def load(stem):
        return json.loads((out / stem).read_text(encoding="utf-8"))
    rates = distance_collision_rates(18)
    old = load("analysis_18x18.json")["estimate"]
    new = []
    for row in old["scenarios"]:
        m = row["collision_mean_multiplier"]
        nodes = sum(model(18, 15, m, rates))
        if not math.isclose(nodes, row["estimated_nodes"]):
            raise ValueError("round-01 model mismatch")
        new.append(dict(multiplier=m, estimated_nodes=nodes))
    stats = {}
    for n in (18, 19):
        stem = f"sprint15_{n}x{n}"
        events, final, done = audit_run(out, n)
        branch = [e for e in done if e["worker"].startswith("branch-")]
        if sum(sum(e["depth_nodes"]) for e in branch) != final["work"]["branch"]:
            raise ValueError("node total mismatch")
        seed_check = profile(n, events[0]["seed_points"])
        if seed_check["conflicts"] or seed_check["pairs"] != 91:
            raise ValueError("seed mismatch")
        best = final["best_scored_candidate"]
        provenance = stem+".jsonl"
        supplemental = {}
        witness = out / f"{n}x{n}_15.json"
        for folder in ("pilot15", "pilot15_all", "pilot_tabu15", "tabu15"):
            if not (out/folder/(stem+".jsonl")).exists():
                continue
            _, extra, workers = audit_run(out/folder, n)
            supplemental[folder] = dict(work=extra["work"], minimum_conflicts=extra["minimum_conflicts"],
                                        site_trials=sum(e.get("site_trials",0) for e in workers))
            if extra["best_scored_candidate"]["conflicts"] < best["conflicts"]:
                best = extra["best_scored_candidate"]
                provenance = f"{folder}/{stem}.jsonl"
            if extra["winner"] and not witness.exists():
                found = json.loads((out/folder/witness.name).read_text())
                publish_15(out,n,found["source"],found["points"])
        if witness.exists():
            check = verify(witness)
            if len(json.loads(witness.read_text())["points"]) != 15 or check["exit_code"]:
                raise ValueError(check)
            (out / f"verify_{n}x{n}_15.log").write_text(check["output"], encoding="utf-8")
        else:
            candidate = save_candidate(out, n, best)
            check = verify(candidate)
            if check["exit_code"] != 1 or "repeated squared distance" not in check["output"]:
                raise ValueError(check)
            (out / f"verify_candidate_{n}x{n}_15.log").write_text(check["output"], encoding="utf-8")
        pilot = load(f"pilot15_all/{stem}.json")
        pilot_rate = pilot["work"]["branch"]/pilot["wall_seconds"]
        counts = distance_collision_rates(n)
        if counts["distance_count"] != events[0]["distance_count"]:
            raise ValueError("two distance-universe counts disagree")
        stats[n] = dict(nodes_per_second=final["work"]["branch"]/final["wall_seconds"],
                        best_legal=15 if witness.exists() else 14,
                        best_conflicts=0 if witness.exists() else best["conflicts"],
                        best_candidate_log=provenance, supplemental=supplemental,
                        work=final["work"], wall_seconds=final["wall_seconds"],
                        branch_workers=len(branch), branches_by_depth=list(map(sum,zip(*(e["depth_nodes"] for e in branch)))),
                        roots_exhausted=final["roots_exhausted"], distance_count=counts["distance_count"],
                        pilot_rate=pilot_rate, pilot_extrapolated_nodes=events[0]["time_cap_seconds"]*pilot_rate,
                        checkpoints=[e for e in events if e["kind"] == "checkpoint"],
                        seed_profile=seed_check, insertion_scans=sum(e.get("insertion_scans",0) for e in done),
                        restricted=audit_restricted_searches(out, n))
    samples = {n: load(f"tree_sample_{n}.json") for n in (9,18)}
    for row in new:
        row["days_at_measured_rate"] = row["estimated_nodes"]/stats[18]["nodes_per_second"]/86400
    predicted = samples[18]["estimate"]
    save(out/"cost_audit15.json", dict(label="HEURISTIC", grid_collision_rates=rates,
         model_sensitivity=new, tree_estimate=predicted, standard_error=samples[18]["standard_error"],
         predicted_days=predicted/stats[18]["nodes_per_second"]/86400,
         control_9=dict(actual=load("regression_9x9.json")["branch_9"]["work"],
                        estimate=samples[9]["estimate"], standard_error=samples[9]["standard_error"]),
         sprint=stats))
    print("PASS model replication, worker totals, conflict profiles, verifier outcomes and restricted search records")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=HERE/"out")
    p.add_argument("--sample",type=int,choices=[9,18])
    p.add_argument("--shell",type=int,choices=[18,19])
    p.add_argument("--worker")
    p.add_argument("--work",type=int)
    p.add_argument("--radius",type=int,default=6)
    p.add_argument("--shell-seconds",type=float,default=240)
    p.add_argument("--center-log",type=Path,help="read the shell center from this existing event log")
    p.add_argument("--reference",action="store_true",help="cross-check completed shells in point-ID order")
    p.add_argument("--blocks",type=int,default=40)
    p.add_argument("--sweeps",type=int,default=250)
    p.add_argument("--seed",type=int,default=21509)
    args = p.parse_args()
    if args.shell:
        if not (1 <= args.radius < 15 and args.shell_seconds > 0):
            p.error("invalid shell radius or cap")
        shells(args.out,args.shell,args.worker,args.work,args.radius,args.shell_seconds,args.reference,args.center_log)
    elif args.sample:
        if args.blocks < 2 or args.sweeps < 1:
            p.error("require two or more blocks and at least one sweep")
        args.out.mkdir(exist_ok=True, parents=True)
        sample(args.out,args.sample,args.blocks,args.sweeps,args.seed)
    else:
        audit(args.out)
