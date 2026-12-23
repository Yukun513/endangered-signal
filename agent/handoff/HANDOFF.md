# 最新交接摘要（HANDOFF）

> 本文件仅保留**最新一期**交接摘要。每次任务结束必须更新本文件，历史交接记录永久保存在 `agent/logs/SESSION_LOG.md`，不得丢失。

- **上一位 Agent**：Antigravity
- **交接日期**：2026-12-23
- **对应 Session ID**：`20261223-Antigravity-002`（承接 `20261223-Antigravity-001`）
- **工作分支**：`main`
- **前序 Commit**：`70e8546`（业务与架构修复）、`1a012bb`（04 表回测增强与 `agent/` 主文档）、`8899da3`（`.gitignore` 放行 `agent/logs/` 与永久日志入库）
- **本轮 Commit**：见 `git log -n 1`（同步更新根 `README.md` 与 `weekly/snapshot/README.md` 并完成根 `README.md` 脱敏）

---

## 一、本轮完成了什么

0. **文档同步与根 README 脱敏（Session `20261223-Antigravity-002`）**：同步更新根目录 `README.md` 与 `weekly/snapshot/README.md`，补齐 `agent/`、`common/`、`query/orchestrate.py`、`weekly/snapshot/backtest.py` 与 238 项测试基线，并移除根 `README.md` 中残留的真实 Base/Table ID（`ISS-001` 剩余 21 个旧文件）。
1. **完整业务与代码架构审查及高危缺陷修复**（已在 `70e8546`、`1a012bb`、`8899da3` 落地）：
   - 修复双分制 `risk_score` 三态单调性倒挂（`查过全0 < 未查 < 任意有司法`），剥离 `财产线索数` 恢复风险/机会正交性，统一司法权重为 `失3.0/终2.5/执1.5/限0.5`，`parse_judicial` 兼容 `[xX×]`，修复 `classify_source` 漏判票交所与 `days_since` 跨年丢年份，补齐 `opp_score` 对 `9999+亿` 免费页封顶值压至 10 亿的保护。
   - 修复 `weekly_local.py` 中 `bankruptcy_count` 误取历史最早记录（改取最新）、`in_target_region` 分公司正则误截「股份」、双分制 `group_strong` 仍受旧 60 天半衰期拖累、以及 `_select_lineup` 裁集团行破坏 3 新面孔配额的缺陷；同步附录 A 公式文案。
   - 修复查数层 `ARCHIVE_TABLE_ID` 坏占位符导致 03 归档线上失效、`executor.py` 漏导入 `LarkProcessError`、`normalize_command` 写 `查核日期` 缺少完整年份、`build_summary` 风险 Top 权重倒置、`orchestrate.py` 归档闸门误判、以及 `cli.py`/`ops/*.py` Windows 绝对路径硬编码。
   - 抽出 `common/runtime.py` 统一跨层配置（键级唯一占位符），抽出 `executor._write_and_verify_one` 与 `weekly_local._select_lineup` 降低重复和函数复杂度。
2. **04 表专项回测升级（兼容现有 21 列）**：
   - `weekly/weekly_local.py` 账本新增记录 `watch_keys`；`_snapshot_after_send` 与 `weekly/snapshot/run.py` 传参写入 `是否在观察区`。
   - `weekly/snapshot/core.py` 透传 `统一社会信用代码`、支持集团名反标 `是否进周报名单`、在 `构成明细` 中结构化冻结 Point-in-Time 状态（综合分/来源/窗口/信号日/查核日/破产申请/欠税/交叉源），并新增 `parse_detail_snapshot()` 与 `OPTIONAL_BACKTEST_FIELDS`。
   - 新增防未来信息泄漏的离线回测引擎 `weekly/snapshot/backtest.py`（严格区分 `true_early_warning`、`post_hoc_match`、`leakage_suspect`、`missed`，还原 `T-180d/90d/60d/30d` 轨迹并计算 Recall/Precision/Lift/Lead Time）。
3. **建立 GitHub 多 Agent 共享记忆中枢（`agent/`）**：
   - 建齐全部核心记忆文档、交接模板与严格追加日志体系，并完成与代码的一致性核对。

---

## 二、当前项目真实状态

- **离线验证全绿**：`compileall` 全通过；**238 项自动化测试**（query Python 54 + query JS 18 + weekly/snapshot/backtest 166）中 **237 通过、1 联网前提跳过、0 失败**；周报离线 dry-run 与 `ops/reconcile.py --status` 均正常退出。
- **在线未实测项**：本容器无真实 `state/runtime.json` 与 `lark-cli`/Chrome MCP 登录态，因此 01/03/04 表在线读写与真实企查查采集尚未在生产机跑过。

---

## 三、遗留问题与未完成事项

1. **【P0 · 安全】公开仓库既有 22 个旧文件含真实基础设施标识/内网域名/本机用户名**（见 `agent/KNOWN_ISSUES.md` `ISS-001`），未在本次擅自改写旧文件或重写 git 历史，需用户确认脱敏方案。
2. **【P1 · 回测实盘】** `backtest.py` 尚缺真实的川渝已破产/预重整企业事件真值清单与多期线上 04 表快照积累。
3. **【P2 · 架构收敛】** 4 套重复 `lark-cli` 封装尚未收口为 `common/lark.py`；`weekly_local.py` 仍约 3,770 行待进一步拆模块；`qcc_batch3_v2.js` 与 `qcc_banner.js` 仍重复提取 `companyDetail`。
4. **【P2 · 业务增量】** 欠薪（`laowu`）/ 动产抵押（`zc`）/ 经营异常（`jyyc`）已抓取但未落库；城投/国企公益资产尚无自动标签降权；表 01 缺少主动增量信号源。

---

## 四、下一位 Agent 优先事项

1. **先确认安全与在线验收**：在获用户授权后，协助清理 `ISS-001` 提及的 22 个旧文件脱敏，并在 Windows 生产机拉取最新 `main` 后执行在线只读验证（`weekly_local.py --dry-run online`、`snapshot/run.py --dry-run`、`signal_pool.py archive-plan`）。
2. **推进业务待决项落地**（需先向用户确认，不要擅自拍板）：
   - 查数调度节奏（`FREQ=DAILY` vs 每 3 天）；
   - 「票交所 + 欠税」双源交叉命中但零司法的 15 家企业是否放行主榜；
   - 是否建立真实川渝破产事件真值清单启动 `backtest.py` 实盘回测；
   - 是否将 `laowu` / `zc` / `dongjie` 按可选字段接入表 01。
3. **推进第二阶段架构精简**：统一 `common/lark.py` 网关（确认 `weekly_local` 读表 `--as user` → `--as bot`）、拆分 `weekly_local.py` 的 XML 渲染与构图子模块、清理归档一次性历史脚本。

---

## 五、需要用户确认的事项

1. 公开仓库 22 个既有旧文件中的真实 Base/Table/OpenID/内网域名如何处置（批量脱敏 vs 转私有仓库）？
2. 「票交所 + 欠税」双源但零司法的企业，是继续留在观察区还是放行主榜？
3. 查数任务节奏最终定为每天还是每 3 天？同日周报 `--r2` 重跑时 04 表是否自动 `--replace`？
4. 是否准备一份近 6–12 个月川渝已进入破产审查/预重整的企业清单（含首次公开裁定日），用于启动 04 表实盘回测？
