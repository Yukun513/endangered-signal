# 当前项目状态（CURRENT_STATUS）

- **最后更新**：2026-12-23（第二轮独立审查后）
- **维护 Agent**：WorkBuddy（Session `20261223-WorkBuddy-001`）
- **当前阶段**：核心业务逻辑与主链路缺陷修复完成（两轮）；已进入「架构持续精简 + 真实破产事件回测样本积累」阶段。

---

## 一、功能模块状态总览

| 模块 / 能力 | 状态 | 说明与验证界限 |
|---|---|---|
| 查数层采集与限频（`query/qcc_*.js`） | **已实现（离线单测已验）** | 两请求模式、425 退避、412 频控/账号分型；18 项 Node.js 测试通过；真实浏览器在线采集需在本机 Chrome DevTools MCP 验证 |
| 查数层归一化、串行回读写回、编排器（`query/spool/`, `query/orchestrate.py`） | **已实现（离线单测已验）** | 已修复 `ARCHIVE_TABLE_ID` 坏占位符、`LarkProcessError` 漏导入、`查核日期` ISO 写入、风险 Top 权重与归档闸门误判；**本轮修复 `extract_json` 嵌套解析与 `already_ran_today`/`no_work` 处理**；61 项 Python 单测通过；在线写回需带真实 `state/runtime.json` 验收 |
| 03 表注销/吊销自动归档闭环 | **已修复逻辑缺陷，待在线验证** | **本轮修复「已在 03 仍须删 01」与 `archived` 误判闭环**；离线全流程单测覆盖完整建-验-删链路；需在真实 `state/runtime.json` 环境跑一次 `archive-plan` 确认在线可用，并量化生产 01/03 名称交集的历史遗留规模 |
| 双分制评分模型（`weekly/snapshot/scoring.py`） | **已实现（离线单测 + 380 样本验证）** | 已修复三态单调性倒挂、剥离财产线索数恢复正交、对齐司法权重、补齐封顶保护、修复 `classify_source` 与 `days_since`；**本轮修复「部分司法缺失被按全零计算」，新增 `judicial_coverage` 四项齐全判据**；全量离线单测通过 |
| 周报层排序、轮换、门槛、XML 渲染（`weekly/weekly_local.py`） | **已实现（离线单测 + dry-run 已验）** | 已修复 `bankruptcy_count` 取最新值、`in_target_region` 分公司正则、双分制 `group_strong`、`_select_lineup` 裁集团补位与 `watch_keys` 账本落盘；**本轮收紧零司法门槛与集团 `_judicial_known` 判据，并为快照 IO 增加注入点**；175 项周报/快照测试 174 通过、1 联网跳过 |
| 04 表 Point-in-Time 快照写入（`weekly/snapshot/core.py`, `run.py`, `writer.py`） | **已实现（离线已验，在线待验）** | 已补齐 `是否在观察区` 真实赋值、USCC 透传、集团成员上榜反标、`构成明细` 全要素冻结；**本轮修复 `--as-of` 回补读最新账本、快照重读实时表、自动路径缺回读校验三项** |
| 04 表防泄漏历史回测引擎（`weekly/snapshot/backtest.py`） | **已实现（离线仿真已验，缺真实事件集）** | 已实现 PIT 时间戳防泄漏校验、提前预警 vs 事后匹配分类、T-180/90/60/30 轨迹还原；**本轮修复 USCC/名称单键错配导致精确率被低估（合成样例 0.5 → 1.0），正负样本改多键对齐并去重分母**；尚缺真实川渝破产事件真值清单 |
| 跨层统一配置（`common/runtime.py`） | **已实现（已验）** | `query/spool/runtime.py`、`weekly/runtime.py`、`ops/reconcile.py` 统一复用，缺失配置返回键级唯一占位值 |
| 会话外对账与漂移检查（`ops/reconcile.py`, `ops/consistency_check.py`） | **部分实现（离线降级已验）** | 已解除 Windows 绝对路径硬编码并支持 `MIANTUAN_SCHEDULE_JSON`；**本轮修复敏感扫描器自匹配，改为需配置 `CONSISTENCY_TOKEN_PATTERNS` 才扫描、未配置时明确报「未扫描」**；真实本机 `schedule.json` 对账需在 Windows 生产机验证 |
| 统一 `common/lark.py` 网关与 `weekly_local.py` 模块拆分 | **未实现** | 计划中；当前 4 处 `lark-cli` 封装尚未收口，`weekly_local.py` 仍约 3,890 行 |
| 欠薪/抵押/经营异常字段接入评分与表 01 | **未实现** | `qcc_batch3_v2.js` 已抓取 `laowu`/`zc`/`dongjie`/`jyyc`，尚未落库与建模 |
| 主动增量信号源（破产网/法拍/月度票交所自动入池） | **未实现** | 当前表 01 386 家已查满进入存量回查，新企业需人工导入 |
| 公开仓库历史文档/测试样例敏感标识脱敏清理 | **未实现（P0 未处理）** | 上一轮记录剩余 21 个旧文件仍含真实基础设施标识或本机路径；**本轮未处理，仍需用户确认处置方式** |
| CI 测试覆盖完整性 | **已修复（待远端流水线验证）** | **本轮补齐 `test_orchestrate.py` 与 `test_snapshot.py` 的 CI 执行，移除 JS 作业 `allow_failure`**；本地全量已跑通，远端流水线首次运行结果待确认 |
| `agent/` 多 Agent 共享记忆与永久日志体系 | **已实现** | 完整目录、业务/架构/数据字典/状态/问题/测试/决策文档与永久追加日志均已建齐并填充真实内容 |

---

## 二、最近完成的任务（2026-12-23）

**第一轮（Session `20261223-Antigravity-001`，commit `70e8546`）**

1. 完成全仓库破产预重整业务与代码架构深度审查。
2. 修复 12+ 项高危业务与线上代码缺陷并推送 `main`。
3. 专项审查并升级 04 表回测能力：冻结 Point-in-Time 明细、激活 `是否在观察区`、支持 `统一社会信用代码`、新增防未来信息泄漏回测引擎 `weekly/snapshot/backtest.py` 及回归单测。
4. 建立 `agent/` 多 Agent 共享记忆中枢与永久交接日志体系。

**第二轮（Session `20261223-WorkBuddy-001`，本轮）**

5. 独立复现式复审：对全部关键链路先写最小复现样例确认缺陷存在，再修复，共确认并关闭 **6 项高危缺陷（ISS-113 ~ ISS-118）**，其中 1 项为 P0。
6. **查数编排器**：修复 `extract_json` 取最内层对象导致「select 成功却报解析 run_id 失败」；补齐 `already_ran_today`/`skipped`/`no_work` 分支，同日重跑不再破坏 ≤20 家/日 限额。
7. **归档闭环**：修复「企业已在 03 表则 01 主表永不删除、闸门却判 done」——注销/吊销企业此前会在主表长期残留并持续参与打分排名。
8. **司法三态（P0）**：修复「部分司法字段缺失被按全零计算」，新增四项齐全判据 `judicial_coverage` / `judicial_item_count`，同步收紧主榜零司法门槛与集团判据。
9. **回测精确率**：修复正负样本单键错配（USCC 与名称不同键导致同一实体重复计入正负两侧），合成样例精确率由 0.5 恢复至 1.0。
10. **快照 PIT**：修复 `--as-of` 回补读取最新账本、周报发后快照重读实时表、自动路径缺回读校验三项泄漏/不一致问题。
11. **测试可信度**：「离线」周报测试实测曾调用真实 `lark-cli`，已通过 `writer_module`/`snapshot_writer` 注入点 + `OfflineSnapshotWriter` 彻底隔离（实测 `record-batch-create` 痕迹 0）；CI 补齐 `test_orchestrate.py` 与 `test_snapshot.py` 执行并移除 JS `allow_failure`；敏感扫描器去除自匹配。
12. 全量回归：**254 项测试（253 通过 / 1 联网跳过 / 0 失败）**，compileall、周报 offline dry-run、`reconcile --status`、`consistency_check` 均 exit 0。

---

## 三、下一步优先计划（建议顺序）

1. **【P0 · 安全与上线前必做】清理公开仓库既有 21 个文件中的真实 Base/Table/OpenID/内网域名残留**（或确认是否应先转私有仓库 / 旋转凭据后再彻底脱敏）。本轮仍未处理，需用户明确处置方式；建议先跑 `CONSISTENCY_TOKEN_PATTERNS=... python3 ops/consistency_check.py` 产出实际命中清单再决定脱敏范围。
2. **【P0 · 在线验收】在 Windows 生产机拉取最新 `main`**，在真实 `state/runtime.json` 环境下依次执行：
   - `weekly_local.py --dry-run online`（验证双分制与门槛在真实数据上的分布，重点看本轮收紧后进入观察区的企业数量变化）；
   - `snapshot/run.py --dry-run` 与 `snapshot/run.py --as-of <历史期>`（验证快照 PIT 上限生效）；
   - `archive-plan` 只读预检（**重点**：量化生产 01/03 名称交集的遗留规模——这些是历史「已在 03 但 01 未删」的企业，本轮修复后下次归档会批量清理，需提前评估对主表池量的冲击）。
3. **【P1 · 业务待决】请业务负责人确认 4 项业务口径**：
   - 查数节奏统一（`FREQ=DAILY` vs 每 3 天）；
   - 「票交所 + 欠税」双源交叉命中但零司法的 15 家企业是否放行进榜单或置顶观察（注意：本轮收紧零司法判据后，其中部分企业可能因司法四项不齐而不再被判为「零司法」，需重新统计该名单）；
   - 是否建立真实川渝破产事件真值清单（`events.json` 或 05 表）以启动 `backtest.py` 实盘回测；
   - 是否将 `laowu`（劳动争议/欠薪）与 `zc`/`dongjie`（动产抵押/质押冻结）按可选字段接入表 01。
4. **【P2 · 架构收敛】** 抽离统一 `common/lark.py` 网关（消除 4 套重复封装并统一 `--as bot`）、进一步拆解 `weekly/weekly_local.py` 的 `render_xml` 与 `build_report`、归档历史一次性脚本。
