# 信号池自动化验收完成记录（2026-11-26）

## 最终结构：两个技能 + 两个自动化任务

### 技能（各管一条规范）

| 技能 | 职责 | 位置 |
|---|---|---|
| `signal-pool-ops` | 查数与 Base 写回规范：选批、Chrome 采集、归一化、dry-run、单条验证、串行写回、逐 rid 回读、异常告警 | `C:\Users\ljadmin\.agents\skills\signal-pool-ops` |
| `signal-weekly-report` | 周报唯一规范：内容三问、列式、黑话、硬纪律，以及 runner 执行/dry-run/ledger 恢复/验收 | `C:\Users\ljadmin\.agents\skills\signal-weekly-report` |

原先拆出的 `signal-weekly-local`（只讲 runner）已合并进 `signal-weekly-report` 并删除，避免同一件事两处规范。

### 为什么保留两个自动化任务

查数是 **每 3 天 09:30**，周报是 **每周四 16:00**。3 与 7 互质，单条 RRULE 无法同时表达这两种周期与时刻；若强行合并，必须再加一层按日期判断的分发脚本，两个独立任务被耦合到同一段逻辑里，一处出错会同时影响两者。因此保留两个任务，各自独立暂停/重试/告警。

| 任务 | id | 首次运行 | 周期 |
|---|---|---|---|
| 每3天执行信号池查数与Base写回 | schedule-07f5b81f-492d-4917-8ba9-d189a0488b34 | 2026-11-27 09:30 | 每 3 天 09:30 |
| 生成并私聊 W 系列濒危周报 | schedule-ac584a44-6a59-48d8-bbe1-97979a008919 | 2026-12-03 16:00 | 每周四 16:00 |

两者均 `target=new_once`、`status=active`、时区 Asia/Shanghai，prompt 只调用对应技能并执行固定 runner，不临场组稿、不换身份。

## 简洁规则（2026-11-26 增补，治「每周复读」）

用户提供旧版周报 skill 后，将其「简洁规则」与「只管周报、不管查数」的边界并入 `signal-weekly-report`，并在 runner 中真实实现：

| 规则 | 实现 | 状态文件 |
|---|---|---|
| 只说新事：上期报过且数值未变不再复述 | `_news_items` + `suppressed_news`，渲染时跳过被抑制的结论条目 | `news_history.json` |
| 名单变动点名：新进/移出，常驻行不点 | `_list_changes`，结论段固定一条「名单变动」 | `list_history.json` |
| 在榜行压缩：连续 ≥2 期且证据未变 | `_compress_stale_rows` → 违约证据列压成「证据同上期，明细见 Base」 | `evidence_history.json` |

配套修正与增补：

- 修掉一个真实老 bug：`_streak` 从本期开始计数，而 `list_history` 只在本期发送后写入，导致「连续第 N 期在榜」永远算成 1。改为从 `week-1` 往回数并补本期。
- 三份历史均只在 `dm_sent` 后提交；dry-run 不写。
- 触达建议统一补「触达前必核程序现状」半句（口径红线）。
- 结论条数改为随新信息浮动（2~5 条均可），`优先关注` 与 `名单变动` 为必报项，不再为凑 4~5 条复述上期。
- 用 W5 记录快照离线重算，已回填 W5 的 `evidence_history` 与 `news_history`，下周（W6）即生效，不必等一周。
- 离线测试从 21 项增至 **25 项全通过**，新增：名单变动点名、未变项抑制、在榜行压缩、证据变化则不压缩。
- 以 W6（as-of 2026-11-28）做在线只读复核，真实数据上确认：7 行中 6 行压缩为「证据同上期」；名单变动点名新进「四川九洲芯辰微波科技有限公司」、移出「南充商投置地有限责任公司」；3 条未变结论被抑制，结论段收敛为 3 条。

## 界面「立即运行」语义（2026-11-26 定版）

需求：点「立即运行」只跑一次，不影响既定的自动化任务。

**周报**：DSH 的「立即运行」与计划投递共用同一条 prompt，runner 按触发时刻自行判定，无需额外参数。

| 触发时刻 | trigger | 账本 | 是否推进当周历史 |
|---|---|---|---|
| 周四 16:00 ± 30 分 | `scheduled` | `ledger\<run_id>.json` | 是 |
| 其他时刻（含随手点立即运行） | `adhoc` | `ledger\<run_id>--adhoc-<分钟>.json` | 否 |

- 一次性运行不会占用当周，随后的计划任务照常发送，不会被顶掉。
- 同一分钟重复点击按账本去重，返回 `skipped_already_sent`。
- 可用 `--trigger scheduled|adhoc` 强制，默认 `auto`。
- 新增 3 项测试：一次性运行不生成三份历史且计划任务随后仍发送；同分钟去重；按时刻判定与强制覆盖。周报测试 **28 项全通过**。

**查数**：`select` 本身每次都生成新 run_id，天然是一次性；但同日连点会突破「每日 ≤20 家」防风控纪律，故加日内闸门：

- 当天已有写回批次 → `select` 返回 `state=already_ran_today`、退出码 0，不开第二批；
- 计划任务遇到该状态应报「今日批次已完成，跳过」，不算失败，3 天节奏不变；
- 确需补跑加 `--allow-second-batch`。

## 已上线

### 首轮真实验收证据

查数批次 `spool-20261126-fb85a167`：

- 实时 Base 380 条，原生 `GET /records` 完整分页，真实 record_id。
- Chrome MCP 采集 20/20 精确全名+keyNo，无歧义；横幅 16 有值、4 未渲染（未写 0）。
- 写回：首条验证 → 剩余 19 条串行 → 全量 verify `all_ok=true`、`readback_count=20`，`seal.json` 已生成。
- 成功通知已由灯泡私聊送达。

周报 `signal-w5-2026-11-26`：

- 380 条 → 7 行推荐、7 条观察，XML 对齐样板 revision 37。
- 云文档：https://vzyjg03bu3.feishu.cn/docx/X0nNd4VziopPJMxoySCcUf8znBr
- 授权 `permission_grant.status=granted / perm=full_access`，用户已确认可正常打开。
- ledger 五阶段完整到 `dm_sent`，私聊送达；重复执行返回 `skipped_already_sent`。

### 旧调度切换

- Windows `SignalPool Check Reminder`：已 **Disabled**（保留用于回滚）。
- Windows `SignalPool Weekly Report`：原本 Disabled，保持不动。
- 服务器旧周报 daemon：**尚未停止**，需在首批周四任务成功后再停其触发与推送分支。

## 本轮修掉的真实兼容问题

1. `lark-cli` 在 Windows 下无法以 `lark-cli` 名直接 CreateProcess → 解析为 `lark-cli.cmd`。
2. `+record-list` 不返回 `record_id` → 在线选批改用原生 `GET /records`（保留离线夹具走旧路径）。
3. `+record-get` 的 `--json` 是请求体不是输出格式 → 统一改 `--format json`。
4. `+record-get` 返回 `record_id_list + fields + 行数组` → 解析器支持并严格按 expected rid 匹配。
5. `field-list` 字段顺序不稳定导致 schema 哈希误报 → 改为按字段名排序后计算语义指纹。
6. 内联 JSON 在 Windows 下偶发 `The system cannot find the path specified` → 在线写入改为 run 目录相对 JSON 文件。
7. `--text` 含换行会切到 user 身份并要求 `im:message.send_as_user` → 摘要改为单行。
8. 测试假设 `state` 目录不存在 → 改为断言 dry-run 前后 state 字节不变。

## 回滚

1. `schedule_edit` 暂停两个任务。
2. `Enable-ScheduledTask -TaskName 'SignalPool Check Reminder'` 恢复旧提醒。
3. 若需回到服务器周报：停止本地周四任务的 `--execute` 调度，恢复服务器 daemon 触发；不要两端同时发报。
4. 已创建的云文档与已发送私聊不会随代码回滚消失，撤回需另行确认。

## 待办

- 服务器旧周报 daemon 的触发与“确认发群”分支，需在本地周四任务成功跑过一轮后停用。
- `GROUP_OVERRIDES`（朗基系）是 2026-11-18 人工快照，每期出稿后应复核后更新。
