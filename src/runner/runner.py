#!/usr/bin/env python3
"""P02 穷尽搜索调度器 · 无界面核心（断点续跑 + 可停止 + 台账可证覆盖）。

分片 = 引擎 depth-3 的单序号切片 (root, rank1, rank2)。
覆盖性靠"顺序探测 + 空签名终止"，证明见 README.md。

对外（GUI 调用的稳定接口）：
    Runner.start()         启动调度（幂等；有台账则续跑）
    Runner.request_stop()  请求停止并保存断点
    Runner.snapshot()      读台账汇总，返回 dict（所有数字来自台账）

无界面用法见 README（python runner.py --run / --snapshot / --check）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBLEM = HERE.parent
DEFAULT_STATE = HERE / "state"

PROGRESS_RE = re.compile(rb"progress nodes=(\d+)")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

TERMINAL = ("exhausted", "found", "pruned")


def _iso(epoch=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch))


def _python_exe():
    """pythonw.exe 在 GUI 下 sys.stdout 可能没有句柄，跑 verify.py 时改用 python.exe。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        alt = exe.with_name("python.exe")
        if alt.exists():
            return str(alt)
    return str(exe)


DEFAULT_CONFIG = {
    "n": 18,
    "k": 15,
    "mode": "mask",
    "total_nodes_estimate": 2.96e12,
    "worker": str(HERE / "build" / "worker.exe"),
    "workers": 6,
    "shard_cap_nodes": 500_000_000,
    "max_cap_nodes": 32_000_000_000,
    "cap_growth": 4,
    "rank_probe_bound": 0,  # 0 => n*n-2（rank 序号的安全上界，见 README）
    "verify_python": _python_exe(),
    "verify_script": str(PROBLEM / "verify.py"),
    "progress_interval_seconds": 300,
}


# --------------------------------------------------------------------------- #
# 台账：append + fsync，读侧按字节偏移增量重放（断点续跑的唯一真相来源）
# --------------------------------------------------------------------------- #
class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._off = 0
        self.rows = {}        # (root, r1, r2) -> 该坐标最后一条事件
        self.solutions = {}   # key -> 事件
        self.run_starts = []
        self.lines = 0
        self.bad_lines = 0
        self.first_epoch = None
        self.last_epoch = None

    def append(self, event):
        event = dict(event)
        event.setdefault("epoch", time.time())
        event.setdefault("ts", _iso(event["epoch"]))
        data = (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            fd = os.open(str(self.path),
                         os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0))
            try:
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            self._ingest(event)
        return event

    def _ingest(self, event):
        kind = event.get("kind")
        self.lines += 1
        epoch = event.get("epoch")
        if isinstance(epoch, (int, float)):
            self.first_epoch = epoch if self.first_epoch is None else min(self.first_epoch, epoch)
            self.last_epoch = epoch if self.last_epoch is None else max(self.last_epoch, epoch)
        if kind == "shard":
            key = (event.get("root"), event.get("r1"), event.get("r2"))
            if all(isinstance(k, int) for k in key):
                self.rows[key] = event
        elif kind == "solution":
            self.solutions[event.get("key")] = event
        elif kind == "run_start":
            self.run_starts.append(event)

    def refresh(self):
        """只读新增的完整行；写到一半的行留到下次。"""
        with self._lock:
            if not self.path.exists():
                return
            size = self.path.stat().st_size
            if size < self._off:  # 文件被换掉/截断
                self._off = 0
                self.rows.clear()
                self.solutions.clear()
                self.run_starts.clear()
                self.lines = self.bad_lines = 0
                self.first_epoch = self.last_epoch = None
            if size == self._off:
                return
            with open(self.path, "rb") as handle:
                handle.seek(self._off)
                chunk = handle.read(size - self._off)
            cut = chunk.rfind(b"\n")
            if cut < 0:
                return
            complete = chunk[:cut + 1]
            for raw in complete.splitlines():
                if not raw.strip():
                    continue
                try:
                    self._ingest(json.loads(raw.decode("utf-8")))
                except (ValueError, UnicodeDecodeError):
                    self.bad_lines += 1
            self._off += len(complete)


def classify(row):
    """把引擎返回行归一成 (status, slice_depth)。

    三种"切片层之下没有工作"的形态必须分清，否则会静默丢掉分片：
      empty  = 该层 loop 根本没执行 ⇒ 序号越界（合法范围是前缀 [0, count-need]）。
      pruned = 序号在范围内，但 mask 模式把该分支剪掉了（`mask_prunes>=1`，
               visit 里 `continue` 掉了）。**这个序号必须跳过继续探下一个**，
               当越界处理会让分支少跑一截。
      exhausted = 真的有更深节点。

    slice_depth = 1/2 表示"进入过但没有更深节点"的那一层。
    """
    status = row.get("status")
    if status in ("found", "capped", "partial", "error", "toolarge"):
        return status, 0
    depth = row.get("depth_nodes") or []
    if not depth:
        return status, 0
    prunes = row.get("mask_prunes") or 0
    if len(depth) >= 4 and depth[2] == 1 and not any(depth[3:]):
        return ("pruned" if prunes else "empty"), 2
    if len(depth) >= 2 and depth[1] == 1 and not any(depth[2:]):
        return ("pruned" if prunes else "empty"), 1
    return "exhausted", 0


def check_coverage(rows, n, k, bound):
    """覆盖检查：不信任台账自报的状态，全部从 depth_nodes 重推。

    返回 {"violations":[], "holes":[], "open":[], "roots":[...]}。
    - holes      = 该 (root,r1) 已封口，但 0..j0-1 里有分片没跑完 → 覆盖率有洞。
    - open       = 分片还没跑（frontier），不是错，只是没跑完。
    - violations = 台账自相矛盾（j0 之后还有成交分片、越界记录、r1 枚举未收敛）。
    """
    term_j, empty_j = {}, {}
    root_term_max, root_any_max = {}, {}
    for (root, r1, r2), event in rows.items():
        status, sdepth = classify(event)
        root_any_max[root] = max(root_any_max.get(root, -1), r1)
        if status in TERMINAL:
            term_j.setdefault((root, r1), set()).add(r2)
            root_term_max[root] = max(root_term_max.get(root, -1), r1)
        elif status == "empty":
            empty_j.setdefault((root, r1), set()).add((r2, sdepth))
    roots = (n - 1) // 2 + 1
    report = {"n": n, "k": k, "rank_probe_bound": bound, "violations": [], "holes": [],
              "open": [], "roots": []}
    for root in range(roots):
        entry = {"root": root, "status": "open", "r1_closed": 0, "r1_max": None,
                 "shards_committed": 0, "empty_probes": 0, "pruned_skips": 0}
        if root not in root_any_max:
            report["open"].append({"root": root, "r1": None, "reason": "root 未开始"})
            report["roots"].append(entry)
            continue
        r1 = 0
        while True:
            key = (root, r1)
            terms = term_j.get(key, set())
            empties = {j: depth for (j, depth) in empty_j.get(key, set())}
            if empties.get(0) == 1:  # depth-1 切片真空签名 → r1 越界，本 root 的 r1 枚举到此为止
                entry.update(status="closed", r1_max=r1 - 1)
                if root_term_max.get(root, -1) > r1:
                    report["violations"].append(
                        {"root": root, "r1": r1,
                         "reason": "单调性被破坏：r1 已返回空签名，但更深的 r1 仍有成交分片",
                         "max_terminal_r1": root_term_max[root]})
                report["roots"].append(entry)
                break
            pruned1 = [j for j in terms if classify(rows[(root, r1, j)]) == ("pruned", 1)]
            if pruned1 and 0 in pruned1:
                # 该 rank1 序号在范围内但被 mask 剪掉：整个分支没有工作
                extra = sorted(j for j in terms if j != 0)
                if extra or empties:
                    report["violations"].append(
                        {"root": root, "r1": r1,
                         "reason": "rank1 已被剪枝，但同一分支还有其它记录", "extra": extra[:8]})
                entry["pruned_skips"] += 1
                entry["r1_closed"] += 1
                r1 += 1
                if r1 > bound:
                    report["violations"].append({"root": root, "reason": "r1 枚举未收敛"})
                    report["roots"].append(entry)
                    break
                continue
            if not empties:
                reason = ("分片未开始" if not terms
                          else f"已成交 {len(terms)} 个 j，封口探针未跑")
                report["open"].append({"root": root, "r1": r1, "reason": reason})
                entry.update(status="open", r1_max=r1)
                report["roots"].append(entry)
                break
            j0 = min(empties)
            missing = [j for j in range(j0) if j not in terms]
            if missing:
                report["holes"].append({"root": root, "r1": r1, "j0": j0,
                                        "missing_j": missing[:8], "count": len(missing)})
            extra = sorted(j for j in terms if j > j0)
            if extra:
                report["violations"].append({"root": root, "r1": r1, "j0": j0,
                                             "reason": "封口探针之后仍有成交分片",
                                             "extra": extra[:8]})
            entry["r1_closed"] += 1
            entry["shards_committed"] += len(terms)
            entry["empty_probes"] += len(empties)
            r1 += 1
            if r1 > bound:
                report["violations"].append(
                    {"root": root, "reason": f"r1 枚举达到上界 {bound} 仍未收敛："
                                             f"rank_probe_bound 可能太小"})
                entry["status"] = "bound_reached"
                report["roots"].append(entry)
                break
    return report


# --------------------------------------------------------------------------- #
# 调度器
# --------------------------------------------------------------------------- #
class Runner:
    def __init__(self, state_dir=None, overrides=None):
        self.state = Path(state_dir) if state_dir else DEFAULT_STATE
        self.ledger = Ledger(self.state / "ledger.jsonl")
        self.solutions_dir = self.state / "solutions"
        self.config_path = self.state / "config.json"
        self.progress_path = self.state / "progress.json"
        self.lock_path = self.state / "runner.lock"
        self.overrides = dict(overrides or {})
        self.cfg = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._children = {}
        self._status = "idle"
        self._last_error = None
        self._started_at = None
        self._seal = set()
        self._term_j = {}
        self.rank_bound = 0

    # ---------------- 配置 ----------------
    def load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        if self.config_path.exists():
            try:
                saved = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
            except ValueError:
                pass
        cfg.update({k: v for k, v in self.overrides.items() if v is not None})
        cfg["n"] = int(cfg["n"])
        cfg["k"] = int(cfg["k"])
        cfg["workers"] = max(1, int(cfg["workers"]))
        cfg["shard_cap_nodes"] = max(4, int(cfg["shard_cap_nodes"]))
        cfg["max_cap_nodes"] = max(cfg["shard_cap_nodes"], int(cfg["max_cap_nodes"]))
        cfg["cap_growth"] = max(2, int(cfg["cap_growth"]))
        bound = int(cfg["rank_probe_bound"]) or max(0, cfg["n"] * cfg["n"] - 2)
        cfg["rank_probe_bound"] = bound
        self.state.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.config_path)
        self.cfg = cfg
        self.rank_bound = bound
        return cfg

    # ---------------- 单实例锁 ----------------
    def _pid_alive(self, pid):
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return code.value == 259
        except Exception:
            return False

    def _acquire_instance_lock(self):
        self.state.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            except FileExistsError:
                try:
                    other = int(self.lock_path.read_text(encoding="utf-8").strip() or 0)
                except (OSError, ValueError):
                    other = 0
                if other and other != os.getpid() and self._pid_alive(other):
                    raise RuntimeError(f"另一个调度器进程 (pid={other}) 正在使用 {self.state}")
                self.lock_path.unlink(missing_ok=True)  # 上次崩溃残留
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            return
        raise RuntimeError("无法获取实例锁")

    def _release_instance_lock(self):
        try:
            if self.lock_path.exists():
                if self.lock_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    # ---------------- 对外接口 ----------------
    def is_running(self):
        return bool(self._thread and self._thread.is_alive())

    def start(self):
        with self._lock:
            if self.is_running():
                return False
            self.load_config()
            worker = Path(self.cfg["worker"])
            if not worker.exists():
                raise FileNotFoundError(f"找不到引擎 {worker}（先跑 python build_worker.py）")
            self._acquire_instance_lock()
            self.ledger.refresh()
            self._stop.clear()
            self._last_error = None
            self._seal = set()
            self._started_at = time.time()
            self._status = "running"
            self._thread = threading.Thread(target=self._supervise, name="p02-runner", daemon=True)
            self._thread.start()
            return True

    def request_stop(self, timeout=None):
        self._stop.set()
        with self._lock:
            if self.is_running():
                self._status = "stopping"
            else:
                self._status = "stopped"
        if timeout:
            self._thread.join(timeout) if self._thread else None
        return True

    def snapshot(self):
        try:
            self.ledger.refresh()
        except OSError as error:
            self._last_error = f"台账读取失败: {error}"
        rows = dict(self.ledger.rows)
        committed = [e for e in rows.values() if classify(e)[0] in TERMINAL]
        nodes = sum(int(e.get("nodes") or 0) for e in committed)
        engine_seconds = sum(float(e.get("engine_seconds") or 0.0) for e in committed)
        pending = {}
        for key, event in rows.items():
            status = classify(event)[0]
            if status not in TERMINAL and status != "empty":
                pending[status] = pending.get(status, 0) + 1
        solutions = self.ledger.solutions
        verified = sum(1 for e in solutions.values() if e.get("verify_exit") == 0)
        estimate = float(self.cfg.get("total_nodes_estimate") or 0) or float(
            DEFAULT_CONFIG["total_nodes_estimate"])
        wall = 0.0
        if self.ledger.first_epoch and self.ledger.last_epoch:
            wall = max(0.0, self.ledger.last_epoch - self.ledger.first_epoch)
        rate = nodes / wall if wall > 1e-9 and nodes else 0.0
        rate_cpu = nodes / engine_seconds if engine_seconds > 0 else 0.0
        bound = self.rank_bound or int(self.cfg.get("rank_probe_bound") or 0)
        coverage = {"violations": 0, "holes": 0, "open": 0}
        if bound:
            report = check_coverage(rows, int(self.cfg["n"]), int(self.cfg["k"]), bound)
            coverage = {"violations": len(report["violations"]), "holes": len(report["holes"]),
                        "open": len(report["open"]),
                        "detail": {"violations": report["violations"][:5],
                                   "holes": report["holes"][:5],
                                   "open": report["open"][:5]}}
        return {
            "status": self._status,
            "running": self.is_running(),
            "state_dir": str(self.state),
            "n": int(self.cfg["n"]) if self.cfg else None,
            "k": int(self.cfg["k"]) if self.cfg else None,
            "nodes_done": nodes,
            "total_nodes_estimate": estimate,
            "percent": (100.0 * nodes / estimate) if estimate else 0.0,
            "solutions": len(solutions),
            "solutions_verified": verified,
            "shards_committed": len(committed),
            "shards_total_seen": len(rows),
            "pending": pending,
            "wall_seconds": wall,
            "rate_nodes_per_second": rate,
            "rate_per_core": rate_cpu,
            "eta_seconds": ((estimate - nodes) / rate) if rate > 0 else None,
            "ledger_lines": self.ledger.lines,
            "ledger_bad_lines": self.ledger.bad_lines,
            "first_ts": _iso(self.ledger.first_epoch) if self.ledger.first_epoch else None,
            "last_ts": _iso(self.ledger.last_epoch) if self.ledger.last_epoch else None,
            "coverage": coverage,
            "workers": int(self.cfg.get("workers") or 0),
            "active_workers": len(self._children),
            "last_error": self._last_error,
        }

    # ---------------- 内部：引擎调用 ----------------
    def _run_shard(self, root, r1, r2, cap, attempt):
        cfg = self.cfg
        argv = [cfg["worker"], cfg["mode"], str(cfg["n"]), str(cfg["k"]), str(int(cap)),
                str(root), str(r1), str(r2)]
        logdir = self.state / "tmp"
        logdir.mkdir(parents=True, exist_ok=True)
        errpath = logdir / f"stderr_{root}_{r1}_{r2}_{attempt}.log"
        started = time.time()
        with open(errpath, "wb") as errfile:
            try:
                proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=errfile,
                                        stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
            except OSError as error:
                return {"status": "error", "error": f"spawn 失败: {error}", "argv": argv}
            with self._lock:
                self._children[proc.pid] = proc
            stopped = False
            try:
                while True:
                    try:
                        proc.wait(timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        if self._stop.is_set() and not stopped:
                            stopped = True
                            proc.terminate()
                out = proc.stdout.read() if proc.stdout else b""
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                with self._lock:
                    self._children.pop(proc.pid, None)
        wall = time.time() - started
        try:
            raw = errpath.read_bytes()
        except OSError:
            raw = b""
        progress = PROGRESS_RE.findall(raw)
        partial_nodes = int(progress[-1]) if progress else 0
        try:
            errpath.unlink()
        except OSError:
            pass
        base = {"kind": "shard", "root": root, "r1": r1, "r2": r2, "cap": int(cap),
                "attempt": attempt, "wall_seconds": round(wall, 3), "pid": proc.pid,
                "worker": cfg["worker"], "argv": argv[1:]}
        if stopped:
            event = dict(base, status="partial", nodes=partial_nodes,
                         partial_nodes=partial_nodes, partial_wall_seconds=round(wall, 3),
                         progress_reports=len(progress),
                         note="停止请求：分片未完成，下次重跑该分片")
            self.ledger.append(event)
            return {"status": "stopped"}
        if proc.returncode != 0 or not out.strip():
            tail = raw[-400:].decode("utf-8", "replace")
            self.ledger.append(dict(base, status="error", returncode=proc.returncode,
                                    error=tail.strip() or "空输出"))
            self._last_error = f"worker 失败 ({root},{r1},{r2}): {tail.strip()[:200]}"
            return {"status": "error"}
        try:
            row = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            self.ledger.append(dict(base, status="error", error="输出不是 JSON"))
            return {"status": "error"}
        status, slice_depth = classify(row)
        event = dict(base, status=status, nodes=int(row.get("nodes") or 0),
                     depth_nodes=row.get("depth_nodes"), engine_seconds=row.get("engine_seconds"),
                     roots_done=row.get("roots_done"), mask_prunes=row.get("mask_prunes"))
        if status in ("empty", "pruned"):
            event["slice_depth"] = slice_depth
        self.ledger.append(event)
        if status == "found":
            self._save_solution(root, r1, r2, row)
        return dict(status=status, slice_depth=slice_depth, nodes=event["nodes"], row=row)

    def _run_with_cap_growth(self, root, r1, r2):
        cfg = self.cfg
        cap = int(cfg["shard_cap_nodes"])
        attempt = 1
        errors = 0
        while True:
            result = self._run_shard(root, r1, r2, cap, attempt)
            status = result["status"]
            if status == "stopped":
                return None
            if status in ("exhausted", "found", "empty", "pruned"):
                return result
            if status == "error":
                errors += 1
                if errors >= 3:
                    return None
                time.sleep(min(5, 2 ** errors))
                continue
            if status == "capped":
                if cap >= int(cfg["max_cap_nodes"]):
                    self.ledger.append({"kind": "shard", "root": root, "r1": r1, "r2": r2,
                                        "status": "toolarge", "nodes": int(cap),
                                        "cap": int(cap), "attempt": attempt,
                                        "note": "分片不可中断且超过 cap 上限，需人工判断"})
                    self._last_error = (f"分片 ({root},{r1},{r2}) 超过 {cap} 节点仍跑不完："
                                        f"引擎只能切到 depth-3，该分片不可再分")
                    return None
                cap = min(cap * int(cfg["cap_growth"]), int(cfg["max_cap_nodes"]))
                attempt += 1
                continue
            return None

    # ---------------- 内部：分片枚举 ----------------
    def _cover_branch(self, root, r1):
        """把一个 (root, rank1) 分支展开为止：j=0,1,2,... 直到出现空签名。"""
        bound = self.rank_bound
        if self._stop.is_set():
            return
        with self._lock:
            if (root, r1) in self._seal:
                return
        terms = self._term_j.setdefault((root, r1), set())
        j = 0
        while j in terms:
            j += 1
        while True:
            if self._stop.is_set():
                return
            result = self._run_with_cap_growth(root, r1, j)
            if result is None:
                return
            if result["status"] in ("empty", "pruned") and result["slice_depth"] == 1:
                # empty  = 真越界（本 root 之后全空，但"能否跳过"由启动时的顺序证明决定，
                #          不在这里断定，避免并发下提前封口）
                # pruned = 序号在范围内但被 mask 剪掉：只有这一支没工作
                with self._lock:
                    self._seal.add((root, r1))
                return
            if result["status"] == "empty":
                with self._lock:
                    self._seal.add((root, r1))
                return
            terms.add(j)
            j += 1
            if j > bound:
                self._last_error = (f"({root},{r1}) 的 rank2 枚举到上界 {bound} 仍未收敛："
                                    f"rank_probe_bound 可能太小")
                return

    def _save_solution(self, root, r1, r2, row):
        cfg = self.cfg
        n = int(cfg["n"])
        k = int(cfg["k"])
        point_ids = row.get("point_ids") or []
        points = [[int(p) // n, int(p) % n] for p in point_ids]
        key = f"k{k}_r{root}_i{r1}_j{r2}"
        self.solutions_dir.mkdir(parents=True, exist_ok=True)
        path = self.solutions_dir / f"{key}.json"
        payload = {"grid_size": n, "max_size": len(points),
                   "source": f"search_engine mask slice (root={root}, rank1={r1}, rank2={r2})",
                   "points": points}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        event = {"kind": "solution", "key": key, "path": str(path), "root": root,
                 "r1": r1, "r2": r2, "points": len(points)}
        try:
            verify = subprocess.run(
                [cfg["verify_python"], "-B", cfg["verify_script"], str(path), "--cross-check"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW, timeout=3600)
            output = (verify.stdout or "") + (verify.stderr or "")
            (self.solutions_dir / f"{key}.verify.txt").write_text(output, encoding="utf-8")
            event.update(verify_exit=verify.returncode, verify_output=output.strip())
            if verify.returncode != 0:
                self._last_error = f"解验证失败: {key} → {output.strip()[:200]}"
        except (OSError, subprocess.SubprocessError) as error:
            event.update(verify_exit=None, verify_output=f"验证器调用失败: {error}")
            self._last_error = f"解验证失败: {key} → {error}"
        self.ledger.append(event)

    # ---------------- 内部：主循环 ----------------
    def _write_progress(self):
        try:
            snap = self.snapshot()
        except Exception as error:  # noqa: BLE001 - 缓存写失败不能拖垮调度
            self._last_error = f"progress 生成失败: {error}"
            return
        payload = dict(snap, generated_at=_iso(), generated_at_epoch=time.time())
        self.state.mkdir(parents=True, exist_ok=True)
        tmp = self.progress_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.progress_path)

    def _guard(self, fn, *args):
        try:
            fn(*args)
        except Exception as error:  # noqa: BLE001
            self._last_error = f"{fn.__name__} 异常: {error}"
            try:
                self.ledger.append({"kind": "task_error", "task": fn.__name__, "error": str(error)})
            except OSError:
                pass

    def _supervise(self):
        cfg = self.cfg
        n, bound = int(cfg["n"]), self.rank_bound
        roots = (n - 1) // 2 + 1
        try:
            self.ledger.refresh()
            rows = dict(self.ledger.rows)
            self._term_j = {}
            self._seal = set()
            past_end = set()   # 真越界空签名（rank1 之后全空），仅作顺序证明用
            for (root, r1, r2), event in rows.items():
                status, slice_depth = classify(event)
                if status in TERMINAL:
                    self._term_j.setdefault((root, r1), set()).add(r2)
                    if slice_depth == 1:  # rank1 本身就被剪掉：分支没有 j 要跑
                        self._seal.add((root, r1))
                elif status == "empty":
                    (past_end if slice_depth == 1 else self._seal).add((root, r1))
            committed = sum(1 for e in rows.values() if classify(e)[0] in TERMINAL)
            pending = []
            for root in range(roots):
                for r1 in range(bound + 1):
                    if (root, r1) in past_end:
                        break   # 顺序证明：0..r1-1 都已封口，r1 越界 ⇒ 本 root 后面全空
                    if (root, r1) not in self._seal:
                        pending.append((root, r1))
            self.ledger.append({"kind": "run_start", "n": n, "k": int(cfg["k"]),
                                "resumed": bool(rows), "terminal_shards_skipped": committed,
                                "pending_branches": len(pending), "rank_probe_bound": bound,
                                "workers": int(cfg["workers"]), "config": cfg,
                                "pid": os.getpid()})
            self._write_progress()
            if not pending:
                self._status = "finished"
                self.ledger.append({"kind": "run_end", "reason": "没有待跑分支（覆盖已完整）",
                                    "n": n, "k": int(cfg["k"])})
                self._write_progress()
                return
            last_progress = time.time()
            interval = float(cfg["progress_interval_seconds"])
            pool = ThreadPoolExecutor(max_workers=int(cfg["workers"]), thread_name_prefix="shard")
            try:
                futures = {pool.submit(self._guard, self._cover_branch, root, r1)
                           for root, r1 in pending}
                remaining = set(futures)
                while remaining:
                    done, _ = wait(remaining, timeout=2.0, return_when=FIRST_COMPLETED)
                    remaining -= done
                    if time.time() - last_progress >= interval:
                        last_progress = time.time()
                        self._write_progress()
                    if self._stop.is_set() and self._status == "running":
                        self._status = "stopping"
            finally:
                pool.shutdown(wait=True)
            reason = "停止请求" if self._stop.is_set() else "全部分支跑完"
            self._status = "stopped" if self._stop.is_set() else "finished"
            self.ledger.append({"kind": "run_end", "reason": reason, "n": n,
                                "k": int(cfg["k"])})
            self._write_progress()
        except Exception as error:  # noqa: BLE001
            self._last_error = f"调度异常: {error}"
            self._status = "error"
            try:
                self.ledger.append({"kind": "run_end", "reason": f"异常: {error}"})
            except OSError:
                pass
        finally:
            self._release_instance_lock()


# --------------------------------------------------------------------------- #
# 无界面入口
# --------------------------------------------------------------------------- #
def format_eta(seconds):
    if not seconds or seconds <= 0:
        return "—"
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}天{hours}小时"
    if hours:
        return f"{hours}小时{minutes}分"
    return f"{minutes}分"


def print_snapshot(snapshot):
    print(f"状态            : {snapshot['status']}")
    print(f"已访问节点      : {snapshot['nodes_done']:,}")
    print(f"总节点(估算)    : {snapshot['total_nodes_estimate']:.4g}")
    print(f"进度            : {snapshot['percent']:.6f}%")
    print(f"k={snapshot['k']} 解个数   : {snapshot['solutions']} "
          f"(已验证 {snapshot['solutions_verified']})")
    print(f"已成交分片      : {snapshot['shards_committed']:,} / 见过 {snapshot['shards_total_seen']:,}")
    print(f"待跑/未成交     : {snapshot['pending']}")
    print(f"速率            : {snapshot['rate_nodes_per_second']:,.0f} 节点/秒(墙钟) "
          f"| 单核 {snapshot['rate_per_core']:,.0f}")
    print(f"预计剩余        : {format_eta(snapshot['eta_seconds'])}")
    print(f"覆盖检查        : 违规 {snapshot['coverage']['violations']} / "
          f"空洞 {snapshot['coverage']['holes']} / 未完成分支 {snapshot['coverage']['open']}")
    print(f"台账            : {snapshot['ledger_lines']} 行（坏行 {snapshot['ledger_bad_lines']}）"
          f" | {snapshot['first_ts']} → {snapshot['last_ts']}")
    if snapshot.get("last_error"):
        print(f"最近错误        : {snapshot['last_error']}")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="P02 穷尽搜索调度器（无界面）")
    parser.add_argument("--run", action="store_true", help="前台跑，Ctrl+C 停止并保存断点")
    parser.add_argument("--snapshot", action="store_true", help="打印台账汇总")
    parser.add_argument("--check", action="store_true", help="跑覆盖检查（找覆盖空洞）")
    parser.add_argument("--state", type=Path, default=None, help=f"状态目录（默认 {DEFAULT_STATE}）")
    parser.add_argument("--n", type=int, default=None)
    parser.add_argument("--k", type=int, default=None)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--cap", type=int, default=None, help="单分片节点上限")
    parser.add_argument("--estimate", type=float, default=None, help="总节点估计（算百分比用）")
    parser.add_argument("--bound", type=int, default=None, help="rank 序号探测上界")
    args = parser.parse_args(argv)
    overrides = {key: value for key, value in
                 (("n", args.n), ("k", args.k), ("workers", args.workers),
                  ("shard_cap_nodes", args.cap), ("total_nodes_estimate", args.estimate),
                  ("rank_probe_bound", args.bound)) if value is not None}
    runner = Runner(args.state, overrides)
    if args.check:
        runner.load_config()
        runner.ledger.refresh()
        report = check_coverage(dict(runner.ledger.rows), int(runner.cfg["n"]),
                                int(runner.cfg["k"]), runner.rank_bound)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        ok = not report["violations"] and not report["holes"] and not report["open"]
        print(f"COVERAGE {'OK' if ok else 'INCOMPLETE'}: "
              f"violations={len(report['violations'])} holes={len(report['holes'])} "
              f"open={len(report['open'])}")
        return 0 if ok else 1
    if args.snapshot:
        runner.load_config()
        print_snapshot(runner.snapshot())
        return 0
    if not args.run:
        parser.print_help()
        return 2
    runner.load_config()
    runner.start()
    try:
        while runner.is_running():
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("收到 Ctrl+C：停止并保存断点…", flush=True)
        runner.request_stop(timeout=60)
    print_snapshot(runner.snapshot())
    return 0


if __name__ == "__main__":
    sys.exit(main())
