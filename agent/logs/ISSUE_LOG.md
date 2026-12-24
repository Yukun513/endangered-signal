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

---

## 第二轮独立审查发现并解决的问题（2026-12-23，WorkBuddy Session `20261223-WorkBuddy-001`）

### ISS-113 · `orchestrate.extract_json` 取最内层对象导致 select 成功后报解析失败
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：旧实现遍历每个左花括号并不断覆盖 `best`，遇到 `{"run_id":..., "selection":{...}}` 结构时最终留下最内层子对象。最小样例实测仅返回 `{"fresh_candidates":1,"records":[]}`，`run_id` 丢失。
- **影响范围**：定时任务在 select 成功的情况下报「解析 run_id 失败」并中断，当天批次无法执行且告警指向错误原因。
- **修复与验证**：改为「排除被其他候选区间完全包含的嵌套子对象后取最后一个」，保持「多段平级取末」的既有约定；`cmd_start` 同时识别 `already_ran_today`/`skipped`（跳过并退出 0、不写 state）与 `no_work`。新增 5 项 `test_orchestrate.py` 回归，12/12 通过。

### ISS-114 · 企业已在 03 归档表时 01 主表记录永远不删，闸门却判 done
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：`archive_plan` 在 `name in seen_names` 分支只追加 `skipped(already_in_archive)` 并 `continue`，不产出 `deletes`；`archive_gate` 见 `creates=[]` 即判 `done`。最小样例实测 `creates=[] deletes=[] skipped=[已归档]` → `done`，01 记录仍留在主表。
- **影响范围**：注销/吊销企业在主表长期残留并持续参与打分与排名，主表逐周膨胀；日志显示归档成功，不主动对账无法发现。
- **修复与验证**：`skipped` 条目同时产出 `deletes`（标 `reused_archive=True`）；`archive_gate` 纳入 `deletes` 判据；`archive_write_command` 在仅有 `deletes` 时推进到 `archived`；`archive_purge_command` 容忍缺失回读文件并放行 `reused_archive`；`_archive_gate_for` 不再把裸 `archived` 判为 done。新增 2 项回归，实测闸门返回 `pending`。

### ISS-115 · 部分司法字段缺失被按全零计算，违反三态硬约束
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P0 严重 / `resolved`
- **问题描述**：`parse_judicial` 命中任意一项即返回字典，`risk_score` 与周报层均按缺失补 0。最小样实测 `执x0；终x0；失x0；限x0` 与 `执x0；终缺失；失缺失；限缺失` **风险分同为 37.71**，且两者均通过 `is_known_zero_judicial`。
- **影响范围**：未查清的企业被当作「干净企业」并因零司法门槛移出主榜；周报排序底层混入推测值，直接违反 `BUSINESS_LOGIC.md` 与 `DATA_DICTIONARY.md` 反复强调的「未查询 / 查询为零 / 查询有记录」三态不可合并。
- **修复与验证**：新增 `scoring.judicial_coverage` 与 `weekly_local.judicial_item_count`；`risk_score` 要求四项齐全才认定「查过为零」，缺项且已知计数为 0 归入未查（0.18 档）；`is_known_zero_judicial` 与集团 `_judicial_known` 均改为要求四项齐全。实测修复后部分缺失记录风险分升至 44.35 且 `zero_gate=False`。新增 5 项回归通过。

### ISS-116 · 回测正负样本键错配，精确率被系统性低估
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：`evaluate_event` 支持「USCC 或企业名」双路匹配，但 `run_backtest` 的 `pos_keys` 只用单一 `entity_key()`。当事件有 USCC、旧快照只有企业名时，同一企业既被判 `true_early_warning`，又以 `NAME:...` 落入负样本池。最小样例实测 `negatives=2 / negative_false_alarms=1 / early_precision=0.5`（正确应为 1 正 1 负、1.0）。
- **影响范围**：回测精确率被低估，且偏差幅度随「事件带 USCC、历史快照缺 USCC」的比例扩大，无法用于判断系统真实价值。
- **修复与验证**：新增 `entity_keys`（USCC + 标准化名称双键），正负样本统一多键对齐；以「名称→USCC」映射把跨期同一实体在分母中合并。实测修复后精确率恢复 1.0，`negatives=1`，跨期样本 `universe_entities=1`。新增 2 项回归通过。

### ISS-117 · 快照存在未来标签泄漏与「快照≠周报」不一致，自动路径缺回读校验
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：三点并列。① `snapshot/run.py` 用 `--as-of` 回补历史快照时，`latest_lineup`/`latest_watch` 仍读取 `issue_date` 最新的一期账本。② `_snapshot_after_send` 在周报发出后重读实时 01 表，而非本期报告已冻结的 `records_*.json`。③ 自动快照路径只调 `create_records`，未执行 `verify_sample()` 回读。
- **影响范围**：历史快照混入未来标签，回测的提前预警被高估；周报出稿后若表内变动，04 记录与已发周报不对应，回测拿到「没发过的分数」；04 写入质量无法自证。
- **修复与验证**：账本读取收敛为 `_latest_ledger_field(field, as_of=...)` 并传入基准日上限；`_snapshot_after_send` 新增 `records` 参数优先使用冻结输入（新增 `_frozen_report_input` 从账本登记的 `snapshot_filename` 恢复），写入后执行 `verify_sample` 并把失败计入 `ok=False`。新增 2 项账本时间上限回归通过。

### ISS-118 · 周报「离线」测试实测调用真实 `lark-cli`；CI 漏跑两个测试文件；敏感扫描器自匹配
- **发现时间**：2026-12-23（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：三点并列。① `_snapshot_after_send` 直接 import `snapshot.writer` 并调用，测试注入的 fake `process_runner` 只覆盖周报主链路，部分 `execute_weekly` 用例真的调用了本机 `lark-cli`。② `.gitlab-ci.yml` 仅以 `-p 'test_offline.py'` / `-p 'test_weekly_local.py'` 运行，`test_orchestrate.py` 与 `test_snapshot.py` 从未进 CI，恰好漏掉编排器与回测；JS 作业设 `allow_failure: true`。③ `ops/consistency_check.py` 的匹配串写在源码内，`git grep` 必然命中自身，且空结果被当作「已清零」。
- **影响范围**：在配置完整的生产机运行同一套测试会读真实 04 表、甚至写入；本轮修复的编排器与回测缺陷在 CI 中长期绿灯；敏感扫描结论不可作为清理完成证据。
- **修复与验证**：`_snapshot_after_send` 与 `execute_weekly` 增加 `writer_module` / `snapshot_writer` 注入点；测试侧新增 `OfflineSnapshotWriter` 与模块级 `_install_offline_guard()` 兜底。CI 改为 `-p 'test_*.py'` 并移除 JS `allow_failure`。扫描器改为从 `CONSISTENCY_TOKEN_PATTERNS` 读取、排除自身、未配置时明确输出「未扫描」。实测周报测试发往真实快照通道的 `record-batch-create` 痕迹为 **0**。

### ISS-119 · 03 归档表字段白名单多出 `文书id`，导致每批次 `archive-plan` 必然 SchemaError 停机
- **发现时间**：2026-12-24（WorkBuddy）
- **严重度 / 状态**：P1 高 / `resolved`
- **问题描述**：`query/spool/core.py:ARCHIVE_FIELD_TYPES` 仍保留 12 字段（含 `文书id`），而线上 03 归档表 `tblXlYdQ49SFXhb3` 实际只有 11 字段——`文书id` 列已于 2026-12-23 10:45 之后被人工删除。`validate_archive_schema` 逐字段硬校验存在性，因此每次 `archive-plan` 都在 schema 校验处抛 `SchemaError: archive table is missing required field: 文书id`，归档链路整体阻断。2026-12-21/22/23 三次 `archive-plan` 均正常通过，可定位为该列被删后的必然失败。
- **影响范围**：批次 `spool-20261224-a385b16a`（01 主表 20 家全部写入并全量逐 rid 回读封存通过、本批 0 家注销/吊销）在无实际归档需求的情况下仍被卡住，`archive-write`/`archive-purge` 全部未执行，编排器停手而非报成功——即每天都会复现的空转停机。
- **修复与验证**：`ARCHIVE_FIELD_TYPES` 与 `build_archive_fields` 投影同步移除 `文书id`，白名单与投影收敛为 11 字段；`archive_fields_envelope()` 测试样例同步为 11 字段、用例更名 `test_archive_fields_projection_keeps_eleven_columns`；`agent/DATA_DICTIONARY.md` 同步为 11 字段并留变更注记。实测 `validate_archive_schema` 对 11 字段表通过、`ARCHIVE_FIELD_TYPES` 长度为 11；`test_archive_fields_projection_keeps_eleven_columns`、`test_archive_schema_detects_drifted_field`、`test_full_archive_cycle_creates_then_deletes` 均通过。回读比对 `compare_record` 仅遍历预期字段，无残留引用。
- **遗留**：`query/tests/.tmp` 下历史用例残留目录在沙箱内无法清理（`shutil.rmtree` 被 safe-delete 策略拦截，导致 31 项用例在 tearDown 阶段报错），与本次改动无关，不影响断言结果。
