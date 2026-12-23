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

## 口径约定（2026-12-23 审计更新版）

- **综合分 = 0.6 × 风险分 + 0.4 × 机会分**，仅用于排序。风险权重更高，因为本金安全优先于单户收益。
- **严格单调正交的风险分**：`core = base^0.60 × js_eff^0.40`（剥离 `财产线索数`），`js_eff` 严格满足 `查过全0(0.12) < 未查(0.18) < 任意有司法(0.25+0.75·js)`；司法权重对齐破产实务 `失3.0/终2.5/执1.5/限0.5`；机会分对历史 `9999+亿` 免费页封顶值保守压至 10 亿。
- **机会分为空写 0，并在构成明细标注「无资产线索(机会分记0)」**，不静默变 0。摘要里的「零分家数」会把这个数暴露出来。
- **Point-in-Time 防泄漏冻结**：`构成明细` 结构化冻结当期 `综合分 / 来源 / 窗口状态 / 信号日 / 查核日 / 司法 / 线索 / 估值 / 破产申请 / 欠税 / 交叉源`，并透传 `统一社会信用代码`（防更名断链），供 `parse_detail_snapshot()` 与 `backtest.py` 还原破产前状态并拦截未来信息泄漏。
- **基准日取 00:00 而非 23:59**。`days_since` 按自然日相减，取当天末尾会把「今天刚查核」算成已过 1 天，取 00:00 后当天查核 = 0 天。
- **上榜名单与观察区均从周报账本读取**（`weekly/state/ledger/*.json` 的 `list_keys` 与 `watch_keys`，按 `issue_date` 取最新一期，支持用集团名如 `白盐系` 反标集团成员）。读不到就标 False，不猜。

## 与线上周报及历史回测的关系

线上 `weekly_local.py` 已默认切换至与 04 表完全一致的**双分制**（`WEEKLY_SCORING=legacy` 仅作回测对照组保留）。04 表只存双分制快照，绝不混存。

历史回测引擎见 [`backtest.py`](backtest.py)（`validate_point_in_time` / `evaluate_event` / `run_backtest`），强制要求 `快照日期 < 破产事件日期`、无未来时间戳倒挂且快照时未出现 `破产申请 > 0`，严格区分「真正提前预警」与「事后信息匹配」。

### 自动触发（2026-12-22 接线，12-23 补齐观察区透传）

`weekly_local.py` 的 `execute_weekly()` 在 `dm_sent` 之后调用 `_snapshot_after_send()`，自动追加当期快照（同步透传 `list_keys` 与 `watch_keys`）。

三条保障：

| 保障 | 行为 | 原因 |
|---|---|---|
| 一次性运行不写 | `adhoc=True` 直接跳过 | 同一天连点两次「立即运行」不该产生两个批次 |
| 批次已存在不重写 | 返回 `skipped` | 幂等 |
| 故障不抛错 | 返回 `ok=False` 并打到 stderr | 周报已经发出去了，快照失败不能让它看起来失败 |

**adhoc 由调用点显式传入，绝不读 `ledger["preview"]`**。核查 9 个历史 adhoc 账本：`preview` 有 7 个是 `None`、1 个是 `False`、只有 1 个是 `True`。调用点握着的 `adhoc` 布尔值才是准的。

## 踩过的坑（改代码前必读）

1. **`--limit` 上限 200**，01 表 386 家必须翻页。
2. **JSON 是列式返回**：`data.data` 是行数组、`data.fields` 是列名、`data.record_id_list` 是平行 rid 列表。按字段名索引，不能按位置硬编码。
3. **请求体不能内联 `--json`**：100 条明细会触发「命令行太长」（cmd 上限 8191 字符）。必须落盘用 `@file`。
4. **`@file` 必须是相对路径**：lark-cli 明确拒绝绝对路径（"relative path within current directory"）。
5. **临时目录锚定包目录，不用 `os.getcwd()`**：现在 `_SPOOL_DIR` 锚到 `weekly/`，**且 subprocess 一并钉 `cwd=_SPOOL_DIR`**。
6. **单次删除上限 200 条**：一期 388 行要分两批删。
7. **`+record-delete` 需要 `--yes`**：属于 high-risk-write。
8. **select 字段读回来是数组**（`['明细']`），比较前要用 `cell()` 归一。

## 测试

```bash
cd weekly && python3 -X utf8 -m unittest tests/test_snapshot.py -v
```

33 个快照与回测用例（全周报套件共 166 项），覆盖：基准日取整点、在池天数、分位数插值、机会分缺省、排名稳定性、摘要统计、三种记录类型、字段自检、列式还原、名单读取、集团成员反标、Point-in-Time 明细冻结与往返解析、`backtest.py` 防未来信息泄漏与提前预警分类、临时目录锚定与跨盘相对路径。

在启用删除保护的 Windows agent 环境中需设置 `CODEBUDDY_SAFE_DELETE_ENABLED=0`。
