# 交接摘要模板（HANDOFF_TEMPLATE）

> 每次结束任务更新 `agent/handoff/HANDOFF.md` 时参照本模板。更新前请确认上一期关键信息已完整留存在 `agent/logs/SESSION_LOG.md`。

```markdown
# 最新交接摘要（HANDOFF）

- **上一位 Agent**：<AgentName>
- **交接日期**：YYYY-MM-DD
- **对应 Session ID**：`YYYYMMDD-AgentName-序号`
- **工作分支**：<branch>
- **本轮 Commit**：`<commit-sha>`（是否已推送：是/否）

---

## 一、本轮完成了什么

1. ...
2. ...

## 二、修改与新增文件

| 文件 | 变更类型（新增/修改/删除） | 变更摘要 |
|---|---|---|
| ... | ... | ... |

## 三、当前项目真实状态

- 已验证（实际运行通过）：...
- 仅静态检查：...
- 无法验证（原因）：...

## 四、遗留问题与未完成事项

1. ...

## 五、下一位 Agent 优先事项

1. ...

## 六、需要用户确认的事项

1. ...
```
