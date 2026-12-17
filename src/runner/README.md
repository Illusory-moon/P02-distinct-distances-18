# P02 长时间搜索调度器（断点续跑 + 可停止）

给 `search_engine.cpp`（`mask` 模式）套一层**分片调度 + 台账 + 断点续跑**的外壳。
目标：18×18、k=15 的穷尽搜索要跑好几天，所以必须能停、能续、能证明"没有漏跑"。

所有数字只来自台账（`state/ledger.jsonl`），界面/上报不自己算。

---

## 0. 三条命令先跑起来

```bat
启动.bat                                   :: 双击即可（GUI）
```

```bash
python build_worker.py                     # 编译引擎 → build/worker.exe（已存在可跳过）
python runner.py --run                     # 无界面跑，Ctrl+C 停止并保存断点
python runner.py --snapshot                # 看台账汇总
python runner.py --check                   # 覆盖检查（找空洞）
```

改并发/分片上限：编辑 `state/config.json`，或在命令行加 `--workers 6 --cap 500000000`。

---

## 1. 引擎的切片语义（实测，不是猜的）

`search_engine.cpp` 的 `visit()` 里只有两行切片逻辑：

```cpp
int slice = depth == 1 ? first_index : depth == 2 ? second_index : -1;
int begin = slice < 0 ? 0 : slice;
int end   = slice < 0 ? count - need : std::min(slice, count - need);
for (int i = begin; i <= end; ++i) { ... }
```

由此得到三条硬事实（`probe_semantics.py` 可复现）：

| 事实 | 实测证据（`mask 18 15`） |
|---|---|
| `rank1/rank2` 是**该层候选列表里的序号**，不是全点编号 | `rank1=40,rank2=65` 只跑 9,073,189 个节点的子树 |
| 合法序号是**前缀** `[0, count-need]`；`count` 依赖前缀 | `rank1=150` 可行、`rank1=300` 已无工作、`rank1=320` 真越界 |
| 越界时循环体一次都不执行 ⇒ 极便宜的"空签名" | `rank1=320` → `nodes=1, depth=[0,1,0,…]`，14 毫秒 |

`need = k - depth`，所以 k=15 时 depth-1 的合法上界是 `count₁-14`，depth-2 是 `count₂-13`。
**这两个 count 引擎不报告、也推不出**，只能靠"顺序探到空"来确定边界。

### 1.1 一个必须知道的坑：`mask` 剪枝伪装成越界

`mask` 模式在候选不足时会：

```cpp
if (std::popcount(live) < need-1) { ++mask_prunes; continue; }
```

被剪掉的那个序号，在单序号切片里产生的节点签名**和真越界一模一样**：

```
越界   : {"status":"exhausted","nodes":2,"depth_nodes":[0,1,1,0,...],"mask_prunes":0}
被剪枝 : {"status":"exhausted","nodes":2,"depth_nodes":[0,1,1,0,...],"mask_prunes":1}
```

如果把"签名相同"当越界处理，该分支会被提前封口，后面所有合法序号**静默丢失**。
9×9 上实测：会丢 **1011 个** `(rank1,rank2)` 组合，`depth_nodes[3]` 少 150
（分片求和 9545 vs 整跑 9695）。

区分判据：**`mask_prunes == 0` 才是真越界**。所以本调度器把状态分成三类：

| 归一状态 | 含义 | 枚举动作 |
|---|---|---|
| `exhausted` | 有更深节点，真跑了活 | 记成交，继续下一个序号 |
| `pruned` | 序号在范围内，但该分支被 mask 剪掉（无工作） | 记成交（零工作量），**继续**下一个序号 |
| `empty` | 序号越界 | **停止**该层枚举（后面全是空的） |

---

## 2. 分片策略

**分片 = `(root, rank1, rank2)` 三元组，即引擎 depth-3 的单序号切片。**
每个分片就是一次：

```
worker.exe mask 18 15 <cap> <root> <rank1> <rank2>
```

枚举方式（"顺序探测"，没有猜测成分）：

```
for root in 0..(n-1)/2:                     # 18×18 时 0..8，这个范围引擎自己定义，已知
    for rank1 in 0, 1, 2, ...:
        先跑 (root, rank1, 0)
        若 empty@depth1 → 后面所有 rank1 都没工作，本 root 结束
        若 pruned@depth1 → 只有这一支被剪掉，rank1 += 1 继续
        否则 for rank2 in 0, 1, 2, ...:
                 跑 (root, rank1, rank2)
                 pruned@depth2 → 零工作，rank2 += 1 继续
                 empty@depth2  → 本 (root,rank1) 封口，rank1 += 1
                 exhausted/found → 记成交，rank2 += 1 继续
```

"某个 rank1 之后全空"这个结论**只在启动时按顺序证明**：重放台账时从 `rank1=0` 逐个往后走，
遇到第一个 `empty@depth1` 才认为后面全空并停止枚举。运行期不做"共享屏障跳过"，
因为并发下先跑到的探针可能提前封口，把还没开跑的合法分支跳过（每个分支自己探一次只要 ~14 ms，
不值得为省这点时间冒漏跑的风险）。9×9/10×10 的 `open=0` 就是这么来的。

**为什么没有"父分片已展开"这件事**：父分片 `(root, rank1, -1)` 会把整个分支一次跑完
（18×15 实测 `(0,0,*)=` 几亿节点），所以本调度器**从不真正跑父分片**去试探；
`(root, rank1, 0)` 本身就是第一个子分片，既是探针又是有效工作，一分节点都不浪费。
父分支的"已覆盖"是由它的子分片 + 封口探针共同证明的（见第 3 节）。

### 2.1 `cap` 与重试

`cap` = 单分片节点上限。分片返回 `capped` 时**不换分片**，而是放大 cap 重跑同一坐标：

```
500M → 2G → 8G → … → max_cap_nodes(32G) → 仍跑不完 → 记 toolarge（永久未成交，报警）
```

`capped` 的尝试**不计入覆盖**（它只说明"这次没跑完"），只进台账做成本审计。
小网格压力测试实测：cap=200 时出现 1584 次 capped 重试，
attempt 分布 `{1:15725, 2:1253, 3:323, 4:8}`，最终覆盖仍然精确闭合。

---

## 3. 覆盖证明（为什么"没有漏跑"）

记 `D_d` = 一次不切分的整跑在第 d 层的 `depth_nodes[d]`。

**引理 1（单序号切片是划分，不是抽样）**
由第 1 节代码：`slice=s` 且 `0 ≤ s ≤ count-need` 时 `begin=end=s`，循环恰好执行一次、且执行的就是第 s 个；
`slice=-1` 时执行 `0..count-need` 全部。故同一层的"单个序号"运行两两不相交，并集就是"不切分"的那次运行。

**引理 2（合法序号是前缀）**
合法范围是 `[0, count-need]`，`count`、`need` 固定 ⇒ 越界只可能发生在尾部 ⇒ 一旦越界，其后全部越界。

**引理 3（空签名的充分必要条件）**
在切片层 d：`depth_nodes[d]==1`、更深层全 0、且 `mask_prunes==0` ⟺ 该序号越界。
- ⇒ 越界时循环体不执行，不可能产生更深节点，也不可能剪枝；
- ⇐ 序号在范围内时循环体执行，要么调用 `visit(d+1)`（更深 ≥1），要么 `++mask_prunes; continue`（剪枝 ≥1）。二者都不符合"更深全 0 且无剪枝"。

**引理 4（顺序探测的面恰好等于整个分支）**
固定 `(root, rank1)`：`rank2` 从 0 递增，`pruned` 继续、`empty` 停止。
由引理 2 停止位置 `j₀ = count₂-need₂+1`，`0..j₀-1` 是全部合法序号，且每个都被跑成
`exhausted/found/pruned` 之一（引理 3 保证不会有"漏跑的空档"）。
故该分支的分片集合 = 不切分时该分支会遍历的 depth-2 分支集合。
`rank1` 层同理（`empty@depth1` 之后全空，`pruned@depth1` 只跳过那一支）。

**引理 5（失败的分片不冒充覆盖）**
`capped / partial / error / toolarge` 一律不计入成交，也不计入节点总数 ⇒ 一次半途而废的跑
永远不会被当成"已覆盖"。

**结论** 所有成交分片两两不相交（引理 1），并集 = 整棵树（引理 4 归纳 + 引理 5）。
因此它们在 depth ≥ 3 的节点计数**逐层相加恰好等于整跑**。可机械复核（见第 6 节），
实测完全相等（9×9 与 10×10 的每个 depth 都对上）。

> 唯一的重叠是"入口节点"：每个分片都会各记一次 `depth_nodes[1]` 和 `depth_nodes[2]`。
> 所以对账时要减掉这两项：
> `Σ(nodes − depth_nodes[1] − depth_nodes[2]) == 整跑的同式`。
> 每片多算 2 个节点，18×15 全量约 9~13 万片（估计）⇒ 多算 ~20 万，对 2.96e12 是 1e-7 量级。

---

## 4. 台账格式（`state/ledger.jsonl`）

一行一个事件，append + `os.fsync`。**最后一条同坐标事件算数**（last-wins），
所以重跑同一分片不会造成重复计数。

| 字段 | 说明 |
|---|---|
| `kind` | `shard` / `solution` / `run_start` / `run_end` / `task_error` |
| `root`,`r1`,`r2` | 分片坐标（引擎的 `root/rank1/rank2`，`-1` 表示不切分，本调度器不产生） |
| `status` | `exhausted`/`found`/`pruned`/`empty`/`capped`/`partial`/`error`/`toolarge` |
| `nodes` | 引擎报告的本次访问节点数 |
| `depth_nodes` | 引擎给的逐层计数（覆盖检查**只信它**，不信 `status`） |
| `mask_prunes` | 判定 `pruned` vs `empty` 的唯一依据 |
| `slice_depth` | 仅 `empty`/`pruned`：空在哪一层（1 或 2） |
| `cap`,`attempt` | 本次尝试的上限与第几次（cap 增长的审计线索） |
| `engine_seconds`,`wall_seconds` | 引擎自报耗时 / 外层墙钟 |
| `partial_nodes`,`partial_wall_seconds`,`progress_reports` | 仅 `partial`：停止时抓到的引擎进度 |
| `epoch`,`ts` | 时间戳（`epoch` 用于算速率） |
| `argv`,`worker`,`pid` | 可复现该分片的完整命令 |

`state/` 目录：

```
state/
├─ ledger.jsonl        # 唯一真相（append + fsync）
├─ config.json         # n/k/worker 路径/并发/mode/cap/估计节点数（可手改）
├─ progress.json       # 每 5 分钟刷新的缓存，可由台账完整重建
├─ solutions/          # 每个 k=15 解：<key>.json + <key>.verify.txt（verify.py 输出）
├─ runner.lock         # 单实例锁（含 PID，崩溃残留会被自动识别）
└─ tmp/                # worker 的 stderr 临时文件（解析完即删）
```

解文件格式与 `verify.py` 契约一致：
`{"grid_size":18,"max_size":15,"source":"…","points":[[x,y],…]}`，
落盘后立刻跑 `python verify.py <json> --cross-check`，把 PASS/FAIL 原文存进 `.verify.txt`
并写进台账 `solution` 事件（`verify_exit` 字段）。

---

## 5. 恢复语义（断电/强杀/点停止之后）

启动时重放台账，`last-wins` 得到每个坐标的当前状态，然后**只重跑没成交的**：

| 台账里的状态 | 重启后 |
|---|---|
| `exhausted` / `found` / `pruned` | **跳过**（已完成；`run_start` 事件里记 `terminal_shards_skipped`） |
| `empty` | 跳过（它是封口探针，不是工作） |
| `capped` | 用放大后的 cap 重跑（`attempt+1`） |
| `partial` | **重跑整个分片**（引擎不能从中间续跑） |
| `error` | 重试，连续 3 次失败则留在 frontier 并报警 |
| `toolarge` | 不动，报警（需人工决定 cap） |

**`partial_nodes` 的语义**：它记的是"停止瞬间引擎最后一次 progress 报告"。
引擎的进度上报条件是 `nodes & 0x3fffff == 0 && 距上次 ≥ 10 分钟`，所以：
- 跑不满 10 分钟的分片被停掉时，`partial_nodes` 恒为 **0**（实测 18×15 跑 12 秒后停止：`partial_nodes=0`）；
- 它**不计入** `nodes_done`（避免续跑后重复计数），也不作为续跑起点。

**为什么不会双计**：`nodes_done = Σ 成交分片的 nodes`，而 `partial/capped` 都不是成交，
同一坐标被重跑时最后一条事件覆盖前一条（last-wins）。
实测（`test_resume.py`，单次运行，具体数字随停止时机浮动）：
A 强杀前 709 个成交分片 → 续跑后这 709 个每个**只有一条**成交记录，
`terminal_shards_skipped == 709`，最终 `Σ核心 == 1,020,049`（与整跑相等）、`COVERAGE OK`；
C1 点停止时 699 片 / 217,990 节点 → 续跑后 1,050,524 节点、`violations=0 holes=0 open=0`。

**断电安全**：每次 append 都是 `write + fsync`；读侧只消费到最后一个换行，
半行会被留到下次（坏行计数 `ledger_bad_lines`）。`progress.json` 是缓存，删了会自动重建。

---

## 6. 怎么验证"没有覆盖空洞"

三条命令，任一条都能独立抓问题：

```bash
python runner.py --check     # 逐 (root,rank1) 核对：空洞/违规/未完成；OK 时打印 COVERAGE OK
python test_coverage.py      # 与"整跑"逐 depth 对账（需要小网格）
python test_resume.py        # 强杀/无台账/停止 三种恢复路径
```

`--check` 的输出含义：

- `holes`：某 `(root,rank1)` 已经封口，但 `0..j₀-1` 里还有分片没成交 ⇒ **真覆盖洞**（不该出现）；
- `violations`：台账自相矛盾（`j₀` 之后还有成交、`rank1` 已判空但更深处还有成交、枚举到上界未收敛）；
- `open`：还在 frontier 里没跑完 ⇒ 不是错，只是没跑完。

对账用的等式（`test_coverage.py` 里断言）：

```python
Σ(nodes − depth_nodes[1] − depth_nodes[2]) over 成交分片  ==  整跑同式
Σ depth_nodes[d] over 成交分片                            ==  整跑 depth_nodes[d]   for d ≥ 3
```

实测（n=9,k=9，`mask`，cap=4000）：

```
整跑          : nodes=277605  depth=[0,5,340,9695,80340,160425,26765,35,0,0]
分片 10721 片  : Σ核心=277260 == 277260     depth3..9 逐层 == 9695/80340/160425/26765/35
覆盖检查       : violations=0 holes=0 open=0
```

n=10,k=10（cap=200 压力版）：整跑 1,020,484 / Σ核心 1,020,049 **== 1,020,049**，
15,245 个成交分片、1584 次 capped 重试之后依然精确相等。

---

## 7. 已知限制（如实列出）

1. **单个 depth-3 分片不可中断**。引擎只有两个切片参数（depth-1、depth-2），没有第三个，
   所以 `(root,rank1,rank2)` 是原子单位。实测 18×15 的 `(0,0,0)` 跑到 3 亿节点（227 秒）仍没结束，
   估算 >10 亿节点 ≈ 单核 12 分钟。这是"停止键可能丢几~十几分钟工作"的唯一原因。
   缓解：`cap` 增长重试；若 `toolarge` 报警，需要人工决定是否接受一个超长分片。
2. **停止会丢掉 in-flight 分片的工作**（引擎无法从中间续跑）。
   台账会留下 `partial_wall_seconds` 作为"确实跑过"的证据，但节点数不并入总数。
3. **`partial_nodes` 经常是 0**：引擎只在 `nodes` 是 4,194,304 的倍数**且**距上次报告 ≥10 分钟时
   才往 stderr 打一行 progress。这是引擎行为，不是调度器漏记。
4. **`found` 分片不完整**：引擎一找到解就 `return`，该分片的子树没跑完。
   对 k=15 来说找到解就是目标，但**不能**把这个分片记成 exhausted（台账记 `found`）。
5. **负载不均衡在分支粒度**：一个 `(root,rank1)` 分支的所有 `rank2` 由同一个 worker 顺序跑，
   尾部可能有一个分支（分钟级）的不均衡；总量几天，影响可忽略。
6. **`rank_probe_bound = n²-2`**（18×18 → 322）只是防呆上界；真正的边界由空签名判定。
   若某分支枚举到上界仍未收敛，`--check` 会报 violation 而不是假装覆盖。
7. **小网格的"速率"没有参考价值**：每分片要付一次进程启动 + `Grid` 建表（18×18 约 14 ms、9×9 约 3 ms），
   在小网格上这部分主导墙钟。18×15 的真实吞吐见下：
   `mask` 6 进程 ≈ **6.85M 节点/秒**，单核 ≈ 1.32M 节点/秒，树估计 2.96e12 ⇒ **约 5 天**。
8. **台账会变大**：按 n=10 实测比例外推，18×15 约 9~13 万片（估计），按每行 ~600 字节算约 55~80 MB。
   每行都 fsync，写入频率是"每分片一次"（~秒级），不是每节点，不会拖慢搜索。

---

## 8. 无界面模式

```bash
python runner.py --run                                   # 用 state/config.json
python runner.py --run --state D:\p02-demo --n 10 --k 10 \
       --cap 200 --workers 4 --estimate 1020484          # 小网格，参数全部可覆盖
python runner.py --snapshot [--state …]                  # 只读汇总
python runner.py --check   [--state …]                   # 只读覆盖检查
```

`--run` 是前台阻塞的，`Ctrl+C` = `request_stop()`（同 GUI 的停止按钮）：
终止 worker → 把 in-flight 分片记 `partial` → 写 `run_end` + `progress.json` → 退出。

GUI 调用的稳定接口（`Runner` 类）：

```python
runner = Runner(state_dir, overrides)   # overrides 可省
runner.start()          # 幂等；有台账则续跑，没有就从 0 开始；被占用会抛异常
runner.request_stop()   # 请求停止（不阻塞），完成状态见 snapshot()["status"]
runner.snapshot()       # dict：nodes_done / percent / solutions / coverage / rate / eta …
```

`snapshot()` 只读台账，可以在任意时刻调用（GUI 每次刷新都这么取数）。

---

## 9. 文件清单

| 文件 | 作用 |
|---|---|
| `runner.py` | 调度核心 + CLI（台账、分片、并发、停止、续跑、`snapshot()`） |
| `gui.py` | tkinter 界面（断点续跑 / 停止并保存断点 / 立即刷新 / 30 分钟自动刷新） |
| `启动.bat` | 双击启动 GUI（纯 ASCII） |
| `build_worker.py` | 用 vswhere + vcvars64 + cl 编译 `build/worker.exe` |
| `test_coverage.py` | 正确性测试：分片求和 == 整跑（含 cap 压力、解落盘+验证） |
| `test_resume.py` | 恢复测试：强杀 / 无台账 / 停止 |
| `probe_semantics.py` | 切片语义的实测探针（第 1 节证据的来源） |
| `shot_idle.png`,`shot_running.png` | GUI 实拍（有断点待续 / 运行中） |

界面关闭策略：**选"自动停止并保存断点"，但先弹一次确认**（`是` → 终止 worker、写台账、退出；
`否` → 什么都不做，继续跑）。这样既能防误关，又不会把几天的工作变成一次"未完成分片"。

---

## 10. 一句话总结覆盖性

> 引擎的 depth-3 单序号切片两两不相交（引理 1）；
> 用"顺序探测 + 空签名终止"能把每层的合法前缀一个不漏地走完（引理 2/3/4）；
> 失败的分片永不冒充覆盖（引理 5）。
> 于是"所有成交分片的节点数之和 == 整跑节点数"——这条等式就是没有空洞的机械证明，
> 而且它已经被 `test_coverage.py` 在小网格上逐 depth 验证过。
