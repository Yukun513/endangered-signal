# 查数层（企查查采集 → Base 写回）

本目录是查数层的代码主本。入口 `signal_pool.py` 自包含：同目录下的 `spool/` 包就是全部实现，
不需要再指向本机技能目录。

```powershell
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --help
python -X utf8 D:\qcc-work\signal-automation\query\signal_pool.py --workdir D:\qcc-work\signal-automation\query select
```

## 子命令顺序

```text
select →（浏览器采集 / merge-banner）→ normalize → dry-run → write-one → write-rest → verify → notify
```

崩溃先 `resume --run-id <id>`，不得跳步。

每次 `select` 创建 `runs/<run_id>/`，保存批锁、manifest、完整分页快照、payload/hash、dry-run、
写回响应、逐 rid 回读和封存证据。新批次必须重新 `select` 实时 Base，不沿用旧 `targets/rids/todo`
或表序续点。

## 写入与通知的开关

- `write-one`、`write-rest`、私聊 `notify` / `alert` 才需要 `--live`。
- `dry-run` 的中央 gateway 只允许 `record-list`、`field-list`、`record-get`，并逐条打印/留存实际 argv。
- 浏览器采集步骤见 `references/runbook.md`，字段口径只认 `references/field-mapping.md`。

## 文件

| 路径 | 用途 |
|---|---|
| `spool/core.py` | 字段映射、评分、选批规则、payload 构造 |
| `spool/executor.py` | 各子命令执行器、写回与回读、通知 |
| `spool/lark_cli.py` | 中央 lark 网关：profile、身份、dry-run 白名单 |
| `spool/cli.py` | 命令面与退出码 |
| `qcc_batch3_v2.js` / `qcc_banner.js` | 浏览器端企查查采集与横幅抓取 |
| `references/` | runbook、字段口径、定时任务原文、在线验收 |
| `tests/` | 离线 unittest + node 测试 + fixtures |

`runs/` 是运行时产物，已被 `.gitignore` 排除，不入库。
