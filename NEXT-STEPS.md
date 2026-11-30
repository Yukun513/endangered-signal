# 当前验收状态与恢复步骤（2026-11-26）

## 已完成

### 查数

- run_id：`spool-20261126-fb85a167`
- 实时 Base：380 条，原生 `GET /records` 完整分页，真实 record_id。
- Chrome MCP 主采集：20/20 精确全名+keyNo。
- 横幅：16 家有值，4 家未渲染（未写 0）。
- normalize/dry-run：通过；字段顺序哈希已规范化，record-get 三种形状已兼容，在线写入使用 run 目录相对 JSON 文件。
- 首条：写回并回读一致。
- 剩余 19 条：串行写回并逐条回读一致。
- 最终 verify：`all_ok=true`，`readback_count=20`，已生成 `seal.json`。
- 成功通知 preview 已生成，尚未实发。

### 周报

- run_id：`signal-w5-2026-11-26`
- online dry-run：380 条，7 行推荐，XML 对齐 revision 37。
- 已按用户新定节奏把附录改为“每 3 天 09:30 一批、每次 ≤20 家”。
- 已创建正式云文档并获得 `permission_grant.status=granted`、`perm=full_access`：
  https://vzyjg03bu3.feishu.cn/docx/X0nNd4VziopPJMxoySCcUf8znBr
- ledger 已到 `permission_granted`，尚未到 `dm_sent`，所以周报不能视为已推送。

## 当前阻塞

灯泡发送私聊时报缺少消息发送权限。需在灯泡飞书开发者后台确认 bot 消息发送能力（`im:message:send_as_bot`；如后台同时要求 `im:message`，一并开通）。不要改用其它 app 或群发兜底。

## 权限补齐后的恢复顺序

### 1. 周报恢复（不重复建文档）

```powershell
Set-Location D:\qcc-work\signal-automation\weekly
python -X utf8 weekly_local.py --execute
```

预期：复用上述 document_url，ledger 增加 `dm_sent`。随后再次执行应返回 `result=skipped_already_sent`，不得新增文档或第二条私聊。

### 2. 查数成功通知

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query notify --run-id spool-20261126-fb85a167 --live
```

只允许灯泡私聊固定用户，不发群。`seal.json` 已存在，无需重新写 Base。

### 3. 创建 DSH 任务

只有上述手动运行成功后，才按 `TASKS.md` 和技能内固定 prompt 创建：

- `每3天执行信号池查数与Base写回`，`target=new_once`，首次 2026-11-27 09:30。
- `生成并私聊 W 系列濒危周报`，`target=new_once`，首次 2026-12-03 16:00。

首次创建后检查任务卡片和 `schedule_list`，不要让两个调度器同时正式发报。

### 4. 旧调度切换

- 新查数任务验收后，禁用 Windows `SignalPool Check Reminder`（保留用于回滚）。
- 本地 `SignalPool Weekly Report` 原本已禁用，不动。
- 服务器旧周报 daemon 在新周报正式启用前停止其周期触发及推送分支，保留代码、配置和 state 供回滚。
