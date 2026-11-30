# DSH 自动化任务定义（待验收后创建）

## 1. 信号池查数并写回 Base

- title：`信号池查数并写回 Base`
- target：`new_once`
- 首次发生：2026-11-27 09:30（Asia/Shanghai）
- RRULE：

```text
DTSTART;TZID=Asia/Shanghai:20261127T093000
RRULE:FREQ=DAILY;INTERVAL=3;BYHOUR=9;BYMINUTE=30;BYSECOND=0
```

- 执行：调用 `signal-pool-ops`，每批含复核最多 20 家，统一灯泡 `claude-app`。
- 写入：同源 preview/payload/hash → dry-run → 写 1 条并回读 → 剩余至多 19 条串行 → 全量逐 rid 回读。
- 通知：成功/异常通过灯泡私聊；登录、验证码、schema、权限或回读异常停止写入。
- 切换：验收后禁用 Windows `SignalPool Check Reminder`，避免与旧提醒重复。

## 2. 濒危企业信号周报（周四私聊）

- title：`濒危企业信号周报（周四私聊）`
- target：`new_once`
- 首次发生：2026-12-03 16:00（Asia/Shanghai），为 dry-run 和旧 daemon 切换预留时间。
- RRULE：

```text
DTSTART;TZID=Asia/Shanghai:20261203T160000
RRULE:FREQ=WEEKLY;BYDAY=TH;BYHOUR=16;BYMINUTE=0;BYSECOND=0
```

- 执行：只启动 `weekly_local.py` 并检查退出码和 run ledger，Agent 不临场组稿。
- 写入：周报只读 Base；bot 建文档并检查 `permission_grant=granted`，再私聊文档链接。
- 通知：仅灯泡私聊用户，不自动发群；失败保留日志并告警。
- 切换：首次成功本地运行前，服务器旧 daemon 保持权威；正式启用前停止其触发和推送分支。

## 创建纪律

1. 离线测试通过。
2. 在线 dry-run 证明没有 docs/IM/Base 写操作。
3. 手动触发一次并核对 Lark 实际结果。
4. 用户确认后启用周期；旧调度不得与新任务同时正式运行。
