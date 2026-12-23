# 永久决策日志（DECISION_LOG）

> **铁律：本文件严格只允许追加（append-only），严禁删除或静默改写历史决策依据。**
> 若后续基于新数据推翻或调整某项决策，请新增一条 `DEC-xxx` 记录说明演进理由并引用旧编号。

---

## DEC-008 · 重构双分制风险分为严格单调正交模型并补齐 9999+ 亿机会分封顶保护

- **日期**：2026-12-23
- **决策 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **背景**：审查 `weekly/snapshot/scoring.py` 并在 380 家真实快照回放发现三项硬伤：
  1. 原 `risk_score` 对司法三态使用不匹配指数（`0.12^0.25 = 0.5886`、`未查 × 0.75 = 0.6269`），导致实际存在强制执行与终本案件的企业（`执x5、终x2`，`core=0.6117`）得分反而低于未查企业（`0.6269`），`执x1`（`0.4018`）甚至远低于查过零司法（`0.5569`）；
  2. 原 `risk_score` 混入 `财产线索数`，与 `opp_score` 重复计入资产维度，破坏双分制正交性；
  3. 原 `opp_score` 未对历史免费页 `9999+亿` 封顶值做保护，导致城投/市政设计院直接拿 `100.0` 满分，违背附录 F 承诺。
- **方案**：
  1. `risk_score` 改为统一正交公式 `core = base^0.60 × js_eff^0.40`，`js_eff` 严格单调映射：`查过全0 = 0.12 < 未查 = 0.18 < 有司法 = 0.25 + 0.75 × log_norm(raw_j, 3000)`；
  2. 统一司法严重度权重为 `失信 3.0 > 终本 2.5 > 被执行 1.5 > 限高 0.5`（同步 `query/spool/core.py:build_summary`）；
  3. `opp_score` 增加 `_effective_estimate()`，将备注含 `页面/9999` 且 `≥1000 亿` 的封顶值保守压至 `10.0` 亿；
  4. 保留 `WEEKLY_SCORING=legacy` 完整旧公式作回测对照组。
- **潜在影响**：历史 04 表早期批次（旧双分制）与新批次的风险分绝对值存在量纲校准差异，后续回测应按版本号或统一用新公式离线重算对照；周报榜单中城投/设计院免费页封顶异常排名将被合理回落（如 `100.0 → 47.49`）。

---

## DEC-009 · 04 表在兼容线上 21 列前提下冻结 Point-in-Time 明细并引入独立防泄漏回测引擎

- **日期**：2026-12-23
- **决策 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **背景**：04 表核心业务目标是利用已破产企业做历史回测，检验系统能否提前预警。审查发现：现有 04 表 `是否在观察区` 恒为 `False`、`统一社会信用代码` 未填充、集团成员上榜标记全 `False`，且 `构成明细` 缺少信号日/查核日/窗口状态/破产申请数，导致无法独立还原破产前状态与拦截未来信息泄漏；但若直接往 `FIELD_TYPES` 硬加未在飞书建好的新列，会导致线上写入立刻报错。
- **方案**：
  1. 严格兼容现有线上 21 字段：打通 `watch_keys` 激活 `是否在观察区`、透传 `统一社会信用代码`、支持集团名反标 `是否进周报名单`；
  2. 将 Point-in-Time 要素（综合分/来源/窗口/信号日/查核日/破产申请/欠税/交叉源）结构化冻结进 `构成明细` 文本列，并提供 `parse_detail_snapshot()` 反解；
  3. 新增纯标准库 `weekly/snapshot/backtest.py`，将「破产事件真值」与「04 表只增不改快照」解耦关联，强制校验 `snapshot_date < event_date`、无未来时间戳倒挂、且快照时未出现破产申请/关闭，严格区分 `true_early_warning` 与 `post_hoc_match`。
- **潜在影响**：线上 04 表零停机平滑升级；同时保留 `OPTIONAL_BACKTEST_FIELDS` 供二期在飞书 UI 扩列或建独立事件表时参考。

---

## DEC-010 · 抽出 `common/runtime.py` 统一运行时配置并使用键级唯一占位符

- **日期**：2026-12-23
- **决策 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **背景**：`query/spool/runtime.py` 与 `weekly/runtime.py` 完全复制粘贴，且缺省占位符全部相同（`"__RUNTIME_CONFIG_MISSING__"`），导致未配置环境下离线测试中 `tbl_pool == tbl_archive` 发生碰撞，前任开发者被迫将 `ARCHIVE_TABLE_ID` 硬编码为 `"__TABLE_ARCHIVE_REMOVED__"`，造成生产 03 归档链路彻底失效。
- **方案**：建立 `common/runtime.py` 作为单一事实源，`base_token` 保留 `"__RUNTIME_CONFIG_MISSING__"` 以兼容既有联网跳过判断，其余表 ID 生成键级唯一占位符 `"__RUNTIME_CONFIG_MISSING_<KEY>__"`，并以 `is_placeholder()` 统一拦截真实 `lark-cli` 调用。
- **潜在影响**：恢复生产 03 归档可用性，同时保证公开仓库新克隆的离线单测 100% 通过。

---

## DEC-011 · 在 GitHub 根目录建立 `agent/` 多 Agent 共享记忆中枢与永久追加日志体系

- **日期**：2026-12-23
- **决策 Agent**：Antigravity（Session `20261223-Antigravity-001`）
- **背景**：项目需在 Antigravity、Claude Code、DeepSeek Harness（DSH）、WorkBuddy 等多 Agent 间长期接力，但不同 Agent 缺乏共享记忆且容易在会话切换时遗漏规则、覆盖交接或重复踩坑。
- **方案**：在仓库根目录建立独立于任何工具链的 `agent/` 目录（唯一入口 `agent/README.md` + 业务/架构/数据/状态/问题/测试/决策文档 + `handoff/` + 严格追加 `logs/`），明确公开仓库零敏感信息原则与每轮强制检查清单。
- **潜在影响**：后续所有 Agent 必须遵循 `agent/README.md` 接手与收尾更新规范，形成可持续复用的长期工程记忆资产。

---

## DEC-012 · 司法三态完整性判据统一为「四项计数齐全」

- **日期**：2026-12-23
- **决策 Agent**：WorkBuddy（Session `20261223-WorkBuddy-001`）
- **背景**：`DEC-003` 已定「三态不可合并」，但实现层只把「整列为空」当作未查。`parse_judicial` 命中任意一项即返回字典，调用方按缺失补 0，于是「执x0；终缺失；失缺失；限缺失」与四项全 0 得到完全相同的风险分（实测均 37.71）并通过零司法门槛。这是对 `DEC-003` 的实现级违反，而非新口径。
- **方案**：新增 `judicial_coverage` / `judicial_item_count` 作为唯一完整性判据。规则：四项齐全且加权为 0 → 查过为零（0.12 档）；缺项且已知计数为 0 → 未查（0.18 档）；缺项但已知计数 >0 → 按有司法记录取已知下界，不因缺项降级。`weekly/snapshot/scoring.py` 与 `weekly/weekly_local.py` 共用同一语义。
- **潜在影响**：部分填写司法的历史记录风险分上升（实测 37.71 → 44.35），会重新进入主榜排序。这是修复目的而非副作用：这些企业此前被错误地当作已核实的干净企业。集团行判据同步收紧为「全体成员四项齐全」。
- **依据**：`BUSINESS_LOGIC.md` 三态约束、`DATA_DICTIONARY.md` 司法标签口径。

---

## DEC-013 · 归档「已在 03」必须同时删 01，`archived` 不等于闭环

- **日期**：2026-12-23
- **决策 Agent**：WorkBuddy（Session `20261223-WorkBuddy-001`）
- **背景**：归档链路的目标是「01 出池、03 留档」。旧实现把「03 已有同名记录」等同于「本批归档已完成」，只跳过创建、不删 01，闸门还判 done。结果是主表逐周膨胀且日志显示成功。
- **方案**：`archive_plan` 对 `already_in_archive` 同时产出 `deletes`（标 `reused_archive=True`）；`archive_gate` 的 done 判据必须包含 01 待删项为空的检查；`_archive_gate_for` 不再把裸 `archived` 状态判为 done，只有存在 `archive_delete_response.json` 或计划中确无待删项才闭环。
- **潜在影响**：`archive-write` 在无新建记录时也会推进状态到 `archived`，`archive-purge` 相应容忍缺失的回读文件。归档流程的「完成」含义从严：03 建好但 01 未删会持续报 pending 并阻止 notify。
- **依据**：`PROJECT_MEMORY.md` 表 04 只增不改与表 01 出池纪律；`ARCHITECTURE.md` 归档三步链。

---

## DEC-014 · 回测实体对齐统一使用多键集合并以映射去重分母

- **日期**：2026-12-23
- **决策 Agent**：WorkBuddy（Session `20261223-WorkBuddy-001`）
- **背景**：`DEC-009` 定义「实体对齐优先 USCC，缺失退化名称」，但 `run_backtest` 只用单一键。事件带 USCC、旧快照缺 USCC 时，同一企业被判为提前预警的同时又计入负样本误报，精确率被系统性低估（实测 1.0 → 0.5）。
- **方案**：新增 `entity_keys()` 返回 USCC 与标准化名称的键集合；正样本键集与负样本键集均用该集合；以「名称→USCC」映射把跨期同一实体在 `universe_entities` 中合并为一家。`evaluate_event` 的匹配逻辑不变。
- **潜在影响**：历史回测结果会变化，方向是精确率上升、负样本数下降。此前基于该引擎得出的精确率结论需重跑后才可引用。
- **依据**：`backtest.py` 防泄漏铁律第 4 条；`BUSINESS_LOGIC.md` 回测章节。

---

## DEC-015 · 快照数据源优先本期冻结输入，离线测试必须可注入 IO 通道

- **日期**：2026-12-23
- **决策 Agent**：WorkBuddy（Session `20261223-WorkBuddy-001`）
- **背景**：两点并列。① 周报发出后的 04 快照重读实时 01 表，若期间表内变动则快照与已发周报不一致，回测的 Point-in-Time 前提被破坏。② `_snapshot_after_send` 硬编码 import 真实 writer，测试无法隔离，在配置完整的机器上跑测试会触达真实表。
- **方案**：`_snapshot_after_send` 增加 `records` 参数，优先使用本期 `records_*.json` 冻结输入，缺失时才回退实时表；同时增加 `writer_module` 参数，`execute_weekly` 透传 `snapshot_writer`。写入后统一执行 `verify_sample` 回读并把失败计入 `ok=False`。测试侧以模块级 guard 兜底，任何用例都无法绕过。
- **潜在影响**：快照与周报严格对应；自动路径新增回读开销（默认抽样 3 条）。离线测试不再证明「真实 04 写入可用」，该结论只能由在线只读/写入验收提供。
- **依据**：`PROJECT_MEMORY.md` 表 04 只增不改；`TEST_STATUS.md` 「离线测试无需联网」的既有声明此前不成立。
