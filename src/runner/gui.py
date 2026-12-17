#!/usr/bin/env python3
"""P02 穷尽搜索调度器 · tkinter 界面。

两个按钮：断点续跑（无台账自动从头开始）/ 停止并保存断点。
信息区每 30 分钟自动刷新一次，另有「立即刷新」。
关闭窗口：给出一次确认；确认后自动停止 worker 并把断点写入台账再退出（不删任何数据）。

所有数字都来自 runner.snapshot()（即台账），界面不自己算。
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import runner as R  # noqa: E402

REFRESH_MS = 30 * 60 * 1000  # 30 分钟
STATE_TEXT = {"idle": "空闲（未开始）", "running": "运行中", "stopping": "停止中",
              "stopped": "已停止（断点已保存）", "finished": "已完成（覆盖闭合）",
              "error": "出错"}


def human(seconds):
    if seconds is None or seconds <= 0:
        return "—"
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {secs} 秒"
    return f"{secs} 秒"


class App:
    def __init__(self, root, state_dir=None, overrides=None):
        self.root = root
        self.runner = R.Runner(state_dir, overrides)
        self.runner.load_config()
        cfg = self.runner.cfg
        self._timer = None
        root.title(f"P02 穷尽搜索调度器 · {cfg['n']}×{cfg['n']} · k={cfg['k']}"
                   "（断点续跑 / 可停止）")
        root.geometry("820x470")
        root.minsize(760, 420)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.vars = {name: tk.StringVar(value="—") for name in (
            "status", "nodes", "percent", "solutions", "shards", "rate", "eta",
            "coverage", "verdict", "ledger", "error", "refreshed")}

        frame = ttk.Frame(root, padding=10)
        frame.pack(fill="both", expand=True)

        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(0, 8))
        self.btn_start = ttk.Button(bar, text="断点续跑", command=self.on_start, width=16)
        self.btn_stop = ttk.Button(bar, text="停止并保存断点", command=self.on_stop,
                                   width=18, state="disabled")
        self.btn_refresh = ttk.Button(bar, text="立即刷新", command=self.refresh_now, width=12)
        self.btn_start.pack(side="left", padx=(0, 6))
        self.btn_stop.pack(side="left", padx=(0, 6))
        self.btn_refresh.pack(side="left")

        box = ttk.LabelFrame(frame, text=" 信息区（数据全部来自台账） ", padding=8)
        box.pack(fill="both", expand=True)
        rows = [("状态", "status"), ("① 已访问节点", "nodes"),
                ("① 估算进度(非完成度)", "percent"),
                (f"② k={cfg['k']} 的解个数", "solutions"), ("分片（已成交）", "shards"),
                ("速率", "rate"), ("预计剩余", "eta"), ("覆盖检查", "coverage"),
                ("完成判定", "verdict"),
                ("台账", "ledger"), ("最近错误", "error")]
        for index, (label, key) in enumerate(rows):
            ttk.Label(box, text=label + "：", width=16, anchor="e").grid(
                row=index, column=0, sticky="e", pady=1)
            ttk.Label(box, textvariable=self.vars[key], anchor="w").grid(
                row=index, column=1, sticky="w", pady=1)
        box.columnconfigure(1, weight=1)

        ttk.Label(frame, textvariable=self.vars["refreshed"], foreground="#555",
                  anchor="w").pack(fill="x", pady=(8, 0))
        self.refresh_now()
        self._pump()

    # ---------------- 按钮 ----------------
    def on_start(self):
        try:
            started = self.runner.start()
        except Exception as error:  # noqa: BLE001
            messagebox.showerror("无法启动", str(error))
            self.vars["error"].set(str(error))
            return
        if not started:
            messagebox.showinfo("提示", "已经在运行了。")
        self.refresh_now()

    def on_stop(self):
        if not self.runner.is_running():
            self.refresh_now()
            return
        self.vars["status"].set("停止中（正在终止 worker 并写台账）…")
        self.btn_stop.configure(state="disabled")
        self.root.update_idletasks()
        self.runner.request_stop()          # 不阻塞界面；状态由 _pump 跟踪
        self.refresh_now()

    def refresh_now(self):
        if self._timer is not None:
            try:
                self.root.after_cancel(self._timer)
            except Exception:  # noqa: BLE001
                pass
            self._timer = None
        try:
            snap = self.runner.snapshot()
        except Exception as error:  # noqa: BLE001
            self.vars["error"].set(f"snapshot 失败: {error}")
            snap = None
        if snap:
            self._render(snap)
        self._timer = self.root.after(REFRESH_MS, self.refresh_now)

    def _render(self, snap):
        running = snap["running"]
        status = STATE_TEXT.get(snap["status"], snap["status"])
        if running:
            status += f"（{snap['active_workers']}/{snap['workers']} 个 worker 在跑）"
        elif snap["status"] == "idle" and snap["nodes_done"]:
            status = f"空闲（台账里有断点：已成交 {snap['shards_committed']:,} 片，点「断点续跑」接着来）"
        self.vars["status"].set(status)
        self.vars["nodes"].set(
            f"{snap['nodes_done']:,} / {snap['total_nodes_estimate']:.4g}")
        self.vars["percent"].set(
            f"{snap['percent']:.2f} %（对估算总量，只作参考；超 100% 说明估算偏小）")
        self.vars["solutions"].set(
            f"{snap['solutions']} 个（verify.py 通过 {snap['solutions_verified']} 个）")
        pending = snap["pending"] or {}
        self.vars["shards"].set(
            f"{snap['shards_committed']:,} 片 / 共见 {snap['shards_total_seen']:,} 片"
            + (f"，未成交 {pending}" if pending else ""))
        self.vars["rate"].set(
            f"{snap['rate_nodes_per_second']:,.0f} 节点/秒（墙钟，含每分片建表/启动开销）"
            f"　单核纯计算 {snap['rate_per_core']:,.0f}"
            if snap["rate_nodes_per_second"] else "—")
        self.vars["eta"].set(human(snap["eta_seconds"]))
        cov = snap["coverage"]
        self.vars["coverage"].set(
            f"违规 {cov.get('violations', 0)} / 覆盖空洞 {cov.get('holes', 0)}"
            f" / 未完成分支 {cov.get('open', 0)}")
        clean = (cov.get("violations", 0) == 0 and cov.get("holes", 0) == 0
                 and cov.get("open", 0) == 0 and not pending)
        if snap["solutions"]:
            self.vars["verdict"].set(
                f"已找到 {snap['solutions']} 个解（结论：存在，非穷尽）")
        elif running:
            self.vars["verdict"].set("运行中，尚未完成")
        elif clean:
            self.vars["verdict"].set(
                f"完成：全覆盖 + 无空洞 + 0 个 {snap['k']} 点解（穷尽口径）")
        else:
            self.vars["verdict"].set(
                f"未完成：未完成分支 {cov.get('open', 0)}，待跑 {pending or '无'}")
        last = (snap["last_ts"] or "—")
        self.vars["ledger"].set(
            f"{snap['ledger_lines']:,} 行（坏行 {snap['ledger_bad_lines']}）　"
            f"最近事件 {last[11:19] if len(last) > 11 else last}")
        self.vars["error"].set(snap.get("last_error") or "无")
        self.vars["refreshed"].set(
            f"上次刷新：{time.strftime('%Y-%m-%d %H:%M:%S')}　"
            f"（自动刷新间隔 30 分钟；点「立即刷新」随时更新）")
        self.btn_start.configure(state="disabled" if running else "normal")
        self.btn_stop.configure(state="normal" if running else "disabled")

    def _pump(self):
        """轻量跟踪运行状态（不刷新数字，只切按钮/状态字），保证停止后能立刻反映。"""
        try:
            running = self.runner.is_running()
            if not running and self.runner._status in ("stopped", "finished", "error"):
                if self.btn_stop["state"] != "disabled":
                    self.refresh_now()
        except Exception:  # noqa: BLE001
            pass
        self.root.after(1000, self._pump)

    def _on_close(self):
        if self.runner.is_running():
            if not messagebox.askyesno(
                    "正在搜索",
                    "搜索正在运行。\n\n退出会先终止 worker 并把断点写进台账"
                    "（已完成的分片不会丢，下次「断点续跑」接着来）。\n\n继续退出吗？"):
                return
            self.vars["status"].set("停止中（正在终止 worker 并写台账）…")
            self.root.update_idletasks()
            self.runner.request_stop(timeout=30)
        self.root.destroy()


def selftest(state_dir, overrides):
    """无鼠标自检：开窗 → 点「断点续跑」→ 立即刷新 → 点「停止并保存断点」→ 打印读数。"""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = tk.Tk()
    app = App(root, state_dir, overrides)
    root.update()
    print("窗口已创建:", root.winfo_exists() == 1, "标题:", root.title())
    print("按钮可点:", app.btn_start["state"], app.btn_stop["state"], app.btn_refresh["state"])
    app.btn_start.invoke()
    print("点击「断点续跑」后 running =", app.runner.is_running())
    deadline = time.time() + 8
    while time.time() < deadline:
        root.update()
        time.sleep(0.2)
    app.btn_refresh.invoke()
    root.update()
    print("（保持 8 秒，方便外部截图看到运行中的实时读数）")
    hold = time.time() + 8
    while time.time() < hold:
        root.update()
        time.sleep(0.2)
    shown = {name: var.get() for name, var in app.vars.items()}
    print("立即刷新后信息区读数：")
    for name, value in shown.items():
        print(f"  {name:10s} = {value}")
    app.btn_stop.invoke()
    deadline = time.time() + 60
    while app.runner.is_running() and time.time() < deadline:
        root.update()
        time.sleep(0.2)
    app.btn_refresh.invoke()
    root.update()
    print("停止后 running =", app.runner.is_running(), "状态 =", app.vars["status"].get())
    snap = app.runner.snapshot()
    print("停止后台账节点数 =", f"{snap['nodes_done']:,}",
          "| 未成交:", snap["pending"] or "无",
          "| 覆盖:", snap["coverage"])
    root.destroy()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    state = None
    overrides = {}
    test = False
    while argv:
        item = argv.pop(0)
        if item == "--state":
            state = Path(argv.pop(0))
        elif item == "--selftest":
            test = True
        elif item == "--n":
            overrides["n"] = int(argv.pop(0))
        elif item == "--k":
            overrides["k"] = int(argv.pop(0))
        elif item == "--workers":
            overrides["workers"] = int(argv.pop(0))
        elif item == "--cap":
            overrides["shard_cap_nodes"] = int(argv.pop(0))
        elif item == "--estimate":
            overrides["total_nodes_estimate"] = float(argv.pop(0))
    if test:
        return selftest(state, overrides)
    root = tk.Tk()
    App(root, state, overrides)
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001 - pythonw 下没有控制台，必须弹窗报错
        try:
            import tkinter.messagebox as box
            hidden = tk.Tk()
            hidden.withdraw()
            box.showerror("启动失败", f"{type(error).__name__}: {error}")
        except Exception:  # noqa: BLE001
            pass
        raise
