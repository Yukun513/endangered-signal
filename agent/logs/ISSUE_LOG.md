# 永久问题追踪日志（ISSUE_LOG）

> **铁律：本文件保留所有问题的完整发现、排查、修复与验证历史，已关闭问题严禁删除。**

---

## 未解决 / 待决问题记录

### ISS-001 · 公开仓库 22 个既有跟踪文件残留真实基础设施标识与本机信息
- **发现时间**：2026-12-23
- **发现 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **严重度 / 状态**：P0 严重 / `open`
- **问题描述**：使用 `git grep` 扫描公开仓库发现，既有 22 个旧文档、旧脚本与测试输出快照仍包含真实飞书 Base/Table ID、`open_id`、租户域名、内网 GitLab 域名或本机用户名（如 `README.md`、`HANDOFF-2026-12-22.md`、`NEXT-STEPS.md`、`ACCEPTANCE-2026-11-26.md`、`REPRODUCE.md`、`query/references/legacy-cc/*`、`weekly/fixtures/reference_weekly.json`、`weekly/tests/*_output.json`、`ops/*` 等）。
- **影响范围**：Public 仓库信息暴露风险（未发现 AppSecret/PAT，但暴露了租户与表结构标识）。
- **处理方案**：本次严格禁止将任何真实标识复制进 `agent/`；需用户确认后对上述旧文件做批量占位脱敏，或评估调整仓库可见性。

### ISS-002 · 04 表尚缺真实川渝破产事件真值集与多期线上快照积累
- **发现时间**：2026-12-23
- **发现 Agent**：Antigravity
- **严重度 / 状态**：P1 高 / `open`
- **问题描述**：回测引擎 `weekly/snapshot/backtest.py` 已上线并通过离线仿真验证，但尚未接入真实的川渝破产审查/预重整正样本事件清单，且线上 04 表历史期数不足。
- **处理方案**：每周持续自动写入 04 表，同时由业务整理真实已破产/预重整企业事件清单（含首次公开裁定日与统一社会信用代码）输入回测。

### ISS-003 ~ ISS-012（结构性业务与架构待办）
- **发现时间**：2026-12-23（Antigravity）
- **状态**：`open` / `needs_decision`（详见 `agent/KNOWN_ISSUES.md` 汇总表）：
  - `ISS-003`：表 01 386 家查满，缺少主动增量源（破产网/法拍/月度票交所自动入池）；
  - `ISS-004`：城投/国企公益性资产尚无自动标签识别与降权；
  - `ISS-005`（`needs_decision`）：15 家「票交所 + 欠税」双源交叉命中企业因零司法被拦在观察区；
  - `ISS-006`（`needs_decision`）：双分制衰减起点（`信号日期`）与历史交接文档（「回填查核日期影响新鲜度」）口径存在分歧；
  - `ISS-007`：企查查已抓取的 `laowu`/`jyyc`/`zc`/`dongjie`/`regcap` 尚未落库利用；
  - `ISS-008`：35 家「待复核」企业永久跳过造成漏斗损耗；
  - `ISS-009`：4 处重复 `lark-cli` 封装未统一，且 `weekly_local` 读表仍用 `--as user`；
  - `ISS-010`：`weekly_local.py` 体量仍偏大（~3,770 行）且两份 JS 脚本重复维护 `companyDetail` 提取；
  - `ISS-011`（`needs_decision`）：查数 RRULE 日更 vs 文档「每 3 天」待拍板，`--r2` 同日重跑与 04 表批次幂等关系待定；
  - `ISS-012`：`GROUP_MARKS` 硬编码 5 个集团、`GROUP_OVERRIDES["朗基系"]` 仍停留在 2026-11-18 手工快照。

---

## 已修复问题历史记录（保留备查）

### ISS-101 · 03 归档表 ID 被硬编码为坏占位符导致生产归档失效
- **发现时间**：2026-12-23（Antigravity）
- **影响范围**：`query/spool/core.py`、`query/spool/executor.py` 全部归档命令
- **排查过程**：检查 commit `1957f7c` diff 发现 `ARCHIVE_TABLE_ID` 被改写为 `"__TABLE_ARCHIVE_REMOVED__"`，根因是未配置环境下所有表共用同一占位符导致 `FakeLark` 撞车。
- **修复方案**：抽出 `common/runtime.py` 为每个键生成唯一占位符，将 `ARCHIVE_TABLE_ID` 接回 `_RT["tbl_archive"]`。
- **验证结果**：`AuditRegressionTests.test_archive_table_id_is_distinct_and_from_runtime` 与 15 项 `ArchiveTests` 全绿（离线已验，待生产机在线确认）。
- **当前状态**：`resolved`（离线验证通过）。

### ISS-102 · `executor.py` 漏导入 `LarkProcessError` 引发 `NameError`
- **发现时间**：2026-12-23（Antigravity）
- **排查与修复**：`executor.py:_get_current` 在 `tolerate_missing=True` 时捕获 `LarkProcessError`，但顶部仅导入 `NATIVE_RECORDS_PATH, run_lark`。补齐导入并新增 `test_get_current_tolerate_missing_catches_lark_process_error`。
- **当前状态**：`resolved`。

### ISS-103 · `scoring.py:risk_score` 三态单调性倒挂与风险/机会不正交
- **发现时间**：2026-12-23（Antigravity）
- **排查过程**：实测 `未查(0.6269) > 查过全0(0.5569) > 执x1(0.4018)`，甚至 `执x5终x2(0.6117)` 仍低于未查；且混入 `财产线索数` 重复计分。
- **修复方案**：重构为 `core = base^0.60 × js_eff^0.40`，三态严格单调 `0.12 < 0.18 < 0.25+0.75·js`，剥离 `财产线索数`。
- **验证结果**：新增 `test_risk_score_monotonic_across_judicial_states_and_orthogonal_to_clues` 通过。
- **当前状态**：`resolved`。

### ISS-104 · 三处司法权重冲突且 `parse_judicial` 漏认 `X/×` 分隔符
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：统一权重为 `失3.0/终2.5/执1.5/限0.5`（`scoring.py` 与 `query/spool/core.py:build_summary`），`parse_judicial` 改为 `[xX×]`，新增双端回归单测通过。
- **当前状态**：`resolved`。

### ISS-105 · `scoring.py:opp_score` 绕过 `9999+亿` 免费页封顶保护
- **发现时间**：2026-12-23（Antigravity）
- **排查过程**：380 家真实快照回放显示两家 `9999+亿` 城投/设计院企业均拿 `100.0` 满分。
- **修复与验证**：新增 `_effective_estimate()` 保守压至 `10.0` 亿，实测两家降至 `47.49`，新增 `test_opp_score_caps_free_page_9999_ceiling` 通过。
- **当前状态**：`resolved`。

### ISS-106 · `scoring.py:classify_source` 漏判不含「未披露」的票交所记录
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：补齐 `"票交所" in s or "票交所" in d` 分支，修复 `synthetic_pool.json` 9 家票交所企业被误降成 `"其他"(0.50)` 的问题；新增回归单测通过。
- **当前状态**：`resolved`。

### ISS-107 · `weekly_local.py:bankruptcy_count` 取最早历史值导致漏报新增破产申请
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：改 `BANKRUPTCY_RE.search` 为 `findall[-1]`，新增 `test_bankruptcy_count_reads_latest_followup_not_oldest` 通过。
- **当前状态**：`resolved`。

### ISS-108 · 查数层 `查核日期` 写回缺年份且 `scoring.days_since` 丢年份
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：`normalize_command` 传 `date_iso=manifest["run_date_iso"]` 写全量 `YYYY-MM-DD`（`跟进记录` 保持 `MM-DD`），`scoring.py` 新增 `_parse_dt` 完整解析跨年日期；新增双端回归测试通过。
- **当前状态**：`resolved`。

### ISS-109 · `in_target_region` 正则误截「股份有限公司北京分公司」
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：改为 `(?:分公司|办事处|项目部)`，新增 `test_region_gate_joint_stock_company_with_out_of_region_branch` 通过。
- **当前状态**：`resolved`。

### ISS-110 · 双分制 `group_strong` 仍受旧 60d 衰减制约、`_select_lineup` 裁集团行破坏新面孔数
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：双分制下 `group_strong` 兼认「有司法信号且 `risk_score >= 40`」成员；`_select_lineup` 裁超额集团后优先从非集团 `newcomers` 补位。全量轮换测试通过。
- **当前状态**：`resolved`。

### ISS-111 · 04 表观察区恒 False、集团成员上榜标记丢失、缺防泄漏回测引擎
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：账本保存 `watch_keys` 透传至 04 表；`snapshot/core.py` 支持集团反标、透传 USCC 与结构化 Point-in-Time 明细冻结；新增 `weekly/snapshot/backtest.py` 及 `BacktestAndPointInTimeTests` 全通过。
- **当前状态**：`resolved`。

### ISS-112 · `orchestrate.py` 归档闸门误判与 `cli.py` / `ops/*.py` 硬编码路径
- **发现时间**：2026-12-23（Antigravity）
- **修复与验证**：收窄 `ARCHIVE_HINTS`；改相对路径与 `MIANTUAN_SCHEDULE_JSON` 环境变量支持并优雅降级。单测与 `ops/reconcile.py --status` 通过。
- **当前状态**：`resolved`。
