# lead 仍需完成的在线验收（本实现未执行）

> 当前交付仅完成离线测试与只读命令帮助检查，未做端到端在线验证。以下步骤由 lead 在获得对应授权后执行。

## 1. 只读环境与 schema 验收

1. 确认 `lark-cli` 的 `claude-app` 是灯泡 profile，bot 对目标 Base 有 record read/update 权限，固定 open_id 可接收灯泡 P2P；不要切换到馒头或其他 profile。
2. 运行一次实时 `select`，确认 `field-list` 返回命名字段和全部所需选项，`record-list` 完整分页且每行有真实 `record_id`。若仍是旧版无 rid 行数组，停止并升级/适配 CLI 输出，不得回填旧 rid。
3. 对照 selection：完成标记排除准确、待复核（无数据）一律跳过并计入 `review_skipped`、新记录优先、老企业按最久未查轮转回查（`selected_refresh`）、总数不超过 20、run_date_iso/MM-DD 与 manifest/批锁/hash 齐全。历史 203/241+257 只作观察，不作预期硬编码。

## 2. 浏览器只读采集验收

1. 用 Chrome DevTools MCP 1.14.0 对一个小批执行采集，确认导航前 `qcc_state.json` 已落盘且 `window.__batch3Results` 完整。
2. 验证唯一全名+keyNo、同名多候选、单候选非精确、无结果均符合预期。人工复核更名例：东方电气集团大件物流有限公司 → 中国物流集团重装物流有限公司，不得自动选第一条。
3. 对 `999+`、`9999+亿`、未渲染横幅和缺失司法字段各抽例，检查原始结果 null/下限语义；模拟验证码和 state 漂移时必须整批停止并触发私聊告警。

## 3. 在线只读 dry-run 验收

运行 `normalize` 和 `dry-run` 后审查 `lark-argv.jsonl`：只有允许的 Base 只读命令，全部带 `--profile claude-app --as bot`；preview/dry1/dry_rest 合并 hash 等于源 payload；旧跟进记录追加且债务人和综合分未进入写白名单。

## 4. 需单独明确授权的受控写验收

1. 先只 `write-one --live`，立即核对 record-get 每个字段和 `ignored_fields`；失败则不得进入 write-rest。
2. 首条通过后才串行执行剩余至多 19 条，并最终 verify 全量逐 rid 封存。人工抽查 Base UI 不能替代 `verification.json` 和 `seal.json`。
3. 分别模拟权限失败、schema 改变、并发跟进记录变化、首条回读不一致和中途崩溃，确认停止后续写入、resume 不盲写、灯泡私聊告警可达。
4. 成功后确认只有固定用户收到灯泡 P2P 摘要，无任何群发。通知失败不得被写成成功。

## 5. 调度验收

上述步骤全部通过后，由用户明确决定下一 DTSTART，lead 才能用 `references/schedule_prompt.md` 的原文创建 `target=new_once` 任务。首次实际触发后检查新会话串行等待、run 目录封存和成功/异常通知；本实现任务没有创建任何 DSH 定时任务。
