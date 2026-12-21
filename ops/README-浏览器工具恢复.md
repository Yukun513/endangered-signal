# 企查查查数浏览器工具（chrome-devtools）恢复说明

## 它现在存在哪

- 连接配置：`C:\Users\ljadmin\.miantuan\storages\mcp_connector.json`（**DSH_HOME 级**，不在任何 profile 里）
- 工具名：`mcp__chrome-devtools__*`，共 33 个
- 启动方式：`npx -y chrome-devtools-mcp@1.14.0 --backgroundNewPages --no-usage-statistics --workspace=D:\qcc-work --workspace=C:\Users\ljadmin\.agents\skills\signal-pool-ops`

因为配置在 DSH_HOME 的 `storages` 下，**重装/升级面团程序、甚至换安装目录、新建 profile 都不会丢**。

## 什么时候会丢

1. 整个 `C:\Users\ljadmin\.miantuan` 被删除或重置；
2. 换电脑 / 换 Windows 用户。

## 丢了怎么恢复（一步）

用本目录的 `chrome-devtools-connector.restore.json` 走 MCP 连接器导入即可：

- 在会话里让 agent 调 `mcp_connector_import_json`，把该文件内容粘进去；或
- 在客户端「MCP 连接器」页面导入同一份 JSON。

恢复后验证：

1. `mcp_connector_health_check` 应显示已注册 33 个工具；
2. 会话里 `mcp__chrome-devtools__list_pages` 能返回页面；
3. 打开 `https://www.qcc.com/` 能正常出搜索结果。

## 注意

- `npx` 首次拉包需要网络；本机 `_npx` 缓存里已有 1.14.0（离线也能起）。
- 版本必须钉 1.14.0，与 `signal-pool-ops` 技能「已验证版本」一致，不要随手升。
- 不要去改 `profiles\desktop\package.json` 加 bundle：该 profile 没有 `node_modules`，`link:` 依赖装不上，改了反而会起不来。
