"""Distance-bucket SAT calibration, split by the unique longest edge."""

import gzip
import argparse
import json
from collections import defaultdict
from itertools import combinations
from math import comb
from pathlib import Path
from time import perf_counter

import pysat
from pysat.card import CardEnc, EncType
from pysat.formula import CNF, IDPool
from pysat.solvers import Glucose4, Minisat22


def squared(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def diameters(n, k):
    offsets = [(x, y) for x in range(n) for y in range(x + 1) if x]
    squares = sorted({x*x + y*y for x, y in offsets})
    if len(squares) < comb(k, 2):
        return []
    minimum = squares[comb(k, 2) - 1]
    return [(x, y) for x, y in offsets if x*x + y*y >= minimum]


def formula(n, k, end):
    # Translate one diameter endpoint to the origin and use D4 on its vector.
    # The other selected points can have negative coordinates in this frame.
    start = (0, 0)
    longest = squared(start, end)
    points = []
    for x in range(end[0] - n + 1, n):
        for y in range(end[1] - n + 1, n):
            p = (x, y)
            a, b = squared(p, start), squared(p, end)
            if 0 < a < longest and 0 < b < longest and a != b:
                points.append(p)
    pool = IDPool(start_from=len(points) + 1)
    f = CNF()
    vertices = list(range(1, len(points) + 1))
    if len(vertices) < k-2:
        f.append([])
        return f, points
    f.extend(CardEnc.atleast(vertices, k-2, vpool=pool, encoding=EncType.seqcounter))
    buckets = defaultdict(list)
    for i, p in zip(vertices, points):
        for anchor in (start, end):
            buckets[squared(p, anchor)].append(i)
    for (i, p), (j, q) in combinations(zip(vertices, points), 2):
        d = squared(p, q)
        if (d >= longest or max(abs(p[0]-q[0]), abs(p[1]-q[1])) >= n
                or len({squared(p, start), squared(p, end),
                        squared(q, start), squared(q, end), d}) != 5):
            f.append([-i, -j])
            continue
        edge = pool.id()
        f.append([-i, -j, edge])
        f.append([-edge, i])
        f.append([-edge, j])
        buckets[d].append(edge)
    occupied = []
    for _, lits in sorted(buckets.items(), reverse=True):
        if len(lits) >= 2:
            f.extend(CardEnc.atmost(lits, 1, vpool=pool, encoding=EncType.seqcounter))
        use = pool.id()
        f.append([-use, *lits])
        occupied.append(use)
    if len(occupied) < comb(k, 2)-1:
        f.append([])
    else:
        f.extend(CardEnc.atleast(occupied, comb(k, 2)-1, vpool=pool, encoding=EncType.seqcounter))
    return f, points


def check_rup(f, lines):
    # The published proof contains additions only. The checker performs no
    # search: negating every derived clause must lead to a propagation conflict.
    additions = 0
    empty = False
    with Minisat22(bootstrap_with=f.clauses) as checker:
        for line in lines:
            tokens = line.split()
            if not tokens or tokens[-1] != "0" or tokens[0] == "d" or empty:
                raise ValueError("malformed addition-only proof")
            clause = list(map(int, tokens[:-1]))
            if any(not 1 <= abs(v) <= f.nv for v in clause):
                raise ValueError("literal outside the input formula")
            consistent, _ = checker.propagate(assumptions=[-v for v in clause])
            # PySAT propagate may return True for an already inconsistent DB.
            if consistent and checker.get_status() is not False:
                raise ValueError(f"non-RUP addition {additions + 1}")
            checker.add_clause(clause)
            additions += 1
            empty |= not clause
    if not empty:
        raise ValueError("missing final empty clause")
    return additions


def run_sat(n, k, out, certify=False):
    folder = out / f"sat_{n}_{k}"
    folder.mkdir(exist_ok=True, parents=True)
    wall = perf_counter()
    rows = []
    witness = None
    for end in diameters(n, k):
        begin = perf_counter()
        f, points = formula(n, k, end)
        with Glucose4(bootstrap_with=f.clauses, with_proof=certify) as solver:
            ready = perf_counter()
            sat = solver.solve()
            finished = perf_counter()
            stats = solver.accum_stats()
            row = dict(diameter=end, variables=f.nv, clauses=len(f.clauses),
                       build_seconds=ready-begin, solve_seconds=finished-ready,
                       conflicts=stats["conflicts"], decisions=stats["decisions"],
                       status="SAT" if sat else "UNSAT")
            if certify:
                proof = solver.get_proof()
                additions = [line for line in proof if not line.startswith("d ")]
                row.update(derived_nonempty_clauses=sum(line.strip() != "0" for line in additions),
                           solver_proof_deletions=len(proof)-len(additions))
            if sat:
                model = set(solver.get_model())
                chosen = [(0, 0), end] + [p for i, p in enumerate(points, 1) if i in model][:k-2]
                dx, dy = map(min, zip(*chosen))
                witness = [[x-dx, y-dy] for x, y in chosen]
                rows.append(row)
                break
            if certify:
                check_rup(f, additions)
                path = folder / f"{end[0]}_{end[1]}.drat.gz"
                with gzip.open(path, "wt", compresslevel=1, encoding="ascii") as stream:
                    stream.write("\n".join(additions) + "\n")
                row.update(proof=path.relative_to(out).as_posix(), rup_verified=True)
            rows.append(row)
    return dict(grid_size=n, target=k, solver="PySAT Glucose4", pysat_version=pysat.__version__,
                status="SAT" if witness else "UNSAT", points=witness, cases=rows,
                computation_wall_seconds=perf_counter()-wall,
                solve_seconds=sum(r["solve_seconds"] for r in rows),
                conflicts=sum(r["conflicts"] for r in rows),
                derived_nonempty_clauses=(sum(r["derived_nonempty_clauses"] for r in rows)
                                          if certify else None),
                nodes=None, nodes_per_second=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["solve", "certify", "replay"])
    parser.add_argument("grid", type=int, choices=[9, 10])
    parser.add_argument("target", type=int)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    n, k = args.grid, args.target
    if not 3 <= k <= n:
        parser.error("target must be between 3 and the grid size")
    if args.action == "replay":
        # Regenerate all required formulas independently of the manifest.
        for end in diameters(n, k):
            path = args.out / f"sat_{n}_{k}" / f"{end[0]}_{end[1]}.drat.gz"
            with gzip.open(path, "rt", encoding="ascii") as stream:
                check_rup(formula(n, k, end)[0], stream)
        print(f"PASS {n}x{n} target={k} all diameter cases")
    else:
        print(json.dumps(run_sat(n, k, args.out, args.action == "certify")))
