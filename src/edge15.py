"""Extend all legal cores of a given size on two opposite grid edges."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from math import comb
from pathlib import Path
import random
import subprocess
import tempfile

from search import HERE, build, decode, save
from sprint15 import publish_15


def patterns(n, size):
    for ys in combinations(range(n), size):
        diff = {b-a for a,b in combinations(ys,2)}
        if len(diff) == comb(size,2):
            yield ys, diff


def cores(n, occupancy):
    h = n-1
    for a in range((occupancy+1)//2,occupancy+1):
        b = occupancy-a
        if comb(a,2) > h:
            continue
        right = list(patterns(n,b))
        for lhs, ldiff in patterns(n,a):
            refl = tuple(h-y for y in reversed(lhs))
            if refl < lhs:
                continue
            for rhs, rdiff in right:
                if ldiff & rdiff:
                    continue
                rs = tuple(h-y for y in reversed(rhs))
                if lhs == refl and rs < rhs:
                    continue
                if a == b and min((rhs,lhs),(rs,refl)) < (lhs,rhs):
                    continue
                offsets = {abs(x-y) for x in lhs for y in rhs}
                if len(offsets) != a*b:
                    continue
                # Cross-edge distances are at least h^2; same-edge ones at most h^2.
                if 0 in offsets and (h in ldiff or h in rdiff):
                    continue
                yield a, (*lhs, *(h*n+y for y in rhs))


def reference_cores(n, occupancy):
    # Grow sorted IDs taken from the boundary using actual squared distances.
    # Canonicalize complete legal cores under left-right and top-bottom flips.
    h = n-1
    boundary = [*range(n), *(h*n+y for y in range(n))]
    d = [[(p//n-q//n)**2+(p%n-q%n)**2 for q in boundary] for p in boundary]
    reps = set()
    def visit(indices, used, first):
        if len(indices) == occupancy:
            pts = [boundary[j] for j in indices]
            left = tuple(p%n for p in pts if p<n)
            right = tuple(p%n for p in pts if p>=n)
            images = [(left,right),(right,left)]
            images += [(tuple(h-y for y in reversed(u)),tuple(h-y for y in reversed(v))) for u,v in images]
            u,v = min((pair for pair in images if len(pair[0])>=len(pair[1])))
            reps.add((len(u),(*u,*(h*n+y for y in v))))
            return
        for i in range(first,len(boundary)-(occupancy-len(indices))+1):
            ds = {d[i][j] for j in indices}
            if len(ds) == len(indices) and ds.isdisjoint(used):
                visit((*indices,i),used|ds,i+1)
    visit((),set(),0)
    return sorted(reps)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--grid",type=int,choices=[18,19],required=True)
    p.add_argument("--occupancy",type=int,choices=[6,7,8],required=True)
    p.add_argument("--parts",type=int,default=2)
    p.add_argument("--seconds",type=float,default=1800)
    p.add_argument("--reference",action="store_true")
    p.add_argument("--interior",action="store_true",help="require exactly this occupancy on the two edges")
    p.add_argument("--pilot-count",type=int,default=0,help="sample this many boundary cores for timing")
    p.add_argument("--out",type=Path,default=HERE/"out")
    a = p.parse_args()
    if a.parts < 1 or a.seconds <= 0:
        p.error("positive shard count and time required")
    n = a.grid
    batches = list(cores(n,a.occupancy))
    if a.reference:
        independent = reference_cores(n,a.occupancy)
        if sorted(batches) != independent:
            raise ValueError("boundary generators disagree")
        batches = independent
    splits = Counter(x for x,_ in batches)
    all_cores = len(batches)
    if a.pilot_count:
        batches = random.Random(21506).sample(batches,a.pilot_count)
    mode = "reference-cores" if a.reference else "cores"
    stem = f"edge15_{n}_{a.occupancy}_{mode}"
    if a.interior:
        stem += "_exact"
    if a.pilot_count:
        stem += f"_pilot{a.pilot_count}"
    a.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p02-edge-") as tmp:
        root = Path(tmp)
        stop = root/"stop"
        exe = build(root)
        def part(i):
            block = batches[i::a.parts]
            path = root/f"cores-{i}.txt"
            path.write_text("".join(",".join(map(str,pts))+"\n" for _,pts in block),encoding="ascii")
            cmd = [exe,mode,n,15,a.seconds,stop,0,60,path]
            if a.interior:
                cmd.append("interior")
            with subprocess.Popen(list(map(str,cmd)),stdout=subprocess.PIPE,text=True) as proc:
                end = None
                for line in proc.stdout:
                    if line.startswith("found\t"):
                        found = decode(n,"branch",line)
                        if found["best"] != 15:
                            raise ValueError(found)
                        checked = publish_15(a.out,n,stem,found["points"])
                        stop.touch()
                        print(checked["output"],flush=True)
                    if line.startswith("done\t"):
                        e = decode(n,"branch",line)
                        end = dict(nodes=e["work"],cores_done=e["roots_done"],status=e["status"],
                                   seconds=e["seconds"])
                    if line.startswith("cores\t"):
                        _,sec,w,completed,status = line.split()
                        end = dict(nodes=int(w),cores_done=int(completed),status=status,seconds=float(sec))
                if proc.wait() or end is None:
                    raise RuntimeError("incomplete boundary search")
            if end["status"] == "exhausted" and end["cores_done"] != len(block):
                raise ValueError("coverage mismatch")
            return dict(part=i,cores=len(block),**end)
        with ThreadPoolExecutor(max_workers=a.parts) as pool:
            ends = list(pool.map(part,range(a.parts)))
    result = dict(grid_size=n,target=15,occupancy=a.occupancy,mode=mode,per_worker_cap=a.seconds,
                  exact_occupancy=a.interior,
                  cores_by_larger_side=dict(splits),total_cores=all_cores,selected_cores=len(batches),workers=ends,
                  exhausted=all_cores==len(batches) and all(e["status"]=="exhausted" for e in ends),
                  nodes=sum(e["nodes"] for e in ends))
    save(a.out/(stem+".json"),result)
    print(f"{stem} cores={len(batches)} nodes={result['nodes']} exhausted={result['exhausted']}",flush=True)


if __name__ == "__main__":
    main()
