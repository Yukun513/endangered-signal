# 最新交接摘要（HANDOFF）

> 本文件仅保留**最新一期**交接摘要。每次任务结束必须更新本文件，历史交接记录永久保存在 `agent/logs/SESSION_LOG.md`，不得丢失。

- **上一位 Agent**：WorkBuddy
- **交接日期**：2026-12-23
- **对应 Session ID**：`20261223-WorkBuddy-001`（承接 `20261223-Antigravity-002`）
- **工作分支**：`main`
- **前序 Commit**：`70e8546`（业务与架构修复）、`1a012bb`（04 表回测增强与 `agent/` 主文档）、`8899da3`（`.gitignore` 放行 `agent/logs/`）、`8d268d8`（README 同步与根 README 脱敏）
- **本轮代码 Commit**：`90ab105`
- **本轮文档 Commit**：`0c8c137`（记忆文档）、`f31a965`（回填真实 Commit ID）、`f57ccf8`（补同步 `DATA_DICTIONARY.md`）
- **远端 main 最新**：`f57ccf8`
- **是否已推送**：是（`origin/main`，经 SSH 通道推送成功）

---

## 一、本轮完成了什么

本轮为**第二轮独立复现式审查**。与第一轮的区别在于：每一项缺陷都先构造最小复现样例、实测确认其真实存在，修复后再用同一样例验证行为变化，未确认的不写入缺陷清单。

1. **查数编排器（ISS-113）**：`extract_json` 只跑一次 `raw_decode` 命中不了、跑多次又取最内层，导致 `select` 明明成功却因 `run_id` 丢失报「解析 run_id 失败」并中断当天批次；`cmd_start` 未处理 `already_ran_today`，同日被人重跑会再发一批，突破 ≤20 家/日 硬约束。已改为「排除被包含的嵌套区间后取最后一个」，并补齐 `already_ran_today`/`skipped`/`no_work` 三个分支（exit 0、不写 state）。
2. **03 归档闭环（ISS-114）**：`archive_plan` 遇「企业已在 03 表」只记录 `skipped` 不产出 `deletes`，`archive_gate` 见 `creates=[]` 直接判 `done`。后果是这类注销/吊销企业的 01 主表记录**永远不会被删除**，却每周日志显示「归档成功」，主表持续膨胀且这些僵尸行仍在参与打分与排名。已让 `skipped` 同步产出 `deletes`（`reused_archive=True`），闸门纳入 `deletes` 判据。
3. **司法三态（ISS-115，P0）**：`parse_judicial` 只要命中任一项就返回字典，缺失项在后续被补 0。实测 `执x0；终x0；失x0；限x0`（真查清、确无记录）与 `执x0；终缺失；失缺失；限缺失`（只查到一项）**风险分完全相同（37.71）且双双通过零司法门槛**——即「没查清」被当成「很干净」，直接违反 `BUSINESS_LOGIC.md` 反复强调的三态不可合并。已新增四项齐全判据（`judicial_coverage` / `judicial_item_count`），主榜门槛与集团判据同步收紧。
4. **回测正负样本对齐（ISS-116）**：`evaluate_event` 支持 USCC 或企业名双路匹配，但 `run_backtest` 的正样本键只用单一 `entity_key()`。当事件带 USCC、旧快照只有名称时，同一实体既被判为「提前预警命中」，又以 `NAME:...` 身份落入负样本池——合成样例精确率被算成 0.5（正确应为 1.0）。已改为多键对齐并按「名称→USCC」映射合并跨期分母。
5. **快照 Point-in-Time（ISS-117）**：三处并列。`--as-of` 回补历史快照仍读最新账本（未来标签泄漏）；周报发出后快照重读实时 01 表（快照≠已发周报）；自动路径只写不校验。已分别收敛为带 `as_of` 上限的账本读取、优先使用冻结 records、写入后 `verify_sample()` 回读。
6. **测试可信度（ISS-118）**：这是本轮最值得记录的一项——**此前标称「离线」的周报测试实测会调用真实 `lark-cli`**，因为注入的 `process_runner` 只覆盖周报主链路、没覆盖 snapshot writer；同时 CI 只跑 `test_offline.py` 与 `test_weekly_local.py`，`test_orchestrate.py` 和 `test_snapshot.py` 从未进过 CI，恰好把编排器与回测这两个本次修出缺陷的模块漏在门外。已建立显式注入点 + 模块级兜底守卫，实测 `record-batch-create` 痕迹为 0。
7. **回归与文档**：全量 254 项测试（253 pass / 1 skip / 0 fail）；同步更新 SESSION_LOG / ISSUE_LOG / DECISION_LOG / DECISIONS / TEST_STATUS / CURRENT_STATUS / KNOWN_ISSUES / ARCHITECTURE / BUSINESS_LOGIC 九份文档。

---

## 二、修改与新增文件

| 文件 | 变更类型 | 变更摘要 |
|---|---|---|
| `query/orchestrate.py` | 修改 | `extract_json` 改为嵌套区间过滤取末；`cmd_start` 处理 `already_ran_today`/`skipped`/`no_work` |
| `query/spool/core.py` | 修改 | `archive_plan` 的 `already_in_archive` 分支同步产出 `deletes`；`archive_gate` 纳入 `deletes` 判据 |
| `query/spool/executor.py` | 修改 | `archive_write_command` 支持仅删无建推进 `archived`；`archive_purge_command` 容忍缺失回读文件并放行 `reused_archive`；`_archive_gate_for` 不再把裸 `archived` 判 done |
| `weekly/snapshot/scoring.py` | 修改 | 新增 `JUDICIAL_KEYS` 与 `judicial_coverage()`；`risk_score` 要求四项齐全才认定「查过为零」 |
| `weekly/weekly_local.py` | 修改 | 新增 `JUDICIAL_COUNT_KEYS`/`judicial_item_count()`；收紧 `is_known_zero_judicial` 与集团 `_judicial_known`；新增 `_frozen_report_input()`；`_snapshot_after_send` 支持 `records`/`writer_module` 注入与 `verify_sample` 回读；`execute_weekly` 支持 `snapshot_writer` |
| `weekly/snapshot/backtest.py` | 修改 | 新增 `entity_keys()` 多键对齐；`run_backtest` 正负样本统一多键并按名称→USCC 合并分母 |
| `weekly/snapshot/run.py` | 修改 | 账本读取收敛为 `_latest_ledger_field(field, as_of=...)`，跳过 `issue_date > as_of` |
| `ops/consistency_check.py` | 修改 | 匹配串改由 `CONSISTENCY_TOKEN_PATTERNS` 注入、排除自身、未配置时明确输出「未扫描」 |
| `.gitlab-ci.yml` | 修改 | 两个 Python 作业改 `-p 'test_*.py'`；移除 JS 作业 `allow_failure` |
| `query/tests/test_offline.py` | 修改 | +2 项（已归档仍须删 01；闸门保持 pending 直到 purge） |
| `query/tests/test_orchestrate.py` | 修改 | +5 项（嵌套 JSON、already_ran_today、no_work 等） |
| `weekly/tests/test_snapshot.py` | 修改 | +7 项（部分司法缺失 ×2、USCC 错配、跨期去重、账本 as_of ×2） |
| `weekly/tests/test_weekly_local.py` | 修改 | 新增 `OfflineSnapshotWriter` 与模块级 `_install_offline_guard()`；重写 `test_failure_never_raises` |
| `agent/logs/SESSION_LOG.md` | 追加 | Session `20261223-WorkBuddy-001` 全 12 节 |
| `agent/logs/ISSUE_LOG.md` | 追加 | ISS-113 ~ ISS-118 完整排查过程 |
| `agent/logs/DECISION_LOG.md` | 追加 | DEC-012 ~ DEC-015 |
| `agent/DECISIONS.md` | 修改 | 新增 4 行决策索引 |
| `agent/TEST_STATUS.md` | 重写 | 254 项基线 + 测试隔离实测 + 方法论教训 |
| `agent/CURRENT_STATUS.md` | 修改 | 模块状态、最近完成任务、下一步计划 |
| `agent/KNOWN_ISSUES.md` | 修改 | 关闭 ISS-113~118，修正 ISS-005 说明 |
| `agent/ARCHITECTURE.md` | 修改 | 调度流程图、模块接口速查、测试命令与 IO 隔离机制 |
| `agent/BUSINESS_LOGIC.md` | 修改 | 三态四项齐全判据、归档闭环三态语义、PIT 铁律 5-7 条 |

---

## 三、当前项目真实状态

- **已验证（实际运行通过）**：`compileall` 全通过；**254 项自动化测试**（query Python 61 + query JS 18 + weekly/snapshot/backtest 175）中 **253 通过、1 联网前提跳过、0 失败**；周报 `--dry-run offline` 与 `ops/reconcile.py --status`、`ops/consistency_check.py` 均 exit 0。测试隔离已实测：周报测试发往真实快照通道的 `record-batch-create` 痕迹为 **0**。
- **仅静态检查**：`.gitlab-ci.yml` 的修改（远端流水线需在一次真实 push 后才会执行，本机无法验证 GitLab Runner 行为）。
- **无法验证（原因）**：本容器无真实 `state/runtime.json`、无 `lark-cli` 登录态、无 Chrome DevTools MCP 登录态，因此 01/03/04 表的在线读写、真实企查查采集、以及归档批量的真实规模冲击均未实测。

---

## 四、遗留问题与未完成事项

1. **【P0 · 安全】公开仓库既有 21 个旧文件仍含真实 Base/Table ID、`open_id`、租户域名、内网 GitLab 域名或本机用户名**（`ISS-001`）。本轮**未处理**——这类批量改写旧文档属于不可逆操作，且涉及是否重写 git 历史、是否先转私有仓库的取舍，必须由用户拍板，Agent 不应擅自执行。
2. **【P0 · 在线验收】本轮有 5 处行为变更尚未在真实环境跑过**，其中 ISS-114 与 ISS-115 会改变生产数据与榜单结果，上线前必须在生产机验证（详见下节）。
3. **【P1 · 回测实盘】** `backtest.py` 仍缺真实川渝破产事件真值清单与多期线上 04 表快照积累，当前只有合成样例验证。
4. **【P2 · 架构收敛】** 4 套重复 `lark-cli` 封装未收口；`weekly_local.py` 仍约 3,890 行；两份 JS 采集脚本仍重复提取 `companyDetail`。

---

## 五、下一位 Agent 优先事项

1. **先做在线只读验收，不要直接跑 `--execute`**。按下列顺序，每一项都先只读：
   - `python3 ops/consistency_check.py`（先配置 `CONSISTENCY_TOKEN_PATTERNS` 拿到真实命中清单，作为 `ISS-001` 处置依据）；
   - `weekly_local.py --dry-run online`，**重点比对**本轮收紧零司法判据后，进入观察区的企业数量变化——判据收紧后观察区只会**减少**（司法四项不全的企业不再被误判为零司法，回到主榜候选），减少的数量即生产数据中「司法四项不全」的规模，需向业务方解释而非当作回归失败；
   - `snapshot/run.py --dry-run` 与 `snapshot/run.py --as-of <历史期> --dry-run`，确认 PIT 上限生效；
   - `archive-plan` 只读预检，**重点量化 01/03 名称交集规模**：这批就是历史「已在 03 但 01 未删」的遗留企业，本轮修复后下次归档会批量删除，需提前评估对主表池量的冲击再决定是否分批执行。
2. **推进业务待决项落地**（需先向用户确认，不要擅自拍板）：查数节奏；双源交叉命中但零司法企业是否放行主榜（注意名单可能因判据收紧而变化，需重新统计）；是否建真值清单启动实盘回测；`laowu`/`zc`/`dongjie` 是否接入表 01。
3. **推进架构精简**：统一 `common/lark.py` 网关（确认 `weekly_local` 读表 `--as user` → `--as bot`）、拆分 `weekly_local.py` 的 XML 渲染与构图子模块、清理一次性历史脚本。
4. **方法论提醒（本轮最大教训）**：判断「测试是否真的离线」不能看测试名或注释，要看**有没有真实副作用痕迹**。本轮就是靠「统计 `record-batch-create` 调用次数」才发现标称离线的测试在打真实接口。后续新增任何带外部 IO 的测试，都应沿用这种「副作用计数」验证法，而不是只断言返回值。

---

## 六、需要用户确认的事项

1. 公开仓库 21 个既有旧文件中的真实 Base/Table/OpenID/内网域名如何处置（批量脱敏 vs 转私有仓库 vs 旋转凭据）？
2. 本轮收紧「司法四项齐全」判据后，原先因司法字段不全而被误判为「零司法」、放在观察区的企业，会移出观察区、重新参与主榜排序——这是**修正了此前的误判**，但会改变榜单结果。是否接受？还是需要先出一份「受影响企业清单」再做灰度切换？
3. 归档闭环修复后，历史「已在 03 但 01 未删」的企业会在下次归档时被集中清理。是否要分批执行（例如每批 ≤20 家）以控制主表池量的下降速度？
4. 「票交所 + 欠税」双源但零司法的企业，是继续留在观察区还是放行主榜？
5. 查数任务节奏最终定为每天还是每 3 天？同日周报 `--r2` 重跑时 04 表是否自动 `--replace`？
6. 是否准备一份近 6–12 个月川渝已进入破产审查/预重整的企业清单（含首次公开裁定日），用于启动 04 表实盘回测？
