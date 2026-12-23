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
