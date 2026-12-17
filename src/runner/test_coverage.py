"""正确性测试：分片覆盖 == 整跑（无空洞、无重复计数、可续跑）。

判据（见 README「覆盖证明」）：
  对同一 (n,k)，把整棵树跑一遍得到的 depth_nodes[d]，必须等于所有分片 depth_nodes[d]
  之和（d>=3 互斥相加），而 depth 1/2 的入口节点是每个分片各记一次，所以用
  "nodes - depth_nodes[1] - depth_nodes[2]" 做互斥量的对照。

只跑小网格（n=9,k=9）。绝不跑 18x18 全量。
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBLEM = HERE.parent
WORKER = HERE / "build" / "worker.exe"
sys.path.insert(0, str(HERE))

import runner as R  # noqa: E402

FAILURES = []


def check(name, condition, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")
    if not condition:
        FAILURES.append(name)
    return condition


def full_run(n, k):
    """整树一次跑完（cap=0 表示不封顶；n<=10 才允许）。"""
    out = subprocess.run([str(WORKER), "mask", str(n), str(k), "0", "-1", "-1", "-1"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip())


def wait_done(runner, limit=1800):
    deadline = time.time() + limit
    while runner.is_running() and time.time() < deadline:
        time.sleep(0.5)
    return not runner.is_running()


def sharded(n, k, state, workers, cap, estimate):
    r = R.Runner(state, {"n": n, "k": k, "workers": workers, "shard_cap_nodes": cap,
                         "total_nodes_estimate": float(estimate)})
    r.load_config()
    r.start()
    wait_done(r)
    return r


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    n, k = 9, 9
    print(f"=== 整跑基线 n={n} k={k} (mask, cap=0) ===")
    full = full_run(n, k)
    print(f"  status={full['status']} nodes={full['nodes']} depth_nodes={full['depth_nodes']}")
    check("整跑状态为 exhausted", full["status"] == "exhausted")
    check("depth_nodes 之和 == nodes", sum(full["depth_nodes"]) == full["nodes"])

    tmp = Path(tempfile.mkdtemp(prefix="p02-runner-test-"))
    state = tmp / "state"
    print(f"\n=== 分片跑 n={n} k={k}（小 cap 强制 cap→展开→重试）state={state} ===")
    # cap 故意取小：让一部分分片先 capped 再放大重跑，验证 cap 增长路径。
    runner = sharded(n, k, state, workers=4, cap=4000, estimate=full["nodes"])
    snap = runner.snapshot()
    print(f"  status={snap['status']} 节点={snap['nodes_done']} 分片={snap['shards_committed']} "
          f"解={snap['solutions']} 覆盖={snap['coverage']}")

    rows = dict(runner.ledger.rows)
    committed = [e for e in rows.values() if R.classify(e)[0] in R.TERMINAL]
    capped_events = [e for e in rows.values() if R.classify(e)[0] == "capped"]
    empty = [e for e in rows.values() if R.classify(e)[0] == "empty"]
    print(f"  台账：成交 {len(committed)} 片 / 空签名探针 {len(empty)} / capped 尝试 {len(capped_events)}")

    # ---- 1. 互斥量精确相等：无空洞、无重复计数 ----
    shard_core = sum(int(e["nodes"]) - e["depth_nodes"][1] - e["depth_nodes"][2] for e in committed)
    full_core = full["nodes"] - full["depth_nodes"][1] - full["depth_nodes"][2]
    check("Σ(nodes - depth[1] - depth[2]) == 整跑同式", shard_core == full_core,
          f"{shard_core} vs {full_core}")
    for depth in range(3, k + 1):
        got = sum(e["depth_nodes"][depth] for e in committed)
        want = full["depth_nodes"][depth]
        check(f"depth {depth} 节点数逐片相加 == 整跑", got == want, f"{got} vs {want}")
    check("depth_nodes 之和 == nodes（每片）",
          all(sum(e["depth_nodes"]) == int(e["nodes"]) for e in committed))

    # ---- 2. 总体状态 ----
    check("结束状态为 finished", snap["status"] == "finished", snap["status"])
    check("覆盖检查无违规/无空洞/无未完成",
          snap["coverage"]["violations"] == 0 and snap["coverage"]["holes"] == 0
          and snap["coverage"]["open"] == 0, json.dumps(snap["coverage"], ensure_ascii=False))
    report = R.check_coverage(rows, n, k, runner.rank_bound)
    check("check_coverage 报告 COVERAGE OK",
          not report["violations"] and not report["holes"] and not report["open"],
          f"violations={len(report['violations'])} holes={len(report['holes'])} "
          f"open={len(report['open'])}")
    check("k=9 在 9x9 上解个数为 0（与整跑一致）",
          snap["solutions"] == 0, f"解={snap['solutions']}")
    check("百分比用的是台账/估计", abs(snap["percent"] - 100.0 * snap["nodes_done"] / full["nodes"]) < 1e-9)

    # ---- 3. 已完成分片不重跑 ----
    seen_terminal = {}
    with open(state / "ledger.jsonl", encoding="utf-8") as handle:
        for line in handle:
            event = json.loads(line)
            if event.get("kind") == "shard" and event.get("status") in R.TERMINAL:
                key = (event["root"], event["r1"], event["r2"])
                seen_terminal[key] = seen_terminal.get(key, 0) + 1
    check("每个坐标最多一条成交记录（无重复计数）",
          all(v == 1 for v in seen_terminal.values()),
          f"重复坐标 {[k2 for k2, v in seen_terminal.items() if v > 1][:5]}")

    # ---- 4. 再跑一次：应当立即判定"无待跑分支"，不产生新分片 ----
    before = len(rows)
    runner2 = R.Runner(state, {})
    runner2.load_config()
    runner2.start()
    wait_done(runner2)
    snap2 = runner2.snapshot()
    after = len(runner2.ledger.rows)
    check("续跑不新增分片", before == after, f"{before} -> {after}")
    check("续跑判定为已完整", snap2["status"] == "finished", snap2["status"])
    check("续跑后节点数不变", snap2["nodes_done"] == snap["nodes_done"])

    # ---- 5. cap 压力：cap 压到配置下限 1000，迫使分片 capped → 放大重试 → 仍要精确闭合 ----
    n2, k2 = 10, 10
    print(f"\n=== cap 压力 n={n2} k={k2}（cap=200，强制大量分片 capped→放大重试）===")
    full2 = full_run(n2, k2)
    print(f"  整跑 status={full2['status']} nodes={full2['nodes']} depth3={full2['depth_nodes'][3]}")
    core2 = full2["nodes"] - full2["depth_nodes"][1] - full2["depth_nodes"][2]
    stateC = tmp / "state_cap"
    runnerC = sharded(n2, k2, stateC, workers=4, cap=200, estimate=full2["nodes"])
    snapC = runnerC.snapshot()
    rowsC = dict(runnerC.ledger.rows)
    committedC = [e for e in rowsC.values() if R.classify(e)[0] in R.TERMINAL]
    # capped 尝试必须扫原始行：成功的重跑会覆盖"每坐标最后一条"视图
    cappedC, attempts = [], {}
    with open(stateC / "ledger.jsonl", encoding="utf-8") as handle:
        for line in handle:
            event = json.loads(line)
            if event.get("kind") == "shard":
                attempts[event.get("attempt", 1)] = attempts.get(event.get("attempt", 1), 0) + 1
                if event.get("status") == "capped":
                    cappedC.append(event)
    coreC = sum(int(e["nodes"]) - e["depth_nodes"][1] - e["depth_nodes"][2] for e in committedC)
    print(f"  status={snapC['status']} 节点={snapC['nodes_done']} 分片={len(committedC)} "
          f"capped 尝试={len(cappedC)} attempt 分布={dict(sorted(attempts.items()))} "
          f"覆盖={snapC['coverage']}")
    check("确实触发过 capped（cap 增长路径被走到）", len(cappedC) > 0, f"{len(cappedC)} 次")
    check("cap 压力下 Σ核心节点 == 整跑", coreC == core2, f"{coreC} vs {core2}")
    for depth in range(3, k2 + 1):
        check(f"cap 压力下 depth {depth} 之和 == 整跑",
              sum(e["depth_nodes"][depth] for e in committedC) == full2["depth_nodes"][depth])
    check("cap 压力下覆盖仍无违规/无洞/无未完成",
          snapC["coverage"]["violations"] == 0 and snapC["coverage"]["holes"] == 0
          and snapC["coverage"]["open"] == 0, json.dumps(snapC["coverage"], ensure_ascii=False))
    check("cap 压力下解个数仍为 0", snapC["solutions"] == 0)

    # ---- 6. 有解网格：solution 落盘 + verify.py --cross-check ----
    print("\n=== 有解网格 n=9 k=8（验证 solution 落盘 + 验证器）===")
    full8 = full_run(9, 8)
    print(f"  整跑 status={full8['status']} nodes={full8['nodes']}")
    state8 = tmp / "state8"
    runner8 = sharded(9, 8, state8, workers=4, cap=4000, estimate=full8["nodes"])
    snap8 = runner8.snapshot()
    sols = sorted((state8 / "solutions").glob("*.json"))
    verifies = sorted((state8 / "solutions").glob("*.verify.txt"))
    print(f"  status={snap8['status']} 解={snap8['solutions']} 已验证={snap8['solutions_verified']} "
          f"文件={[p.name for p in sols]}")
    check("找到解并落盘", len(sols) >= 1, str([p.name for p in sols]))
    check("verify.py --cross-check 通过", snap8["solutions_verified"] == snap8["solutions"],
          f"{snap8['solutions_verified']}/{snap8['solutions']}")
    if sols:
        out = subprocess.run([sys.executable, "-B", str(PROBLEM / "verify.py"), str(sols[0]),
                              "--cross-check"], capture_output=True, text=True)
        print("  " + out.stdout.strip().replace("\n", "\n  "))
        check("独立重跑验证器 PASS", out.returncode == 0 and "PASS" in out.stdout)
        check("解法 JSON 字段符合 verify.py 契约",
              set(json.loads(sols[0].read_text(encoding="utf-8"))) >= {"grid_size", "max_size", "points"})
    check("解文件数 == 台账里的解记录数",
          len(sols) == len(runner8.ledger.solutions),
          f"{len(sols)} vs {len(runner8.ledger.solutions)}")

    print(f"\n临时目录保留（证据）：{tmp}")
    print(("RESULT: ALL PASS" if not FAILURES else f"RESULT: FAILED {FAILURES}"))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
