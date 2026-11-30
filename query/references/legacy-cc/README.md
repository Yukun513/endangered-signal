# 本地 CC 历史资产（非运行入口）

`aggregate.py`、`send_weekly.py`、`remind_check.py` 从用户确认的本地 CC 包原样留档，仅用于追溯，**不得被新日批或定时任务调用**：

- 旧提醒是“提醒后人工完成”且查询失败静默，不符合每 3 天自动查数与异常灯泡告警的新口径。
- 旧周报是周一服务器口径，不符合周四独立周报模块的新边界；日批不得调用。
- 旧脚本未统一强制 `--profile claude-app`，新日批只准使用 `scripts/signal_pool.py` 的中央 gateway。

可复用的 QCC 采集资产已经适配到 `scripts/qcc_batch3_v2.js` 和 `scripts/qcc_banner.js`。
