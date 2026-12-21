# 本地 W 系列濒危周报 runner

`weekly_local.py` 是单文件、仅标准库实现。W 纯逻辑与状态提交分开：Base 只读，衰减和三轴排序在内存完成；正式产物为飞书 XML 富文档，不使用旧六列 Markdown 或 `aggregate.py` 查核简报。

## 文件

- `weekly_local.py`：runner、XML 渲染、中央 lark 策略、ledger 与锁。
- `fixtures/synthetic_pool.json`：分支覆盖 fixture。
- `fixtures/legacy_full_p1.json`、`fixtures/legacy_full_p2.json`：从既有 Windows 快照复制的 380 条只读测试样本。
- `fixtures/reference_weekly.json`：文档 `ZG7fdUyoEow2OwxbTkWciWChnJu` revision 37 的已核验完整 XML 样板。
- `tests/test_weekly_local.py`：90 项离线单元测试，含 revision 37 结构契约。
- `tests/run_offline.py`：一键离线验收与缓存清理；证据写入 `tests/evidence/`。
- `tests/offline_dry_run_output.json`：合成 fixture 的完整 CLI dry-run 输出。
- `tests/legacy_dry_run_output.json`：380 条快照的完整 CLI dry-run 输出。

## 常用命令

在本目录运行：

```powershell
# 离线、无网络；完整 JSON/XML 输出到 stdout
python -X utf8 weekly_local.py --dry-run offline --fixture fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00

# 既有 380 条快照
python -X utf8 weekly_local.py --dry-run offline --fixture fixtures/legacy_full_p1.json --fixture fixtures/legacy_full_p2.json --as-of 2026-11-26T16:00:00+08:00

# 在线只读 dry-run（仅 Base record-list；本次实现未执行）
python -X utf8 weekly_local.py --dry-run online --as-of 2026-11-26T16:00:00+08:00

# 一键离线测试、CLI help、两组 dry-run 与证据汇总
python -X utf8 tests/run_offline.py

# 运行状态速查（只读：最近账本、阶段链、文档与私聊、历史已提交周）
powershell -NoProfile -ExecutionPolicy Bypass -File status.ps1

# 也可只跑单元测试
python -X utf8 -m unittest discover -s tests -v
```

真实执行命令仅供用户授权的在线验收及固定调度任务：

```powershell
python -X utf8 weekly_local.py --execute
```

## 状态与幂等

固定 run_id 形如 `signal-w5-2026-11-26`，同一 W 周不变。正式稿 ledger 依次记录：

```text
fetched → rendered → doc_created → permission_granted → dm_sent
```

恢复语义：

1. `fetched` 后复用本地记录快照。
2. `rendered` 后复用同一 XML，不重拉、不改稿。
3. `doc_created` 后绝不重新建文档；授权失败停止，不能私聊声称可查看。若请求发出后结果未落 ledger，恢复会停在 `rendered + doc_create_attempted`，要求人工核查而不是盲目重建。
4. `permission_granted` 后只补发同一 run_id 的私聊。
5. `dm_sent` 后本期仍可重跑：新建文档、再发一条私聊，账本顺延 `--r2`/`--r3`，三份历史同一周只提交一次。

一次性运行（界面「立即运行」，`trigger=adhoc`）按秒编号账本（同秒重复递增 `-2`/`-3`），私聊幂等键取该次账本名；它不推进三份历史、不占用当周，因此随后的计划任务照常发送。只有中断未完成的账本会被恢复。

近 7 天无查核日期只发“采集层本周未跑”提醒，不建空正式文档，ledger 为 `fetched → dm_sent`。

## 在线验收边界

离线测试不能证明真实 Base 分页、XML 飞书渲染、bot 授权、文档可访问性或私聊投递成功。首次在线验收应先跑在线只读 dry-run，核对 argv、字段映射和 XML，再由 lead 明确放行一次真实执行并检查文档授权、实际打开和私聊接收。旧服务器 daemon 切换由 lead 另行处理。

## 名单剔除门槛：零司法 / 破产申请

两条门槛都在 `build_report` 里、都在进名单前执行，命中即转「名单外重点观察」（不占名单行），口径说明由附录A 渲染。

- **零司法信号不进名单**（2026-12-07）：`is_known_zero_judicial()` —— `执x/终x/失x/限x` 四项**都有计数且全为 0** 才触发（`JUDICIAL_GATE = 0.0`）。**缺字段不是 0**：只有「现存无执行中案件」这类定性话术的记录视为未核实，照常排序。观察条 `kind="zero_judicial"`。集团行按全组成员司法点数之和判。
- **有破产申请的不按可触达列名**（2026-12-09 用户定版「纳入」）：`bankruptcy_open()` —— 跟进记录里 `破产申请N` / `破产审查案件N` / `破产案件N` 且 N>0 即触发（`BANKRUPTCY_RE`）。理由：可触达的前提是没进破产程序，一旦受理就得找管理人。**只报数不下结论**：页面写的是「破产申请」不是「已受理」，观察行（`kind="bankruptcy"`，排观察区最前）要求先核破产审查案号与受理裁定。`bankruptcy_count()` 的 `None`（早期记录没查过这一项）与 `0`（查过为零）严格区分，两者都不触发门槛。集团只渲染一行、成员不单列，所以成员带破产申请时写进该行 `action`（`bank_clause`）。
- 观察区上限 `MAX_OBSERVATIONS = 10`（2026-12-09 由 8 提高）：破产行优先占位，不能被前面几条存疑行挤掉。
- 回归测试：`ZeroJudicialGateTests`、`BankruptcyGateTests`（含「没查≠为零」「集团成员点名」两个边界）。

## 旧卷回挂：存量接洽主体再度出险（2026-12-08 新增，2026-12-10 改版）

名单里的企业在【0、项目登记台账】有登记、或在【1、项目信息】下有旧卷文件夹时，正文第一节「🔁 存量接洽主体再度出险（优先复盘）」逐家列出来并挂上文件夹链接——避免把老客户当新客户重新摸底。**旧卷只能证明「接触过」，对价/抵押物/债权条件必须重新核对，不得直接引用旧结论**。

**2026-12-10 用户定版：附录J 已删除**（原话「附录J可以去掉了」）。旧卷信息只在这一节出现一次，附录不再重复全量索引；超过 10 家时结尾一句「另有 N 家同样有旧卷，需要时按项目名在【1、项目信息】台账里翻」。

实现分两层，出周报本身不联网：

- `project_index.py`：抓台账两张表（`2CYRCV` 新基表、`4HdwBf` 24 年前备查）的名称/进度/阶段/业务类型/城市/区域/飞书文件夹超链接列，再爬【1、项目信息】下的文件夹树，落 `state/project_index.json`（台账 890 行、文件夹 277 个）。台账 BG 列是**超链接单元格**，从 `rich_text[].link` 取 folder token。
- `prior_projects.py`：企业名 ↔ 项目名的离线匹配（`match_rows` / `match_company`）。项目名按 `- / 【】` 切段、方括号内容单独成段（品牌常写在方括号里），削地名前缀与行业后缀；企业侧给 `full / brand / core` 三种形态。规则：全等 → 包含 → 4/3 字前缀 → 2 字品牌词开头 → 品牌名前 2~4 字撞在项目名前头。
- `weekly_local.py`：`build_report(..., project_index=...)` → `attach_prior_projects()` → `Report.prior_projects` → `_prior_xml()` 渲染正文那节（每家最多 2 个链接）。索引缺失/匹配异常一律静默降级，不阻断出稿。

刷新与排查：

```powershell
python -X utf8 weekly/project_index.py --refresh                    # 重建索引（只读打飞书）
python -X utf8 weekly/project_index.py --status                     # 上次构建时间与规模
python -X utf8 weekly/prior_projects.py --match "公司名" --verbose  # 为什么命中/不命中
python -X utf8 weekly/prior_projects.py --probe                     # 全池命中统计
```

弱证据（只靠品牌名前 2~3 字撞上）在正文标「品牌名疑似相同，宜人工确认」：2 字前缀分不出「财信」和「正东」，宁可让读者确认，也不替他下「以前做过这家」的结论。行政区划碎片（`市巴州区`、`三星镇`）一律不参与匹配。

**地名闸门（2026-12-09 加，用户 m00777 指出仁寿万达被挂成彭州/青白江万达）**：品牌名头 2~3 字撞上（`lead2`/`brandhead2`/`brandhead3`）的命中，还要再过一道地名判定——公司名剥出的地名与项目名里的地名没有交集就丢掉。县区级优先：双方都有县区时只认县区，`成都彭州-万达广场` 不能靠市名「成都」算进青白江那家。方括号品牌（`[朗基]资阳雁江-江樾和鸣`）是台账自己标的，不受地名限制，所以「朗基」的资阳、江门、重庆卷不会掉。有地名或方括号佐证的 2 字命中升为硬证据，不再标「疑似同品牌」。
