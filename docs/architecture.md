# 功能、代码与依赖对照

核对日期：2026-11-11；2026-11-17 补充资料退出及视频区间讨论边界。
本文描述当前源码工作区的主要边界，不是重构完成记录。
两套资料库仍接入应用，退出方向已确定，拆除尚未执行；
视频区间讲解通过独立片段 MCP 接入 Codex 和 DSH，旧讨论保留历史入口。
用途与实施边界见[资料库退役报告](plans/material-library-retirement.md)。
具体功能参数与使用规则从[文档索引](README.md)进入对应说明。

维护时先按功能找到入口，再查看核心函数、数据归属和调用方。
本文只维护主要封装与跨模块关系，不手工列出所有函数、路由和行号。

## 整体结构

```mermaid
flowchart LR
    UI["React 页面"] --> API["本地 HTTP API"]
    Agent["外部 Agent"] --> MCP["片段与课程 MCP"]
    MCP --> Connection["本机连接与认证"]
    Connection --> API
    API --> Tools["CourseTools 课程服务"]
    API --> Processing["转写、分析与 PPT 处理"]
    Tools --> Search["字面、同音与语义检索"]
    Tools --> Processing
    API --> Discussion["DSH / Codex 讨论桥接"]
    Search --> Store["视频库与派生索引"]
    Processing --> Store
    Discussion --> Store
```

这是逻辑职责图，不表示每个方框都已经独立成包。
[API 装配](../api/main.py)中仍同时定义任务管理、处理接口和其他业务路由；
[课程服务](../classcue/course_tools.py)还承担多种任务的调度。

片段 MCP 和课程 MCP 可分别直接接入外部 Agent，使用同一 stdio 构建产物的两个模式。
旧 Codex 插件继续承载原题讨论、历史上下文和已有课程连接。它们均通过本机应用提供数据，
片段模式只开放当前分享的读取入口。参见[独立连接说明](features/clip-discussion-mcp.md)。

## 功能定位

表中的“数据”是主要读写对象，不代表只有该模块可以访问。
多个功能读取同一份字幕或视频 ID 属于正常复用，关键是明确谁负责产生、修改和清理它们。

| 功能 | 页面或协议入口 | 主要实现与封装 | 主要数据及外部资源 |
| --- | --- | --- | --- |
| 视频导入、文件夹与改名 | [视频库页面](../frontend/src/App.tsx)、[单视频入口](../frontend/src/components/ProcessPage.tsx)、[共用导入控制](../frontend/src/hooks/useVideoImport.ts)、[副视角设置](../frontend/src/components/SecondaryViewControl.tsx) | [导入模块导览](../classcue/video_import/README.md)。`VideoImportExecutor` 为普通视频和副视角的本机路径导入及网页上传协调任务锁、登记、取消和回执。[视频库模块](../classcue/video_library.py) 负责托管登记和改名。[VideoStore](../classcue/video_store.py) 保存视频记录和副视角绑定。 | `videos`、`video_folders`、托管视频和改名恢复记录。副视角操作按主视频查询。导入操作保存在当前后台进程内。 |
| 视频库删除、撤销与重做 | 视频库工具栏与管理菜单 | `VideoStore` 的历史事务与恢复逻辑；[Windows 回收站适配](../classcue/windows_recycle.py) | `recycle_bin`、`library_undo_history`、`library_redo_history`、回收文件 |
| 播放、字幕与复习状态 | [ReviewPage](../frontend/src/pages/ReviewPage.tsx)、[VideoPanel](../frontend/src/components/VideoPanel.tsx)、[ReviewSidebar](../frontend/src/components/ReviewSidebar.tsx) | `VideoStore`、[播放链接](../classcue/playback_links.py)、视频与考点 API | 正式字幕、`video_markers`、播放跳转及掌握/移除状态 |
| 续看、书签与提醒 | [StudyBookmarks](../frontend/src/components/StudyBookmarks.tsx)、[书签 API](../api/study_bookmarks.py) | [StudyBookmarkStore](../classcue/study_bookmarks.py) | `video_study_progress`、`video_bookmarks`；不依赖资料阅读器 |
| ASR 模型选择、准备与转写 | 设置和处理页面、`/api/asr/*`、MCP 转写与顺序任务 | [视频转写模块](../classcue/video_transcription/README.md)统一处理音轨、字幕复用与写入。包根的 [models.py](../classcue/video_transcription/models.py) 管选择与权重，[transcriber.py](../classcue/video_transcription/transcriber.py) 管模型执行与会话内复用。各模型目录负责自己的运行环境、推理和恢复。 | ASR 权重、独立环境、设备选择、正式字幕和转写耗时 |
| 考点及题目提取 | [ProcessPage](../frontend/src/components/ProcessPage.tsx)、[RecallAnalysisPanel](../frontend/src/components/RecallAnalysisPanel.tsx)、MCP 完整批处理 | [video_pipeline.py](../classcue/video_pipeline.py)、[AI 供应商配置](../classcue/ai_provider.py)、[召回方案](../classcue/recall_schemes.py) | `video_markers`、`video_analysis_runs`、分块缓存；可能调用所选 AI 服务 |
| 视频处理任务与批处理 | [BatchProcessPage](../frontend/src/pages/BatchProcessPage.tsx)、[TaskCenter](../frontend/src/components/TaskCenter.tsx)、`/api/jobs/*` | [视频处理任务](../classcue/video_processing/README.md)负责持久批次执行和恢复，`api/main.py` 的 `JobManager` 负责排队和任务状态。[CLI 批处理](../classcue/batch_processing.py) | `processing_jobs`、持久批次请求、取消与资源暂停状态 |
| PPT 提取与导出 | [SlideExtractionControls](../frontend/src/components/SlideExtractionControls.tsx)、[PptViewer](../frontend/src/components/PptViewer.tsx)、[SlideSettings](../frontend/src/components/SlideSettings.tsx) | [提取流程](../classcue/slides/extraction.py)、[判页与精选规则](../classcue/slides/rules.py)、[共用读取](../classcue/slides/read.py)、[运行后端](../classcue/slides/runtime.py)、[PDF 导出](../classcue/slides/export.py) | `video_slides`、精选/时间轴截图、可选 GPU 环境；不做 OCR |
| 视频题图与自动配图 | [QuestionVisualButton](../frontend/src/components/QuestionVisualButton.tsx)、[题目 API](../api/questions.py) | [question_captures.py](../classcue/question_captures.py)、[question_visuals.py](../classcue/question_visuals.py) 的 `assign_question_image()` | `question_captures`、`question_visuals`、本地图片；本地配图与 LLM 识题分开 |
| 应用内题目理解 | [QuestionUnderstanding](../frontend/src/components/QuestionUnderstanding.tsx)、题目分析 API | [question_service.py](../classcue/question_service.py)、[question_analysis.py](../classcue/question_analysis.py)、[question_store.py](../classcue/question_store.py) | `question_materials`、`question_analyses`；与 Agent 直接看图是两条路径 |
| 字幕字面搜索与同音回退 | [GlobalSearch](../frontend/src/components/GlobalSearch.tsx)；MCP `search_library` | [视频库检索](../classcue/library_search/README.md)中的 `literal.py` 提供原文查询，`unified.py` 汇总目录、书签、字幕与分析，`phonetics.py` 管同音索引 | 原字幕、搜索索引与分页快照；前端字幕搜索和 MCP 统一搜索不是同一接口 |
| 本地 RAG / 语义检索 | 桌面与网页的 [SemanticSettings](../frontend/src/components/SemanticSettings.tsx) 管模型和索引。独立网页通过[语义 API](../api/semantic_search.py)查询，MCP 使用 `semantic_query` | [embedding_runtime.py](../classcue/library_search/embedding_runtime.py) 管模型，[semantic_index.py](../classcue/library_search/semantic_index.py) 管索引，[semantic.py](../classcue/library_search/semantic.py) 管召回与融合 | 共享 embedding 权重、CPU/GPU 环境、`semantic_videos`、`semantic_chunks`；当前仅索引字幕 |
| 课程 MCP | [course-tools.mjs](../integrations/codex-desktop/course-tools.mjs)、[course_tools API](../api/course_tools.py) | [course_connection.py](../classcue/course_connection.py)、[CourseTools](../classcue/course_tools.py)、[播放链接](../classcue/playback_links.py)、[命令行桥接入口](../scripts/codex_course_tools.py) | 连接登记、库身份、课程范围、字幕/PPT/任务；默认整份字幕及多视频分析读取，超容量续读；`play_url` 直接打开网页端，`open_video` 通过 IPC 打开桌面；不是 DSH 的工具代理 |
| B 站讲解检索 | 可选 Codex 插件及找题 Skill，见[安装说明](../integrations/bilibili/README.md) | [MCP 入口](../integrations/bilibili/server.py)、[批量浏览服务](../integrations/bilibili/bili_mcp/service.py)、[字幕匹配](../integrations/bilibili/bili_mcp/subtitle_search.py) | 直接读取 B 站视频元数据和字幕，独立管理缓存、扫码登录和请求预算 |
| MCP 看图 | `list_slides`、`read_slide`、`read_video_frame`、`read_analysis` | `CourseTools._read_image()`、[MCP 服务](../integrations/codex-desktop/server.mjs) 的图片返回分支 | 已提取 PPT、实际视频帧、已保存题目；图片交给外部 Agent 理解，不先存入资料库 |
| 片段讲解 | [视频片段界面](../frontend/src/components/CodexVideoClip.tsx)、[片段路由](../api/clip_discussion.py)、`read_clip` | [片段分享](../classcue/discussion/clip_share.py)、[片段预览](../classcue/codex_video_clip.py) | `clip_shares` 保存选区、授权范围、资料版本和所选图片，Agent 按需读取 |
| Codex 原题和旧片段讨论 | [原题界面](../frontend/src/components/CodexDiscussion.tsx)、[Codex 路由](../api/codex_bridge.py) | [CodexBridge](../classcue/codex_bridge.py)、[原生草稿适配](../classcue/codex_native_draft.py) | `codex_bridge_*`、学习工作区、快照及原生讨论绑定，旧片段入口用于打开历史会话 |
| DSH 桌面讨论 | [DiscussionSettings](../frontend/src/components/DiscussionSettings.tsx)、[DshQuestionActions](../frontend/src/components/DshQuestionActions.tsx)、[DSH API](../api/dsh_bridge.py) | [DshBridge](../classcue/dsh_bridge.py)、[命名管道客户端](../classcue/dsh_pipe.py)、[DSH 插件](../integrations/dsh-desktop/package.json) | `dsh_bridge_*`、DSH 会话与目录绑定；当前为单题，视频区间待接入，不整体随资料库退出 |
| 学习资料与手动选题 | `/study-materials`、[StudyMaterialsPage](../frontend/src/pages/StudyMaterialsPage.tsx)、[资料 API](../api/study_materials.py) | [StudyMaterialStore](../classcue/study_materials.py)、[study_material_parser.py](../classcue/study_material_parser.py)、[StudyCourseStore](../classcue/study_courses.py) | `study_documents`、`study_questions` 等表及资料文件；课程身份已被其他功能复用 |
| 旧分类复习资料库 | `/materials`；[构建开关](../frontend/src/featureFlags.ts)默认关闭 | [materials API](../api/materials.py)、[MaterialStore](../classcue/material_store.py)、[material_agent.py](../classcue/material_agent.py) | `material_*` 表及 `materials` 资源；与上一行是两套实现 |
| B 站讲解检索 | [BilibiliStudyPanel](../frontend/src/components/BilibiliStudyPanel.tsx)、[B 站 API](../api/bilibili.py)；界面默认隐藏 | [bilibili_study.py](../classcue/bilibili_study.py)、[bilibili_harness.py](../classcue/bilibili_harness.py)、[BilibiliStore](../classcue/bilibili_store.py) | `bili_*`、检索与核验证据；部分通用题图/题目理解代码仍借用这里的能力 |
| 学习结果分享、USB 交换与修改同步 | [StudyShareControls](../frontend/src/components/StudyShareControls.tsx)、[DeviceTransferControls](../frontend/src/components/DeviceTransferControls.tsx)、[设备 API](../api/device_transfers.py) | [study_share.py](../classcue/study_share.py)、[device_transfers.py](../classcue/device_transfers.py)、[study_sync.py](../classcue/study_sync.py) | 视频身份、字幕、考点、同步基线与回执；名字带 `study`，不代表属于上传资料库 |
| 副视角与播放降噪 | [SecondaryViewControl](../frontend/src/components/SecondaryViewControl.tsx)、[SecondaryAlignmentControl](../frontend/src/components/SecondaryAlignmentControl.tsx)、[AudioChannelControl](../frontend/src/components/AudioChannelControl.tsx) | [secondary_alignment_service.py](../classcue/secondary_alignment_service.py)、[playback_denoise.py](../classcue/playback_denoise.py) | 副视角关联、时间偏移、GTCRN；独立于资料库和 DSH |
| 路径、迁移与缓存维护 | 存储设置、[CacheCleanupSection](../frontend/src/components/CacheCleanupSection.tsx) | [asr_storage.py](../classcue/asr_storage.py)、[storage_migration.py](../classcue/storage_migration.py)、[application_data_migration.py](../classcue/application_data_migration.py)、[CacheCleanup](../classcue/cache_cleanup.py) | 模型/媒体/配置目录、迁移记录、可重建缓存；卸载功能与删除学习数据不是同一操作 |
| 桌面启动、更新与发行 | 桌面启动入口、更新设置、发行流程 | [desktop_app.py](../scripts/desktop_app.py)、[start_frontend.py](../scripts/start_frontend.py)、[app_updates.py](../classcue/app_updates.py)、[release.py](../scripts/release.py) | 所属进程、端口、签名更新、[发行清单](../release_manifest.toml) |

## 关键函数的契约

“契约”说明调用者能要求什么、会获得什么，以及执行时会修改哪些东西。
函数已封装不等于没有副作用，也不等于所在文件能够直接删除。

| 封装入口 | 输入与结果 | 副作用或边界 |
| --- | --- | --- |
| `register_managed_video()`，见 `video_library.py` | 本地来源及入库配置 → 视频登记结果 | 校验、归档文件并写入视频库；不能用普通数据库插入代替整个入库过程 |
| `prepare_video_for_analysis()`，见 `video_pipeline.py` | 视频 ID、ASR 选择及停止回调 → 状态与字幕数量 | 复用或生成字幕、落库并更新处理状态；不执行后续 AI 筛选 |
| `analyze_prepared_video_once()`，见同文件 | 已存字幕、judge、召回选项 → 状态与考点数量 | 可能调用 AI，保存分析与复习结果；和 embedding 语义检索不同 |
| `run_web_batch()`，见 `video_processing/batch.py` | 持久批次状态、存储及处理配置 → 批次推进结果 | 调度导入、转写和分析，保存逐条进度供暂停后继续和失败重试 |
| `prepare_extraction()`，见 `slides/extraction.py` | 视频 ID、视频库及提取选项 → 已确定设备的提取任务 | 网页和 MCP 共用。先生成再保存图片与数据库记录，失败保留旧结果。成功后尝试给题目配图 |
| `assign_question_image()`，见 `question_visuals.py` | 题目标记与已有 PPT → 配图状态 | 本地时间规则更新题图关联，尊重手动选择；不调用 LLM |
| `prepare_model()`，见 `embedding_runtime.py` | CPU/GPU 选择、进度与停止回调 → 准备本地检索模型 | 可能下载权重、安装依赖与验证设备；不读取课程并建立索引 |
| `build_index()`，见 `semantic_index.py` | 存储与视频 ID 列表 → 完成/复用/片段统计 | 调用本地 embedding，按视频提交索引；不修改原字幕 |
| `retrieve()` / `fuse()`，见 `semantic.py` | 搜索上下文、查询向量及模型版本 / 两路候选 → 排序候选 | `retrieve()` 读取数据库与原字幕核对证据；`fuse()` 合并排名，不生成解题答案 |
| `CourseTools.search_library()`，见 `course_tools.py` | 已验证搜索参数与可选库身份 → 带时间、证据及覆盖率的结果 | 管课程范围与任务资源检查；语义查询会加载本地模型，同音回退可能预热派生索引 |
| `CourseTools.start_semantic_setup()`，见同文件 | 明确范围、设备与请求身份 → 后台任务 ID | 组合模型准备和字幕建索引；用户界面与 MCP 复用这条业务路径 |
| `CourseTools._read_image()`，见同文件 | 视频/PPT 身份或取帧时间 → 图片与元数据 | 读取图片或解码视频，返回时核对来源身份；不运行识题模型 |
| `preview_clip()` / `clip_snapshot()`，见 `codex_video_clip.py` | 视频时间范围及所选 PPT → 预览 / 可传送的片段快照 | 读取字幕、图片并验证指纹；创建讨论由 `CodexBridge` 负责 |
| `CodexBridge.configure()`，见 `codex_bridge.py` | 学习工作区和客户端位置 → 已保存配置 | 同时登记课程 MCP 的应用位置；当前不能把它视为纯讨论设置 |
| `StudyCourseStore.for_folder()` / `question()`，见 `study_courses.py` | 文件夹 / 统一题目 ID → 课程归属 / 题目详情 | 当前混合课程目录、资料题和视频例题；部分读取路径会登记或更新统一题目身份 |
| `plan_migration()` / `migrate()`，见 `storage_migration.py` | 当前存储与目标配置 → 预览 / 执行结果 | 前者只预览；后者复制校验、提交路径并清理原文件，带恢复记录 |

## 数据归属

这里的“负责模块”指维护数据约束和生命周期的位置，不是对其他模块直接 SQL 访问的禁止声明。
当前仍有直接跨表查询，拆除时必须同时检查代码引用与 SQL 引用。

| 数据 | 负责模块 | 其他主要使用方 | 拆除注意 |
| --- | --- | --- | --- |
| 视频、文件夹、正式字幕、考点/题目时间段 | `VideoStore` 与处理流程 | 播放、搜索、MCP、分享、同步、讨论 | 产品核心数据，不能随资料库或桥接卸载删除 |
| `study_courses`、`course_questions` | `study_courses.py`；初始化由资料初始化入口间接调用 | MCP 课程列表/范围、`library_search/unified.py`、Codex 片段与原题 | 删除资料模块前，先保留或迁出课程身份与所需初始化 |
| `study_documents`、`study_document_blocks`、`study_questions`、`study_question_regions` | `StudyMaterialStore` | 资料阅读、手动选题、讨论快照 | 属于上传资料链路；区别于 `video_markers` 中的视频题目 |
| `material_*` | `MaterialStore` | 旧分类整理与资料 Agent | 属于默认隐藏的旧资料库，不能与 `study_*` 混为同一套 |
| `semantic_videos`、`semantic_chunks` | `semantic_index.py` | 语义检索、覆盖率状态 | 派生索引可重建；删除它不应删除字幕 |
| `video_bookmarks`、`video_study_progress` | `StudyBookmarkStore` | 续看、提醒、搜索、MCP | 是视频学习记录，不属于资料文件 |
| `dsh_bridge_*` / `codex_bridge_*` | 各自桥接模块 | 原讨论恢复与草稿流程 | 功能退役后可先保留旧记录；清除会话/工作区应另行决定 |
| `question_captures`、`question_visuals`、`question_materials`、`question_analyses` | 题图、配图及题目存储模块 | 视频例题、MCP 相关来源、Codex 原题、应用内理解 | 分清图片保存、本地配图和 AI 理解，不能按“题目”一词整批删除 |
| `processing_jobs` 与持久请求 | `JobManager`、`VideoStore` 及各任务实现 | 页面任务中心、MCP 查询、重试及恢复 | 更改任务实现时要考虑旧记录，不能只改当前页面 |

## 已确认的耦合

判断依据是“删除或修改一项功能，为什么会迫使另一项无关功能跟着修改”，
不是导入次数、文件长度或共享同一数据库本身。

| 位置与当前依赖 | 为什么增加维护成本 | 建议边界 |
| --- | --- | --- |
| `codex_bridge.py` 从 `dsh_bridge.py` 导入 `encode`、`study_snapshot`；多处 Codex 代码从 `dsh_pipe.py` 导入 `BridgeFailure` | 删除资料单题路径时，Codex 区间仍依赖混合模块；DSH 单题快照也先实例化资料存储 | 拆开资料单题与公共编码、快照及异常，保留 Codex 区间和 DSH 后续接入所需能力 |
| `CourseTools` 和 `library_search/unified.py` 直接查询 `study_courses`；`StudyCourseStore` 同时处理资料题和视频题 | 课程范围是核心能力，却借用了可选资料功能的表和初始化入口 | 保留稳定课程身份，将资料数量、资料操作与课程目录职责分开 |
| `CodexBridge.configure()` 同时保存讨论配置并调用 `register_application()` | 删除讨论设置后，课程 MCP 的连接登记入口也会丢失 | 将“连接课程 MCP”作为独立能力保留；讨论工作区设置按需存在 |
| `DshQuestionActions.tsx` 同时决定 DSH/Codex 分支并导出 `VideoQuestionDiscussion`；Codex 使用 DSH 命名的 CSS | 文件名无法说明实际包含的共用职责，删除 DSH 组件会破坏 Codex/题图入口 | 分开提供者选择、共用讨论入口和具体实现；保留部分使用中样式时同步改名 |
| `question_captures.py` 借用 `BilibiliStore.marker()`；题目理解复用 B 站模型和数据结构 | 普通截图和题目理解会随着可选 B 站功能变化；前端隐藏 B 站并未消除依赖 | 需要退役 B 站时先保留标记读取、图片验证和通用 AI 调用，避免直接删除整组文件 |
| `api/main.py` 定义 `JobManager`、`StoreProvider`、大量路由与生命周期；`CourseTools` 等直接操作 `jobs._lock` | HTTP 装配、任务实现和并发保护的修改面叠加，调用者依赖内部锁协议 | 新变更优先沿现有 router 拆分；需要调整并发时再提炼明确的任务操作入口 |
| 仅转写和批量重转已支持资源暂停后续跑。部分失败的批次在各入口提示的操作不同 | 批处理页能重试，任务中心和 MCP 查询却可能没有提示 | 根据任务状态和剩余工作提供可用操作。 |
| 默认隐藏的旧资料库仍注册后端路由、初始化数据表并进入发行清单 | “隐藏”容易被误认为“已经卸载”，后续删文件才暴露启动依赖 | 功能状态同时记录页面、路由、初始化、后台任务与打包状态 |

已有的合理封装包括 ASR 统一入口与各模型 worker、PPT 提取与运行后端、
RAG 的模型/索引/召回分工、存储迁移事务和独立书签存储。
这些边界值得保留。当前更需要修正上述具体依赖，而不是统一改目录或整体重写。
上述条目是静态核对结果，不是全项目的循环依赖、性能或运行故障审计。

### 独立走查候选

- **Strong · 视频库删除中断恢复。** 隔离库中，子进程移动第一个文件后立即退出，重开时视频条目仍在，但原文件滞留在暂存目录。后续应核对持久记录、移动文件与数据库提交的顺序。验收覆盖重开恢复、同名冲突和正常删除后撤销。 [视频库](../classcue/video_store.py) · [回收站测试](../tests/test_windows_recycle.py)
- **字幕检索。** 已完成原文回读和覆盖提示修复，已测量翻页成本。检索实现已归拢到业务包。 [业务包说明](../classcue/library_search/README.md)

## 拆除影响

复杂度是根据当前调用与数据关系做的相对判断，不是工时承诺。
纯移除入口通常较小；保留旧数据和共用能力的源码退役需要更多核对。

| 拟移除能力 | 相对工作量 | 先处理什么 | 保留什么及重点回归 |
| --- | --- | --- | --- |
| 资料单题讨论适配 | 中等 | 拆开资料快照与共用编码/异常；清理专属入口和调用，不整体删除 DSH 传输层 | Codex 视频区间、连接设置、课程工具及已有讨论；DSH 区间另行实现 |
| 学习资料上传、阅读与手动框题 | 较大，已确定退出方向 | 拆开课程核心与资料统计，解除资料题适配；同步清理专属入口、初始化和打包项 | 课程列表与搜索、视频题图、字幕/PPT、已有课程 ID、视频区间讨论；历史资料不自动清除 |
| 旧分类复习资料库 | 较小到中等，已确定退出方向 | 除隐藏页面外，还要清理 API 注册、初始化、专属任务、解析依赖与发行清单 | 当前视频/字幕流程和共用依赖；与新资料库分别核对删除范围 |
| RAG 可选环境 | 运行资源卸载较小；移除整项功能为中等 | 用户运行资源清理由现有检索设置处理；源码退役另需处理混合搜索参数、任务与数据库初始化 | 字面/同音搜索、正式字幕；可重建索引与课程原数据分开处置 |
| 应用内 AI 题目理解 | 中等 | 保留图片数据类型、截图验证和其他实际调用方；再移除分析 UI/API/任务 | MCP 原图返回与本地自动配图；无需强制保留应用内识题模型调用 |

拆除功能时按以下顺序核对：

1. 定义要消失的用户能力，以及仍要保留的共用能力和历史数据。
2. 搜索页面、路由注册、Python/JS 导入、SQL 表名、设置键和后台任务类型。
3. 先迁出被其他功能使用的代码与必要初始化，再移除功能入口和专属实现。
4. 更新发行清单、插件工具声明/构建产物和功能文档，避免随包文件遗漏或多带。
5. 验证保留能力，尤其是新库启动、已有库打开、课程身份、MCP、图片与任务恢复。
6. 把“禁用功能”“删除源码”“卸载依赖”“清除用户数据”分别说明；旧数据默认保留。

可从[DSH 测试](../tests/test_dsh_bridge.py)、[Codex 测试](../tests/test_codex_bridge.py)、
[片段测试](../tests/test_codex_video_clip.py)、[课程检索测试](../tests/test_course_retrieval.py)、
[课程目录测试](../tests/test_study_courses.py)、[语义检索测试](../tests/test_semantic_search.py)
和[发行清单测试](../tests/test_release_manifest.py)寻找现有行为约束。
这些是回归入口，不表示文档整理时已执行这些测试。

## 如何维护

本文件回答“改哪里、谁使用它、数据归谁、拆除影响什么”；
模块文档维护详细行为，函数旁的注释/docstring 解释局部契约和不明显的约束。
新增架构图不应取代对实际调用点的搜索。

- 新增/退役功能、改变模块职责、公共入口、跨模块依赖、数据归属或启用状态时，
  在同一修改中更新对应行；内部实现调整且边界不变时无需更新。
- 新增公共函数时，明确输入、结果和副作用；复杂的失败、取消和发布规则就近记录，
  不把实现细节全部复制到此表。
- 新模块按业务职责命名。可选集成需要公共能力时，先判断能力属于核心还是适配层，
  避免让另一条产品路径反向导入可选集成。
- 记录“当前如何实现”和“建议如何拆分”时分开写，未实施的建议不能当成现行约束。
- 维护少量关键依赖和数据生命周期，避免机械生成全函数清单后再手工维护第二份源码。
- 每次移除功能前，重新从引用和 SQL 核对调用方；本表是导航，不是自动依赖检查器。

人工维护一个功能时，可以按“功能定位 → 关键契约 → 数据归属 → 已确认耦合 →
拆除影响 → 对应测试”的顺序查阅。若发现表中职责与代码不符，优先修正对应行，
再决定是否需要局部重构。
