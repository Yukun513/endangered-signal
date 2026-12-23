# 系统架构说明（ARCHITECTURE）

## 一、核心架构原则

1. **严格单向读写隔离**：
   - `query/`（查数层）：唯一允许修改飞书 Base 表 01（信号池）与表 03（已出池归档）的入口。
   - `weekly/`（周报层）：对表 01 **只读**，负责内存打分、周报 XML 渲染、云文档创建与私聊交付；下属 `weekly/snapshot/` 仅向表 04（分数快照）追加写入。
2. **纯标准库约束**：核心 Python 逻辑（`common/`、`query/`、`weekly/`、`ops/`）全部使用 Python 3.12+ 标准库，不引入第三方 Python 包，降低本机长期运行依赖崩溃面。
3. **Fail-Closed 安全闸门**：
   - 基础设施标识统一由 `common/runtime.py` 从 `state/runtime.json` 读取；缺失时返回键级唯一占位值，允许离线测试正常运行，但真实 `lark-cli` 出口自动拒绝执行。
   - 写入前强校验 schema、白名单、乐观并发冲突与 payload SHA-256；写入后强制逐条 `record-get` 回读校验，绝不信任写入响应 `ok=true`。

---

## 二、仓库目录结构

```text
endangered-signal/
├── agent/                        # 多 Agent 共享记忆与永久交接中枢
├── common/                       # 跨层共享基础库（单一事实源）
│   └── runtime.py                # 统一运行时配置加载与键级唯一占位符
├── query/                        # 查数层（采集 → 归一化 → 写回 01 → 归档 03 → 通知）
│   ├── signal_pool.py            # CLI 总入口（14 个子命令）
│   ├── orchestrate.py            # 确定性编排器（start / finish / status）
│   ├── qcc_batch3_v2.js          # 浏览器端企查查主采集脚本（限频 + 412 分型）
│   ├── qcc_banner.js             # 渲染页横幅与公司详情合并提取脚本（两请求模式）
│   ├── spool/
│   │   ├── core.py               # 纯函数数据规则、字段白名单、归档计划、摘要构建
│   │   ├── executor.py           # RunStore 生命周期、串行写回回读、封存、归档执行
│   │   ├── lark_cli.py           # 查数层统一 lark-cli 安全网关（fail-closed）
│   │   ├── cli.py                # 子命令参数面与退出码映射
│   │   └── runtime.py            # 委托 common.runtime 的薄兼容层
│   ├── references/               # runbook / field-mapping / schedule_prompt / legacy-cc
│   └── tests/                    # 61 项 Python 单测 + 18 项 Node.js 脚本测试
├── weekly/                       # 周报层（只读 01 → 双分制排序 → 云文档 → 私聊 → 04 快照）
│   ├── weekly_local.py           # 周报主 runner（解析/排序/轮换/XML 渲染/账本状态机）
│   ├── runtime.py                # 委托 common.runtime 的薄兼容层
│   ├── prior_projects.py         # 存量台账/项目文件夹历史匹配
│   ├── project_index.py          # 离线抓取项目台账索引
│   ├── realestate.py             # 房企股权与拿地事实账匹配挂载
│   ├── realestate_prefetch.py    # 企查查 MCP 预查名单与合并工具
│   ├── snapshot/
│   │   ├── scoring.py            # 双分制打分公式真值（风险分/机会分/综合分/交叉验证/欠税）
│   │   ├── core.py               # 04 表三类记录构建、Point-in-Time 明细冻结与解析
│   │   ├── writer.py             # 04 表分页读、分批写、抽样回读（锚定包目录防跨盘崩）
│   │   ├── run.py                # 04 表快照独立 CLI
│   │   └── backtest.py           # 04 表防未来信息泄漏历史回测引擎
│   ├── fixtures/                 # 合成用例与 380 条脱敏结构快照样本
│   └── tests/                    # 175 项周报/快照/回测离线单测
├── ops/                          # 运维与风控工具
│   ├── reconcile.py              # 会话外对账（查投递无产出/会话中途死亡）
│   ├── consistency_check.py      # RRULE 与文档节奏漂移检查 + 凭据卫生检查
│   ├── daily-backup.ps1          # 每日本地与远端备份脚本
│   └── README-浏览器工具恢复.md   # Chrome DevTools MCP 恢复说明
├── runtime.example.json          # 运行时配置占位模板（真实文件位于 state/runtime.json，不入库）
└── README.md                     # 项目总览
```

---

## 三、端到端数据流

```text
[上海票交所月榜 / 集团反查] ──(人工/批量导入)──▶ [飞书 Base 表 01: 信号池]
                                                        │
        ┌───────────────────────────────────────────────┘
        ▼
[query/orchestrate.py start / select] ── 全分页读实时表01 → 选 ≤20 家 (新记录优先→最久回查，跳过待复核)
        │                              └─ 识别 already_ran_today / skipped / no_work → 退出 0 且不写 state（防同日重复跑破 ≤20 限额）
        │
        ▼
[Chrome DevTools MCP + qcc_batch3_v2.js + qcc_banner.js] ── 限频采集 (两请求模式: search + firm 导航)
        │
        ▼
[merge-banner → normalize] ── 严格 rid+keyNo 绑定 → 生成同源 payload.json + preview.json + sha256
        │
        ▼
[query/orchestrate.py finish]
  ├── dry-run (仅读 schema + 乐观并发冲突预检)
  ├── write-one → 立即 record-get 回读校验
  ├── write-rest (≤19 条串行) → 逐条回读校验 (_write_and_verify_one)
  ├── verify (全量逐 rid 回读 → 生成 seal.json)
  ├── 若有注销/吊销 → archive-plan → archive-write (写表03+回读) → archive-purge (删表01)
  │     └─ 已在 03 的企业仍产出 delete（reused_archive=True）；01 未删净则 archive_gate 保持 pending
  └── notify (仅私聊固定用户；任何阶段失败立即 alert 并停止)

        ════════════════════ 周四 16:00 定时任务 ════════════════════

[weekly/weekly_local.py --execute]
  ├── 只读全分页拉取 表 01 → 落盘 fetched 快照
  ├── compose_report():
  │     ├── 双分制打分 (调用 weekly/snapshot/scoring.py)
  │     ├── 川渝地域闸门 + 集团聚合 + 零司法/破产申请门槛
  │     ├── _select_lineup(): 10 行轮换 (7 在跟 + 3 新面孔 + 6+4 挑战位 + 集团≤3)
  │     ├── 挂载 prior_projects 与 realestate_facts 离线事实账
  │     └── 渲染飞书 XML 富文档 + 摘要
  ├── docs +create (bot 建文档) → 强校验 permission_grant == granted
  ├── im +messages-send (bot 私聊，带幂等键)
  ├── 若非 adhoc 预览 → 更新 last_sent.json 与三份周历史
  └── _snapshot_after_send() → 调用 snapshot/core+writer 将全池冻结写入 表 04（含上榜与观察区标记）
        ├─ 输入源：优先本期已冻结的 records_*.json（_frozen_report_input），不重读实时表01
        └─ 写入后执行 verify_sample() 抽样回读，失败计入 ok=False
```

---

## 四、关键模块接口速查

- **统一配置**：`common.runtime.runtime_config()` / `placeholder_for(key)` / `is_placeholder(value)`（支持 `SIGNAL_RUNTIME_CONFIG` 环境变量）。
- **查数核心**：`query/spool/core.py`：`select_batch`, `normalize_entry`, `make_payload`, `prewrite_conflicts`, `archive_plan`, `archive_gate`。
- **查数执行**：`query/spool/executor.py`：`_write_and_verify_one`, `select_command`, `normalize_command`, `dry_run_command`, `write_one_command`, `write_rest_command`, `verify_command`, `archive_*_command`, `notify_command`, `alert_command`。
- **双分制打分**：`weekly/snapshot/scoring.py`：`risk_score`, `opp_score`, `total_score`, `classify_source`, `parse_judicial`, `judicial_coverage`, `tax_notices`, `is_cross_hit`, `halflife_for`, `JUDICIAL_KEYS`。
- **04 表快照与回测**：`weekly/snapshot/core.py`：`score_one`, `rank_all`, `build_detail_records`, `parse_detail_snapshot`, `validate_records`；`weekly/snapshot/backtest.py`：`validate_point_in_time`, `entity_keys`, `evaluate_event`, `run_backtest`；`weekly/snapshot/run.py`：`_latest_ledger_field(field, as_of=...)`。
- **周报主流程**：`weekly/weekly_local.py`：`_select_lineup`, `build_report`, `render_xml`, `dry_run_report`, `execute_weekly`, `_frozen_report_input`, `_snapshot_after_send`, `judicial_item_count`, `is_known_zero_judicial`。

---

## 五、常用运行与离线测试命令

全部离线测试无需联网、不产生任何外部写入：

```bash
# 1. 语法编译全检
python3 -X utf8 -m compileall -q common ops query weekly

# 2. 查数层 Python 单测（61 项，含 test_offline.py 与 test_orchestrate.py）
python3 -X utf8 -m unittest discover -s query/tests -p 'test_*.py' -v

# 3. 企查查浏览器脚本测试（18 项）
node --test query/tests/test_qcc_scripts.js

# 4. 周报层 + 04 表快照 + 回测单测（175 项，174 通过 + 1 联网跳过）
cd weekly && python3 -X utf8 -m unittest discover -s tests -p 'test_*.py' -v

# 5. 周报离线 dry-run（合成样例）
cd weekly && python3 -X utf8 weekly_local.py --dry-run offline \
  --fixture fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00

# 6. 会话外对账只读检查（无本机 schedule.json 时安全降级）
python3 -X utf8 ops/reconcile.py --status
```

> **测试 IO 隔离机制**：周报与快照的离线测试通过两层防线下发「不发真实请求」保证：① `execute_weekly(..., snapshot_writer=...)` 与 `_snapshot_after_send(..., records=..., writer_module=...)` 提供显式注入点；② `weekly/tests/test_weekly_local.py` 模块级 `_install_offline_guard()` 兜底，把默认 writer 替换为 `OfflineSnapshotWriter`。判定标准是在生产机的真实 `lark-cli` 环境下跑周报测试，`record-batch-create` 痕迹应为 **0**。
>
> **敏感标识扫描**：`ops/consistency_check.py` 不再内置匹配串（避免 `git grep` 命中扫描器自身），需通过 `CONSISTENCY_TOKEN_PATTERNS` 环境变量注入；未配置时明确输出「未扫描」而非「已清零」。

> **Windows 沙箱提示**：若在启用了批量删除保护的本地 agent 环境中运行单测，需设置 `CODEBUDDY_SAFE_DELETE_ENABLED=0` 避免 `tearDown` 清理临时目录被拦。

---

## 六、已知架构技术债（后续演进方向）

1. **`lark-cli` 网关尚未完全收敛**：目前 `query/spool/lark_cli.py`、`weekly/weekly_local.py`、`weekly/snapshot/writer.py`、`ops/reconcile.py` 仍有 4 套各自封装的 `subprocess` 调用，且 `weekly_local.py` 读表仍用 `--as user` 而其余用 `--as bot`。
2. **`weekly/weekly_local.py` 仍偏大（约 3,770 行）**：已抽出 `_select_lineup`，但 `render_xml`（~510 行）和 `build_report` 其余阶段仍可进一步按「构图/渲染/执行」拆分为同目录纯标准库子模块。
3. **两份 JS 采集脚本字段提取重复**：`qcc_batch3_v2.js` 与 `qcc_banner.js` 重复维护 `companyDetail` 提取逻辑。
4. **一次性历史补丁脚本混在主目录**：如 `ops/peek_session.py`、`ops/verify_patch.py`、`ops/verify-patch.cjs`、`query/_backfill_archive.py`、`weekly/remove_unlocatable.py`、`query/references/legacy-cc/`，待归档清理。
