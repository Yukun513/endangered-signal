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
