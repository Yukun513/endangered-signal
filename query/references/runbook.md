# DSH 固定 Runbook（不得跳步）

## 0. 确定性编排器（2026-12-22 起，优先走这条）

写回链路（dry-run → write-one → write-rest → verify → notify，含归档闭环重试）
已收进 `query/orchestrate.py`，agent 不再逐步手敲：

```powershell
# ① 选批
python -X utf8 D:\qcc-work\signal-automation\query\orchestrate.py start
# （agent：浏览器采集 → merge-banner ×N → normalize）
# ② 写回收尾（fail-fast，归档未闭环自动补 archive-plan/write/purge 后重试 notify）
python -X utf8 D:\qcc-work\signal-automation\query\orchestrate.py finish
```

异常时编排器自动 `alert --live` 并停止。手动逐步执行仍可用下述 A–G（排障时用）。

## A. 实时选批

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query select
```

记录输出 `run_id`，以下称 `$RUN`，run 目录称 `$RUN_DIR=D:\qcc-work\signal-automation\query\runs\<run_id>`。

- 执行器用 `--profile claude-app --as bot` 读 `field-list` 和全部 `record-list` 分页。若当前 CLI 的行数组不含 record_id，立即停止；不得用旧 rid、行号或 test_one 反推。
- 选批规则（2026-12-07 定版，三段优先）：
  1. **待复核是终态**——跟进记录里出现 `待复核`（或 `页面未渲染`）的记录一律跳过，`selection.json` 给出 `review_skipped`；
  2. **新记录优先**——无任何标记的记录按实时表序选满；
  3. **回查轮转**——新记录不足 20 家时，用「已完成且上次真的有数据」的记录补位（`价值档 ≠ 待评x1.0` 或有估值），按最近一次 `查核/复核` 标记日期**从旧到新**排队（`selected_refresh`），**上次查数距今最久的先查**。
  新导入的票交所月榜名单落进 Base 后是「无任何标记」的新记录，天然走第 2 段优先；`待复核` 记录即使被新名单再次推入也仍然跳过，除非人工清标记。
  若 `state=no_work`，直接执行最后的成功 `notify`，不做浏览器或写入。
- 回查保护：老企业回查时若本次没取到估值，沿用上次的 `财产线索数 / 预估价值 / 价值档`，只刷新四标签与查核日期，并在跟进记录注明「沿用上次」，不得把已有数据覆盖成待评。
- `203/241复核+257起` 只是历史提示，不得覆盖本次 `selection.json`。

## B. Chrome DevTools MCP 采集

工具前缀为 `mcp__chrome-devtools__`，已验证版本 1.14.0。sourcePath 使用技能目录下的 C: 路径，不使用 D: 副本。

1. `list_pages` / `select_page` 定位已登录的 `qcc.com` 页面。登录、权限、验证码或访问异常都走 G 告警，不得重试到静默跳过。
2. 从 `$RUN_DIR\batch.json` 原样取 `[{idx,rid,name}]`，不得增删字段或超过 20，用 `evaluate_script` 注入：

```javascript
() => {
  window.__batch3 = <batch.json 的数组原文>;
  window.__batch3Limit = window.__batch3.length;
  return window.__batch3.length;
}
```

3. `evaluate_script` 以 `sourcePath=C:\Users\ljadmin\.agents\skills\signal-pool-ops\scripts\qcc_batch3_v2.js`、`format=function` 执行。若返回 `fatal`、`done=false`、结果数不等于批次，停止并告警。

   **限频是默认行为，不要关掉**（2026-12-09 实测：60 次请求、前 40 次 53 秒连发后第 41 次直接 425）：

   | 参数 | 默认值 | 作用 |
   | --- | --- | --- |
   | `minDelayMs`/`maxDelayMs` | 1200 / 2500 | 每次请求前随机抖动等待 |
   | `microBatchSize` | 5 | 每采 5 家歇一次 |
   | `microBatchPauseMs` | 180000 | 微批间隔 3 分钟 |
   | `retries`/`backoffMs` | 3 / [30s,60s,120s] | 425、429 退避重试 |

   可在注入 `window.__batch3` 的同一段脚本里加 `window.__batch3Pacing = {...}` 覆盖，但**不要**把延迟压到 0。返回体的 `stats.requests/retries/throttled` 和 `pacing` 要抄进 `$RUN_DIR\block-<ts>.json` 留证。脚本会把最近一次 425 记到 `sessionStorage.__batch3Rate`，10 分钟内重跑会先预歇 3 分钟。

   - 返回 `fatal` 含 `rate limited http 425`：本批已重试用尽，**不再重试、不再换页面硬闯**，隔 3 小时（实测恢复窗口）后用 `banner-pending` 续点。
   - 返回 `fatal` 含 `http 412`：**先看 `kind=`，两种 412 处置完全相反，不要一律停整天**（2026-12-14 定版，见下表）。
     | `kind` | 判据 | 怎么办 |
     | --- | --- | --- |
     | `frequency` | 页面标题「用户验证」，文案「您的操作过于频繁，验证后再操作」 | 频控验证码，**不是封号**：截图留证 → 点「验证一下」→ 人工完成文字点选 → 用 `banner-pending` 续跑同一批同一 idx。12-14 实测约 50 秒放行，之后 20 家照常跑完，不加重 |
     | `account` | 文案「账号使用异常」「限制该账号继续访问」 | 账号级风控，立即停止整天任务并 `alert --live`，重试只会加重 |
     | `unknown` | 正文没抓到 | 自己看 `page_title` 与挑战文案再判，判不出来按 `account` 处理（宁停勿闯） |

     两种都**不许自动重试**：脚本一次都不重试，是否续跑由人决定。
   - **导航被 412 拦下来**（`navigate_page` 落到「用户验证」页）属同一套判据的第 5 步变体：标题是「用户验证」→ `frequency`，处理方式同上（截图 → 点「验证一下」→ 人工点选 → 从**原来那一家**重试导航，不要跳过、不要整批作废）；出现「账号使用异常」才按 `account` 停整天。
4. **任何导航前**，先用下面的 `evaluate_script` 保存 `window.__batch3Results`，`filePath=$RUN_DIR\qcc_state.json`：

```javascript
() => window.__saveBatch3Results()
```

5. 仅对有 `firm` 且 `selected_keyno==firm.keyno` 的行逐条补横幅。每次 `navigate_page` 前再次执行上一步保存；导航到 `https://www.qcc.com/firm/<selected_keyno>.html`。发现权限或主体漂移即停。落到「用户验证」页说明是频控验证码（`kind=frequency`）：截图 → 点「验证一下」→ 人工点选 → 从这一家重试导航，不算封号、不整批作废；只有出现「账号使用异常」才停整天并告警。
6. 在每家页面用 `evaluate_script(sourcePath=...\qcc_banner.js, format=function, filePath=$RUN_DIR\banner-<rid>.json)`。未渲染返回 `null` 是有效采集结果，后续会标待复核，不得改成 0。
7. 每家横幅落盘后立即按严格 rid+keyNo 合并：
```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query merge-banner --run-id $RUN --rid <rid> --keyno <selected_keyno> --banner-file $RUN_DIR\banner-<rid>.json
```

无 firm 的待复核行不导航、不合并。全部完成后 `$RUN_DIR\qcc_results.json` 必须仍含整批结果；缺行或 fatal 不得 normalize。

### B2. 两请求模式（2026-12-10 起默认建议，实测后启用）

背景：非会员账号的日额度实测约 40–51 次请求，而老三请求流程（search + firm fetch + 导航）跑 20 家要 60 次，必然在第 12 家前后被 425 打死，导致当天零写入（12-09、12-10 两次事故）。

实测结论（`runs\_probe-estimate-1210.json`、`runs\_probe-page-1210.json`）：`fetch` 回来的 HTML **不含**「预估价值」（`hasYugu=false`），估值只能靠渲染后的页面；但渲染页的 `__INITIAL_STATE__.company.companyDetail` 与单独 fetch 完全同源（name/keyNo/status/EntCreditScore/RegistCapi/PropertyClueCount/RelatedCount/risk/partners 全一致）。所以 **firm fetch 是多余的**，导航页一次就能同时拿到「横幅 + 公司数据」。

启用方式：在注入 `window.__batch3` 的同一段脚本里，加一行

```javascript
window.__batch3SearchOnly = true;
```

此时 `qcc_batch3_v2.js` 只做 search（拿到 `selected_keyno`），跳过 firm fetch；导出的行带 `needs_page=true`、没有 `firm`。随后按 B5/B6 逐家导航，`qcc_banner.js` 会在返回体里多带一个 `firm` 对象，`merge-banner` 自动把 `firm` 写回该行、并剥离后再存 `banner`。每家的请求数从 3 降到 2，20 家 40 次，落在额度内。

`merge-banner` 的两请求语义：
- 捕获文件 `{n, val, keyno, firm}` → `banner={n,val,keyno}`、`firm` 覆盖该行；
- 捕获文件 `{n:null, val:null, keyno, firm}` → 页面确实没有估值，`banner` 存 `null`（不是空壳对象），仍算「已查过」；
- 捕获的 `keyno` 与绑定不一致、或页面公司名与已绑定 `firm.name` 不同 → 直接报错停手。

老的三请求流程仍然可用（不加 `__batch3SearchOnly` 即可），作为两请求模式出问题时的回退。

## C. 同源归一化和只读 dry-run

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query normalize --run-id $RUN --qcc-results $RUN_DIR\qcc_results.json
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query dry-run --run-id $RUN
```

检查 `payload.json`、`preview.json`、`payload.sha256`、`dry1.json`、`dry_rest.json`。字段规则只能由执行器计算，Agent 不手改 JSON。`dry_run_records.json` 发现债务人或跟进记录变化会停止，防止覆盖他人更新。

审计 `$RUN_DIR\lark-argv.jsonl`：dry-run 阶段只能出现 `+field-list` 和 `+record-get`（选批阶段另有 `+record-list`），绝不能出现 docs、IM 或 Base 写命令；所有 argv 必须带灯泡 profile 和 bot 身份。

## D. 单条验证

仅定时任务/用户已明确授权的在线执行：

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query write-one --run-id $RUN --live
```

执行器用 `dry1` 的 `update_records` 调 `+record-batch-update`，立即 `record-get` 并逐字段比对。响应体只留作证据；任何 `ignored_fields`、缺字段或值不一致都停止，禁止进入剩余批次。

## E. 剩余至多 19 条串行与全量封存

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query write-rest --run-id $RUN --live
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query verify --run-id $RUN
```

- 剩余每条单独串行写，不并发；每条均回读。最后 `verify` 对整批每个 rid 再 `record-get`，逐字段核验。
- 只有 `verification.json.all_ok=true` 且 `seal.json` 生成才算写回完成。局部响应、局部写入、只有查核日期计数或随机抽样都不算成功。

## F. 成功私聊

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query notify --run-id $RUN --live
```

只发固定 open_id 的灯泡私聊，包含 run_id、完成/复核数、风险 Top、注销/吊销数和 Base 链接；不自动发群。

## G. 异常私聊与续点

任何阶段异常，保存错误原文并停止后续写入：

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query alert --run-id $RUN --message "<阶段+错误摘要>" --live
```

告警也失败则保留本地错误和 notification/alert 文件并返回失败，不发群兜底。

进程中断后先运行只读 `resume --run-id $RUN`：它逐 rid 判断 original/expected/conflict，只建议 `write-one/write-rest/notify`，不会自行重写。若 `.operation.lock` 因硬崩溃遗留，先确认持锁 PID 已不存在，再由 lead 人工清理；不得强行并发。当前批封存后，新批必须重新 `select` 实时 Base，不使用旧表序续点。

### 横幅续点（被 425/412 打断时唯一正确的恢复动作）

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query banner-pending --run-id $RUN
```

- 只读，要求 manifest 仍为 `selected`（已进 write 阶段会直接报 `StateError`，绝不回退重采覆盖别人写过的值）。
- 输出 `pending`（精确绑定但没 merge 过的 rid/keyno，按 `qcc_state.json` 顺序）与 `not_bound`（无 firm 或 keyNo 对不上，**不补横幅**）。
- 「查过」的判定是 qcc_results.json 里存在 `banner` 键，`banner: null` 也算查过（页面确实无估值）。所以重跑不会把 null 行翻来覆去重采。
- 续点流程：等限频窗口过去 → `navigate` 到 `pending[0].keyno` 的企业页 → 跑 `qcc_banner.js` 落盘 → `merge-banner` → 再跑 `banner-pending` 看下一条。`next` 字段是 `normalize` 就说明横幅齐了，可以继续 C 节。
  - 被 412 `kind=frequency` 打断时不用等 3 小时：人工点掉验证码后立刻续点即可（12-14 实测验证后 50 秒恢复，同批续跑 20 家全部完成）。只有 `kind=account` 才需要停整天。
- 已知耗时参考：20 家约 40–60 次请求、按默情节流约 8–12 分钟；全程保持人手节奏（2–3 秒一家）时未再触发 425/412。
