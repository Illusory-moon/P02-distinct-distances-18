# P02 · 题目原文：$n\times n$ 格点中两两距离互异的最大子集，$n=18$

> 核对时间：**2026-12-08**。状态复核由总指挥完成，见 [atlas/status-log.md](../../atlas/status-log.md)。

## 一、原始条目（OEIS **A271490**，逐字摘录）

来源：<https://oeis.org/A271490>

> **A271490** — Size of largest subset of points of n X n grid such that no two points are at the same distance.
>
> Data: `1, 2, 3, 4, 5, 6, 7, 7, 8, 9, 10, 10, 11, 11, 12, 13, 13`
> Offset: 1
> Comment: Inverse function to A193838, which is the main entry for this problem.
> References: R. K. Guy, *Unsolved Problems in Number Theory*, 3rd ed., Springer, 2004, F2, 367–368.
> Links: P. Erdős and R. K. Guy, *Distinct distances between lattice points*, Elemente der Mathematik 25 (1970), 121–123.

- 对应主条目 [A193838](https://oeis.org/A193838)：`1,2,3,4,5,6,7,9,10,11,13,15,16,18,...`
  （"$n$ 个两两距离互异的点最少需要多大的正方形格点阵"）。
- 计数条目 [A335232](https://oeis.org/A335232)：最大子集的个数，16 项。

## 二、本题要解什么

记 \(a(n)\) 为 A271490 的第 \(n\) 项。当前公开数据止于

\[
a(17)=13,\qquad a(18)\ \text{未知}.
\]

**目标：确定 \(a(18)\)**，或至少推进它：

1. **下界**：在 \(18\times18\) 格点中构造出 14 个两两平方距离互异的点 ⇒ \(a(18)\ge 14\)
   （已知 \(a(18)\ge a(17)=13\)，因为 \(17\times17\) 可嵌入 \(18\times18\)）。
2. **上界**：排除 15 点、16 点……需要穷尽证明；计数上界很松（见下）。

## 三、已知事实

| 事实 | 值 | 来源 |
|---|---|---|
| 可用非零平方距离数 \(D_{18}\) | \(147\) | 独立枚举 \(\{a^2+b^2\}\)，\(0\le a,b\le17\) |
| 计数上界 | \(\binom{k}{2}\le 147\Rightarrow k\le 17\) | 组合计数（很松，不解决问题） |
| \(a(17)\) | \(13\) | OEIS A271490 |
| \(a(16)\) | \(13\) | OEIS A271490（16 与 17 都是 13） |
| 已知枚举极限 | $N\le16$ | [McPeak unique-distances](https://github.com/smcpeak/unique-distances)，\(N=15\) 耗时 151,780 s |

**难度判断**：朴素的逐点枚举在 \(N=16\) 就已经跑不动（McPeak 的表停在那里），
所以 \(18\times18\) 只能靠更强的约束传播/CP/SAT 或专门的剪枝，不能直接把 \(10\times10\) 的代码放大。

## 四、约定

- 距离一律用**平方距离**（整数比较，禁止浮点）。
- 点集是格点整数坐标，互不相同。
- "解"= 显式点集 + 验证脚本通过；"证明"= 穷尽搜索证书（脚本 + 节点数 + 日志）。
