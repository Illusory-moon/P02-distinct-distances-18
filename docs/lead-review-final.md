# 总指挥终验 · P02（2026-12-18）

## 结论

\[
\boxed{a(18)=14}
\]

- 下界：14 点构造 `out/18x18_solution.json`，`verify.py --cross-check` 双重验证通过（91/91 距离互异）。
- 上界：穷尽排除 15 点——全树 $2.996\times10^{12}$ 节点、$407{,}698$ 个分片全部终态：
  `exhausted` 394,747 / `pruned` 10,070 / `empty` 2,881，**0 个解、0 个 capped/partial**。
- `python runner.py --check` → `COVERAGE OK: violations=0 holes=0 open=0`（退出码 0）。
- 9 个对称归约根（root 0–8）全部 closed；台账 407,837 行、坏行 0。
- 运行时间：2026-12-08 10:14:35 → 2026-12-18 00:15:04（约 9.6 天，本机 6 worker）。

## 本鱼独立核过的点

1. `--snapshot` / `--check` 实跑结果（上面数字均来自本鱼自己的运行输出，非转述）。
2. `classify` / `check_coverage` 代码审读：
   - 越界（`empty`）与剪空（`pruned`）靠 `mask_prunes==0` 区分，逻辑成立；
   - 每个 `(root, r1)` 由封口探针 `j0` 收口，`missing=[j<j0 未成交]`、`extra=[j>j0 有成交]`
     都会报违规；本次均为 0；
   - `r1` 层面的 `pruned` 跳过与 `empty@depth1` 终止都纳入判定；root 9 个全覆盖。
3. 台账状态分布与节点总和本鱼独立重算，与快照一致。
4. 14 点构造重新跑 `verify.py --cross-check` → PASS。
5. 引擎切片语义曾在 r4 用探针实测（空签名 `nodes=1/2` + `mask_prunes==0`）。

## 需要如实说明的限制

- 这是**计算穷尽**结果（自定义 C++ 引擎 + 台账覆盖证明），不是 Lean 形式化证明；
  人类/机器可读的独立第二实现全量复核尚未做（成本同量级），目前靠 9×9/10×10 回归 + 台账审计。
- 若要提交 OEIS / 预印本，建议附：代码、台账覆盖检查输出、14 点构造、以及 9×9/10×10 回归记录。

## 后续（待主人决定）

- [OEIS_SUBMISSION.md](OEIS_SUBMISSION.md)：A271490 补 $a(18)=14$；A193838 的 $a(15)$ 下界从 18 提到 19。
- 可选：写一篇短 note（方法 + 覆盖证书）投 arXiv/Zenodo。
