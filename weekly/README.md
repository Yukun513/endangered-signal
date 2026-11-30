# 本地 W 系列濒危周报 runner

`weekly_local.py` 是单文件、仅标准库实现。W 纯逻辑与状态提交分开：Base 只读，衰减和三轴排序在内存完成；正式产物为飞书 XML 富文档，不使用旧六列 Markdown 或 `aggregate.py` 查核简报。

## 文件

- `weekly_local.py`：runner、XML 渲染、中央 lark 策略、ledger 与锁。
- `fixtures/synthetic_pool.json`：分支覆盖 fixture。
- `fixtures/legacy_full_p1.json`、`fixtures/legacy_full_p2.json`：从既有 Windows 快照复制的 380 条只读测试样本。
- `fixtures/reference_weekly.json`：文档 `ZG7fdUyoEow2OwxbTkWciWChnJu` revision 37 的已核验完整 XML 样板。
- `tests/test_weekly_local.py`：28 项离线测试，含 revision 37 结构契约。
- `tests/run_offline.py`：一键离线验收与缓存清理；证据写入 `tests/evidence/`。
- `tests/offline_dry_run_output.json`：合成 fixture 的完整 CLI dry-run 输出。
- `tests/legacy_dry_run_output.json`：380 条快照的完整 CLI dry-run 输出。

## 常用命令

在本目录运行：

```powershell
# 离线、无网络；完整 JSON/XML 输出到 stdout
python -X utf8 weekly_local.py --dry-run offline --fixture fixtures/synthetic_pool.json --as-of 2026-11-26T16:00:00+08:00

# 既有 380 条快照
python -X utf8 weekly_local.py --dry-run offline --fixture fixtures/legacy_full_p1.json --fixture fixtures/legacy_full_p2.json --as-of 2026-11-26T16:00:00+08:00

# 在线只读 dry-run（仅 Base record-list；本次实现未执行）
python -X utf8 weekly_local.py --dry-run online --as-of 2026-11-26T16:00:00+08:00

# 一键离线测试、CLI help、两组 dry-run 与证据汇总
python -X utf8 tests/run_offline.py

# 运行状态速查（只读：最近账本、阶段链、文档与私聊、历史已提交周）
powershell -NoProfile -ExecutionPolicy Bypass -File status.ps1

# 也可只跑单元测试
python -X utf8 -m unittest discover -s tests -v
```

真实执行命令仅供用户授权的在线验收及固定调度任务：

```powershell
python -X utf8 weekly_local.py --execute
```

## 状态与幂等

固定 run_id 形如 `signal-w5-2026-11-26`，同一 W 周不变。正式稿 ledger 依次记录：

```text
fetched → rendered → doc_created → permission_granted → dm_sent
```

恢复语义：

1. `fetched` 后复用本地记录快照。
2. `rendered` 后复用同一 XML，不重拉、不改稿。
3. `doc_created` 后绝不重新建文档；授权失败停止，不能私聊声称可查看。若请求发出后结果未落 ledger，恢复会停在 `rendered + doc_create_attempted`，要求人工核查而不是盲目重建。
4. `permission_granted` 后只补发同一 run_id 的私聊。
5. `dm_sent` 后本期仍可重跑：新建文档、再发一条私聊，账本顺延 `--r2`/`--r3`，三份历史同一周只提交一次。

一次性运行（界面「立即运行」，`trigger=adhoc`）按秒编号账本（同秒重复递增 `-2`/`-3`），私聊幂等键取该次账本名；它不推进三份历史、不占用当周，因此随后的计划任务照常发送。只有中断未完成的账本会被恢复。

近 7 天无查核日期只发“采集层本周未跑”提醒，不建空正式文档，ledger 为 `fetched → dm_sent`。

## 在线验收边界

离线测试不能证明真实 Base 分页、XML 飞书渲染、bot 授权、文档可访问性或私聊投递成功。首次在线验收应先跑在线只读 dry-run，核对 argv、字段映射和 XML，再由 lead 明确放行一次真实执行并检查文档授权、实际打开和私聊接收。旧服务器 daemon 切换由 lead 另行处理。
