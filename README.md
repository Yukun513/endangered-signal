# 濒危企业信号监测（endangered-signal）

面向预重整业务的濒危企业信号自动化：从公开渠道采集风险信号 → 写入飞书多维表格 Base →
每周四生成给业务负责人的商机周报。本仓库收两层的**代码与测试**，不含运行状态和凭据。

- 归属：恺斯辰资本（`cashcan-capital`）
- 运行时目录（本机）：`D:\qcc-work\signal-automation`
- 数据底座：飞书多维表格 Base `NtirbnCCTamOyusWDUJcfR3cnVc` / 表 `tblKTZrkVd89qgd6`

## 两层结构

```text
query/    查数层 —— 企查查采集 → 确定性归一化 → dry-run → 单条验证 → 串行写回 Base → 逐 rid 回读 → 私聊通知
weekly/   周报层 —— 只读 Base → 三轴排序与信号衰减 → 飞书 XML 富文档 → 灯泡私聊交付
```

两层职责严格分离：**只有查数层可以写 Base；周报层只读 Base**，避免双写入路径。

### 整体流程示意

![整体流程示意](docs/flow.png)

> 虚线表示周报层对 Base 只读；实线为数据写入/流转。

## 目录

| 路径 | 内容 |
|---|---|
| `query/signal_pool.py` | 查数层统一入口，子命令 `select → merge-banner → normalize → dry-run → write-one → write-rest → verify → resume → notify/alert` |
| `query/spool/` | 查数层核心实现（`core.py` 字段与规则、`executor.py` 执行器、`lark_cli.py` 中央 lark 网关、`cli.py` 命令面） |
| `query/qcc_*.js` | 浏览器端企查查采集脚本（配合 Chrome DevTools MCP 使用） |
| `query/references/` | `runbook.md` 操作顺序、`field-mapping.md` 字段口径、`schedule_prompt.md` 定时任务原文、`online_acceptance.md` 在线验收 |
| `query/tests/` | 离线测试、fixtures、历史证据 |
| `weekly/weekly_local.py` | 周报层确定性 runner（单文件、仅标准库）：排序、压缩、XML 渲染、ledger 与锁 |
| `weekly/status.ps1` | 运行状态只读速查 |
| `weekly/tests/` | 28 项离线测试（含 revision 37 版式契约）与一键验收脚本 |
| `weekly/fixtures/` | 合成用例、380 条历史快照样本、已核验 XML 样板 |

## 硬纪律

- 企查查网页查询 **每日 ≤20 家**（防风控）；查数节奏 **每 3 天 09:30 一批，每批含复核 ≤20 家**，一天最多一批。
- 周报 **每周四 16:00** 出稿并私聊交付，**不自动发群**。
- 只使用普通账号权限内的公开信息；不绕过登录、验证码或风控，不脚本化中登网。
- 对外不定性表述（不写「将破产 / 要爆雷」）；触达建议保留「触达前必核程序现状」。
- 缺字段不等于 0：司法执/终/失/限缺失写「缺失」并待复核；`9999+亿` 等封顶估值写 `null/待评`。

## 快速开始

查数层（离线查看命令面，不触网、不写 Base）：

```powershell
python -X utf8 query\signal_pool.py --help
```

查数层离线测试：

```powershell
python -X utf8 -m unittest discover -s query\tests -p test_offline.py -v
node --test query\tests\test_qcc_scripts.js
```

周报层离线测试与 dry-run：

```powershell
Set-Location weekly
python -X utf8 tests\run_offline.py
python -X utf8 weekly_local.py --dry-run offline --fixture fixtures\synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00
```

以上测试与 dry-run 全部离线、不联网、不产生外部写入。

## 进版本库 / 不进版本库

**入库**：代码、测试、fixtures、references、操作文档。

**不入库**（见 `.gitignore`）：`state/`、`runs/`、`logs/`、`reports/`、`dry-run/`、`tmpout.json`、
`__pycache__`，以及任何凭据文件。Base token、appSecret、PAT、cookie 一律不落盘、不入库，
运行时通过本机凭据体系注入。

## 与技能包的关系

本仓库是这两层的代码主本。本机 DSH 技能包 `signal-pool-ops`、`signal-weekly-report`
提供运行口径与调度约束，其 `scripts/`、`tests/`、`references/` 内容与本仓库 `query/` 保持同源；
修改代码请以本仓库为准，再同步回技能包运行目录。
