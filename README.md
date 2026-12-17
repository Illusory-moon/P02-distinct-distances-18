# P02 · Distinct-distance subsets of the 18 × 18 grid

**Result: $a(18) = 14$.**

The largest subset of the $18\times18$ lattice $\{0,\dots,17\}^2$ whose pairwise
squared distances are all distinct has size **14** (91 distinct squared distances).

This is the next term of OEIS [A271490](https://oeis.org/A271490):

> Size of largest subset of points of $n \times n$ grid such that no two points are at the same distance.

The last published term was $a(17)=13$ (2026-07 revision).

## Statement

For $n\ge1$, let $a(n)$ be the maximum $|S|$ over $S\subseteq\{0,\dots,n-1\}^2$ such that
$\|p-q\|^2\neq \|p'-q'\|^2$ for all unordered pairs $\{p,q\}\neq\{p',q'\}\subset S$.
Determine $a(18)$ (see [problem.md](problem.md), [OEIS A271490](https://oeis.org/A271490)).

## Figure

![14-point witness](figures/a18_14points.png)

![Distribution of the 91 squared distances](figures/a18_distances_hist.png)

## Result and evidence

- **Lower bound $a(18)\ge14$**: the 14-point witness
  ```
  (0,4) (0,11) (1,0) (2,1) (6,8) (6,13) (10,3) (12,14)
  (14,1) (15,17) (17,2) (17,8) (17,16) (17,17)
  ```
  has 91 distinct squared distances ([data/18x18_solution.json](data/18x18_solution.json));
  `verify.py --cross-check` passes.

- **Upper bound $a(18)\le14$**: exhaustive search shows that no 15-point set exists.
  - Nodes visited: **2,996,439,457,703**
  - Shards: **407,698** — `exhausted` 394,747, `pruned` 10,070, `empty` 2,881;
    **0 solutions, 0 capped/partial**
  - All 9 symmetry-reduced roots closed; coverage audit:
    `COVERAGE OK: violations=0 holes=0 open=0` (exit code 0; [data/final_check.json](data/final_check.json))
  - Ledger: [data/ledger.jsonl.gz](data/ledger.jsonl.gz) (407,837 lines; sha256 below)
  - Runtime: 2026-12-08 10:14 → 2026-12-18 00:15, 6 workers on one laptop

Together: **$a(18)=14$**.

### Search outline

- Symmetry: translate so the leftmost column meets $x=0$; among its points take the
  lowest one as anchor $(0,r)$ with $r\le 8$; that gives 9 roots.
- Point-order DFS with bitset distance sets; candidates ordered by distance rarity;
  a **sound mask prune** (if fewer than the still-needed number of compatible
  candidates survive, prune).
- Shards are single rank-2 slices `(root, rank1, rank2)`. A separate scheduler keeps an
  append+fsync ledger and proves coverage: out-of-range probes (`empty`, identified by
  `mask_prunes==0`) close each rank-1 branch; `pruned` slices are *not* treated as
  out-of-range (this distinction matters — see [METHOD2.md](METHOD2.md) and
  [src/runner/README.md](src/runner/README.md)).
- Engine regression: $9\times9$ sharded run reproduces the known maximum 8 and excludes 9;
  $10\times10$ excludes 10; masked search was checked against the unmasked engine.

### Caveats (honest scope)

This is a **computational** proof, not a formally verified (Lean) one.
Coverage is established by the runner's independent re-derivation from each shard's
`depth_nodes` signature plus the 9×9/10×10 regressions; a second independent
implementation of the engine was not run over the full 18×18 tree.
If you find a flaw, please open an issue.

## Repository layout

```
problem.md, REPORT.md        problem statement; full round-by-round report
METHOD.md, METHOD2.md        pruning methods; wall-clock calibration
docs/                        verification reviews, OEIS submission draft
src/                         engine (C++/C#), verifier, benchmark and runner scripts
scripts/plot_a18.py          visualization of the 14-point witness (needs Pillow)
figures/                     rendered figures
src/runner/                  resumable sharded scheduler + tkinter GUI (启动.bat)
data/                        14-point witness, candidates, benchmarks, final check,
                             compressed ledger (ledger.jsonl.gz)
```

## Reproduce

Requires Python 3.12 and MSVC (Visual Studio Build Tools, C++20, AVX2) for the engine.

```bat
python src\runner\build_worker.py          :: -> src\runner\build\worker.exe
python src\verify.py data\18x18_solution.json --cross-check
python src\runner\runner.py --run          :: resumable search (creates src\runner\state)
python src\runner\runner.py --snapshot
python src\runner\runner.py --check        :: coverage audit -> expects COVERAGE OK
```

Double-click `src\runner\启动.bat` for the GUI (断点续跑 / 停止并保存断点).

## Checksums

| file | sha256 |
|---|---|
| `data/ledger.jsonl.gz` | `7a6bf25e5378099e033fb9cf70867671de9db8b637481205b0b46fe5b5185c17` |
| `data/18x18_solution.json` | `70d083f39a376c6d2b7988546b5787d149714621faa0968367ce6c91889d0fcd` |
| `data/final_check.json` | (see file) |

## License

Code: MIT. Data (witness, ledger, benchmark outputs): CC0-1.0.
