"""Empirical probe of the slice semantics before writing the scheduler."""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
W = Path(__file__).resolve().parent / "build" / "worker.exe"


def run(n, k, cap, root, r1, r2):
    t = time.perf_counter()
    p = subprocess.run([str(W), "mask", str(n), str(k), str(cap), str(root), str(r1), str(r2)],
                       capture_output=True, text=True)
    wall = time.perf_counter() - t
    if p.returncode != 0:
        return {"rc": p.returncode, "err": p.stderr.strip(), "wall": wall}
    row = json.loads(p.stdout)
    row["wall"] = round(wall, 4)
    return row


def show(label, row):
    if "rc" in row:
        print(f"{label:34s} rc={row['rc']} err={row['err']!r}")
        return
    print(f"{label:34s} status={row['status']:9s} nodes={row['nodes']:>9d} "
          f"depth={row['depth_nodes']} roots={row['roots_done']} wall={row['wall']}s")


print("== n=9 k=9: full run (cap 0) and single-slice sums ==")
full = run(9, 9, 0, -1, -1, -1)
show("9/9 full root=-1", full)

print("\n== n=18 k=15: empty-signature probes (out-of-range indices) ==")
for r1 in (-1, 0, 150, 300, 320):
    show(f"18/15 cap=1e6 root=0 r1={r1} r2=-1", run(18, 15, 1000000, 0, r1, -1))
for r2 in (0, 200, 300, 320):
    show(f"18/15 cap=1e6 root=0 r1=0 r2={r2}", run(18, 15, 1000000, 0, 0, r2))

print("\n== n=18 k=15: how big is one depth-3 shard? (cap 3e8) ==")
for (r1, r2) in [(0, 0), (0, 1), (40, 65), (95, 55)]:
    show(f"18/15 cap=3e8 root=0 r1={r1} r2={r2}", run(18, 15, 300000000, 0, r1, r2))
