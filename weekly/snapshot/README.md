# 04·分数快照

把当期双分制结果冻结成可回测的历史。**01 → 04 唯一自动入口。**

## 为什么需要这张表

双分制（风险分 / 机会分）没有历史留痕时，只能证明「当期排名有区分度」，无法回答真正决定性问题：

> 上周排前 15 的，这周有几家真出事？

回测需要每一期都留下完整快照，且**只增不改**。此前 04 表有 21 个字段、0 行数据，全仓库零代码引用——设计好了但从未通电。

## 三种记录类型

由表内「记录类型」区分，同一张表承载三种粒度：

| 类型 | 每期行数 | 内容 |
|---|---|---|
| `明细` | 在池家数 | 每家一行：风险分 / 机会分 / 排名 / 在池天数 / 构成明细 / 是否进周报名单 |
| `摘要` | 1 | 在池总数 / 分数均值 / 中位数 / P25 / P75 / 零分家数 / 满分家数 |
| `缺口` | 0 或 1 | 本期算不出来的家数与原因 |

缺口行只在真有缺失时才写，没有就不留空行噪声。

## 用法

```powershell
# 预检：只算不写，看会不会写入以及名单读了谁
python -X utf8 weekly\snapshot\run.py --dry-run

# 正式写入
python -X utf8 weekly\snapshot\run.py --live

# 覆盖同批次（会先删后写）
python -X utf8 weekly\snapshot\run.py --live --replace

# 指定基准日
python -X utf8 weekly\snapshot\run.py --dry-run --as-of 2026-12-21

# 离线回归（不连网，用已抓的 ndjson）
python -X utf8 weekly\snapshot\run.py --dry-run --from-dump base_dump\t01.ndjson
```

批次号默认取基准日 `YYYYMMDD`。同一批次已存在时默认拒绝重写，避免把历史改掉。

## 口径约定（2026-12-21 用户定版）

- **综合分 = 0.6 × 风险分 + 0.4 × 机会分**，仅用于排序。风险权重更高，因为本金安全优先于单户收益。
- **机会分为空写 0，并在构成明细标注「无资产线索」**，不静默变 0。摘要里的「零分家数」会把这个数暴露出来。
- **基准日取 00:00 而非 23:59**。`days_since` 按自然日相减，取当天末尾会把「今天刚查核」算成已过 1 天，全库风险分被统一多衰减一天。实测 386 家中 68 家因此差 0.1~0.2 分。取 00:00 后与既有独立实现 386/386 完全一致。
- **上榜名单从周报账本读取**（`weekly/state/ledger/*.json` 的 `list_keys`，按 `issue_date` 取最新一期）。读不到就全部标 False，不猜。

## 与线上周报的关系

线上 `weekly_local.py` 用的是**旧公式综合分**（S/A/J 加权），而 04 表存的是**双分制**。两套并存，但 04 只存双分制，不混存。

### 自动触发（2026-12-22 接线）

`weekly_local.py` 的 `execute_weekly()` 在 `dm_sent` 之后调用 `_snapshot_after_send()`，自动追加当期快照。此前 04 建好却只有一期，缺的不是算法而是触发点。

三条保障：

| 保障 | 行为 | 原因 |
|---|---|---|
| 一次性运行不写 | `adhoc=True` 直接跳过 | 同一天连点两次「立即运行」不该产生两个批次 |
| 批次已存在不重写 | 返回 `skipped` | 幂等 |
| 故障不抛错 | 返回 `ok=False` 并打到 stderr | 周报已经发出去了，快照失败不能让它看起来失败 |

**adhoc 由调用点显式传入，绝不读 `ledger["preview"]`**。核查 9 个历史 adhoc 账本：`preview` 有 7 个是 `None`、1 个是 `False`、只有 1 个是 `True`。按账本字段判断，真实点「立即运行」时会写出一堆同日杂批次。调用点本来就握着 `adhoc` 布尔值，那个才是准的。

区分度对比（386 家）：

| 公式 | 综合分唯一取值 |
|---|---|
| 旧公式 | 9 种，56% 并列 6.7 |
| 双分制 | 335 种 |

旧公式排名实际由资产档决定，回测几乎无法区分高下，所以 04 表按双分制存。

## 踩过的坑（改代码前必读）

1. **`--limit` 上限 200**，01 表 386 家必须翻页。
2. **JSON 是列式返回**：`data.data` 是行数组、`data.fields` 是列名、`data.record_id_list` 是平行 rid 列表。按字段名索引，不能按位置硬编码。
3. **请求体不能内联 `--json`**：100 条明细会触发「命令行太长」（cmd 上限 8191 字符）。必须落盘用 `@file`。
4. **`@file` 必须是相对路径**：lark-cli 明确拒绝绝对路径（"relative path within current directory"）。
5. **临时目录锚定包目录，不用 `os.getcwd()`**：系统 temp 在 C 盘、项目在 D 盘时 `os.path.relpath` 会抛 `ValueError: path is on mount 'C:'`；而用 cwd 建目录则会在从他处调用时算出 `../..`，同样被 lark-cli 拒收。现在 `_SPOOL_DIR` 锚到 `weekly/`，**且 subprocess 一并钉 `cwd=_SPOOL_DIR`**——只改临时目录不改 cwd 是没用的，相对路径是相对子进程 cwd 算的。
6. **单次删除上限 200 条**：一期 388 行要分两批删，否则报 "record selection exceeds maximum limit of 200"。
7. **`+record-delete` 需要 `--yes`**：属于 high-risk-write。
8. **select 字段读回来是数组**（`['明细']`），比较前要用 `cell()` 归一。

## 测试

```powershell
$env:CODEBUDDY_SAFE_DELETE_ENABLED=0
python -X utf8 -m unittest weekly.tests.test_snapshot -v
```

24 个用例，覆盖：基准日取整点、在池天数、分位数插值、机会分缺省、排名稳定性、摘要统计、三种记录类型、字段自检（4 类错误）、列式还原、名单读取（含坏 JSON 跳过）、临时目录锚定与跨盘相对路径。

钩子另有 7 个用例在 `weekly/tests/test_weekly_local.py` 的 `SnapshotHookTests`。

`CODEBUDDY_SAFE_DELETE_ENABLED=0` 是必须的：沙箱的批量删除保护会拦 unittest 清理 tmpdir，导致 20+ 个假失败。
