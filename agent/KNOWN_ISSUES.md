# 已知问题清单（KNOWN_ISSUES）

> 状态约定：`open`（未解决）/ `mitigated`（已缓解/待在线验）/ `needs_decision`（待用户决策）/ `resolved`（已解决，保留摘要，完整排查过程见 `agent/logs/ISSUE_LOG.md`）。

---

## 一、未解决与待决问题（Active）

| ID | 严重度 | 类别 | 问题描述 | 影响范围 | 状态 | 处理方案 |
|---|---|---|---|---|---|---|
| **ISS-001** | **P0 严重** | 安全/公开仓库 | 仓库转为 Public 后，仍有 **21 个既有跟踪文件**残留真实飞书 Base/Table ID、`open_id`、租户域名、内网 GitLab 域名或本机用户名（根 `README.md` 已脱敏；其余含 `HANDOFF-2026-12-22.md`、`NEXT-STEPS.md`、`ACCEPTANCE-2026-11-26.md`、`REPRODUCE.md`、`query/references/legacy-cc/*`、`weekly/tests/*_output.json`、`weekly/fixtures/reference_weekly.json`、`ops/*` 等） | 信息暴露风险（不含 AppSecret/PAT，但暴露租户与资源标识） | `open` | 严禁复制进 `agent/`；建议用户确认后批量脱敏旧文档/测试输出，必要时清理历史或调整仓库可见性 |
| **ISS-002** | **P1 高** | 业务/回测 | 04 表线上真实快照仅积累少量期数，且尚无独立的「已破产/预重整正样本事件真值清单」（含准确事件日期与类型），导致 `weekly/snapshot/backtest.py` 目前仅完成离线仿真验证 | 无法得出有统计显著性的真实 Recall/Lead Time 结论 | `open` | 持续按周自动写入 04 表（积累 4–8 期），并建立川渝已破产/预重整事件真值 JSON/表输入 `backtest.py` |
| **ISS-003** | **P1 高** | 业务/数据源 | 表 01 386 家已查满（`fresh_candidates=0`），系统进入纯存量回查；且缺少主动增量源（新月度票交所自动导入、破产网、法拍/流拍） | 长期运行边际信息增量下降 | `open` | 需业务确认增量源接入优先级与查数节奏（日更 vs 3 天一更） |
| **ISS-004** | **P1 高** | 业务/资产失真 | 企查查免费页估值混入城投/国企公益资产与关联方资产；虽已对 `9999+亿` 封顶值做 10 亿保守压缩，但尚无「城投/国企/民企」主体性质标签自动识别与降权 | 部分公益性/央国企平台仍可能获得较高机会分 | `open` | 在数据层引入主体性质/实控人类型标签，或结合 `realestate_facts.json` 对纯公益平台降权 |
| **ISS-005** | **P1 高** | 业务/规则冲突 | 15 家「票交所 + 欠税>0」双源交叉命中企业虽已获交叉提分，但因司法四标签全 0 仍被 `is_known_zero_judicial` 拦在观察区。**注（本轮修正）**：ISS-115 收紧三态判据后，该「全 0」的认定改为「四项齐全且全 0」，名单中若有司法字段不全者将不再被判为零司法，需在在线验收时重新统计该 15 家名单 | 欠税源带来的早期预警价值在主榜单中受限 | `needs_decision` | 待业务负责人确认：双源交叉命中是否放行主榜，或在观察区单独置顶 |
| **ISS-006** | **P1 中高** | 业务/数据时钟 | 双分制 `days_since` 优先取 `信号日期`（同月票交所 236 家共享同一发布日），而旧公式与交接文档曾强调以 `查核日期` 为衰减起点；导致「回填 185 家查核日期」对双分制实际几乎不生效 | 衰减口径认知偏差；老票交所批次缺乏事件级新鲜度区分 | `needs_decision` | 建议明确区分「最新恶化事件日（风险新鲜度）」与「最近查核日（状态置信度）」，或在表 01 补记最新司法/欠税变动日 |
| **ISS-007** | **P2 中** | 业务/字段利用 | `qcc_batch3_v2.js` 与 `qcc_banner.js` 已抓取 `laowu`（劳动争议/欠薪）、`jyyc`（经营异常）、`zc`/`dongjie`（动产抵押/质押冻结）、`regcap`，但 `spool/core.py` 尚未落库利用 | 丢失预重整实务最核心的欠薪与资产受限前兆 | `open` | 按 `OPTIONAL_WRITE_TYPES` 渐进接入表 01 与明细 |
| **ISS-008** | **P2 中** | 业务/漏斗损耗 | 35 家「待复核」企业（含临时未渲染与已识别新名的更名企业）被设为永久跳过终态 | 可能漏掉真实优质重整标的 | `open` | 拆分为「临时未渲染（30 天后可重查 1 次）」「更名待人工确认」「真无数据」 |
| **ISS-009** | **P2 中** | 架构/冗余 | `lark-cli` 调用分散在 4 处，且 `weekly_local.py` 读表仍用 `--as user`（与 `HANDOFF` 规定的统一 `--as bot` 不一致） | 维护成本高、易出现身份或参数漂移 | `open` | 抽离共享 `common/lark.py` 网关并确认 `weekly_local.py` 能否切 `--as bot` |
| **ISS-010** | **P2 中** | 架构/体量 | `weekly/weekly_local.py` 仍约 3,770 行（`render_xml` ~510 行、`build_report` 其余部分仍较长）；`qcc_batch3_v2.js` 与 `qcc_banner.js` 重复维护 `companyDetail` 提取 | 可读性与维护效率偏低 | `open` | 在保持零第三方依赖前提下继续拆分为纯标准库子模块，并增加 JS 键集一致性单测 |
| **ISS-011** | **P2 中** | 运维/一致性 | 查数任务 RRULE（`FREQ=DAILY`）与部分旧文档（「每 3 天」）仍待业务拍板；周报同日 `--r2` 重跑时 04 表快照按批次号跳过 | 调度文档漂移；同日重跑时 04 快照与最终稿可能微差 | `needs_decision` | 待用户拍板查数周期；`--r2` 建议明确是否自动 `--replace` 或人工执行 |
| **ISS-012** | **P3 低** | 业务/硬编码 | `GROUP_MARKS` 硬编码 5 个集团；`GROUP_OVERRIDES["朗基系"]` 仍停留在 2026-11-18 手工快照 | 新入池集团无法自动聚合；朗基手工数据陈旧 | `open` | 逐步迁移集团标识至表 01 标准字段，并核验后下线手工覆盖 |

---

## 二、本轮已修复问题（Resolved / Mitigated，详见 `ISSUE_LOG.md`）

- **ISS-101**（`resolved`）：`query/spool/core.py` 中 `ARCHIVE_TABLE_ID` 被错写成 `"__TABLE_ARCHIVE_REMOVED__"` 导致 03 归档线上彻底失效 → 已改接 `_RT["tbl_archive"]` 并用键级唯一占位符消除测试碰撞（离线已验，待生产在线验收）。
- **ISS-102**（`resolved`）：`query/spool/executor.py` 漏导入 `LarkProcessError` 导致 `tolerate_missing` 触发 `NameError` → 已补导入并加单测。
- **ISS-103**（`resolved`）：`scoring.py:risk_score` 存在「未查 > 查过全0 > 执x5终x2」严重单调性倒挂，且混入 `财产线索数` 破坏与机会分正交性 → 已重构为统一严格单调映射与正交公式。
- **ISS-104**（`resolved`）：三处司法权重互相矛盾且限高高于被执行 → 已统一对齐破产实务（`失3.0/终2.5/执1.5/限0.5`），`parse_judicial` 兼容 `[xX×]`。
- **ISS-105**（`resolved`）：`scoring.py:opp_score` 绕过 `9999+亿` 免费页封顶保护（导致城投/设计院得 100 满分）→ 已补 `_effective_estimate()` 保守压至 10 亿。
- **ISS-106**（`resolved`）：`scoring.py:classify_source` 漏判不含「未披露」字样的票交所记录（基础分腰斩）→ 已补 `"票交所"` 识别。
- **ISS-107**（`resolved`）：`weekly_local.py:bankruptcy_count` 用 `re.search` 误取历史最早记录（漏报新增破产申请）→ 已改取 `findall[-1]` 最新值。
- **ISS-108**（`resolved`）：`query/spool/executor.py` 写入 Base `查核日期` 仍为 `MM-DD` 且 `scoring.py:days_since` 丢弃年份 → 已写全量 `YYYY-MM-DD` 并增强日期解析。
- **ISS-109**（`resolved`）：`in_target_region` 正则 `(?:分|...)` 误命中「股份有限公司北京分公司」的「股份」→ 已改 `(?:分公司|办事处|项目部)`。
- **ISS-110**（`resolved`）：双分制下 `group_strong` 仍仅依赖旧 60d 衰减、`_select_lineup` 裁集团行破坏 3 新面孔配额 → 均已修复。
- **ISS-111**（`resolved`）：04 表 `是否在观察区` 恒为 `False`、集团成员上榜标记全 `False`、缺少 Point-in-Time 防泄漏明细与回测引擎 → 已全链路打通并新增 `weekly/snapshot/backtest.py`。
- **ISS-112**（`resolved`）：`query/orchestrate.py` 归档闸门误判、`cli.py` 与 `ops/*.py` Windows 绝对路径硬编码与返回类型错误 → 均已修复。

### 第二轮（Session `20261223-WorkBuddy-001`）

- **ISS-113**（`resolved`）：`orchestrate.extract_json` 遍历左花括号不断覆盖 `best`，遇 `{"run_id":…, "selection":{…}}` 最终留下最内层子对象，导致 select 成功后报「解析 run_id 失败」中断当天批次；且 `cmd_start` 未处理 `already_ran_today` 导致同日重跑突破 ≤20 家/日 限额 → 已改为「排除被包含的嵌套区间后取最后一个」并补齐 `already_ran_today`/`skipped`/`no_work` 分支（退出 0、不写 state）。
- **ISS-114**（`resolved`）：`archive_plan` 在 `already_in_archive` 分支只追加 `skipped` 不产出 `deletes`，`archive_gate` 见 `creates=[]` 即判 `done` → 注销/吊销企业 01 主表记录永不删除却记录「归档成功」，长期残留并持续参与打分排名。已改为 `skipped` 同时产出 `deletes`（`reused_archive=True`），闸门纳入 `deletes` 判据，`archive_write_command` 支持仅删无建时推进 `archived`，`_archive_gate_for` 不再把裸 `archived` 判为 done。
- **ISS-115**（`resolved`，**P0**）：`parse_judicial` 命中任一项即返回字典，缺失项被补 0，导致 `执x0；终x0；失x0；限x0` 与 `执x0；终缺失；失缺失；限缺失` 风险分**同为 37.71** 且均通过零司法门槛 → 未查清企业被当作干净企业移出主榜，直接违反三态硬约束。已新增 `scoring.judicial_coverage()` 与 `weekly_local.judicial_item_count()`，四项齐全才判「查过为零」，`is_known_zero_judicial` 与集团 `_judicial_known` 同步收紧（修复后分别为 37.71 / 44.35）。
- **ISS-116**（`resolved`）：`run_backtest` 的 `pos_keys` 只用单一 `entity_key()`，而 `evaluate_event` 支持「USCC 或名称」双路匹配 → 事件带 USCC、旧快照只有名称时，同一实体既计入正样本命中又落入负样本池，合成样例精确率被算成 0.5（实际应为 1.0）。已新增 `entity_keys()` 多键对齐并以「名称→USCC」映射合并跨期分母。
- **ISS-117**（`resolved`）：① `snapshot/run.py --as-of` 回补历史快照时仍读 `issue_date` 最新账本（未来标签泄漏）；② `_snapshot_after_send` 在周报发出后重读实时 01 表（快照≠已发周报）；③ 自动快照路径只写不校验。已收敛为 `_latest_ledger_field(field, as_of=...)`、新增 `_frozen_report_input()` 优先使用冻结 records、写入后执行 `verify_sample()` 抽样回读。
- **ISS-118**（`resolved`）：① 「离线」周报测试实测调用真实 `lark-cli`（注入的 `process_runner` 未覆盖 snapshot writer）；② `.gitlab-ci.yml` 仅跑 `test_offline.py`/`test_weekly_local.py`，`test_orchestrate.py` 与 `test_snapshot.py` 从未进 CI，恰好漏掉本轮修复的编排器与回测，JS 作业还设 `allow_failure: true`；③ `ops/consistency_check.py` 匹配串写死在源码内必然自匹配。已加 `writer_module`/`snapshot_writer` 注入点 + `OfflineSnapshotWriter` 兜底（实测 `record-batch-create` 痕迹 0）、CI 改 `-p 'test_*.py'` 并移除 `allow_failure`、扫描器改由 `CONSISTENCY_TOKEN_PATTERNS` 注入且未配置时明确报「未扫描」。
