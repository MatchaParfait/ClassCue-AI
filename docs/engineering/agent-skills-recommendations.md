# 建议引入的 Agent Skills

本文整理三个值得 ClassCue-AI 采用的 Agent Skill。它们分别解决**建立真实功能验证能力、持续维护验证能力、优化 CI 执行效率**三个不同问题，不应混为一个万能测试流程。

本文仅作技术选型与使用建议：
- 不修改 `AGENTS.md` 或其他 Agent 入口配置。
- 不修改现有 GitHub Actions Workflow。
- 不新增产品代码、测试用例或自动化脚本。
- 引入 Skill 前应先确认其适用范围、运行依赖和对现有仓库约定的兼容性。

## 1. create-verification-skill：建立项目级真实功能验证能力

- **来源**：[Cursor pstack — create-verification-skill](https://github.com/cursor/plugins/tree/main/pstack/skills/create-verification-skill)
- **解决的问题**：项目虽然有单元测试和集成测试，但 Agent 未必知道如何像真实用户一样启动应用、操作界面、走完功能路径，并留下可核查的验证证据。
- **主要作用**：
  - 自动阅读仓库，识别应用入口、启动方式、测试/浏览器驱动工具和可观察结果。
  - 为项目生成专用的验证 Skill（例如 `.agents/skills/verify-classcue/`）及功能地图。
  - 记录每个用户功能的进入方式、操作步骤、预期结果和注意事项。
  - 要求至少完成一次真实启动、操作、证据留存和清理流程，避免只生成一份从未执行过的说明。
- **为什么 ClassCue 值得使用**：ClassCue 同时包含 Windows 桌面宿主、本地 Web UI、后端 API、媒体处理和 MCP 等多个表面。单纯运行 pytest 或前端测试，不等于验证了用户从启动应用到完成实际操作的完整路径。该 Skill 可以先把真实功能的验证入口和证据标准整理出来，减少 Agent 每次临时猜测如何验证。
- **建议使用时机**：先选定一个最重要、可稳定启动的用户界面或功能流程，建立第一版验证 Skill；不要一开始就试图覆盖所有功能。

## 2. maintain-verification-skill：持续维护真实功能验证地图

- **来源**：[Cursor pstack — maintain-verification-skill](https://github.com/cursor/plugins/tree/main/pstack/skills/maintain-verification-skill)
- **解决的问题**：验证说明会随着 UI、路由、启动流程和业务行为变化而过时；旧步骤可能仍然能运行，却已经不能代表当前用户实际经历。
- **主要作用**：
  - 对照源代码检查功能地图是否过期、遗漏或重复。
  - 按功能整理需要复核的用户路径。
  - 实际启动应用并逐项走查地图中的功能，检查可见结果和副作用。
  - 区分文档漂移、测试驱动能力不足和真正的产品缺陷。
  - 只修改验证 Skill 自己的目录；发现产品问题时单独报告，不通过修改验证文档掩盖产品回归。
  - 根据结果决定无需改动、提交验证文档修正，或明确报告阻塞原因。
- **为什么 ClassCue 值得使用**：ClassCue 功能迭代较快，桌面端、Web 端和 MCP 的用户路径可能同时变化。没有维护机制时，第一项 Skill 很容易变成过时的“测试说明书”。这个 Skill 为验证地图提供持续更新的闭环。
- **建议使用时机**：在第一项 Skill 已经生成并通过真实操作验证后再使用；当某次改动影响已登记的用户功能，或定期审查验证地图时触发。它不是每次代码提交都必须完整跑一遍的 CI 任务。

## 3. ci-speedup：基于真实运行记录优化 GitHub Actions

- **来源**：[StarSling — ci-speedup](https://github.com/starslingdev/skills/tree/main/skills/ci-speedup)
- **解决的问题**：CI 随着项目增长不断变慢，Workflow 中可能积累重复依赖安装、缺少缓存、过宽触发范围、重复构建、串行瓶颈或没有必要的重复检查。
- **主要作用**：
  - 静态扫描 GitHub Actions Workflow，检查缓存、依赖安装、触发范围、并行化、重复工作和构建配置。
  - 结合 GitHub Actions 历史运行数据，分析真实 Job/Step 耗时及阻塞合并的关键路径。
  - 将开发者等待时间（wall-clock）与 Runner 消耗分钟数分开衡量。
  - 对发现的问题提供证据、影响估算和可交给 Coding Agent 的修复提示。
  - 重点是**测量和定位问题，不替项目擅自决定修复方式**；具体修改仍需结合代码、风险和实际运行记录判断。
- **运行要求**：该 Skill 的当前说明要求已认证的 GitHub CLI（`gh`）访问运行记录，以及 Python 3.9+ 和 PyYAML。实际执行前应确认环境具备这些依赖及仓库访问权限。
- **为什么 ClassCue 值得使用**：当前仓库的日常 `tests.yml` 同时触发 push 和 pull_request，包含 Python、前端、Agent MCP、Bilibili 插件等多个 Job。已观察到 Python Job 的 pytest 执行时间明显长于其他 Job；此外还需要进一步核实 push/PR 重复触发、不同 Job 的依赖安装、插件与前端任务的触发范围，以及测试内部是否存在低频、高成本的用例。
- **建议使用时机**：先做只读审计，取得一段近期运行记录作为基线；按实际耗时、触发频率和风险收益排序后，再逐项提出优化。不要因为某个测试“很少遇到”就直接删除它：应先判断其保护的功能影响、历史检出价值，以及是否可以改为按路径、手动或定期触发。

## 推荐采用顺序

1. **先用 ci-speedup 做只读 CI 审计**：先解决目前最直接的等待时间问题，输出数据和排序后的建议，不立即修改 Workflow。
2. **再用 create-verification-skill 建立真实功能验证能力**：选择一个重要用户流程，形成可重复执行、可留存证据的验证说明。
3. **最后用 maintain-verification-skill 维护功能地图**：在验证体系已经存在后，再建立持续维护闭环。

三个 Skill 的职责边界：

| Skill | 主要对象 | 主要产出 | 是否应成为每次 CI 的固定步骤 |
|---|---|---|---|
| create-verification-skill | 应用与验证入口 | 项目级验证 Skill、功能地图、首次实测证据 | 否 |
| maintain-verification-skill | 已有验证 Skill | 经源代码和真实操作核对的地图修正 | 否 |
| ci-speedup | GitHub Actions 与运行记录 | 有数据支撑的性能审计报告、优化提示 | 否 |

## 使用时的共同约束

- 先审计和报告，再决定是否修改；未经确认不要批量删除测试或 Workflow。
- 任何 CI 优化都要分别说明节省了多少开发者等待时间、多少 Runner 分钟，不能只看单个 Job 的耗时。
- 低频检查不等于无价值检查。发布、数据迁移、安装器、签名、共享接口和安全边界等检查，应先确认风险覆盖和替代验证，再讨论降频。
- 真实功能验证不能被 CI 的绿灯替代；CI 也不能被少量手工演示替代。两者回答的是不同问题。
- 对每项修改保留前后数据和验证结果；若无法实测，应明确标记为尚未验证。

## 本次仓库变更范围

本次仅增加这份 Skill 选型建议文档，不改 `AGENTS.md`、现有 Skill、产品代码或 CI Workflow。三个上游 Skill 的引入和适配应作为后续独立工作审查。

本文档的后续实施应遵循主干保护规则，正常完成必需的 CI 检查后再合并。
