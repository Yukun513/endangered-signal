# 测试与验证状态（TEST_STATUS）

- **最后验证时间**：2026-12-23（第二轮独立审查，Session `20261223-WorkBuddy-001`）
- **验证环境**：Windows 11 本机（Python 3.13.12，Node.js），**无真实 `state/runtime.json`、不连飞书、不连企查查**（纯离线隔离环境）。测试临时目录清理需 `CODEBUDDY_SAFE_DELETE_ENABLED=0`，否则会因沙箱批量删除保护在清理阶段报错（非业务断言失败）。

---

## 一、已实际执行并通过的验证（Verified）

| 测试套件 | 执行命令 | 用例数 | 结果 | 覆盖范围 |
|---|---|---:|---|---|
| 语法全量编译检查 | `python -X utf8 -m compileall -q common ops query weekly` | 全仓 `.py` | **PASS** | 四个包全部 Python 源码无语法错误 |
| 查数层 Python 离线单测 | `python -X utf8 -m unittest discover -s query/tests -p 'test_*.py'` | **61** | **61 PASS** | 字段映射、三态司法/欠税、封顶保护、ISO 查核日期、串行写回与回读、封存、03 归档计划/写/删、归档闸门（含 `already_in_archive` 仍删 01）、`tolerate_missing`、编排器步骤/闸门判定/嵌套 JSON 解析/`already_ran_today` |
| 企查查浏览器脚本单测 | `node --test query/tests/test_qcc_scripts.js` | **18** | **18 PASS** | 精确全名+keyNo 绑定、更名待人工复核、20 家硬上限、425 退避重试、412 分型、微批休眠、横幅解析 |
| 周报层 + 04 快照 + 回测单测 | `python -X utf8 -m unittest discover -s weekly/tests -p 'test_*.py'` | **175** | **174 PASS / 1 SKIP** | 双分制单调性与正交性、司法三态完整性（四项齐全判据）、封顶保护、交叉验证与欠税、川渝地域闸门、破产申请最新值、零司法门槛、10 行轮换与集团上限、XML 版式契约、04 表三类记录/集团反标/观察区标记、`backtest.py` 防泄漏与提前预警分类、USCC/名称双键对齐、账本 `as_of` 时间上限 |
| 周报离线 Dry-Run | `python -X utf8 weekly/weekly_local.py --dry-run offline --fixture weekly/fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00` | 1 | **PASS** | 端到端合成数据出稿、XML 校验、零状态文件写入 |
| 会话外对账只读降级 | `MIANTUAN_SCHEDULE_JSON=state/__absent_schedule.json python -X utf8 ops/reconcile.py --status` | 1 | **PASS** | 无 schedule 配置时正常降级，退出码 `0`，输出「对账: 无异常」 |
| 规则漂移对账 | `python -X utf8 ops/consistency_check.py` | 1 | **PASS** | RRULE 与 5 处文档声明一致；未配置扫描模式时明确输出「未扫描」而非「已清零」 |

**总计自动化测试**：**254 项（253 通过，1 联网前提跳过，0 失败）**。
跳过项：`test_existing_batch_is_not_rewritten`（公开克隆无真实表 04 配置，幂等判定依赖实时表）。

**相对上一轮基线（238 项）的变化**：净增 16 项。其中 9 项为周报/快照层（司法三态 ×2、回测双键对齐 ×2、跨期实体去重 ×1、账本时间上限 ×2、模块级测试隔离相关调整 ×2），7 项为查数层（嵌套 JSON ×2、`already_ran_today`/`no_work` ×3、归档闭环 ×2）。

### 测试隔离实测（本轮新增验证项）

| 检查 | 方法 | 结果 |
|---|---|---|
| 周报测试是否触达真实 04 表 | 统计测试输出中发往真实表 ID 的 `record-batch-create` 痕迹 | **0 次**（修复前存在真实 `lark-cli` 调用） |

---

## 二、仅做静态检查、尚未在线实测的功能（Static Only）

1. **`query/` 真实飞书 Base 01/03 读写**：`ARCHIVE_TABLE_ID` 已修复为读取 `runtime_config()["tbl_archive"]`，但本环境无真实 `state/runtime.json` 与 `lark-cli` 登录态，仅通过 `FakeLark` 离线验证。需在生产机实跑只读 `select` / `archive-plan` 确认，并重点验证本轮新增的「已在 03 仍删 01」路径。
2. **`weekly/weekly_local.py --dry-run online` 与 `snapshot/run.py --dry-run`**：未在真实飞书 Base 01/04 上执行联网验证，本轮新增的 `verify_sample` 回读校验与冻结输入取值路径均未在线跑通。
3. **`ops/reconcile.py` 与 `ops/consistency_check.py` 读取真实面团 `schedule.json`**：未在 Windows 宿主机验证实际 RRULE 匹配。`consistency_check.py` 的敏感扫描需先配置 `CONSISTENCY_TOKEN_PATTERNS` 才生效。
4. **`query/qcc_batch3_v2.js` 与 `qcc_banner.js` 真实 Chrome DevTools MCP 抓取**：未触网验证企查查页面最新 DOM 与 `__INITIAL_STATE__` 结构。
5. **`weekly/project_index.py` 与 `weekly/realestate_prefetch.py`**：仅静态审查，未联网调用飞书电子表格或企查查 MCP。

---

## 三、当前无法验证的事项（Blocked / Missing Data）

1. **真实历史破产企业实盘回测效果**：`backtest.py` 的算法、防泄漏逻辑与双键对齐已通过合成数据单测，但**真实命中率、Lead Time 与 Lift** 必须等 04 表积累多期快照并补充真实川渝破产事件真值清单后才能验证。本轮修复了精确率被低估的缺陷（合成样例 0.5 → 1.0），**该修复对真实数据的影响幅度未知**，历史回测结论需重跑后才可引用。
2. **飞书云文档建稿权限与私聊投递**：无本机 `lark-cli` `claude-app` 凭据，无法验证线上建文档与私聊幂等。
3. **归档闭环修复的真实影响面**：无法确认生产 01 主表中当前有多少条记录属于「已归档但未删除」。建议在生产机只读对比 01 与 03 的企业名交集，量化历史遗留脏数据规模后再决定是否需要一次性清理。

---

## 四、本轮测试过程中暴露的方法论教训

1. **「测试全绿」不是正确性证据**：上一轮 238 项全绿的同时，编排器解析、归档闭环、司法三态、回测对齐四类缺陷均可稳定复现。缺失的覆盖恰好落在两个未进 CI 的测试文件上。
2. **离线测试必须验证「真的离线」**：此前文档声明「全部离线测试无需联网」，实际部分用例会调用本机 `lark-cli`。本轮以「测试输出中是否出现真实表调用痕迹」作为可执行判据，而非依赖文档声明。
3. **扫描器的空结果不能当作「干净」**：旧扫描器自匹配且把空结果报为「已清零」。本轮改为未配置即明确报「未扫描」。
