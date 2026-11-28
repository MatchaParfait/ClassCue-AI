# 资料库退役与视频区间讨论保留

更新日期：2026-11-17。
状态：已完成前端、后端和讨论链路的三份只读调查，主 agent 核查并汇总。
删除确认框修复已单独提交 `dddeb74`；本报告尚未对应资料库删除实现。

## 你需要了解的现状

项目里有两套资料库。它们围绕“导入文档、保存题目”组织学习，
与你当前要保留的“选取视频区间，交给 Codex 或 DSH 提问”不是同一条业务。

| 模块 | 具体使用场景与作用 | 当前启用状态 |
| --- | --- | --- |
| 当前学习资料 `/study-materials` | 为课程上传 PDF、Markdown 或图片；阅读并记住位置；框选、保存、修改和恢复题目；把保存的题目交给 Codex/DSH 讨论 | 首页“学习资料”和文件夹“本课程资料”可进入 |
| 当前学习资料中的“视频例题” | 汇总课程视频已有的题图，回到对应视频，或按一道题发起讨论；不是独立的视频提取流程 | 与当前课程资料页共用入口 |
| 旧分类复习资料 `/materials` | 导入 PDF、图片、Markdown、Word；主动启动 AI，整理知识点、题型、题目和答案；维护分类、版本、掌握进度及断点 | 前端默认隐藏，后端接口、数据初始化和打包项仍存在 |
| 视频“讲解片段” | 选取时间范围，预览已有字幕与实际显示的精选 PPT，去掉不需要的图片，在 Codex 中准备可编辑草稿 | 已实现，不要求先保存资料题 |

当前学习资料的普通导入、解析和阅读不调用模型。
旧分类库只有明确启动整理等操作才运行相应 AI 任务；
保留后端接口不表示应用启动后会自动整理资料。
这次调查说明代码具备什么能力，没有读取真实资料或据此推断使用频率。

## 已确定的方向

**退出两套资料库的上传、阅读、选题和分类业务，保留视频区间讨论。**
目前先完成盘点和实施边界整理，尚未删除模块、数据库表或真实资料文件。

| 要保留的能力 | 实际状态与后续处理 |
| --- | --- |
| 时间轴选择和调整视频区间 | 已实现，保留播放器与区间选择控件 |
| 预览区间字幕和 PPT，并选择附图 | 已实现；读取已有结果，不自动转写或上传原视频 |
| 在 Codex 中准备草稿、打开历史讨论、明确新建或重新附加 | 已实现，保留；用户在 Codex 中自行填写问题并发送 |
| 向 DSH 提问视频区间 | **尚未实现，需单独接入。** 现有 DSH 支持已保存的单题，不能视为区间提问已经可用 |
| MCP 课程查询、字幕检索和视频/PPT 看图 | 保留；与资料阅读器退出分开处理 |

已保存单题的讨论入口是另一项能力，不因它使用 Codex/DSH 就自动列入必须保留范围。
移除其资料适配代码时，不连带删除视频原有的题目标记、题图和学习结果。
资料题学习记录与总结仍未实现，不继续以原计划扩大资料库开发。

## 为什么需要先拆依赖

**场景一：删除资料阅读器后，再给一个视频片段提问。**
片段本身不需要文档或资料题，但当前查询所属课程时，会顺带统计资料数量。
若直接删掉相关表，片段准备和课程查询可能报错。
应提取课程 ID、视频文件夹归属及名称同步等核心能力，
让它们不再查询资料表；不必因此保留整个资料存储模块。

**场景二：删除资料单题桥接代码后，启动 Codex 片段功能。**
Codex 当前从 DSH 模块导入公共编码、单题快照和错误类型。
应先拆开确实共用的部分及单题适配分支，再清理资料代码。
DSH 是后续区间讨论的目标之一，不把整个 DSH 传输层当成资料库一并退役。

**场景三：删除“视频例题”页后，继续查看视频题图。**
这个页面只是视频题图的一个使用方。
视频题图、字幕、PPT、考点、书签、播放进度、分享和同步各自仍有用途，
不能按 `study`、`question` 或 `material` 文件名批量删除。

## 实施顺序与完成条件

1. **拆出核心课程能力。** 独立初始化课程身份，课程查询去掉资料数量统计，
   保持现有课程 ID 和视频文件夹归属；同步核对目录改名、移动、删除及撤销。
2. **拆开讨论适配。** 保留 Codex 视频区间、连接、原生草稿、历史及课程插件；
   清理资料题依赖，保留 DSH 未来接入区间所需的传输基础。
3. **删除两套资料功能。** 同步处理页面、菜单、标签页、接口注册、初始化、
   后台任务、专属测试、发行清单和依赖；共用文件只移除资料部分。
4. **补齐保留能力的回归。** 检查全新库与已有库启动、课程/MCP 搜索、
   视频题图、播放及 Codex 区间草稿和讨论历史；独立审查后再返修。
   DSH 区间需要实现和单独验收，不能仅凭现有单题测试宣布完成。
5. **更新功能说明与测试审查。** 第二业务 D2 按退出后的课程职责调整，
   不继续为即将删除的 PDF 阅读和框题业务新增修复；目录撤销对保留课程身份的影响仍需处理。

功能源码退役与清除用户资料、讨论记录、学习工作区是不同操作。
本方案不自动清除已有文件和记录，也不迁移真实学习数据。

## 技术明细

以下供实现与审查时定位，无需维护者逐项阅读或批准文件。

<details>
<summary>展开源码边界、依赖和验证入口</summary>

### 专属实现与混合入口

| 范围 | 定位与处理 |
| --- | --- |
| 当前资料前端 | `StudyCoursesPage.*`、`StudyMaterialsPage.*`、`StudyPageCanvas.tsx`、`StudyMarkdown.tsx`、`StudyQuestionPreview.tsx`、两种 `useStudy*BoxSelection`；同步移除专属测试 |
| 旧分类前端 | `MaterialsPage.*`、`MaterialDialogs.tsx`、`MaterialReader.tsx`、`api/materials.ts` 及资料开关 |
| 混合前端 | [App.tsx](../../frontend/src/App.tsx)、[ReviewTabs.tsx](../../frontend/src/components/ReviewTabs.tsx)、[TaskCenter.tsx](../../frontend/src/components/TaskCenter.tsx) 只清理资料分支；标签页仍管理视频状态 |
| 当前资料后端 | [study_materials.py](../../classcue/study_material_library/store.py)、[study_material_parser.py](../../classcue/study_material_library/parser.py)、[资料 API](../../api/study_materials.py) 中的文档、选区、资料题、补充图片和删除恢复路径 |
| 旧分类后端 | [materials API](../../api/materials.py)、[material_store.py](../../classcue/legacy_material_library/store.py)、[material_parser.py](../../classcue/legacy_material_library/parser.py)、[material_agent.py](../../classcue/legacy_material_library/agent.py) |
| 应用与发行 | [main.py](../../api/main.py) 当前无条件注册两套 router；[video_store.py](../../classcue/video_store.py) 初始化两套数据；同步核对 [release_manifest.toml](../../release_manifest.toml) |
| 依赖候选 | `pdfplumber`、`pypdfium2`、`markdown-it-py`、`python-docx` 在本次检索的业务源码中用于资料解析；退役时复查剩余调用后同步锁文件。Pillow 仍用于视频图片，reportlab 仍用于 PPT 导出 PDF |

### 必须先解除的依赖

- [study_courses.py](../../classcue/study_material_library/courses.py) 的 `initialize_courses()` 当前由资料初始化间接调用；
  `COURSE_SELECT` 查询 `study_documents`、`study_questions`。
  只移动初始化仍不够，`course()`、`for_folder()` 的查询也需要分离。
- [course_tools.py](../../classcue/course_mcp/tools.py)、[统一检索](../../classcue/library_search/unified.py)
  和目录历史逻辑仍使用 `study_courses`。保留核心身份即可，
  资料移动、资料题读取和统一单题记录不必全部随之保留。
- [codex_video_clip.py](../../classcue/codex_video_clip.py) 使用 `StudyCourseStore.for_folder()`；
  [codex_bridge.py](../../classcue/codex_bridge.py) 从
  [dsh_bridge.py](../../classcue/dsh_bridge.py) 导入 `encode`、`study_snapshot`，
  并依赖 DSH 公共错误类型。资料题快照还会实例化资料存储，需一起解除。
- [CodexVideoClip.tsx](../../frontend/src/components/CodexVideoClip.tsx) 当前固定使用 Codex；
  [DSH API](../../api/dsh_bridge.py) 接受 `question_id`，没有区间 API。
- [CodexDiscussion.tsx](../../frontend/src/components/CodexDiscussion.tsx)
  还导出连接设置；[DshQuestionActions.tsx](../../frontend/src/components/DshQuestionActions.tsx)
  包含视频单题讨论。不可依据组件名称整文件删除而留下悬空引用。
- [Codex 插件](../../integrations/codex-desktop/server.mjs) 同时提供课程 MCP
  和讨论上下文，区间依赖其 `video_clip` 支持、草稿、讨论页面与 Skill。
  核对构建生成物及安装清单，不删除整个插件。

### 测试与验收调整

- 专属测试候选：[test_materials.py](../../tests/test_materials.py)、
  [test_study_materials.py](../../tests/test_study_materials.py)、资料页面组件测试，
  以及资料浏览器脚本和合成服务。随功能退役，不继续维护其旧业务预期。
- 混合测试按保留场景改写：[test_study_courses.py](../../tests/test_study_courses.py)、
  视频库历史、搜索、桥接、任务中心和应用路由；不能整文件删除。
  [test_recycle_materials.py](../../tests/test_recycle_materials.py) 保护视频及附属学习结果的回收恢复，
  不属于上传资料库专属测试。
- 保留并执行 [test_codex_video_clip.py](../../tests/test_codex_video_clip.py)、
  [CodexVideoClip.test.tsx](../../frontend/src/components/CodexVideoClip.test.tsx)、
  [ClipRangeSelector.test.tsx](../../frontend/src/components/ClipRangeSelector.test.tsx)，
  以及课程 MCP、搜索、Codex 桥接、插件和发行检查。
- 核心拆分后需运行受影响的前后端检查、构建，再结合已知失败基线作完整回归。
  模拟 Codex 客户端或粘贴器的通过结果，不能替代最终桌面草稿验收。

本轮只是静态读取源码和测试断言，没有重新执行这些测试，
没有启动产品、访问真实资料库、调用模型或生成验证产物。
删除提示的局部验证见[第二业务报告](../validation/test-review-library-history.md)。

</details>
