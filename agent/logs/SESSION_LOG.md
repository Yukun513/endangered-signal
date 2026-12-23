# 永久开发日志（SESSION_LOG）

> **铁律：本文件严格只允许追加（append-only），严禁删除或覆盖任何历史 Session 记录。**
> 若历史记录有误，请以新条目或显式 `[更正]` 标注补充。归档索引：当前无归档文件。

---

## Session ID: 20261223-Antigravity-001

- Agent：Antigravity
- 开始时间：2026-12-23T01:26:00Z
- 结束时间：2026-12-23T01:58:00Z
- 工作分支：`main`
- 对应任务：全仓库破产预重整业务逻辑审查、04 表历史回测专项审查、代码架构审查与修复，以及在 GitHub 建立 `agent/` 多 Agent 共享记忆与永久交接日志体系
- 工作状态：已完成离线开发、验证与文档建设，准备最终提交并推送至 GitHub `main`

### 一、本次任务目标

1. 从破产预重整业务角度审查数据来源、数据处理、双分制评分、数据流向与 04 表历史回测能力，并修复硬逻辑漏洞。
2. 从工程架构角度排查线上故障、重复代码、硬编码路径与配置问题，实施稳健重构并保持向后兼容。
3. 在仓库根目录建立 `agent/` 多 Agent 共享记忆中枢与永久追加日志规范，确保未来任意 AI Agent（Claude Code、DSH、WorkBuddy、Antigravity 等）仅凭 GitHub 仓库即可无缝接手并持续维护。

### 二、实际执行内容

1. **现状核查与安全扫描**：检查 Git 状态、阅读全量核心文档与源码（`query/`、`weekly/`、`weekly/snapshot/`、`ops/`），在 380 家真实快照样本上跑定量诊断，并扫描公开仓库中 22 个含真实标识残留的既有旧文件。
2. **第一阶段业务与架构修复（Commit `70e8546`，已推送 `main`）**：
   - 修复 `query/spool/core.py` 的 `ARCHIVE_TABLE_ID` 坏占位符、`executor.py` 漏导入 `LarkProcessError`、`查核日期` 写回缺年份、`build_summary` 司法权重倒置、`orchestrate.py` 归档闸门误判、`cli.py` 与 `ops/*.py` Windows 绝对路径硬编码；
   - 修复 `weekly/snapshot/scoring.py` 中 `risk_score` 三态单调性倒挂与风险/机会不正交、司法权重矛盾、`parse_judicial` 分隔符缺失、`classify_source` 漏判票交所、`days_since` 跨年丢年份与 `opp_score` 绕过 `9999+亿` 封顶保护；
   - 修复 `weekly/weekly_local.py` 中 `bankruptcy_count` 取历史最早值、`in_target_region` 分公司正则误截「股份」、双分制 `group_strong` 60d 衰减掉队、`_select_lineup` 裁集团破坏 3 新面孔配额，并同步附录 A 文案；
   - 抽出 `common/runtime.py`（键级唯一占位符）、`executor._write_and_verify_one` 与 `weekly_local._select_lineup`，新增 11 项回归测试。
3. **第二阶段 04 表专项回测增强与 `agent/` 记忆中枢建设（本轮追加提交）**：
   - 升级 `weekly/snapshot/core.py`：透传 `统一社会信用代码`、支持集团名反标 `是否进周报名单`、在 `构成明细` 结构化冻结 Point-in-Time 状态（综合分/来源/窗口/信号日/查核日/破产申请/欠税/交叉源），新增 `parse_detail_snapshot()` 与 `OPTIONAL_BACKTEST_FIELDS`；
   - 打通 `weekly/weekly_local.py`（账本落盘 `watch_keys` + `_watch_from_ledger`）与 `weekly/snapshot/run.py`（`latest_watch`），激活表 04 `是否在观察区` 勾选框；
   - 新增 `weekly/snapshot/backtest.py` 纯标准库防未来信息泄漏回测引擎及完整单元测试；
   - 在仓库根目录创建完整 `agent/` 目录（9 份核心记忆文档 + `handoff/` 2 份 + `logs/` 4 份与 `archive/`），确保零敏感信息复制。

### 三、修改文件

| 文件 | 修改内容 | 修改原因 |
|---|---|---|
| `common/__init__.py`, `common/runtime.py` | 新增跨层统一运行时配置与键级唯一占位符 | 消除 3 处复制粘贴，解决表 01 与表 03 占位符碰撞 |
| `query/spool/runtime.py`, `weekly/runtime.py` | 改为委托 `common.runtime` 的薄兼容层 | 单一事实源并保持既有导入路径兼容 |
| `query/spool/core.py` | `ARCHIVE_TABLE_ID` 接回 `_RT["tbl_archive"]`；支持 `date_iso` 写完整 `查核日期`；修正 `build_summary` 司法权重 | 修复 03 归档线上失效、跨年日期失真与风险排序倒置 |
| `query/spool/executor.py` | 导入 `LarkProcessError`；传入 `run_date_iso`；抽出 `_write_and_verify_one`；清理重复导入 | 修复 `tolerate_missing` 崩溃、对齐 ISO 日期并消除 50+ 行重复写回代码 |
| `query/spool/lark_cli.py`, `query/spool/cli.py`, `query/orchestrate.py` | 适配 `is_placeholder`；`DEFAULT_WORKDIR` 改相对路径；收窄 `ARCHIVE_HINTS` | 跨平台可用，避免普通通知失败误触发归档 |
| `ops/reconcile.py`, `ops/consistency_check.py` | 支持 `MIANTUAN_SCHEDULE_JSON` 环境变量、缺失文件优雅降级、修正返回类型、复用 `common.runtime` | 解除 Windows 路径硬编码与无文件崩溃 |
| `weekly/snapshot/scoring.py` | 重构 `risk_score` 单调正交公式；统一 `J_W`；兼容 `[xX×]`；修复 `classify_source`、`days_since`；`opp_score` 补 `9999+亿` 封顶压制 | 修复业务评分倒挂、双计线索、票交所降权与城投封顶满分漏洞 |
| `weekly/snapshot/core.py` | 透传 `统一社会信用代码`；支持集团反标与观察区标记；`构成明细` 冻结 Point-in-Time 字段；新增 `parse_detail_snapshot` | 使表 04 在兼容现有 21 列前提下支持无泄漏历史状态还原 |
| `weekly/snapshot/run.py` | 新增 `latest_watch()` 并传入 `watch_names` | 激活独立快照脚本的 `是否在观察区` 字段 |
| `weekly/snapshot/backtest.py` | 新增防未来信息泄漏历史回测引擎 | 量化真正提前预警、事后匹配、泄漏排查、Lead Time 与 Lift |
| `weekly/weekly_local.py` | 修复 `bankruptcy_count`、`in_target_region`、`group_strong`、`_select_lineup`；账本落盘 `watch_keys` 并传给快照；同步附录 A | 修复核心业务漏洞、降低 `build_report` 复杂度并打通 04 观察区 |
| `query/tests/test_offline.py`, `query/tests/test_orchestrate.py`, `weekly/tests/test_snapshot.py`, `weekly/tests/test_weekly_local.py` | 累计新增 13 项业务、架构与 04 表回测回归测试 | 锁死全部已修复红线 |
| `agent/**` | 新建 15 个共享记忆、交接与永久日志文件 | 建立跨 Agent 共享记忆中枢与永久开发日志规范 |

### 四、业务逻辑变化

1. **风险分模型**：由三分支不等指数 + 混入财产线索数，调整为统一严格单调正交公式 `base^0.60 × js_eff^0.40`，彻底消除「未查/全0 高于有司法记录」倒挂；司法权重统一为 `失3.0/终2.5/执1.5/限0.5`。
2. **机会分封顶保护**：免费页 `≥1000 亿` 且备注含 `页面/9999` 的记录保守压至 `10.0` 亿（与周报附录 F 一致）。
3. **破产申请与地域/集团规则**：破产申请改取最新一次查核值；分公司正则修复「股份」误截断；双分制集团强信号准入不再仅依赖旧 60d 衰减。
4. **04 表回测机制**：在不破坏现有 21 列的前提下，冻结当期完整 Point-in-Time 状态并激活 `是否在观察区` 与 `统一社会信用代码`，新增防未来信息泄漏回测评估框架。

### 五、技术架构变化

1. 新增跨层包 `common/runtime.py` 作为基础设施配置单一事实源，采用键级唯一占位符。
2. `query/spool/executor.py` 抽出 `_write_and_verify_one`，`weekly/weekly_local.py` 抽出 `_select_lineup`。
3. 新增 `weekly/snapshot/backtest.py` 与根目录 `agent/` 共享记忆体系。

### 六、测试与验证

- `python3 -X utf8 -m compileall -q common ops query weekly`：通过（0 语法错误）。
- `python3 -X utf8 -m unittest discover -s query/tests`：**54/54 通过**。
- `node --test query/tests/test_qcc_scripts.js`：**18/18 通过**。
- `cd weekly && python3 -X utf8 -m unittest discover -s tests`：**165 通过 / 1 跳过 / 0 失败**（总 166 项；仅 `test_existing_batch_is_not_rewritten` 因无真实表 04 配置跳过）。
- 周报离线 dry-run（`synthetic_pool.json`）与 `ops/reconcile.py --status`：均退出码 `0`。
- 380 家真实快照样本离线回放：验证 `9999+亿` 封顶企业机会分由 `100.0` 降至 `47.49`。
- **未验证项**：真实飞书 Base 01/03/04 在线读写、Chrome MCP 实时企查查抓取、Windows 生产机真实面团 `schedule.json` 对账、以及真实川渝破产事件集实盘回测。

### 七、发现的问题

- 发现公开仓库既有 22 个旧文档/旧脚本/测试输出残留真实飞书/内网标识（`ISS-001`，P0 风险）。
- 发现并记录 04 表缺少真实破产事件集（`ISS-002`）、表 01 缺乏主动增量源（`ISS-003`）、城投公益资产未降权（`ISS-004`）、票交所+欠税双源与零司法门槛冲突（`ISS-005`）、衰减时钟口径分歧（`ISS-006`）、欠薪/抵押字段未入库（`ISS-007`）、待复核永久跳过损耗（`ISS-008`）、4 套 `lark-cli` 封装未统一（`ISS-009`）等问题。

### 八、已解决的问题

- 解决 `ISS-101` ~ `ISS-112` 共 12 项高危业务与代码缺陷（全部详见 `agent/logs/ISSUE_LOG.md`）。

### 九、尚未完成的事项

1. 既有 22 个旧文件的敏感标识脱敏清理（需用户确认处置方式）。
2. 在 Windows 生产机配置真实 `state/runtime.json` 后的在线只读验收。
3. 真实川渝破产事件真值清单建立与 04 表实盘回测运行。
4. 第二阶段架构精简：`common/lark.py` 统一网关、`weekly_local.py` 进一步模块拆分、JS 提取统一与历史脚本归档。

### 十、重要决策

- 记录 `DEC-008`（双分制单调正交重构与封顶保护）、`DEC-009`（04 表兼容 21 列的 Point-in-Time 冻结与防泄漏回测）、`DEC-010`（统一 `common/runtime.py` 键级唯一占位符）、`DEC-011`（建立 `agent/` 多 Agent 共享记忆与永久日志规范）。

### 十一、Git 状态

- Commit ID：
  - `70e8546`：第一阶段业务与代码架构修复（已推送 `origin/main`）
  - `1a012bb`：04 表回测增强与 `agent/` 核心共享记忆文档（已推送 `origin/main`）
  - 本次补充提交：`.gitignore` 放行 `!agent/logs/` 与 `!agent/logs/**` 并将永久日志体系（`SESSION_LOG.md`/`DECISION_LOG.md`/`ISSUE_LOG.md`/`archive/`）完整入库推送
- 是否提交：是
- 是否推送：是（推送至 `origin/main`）
- 未提交修改：无（工作区干净）

### 十二、下一步建议

1. 优先请用户确认 `ISS-001`（公开仓库既有旧文件脱敏）及 4 项业务待决口径（查数节奏、欠税+票交所双源零司法放行、欠薪/抵押字段接入、真实破产正样本清单）。
2. 在生产机拉取最新 `main` 跑在线 dry-run 与 `archive-plan` 验收。
3. 进入第二阶段架构收敛（统一 `common/lark.py`、继续拆分 `weekly_local.py`）。

---

## Session ID: 20261223-Antigravity-002

- Agent：Antigravity
- 开始时间：2026-12-23T02:00:00Z
- 结束时间：2026-12-23T02:02:00Z
- 工作分支：`main`
- 对应任务：同步更新根目录 `README.md` 与 `weekly/snapshot/README.md`，使其与最新架构、04 表回测能力、238 项测试基线及 `agent/` 多 Agent 共享记忆中枢完全一致，并移除根 `README.md` 残留的真实 Base/Table ID
- 工作状态：已完成并推送至 `origin/main`

### 一、本次任务目标

同步更新项目入口文档 `README.md` 与 `weekly/snapshot/README.md`，消除过时描述与硬编码标识。

### 二、实际执行内容

1. 重写根 `README.md`：移除硬编码真实 Base Token 与 Table ID，改引 `runtime.example.json` / `state/runtime.json`；补充 `agent/` 共享记忆中枢、`common/`、`query/orchestrate.py`、`weekly/snapshot/`（含 `backtest.py`）与 `ops/` 说明；更新离线测试命令与 238 项测试基线；说明 `.gitignore` 放行 `agent/logs/`。
2. 更新 `weekly/snapshot/README.md`：更正“线上周报仍用旧公式”的过时表述，补充单调正交风险分、9999+ 封顶压制、Point-in-Time 明细冻结、`watch_keys` 观察区透传、`统一社会信用代码` 与 `backtest.py` 说明。
3. 更新 `agent/KNOWN_ISSUES.md`（`ISS-001` 剩余 21 个旧文件）与 `agent/handoff/HANDOFF.md`。

### 三、修改文件

| 文件 | 修改内容 | 修改原因 |
|---|---|---|
| `README.md` | 同步最新目录、架构、238 项测试、`agent/` 入口并去除硬编码 Base/Table ID | 保证项目总览与当前代码一致且无敏感标识残留 |
| `weekly/snapshot/README.md` | 同步双分制切换、Point-in-Time 冻结、观察区标记与 `backtest.py` 说明 | 消除过时文档漂移 |
| `agent/KNOWN_ISSUES.md`, `agent/handoff/HANDOFF.md`, `agent/logs/SESSION_LOG.md` | 同步 `ISS-001` 计数、最新交接与追加本轮日志 | 遵守 `agent/README.md` 永久日志规范 |

### 四、业务逻辑变化

无（纯文档同步与根 `README.md` 脱敏）。

### 五、技术架构变化

无。

### 六、测试与验证

- 验证根 `README.md` 与 `weekly/snapshot/README.md` 零真实敏感标识残留；验证 `README.md` 所列测试命令基线与实测一致（238 项全绿）。

### 七、发现的问题

无新增问题。

### 八、已解决的问题

- 清理了根 `README.md` 中硬编码的真实 Base/Table ID（`ISS-001` 剩余 21 个旧文件待用户确认处置）。

### 九、尚未完成的事项

同 `20261223-Antigravity-001`（其余 21 个旧文件脱敏、生产机在线只读验收、真实破产正样本清单与二期架构收敛）。

### 十、重要决策

无新增架构/业务决策。

### 十一、Git 状态

- Commit ID：基于 `8899da3` 追加本轮文档同步提交（提交并推送至 `origin/main`）
- 是否提交：是
- 是否推送：是
- 未提交修改：无

### 十二、下一步建议

同 `agent/handoff/HANDOFF.md`。

---

## Session ID: 20261223-WorkBuddy-001

- Agent：WorkBuddy（DeepSeek-V4.1-Flash）
- 开始时间：2026-12-23T02:10:00Z
- 结束时间：2026-12-23T02:29:00Z
- 工作分支：`main`
- 对应任务：对 `main@8d268d8` 执行第二轮独立代码审查，复现并修复 6 组高危缺陷（编排器、归档闭环、司法三态、回测对齐、快照 Point-in-Time、测试隔离），补齐 CI 覆盖与敏感扫描器可靠性
- 工作状态：已完成修复、全量离线测试与文档同步，准备提交推送

### 一、本次任务目标

上一轮（`20261223-Antigravity-001/002`）以「功能建设 + 文档同步」为主，声明 238 项测试全绿。本轮以**独立复现**为前提做对抗性审查：不以测试通过作为正确性证据，对评分、归档、编排、回测四条主链路逐条构造最小输入验证真实行为，并对无法复现的疑似问题明确排除。

### 二、实际执行内容

1. **建立审查基线**：`git clone` 后在本地核对 `main@8d268d8`、工作区干净，通读 `BUSINESS_LOGIC.md`、`ARCHITECTURE.md`、`DATA_DICTIONARY.md`、`KNOWN_ISSUES.md`、`TEST_STATUS.md`、`DECISIONS.md` 与 `query/`、`weekly/`、`ops/` 全部核心实现。
2. **最小样例复现（修复前真实输出）**：
   - `orchestrate.extract_json` 对含 `selection` 的 select 输出返回内层子对象（仅 `{"fresh_candidates":1,"records":[]}`），`run_id` 丢失。
   - `archive_plan` 在「企业名已在 03」时 `creates=[] deletes=[] skipped=[已归档]`，`archive_gate` 返回 `done`。
   - 司法标签 `执x0；终x缺失；失x缺失；限x缺失` 与四项全 0 **风险分完全相同（均 37.71）**，且均通过 `is_known_zero_judicial`。
   - 事件有 USCC、快照只有企业名时，回测 `negatives=2`、`negative_false_alarms=1`、`early_precision=0.5`（应为 1 正 1 负、1.0）。
3. **逐项修复**（详见「修改文件」表），并为每一项补回归测试。
4. **验证测试隔离**：确认周报测试不再产生任何发往真实 04 表的 `record-batch-create` 痕迹（修复前会调用本机 `lark-cli`）。
5. **同步记忆文档**：本日志、`CURRENT_STATUS.md`、`KNOWN_ISSUES.md`、`TEST_STATUS.md`、`handoff/HANDOFF.md`、`logs/DECISION_LOG.md`、`logs/ISSUE_LOG.md`、`DECISIONS.md`。

### 三、修改文件

| 文件 | 修改内容 | 修改原因 |
|---|---|---|
| `query/orchestrate.py` | `extract_json` 改为「排除被包含的嵌套子对象后取最后一个」；`cmd_start` 识别 `already_ran_today`/`skipped` 与 `no_work` | 修复 select 成功却报「解析 run_id 失败」；避免同日重复开批突破每日 ≤20 家上限 |
| `query/spool/core.py` | `archive_plan` 对 `already_in_archive` 同时产出 `deletes`（标 `reused_archive`）；`archive_gate` 纳入 `deletes` 判据 | 修复已完成归档的企业永远不从 01 主表删除、闸门却判 done 的闭环断裂 |
| `query/spool/executor.py` | `archive_write_command` 在 `creates` 为空但 `deletes` 非空时推进到 `archived`；`archive_purge_command` 容忍缺失的回读文件并放行 `reused_archive`；`_archive_gate_for` 不再把裸 `archived` 判为 done | 打通「全部已在 03」路径；修复 03 建好但 01 未删时提前放行通知 |
| `weekly/snapshot/scoring.py` | 新增 `JUDICIAL_KEYS`、`judicial_coverage`；`risk_score` 要求四项齐全才认定「查过为零」，缺项且已知计数为 0 归入未查 | 修复部分司法缺失被按全零计算，违反项目「三态不可合并」硬约束 |
| `weekly/weekly_local.py` | 新增 `JUDICIAL_COUNT_KEYS`、`judicial_item_count`；`is_known_zero_judicial` 与集团 `_judicial_known` 改为要求四项齐全；`_snapshot_after_send` 支持传入本期冻结输入与 `writer_module` 注入，并补 `verify_sample` 回读校验；新增 `_frozen_report_input`；`execute_weekly` 增加 `snapshot_writer` 参数 | 修复零司法门槛误放行；修复快照重读实时表导致与已发周报不一致；修复自动快照只建不验；提供测试隔离注入点 |
| `weekly/snapshot/backtest.py` | 新增 `entity_keys`（USCC + 名称双键）；`run_backtest` 正负样本统一多键对齐，并以名称→USCC 映射去重分母 | 修复同一企业在正负样本中被重复统计，精确率被系统性低估 |
| `weekly/snapshot/run.py` | `latest_lineup`/`latest_watch` 支持 `as_of` 限制，合并为 `_latest_ledger_field`；CLI 传入基准日 | 修复 `--as-of` 回补历史时读取最新账本造成的未来标签泄漏 |
| `ops/consistency_check.py` | `token_leaks` 改为从 `CONSISTENCY_TOKEN_PATTERNS` 读取模式、排除自身；未配置时明确输出「未扫描」 | 修复扫描器自匹配噪声与「空结果当干净」的假阴性 |
| `.gitlab-ci.yml` | query/weekly 两个作业改为 `-p 'test_*.py'`；移除 JS 作业的 `allow_failure: true` | 修复 `test_orchestrate.py` 与 `test_snapshot.py` 从未进 CI 的覆盖缺口 |
| `query/tests/test_offline.py` | 新增 2 项归档闭环回归 | 锁死「已在 03 仍须删 01」与闸门 pending 语义 |
| `query/tests/test_orchestrate.py` | 新增 5 项：嵌套 JSON 解析、平级取末、`already_ran_today` 不报错且不写 state、正常写 run_id、缺 run_id 仍失败 | 锁死编排器入口行为 |
| `weekly/tests/test_snapshot.py` | 模块头补 `backtest` 导入；新增 5 项：部分司法三态（两层）、USCC/名称错配不再计负样本、跨期实体去重、账本 `as_of` 限制 ×2 | 锁死三态、回测对齐与 Point-in-Time |
| `weekly/tests/test_weekly_local.py` | 新增 `OfflineSnapshotWriter` 与模块级 `_install_offline_guard()`；`test_failure_never_raises` 改用注入型故障 writer；接线断言随签名调整 | 使离线测试在任何机器上都不会触达真实 04 表 |

### 四、业务逻辑变化

1. **司法三态严格化**：零司法门槛与风险分同时要求「执行/终本/失信/限高」四项计数齐全。缺项且已知计数为 0 → 按「未查」处理（风险分档位由 0.12 提升至 0.18）；缺项但已知计数 >0 → 仍按有司法记录取已知下界，不因缺项降级。
2. **归档闭环补齐**：同名企业已在 03 时不再重建，但 01 记录必须删除；`archived` 状态不再等同于闭环，只有产生删除响应或计划中无待删项才判 done。
3. **回测样本对齐**：正样本与负样本统一使用 USCC 与标准化企业名双键；同一实体跨期（一期有 USCC、一期无）在分母中只计一次。精确率不再因键错配被低估。
4. **快照一致性**：周报发送后的 04 快照优先使用本期已冻结的 `records_*.json`，仅在缺失时回退实时表；写入后执行抽样回读校验。

### 五、技术架构变化

1. `_snapshot_after_send` 新增 `records` 与 `writer_module` 两个可注入参数，把「数据来源」与「IO 通道」从硬编码改为依赖注入；`execute_weekly` 透传 `snapshot_writer`。
2. `weekly/snapshot/run.py` 的账本读取由两套重复实现收敛为 `_latest_ledger_field`，并统一支持时间上限。
3. `orchestrate.extract_json` 由「覆盖式取末」改为「区间包含判定」，语义从「最后一个可解析对象」修正为「最外层且最靠后的对象」。

### 六、测试与验证

- `python -X utf8 -m compileall -q common ops query weekly`：通过（0 语法错误）。
- `python -X utf8 -m unittest discover -s query/tests -p 'test_*.py'`：**61/61 通过**（修复前 54 项；新增 7 项）。
- `node --test query/tests/test_qcc_scripts.js`：**18/18 通过**。
- `python -X utf8 -m unittest discover -s weekly/tests -p 'test_*.py'`：**175 项，174 通过 / 1 跳过 / 0 失败**（修复前 166 项；新增 9 项）。
- 合计 **254 项自动化测试，253 通过，1 跳过，0 失败**（修复前基线 238 项）。
- 周报离线 dry-run（`synthetic_pool.json`，`--as-of 2026-11-26T16:00:00+08:00`）：退出码 0，正常出稿。
- `ops/reconcile.py --status`（无 schedule 配置）：退出码 0，输出「对账: 无异常」。
- `ops/consistency_check.py`：退出码 0，正确输出「未设置 CONSISTENCY_TOKEN_PATTERNS，本次未执行敏感标识扫描（不等于已清零）」。
- **测试隔离实测**：周报测试转发到真实快照通道的 `record-batch-create` 痕迹计数为 **0**（修复前存在真实 `lark-cli` 调用）。
- **未验证项**（与上一轮相同，本轮未推进）：真实飞书 Base 01/03/04 在线读写、Chrome MCP 实时企查查抓取、Windows 生产机 `schedule.json` 对账、真实川渝破产事件集实盘回测。

### 七、发现的问题

新增并已修复（详见 `agent/logs/ISSUE_LOG.md` `ISS-113` ~ `ISS-118`）：

1. `ISS-113` 编排器 `extract_json` 取最内层对象，select 成功后报解析失败。
2. `ISS-114` 企业已在 03 时 01 不生成删除计划，且闸门误判 done。
3. `ISS-115` 部分司法缺失被按全零计算，违反三态硬约束。
4. `ISS-116` 回测正负样本键错配，精确率被系统性低估。
5. `ISS-117` 快照存在未来标签泄漏与「快照≠周报」不一致，自动路径缺回读校验。
6. `ISS-118` 周报离线测试实测会调用真实 `lark-cli`；CI 漏跑两个测试文件；敏感扫描器自匹配。

**经复现后排除的疑似问题**：曾有假设认为「母公司名含川渝、分公司在外省」会被地域闸门误放行。实测 `重庆某建设集团有限公司北京分公司`、`四川某投资有限公司上海分公司`、`福建某建设有限公司武隆分公司` 三种输入均被正确判定，故不列为缺陷。

### 八、已解决的问题

- 关闭 `ISS-113` ~ `ISS-118` 共 6 项高危缺陷。
- 修复 `ISS-009` 相关路径中的一处具体表现：快照通道现已可注入，测试不再依赖真实 CLI。

### 九、尚未完成的事项

1. `ISS-001`（公开仓库旧文件敏感标识残留，上一轮记录剩余 21 个）**本轮未处理**，仍需用户确认处置方式。
2. 生产机在线只读验收（周报 `--dry-run online`、`snapshot/run.py --dry-run`、`archive-plan`）。
3. 真实川渝破产事件真值清单与 04 表实盘回测。
4. 二期架构收敛：统一 `common/lark.py` 网关、继续拆分 `weekly_local.py`（现约 3,890 行）。
5. `--allow-second-batch` 仍可绕过「每日 ≤20 家」；本轮仅让编排器正确识别跳过信号，未移除该开关，待业务确认。

### 十、重要决策

- 追加 `DEC-012`：司法三态完整性判据统一为「四项计数齐全」，两层共用同一语义。
- 追加 `DEC-013`：归档「已在 03」必须同时删 01，`archived` 不等于闭环。
- 追加 `DEC-014`：回测实体对齐统一使用多键集合（USCC + 名称），并以映射去重分母。
- 追加 `DEC-015`：快照数据源优先本期冻结输入，且离线测试必须可注入 IO 通道。

### 十一、Git 状态

- 基线 Commit：`8d268d8`（`main`，与 `origin/main` 一致）
- 本轮代码提交：`90ab105`（提交信息 `fix: 修复编排器/归档闭环/司法三态/回测对齐/快照 PIT 五组高危缺陷并隔离测试 IO`，13 个文件，+681/−93）
- 本轮文档提交：`0c8c137`（记忆文档）、`f31a965`（回填真实 Commit ID）、`f57ccf8`（补同步 `DATA_DICTIONARY.md`）
- 远端 `origin/main` 最新：`f57ccf8`
- 是否提交：是
- 是否推送：是（经 SSH 通道推送成功；HTTPS 通道因本机代理 7890 端口关闭、环境代理 502 而不可用，改用 `git@github.com` SSH 地址推送后经 GitHub API 复核分支 SHA 一致）
- 未提交修改：无

### 十二、下一步建议

1. `ISS-001` 仍需用户明确处置方式（脱敏 / 转私有 / 旋转凭据），为当前唯一 P0。
2. 在生产机执行三项只读预检，重点验证 03 归档表 ID 与 04 观察区字段在线可用。
3. 建立真实破产事件真值清单，用 `backtest.py` 跑首轮实盘回测，验证本轮精确率修复的实际影响幅度。
4. 请业务确认 `--allow-second-batch` 是否保留；若保留，建议加显式二次确认与告警。

---

## Session 20261223-Antigravity-003（复核 WorkBuddy 第二轮修复）

- **结论**：WorkBuddy 的 ISS-113~118 修复方向正确；复核发现并修复以下遗留：
  1. 生产机/CI（有 `runtime.json`）上 `test_existing_batch_is_not_rewritten` 必挂 → 改为注入离线替身，彻底离线。
  2. 归档闭环：`archive-plan` 在「企业已在 03」时提示下一步为 `archive-write`；无事可做时 `archive-write` 直接标 `archive_done`、`archive-purge` 重复调用为无操作；闸门在通知后重跑以删除响应为准；待归档家数按新建/待删并集去重。
  3. 周报负债列：司法四项不全时缺项显示「缺失」，不再显示为 0 或「现存无执行中案件」。
  4. 回测：名称→信用代码映射同时从事件清单学习，更名企业不再算成两家；同一代码多曾用名逐一比对。
  5. 自动快照按当天 00:00 计衰减，与手动回补一致。
  6. `consistency_check.py` 找不到调度配置时跳过而非判漂移。
  7. 文档：更正 HANDOFF 中「收紧判据后观察区会增加」的反向表述（实际只会减少）；DATA_DICTIONARY 司法三态口径与代码对齐。
- **验证**：query 64/64、weekly 177/177（0 跳过）、JS 18/18；带 runtime.json 的模拟生产环境下 weekly 全通过；consistency_check exit 0。
