# 测试与验证状态（TEST_STATUS）

- **最后验证时间**：2026-12-23
- **验证环境**：Linux 远端开发容器（Ubuntu 24.04，Python 3.12，Node.js 22），**无真实 `state/runtime.json`、不连飞书、不连企查查**（纯离线隔离环境）。

---

## 一、已实际执行并通过的验证（Verified）

| 测试套件 | 执行命令 | 用例数 | 结果 | 覆盖范围 |
|---|---|---:|---|---|
| 语法全量编译检查 | `python3 -X utf8 -m compileall -q common ops query weekly` | 全仓 `.py` | **PASS** | `common/`, `ops/`, `query/`, `weekly/` 全部 Python 源码无语法错误 |
| 查数层 Python 离线单测 | `python3 -X utf8 -m unittest discover -s query/tests` | **54** | **54 PASS** | 字段映射、三态司法/欠税、999+/9999+ 封顶、完整 ISO 查核日期、串行写回与回读、封存、03 归档计划/写/删、归档闸门、`tolerate_missing` 异常、`orchestrate.py` 步骤与闸门判定 |
| 企查查浏览器脚本单测 | `node --test query/tests/test_qcc_scripts.js` | **18** | **18 PASS** | 精确全名+keyNo 绑定、更名待人工复核、20 家硬上限、425 退避重试、412 `frequency`/`account`/`unknown` 分型、微批休眠、横幅解析 |
| 周报层 + 04 快照 + 回测单测 | `cd weekly && python3 -X utf8 -m unittest discover -s tests` | **166** | **165 PASS / 1 SKIP** | 双分制单调性与正交性、`9999+` 封顶保护、交叉验证与欠税、川渝地域闸门（含分公司与股份回归）、破产申请最新值、零司法门槛、10 行轮换与集团上限、XML 版式契约、04 表三类记录/集团反标/观察区标记、`backtest.py` 防未来信息泄漏与提前预警分类（跳过项：`test_existing_batch_is_not_rewritten`，因公开克隆无真实表 04 配置） |
| 周报离线 Dry-Run | `cd weekly && python3 -X utf8 weekly_local.py --dry-run offline --fixture fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00` | 1 | **PASS** | 端到端合成数据出稿、XML 校验、零状态文件写入 |
| 380 家真实快照离线回放 | Python 离线回放 `weekly/fixtures/legacy_full_p1.json` + `p2.json` | 380 行 | **PASS** | 验证 `9999+亿` 封顶企业机会分从 `100.0` 降至 `47.49`，风险分区间 `[12.84, 74.78]` 无倒挂 |
| 会话外对账只读降级 | `python3 -X utf8 ops/reconcile.py --status` | 1 | **PASS** | 无 Windows `schedule.json` 时正常降级退出码 `0` |

**总计自动化测试**：**238 项（237 通过，1 联网前提跳过，0 失败）**。

---

## 二、仅做静态检查、尚未在线实测的功能（Static Only）

1. **`query/` 真实飞书 Base 01/03 读写**：`ARCHIVE_TABLE_ID` 已修复为读取 `runtime_config()["tbl_archive"]`，但本环境无真实 `state/runtime.json` 与 `lark-cli` 登录态，仅通过 `FakeLark` 离线验证，需在生产机实跑只读 `select` / `archive-plan` 确认。
2. **`weekly/weekly_local.py --dry-run online` 与 `snapshot/run.py --dry-run`**：未在真实飞书 Base 01/04 上执行联网验证。
3. **`ops/reconcile.py` 与 `ops/consistency_check.py` 读取真实面团 `schedule.json`**：未在 Windows 宿主机验证实际 RRULE 匹配。
4. **`query/qcc_batch3_v2.js` 与 `qcc_banner.js` 真实 Chrome DevTools MCP 抓取**：未在本容器触网验证企查查页面最新 DOM 与 `__INITIAL_STATE__` 结构。
5. **`weekly/project_index.py` 与 `weekly/realestate_prefetch.py`**：仅静态审查，未联网调用飞书电子表格或企查查 MCP。

---

## 三、当前无法验证的事项（Blocked / Missing Data）

1. **真实历史破产企业实盘回测效果**：`weekly/snapshot/backtest.py` 的算法与防泄漏逻辑已通过合成数据单元测试，但**真实业务命中率、Lead Time 与 Lift** 必须等待线上 04 表积累多期快照并补充真实川渝破产事件真值清单后才能验证。
2. **飞书云文档建稿权限与私聊投递**：无本机 `lark-cli` `claude-app` 凭据，无法验证线上建文档与私聊幂等。
