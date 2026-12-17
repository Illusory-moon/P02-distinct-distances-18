"""断电 / 停止 恢复测试（对应验收第 3、4、5 项）。

A. 强杀 runner（模拟断电）：台账完好，重启后已完成分片不重跑，最终覆盖仍精确闭合。
B. 无台账启动：从 0 开始（resumed=false），不产生任何"跳过"。
C. 停止按钮：in-flight 分片记 partial（不进总数），重启后续跑并闭合。

判据与 test_coverage 一致：Σ(nodes - depth[1] - depth[2]) 必须等于整跑同式。
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import runner as R  # noqa: E402

FAILURES = []
N, K = 10, 10
FULL = None


def check(name, condition, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")
    if not condition:
        FAILURES.append(name)
    return condition


def full_run():
    out = subprocess.run([str(HERE / "build" / "worker.exe"), "mask", str(N), str(K), "0",
                          "-1", "-1", "-1"], capture_output=True, text=True, check=True,
                         encoding="utf-8", errors="replace")
    return json.loads(out.stdout.strip())


def read_ledger(state):
    rows, starts, events = {}, [], []
    with open(state / "ledger.jsonl", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            event = json.loads(line)
            events.append(event)
            if event.get("kind") == "shard":
                rows[(event["root"], event["r1"], event["r2"])] = event
            elif event.get("kind") == "run_start":
                starts.append(event)
    return rows, starts, events


def identity(rows, label):
    committed = [e for e in rows.values() if R.classify(e)[0] in R.TERMINAL]
    core = sum(int(e["nodes"]) - e["depth_nodes"][1] - e["depth_nodes"][2] for e in committed)
    want = FULL["nodes"] - FULL["depth_nodes"][1] - FULL["depth_nodes"][2]
    check(f"{label}: Σ核心节点 == 整跑", core == want, f"{core} vs {want}")
    d3 = sum(e["depth_nodes"][3] for e in committed)
    check(f"{label}: depth3 之和 == 整跑", d3 == FULL["depth_nodes"][3],
          f"{d3} vs {FULL['depth_nodes'][3]}")
    return committed


def coverage(state, label):
    r = R.Runner(state, {})
    r.load_config()
    r.ledger.refresh()
    report = R.check_coverage(dict(r.ledger.rows), N, K, r.rank_bound)
    check(f"{label}: 覆盖检查 OK",
          not report["violations"] and not report["holes"] and not report["open"],
          f"violations={len(report['violations'])} holes={len(report['holes'])} "
          f"open={len(report['open'])}")
    return report


def cli(state, *extra, timeout=1800):
    return subprocess.run([sys.executable, "-u", str(HERE / "runner.py"), "--run",
                           "--state", str(state), "--n", str(N), "--k", str(K), *extra],
                          capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def main():
    global FULL
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    FULL = full_run()
    print(f"整跑基线 n={N} k={K}: status={FULL['status']} nodes={FULL['nodes']} "
          f"depth3={FULL['depth_nodes'][3]}")
    tmp = Path(tempfile.mkdtemp(prefix="p02-resume-test-"))
    print(f"临时目录：{tmp}\n")
    caps = ["--cap", "200", "--workers", "4", "--estimate", str(FULL["nodes"])]

    # ---------------- A. 强杀 ----------------
    print("=== A. 跑到一半强杀 runner（taskkill /F /T），再重启续跑 ===")
    stateA = tmp / "stateA"
    proc = subprocess.Popen([sys.executable, "-u", str(HERE / "runner.py"), "--run",
                             "--state", str(stateA), "--n", str(N), "--k", str(K), *caps],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    time.sleep(8)
    before_rows, _, _ = read_ledger(stateA)
    before_term = {k for k, e in before_rows.items() if R.classify(e)[0] in R.TERMINAL}
    print(f"  强杀前：台账 {len(before_rows)} 个坐标，其中成交 {len(before_term)} 个")
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    proc.wait(timeout=60)
    killed_rows, _, _ = read_ledger(stateA)
    killed_term = {k for k, e in killed_rows.items() if R.classify(e)[0] in R.TERMINAL}
    check("强杀后进程已死", proc.poll() is not None)
    check("台账在强杀后仍可完整解析", len(killed_rows) >= len(before_rows),
          f"{len(before_rows)} -> {len(killed_rows)}")
    print(f"  强杀后：成交 {len(killed_term)} 个分片（这些必须不重跑）")

    after = cli(stateA, *caps)
    check("重启续跑正常退出", after.returncode == 0, f"rc={after.returncode}")
    rowsA, startsA, _ = read_ledger(stateA)
    check("出现两条 run_start（崩溃 + 续跑）", len(startsA) == 2, f"{len(startsA)} 条")
    if len(startsA) == 2:
        check("第二次 run_start 标记 resumed=true", startsA[1].get("resumed") is True)
        check("第二次 run_start 报告的跳过数 == 强杀前成交数",
              startsA[1].get("terminal_shards_skipped") == len(killed_term),
              f"{startsA[1].get('terminal_shards_skipped')} vs {len(killed_term)}")
    counts = {}
    for key, event in rowsA.items():
        if R.classify(event)[0] in R.TERMINAL:
            counts[key] = counts.get(key, 0) + 1
    check("强杀前成交的分片一个都没重跑",
          all(key in counts for key in killed_term)
          and all(counts.get(key, 0) == 1 for key in killed_term),
          f"缺 {len([k for k in killed_term if k not in counts])} 个，重复 "
          f"{len([k for k in killed_term if counts.get(k, 0) > 1])} 个")
    identity(rowsA, "A 续跑完成")
    coverage(stateA, "A 续跑完成")

    # ---------------- B. 无台账 ----------------
    print("\n=== B. 无台账启动（全新 state 目录）===")
    stateB = tmp / "stateB"
    snap0 = R.Runner(stateB, {"n": N, "k": K}).snapshot()
    check("空状态目录 snapshot 节点数为 0", snap0["nodes_done"] == 0, str(snap0["nodes_done"]))
    proc = subprocess.Popen([sys.executable, "-u", str(HERE / "runner.py"), "--run",
                             "--state", str(stateB), "--n", str(N), "--k", str(K), *caps],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    time.sleep(6)
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    proc.wait(timeout=60)
    _, startsB, _ = read_ledger(stateB)
    check("首次 run_start 标记 resumed=false", startsB and startsB[0].get("resumed") is False,
          str(startsB[0].get("resumed") if startsB else None))
    check("首次 run_start 跳过数为 0",
          startsB and startsB[0].get("terminal_shards_skipped") == 0,
          str(startsB[0].get("terminal_shards_skipped") if startsB else None))
    rowsB, _, _ = read_ledger(stateB)
    check("确实从 0 开始跑出了分片", len(rowsB) > 0, f"{len(rowsB)} 个坐标")

    # ---------------- C. 停止按钮 ----------------
    print("\n=== C1. 停止并保存断点（GUI 同款 request_stop），再续跑到闭合 ===")
    stateC = tmp / "stateC"
    runner = R.Runner(stateC, {"n": N, "k": K, "workers": 4, "shard_cap_nodes": 200,
                              "total_nodes_estimate": float(FULL["nodes"])})
    runner.load_config()
    runner.start()
    time.sleep(8)
    runner.request_stop(timeout=180)
    snapC = runner.snapshot()
    rowsC, startsC, eventsC = read_ledger(stateC)
    check("停止后状态为 stopped", snapC["status"] == "stopped", snapC["status"])
    check("停止后台账无坏行（每行都能解析）", snapC["ledger_bad_lines"] == 0,
          str(snapC["ledger_bad_lines"]))
    check("停止后没有残留 runner.lock（进程已释放）", not (stateC / "runner.lock").exists())
    check("停止后 progress.json 已写", (stateC / "progress.json").exists())
    print(f"  停止后：节点={snapC['nodes_done']} 成交分片={snapC['shards_committed']}")

    runner2 = R.Runner(stateC, {})
    runner2.load_config()
    runner2.start()
    deadline = time.time() + 1800
    while runner2.is_running() and time.time() < deadline:
        time.sleep(0.5)
    snapC2 = runner2.snapshot()
    rowsC2, startsC2, _ = read_ledger(stateC)
    check("续跑后状态为 finished", snapC2["status"] == "finished", snapC2["status"])
    check("续跑 run_start 跳过数 == 停止前成交数",
          startsC2[-1].get("terminal_shards_skipped") == snapC["shards_committed"],
          f"{startsC2[-1].get('terminal_shards_skipped')} vs {snapC['shards_committed']}")
    identity(rowsC2, "C1 续跑完成")
    coverage(stateC, "C1 续跑完成")
    check("C1 最终节点数比停止时更多（真的接着跑了）",
          snapC2["nodes_done"] > snapC["nodes_done"],
          f"{snapC['nodes_done']} -> {snapC2['nodes_done']}")

    # ---------------- C2. in-flight 分片（用 18x18 的真实大分片，cap 限定） ----------------
    print("\n=== C2. 停止时 in-flight 的分片必须记 partial 且下次重跑 ===")
    print("  （cap=5e8 限定单分片，跑 12 秒后停止；这不是全量搜索）")
    stateD = tmp / "stateD"
    big = {"n": 18, "k": 15, "workers": 1, "shard_cap_nodes": 500_000_000,
           "total_nodes_estimate": 2.96e12}
    runnerD = R.Runner(stateD, big)
    runnerD.load_config()
    runnerD.start()
    time.sleep(12)
    runnerD.request_stop(timeout=180)
    snapD = runnerD.snapshot()
    rowsD, startsD, eventsD = read_ledger(stateD)
    partials = [e for e in eventsD if e.get("status") == "partial"]
    print(f"  停止后：状态={snapD['status']} partial 记录={len(partials)}")
    check("有 in-flight 分片被记为 partial", len(partials) >= 1, f"{len(partials)} 条")
    if partials:
        one = partials[0]
        print(f"  partial 样本：root={one['root']} r1={one['r1']} r2={one['r2']} "
              f"partial_nodes={one.get('partial_nodes')} "
              f"partial_wall_seconds={one.get('partial_wall_seconds')} "
              f"progress_reports={one.get('progress_reports')} "
              f"note={one.get('note')}")
        check("partial 记录带真实工作量（墙钟 > 0）",
              (one.get("partial_wall_seconds") or 0) > 0)
        key = (one["root"], one["r1"], one["r2"])
        check("partial 分片未计入已成交", key not in
              {k for k, e in rowsD.items() if R.classify(e)[0] in R.TERMINAL})
        check("partial 分片没有被当成覆盖（检查器不认为已闭合）",
              bool(R.check_coverage(dict(rowsD), 18, 15, runnerD.rank_bound)["open"]))

        # 再启动一次，确认该 partial 分片会被重跑（不是被跳过）
        print("  再启动一次（5 秒后停止），确认 partial 分片被重跑而不是被跳过：")
        runnerE = R.Runner(stateD, {"workers": 1})
        runnerE.load_config()
        runnerE.start()
        time.sleep(5)
        runnerE.request_stop(timeout=180)
        rowsE, startsE, eventsE = read_ledger(stateD)
        retried = [e for e in eventsE if e.get("kind") == "shard"
                   and (e["root"], e["r1"], e["r2"]) == key]
        check("partial 分片在下次启动后被重跑（出现新记录）", len(retried) >= 2,
              f"{len(retried)} 条记录")
        check("续跑 run_start 的跳过数只算成交分片（不含 partial）",
              startsE[-1].get("terminal_shards_skipped") == len(
                  [e for e in rowsD.values() if R.classify(e)[0] in R.TERMINAL]),
              f"{startsE[-1].get('terminal_shards_skipped')}")
        check("C2 台账始终可完整解析", runnerE.snapshot()["ledger_bad_lines"] == 0)

    print(f"\n临时目录保留（证据）：{tmp}")
    print("RESULT: ALL PASS" if not FAILURES else f"RESULT: FAILED {FAILURES}")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
