# 当前项目状态（CURRENT_STATUS）

- **最后更新**：2026-12-23
- **维护 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **当前阶段**：核心业务逻辑修复 + 04 表回测基础建设完成；已进入「架构持续精简 + 真实破产事件回测样本积累」阶段。

---

## 一、功能模块状态总览

| 模块 / 能力 | 状态 | 说明与验证界限 |
|---|---|---|
| 查数层采集与限频（`query/qcc_*.js`） | **已实现（离线单测已验）** | 两请求模式、425 退避、412 频控/账号分型；18 项 Node.js 测试通过；真实浏览器在线采集需在本机 Chrome DevTools MCP 验证 |
| 查数层归一化、串行回读写回、编排器（`query/spool/`, `query/orchestrate.py`） | **已实现（离线单测已验）** | 已修复 `ARCHIVE_TABLE_ID` 坏占位符、`LarkProcessError` 漏导入、`查核日期` ISO 写入、风险 Top 权重与归档闸门误判；54 项 Python 单测通过；在线写回需带真实 `state/runtime.json` 验收 |
| 03 表注销/吊销自动归档闭环 | **已修复、待在线验证** | 离线全流程单测通过；因此前 `ARCHIVE_TABLE_ID` 为坏占位符，需在配置真实 `state/runtime.json` 的本机环境跑一次 `archive-plan` 确认在线可用 |
| 双分制评分模型（`weekly/snapshot/scoring.py`） | **已实现（离线单测 + 380 样本验证）** | 已修复三态单调性倒挂、剥离财产线索数恢复正交、对齐司法权重、补齐 `9999+亿` 封顶保护、修复 `classify_source` 与 `days_since`；全量离线单测通过 |
| 周报层排序、轮换、门槛、XML 渲染（`weekly/weekly_local.py`） | **已实现（离线单测 + dry-run 已验）** | 已修复 `bankruptcy_count` 取最新值、`in_target_region` 分公司正则、双分制 `group_strong`、`_select_lineup` 裁集团补位与 `watch_keys` 账本落盘；166 项周报/快照测试 165 通过、1 联网跳过 |
| 04 表 Point-in-Time 快照写入（`weekly/snapshot/core.py`, `run.py`, `writer.py`） | **已实现（离线已验，在线待验）** | 已补齐 `是否在观察区` 真实赋值、`统一社会信用代码` 透传、集团成员上榜反标、`构成明细` Point-in-Time 全要素冻结；保持线上 21 字段 100% 兼容 |
| 04 表防泄漏历史回测引擎（`weekly/snapshot/backtest.py`） | **已实现（离线仿真已验，缺真实事件集）** | 已实现 Point-in-Time 时间戳防泄漏校验、提前预警 vs 事后匹配分类、T-180/90/60/30 轨迹还原、Recall/Precision/Lift/Lead Time 计算；尚缺真实川渝破产事件真值清单与多期线上 04 表快照积累 |
| 跨层统一配置（`common/runtime.py`） | **已实现（已验）** | `query/spool/runtime.py`、`weekly/runtime.py`、`ops/reconcile.py` 统一复用，缺失配置返回键级唯一占位值 |
| 会话外对账与漂移检查（`ops/reconcile.py`, `ops/consistency_check.py`） | **部分实现（离线降级已验）** | 已解除 Windows 绝对路径硬编码并支持 `MIANTUAN_SCHEDULE_JSON`；真实本机面团 `schedule.json` 对账需在 Windows 生产机运行验证 |
| 统一 `common/lark.py` 网关与 `weekly_local.py` 模块拆分 | **未实现** | 计划中；当前 4 处 `lark-cli` 封装尚未收口，`weekly_local.py` 仍约 3,770 行 |
| 欠薪/抵押/经营异常字段接入评分与表 01 | **未实现** | `qcc_batch3_v2.js` 已抓取 `laowu`/`zc`/`dongjie`/`jyyc`，尚未落库与建模 |
| 主动增量信号源（破产网/法拍/月度票交所自动入池） | **未实现** | 当前表 01 386 家已查满进入存量回查，新企业需人工导入 |
| 公开仓库历史文档/测试样例敏感标识脱敏清理 | **未实现（高优先风险）** | 经扫描，仓库既有 22 个旧文档/旧脚本/测试输出文件仍含真实基础设施标识或本机路径（详见 `KNOWN_ISSUES.md`） |
| `agent/` 多 Agent 共享记忆与永久日志体系 | **已实现** | 完整目录、业务/架构/数据字典/状态/问题/测试/决策文档与永久追加日志均已建齐并填充真实内容 |

---

## 二、最近完成的任务（2026-12-23）

1. 完成全仓库破产预重整业务与代码架构深度审查（Session `20261223-Antigravity-001`）。
2. 修复 12+ 项高危业务与线上代码缺陷并推送 `main`（commit `70e8546`）。
3. 专项审查并升级 04 表回测能力：冻结 Point-in-Time 明细、激活 `是否在观察区`、支持 `统一社会信用代码`、新增防未来信息泄漏回测引擎 `weekly/snapshot/backtest.py` 及回归单测。
4. 建立 `agent/` 多 Agent 共享记忆中枢与永久交接日志体系。

---

## 三、下一步优先计划（建议顺序）

1. **【P0 · 安全与上线前必做】清理公开仓库既有 22 个文件中的真实 Base/Table/OpenID/内网域名残留**（或确认是否应先转私有仓库 / 旋转凭据后再彻底脱敏）。
2. **【P0 · 在线验收】在 Windows 生产机拉取最新 `main`**，在真实 `state/runtime.json` 环境下执行：`weekly_local.py --dry-run online`、`snapshot/run.py --dry-run` 与 `archive-plan` 只读预检，验证 03 归档表 ID 与 04 观察区字段在线无误。
3. **【P1 · 业务待决】请业务负责人确认 4 项业务口径**：
   - 查数节奏统一（`FREQ=DAILY` vs 每 3 天）；
   - 「票交所 + 欠税」双源交叉命中但零司法的 15 家企业是否放行进榜单或置顶观察；
   - 是否建立真实川渝破产事件真值清单（`events.json` 或 05 表）以启动 `backtest.py` 实盘回测；
   - 是否将 `laowu`（劳动争议/欠薪）与 `zc`/`dongjie`（动产抵押/质押冻结）按可选字段接入表 01。
4. **【P2 · 架构收敛】** 抽离统一 `common/lark.py` 网关（消除 4 套重复封装并统一 `--as bot`）、进一步拆解 `weekly/weekly_local.py` 的 `render_xml` 与 `build_report`、归档历史一次性脚本。
