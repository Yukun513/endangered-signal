# `agent/` —— 多 AI Agent 共享项目记忆与永久交接中枢

> 本文件夹是 `endangered-signal` 仓库面向所有 AI Agent（Antigravity、Claude Code、DeepSeek Harness / DSH、WorkBuddy 等）的**唯一统一入口与共享记忆中枢**。
> 任何新 Agent 只需读取本文件夹，即可在不依赖旧对话历史和本地缓存的前提下，完整理解项目目标、业务逻辑、架构、当前状态与历史决策，并持续无缝开发。

---

## 一、项目背景速览

- **项目名称**：`endangered-signal`（濒危企业信号监测系统）
- **业务方向**：破产预重整业务的企业风险信号监测、筛选与周报交付系统（聚焦川渝区域）
- **核心目标**：基于公开渠道与普通账号权限数据（上海票交所商票逾期 + 企查查公开司法/欠税/财产线索），在企业进入正式破产程序前的窗口期识别「风险恶化 + 有可核查资产线索」的目标主体，每周生成可排序的商机周报，并通过 04 表历史快照支持**无未来信息泄漏的破产回测验证**。
- **公开仓库安全红线**：本仓库为 Public Repository。严禁在 `agent/` 及任何跟踪文件中写入真实 API Key、GitHub Token、飞书 Base Token、表 ID、`open_id`、租户域名、内网域名、账号密码或个人隐私；所有基础设施配置必须走 `.gitignore` 忽略的 `state/runtime.json`（模板见根目录 `runtime.example.json`）。

---

## 二、目录结构与文件职责

| 路径 | 角色 | 更新规则 |
|---|---|---|
| `agent/README.md` | 唯一总入口、接手规范、历史保护规则、标准接手提示词 | 架构或协作规范变化时更新 |
| `agent/PROJECT_MEMORY.md` | 长期项目背景、业务定位、目标用户、硬约束与演进历史 | 低频更新（仅战略/约束变动） |
| `agent/BUSINESS_LOGIC.md` | 破产预重整业务全链路、数据源分级、评分模型、04 表历史回测与防泄漏机制 | 业务规则变化时同步更新 |
| `agent/ARCHITECTURE.md` | 代码目录、双层读写隔离架构、模块调用关系、运行与测试方式 | 代码架构变动时同步更新 |
| `agent/DATA_DICTIONARY.md` | 表 01/03/04、本地 state 账本与字段口径、质量约束与二期扩展建议 | Schema 或字段口径变化时更新 |
| `agent/CURRENT_STATUS.md` | 动态进度总览（严格区分：已实现 / 部分实现 / 未实现 / 待验证） | **每次任务结束必更新** |
| `agent/KNOWN_ISSUES.md` | 已知问题清单（含严重度、影响范围、状态与处理方案） | **每次任务结束必更新** |
| `agent/TEST_STATUS.md` | 离线/在线测试环境、实测结果、未覆盖面与不可验证项 | **每次测试后必更新** |
| `agent/DECISIONS.md` | 关键业务与技术决策总表（背景、方案、依据、影响） | 产生新决策时追加/更新 |
| `agent/handoff/HANDOFF.md` | **最新一期交接摘要**（上一位 Agent、改动、遗留、下一步） | **每次任务结束覆盖更新**（旧内容永久留存 `SESSION_LOG.md`） |
| `agent/handoff/HANDOFF_TEMPLATE.md` | 标准交接模板 | 仅模板规范升级时改 |
| `agent/logs/README.md` | 日志体系说明、Session ID 规则与归档策略 | 仅规范变更时改 |
| `agent/logs/SESSION_LOG.md` | **永久开发日志**（每次开发/审查追加一条） | **严格追加，禁止删除/覆盖** |
| `agent/logs/DECISION_LOG.md` | **永久决策日志**（记录决策依据，防止无据推翻） | **严格追加，禁止删除/覆盖** |
| `agent/logs/ISSUE_LOG.md` | **永久问题追踪日志**（关闭问题亦不得删除） | **严格追加/状态演进，禁止删除** |
| `agent/logs/archive/` | 过长日志的历史归档目录（归档须留索引） | 按需归档 |

---

## 三、新 Agent 接手阅读顺序（强制）

1. **先读入口与现状**：`agent/README.md` → `agent/PROJECT_MEMORY.md` → `agent/CURRENT_STATUS.md` → `agent/handoff/HANDOFF.md` → `agent/logs/SESSION_LOG.md`（最近 2~3 条）。
2. **按任务精读专题**：
   - 改业务/打分/回测 → 必读 `agent/BUSINESS_LOGIC.md`、`agent/DATA_DICTIONARY.md`、`agent/DECISIONS.md`。
   - 改代码/架构/测试 → 必读 `agent/ARCHITECTURE.md`、`agent/KNOWN_ISSUES.md`、`agent/TEST_STATUS.md`。
3. **开工前核验（禁止跳过）**：
   - 执行 `git status` 与 `git log -n 5 --oneline`，确认工作区干净、拉取远端最新 `main`。
   - 确认上一位 Agent 遗留的未完成事项与待用户确认项。
   - 在 `agent/logs/SESSION_LOG.md` 中规划本轮唯一 **Session ID**（格式：`YYYYMMDD-AgentName-序号`，例如 `20261223-ClaudeCode-001`）。

---

## 四、历史记录保护规则（铁律，所有 Agent 永久遵守）

1. **`SESSION_LOG.md` 只允许追加，严禁覆盖或删除历史记录。**
2. **`DECISION_LOG.md` 只允许追加，严禁静默改写历史决策依据。**
3. **`ISSUE_LOG.md` 保留所有问题的完整生命周期，已关闭问题不得删除。**
4. **`HANDOFF.md` 每次覆盖为最新交接摘要，但旧交接信息必须完整留存于 `SESSION_LOG.md`。**
5. **若发现历史记录有误，必须通过「追加更正说明」纠正，不得直接篡改历史条目。**
6. **严禁伪造测试结果、时间戳、文件路径或 Commit ID；严禁把推测或静态阅读写成“已验证/已实现”。**
7. **多 Agent 并行工作时必须使用各自独立的 Session ID 与分支，避免互相覆盖日志。**
8. **单文件日志过长（如超过 1,500 行）时，可将早期记录迁入 `agent/logs/archive/YYYY-MM-*.md`，并在原文件顶部保留归档索引。**
9. **严禁将仓库既有文件中残留的敏感 token/ID 复制进 `agent/`。**

---

## 五、工作结束强制检查清单（每轮必逐项核对）

每位 Agent 结束一轮任务前，必须核对以下清单；任何一项未完成都必须在汇报与 `HANDOFF.md` 中明确说明原因：

- [ ] 已在 `agent/logs/SESSION_LOG.md` 追加本轮完整记录（含真实 Session ID 与时间）。
- [ ] 已更新 `agent/handoff/HANDOFF.md` 为最新交接摘要。
- [ ] 已更新 `agent/CURRENT_STATUS.md`（准确区分已实现/部分实现/未实现/待验证）。
- [ ] 已同步更新发生变化的 `BUSINESS_LOGIC.md` / `ARCHITECTURE.md` / `DATA_DICTIONARY.md` / `TEST_STATUS.md`。
- [ ] 若产生了重要业务或技术决策，已追加写入 `agent/logs/DECISION_LOG.md` 与 `agent/DECISIONS.md`。
- [ ] 若发现了新问题或关闭了旧问题，已更新 `agent/KNOWN_ISSUES.md` 与 `agent/logs/ISSUE_LOG.md`。
- [ ] 已明确写出尚未完成事项与需用户确认事项。
- [ ] 已检查 `git status` / `git diff`，确认无敏感信息泄漏与无意残留文件。
- [ ] 已如实汇报 Commit ID、是否已提交、是否已推送至 GitHub（未推送不得声称已同步）。

---

## 六、GitHub 同步要求

- 完成代码与 `agent/` 文档更新并通过离线测试后，按明确清晰的 commit message 提交。
- 如具备远端推送权限，同步推送至 GitHub 并回传真实 Commit URL；如无推送权限，保留本地完整 commit 并给出用户可直接执行的 `git push` 命令。

---

## 七、标准接手提示词（直接复制给任意新 AI Agent）

```text
你现在接手的是 endangered-signal 项目。

请首先读取 GitHub 仓库根目录下的 agent/README.md。

严格按照该文件中的接手流程执行。

第一步：
阅读 PROJECT_MEMORY.md、CURRENT_STATUS.md、
HANDOFF.md 和最近的 SESSION_LOG.md。

第二步：
根据当前任务阅读 BUSINESS_LOGIC.md、
ARCHITECTURE.md、DATA_DICTIONARY.md、
KNOWN_ISSUES.md 和 TEST_STATUS.md。

第三步：
检查当前代码与文档是否一致，确认上一个
Agent 留下的未完成事项。

第四步：
在 agent/logs/SESSION_LOG.md 中建立自己的
Session 记录，然后开始审查或开发。

第五步：
完成任务后，必须更新：
- CURRENT_STATUS.md
- HANDOFF.md
- SESSION_LOG.md
- 相关业务与技术文档
- DECISION_LOG.md（如产生重要决策）
- ISSUE_LOG.md（如发现问题）

不得删除或覆盖历史日志。

不得将未经验证的功能写成已经实现。

不得擅自推翻已有业务规则或重要技术决策。

工作结束时，明确说明：
1. 本轮完成的任务。
2. 修改的文件。
3. 测试和验证结果。
4. 尚未完成的任务。
5. 下一位 Agent 的接手建议。
6. Git 提交和推送状态。

目标是让项目在更换 Agent、更换开发环境后，
仍然能够保持连续、完整、可追溯的开发历史。
```
