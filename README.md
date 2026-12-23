# 濒危企业信号监测（endangered-signal）

面向**破产预重整业务**的濒危企业风险信号监测、筛选与回测自动化系统：从公开渠道采集风险信号 → 写入飞书多维表格 Base（表 01 信号池 / 表 03 已出池归档）→ 每周四生成川渝可触达商机周报并私聊交付 → 只增不改冻结表 04 分数快照以支持无未来信息泄漏的历史破产回测。

本仓库仅收**代码、离线测试、脱敏样例与多 Agent 共享记忆文档**，不含任何运行状态、真实凭据或表 ID。

- 归属：恺斯辰资本（`cashcan-capital`）
- 运行时配置：复制 [`runtime.example.json`](runtime.example.json) 为 `state/runtime.json` 填入本机飞书 Base/Table/接收人标识（`state/` 在 `.gitignore` 中，永不入库）
- **多 AI Agent 共享记忆中枢**：[`agent/README.md`](agent/README.md)（任意新 Agent 如 Antigravity / Claude Code / DSH / WorkBuddy 接手项目时的唯一入口）

---

## 核心架构（双层严格读写分离）

```text
common/   共享基础 —— 统一运行时配置加载与键级唯一占位符（runtime.py）
query/    查数层   —— 企查查限频采集 → 确定性归一化 → dry-run → 串行写回表 01 & 逐 rid 回读 → 表 03 归档 → 私聊通知
weekly/   周报层   —— 只读表 01 → 双分制打分（风险×0.6+机会×0.4）+ 地域/司法/破产门槛 + 10 行轮换 → 飞书 XML 富文档 → 私聊交付 → 追加表 04 快照
ops/      运维层   —— 会话外对账（reconcile.py）、RRULE/凭据漂移检查（consistency_check.py）、每日备份
agent/    记忆中枢 —— 项目背景、业务逻辑、架构、数据字典、动态状态、已知问题、交接摘要与严格追加日志
```

两层职责严格分离：**只有查数层可以写表 01/03；周报层对表 01 严格只读**（仅下属 `weekly/snapshot/` 向表 04 追加只增不改快照），避免双写入路径。

### 整体流程示意

![整体流程示意](docs/flow.png)

> 实线为数据写入/业务流转；蓝虚线为周报层对表 01 严格只读；紫虚线为只读裁判集（仅用于离线回测，不参与打分）。完整现状方案：[**在线阅读版（Markdown）**](docs/信号检测系统_现状方案_v2.md) ｜ [**A4 打印版（PDF）**](docs/信号检测系统_现状方案_v2.pdf) ｜ [本地 HTML](docs/信号检测系统_现状方案_v2.html)。

---

## 目录一览

| 路径 | 内容 |
|---|---|
| [`agent/`](agent/README.md) | **多 AI Agent 共享记忆与永久交接中枢**（含标准接手提示词、`BUSINESS_LOGIC.md`、`ARCHITECTURE.md`、`DATA_DICTIONARY.md`、`CURRENT_STATUS.md`、`handoff/`、`logs/`） |
| `common/runtime.py` | 跨层共享运行时配置单一事实源（`state/runtime.json` 加载 + 键级唯一占位符） |
| `query/orchestrate.py` | 查数层确定性编排器（`start` / `finish` / `status`，自动补跑归档闭环，失败即告警） |
| `query/signal_pool.py` | 查数层统一入口，14 个子命令 `select → merge-banner → normalize → dry-run → write-one → write-rest → verify → archive-* → resume → notify/alert` |
| `query/spool/` | 查数层核心实现（`core.py` 字段与规则、`executor.py` 串行写回与归档执行、`lark_cli.py` fail-closed 网关、`cli.py` 命令面） |
| `query/qcc_*.js` | 浏览器端企查查采集脚本（两请求模式、限频休眠、412 频控/账号分型，配合 Chrome DevTools MCP） |
| `query/references/` | `runbook.md` 操作顺序、`field-mapping.md` 字段口径、`schedule_prompt.md` 定时任务原文、`online_acceptance.md` 在线验收 |
| `query/tests/` | 54 项 Python 单测 + 18 项 Node.js 浏览器脚本测试与 fixtures |
| `weekly/weekly_local.py` | 周报层确定性 runner（纯标准库）：双分制排序、川渝地域闸门、破产/零司法门槛、10 行新面孔轮换、XML 渲染、ledger 与锁 |
| `weekly/snapshot/` | 表 04 分数快照与历史回测（`scoring.py` 双分制公式真值、`core.py` Point-in-Time 冻结、`writer.py` 读写、`run.py` CLI、`backtest.py` 防未来信息泄漏回测引擎） |
| `weekly/tests/` | 166 项周报/快照/回测离线单测（含 revision 37 版式契约、双分制单调性、04 表防泄漏回测验证） |
| `weekly/fixtures/` | 合成用例、380 条脱敏结构快照样本、已核验 XML 样板 |
| `ops/` | 会话外对账 `reconcile.py`、漂移检查 `consistency_check.py`、备份脚本与浏览器连接器恢复文档 |

---

## 核心硬纪律

- **采集防风控**：企查查网页查询 **每日 ≤20 家**；查数节奏 **每天 09:30 一批，每批含复核 ≤20 家**，一天最多一批。
- **合规边界**：只使用普通账号权限内的公开信息；不绕过登录、验证码或反爬，不脚本化中登网。
- **对外口径**：对外不定性表述（不写「将破产 / 要爆雷」）；触达建议必须保留「触达前必核程序现状」；周报 **每周四 16:00** 出稿并私聊交付，**不自动发群**。
- **严格三态（缺失 ≠ 0）**：司法标签（执/终/失/限）、欠税公告数、破产申请数、预估价值严格区分 `None`（未查/缺失）、`0`（查过为零）、`>0`（有记录）；`9999+亿` 等免费页封顶估值写 `null/待评`，历史遗留封顶值在机会分中保守压至 10 亿。
- **防未来信息泄漏**：表 04 分数快照只增不改并冻结 Point-in-Time 状态，严禁用表 01 当前状态倒推历史做破产回测。

---

## 快速开始（全部离线、不触网、无外部写入）

### 1. 环境与语法全检

```bash
python3 -X utf8 -m compileall -q common ops query weekly
python3 -X utf8 query/signal_pool.py --help
```

### 2. 全量离线测试（共 238 项）

```bash
# 查数层 Python 单测（54 项）
python3 -X utf8 -m unittest discover -s query/tests -v

# 企查查浏览器采集脚本测试（18 项）
node --test query/tests/test_qcc_scripts.js

# 周报层 + 04 表快照 + 防泄漏回测单测（166 项）
cd weekly && python3 -X utf8 -m unittest discover -s tests -v
```

> 在启用了删除保护的 Windows agent 环境中运行单测时，请设置 `CODEBUDDY_SAFE_DELETE_ENABLED=0` 避免 `tearDown` 清理临时目录被拦截。

### 3. 周报离线 Dry-Run 与运维对账检查

```bash
cd weekly && python3 -X utf8 weekly_local.py --dry-run offline \
  --fixture fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00

python3 -X utf8 ops/reconcile.py --status
```

---

## 多 Agent 接手与协作规范

本项目在根目录维护独立的 [`agent/`](agent/README.md) 共享记忆中枢，确保更换 AI Agent 或开发环境后历史连续、可追溯：

- 新 Agent 接手请先阅读 [`agent/README.md`](agent/README.md) 并按序读取 `PROJECT_MEMORY.md`、`CURRENT_STATUS.md`、`handoff/HANDOFF.md` 及 `logs/SESSION_LOG.md`。
- 每次任务结束后必须追加 `agent/logs/SESSION_LOG.md`（严禁覆盖历史），并同步更新 `agent/handoff/HANDOFF.md` 与 `agent/CURRENT_STATUS.md`。
- 可直接复制给新 Agent 的标准接手提示词见 [`agent/README.md`](agent/README.md#七标准接手提示词直接复制给任意新-ai-agent)。

---

## 进版本库 / 不进版本库

- **入库**：代码（`common/`、`query/`、`weekly/`、`ops/`）、离线测试、脱敏 fixtures、`references/`、操作文档，以及多 Agent 记忆与日志（`agent/`，含 `.gitignore` 显式放行的 `agent/logs/`）。
- **不入库**（见 `.gitignore`）：`state/`、`runs/`、运行时 `logs/`、`reports/`、`dry-run/`、`tmpout.json`、`__pycache__` 以及任何凭据文件。Base token、Table ID、appSecret、PAT、cookie 一律写入本机 `state/runtime.json` 或系统凭据体系，绝不入库。

---

## 与技能包的关系

本仓库是全部业务与运维代码的主本。本机 DSH 技能包 `signal-pool-ops`、`signal-weekly-report` 提供运行口径与调度约束，其 `scripts/`、`tests/`、`references/` 内容与本仓库保持同源；修改代码请以本仓库为准，再同步回技能包运行目录。
