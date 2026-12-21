# 濒危企业信号监测 · 复现手册

> 目标：换一台机器、换一个人，按本文件从零把这套「每天查数写 Base + 每周四出周报并私聊」的全自动流程跑起来，并能判断它到底成功还是失败。
> 本文件由实测整理：2026-12-03 复核，文中所有命令都在当天实跑验证过（见第 6 节）。
> 配套：`README.md`（仓库结构与硬纪律）、`query/references/runbook.md`（查数逐步操作）、`C:\Users\ljadmin\.agents\skills\signal-weekly-report\SKILL.md`（周报规范）。

---

## 1. 一句话架构

两条链路，**职责严格分离**：只有查数层能写 Base，周报层只读 Base。

```text
        ┌─ 面团（DSH）定时任务 每天 09:30 ─┐        ┌─ 面团（DSH）定时任务 周四 16:00 ─┐
        │  skill: signal-pool-ops          │        │  skill: signal-weekly-report      │
        │  python query/signal_pool.py     │        │  python weekly/weekly_local.py    │
        │  chrome-devtools-mcp → 企查查     │        │  只读 Base → XML 富文档            │
        └──────────────┬───────────────────┘        └───────────────┬──────────────────┘
                       │ 写                                    读 │
                       ▼                                          ▼
              飞书 Base NtirbnCCTamOyusWDUJcfR3cnVc / tblKTZrkVd89qgd6
                       │                                          │
                       └──────────► 灯泡 bot 私聊 ou_7ab5…f5c1 ◄──┘
```

- 调度器：**面团内置的 DSH 定时任务**，不是 Windows 计划任务、不是服务器 cron。
- 模型不临场组稿、不改字段规则、不手改 payload：结论由执行器算，Agent 只按 runbook 调命令。

---

## 2. 三处目录到底是什么关系（先看这节，否则一定踩坑）

同一套东西在本机存在**三处**，各有不可替代的作用：

| 位置 | 是什么 | 谁在读 | 能否删 |
|---|---|---|---|
| `C:\Users\ljadmin\.agents\skills\signal-pool-ops\` | 技能包。`SKILL.md` + `references/`（runbook、字段口径）+ **`scripts/` 下的浏览器 JS 与 spool 代码副本** + `tests/` | Agent 按 runbook 用 `sourcePath=` 从这里加载 `qcc_batch3_v2.js` / `qcc_banner.js`；SKILL.md 的测试命令也指向这里 | **不能**，定时任务靠它活 |
| `C:\Users\ljadmin\.agents\skills\signal-weekly-report\` | 技能包。只有 `SKILL.md` + `references/`，**不含脚本** | Agent 读规范，实际执行的是 D 盘的 runner | **不能** |
| `D:\qcc-work\signal-automation\` | **仓库主本 + 运行时目录**。代码、测试、fixtures 入库；`runs/`、`state/`、`logs/`、`reports/` 是本地产物（不入库） | 定时任务直接跑这里的 `python query\signal_pool.py` 和 `weekly\weekly_local.py` | **不能**，这是唯一主本 |
| `D:\qcc-work\signal-weekly\` | 2026-11-24 旧版（`remind_check.py` / `send_weekly.py`），两枚已禁用的 Windows 计划的指向目标 | 已无人读 | 可归档 |
| `D:\qcc-work\signal-pool-1124\` | 2026-11-24 手工探索期的一次性产物（targets/rids/upd 一堆） | 已无人读 | 可归档 |

**为什么 C 盘和 D 盘各有一份 qcc 脚本？** 不是装了两遍，是两种用途被同一份文件承担：

1. 技能包必须**自包含**——`references/runbook.md` 第 17 行写死「sourcePath 使用技能目录下的 C: 路径，不使用 D: 副本」，因为浏览器脚本是通过 `evaluate_script(sourcePath=...)` 从技能目录加载的。技能目录才是运行时真正被读的那一份。
2. 仓库必须**能独立入库、独立跑测试、独立交接**——README 第 78 行定规矩：「修改代码请以本仓库为准，再同步回技能包运行目录」。

于是同一份 JS/Python 存两处，靠人工同步。**代价已经出现了**：`query\spool\executor.py` 的 C 副本停在 11-26，正文注释仍写「每 3 天一批」，而仓库主本（commit `80b158f`）已改成「每天一批」。只差一行注释，不影响行为，但足以让照 C 副本读代码的人误判节奏。

> 用 `scripts\check-drift.ps1` 随时比对两侧是否同源，详见第 10 节。

---

## 3. 复现前置条件

| 项 | 本机实测值 | 说明 |
|---|---|---|
| 操作系统 | Windows | 脚本路径为 `D:\` 风格，`-X utf8` 规避中文编码；换盘符要改 `runbook.md`、`SKILL.md`、周报 `SKILL.md` 里的绝对路径 |
| Python | 3.14.3（`C:\Python314\python.exe`） | 仅标准库，无需 pip 安装任何包 |
| Node.js | v24.14.0 | 只用于跑浏览器脚本的单元测试，运行时不依赖 |
| lark-cli | 1.0.78（`%APPDATA%\npm\lark-cli.cmd`） | 所有 Base / IM / 文档操作都经它；升级命令 `lark-cli update` |
| Agent 运行容器 | 面团（miantuan），profile `miantuan-desktop` | 定时任务、MCP、技能加载都在这里面 |
| 浏览器自动化 | `@local/chrome-devtools-mcp` 插件 → `npx -y chrome-devtools-mcp@1.14.0` | 自带持久 profile，**不需要**手动开带 `--remote-debugging-port` 的 Chrome，也不需要 9222 |
| 企查查账号 | 普通账号（权限内的公开信息） | 登录态存在 `%LOCALAPPDATA%\chrome-devtools-mcp\chrome-profile`，需先手工登录一次 |
| 飞书应用 | 「灯泡」bot，profile 名 `claude-app` | 需要 `im:message:send_as_bot`（缺这条会卡在私聊发不出）、云文档创建与授权能力 |
| Base | `NtirbnCCTamOyusWDUJcfR3cnVc` / 表 `tblKTZrkVd89qgd6`（380 条） | 字段口径见 `query/references/field-mapping.md` |

**凭据边界**：仓库里零凭据。`appSecret`、Base token、cookie、PAT 一律通过 lark-cli 的 profile 体系和面团 `~/.miantuan/.credentials.yaml` 注入，`.gitignore` 已屏蔽 `.credentials.yaml`、`.env*`、`*.pem`、`*.key`。已复核 49 个跟踪文件内无凭据残留。

---

## 4. 从零复现步骤

1. **装工具链**：Python 3.14+、Node 20+、`npm i -g lark-cli`，确认 `python -V`、`node -v`、`lark-cli --version` 三条命令都有输出。
2. **放代码**：仓库克隆到 `D:\qcc-work\signal-automation`（路径别改，定时任务 prompt 里写死了）。
3. **建 Base**：新建多维表格与主表，字段严格按 `query/references/field-mapping.md`；选项值、单选/多选类型必须一致，否则 `dry-run` 会因 schema 不匹配中止。
4. **配飞书身份**：用 lark-cli 授权 `claude-app`（灯泡）profile，开通 bot 发消息与云文档权限。授权流程按其自身文档或 `lark-shared` 技能走。**不要**改用馒头、绿毛龟或任何其他 app 的凭据和 open_id。
5. **配浏览器插件**：在面团 profile 的 `node_modules/@local/chrome-devtools-mcp/cordis.patch.yml` 写入：

   ```yaml
   - insert:
       - id: chrome-devtools-mcp
         name: '@deepseek-ai/dsh-mcp-client'
         config:
           serverName: chrome-devtools
           transport: stdio
           command: npx
           args:
             - '-y'
             - 'chrome-devtools-mcp@1.14.0'
             - '--backgroundNewPages'
             - '--no-usage-statistics'
             - '--workspace=D:\qcc-work'
             - '--workspace=C:\Users\ljadmin\.agents\skills\signal-pool-ops'
           failOnStartupError: true
   ```

   两个 `--workspace` 是必须的：`evaluate_script(sourcePath=...)` 只允许读工作区内的文件。
6. **装技能**：把 `signal-pool-ops`、`signal-weekly-report` 两个目录放到 `C:\Users\ljadmin\.agents\skills\`，再把仓库的 `query\qcc_*.js`、`query\spool\`、`query\tests\` 同步进 `signal-pool-ops\scripts\`、`signal-pool-ops\tests\`（技能包要自包含）。
7. **离线验收**：跑第 6 节三条命令，必须全绿再往下走。这一步不联网、不写 Base。
8. **在线单条验证**：人工盯一次完整链路（第 7 节），确认 Base 真的写进去且逐字段回读一致。
9. **建定时任务**：用 DSH 的 `schedule_create` 建两条，参数见第 8 节。**建之前先确认旧调度已停**（第 11 节）。
10. **首周人工复核**：第一天和第一个周四各检查一次产物与私聊，确认无误后再放手。

---

## 5. 两条链路的命令面

### 查数层（`query/signal_pool.py`）

```text
select      → 实时读 Base 全部分页 + 完成标记，选出本批（含复核最多 20 家）
（浏览器）   → chrome-devtools-mcp 注入批次脚本，逐家取横幅，导航前必须保存 window.__batch3Results
merge-banner→ 按严格 rid + keyNo 合并单家横幅
normalize   → 确定性归一化，字段规则全部由执行器算
dry-run     → 只读预演，产出 payload / preview / 两个 sha256
write-one   → --live 写第 1 条，写完立即逐字段 record-get
write-rest  → --live 串行写剩余至多 19 条
verify      → 全量逐 rid 回读，全对才生成 seal.json
resume      → 中断后只读续跑（按读回结果，不重写）
notify      → --live 灯泡私聊成功通知（只发固定用户，不发群）
alert       → --live 任一环节异常时私聊告警
```

### 周报层（`weekly/weekly_local.py`）

```text
python -X utf8 weekly_local.py --execute                          # 正式出稿 + 私聊
python -X utf8 weekly_local.py --r2 / --r3                        # 重跑（独立账本后缀）
python -X utf8 weekly_local.py --dry-run offline --fixture ... --as-of ...
powershell -NoProfile -File weekly\status.ps1                     # 只读速查账本
```

ledger 阶段必须依次为 `fetched → rendered → doc_created → permission_granted → dm_sent`，且 `permission_grant.status=granted`，才算推送成功。

---

## 6. 离线验收（2026-12-03 实跑结果，可直接作为基线）

```powershell
Set-Location D:\qcc-work\signal-automation
python -X utf8 -m unittest discover -s query\tests -p test_offline.py     # Ran 20 tests ... OK
node --test query\tests\test_qcc_scripts.js                              # tests 9 / pass 9 / fail 0
Set-Location weekly
python -X utf8 tests\run_offline.py                                      # ok:true, unit_tests:28, reference_revision:37, state_writes:false
```

期望输出要点：查数层 20 项通过、Node 9 项全过、周报层 `ok:true` 且 `online_operations_performed:false`（证明离线跑不碰外部）。

`python -X utf8` 前面的 `-X utf8` 不能省：Windows 默认 GBK，省掉容易在中文路径/中文输出上炸。

---

## 7. 在线验收（人工盯一次）

1. `select` 记下 `run_id`，run 目录 = `query\runs\<run_id>\`。
2. 浏览器采集：按 `query/references/runbook.md` B 节逐步做，**每次导航前**先保存 `window.__batch3Results`。
3. `normalize` → `dry-run`，检查 `payload.json`、`preview.json`、`payload.sha256`、`dry1.json`、`dry_rest.json`；审计 `lark-argv.jsonl`，dry-run 阶段只能出现 `+field-list` / `+record-list` / `+record-get`，出现 docs、IM 或写命令即为越界。
4. `write-one --live` → 立即逐字段 `record-get` 比对。
5. `write-rest --live` → `verify` → 检查 `seal.json`：`all_ok=true` 且 `readback_count` 等于本批条数。
6. `notify --live` → `notification_response.json` 应 `ok=true` 且有 `message_id`。

参考真实产物：`query\runs\spool-20261203-0b933b28\`（20 家全通，09:38:03 封存，09:38:08 私聊送达）。

---

## 8. 定时任务原文

### 查数层

```text
title: 每天执行信号池查数与Base写回
target: new_once
DTSTART;TZID=Asia/Shanghai:20261127T093000
RRULE:FREQ=DAILY
```

prompt 原文见 `C:\Users\ljadmin\.agents\skills\signal-pool-ops\references\schedule_prompt.md`（整段照抄，不要改写——里面的「不得临场改规则」「异常必 alert」「中断只读 resume」都是硬约束）。

### 周报层

```text
title: 濒危企业信号-周报层
target: this_session（本机实际用的是固定会话投递）
DTSTART;TZID=Asia/Shanghai:20261203T160000
RRULE:FREQ=WEEKLY;BYDAY=TH;BYHOUR=16;BYMINUTE=0
```

prompt 要点：只跑 `weekly_local.py --execute`，不临场组稿、不改代码、不换 profile/open_id、不直接调 lark-cli、不补建文档；只有退出码 0 且 ledger 到 `dm_sent` 才可报完成；重复执行会再建文档再私聊，属预期行为，不得因「本期已发过」跳跑。

**两个调度器绝不能同时正式发报**——接管前必须确认旧的已停。

---

## 9. 失败判据与恢复

| 情形 | 正确反应 |
|---|---|
| 浏览器不可用 / 验证码 / 未登录 | 立即 `alert --live` 私聊，保留 run 目录与证据，**不重试到静默跳过** |
| record_id 缺失、`__INITIAL_STATE__` 漂移、schema 或选项变化 | 停写，告警，不改规则硬顶 |
| 写入成功但回读不一致 | 视为失败；不得用写入响应代替回读，不得只抽样 |
| lark 非零返回 / `ok!=true` | 停写，告警 |
| 进程中断 | 先 `resume` 只读续跑，不删批锁、不盲目重写 |
| 周报退出码非 0 / ledger 缺阶段 / 授权未 granted | 报告失败阶段，不声称已发送，不重试补救 |
| 近 7 天无查核记录 | 只允许 `collection_not_run_reminder`，且必须 `dm_sent` |

---

## 10. 同源校验（C 技能副本 vs D 仓库主本）

```powershell
powershell -NoProfile -File D:\qcc-work\signal-automation\scripts\check-drift.ps1
```

比对 11 个共用文件的 SHA256，全部一致退出码 0；有漂移逐条列出并退出码 1。**改完代码务必先同步、再跑这一条**，否则会出现「Agent 用 C 的旧脚本、你改的是 D 的」这种最难查的故障。

---

## 11. 回滚与退役资产

| 资产 | 现状 | 回滚用法 |
|---|---|---|
| Windows 任务 `SignalPool Check Reminder` | 已禁用，指向 `D:\qcc-work\signal-weekly\remind_check.py` | 紧急时可重新启用，但必须先停 DSH 查数任务，避免双写 |
| Windows 任务 `SignalPool Weekly Report` | 已禁用，指向 `D:\qcc-work\signal-weekly\send_weekly.py` | 同上，且不得与周四 DSH 周报同时发 |
| 服务器旧周报 daemon（`~/workspace/endangered-signal/`） | 仅历史参考，不作为数据源 | 需要时按历史状态恢复；本地唯一源在 D 盘 |

---

## 12. 已知待办（复现时按此核对，别当成"已解决"）

| # | 事项 | 现状 | 建议 |
|---|---|---|---|
| 1 | `executor.py` 注释漂移 | C 副本写「每 3 天一批」，D 主本（`80b158f`）已改「每天一批」 | 用 `check-drift.ps1` 发现后同步 C 副本 |
| 2 | `README.md` 第 35 行仍写「每 3 天 09:30 一批」 | 与 DSH 任务的 `FREQ=DAILY` 不一致 | 改 README 为「每天 09:30 一批，每批 ≤20 家」 |
| 3 | 面团无开机自启 | 早上不打开 App，09:30 与周四 16:00 都不会触发 | 加自启项，或改用常驻运行方式 |
| 4 | 周四 16:00 的「到点自动推送」尚未实战验证 | 12-01 那次成功是界面「立即运行」的 adhoc 运行 | 2026-12-03 16:00 首跑后核 ledger |
| 5 | 浏览器两次历史失败 | 11-27、11-30 09:05 报 `browser-unavailable` 并告警；之后 11-30、12-02、12-03 连续成功 | 保持告警通路，别把 alert 也弄失效 |

---

## 13. 交接给下一个人时的最小清单

- [ ] 三条工具链命令有输出（python / node / lark-cli）
- [ ] 第 6 节三条离线命令全绿
- [ ] Base 字段与 `field-mapping.md` 一致，`select` 能正常出批
- [ ] 灯泡私聊能收到一条测试消息（`ok=true` + `message_id`）
- [ ] 企查查在 chrome-devtools-mcp 的 profile 里是登录态
- [ ] `check-drift.ps1` 退出码 0
- [ ] 旧调度全部处于禁用状态
- [ ] 两条 DSH 定时任务时间正确、prompt 未被改写
