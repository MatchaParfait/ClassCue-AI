# ClassCue 课程 MCP 工具参考

[连接方式与对话示例](course-tools.md)适合首次使用。本文记录当前工具参数、返回结果和行为边界。[MCP 工具定义](../course-tools.mjs)是参数与响应结构的代码入口。

## 工具与范围

| 工具 | 输入要点 | 结果 |
| --- | --- | --- |
| `list_courses` | 可选 `query`、分页 | 课程／文件夹 ID、路径、视频数与字幕覆盖 |
| `list_videos` | 可选 `course_id`、名称、字幕状态、分页 | 视频 ID、时长、字幕状态、关联转写任务和播放链接 |
| `search_library` | 字面查询为 `query`／`queries`／`term_groups` 三选一；`semantic_query` 可单独使用或与一组字面词混合，可选来源、范围、时间、排除词及快照分页 | 原文片段、来源证据、发音假设或语义相似度、播放链接、覆盖与截断及索引待建状态 |
| `get_semantic_status` | 可选课程／视频范围 | 本地模型状态、字幕索引覆盖与活动索引任务 |
| `start_semantic_prepare` | 持久 request_id，可选 CPU／CUDA | 准备或切换检索模型，可下载权重和独立环境，返回可查询、取消的任务 |
| `start_semantic_setup` | 持久 request_id，明确课程或视频，可选 CPU／CUDA | 先准备模型再建立该范围字幕索引，保留已完成视频并支持同请求重试 |
| `start_semantic_index` | 明确指定课程或视频 | 仅使用已准备模型建立本地字幕索引，返回可查询、取消的任务 ID |
| `read_transcript` | 视频 ID；可选起止秒数、`format`、`max_chars`、条数和续读游标，省略时间请求全片 | 默认 `[起始秒,结束秒,原文]` 紧凑行，或显式读取带编号和毫秒精度的详细行；字幕版本、总句数、当前条数和续读位置 |
| `open_video` | 视频 ID、可选起始秒数 | 桌面导航请求结果，不冒充播放器已经完成定位 |
| `plan_setup` | `goal`，可选偏好、型号和设备、是否设为默认 | 检查本机，返回可复用选择或模型准备计划 |
| `start_setup` | `plan_id` 和 `request_id` | 后台准备及验证，可用任务 ID 查询或停止。同一请求 ID 可找回原任务 |
| `preview_batch` | `groups`，每组使用课程、视频 ID 或本机目录之一，并声明操作 | 各组命中、已有结果、待做步骤、缺少的字幕和导入或 AI 影响 |
| `start_batch_processing` | 同预览参数，另需 `request_id` | 将所有组一次提交，返回一个持久任务 ID |
| `retry_batch` | 完整批次 `job_id`、新动作的 `request_id`、有重转提示时的 `retranscription_confirmation` | 重试未完成项，复用已保存的结果，继续原批次要求的未完成重转 |
| `resume_batch` | 资源暂停的完整批次 `job_id`、新动作的 `request_id`、有重转提示时的 `retranscription_confirmation` | 创建续跑任务，资源问题需先解除 |
| `get_job` | `job_id`，逐项结果可分页 | 状态、进度、统计、逐视频步骤及后续动作 |
| `cancel_job` | `job_id` | 请求停止处理任务并保留已保存结果 |
| `list_slides` | 视频 ID、起止秒数、分页 | 时段内已提取的 PPT 状态、可见区间和图片 ID，不启动提取 |
| `read_slide` | 视频 ID、PPT 图片 ID | 原生 MCP 图像及尺寸，校验图片所属视频 |
| `read_video_frame` | 视频 ID、秒数 | 指定时刻的实际视频画面，不要求已有 PPT |
| `read_analysis` | `video_id`／`video_ids`／`course_id` 三选一，可选方案和分页 | 所选范围的已保存考点／题目、各视频身份、复习状态及分析运行状态 |
| `list_jobs` | 可选状态、视频 ID、分页 | 找回任务 ID；活动任务优先，不自动恢复处理 |
| `get_processing_status` | 无 | 当前保存的处理选择、ASR 检查缓存和非敏感 AI 模型配置 |

完整批处理的 `options` 支持 `analysis_modes`、`asr_model_id`、`keywords`、
`use_keyword_prefilter`、`filter_formula_noise`、`filter_formula` 和 `force_retranscribe`。
省略 `analysis_modes` 时沿用 APP 已保存方案；首次无偏好时为中召回。
可选择高／中／低召回、题目提取、旧兼容方案或有效自定义方案；
预览返回可选方案 ID。处理直接复用应用现有入口，没有另建分析引擎。

### APP 与 MCP 共用处理方案

APP 将召回／题目提取选择保存在当前视频库的数据库中。
升级后首次打开新版界面，会把原来同库 `localStorage` 的选择迁入后端；
已有后端偏好时不覆盖，多个窗口同时迁移时只接受首个成功写入。
空选择仍为空，分析时明确拒绝，不悄悄回退中召回；自定义方案保存及执行时均校验有效性。
界面保存失败会显示错误，可重新读取；窗口重新聚焦或前台每 15 秒同步已保存选择。
多窗口保存携带版本号，过期写入被拒绝，避免覆盖较新的选择。

预览的 `analysis_modes_source` 区分 `app_saved`、`first_use_default`、`explicit`
和仅导入时的 `not_used`，并返回 `recall_selection_revision`。
按预览提交时将该版本作为 `expected_recall_revision`；APP 偏好变化则要求重新预览。
不提供版本时，以提交时的已保存偏好为准；显式传入方案只覆盖本次任务，不改偏好。
任务创建时保存实际处理方案，请求重放也不重新读取偏好。

读写偏好接口为 `GET/PUT /api/settings/recall-selection`，写入包含
`library_id`、`analysis_modes` 和 `expected_revision`。
ASR、设备及 AI 连接继续沿用应用已有设置。关键词、过滤表达式与覆盖转写等
页面临时输入不是全局偏好，MCP 仍需显式指定，不能宣称读到了未保存的表单状态。

启动、重试和恢复必须携带 8–100 字符的 `request_id`，只允许字母、数字、下划线和连字符。
请求标识与动作、参数摘要在创建任务时一同持久化。
工具响应丢失时，以同一标识及相同参数重试会返回原任务，即使任务已经结束或服务对象重建；
同标识换参数会明确报错。新的处理动作使用新标识，查询进度只用 `get_job`。
重试和恢复返回新的任务 ID，后续查询应使用新 ID；当前 AI 连接按原批处理规则取用。
取消返回“正在停止”仅表示收到请求，需继续查询终态。

`course_id` 使用工具返回的原值：

- 已绑定课程返回原课程 ID，普通文件夹返回 `folder:<ID>`；二者均包含所有子目录。
- 同一个文件夹只返回一个条目；每个子文件夹也可单独作为范围，路径用于区分同名目录。
- `root` 仅表示根目录下未归类视频，不包含子目录。
- 省略只读工具的课程范围表示全库；转写必须明确课程或视频集合。
- 列表、搜索和转写复用相同的范围规则，副视角附属来源不参与。

时间输入统一使用秒，可带小数。列表和搜索每页默认 20 条。
`search_library` 每页最多 60 条，普通列表每页最多 50 条。
字幕读取默认及最多 10,000 句，省略起止时间请求整份字幕；
默认 `format="compact"`，`columns` 固定声明为
`["start_seconds","end_seconds","text"]`，`items` 每行是 `[起始秒,结束秒,原文]`。
两个时间四舍五入为整数秒（半秒向上），不返回句子编号；起点至多取视频内最后一个
可定位整数秒，避免末尾短句取整后无法回看。短句起止同秒也保留，不补造时长。
原文不删减、不合并，时间范围先按原始毫秒时间筛选，边界处保留完整句子。
需要精确时间或句子编号时使用 `format="detailed"`，每行恢复
`segment_id`、`start_seconds`、`end_seconds`、`text` 对象，时间保留毫秒精度。
这只改变课程工具返回，数据库、原始字幕及后台考点／题目提取的编号均保留。

字幕整份 JSON 默认使用 `max_chars=32000` 的保守字符预算，
可在 1,000–200,000 之间调整；预算包含元数据及 JSON 转义，补充字符按 UTF-16
两个单元计数。`returned_count` 是本次条数，`total` 是范围内总句数。
超过条数、字符或字节上限时返回 `has_more=true` 和 `next_offset`；
续读保留原范围、格式、预算，并传入原 `transcript_version`，字幕变化时重新读取。
单条资料无法完整放入预算时明确报错，不截半句。

分析读取默认及最多 1,000 条，可一次选择最多 500 个视频或一个课程（含子目录）。
两者的条目数组均限制为 512 KiB 的 UTF-8 JSON，保留完整记录，超过容量时
返回续读信息。分析条目及运行状态均附 `video_id`，
`videos` 列出目标视频与各自条目总数，区分尚未分析与分析后无候选。
分析中的长标题、备注和引用仍保留既有截断及 `text_truncated` 标记。

课程 Skill 默认整份读取，不主动切分字幕或逐视频读取一周题目。
例如确定本周视频集合后，用
`read_analysis(video_ids=[...], analysis_mode="question_extraction")` 一次获取已有题目；
需要新做题目提取时，仍对整个集合预览，再一次提交后台批处理。
字符预算不等于模型 token 数，也不是所有宿主的完整性保证。
宿主若明确截断大响应，即使服务端 `has_more=false` 也不能声称读全：
字幕降低 `max_chars` 从受影响页重读，分析读取先降低 `limit`；
若较少条目仍截断，应拆小视频集合，因为 `videos`／`analysis_runs` 不随条目分页缩减。
搜索不提供语义或纠错保证；多词组合允许跨句，单个短语跨句切分仍可能漏搜。
完整批次逐项结果每页默认及最多 50 项，使用 `has_more`／`next_offset` 继续读取；
总体统计始终覆盖完整批次。预览只附前 50 个视频的名称及 ID，并返回是否截断。

## 本地连接

保留现有 stdio MCP 服务，由短生命周期 Python 桥接访问本地 HTTP 接口；
不要求 Agent 提供机器路径、端口或访问令牌。
安装器和应用连接设置登记应用位置；每次调用重新读取配置。
后端接口是 `POST /api/course-tools/{tool}`，
请求包含 `library_id` 与 `arguments`，通过本地 Bearer 凭据校验。
凭据只保存于应用忽略的运行目录，不作为工具结果返回。

服务未运行时通过既有启动器启动静态页面 API，不打开桌面或浏览器。
已有服务必须与登记的视频库及实例身份一致，不替换其他库的服务。
用户希望观看时再启动或复用桌面，通过受认证的 IPC 请求导航；
有未保存修改或桌面未就绪时返回错误，不覆盖用户操作。

### 点击链接直接打开网页端

课程工具返回的 `play_url` 使用
`/review/<video_id>?start_ms=<毫秒>&library_id=<视频库身份>`。
桌面版和 MCP 新启动本地服务时优先尝试 `127.0.0.1:8765`。
回放工具的 `play_url_scope` 为 `preferred` 时，Agent 原样引用该链接到长期笔记。
端口冲突时服务可使用临时地址，工具返回 `temporary`。对话里可临时使用，
长期笔记先保留视频名和时间，等正常重启恢复 `8765` 后重新取链接。
点击链接直接进入网页复习页并定位。查询字幕、看图及生成链接不会打开窗口。
网页端校验链接中的视频库身份；不匹配时显示错误，不加载播放器或登记视频标签，
避免在另一视频库中打开同 ID 的视频。

链接由后端 `classcue/playback/links.py` 统一生成，
`CourseTools._url()` 将视频库身份和毫秒定位附到各工具结果中；
MCP 返回这些地址，课程 Skill 规定回答时如何引用，不单独决定跳转目标。

`open_video` 继续直接通过受认证的 IPC 请求桌面导航，不经过浏览器；
它返回的 `play_url` 同样是网页链接。桌面有未保存修改时先唤起原窗口，
保留草稿并阻止导航。多个打开请求通过本机文件锁互斥，
正在打开时不排队执行另一个旧定位。回执仅表示桌面接受导航，实际播放器定位另行验证。

`/open/review/` 仍接受旧播放链接。HTTP 回看链接需要本地 API 可访问，
MCP 检索可按需启动本地 API。

新提交写入既有 `processing_jobs`，类型为 `batch_video_process`。
MCP 可查询、取消和重试界面创建的批次，也可查询已保存的 `course_transcribe` 和 `course_sequence` 历史任务。
同一 `request_id` 重发相同参数可找回原任务。任务队列中的视频受文件变更保护。

工具输入使用对象 schema、排斥未知字段并校验互斥目标；普通数据输出同时提供
`structuredContent` 和兼容文本，声明 `outputSchema`。`read_slide` 与
`read_video_frame` 仅使用 `content` 返回文字与原生图像，不声明要求结构化结果的
`outputSchema`，避免 Codex 优先读取结构化元数据而丢弃图像。
Base64 只放入图像块，不复制到文字上下文。业务错误通过 MCP `isError` 返回。
完整批处理、重试和恢复标记为有写入影响、可能访问外部服务；
带请求标识的动作标记为幂等。预览为只读，取消不承诺即时终止。

## 任务执行规则

### 初始化转写模型

将 `integrations/agent/skills/classcue-setup/` 放到客户端的 Skill 目录，沿用课程 MCP 连接。
`plan_setup` 检查已保存选择、内存、显卡、显存和安装空间。最佳优先 FireRed GPU，
赶时间优先 Dolphin。没有可用 NVIDIA 时检查 Dolphin CPU。工具返回的容量是首版保守筛选值和估算。
用户要求初始化时，Agent 说明计划后调用 `start_setup`。应用在后台加载模型并验证设备，
成功后按计划决定是否设为默认。已有可用的选择可以复用。首次只准备模型，
用户同时要求转写时才继续处理指定的视频。反馈精度或速度时，Agent 可通过同一 Skill 推荐替代方案。
另装模型与改默认分别由 `prepare_only` 和 `set_default` 表达。

### 按范围提交处理批次

`preview_batch` 和 `start_batch_processing` 接受相同的 `groups`。每组以 `course_id`、
`video_ids` 或用户指定的本机绝对 `input_directory` 选择范围。操作从 `transcribe`（补字幕）、
`extract_slides`（提 PPT）和 `analyze`（使用字幕分析）中选择，可在同一组组合。
例如一个请求要求给第一门课补字幕并提 PPT，给第二门课补缺失的 PPT：

```json
{
  "request_id": "process-course-001",
  "groups": [
    {"course_id": "folder:12", "operations": ["transcribe", "extract_slides"]},
    {"course_id": "folder:34", "operations": ["extract_slides"], "only_missing": "slides"}
  ]
}
```

已有有效 PPT 结果的视频会跳过该组的 `extract_slides`。同组若选择了其他操作，仍执行对应操作。
提取未找到稳定页面时没有成功发布的结果，仍算缺失。预览用 `match_count` 和 `selected_count`
区分命中和入选，`work_counts` 显示待做的步骤数量。重叠视频的操作合并，按阶段执行，一个请求得到一个任务 ID。
通过 `get_job` 查询逐视频操作和步骤状态。取消或中断时保留已保存的结果，重试或续跑会复用有效结果。

只有明确选 `analyze` 的视频才可能向当前 AI 服务发送字幕并产生费用。仅分析的视频缺字幕时，
预览列出相关视频，提交会拒绝缺前置条件的任务。若用户同时要求补字幕，请明确选择 `transcribe`。
省略 `options.analysis_modes` 沿用 APP 方案，可在预览后传入 `expected_recall_revision` 防止设置变化。

目录递归导入，按 APP 归档设置决定是否在校验后删除来源。重复视频复用库内身份并保留来源文件。
仅导入时传 `import_only=true`，各组指定 `input_directory` 并省略操作。

转写模型和设备在提交时固定。缺少权重或依赖时，先说明模型和设备，等用户同意后使用后端返回的
`asr_preparation_confirmation` 重试。仅在用户明确要求重新转写时使用 `options.force_retranscribe`。
预览或任务查询返回 `retranscription_warning` 时，向用户说明覆盖字幕和复习结果的影响。用户明确同意后，
将其中的 `confirmation` 作为 `retranscription_confirmation` 提交。资料变化使确认失效时重新查询并确认。

## 维护与验证

在仓库根目录运行以下命令。

```powershell
python -m pytest tests/test_library_search.py tests/test_subtitle_phonetics.py tests/test_course_bookmarks.py tests/test_study_bookmarks.py tests/test_course_tools.py tests/test_course_connection.py tests/test_course_batch.py tests/test_course_sequence.py tests/test_course_retrieval.py tests/test_subtitle_search.py -q
npm test --prefix integrations/agent
npm run check --prefix integrations/agent
```

常规回归使用合成字幕与模拟转写器。真实 Codex、桌面和本地 ASR 的结果单独记录，
不能用模拟测试通过代替实际调用验收。

## 检索参数与行为

### 可选的本地字幕语义检索

`search_library` 默认仍按字面和发音候选查找。显式提供 `semantic_query` 时，
使用本地 Qwen3-Embedding-0.6B 召回字幕片段；与一组字面词同传则以 RRF 合并排名。
字面组合只约束字面分支；课程、视频、时间与排除词约束两路，不自动扩大范围。
没有关键词重合的语义证据仍返回原字幕、原记录 ID、时间与 `context_range`，
`match_type=semantic`，`semantic_similarity` 是余弦相似度，不是回答置信度。
模型不自动纠正 ASR，不生成摘要或替 Agent 回答，不索引 PPT、上传资料或图片。

桌面 App 的字幕搜索弹窗只提供原文搜索。语义检索可在 Codex 中通过 MCP 使用，
独立网页仍可在搜索弹窗切换到语义模式。

APP“设置 → 课程检索”直接显示 CPU／GPU 两个单选项，显式准备独立模型环境，
再选择课程建立或更新索引。模型优先从官方 ModelScope 下载，大文件最多使用 8 路
HTTP 分段传输；文件下载失败时回退到 HF 镜像，进度显示实际来源。
两种来源均按官方 ModelScope 文件清单核对大小与 SHA-256，
校验不符不标记就绪；断点只保存已连续写入的前缀，停止后可重新准备继续下载。
权重和隔离环境使用已有模型存储根目录，不向主服务或 ASR 环境安装 PyTorch。
CPU/GPU 使用同一份权重和相互独立的运行环境，首次检测到 NVIDIA GPU 时默认 GPU，
否则默认 CPU；
已有设备选择保留，切换已准备设备复用本地环境，不重复下载权重。
推理仅读取本地权重，字幕不发往模型服务。
模型推理最多等待 120 秒；语义查询的本地 HTTP 等待 150 秒，MCP 桥接进程等待
210 秒，依次为结果处理和服务连接预留时间。普通查询仍沿用原超时。
更换模型资源目录时，检索权重与 CPU／GPU 选择随迁移带到新位置，兼容旧版环境标记；
独立运行环境保留原地，重启后按需重新准备，已迁移的权重可以复用。
准备前显示所选设备尚需下载的预计大小；已准备环境和共享权重不重复计算。
预计值基于固定版本依赖，实际下载量可能因缓存和依赖变化而不同。
显式下载后显示当前文件、已下载字节和速度；依赖安装没有字节进度时显示安装阶段，
不伪造百分比。缓存区同时显示 GPU 环境、CPU 环境和共享权重各自的占用，
没有文件时显示“无”；未准备但仍有文件时保留残留缓存状态，不当作已经清空。
可选择仅使用 GPU 并清理 CPU 缓存，或仅使用 CPU 并清理 GPU 缓存；
保留设备需事先准备，验证切换成功后再删除另一套环境。卸载 RAG 提示 AI 检索能力可能下降，
清除两套环境与模型文件，保留原字幕、PPT、课程索引及
ASR 共用下载缓存。清理沿用后台任务，开始后不提供暂停或停止按钮；
若意外中断，重新检查实际剩余缓存并允许继续清理。
网页端全局搜索默认使用原文模式，可切换为语义模式。语义结果显示尚未索引的视频数。

`get_semantic_status` 只读模型和范围覆盖；`start_semantic_index` 在现有后台任务队列
建立已保存字幕的索引，可用 `get_job`／`cancel_job` 查询或停止。
`start_semantic_prepare` 仅准备或切换模型。
`start_semantic_setup` 准备模型后为指定课程或视频建立索引。
两者要求持久 `request_id`；响应丢失后同参数同标识重试返回原任务，
新操作或失败后重新处理使用新标识。可选 `device=cpu|cuda`，
省略时捕获当前设备选择。普通查找不授权后台下载或索引；
用户明确要求开启某课程语义检索时可直接提交该范围的 setup。
任务保存目标视频列表，取消或准备失败不会继续建立索引；
已完成视频保留，下次重试复用。HTTP 对应
`POST /api/semantic/prepare` 与 `POST /api/semantic/setup`，
APP 可省略 `request_id`，由接口生成。
每块最多 500 字，按原字幕句和最多 90 秒讲解范围组合，保留少量句级重叠；
超长句切片保留原句时间，不虚构字符时间戳。
每个视频计算完成后原子发布，停止或失败保留此前完成的视频，重试复用当前版本结果。
字幕增删改使对应视频索引失效，发布前重新核对原文；模型文件指纹和分块版本隔离缓存。
升级启动仅建立空表，不自动向量化整库。

搜索仅读取已建索引，不隐式下载或建立索引；后台重型任务期间拒绝语义推理，
原文搜索仍可使用。模型空闲一分钟或其他重型任务开始前释放工作进程。
`semantic_coverage.pending_videos` 与缺字幕分别报告；覆盖不全不能断言课堂没有内容。
每次最多返回 100 个语义候选，`semantic_candidates_truncated` 单独标明截断，
`total` 是候选片段数，`total_is_exact=false`，不表示语义相关内容的完整数量。
分页继续使用 `snapshot_id`，来源、参数或模型变化后重新搜索。

### 按需字幕发音容错

`search_library` 的 `phonetic_mode` 控制何时按字幕读音查找候选。

| 策略 | 行为 |
| --- | --- |
| `auto`（默认） | 先查四类资料的字面命中；完整搜索无结果时，在原范围补查字幕同音候选 |
| `off` | 只查字面，不转换发音或准备发音索引 |
| `always` | 主动补查字幕同音候选，字面结果优先；适合用户提示同音错字或现有结果不相关 |

用户说“闭包可能被 ASR 写成同音字”时，可调用
`search_library(query="闭包", phonetic_mode="always")`。
用户明确指出错词“B包”时，先用 `queries=["闭包","B包"]` 做字面候选；
多个概念时，把原词和错词放进同一个 `term_groups` 组。
无需为每门课维护术语表，不额外调用 LLM、ASR 或音频服务。

本地使用 pypinyin 的词组读音，忽略声调，但完整匹配音节序列；
至少 2、最多 24 个音节，不启用任意编辑距离或模糊近音。
孤立英文字母按通用读音映射，例如 `B包 → bi bao`；普通英文单词、
数字和标点是边界，不逐字母拼读英文，不跨字幕句拼接单个词。
不枚举全部多音字读法，也不承诺恢复漏字、口音、任意英文或语义。
仅字幕使用发音候选；目录、书签、考点与排除词仍按字面匹配。

`phonetic_search_used` 表示本轮实际启用了发音候选，`phonetic_terms`
列出可转换的查询词。顶层 `match_type` 此时为 `phonetic_passage`，
具体片段和证据另用 `literal`／`phonetic`／`mixed` 区分实际命中方式。
证据保留原字幕、原记录和时间；`matched_terms` 包含发音命中的查询词，
`literal_matched_terms` 只列原文包含的词。每项证据最多 8 个 `phonetic_matches`，
其中保留查询词、原文词、音节、相对于摘录的字符位置及
`requires_verification=true`；详情省略时标记 `phonetic_matches_truncated`。
例如原文仍是“这里的 B包可以访问外部变量”，不能据此声称字幕已纠正为“闭包”。
Agent 应接 `read_transcript`、按需查看 PPT 后确认含义。

发音索引是库内可再生缓存。升级启动时只建空表，不转换整库；
首次发音搜索只补当前课程／视频／时间范围内的缺失或旧版本条目，
每次最多处理 4000 句或约 100 万原文字符（完成当前句后检查字符预算）。
未变化的字幕持久复用索引，改字、替换或删除字幕时自动失效。
转换在写事务外计算，入库前核对原文，防止并发修改留下旧读音。
缓存准备后重新取得一致的读取快照，任务控制锁不包住索引准备或检索。

`phonetic_index_pending>0` 表示范围内仍有待建索引的句子，返回
`search_complete=false`、`total_is_exact=false`，空结果为 `incomplete_search`。
可同参数从第一页重试，较大的库优先限定课程，不沿用未完成索引的旧快照翻页。
候选达到上限仍另报 `candidate_truncated_sources`。任何不完整搜索都不能断言没有讲解。
APP 原有搜索界面与旧搜索接口继续使用原字面规则。

### 统一视频库检索

`search_library` 默认查询四类视频库资料。
`catalog`（视频名称、课程及文件夹路径）、`bookmarks`（人工书签和整段提醒）、
`subtitles`（原始字幕）、`analysis`（已保存考点、视频题目和手动定位）。
不涉及上传资料全文、PDF 或 PPT OCR。默认字面查询不调用模型、转写或建立向量索引；
显式的 `semantic_query` 行为见前文。
原 `search_subtitles`、`search_bookmarks` 保留后端与旧调用兼容，不再出现在 MCP 工具列表中。
课程和视频列表继续用于浏览、确认身份及批处理选取。

- `query` 为一个字面词或短语；`queries` 最多 8 个词，默认 `any`，可用 `all`。
- `term_groups` 表达组内任一、组间全部，例如
  `[["范式","规范化"],["冗余","分解"]]`。最多 6 组、每组 8 词、总计 32 词，
  与 `query`、`queries` 三选一；使用它时不再设置 `match_mode=all`。
- 字幕允许在 `window_seconds` 内跨句满足组合，默认 45 秒、最多 120 秒。
  单个短语仍须在原句内出现；书签和分析在单条记录内满足组合。
  不将目录或其他来源拼成教师原话。相邻命中合并受窗口上限约束；
  单句字幕本身超过窗口时保留原句时间，不伪造字级边界。
- `exclude_terms` 最多 8 词，排除含词的匹配记录或字幕片段。
  片段内没有正向命中词的句子同样参与排除检查；外延上下文不作为匹配正文。
  相邻字幕或跨来源片段合并前也校验完整范围，遇到排除词时保留分开的合法命中。
- `course_id`、`video_id` 同时提供时取交集；`start_seconds/end_seconds` 须成对提供，
  仅保留相交的时间证据，不返回目录及无时间提醒，不自动扩大搜索范围。
- 排序考虑词覆盖、片段紧凑程度与多来源汇合，`diverse=true` 对同一视频后续结果
  适度降权。分数是检索启发式，不是语义相关性或回答置信度。

返回统一的视频片段，包含 `result_id`、目录、可空 `position_seconds`、
`context_range`、播放链接、命中词及最多 6 项 `evidence`。
每项证据保留来源、原记录 ID、原时间、最多 500 字摘录及截断标记；
`asr_transcript`、`user_bookmark`、`manual_marker`、`saved_analysis`、`video_metadata`
分别代表 ASR 字幕、用户备注、手动定位、模型分析和目录信息。
名称与无时间提醒保留空时间，不把视频开头当作讲解位置；
时长未知时不返回无法确认的字幕读取范围。
先选择候选，再用 `read_transcript(video_id, **context_range)` 核对上下文，
按需用 `list_slides`、`read_slide` 或 `read_video_frame` 看图。

各来源在同一 SQLite 读取快照内查询。统一搜索每页默认 20 条，可用 `limit=60`
一次取最多 60 条。翻页须原样提供 `snapshot_id`，资料或查询条件变化时从第一页重新检索。
每个来源最多收集 4000 个候选，超出时返回 `search_complete=false`、
`total_is_exact=false` 和 `candidate_truncated_sources`；
`total` 与 `source_counts` 仅描述已收集结果。应收紧课程、视频、时间或关键词，
不能把不完整查询的空结果解释为没有内容。覆盖情况单独返回。
检索在全局任务锁之外执行，返回前核对视频库身份，不阻塞任务取消。

例如用户说“找老师讲过怎样通过规范化减少重复存储的那一段”，Agent 可在确认课程后调用：

```json
{
  "course_id": "<list_courses 返回的 ID>",
  "term_groups": [["规范化", "范式"], ["冗余", "重复存储", "分解"]],
  "limit": 10
}
```

没有命中时，可在同一范围内换词或补查同音候选。

### 一个使用场景：找讲解，再核对 PPT

用户说：

> 在“算法”课程里找老师讲分治的地方，也看看当时的 PPT。
> 我可能记错词了，也试一下“递归”。

Agent 可以这样完成：

1. `list_courses(query="算法")` 确定课程 ID，沿用该课程范围。
2. `search_library(course_id=返回的ID, queries=["分治","递归"], match_mode="any")`。
   工具在同一范围内检索多个来源，合并相近命中并适度分散视频，
   返回片段命中词、来源证据、可空时间和 `context_range`。
   若用户只想查某节课，再传 `video_id`；与课程同时提供时取交集。
3. 从候选取 `video_id` 和 `context_range` 调 `read_transcript`，
   核对完整字幕，而不是仅靠搜索摘要判断老师讲了什么。
4. 调 `list_slides` 列出这段时间已有的 PPT，比较每张图的实际可见区间，
   再用 `read_slide(video_id=返回的ID, slide_id=返回的ID)` 看图。
   若要确认第 83 秒当时的板书或动画状态，调用
   `read_video_frame(video_id=返回的ID, start_seconds=83)` 看该时刻的视频画面。
5. 结合实际读到的字幕和图片回答，附视频名称、时间和播放链接。
   只有用户要求观看时才 `open_video`，检索和看图本身不打开播放器。

这里没有另一个模型替 Agent 回答：APP 只查找已保存材料、解码画面并返回证据，
Agent 负责选择候选和解释。没有 PPT 时工具返回空列表，不自动启动提取；
用户同意提取时才提交 `start_batch_processing(groups=[{video_ids: [...], operations: ["extract_slides"]}], ...)`。
不知道此前任务的 ID 时，可用 `list_jobs` 找回后再 `get_job`。

### 明确考点直接搜索，模糊印象边解释边定位

用户明确给出考点、术语或原话时，Agent 先按用户给出的内容检索，
不先猜其他知识点，也不要求用户再次确认目标。原词未命中或结果不切题后，
可围绕原目标补充别名、相关表达或同音候选。

只有用户无法明确考点时，才结合专业知识提出假设，
用专业名称加简短解释或小例子说明方向和准备搜索的关键词，随即开始检索。
例如先说明“第三范式（3NF）”与重复存储院系电话的例子，再尝试
“第三范式”“3NF”“传递依赖”，不等待用户先选概念。
过程中简要显示实际尝试的关键词、结果和方向变化，让用户可随时纠正或补充；
准备搜索与已经搜索分开说明，收到明确线索后优先采用。
经过几轮有实质变化的有限检索仍无法推进时，再概述已尝试的方向并询问关键线索。
专业知识与用户认同都不能代替课程证据，候选仍需读取字幕、按需看图核实。
这一流程由课程 Skill 指导 Agent；模糊定位可按需调用已经准备的语义检索，
不会因此自动准备模型、OCR 或建立全库索引；
真实执行效果仍需通过实际学习任务验证。

### 按学习任务主动核实

课程 Skill 将搜索结果作为候选入口。用户要求确认某个课堂说法或寻找更合适的讲解时，
Agent 先读相关片段的完整字幕，比较是否切题、条件是否一致、解释是否完整，
不把检索最高分直接当作最佳知识点。
若遇到 ASR 术语歧义、“看这个图”等画面指代、公式代码缺失或候选间冲突，
主动查询该时段 PPT 并读取相关图片，无需用户逐项指挥。
没有已提取 PPT 而仍需画面核实时，可以直接读取对应秒数的视频帧，
不自动开始 PPT 提取。选择图片时按实际可见区间核对，不把晚出现的答案算作早已展示。

证据足够时停止补查，普通定位或清晰完整的文字解释不强制取图。
存在多个候选时推荐更能回答当前问题、证据更完整的片段；
仍不能确认时说明疑点，不宣称遍历了全库或找到了绝对最佳。
这是供 Agent 决策的 Skill 指引，不是检索后端固定执行的取图流水线；
实际运行是否正确遵循，仍需结合具体学习任务观察，不能由静态校验推定。

### 检索和证据的边界

- 以字面检索为基础，可按需补充字幕同音候选；后端不自动扩写同义词，
  Agent 可按用户目标与线索提供相关候选词。
  `any` 是任一词命中；`all` 及关键词组合允许在有限字幕片段内跨句满足，
  单个短语仍不跨字幕句拼接。
  ASR 错字和跨句切分仍可能漏搜；无结果不等于老师没有讲。
- `total` 是合并后片段数，`source_counts` 是各来源合并前的匹配记录／片段数，
  `total_videos` 是命中视频数；候选截断时均不代表完整全库统计。
- 搜索证据最多 6 项、每项 500 字，分别提供文本和证据截断标记；
  上下文范围默认扩展前后 15 秒，可设 0–120 秒。完整字幕用 `read_transcript(video_id=...)` 一次读取，超过返回上限时再续读。
  每次查询使用一致快照，翻页核对结果指纹；转写或资料变化后重新检索。
- `empty_reason` 区分 `no_videos`、`no_subtitles`（仅查字幕且范围内都缺字幕）、
  `no_matching_content` 和 `incomplete_search`。结合 `coverage` 和 `semantic_coverage`
  判断哪些视频待转写或待建索引。翻到结果末尾的空页不等于无匹配。
- `list_slides` 返回提取状态的时间范围及真实可见区间。某页的精选状态
  不一定就是某秒画面；核对精确时刻使用 `read_video_frame`。
  图片以 MCP 图像内容返回，最长边缩至 1600 像素，不做 OCR 或模型分析，
  小字可能因缩放难以阅读；取帧仍受源视频帧率和可解码内容限制。
  读图工具在 `content` 中返回文字元数据和原生图像块。
- `read_analysis` 读取已经保存的结果，隐藏已移除条目，区分 `manual` 与 `analysis`。
  `analysis_runs` 用来区分尚未分析和完成后零候选；手动题目可能独立于分析存在。
  长文字通过 `text_truncated` 标明截断，模型概括不能冒充教师原话。
- `list_jobs` 列出课程处理、语义检索、转写初始化及历史课程任务。
  `get_processing_status` 只读已有模型检查缓存，保留检查时间和 `unknown`，
  不加载模型、不检查资源余量、不验证密钥、不发起网络测试。
  AI 的 `profile_configured` 只表示模型和地址已填写，不能证明连接可用。
