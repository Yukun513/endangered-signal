# DSH 固定 Runbook（不得跳步）

## A. 实时选批

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query select
```

记录输出 `run_id`，以下称 `$RUN`，run 目录称 `$RUN_DIR=D:\qcc-work\signal-automation\query\runs\<run_id>`。

- 执行器用 `--profile claude-app --as bot` 读 `field-list` 和全部 `record-list` 分页。若当前 CLI 的行数组不含 record_id，立即停止；不得用旧 rid、行号或 test_one 反推。
- 选批规则：无完成标记的复核记录优先，再按实时表序取新记录，总计最多 20。若 `state=no_work`，直接执行最后的成功 `notify`，不做浏览器或写入。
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
4. **任何导航前**，先用下面的 `evaluate_script` 保存 `window.__batch3Results`，`filePath=$RUN_DIR\qcc_state.json`：

```javascript
() => window.__saveBatch3Results()
```

5. 仅对有 `firm` 且 `selected_keyno==firm.keyno` 的行逐条补横幅。每次 `navigate_page` 前再次执行上一步保存；导航到 `https://www.qcc.com/firm/<selected_keyno>.html`。发现验证码/权限/主体漂移即停。
6. 在每家页面用 `evaluate_script(sourcePath=...\qcc_banner.js, format=function, filePath=$RUN_DIR\banner-<rid>.json)`。未渲染返回 `null` 是有效采集结果，后续会标待复核，不得改成 0。
7. 每家横幅落盘后立即按严格 rid+keyNo 合并：

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query merge-banner --run-id $RUN --rid <rid> --keyno <selected_keyno> --banner-file $RUN_DIR\banner-<rid>.json
```

无 firm 的待复核行不导航、不合并。全部完成后 `$RUN_DIR\qcc_results.json` 必须仍含整批结果；缺行或 fatal 不得 normalize。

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
