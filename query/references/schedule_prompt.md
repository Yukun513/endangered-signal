# 供 lead 使用的 schedule_create 参数（不要在本实现任务中创建）

- `title`: `每天执行信号池查数与Base写回`
- `target`: `new_once`
- 建议起始规则（lead 创建前按实际下一槽位核对 DTSTART）：

```text
DTSTART;TZID=Asia/Shanghai:20261127T093000
RRULE:FREQ=DAILY
```

`prompt` 原文：

```text
调用 signal-pool-ops 技能，严格按 references/runbook.md 完成一次信号池查数与 Base 写回。使用统一灯泡 profile=claude-app，Base/IM 均 --as bot；工作目录 D:\qcc-work\signal-automation\query。每批最多20家：没查过的优先查，都查完了就回查上次有数据、且上次查数距今最久的企业；待复核（无数据）一律跳过。只按实时Base完整分页和完成标记重新选批，不使用旧targets/rids/todo或历史表序当队列。

正常路径无需中途追问，按 select → chrome-devtools MCP采集并在导航前保存window.__batch3Results → merge-banner → normalize → dry-run → write-one --live并立即逐字段record-get → write-rest --live串行处理至多19条 → verify全量逐rid回读封存 → notify --live 自动完成。不得临场修改字段规则、候选匹配规则、payload或hash；不得把test_one.json当upsert输入。成功后只由灯泡私聊 ou_7ab581ba002c795220978c2b5e37f5c1，不自动发群。

任何浏览器不可用、登录/验证码、权限、record_id缺失、__INITIAL_STATE__漂移、schema/选项变化、payload/hash异常、并发冲突、lark非零或ok!=true、写入或逐rid回读异常，都必须立即停止后续写入，保留run目录和错误证据，并执行 alert --live 由灯泡私聊上述用户告警。不得静默跳过、不得宣称成功、不得用写入响应代替回读、不得仅抽样核验。若alert也失败，保留本地失败证据并明确报告失败，不改发群。

进程中断先只读resume，按读回结果续跑；不要删除批锁或盲目重写。不要创建其他定时任务，不执行周四独立周报，不创建飞书文档，不做服务器操作。
```
