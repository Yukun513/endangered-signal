---
name: signal-pool-ops
description: "濒危企业信号池每天自动查数：实时Base选批（新记录优先、老企业按最久未查轮转回查、待复核永久跳过，最多20家）、Chrome DevTools MCP企查查采集、确定性归一化/dry-run/单条验证/串行写回/逐rid回读/续点、灯泡私聊成功或异常。周四周报归独立模块。"
---

# 信号池查数与 Base 写回（signal-pool-ops）

> 供 DSH Agent 按固定 runbook 执行。不得临场改字段、阈值、身份匹配或写入顺序。
> 本包以用户本地 CC 的同名包为基座适配；旧周一服务器周报、提醒后人工完成、50/100 家批量和静默失败口径全部废止。

## 1. 固定配置

| 项 | 定版值 |
|---|---|
| Base / Table | `NtirbnCCTamOyusWDUJcfR3cnVc` / `tblKTZrkVd89qgd6` |
| lark profile / 身份 | 一律 `--profile claude-app`；Base/IM 一律 `--as bot`（灯泡） |
| 频率 | 每天 09:30，DSH `target=new_once`；本 skill 不自行创建任务 |
| 批量 | 每批硬性 `<=20`；优先级：① 从未查过的新记录（按实时表序）→ ② 已完成且上次有数据的企业，按「上次查数日期最久」轮转回查 → ③ 待复核（无数据）永久跳过 |
| 成功通知 | 仅灯泡私聊 `ou_7ab581ba002c795220978c2b5e37f5c1`，不自动发群 |
| 浏览器 | 已接入 DSH 的 `mcp__chrome-devtools__*`，版本 1.14.0 |
| 工作目录 | `D:\qcc-work\signal-automation\query`，运行产物在 `runs/<run_id>/` |
| 周报 | 周四独立周报模块；本 skill 不生成、不发送周报 |

## 2. 必读与入口

1. 按 [`references/runbook.md`](references/runbook.md) 的固定顺序操作；字段口径只认 [`references/field-mapping.md`](references/field-mapping.md)。
2. Python 3.10+，仅标准库。统一入口：

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --help
```

3. 子命令：`select →（浏览器采集/merge-banner）→ normalize → dry-run → write-one → write-rest → verify → notify`。崩溃先 `resume`；被 425/412 打断的横幅采集用只读 `banner-pending --run-id` 续点。不得跳步。
4. `write-one`、`write-rest`、成功 `notify` 和异常 `alert` 的真实外部动作需要 `--live`；定时任务 prompt 中的用户持续授权即为依据。离线/验收只用 dry-run 或 fake runner。

## 3. 不可违反的安全规则

- 选批只认实时 Base 的命名字段和完整分页；不使用旧 `targets/rids/todo/update_plan` 当队列。`203/241复核+257起` 仅为历史快照提示，运行时重算。
- **一天最多一批**（2026-11-26 定版，守「每日 ≤20 家」防风控）：`select` 若发现当天已有写回批次，会返回 `state=already_ran_today`、退出码 0，不再开第二批。界面「立即运行」当天跑过后，随后的计划任务应报告「今日批次已完成，跳过」，既不算失败也不影响每日节奏；确需补跑才加 `--allow-second-batch`。
- 完成标记仅为跟进记录里的 `MM-DD查核(本地CC)` 或 `MM-DD查核(DSH)`；`查核日期` 本身不是完成标记。复核记录不占完成标记。
- 复核标记是终态（2026-12-07 定版）：首次查数拿不到财产线索/预估价值就标 `待复核`，此后选批一律跳过，不再重复消耗企查查请求。新记录查完后自动轮转「已完成且有数据」的企业做更新（按最近查核日期从旧到新），回查若取不到估值则沿用上次线索/估值/价值档，不覆盖成待评。人工处理完（补数据或改口径）后清标记才会回到新记录队列。
- 只有唯一“企业全名完全一致 + keyNo”候选才绑定。单候选非精确、同名多 keyNo、更名、无结果均待复核；东方电气集团大件物流有限公司 → 中国物流集团重装物流有限公司是人工更名映射示例，不得盲选。
- 缺字段不是 0；司法执/终/失/限缺失写“缺失”并待复核。`999+` 保留下限，`9999+亿` 等封顶估值写 `null/待评`，横幅未渲染写 `null`。
- `债务人`、rid、`综合分` 永不写入；企查分只进跟进记录。跟进记录追加，不能覆盖历史。
- 写字段和 select 选项必须以本次运行时 `field-list` 为准；schema、权限、验证码、浏览器、`__INITIAL_STATE__` 或回读异常立即停止。
- dry-run 经中央 denylist 只允许 `record-list`、`field-list`、`record-get`，不调用 docs/IM/Base 写命令；实际 argv 逐条打印并存入 `lark-argv.jsonl`。
- `dry1.json` 是 `{"update_records":{...}}` 请求体；历史 `test_one.json` 是 record-get 形状，绝不是 upsert 输入。单条和剩余写入都走 `+record-batch-update`。
- 响应 `ok==true` 不足以证明成功：写 1 条后立即逐字段 `record-get`，剩余至多 19 条逐 rid 串行写并回读，最后全量逐 rid 回读封存。

## 4. 失败与通知

- 正常路径全自动，不中途询问；任何异常不得静默成功。
- 浏览器/验证码/权限/schema/hash/并发冲突/写回/回读异常：停止后续写入，保留 run 目录，并按 runbook 调用 `alert --live` 灯泡私聊告警。
- 限频（2026-12-09 实测）：一批 20 家要打 60 次请求，连发时第 41 次即 425。采集脚本默认每请求 1.2–2.5s 抖动、每 5 家歇 3 分钟、425/429 退避 30s/60s/120s 重试 3 次；**不要调小或关掉**。`425/429` 用尽后隔约 3 小时走 `banner-pending` 续点。`412` 要看分型（2026-12-14 定版）：脚本返回的 `fatal` 里带 `kind=`，`kind=frequency`（页面标题「用户验证」、文案「操作过于频繁，验证后再操作」）是频控验证码，**不是封号**——截图留证、人工点掉验证码后立刻用 `banner-pending` 续跑同一批；`kind=account`（「账号使用异常」）才是账号级风控，立即停整天并告警，重试只会加重；`kind=unknown` 判不出来按 `account` 处理。两种都不许自动重试。
- 两请求模式（2026-12-10 定版，默认建议）：非会员日额度实测约 40–51 次，老三请求流程（search+firm fetch+导航）20 家要 60 次，必然第 12 家前后 425 打死、当天零写入。加 `window.__batch3SearchOnly = true` 后每家只发 2 次（search + 导航），公司数据改从渲染页 `__INITIAL_STATE__.company.companyDetail` 取（与 fetch 同源同值，已实测），横幅仍取渲染页文本；20 家 40 次即可落在额度内。不加该开关即回退老流程。细节见 `references/runbook.md` B2。
- 私聊失败也要返回非零并保留本地 `notification_preview.json`；不得改用群发兜底。
- 成功通知只在 `seal.json` 存在且全量回读通过后发送。

## 5. 退出码

| 码 | 含义 |
|---|---|
| 0 | 当前子命令成功（不代表整批已完成，须看 manifest） |
| 10 | 中央安全策略/dry-run denylist 拒绝 |
| 11 / 12 | lark 进程失败 / 未满足 `ok==true` |
| 13 / 14 | schema 漂移 / 选批错误 |
| 15 | 状态或批锁冲突 |
| 16 | 债务人、跟进记录或续点并发冲突 |
| 17 / 18 / 19 | 回读核验失败 / QCC 数据或状态漂移 / payload 或 hash 错误 |
| 70 | 其他未分类异常，均按失败处理 |

## 6. 离线测试与验收边界

```powershell
python -X utf8 -m unittest discover -s C:\Users\ljadmin\.agents\skills\signal-pool-ops\tests -p test_offline.py -v
node --test C:\Users\ljadmin\.agents\skills\signal-pool-ops\tests\test_qcc_scripts.js
```

测试全部使用 fixtures、内存 fake Base/IM 和 mock fetch，不联网。历史 CC 周报/提醒脚本只在 `references/legacy-cc/` 留档，禁止运行。定时任务原文见 [`references/schedule_prompt.md`](references/schedule_prompt.md)，在线验收见 [`references/online_acceptance.md`](references/online_acceptance.md)。
