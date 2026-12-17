# OEIS 提交草稿（待主人决定是否投）

## 1. A271490（主条目）

- 现状：数据止于 `a(17)=13`（2026-07 版）。
- 建议新增：`a(18)=14`。
- 建议 comment（英文，OEIS 习惯）：
  ```
  a(18) = 14. Exhaustive backtracking search over the 18 X 18 grid modulo
  translation and reflection (9 symmetry-reduced anchors) rules out all
  15-point subsets; a 14-point witness is
  {(0,4),(0,11),(1,0),(2,1),(6,8),(6,13),(10,3),(12,14),(14,1),(15,17),(17,2),(17,8),(17,16),(17,17)}.
  Search: 2,996,439,457,703 nodes, 407,698 audited shards; code and ledger
  available on request.
  ```

## 2. A193838（主条目，逆序列）

- 现状：`a(15) to a(18)` 只有上界 `20, 22, 24, 27`（Kamenetsky 2021 / Cariboni 2022）。
- 由 $a(18)=14$ 推得：**15 个两两距离互异的点放不进 $18\times18$** ⇒ `a(15) >= 19`。
- 建议 comment：
  ```
  a(15) >= 19: no 15-point subset of the 18 X 18 grid has all pairwise
  squared distances distinct (exhaustive search, see A271490).
  Together with the known upper bound a(15) <= 20 this leaves a(15) in {19, 20}.
  ```

## 3. 提交前自查

- [x] 数字来自本鱼独立复核的台账与验证输出；
- [x] 14 点构造可 `verify.py --cross-check` 复现；
- [ ] 主人拍板后在 OEIS 账号下提交；
- [ ] 附上 runner 覆盖检查输出文件。
