# 视频库删除、撤销与重做：测试审查

盘点日期：2026-11-17。
状态：三个子 agent 分别调查持久化、API 与 Windows 回收站、前端与浏览器脚本，
主 agent 已交叉核查并整理本报告。初次只读盘点未修改产品或执行测试。
后续人工已确认 D1、D2 的主要规则；删除确认框已按要求精简，验证结果另记。
副视频联动删除与课程绑定恢复待整模块修缮，D3 至 D8 仍待确认。
随后确定退出两套资料库并保留视频区间讨论，已完成
[用途与依赖盘点](../plans/material-library-retirement.md)。下文的资料页场景记录退役前的行为。

[返回测试审查与修缮计划](../plans/test-review-plan.md)。

## 阅读导航

**你主要看下面 D1 至 D8 的具体场景，判断行为是否符合需要。**
无需逐个批准测试函数，技术明细供 Agent 实现、复核和验证时使用。
“当前结果”表示从现有代码和测试断言读出的行为，不代表本轮已经实测通过，
也不表示这些行为自动成为已认可的业务规则。

**当前进度：D1、D2 的主要规则已确认；继续看 D3 至 D8。**
D1 的共享副视频范围另列边界；资料模块已确定退出，D2 按保留课程职责调整，
不把功能收缩方向当成已经完成删除。
D7 的结果未知重试、D8 场景二的历史恢复假成功需要优先补强保护。
D3、D5 和 D8 场景一主要是确认现有保护；D4、D6 包含是否过于严格的取舍。

## 维护者审核区

**本次范围：** 视频库中删除单个视频或整个文件夹，随后撤销、重做；
同时查看移动、排序共用的历史记录，以及文件、学习结果和系统回收站如何配合。
前后端按同一业务一起审核。

**不包括：** 复习页里移除考点、手动题目和调整跳转时间的撤销，
资料阅读器的选题撤销、模型缓存清理及普通视频导入取消。
这些虽然也叫“撤销”或“删除”，使用的是不同规则。

**现状概括：** 正常删除会先归集视频及相关媒体，再送入 Windows 回收站，
应用数据库保存恢复学习记录所需的信息；撤销与重做记录可跨刷新和重启保留。
现有测试对文件冲突、数据库失败和重试已有较多保护，
但课程关联、附属视频占用、请求结果未知等跨模块场景仍有缺口。
本轮不能据此宣称整个模块已验收。

---

## D1 删除一个视频，实际移走哪些东西

### 场景一：普通课程视频及其学习结果

**具体场景：** “高数”里有《第1讲》，已经生成字幕、考点、PPT 和题图，
并保存了书签、播放进度。用户点击这个视频的删除按钮。

**当前结果：** 先显示包含对象名称的应用内确认框，默认聚焦“取消”。
确认后，库内视频、相关音频、PPT 和题图等媒体归集到一个 ClassCue 文件夹，
移入 Windows 回收站；视频及关联学习记录从当前库中移除。
撤销会恢复原视频身份、归属和已保存的相关结果。
复制导入时保留在电脑原目录的那一份来源，不在本次删除范围内。

**已有测试保护：** 包括托管视频实际文件消失及恢复、题图和截图字节、
其他视频不受影响，以及书签、续看、副视角关联和分享回执的恢复。
这些分散在多个测试中，不等于所有学习数据表都已逐项验证。

**人工已确认：** 保持普通删除和撤销行为，不新增解释性小字或额外说明。
提示主体统一简化为“会将视频与字幕、考点等相关信息移入回收站”；
移除“在 Windows 中还原后，仍需回到软件撤销以恢复课程记录。”，
保留简短的 Ctrl+Z 撤销提示。文件夹确认仅补充其子文件夹范围。

**实施状态：** 提示框及已有文案断言已调整；没有因此改写后端删除和恢复逻辑。

### 场景二：这个主视频还关联一份专门导入的副视角

**具体场景：** A 是课程主视频，B 是只通过“副视角”入口导入的录像，
B 在视频库中没有独立卡片。用户删除 A。

**当前结果：** 删除 A 本身并移除关联，B 的文件和记录仍保留；
专属副视角仍保持隐藏。若没有其他主视频引用它，B 会占空间，
用户却无法从普通视频列表直接找到它。
撤销 A 可以恢复原有关联；清空 A 的回收材料不会据此自动回收 B。
这是源码推导出的边界，本轮未执行主视频删除的专属副视角联动实验。

**已有测试保护与缺口：** 有删除普通主/副视频后恢复关联的测试，
也有“手动解除副视角关联后仍保留隐藏文件”的测试；
没有找到直接验证此处“删除主视频、撤销、重做及专属副文件占用”的完整用例。
解除关联和删除主视频是否采用相同规则，需要单独决定。

**人工已确认：** A 与 B 是关联的一组视频，删除主视频 A 时应将副视频 B 一起删除，
避免留下隐藏占用；允许在副视角设置里单独删除 B，保留 A。
单独删除 B 按 D1 普通删除处理，需要实际移入回收站及保留可撤销材料，
不能只解除关联、保留 B 的隐藏文件。
撤销整组删除需要恢复 A、B 及其关联；撤销单独删除 B 时保留 A 并恢复关联。

**现有按钮与目标的差别：** 当前“删除副视角”实际调用解除关联接口，
其 title 也写明“保留视频文件”，与本次要求不同，修缮时需要一起调整。

**尚待核实的边界：** 本场景是只附属于 A 的 B。
若 B 还被其他主视频引用，或本身已有普通视频入口，不默认把此前 AI 建议中的
保留例外写成人工决定；实现前需说明连带影响并确定这些情况的范围。
这不影响“专属 B 随 A 删除、B 可单独回收”的已确认规则。

**实施状态：** 业务规则已记录，关联删除、单独回收及其撤销/重做待整模块修缮。

---

## D2 删除整个课程文件夹，学习资料会怎样

**具体场景：** 视频库“高数”文件夹包含“第一周”和“第二周”，
已经与“学习资料”里的高数课程绑定；该课程另有上传的 PDF 和手动选题。
用户删除整个“高数”，随后撤销。

**这项业务具体是什么：** 首页“学习资料”或文件夹里的“本课程资料”进入课程页，
可以导入 PDF、Markdown、图片，阅读并框选题目，保存原题、返回原文，
也可以查看视频中已有题图的例题并进入讨论。
“课程绑定”只是把这个资料页与视频库中的“高数”文件夹对应起来；
D2 审查的是删除/撤销视频文件夹会不会破坏这个对应关系，
不是在要求你使用资料阅读功能。

**两套资料功能需要区分：** 这里是当前启用的 `/study-materials`，
不是默认隐藏、已暂停的 `/materials` 自动分类“复习资料库”。
旧分类库可以另立退役范围；移除当前学习资料页面也可以评估，
但课程身份及统一题目身份还被 MCP 课程查询、搜索和 Codex 讨论使用，
不能把整组资料源码或表直接当成无用内容删除。

**当前结果：** 文件夹子树、其中的视频和视频附属结果一起删除，
包括空子文件夹；撤销可恢复原层级、视频和 ID。
独立上传的 PDF、手动选题和课程身份没有一起删除。
但是删除会解除该课程与视频文件夹的绑定，
现有撤销不保存和恢复这个原绑定：视频回来了，课程仍没有重新关联原文件夹，
课程里的视频例题也不能仅靠原绑定重新出现。

**已有测试保护与缺口：** 文件夹层级和空目录恢复已有测试；
“资料在视频文件夹删除后仍保留、可以另行绑定”也有测试。
没有找到“撤销删除后自动恢复原课程绑定”的断言。
重做时保护新课程绑定的测试，不能代替这里的原绑定恢复。

**AI 建议：** 删除视频文件夹继续保留独立上传资料，
撤销时同时恢复原课程关联；如果用户后来已经重新绑定，
保留后来的选择并说明冲突，不静默覆盖。

**人工已确认：** 采用上述资料保留、撤销恢复原关联及保护后续重新绑定的建议。
删除提示沿用 D1 已确定的简短文案，不额外增加资料解释段落。
之后用户确定退出当前与旧版资料库，保留视频区间向 Codex 或 DSH 提问的方向。
原先的 PDF 和手动选题保留规则作为当时决定记录；
资料页退出后不继续为这些将删除的业务新增修复。
核心课程身份仍被视频区间、搜索和 MCP 使用，其删除/撤销归属需要单独保留或调整。

**实施状态：** 原关联恢复尚未实施；当前先拆分资料与课程核心职责，
再按保留后的实际业务修缮。详见[资料退役报告](../plans/material-library-retirement.md)。
该报告只核查用途和依赖，没有删除模块或用户资料；DSH 视频区间尚未接入。

---

## D3 删除、移动和排序，按什么顺序撤销

**具体场景：** 先将 A 移进“高数”，再调整根目录排序，最后删除 B。
用户连续三次按 Ctrl+Z；也可能先刷新页面、重启应用再撤销。

**当前结果：** 先恢复 B，再撤销排序，最后把 A 放回原位置。
这三类操作共用数据库里的历史；根目录和文件夹窗口都可以撤销、重做。
成功的新移动、排序或删除会清空原来的重做记录；
失败或实际没有变化的操作不会消耗旧记录。
这不代表改名、导入或播放器内的修改都进入这份历史。

**另一个场景：** 用户正在输入名称，或打开删除确认框。
当前应用不会抢走输入框的文字撤销，也不会在确认框背后执行库撤销。
保存、撤销或历史尚未加载时，相关操作会被限制，防止重复提交。

**已有测试保护：** 数据库重开后的历史顺序、位置恢复、前端按钮与快捷键、
失败重试、目录和视频读取先后返回时的显示顺序均有对应断言。
前端“重开”测试是组件重新挂载，数据库重开另由后端测试保护。

**AI 建议：** 保留这套统一顺序和输入保护。
只要多种操作共用历史，就需要一起测试，不能只验证“删除后能撤销”。

**人工决定：** 待确认。

---

## D4 撤销后又有新内容，还能重做删除吗

### 场景一：用户确实增加或修改了学习内容

**具体场景：** 删除“高数”后撤销恢复，随后在它下面新建文件夹，
或修改视频内容、学习结果、课程绑定，再点击重做删除。

**当前结果：** 重做会比较恢复后的记录、文件字节、目录子树和课程绑定；
发现变化就拒绝，保留当前内容及历史，不继续按旧删除范围执行。
原位置被别的操作修改，或恢复会产生文件夹循环时，也会阻止布局撤销。

**AI 建议：** 保留“旧重做不能直接删掉后来的新增或实质修改”的保护。
用户仍可以针对当前内容重新发起一次明确的删除。

### 场景二：只是播放了一会儿

**具体场景：** 撤销后打开 A 播放十秒，保存了新的播放位置，
没有改字幕、题图或视频文件，然后点击重做删除。

**当前结果：** 当前实现比较整份恢复快照，其中包含播放进度等记录；
这类变化也会使快照不同，从而阻止重做。
已有“修改处理状态后拒绝重做”的测试，尚未找到这个单纯播放场景的直接断言。
此处是代码推导，本轮未实测。

**AI 建议：** 将有价值的新增学习编辑与自动变化的播放进度分开：
前者继续保护，单纯续看位置变化可允许重做，并保留新的可撤销材料。
这是对现有保守规则的候选调整，需要先确认取舍，再核实实现成本和数据保护。

**人工决定：** 场景一、场景二分别待确认；没有把自动进度变化排除出当前比较。

---

## D5 回收站被清空，或者原位置出现同名文件

### 场景一：Windows 回收站已经清空

**具体场景：** A 已删除，用户清空 Windows 回收站，之后回到应用按撤销。

**当前结果：** 报告回收材料已清空或移走，不生成没有视频文件的恢复条目。
历史仍保留，因此这个不可恢复的记录可能持续挡在更早的操作前面，
目前没有面向用户的“放弃这一条记录并继续撤销”入口。

**AI 建议：** 保留明确失败和不造空记录的保护。
本轮先不增加历史管理界面；是否需要显式放弃不可恢复记录，可后续根据使用需求决定，
不能自动丢弃失败记录或悄悄撤销更早的操作。

### 场景二：原路径已经被另一份文件占用

**具体场景：** A 删除后，用户在 A 原来的库路径放入了另一份同名文件，再撤销。

**当前结果：** 不覆盖新文件，保留回收材料和历史；
排除冲突后可以重试。回收材料曾被修改、缺失，或只剩不匹配的同名文件时也会拒绝。

**AI 建议：** 保留拒绝覆盖和可重试规则，不仅凭名称就认定文件是原 A。
如果用户先在 Windows 中还原了 ClassCue 文件夹，
仍需回到应用撤销，恢复原文件位置与学习记录。

**人工决定：** 两个场景分别待确认。

---

## D6 A 正在处理，能不能删除无关的 B

**具体场景：** A 在转写或处于资源暂停，B 是完全无关的已完成视频。
用户想删除 B，或者撤销此前对 B 的删除。

**当前结果：** 删除与删除类撤销/重做采用全库限制：
任意运行或暂停任务、存储迁移、未收尾导入都可能阻止它。
纯目录移动和排序的撤销不采用同样的文件限制。
界面不一定提前禁用 B 的删除按钮，用户确认后可能才收到后端拒绝。
目前错误文案还可能提到“移动视频或修改文件名”，与当前删除操作不完全对应。

**已有测试保护：** 有运行/暂停任务阻止删除视频、删除文件夹和旧回收撤销的检查，
也有真实线程固定竞争顺序，验证任务提交与删除不会交错。
没有找到新版统一撤销、重做在这些占用条件下的直接接口用例。
改名已有仅保护任务成员的测试，不能将这个结果扩大到删除。

**AI 建议：** 本轮先保留全库限制，将限制原因提前明确显示，
并补新版删除类撤销/重做的保护测试。
删除还涉及截图收集、课程子树及共享结果，直接套用改名的成员限制需要额外核查。
若你经常需要边处理 A 边整理 B，再将放开无关视频作为明确需求。

**人工决定：** 待确认是否接受先保留全库限制。

---

## D7 后台已经成功，界面却没收到结果，重试会做什么

### 场景一：第一次撤销已成功，成功响应丢失

**具体场景：** 先移动 A，再删除 B。点击撤销后后台已经恢复 B，
但是响应中断，界面显示“撤销失败”。用户点击“重试”。

**当前结果：** 前端直接再次请求“撤销当前最后一条操作”，
没有指定这是重试恢复 B，也没有先确认第一次操作的结果。
因此可能继续撤销 A 的移动。重做也有同类风险。
定时刷新即使知道当前最新历史已经改变，也不能把第二次请求自动变回同一次操作。

**已有测试保护与缺口：** 有“请求报错后可以重试”，
但模拟错误发生在历史实际修改之前，没有覆盖“已提交、只丢了回包”。
这是前后端分别调查后交叉核查出的风险，本轮尚未通过断网实验复现。

**AI 建议：** 重试必须对应首次那一条操作。
结果未知时先核对；不能将“重试同一次撤销/重做”变成“再执行下一条”。
请求身份、结果保存和查询方式由实现 Agent 设计，
通过故意丢弃成功响应的测试验证，而不是只模拟提交前报错。

### 场景二：删除已成功，确认框却还显示失败

**具体场景：** 删除 A 已提交，回包丢失；确认框留在页面上，
用户点击“重试移入”，但 A 已经不存在。

**当前结果：** 再次删除同一个 ID 可能只得到不存在的错误。
列表可能被后续轮询更新，确认框却没有据此核对首次操作是否成功。

**AI 建议：** 同样先确认首次结果，成功则显示实际结果并关闭确认框；
对象不在列表不能单独证明“正是本次请求删的”。
不要在结果未知时直接宣称失败或永久等待。

**人工决定：** 两个场景分别待确认。

---

## D8 删除或恢复中途失败，历史兼容能否算成功

### 场景一：正常格式的文件操作或数据库提交失败

**具体场景：** 视频已经移到回收暂存，音频移动失败；
或 Windows 已经回收，数据库最后提交失败。
另一次撤销也可能先恢复视频，再因音频或数据库失败而中断。

**当前结果：** 尝试把文件和数据库退回一致状态；
退回也失败时保留文件、恢复记录和明确错误，允许排除故障后重试。
启动和下次相关操作会尝试处理未完成删除日志；
已提交的删除日志不会被当成失败删除重新还原。
Windows 无法回收时取消删除，不回退为永久删除。

**已有测试保护与边界：** 对移动、哈希读取、SQLite 提交和回退失败有主动注入；
真实系统回收往返也有专用测试源码。
目前没有找到 API 启动时处理未提交删除日志及损坏日志的专用回归。
故障注入不等于已经实测断电、磁盘满或任意时刻强杀。

**AI 建议：** 保留文件、记录和重试保护，补 API 启动恢复用例；
不要将所有故障扩大为本轮必须完成的断电恢复工程。

### 场景二：一条旧恢复记录根本没有文件恢复清单

**具体场景：** 视频已经删除，但回收记录属于不完整旧格式，
只有数据库内容，没有说明视频、音频该从哪里恢复。

**当前结果：** 有一项测试明确要求这种记录仍可“恢复成功”，
只检查数据库重新出现视频，没有检查视频或音频回到原路径。
当前实现按空文件清单继续插入数据库，可能出现“列表里有 A，文件却没回来”。
这与正常恢复后因新文件冲突而报错是不同情况。

**AI 建议：** 退役“缺少关键文件恢复信息也算成功”的预期，
明确报错并保留现有材料，避免创建空壳条目。
项目仍在开发，是否继续维护其他有完整材料的旧格式转换可另行统一取舍；
此前撤回默认移动兼容，不能自动解释成所有历史兼容都已撤回。

**人工决定：** 两个场景分别待确认；本轮未修改兼容分支或测试。

---

## Agent 复核区

本区供 Agent 后续实施和独立审查使用，维护者按需查证。

### 初次盘点的基线、范围及执行状态

- 基线 HEAD：`13970e849ccd9d7013ba68a1b2ebb311357807ad`。
  结论依据 2026-11-17 读取的工作区，不只依据该提交。
- 工作区已有文档整理、工作流等未提交修改；
  `frontend/src/App.library.test.tsx` 也有既有修改，本轮直接读取并保留。
- 三个调查分工分别为核心持久化、API/系统边界、前端/浏览器。
  子 Agent 只汇报材料；主 Agent 复核课程外键、回收快照、历史接口、
  前端重试、附属视频标记和相关测试断言后编写正式报告。
- 本轮为模块盘点，不等于全项目测试全集和归属地图已经完成。
  下列主文件逐项映射，混合文件只纳入明确列出的声明；关联旁证单列。
- 没有运行 pytest、Vitest、构建、浏览器或 Shell 验收；
  没有通过/失败/跳过计数，没有借用导入模块的历史成绩。
  没有创建测试产物、启动验证进程或执行清理。

<details>
<summary>生产入口、真实/模拟边界和逐项测试映射</summary>

### 生产入口及共同依赖

| 入口 | 本模块中的职责 |
| --- | --- |
| [App.tsx](../../frontend/src/App.tsx) 的 `confirmRemoval()`、`undoLibraryAction()` | 删除确认、统一历史、列表刷新、快捷键及失败重试 |
| [RecycleConfirmDialog.tsx](../../frontend/src/components/RecycleConfirmDialog.tsx) | 对象说明、默认取消、等待、防重复提交、就地错误 |
| [client.ts](../../frontend/src/api/client.ts) 的库历史和删除函数 | 删除/撤销/重做 HTTP 契约；当前历史 POST 不携带请求身份或期望操作 ID |
| [main.py](../../api/main.py) 的库删除及历史路由 | 文件变更保护、任务锁、HTTP 错误、传递当前截图目录 |
| [video_store.py](../../classcue/video_store.py) | 回收快照、文件身份、失败补偿、持久日志、子树及统一历史 |
| [windows_recycle.py](../../classcue/library_edit/windows_recycle.py) | 独立 Shell worker、回收凭据、原项目恢复、拒绝永久删除 |
| [课程身份](../../classcue/course_identity/README.md)、[历史资料导出](../features/study-materials.md) | 课程与视频文件夹绑定、旧讲义归属 |
| [study_bookmarks.py](../../classcue/playback/bookmarks.py)、题图/PPT/分享/同步存储 | 需要随回收恢复的关联记录和资源 |
| [semantic_index.py](../../classcue/library_search/semantic_index.py) | 可重建的语义索引，与正式字幕数据区分 |

关键静态定位：

- `video_store.py:954`、`:995`：回收数据表及快照；
  `:1120`：搬动前保存大小和哈希；`:1165`：删除日志补偿。
- `video_store.py:1215`、`:1240`：删除事务及重做比较；
  `:1284`：外部视频来源不随库条目搬走；
  `:1368`：日志、Windows 回收与数据库提交的协调。
- `video_store.py:1413`、`:1418`、`:1488`、`:1785`：
  单视频/子树删除、恢复、统一撤销与重做。
- `study_courses.py:15` 的 `ON DELETE SET NULL`，
  对照 `video_store.py:954`、`:1590`：原课程绑定不在回收恢复清单。
- `video_store.py:605`、`:727`、`:1413`：专属副视角标记、默认隐藏和单视频删除范围；
  D1 场景二没有直接执行证据。
- `App.tsx:988`、`:1012`，`client.ts:326`、`:333`，
  `main.py:2514`、`:2533`：无身份的当前历史操作及直接重试。
- `main.py:2842`：删除的全库限制；`:1244`：API 启动删除恢复。

### 真实执行与模拟边界

| 层次 | 从测试源码确认会检查什么 | 不能据此证明什么 |
| --- | --- | --- |
| 普通后端测试 | 临时 SQLite、实际字节、文件移动、线程、补偿 | [conftest.py](../../tests/conftest.py) 默认将回收调用替换为返回 `None`，不触及 Windows 回收站 |
| `test_windows_recycle.py` 的多数声明 | 临时目录重命名模拟回收站，数据库及字节实际操作 | 不等于真实 Shell 行为 |
| 同文件 19、211、344 行的声明 | 实际调用 Shell；211 行参数化单视频/文件夹 | 仍需运行才能报告本轮通过；不证明播放解码或所有故障环境 |
| 同文件 240 行的声明 | 原生删除回调拒绝非回收路径 | 没有实际执行一次永久删除 |
| TestClient | 当前进程内 API 路由、锁及数据逻辑 | 独立 HTTP 服务、浏览器布局或网络断开 |
| 前端组件 | 替换 API 后的 DOM 事件、等待、错误和状态 | SQLite、文件恢复、真实系统回收站；历史由 JS 数组模拟 |
| 回收确认浏览器脚本 | 真实浏览器布局、焦点和交互；API 全被拦截 | 真后台删除及回收 |
| 真实撤销浏览器脚本 | 隔离后台的排序、移动、删除、刷新和撤销 | 脚本没有重做场景，也没有本轮运行结果 |

Windows 专用声明只按 `os.name` 跳过，源码未要求额外启用变量。
故障通过 `monkeypatch`、SQLite 触发器/authorizer、线程 Event 注入；
不能将这些分支检查扩大成任意中断、真实磁盘满或跨进程竞态均已验证。

### 回收资料与失败补偿

文件：[test_recycle_materials.py](../../tests/test_recycle_materials.py)。
以下 19 个声明全部纳入；函数名中的 `all` 不表示逐表建立并核实全部数据。

| 行 / 测试声明 | 实际断言及归属 |
| --- | --- |
| 65 `test_video_trash_and_undo_restore_all_related_tables_and_images` | D1：恢复视频/音频字节、marker、题目材料/图片哈希、题目及 B 站运行身份、trace、缓存 |
| 114 `test_other_video_evidence_and_global_state_stay_untouched` | D1：回收 A 不改变 B 的媒体和证据、全局控制及缓存 |
| 140 `test_folder_trash_and_undo_restore_nested_videos_and_empty_folders` | D2：三层含空目录、视频、题图及帧恢复原 ID/层级 |
| 165 `test_empty_folder_trash_and_undo` | D2：空文件夹恢复原名称 |
| 174 `test_undo_of_legacy_payload_without_new_tables_still_restores_video` | D8：缺新增表的旧记录只要求视频、marker 和视频字节，不证明新证据恢复 |
| 202 `test_failed_move_with_original_conflict_keeps_recycled_video_bytes` | D8：删除中断且原位被占，保留新文件及暂存旧视频，DB 不删 |
| 225 `test_failed_capture_restore_keeps_unrestorable_screenshots` | D8：删除回退遇题图冲突，保留新图与暂存旧图及原 DB |
| 256 `test_failed_move_without_conflict_restores_everything_and_clears_trash` | D8：移动失败且无冲突，全部媒体回原位，暂存空 |
| 282 `test_failed_undo_commit_returns_all_files_to_recycle_and_allows_retry` | D8：真实 COMMIT 被拒后文件退回、DB 未恢复、历史可重试 |
| 325 `test_undo_clears_restored_screenshot_garbage_so_later_collect_keeps_files` | D1/D8：删除精确的已恢复图片垃圾记录，后续收集不再删图 |
| 351 `test_failed_undo_compensation_keeps_original_and_allows_retry` | D8：恢复及回退双失败仍保留视频/音频，后续重试恢复 |
| 391 `test_undo_retry_does_not_treat_replaced_same_name_original_as_recycle_material` | D5：不认领同名不同字节新文件，不恢复 DB，不丢历史 |
| 414 `test_trash_identity_read_failure_keeps_original_files_and_database` | D8：搬动前哈希失败不移动、不删 DB、不建成功记录 |
| 455 `test_legacy_payload_double_failure_retry_uses_backfilled_identity` | D8：旧格式补交哈希后，双失败仍可识别原位旧文件并重试 |
| 498 `test_legacy_payload_with_lost_trash_does_not_claim_unknown_same_name_file` | D5/D8：旧格式无身份且丢材料，不认领同名新文件 |
| 519 `test_legacy_identity_read_failure_moves_no_files` | D8：旧记录补哈希读取失败，不开始搬动，可重试 |
| 558 `test_legacy_identity_commit_failure_moves_no_files` | D8：补身份提交失败不搬动、不假装完成补录 |
| 583 `test_legacy_payload_final_commit_failure_returns_files_and_keeps_identity` | D8：最终恢复提交失败后文件退回、身份保留，可重试 |
| 611 `test_undo_of_legacy_payload_without_files_key_still_restores_database` | D8：仅检查返回及 DB；缺文件恢复断言，候选改写/退役 |

### 截图目录与媒体迁移交界

文件：[test_recycle_storage.py](../../tests/test_recycle_storage.py)，8 个声明。

| 行 / 测试声明 | 实际断言 |
| --- | --- |
| 75 `test_undo_after_media_rebind_restores_slide_under_current_slide_root` | 删除后改截图根，图到新根、相对路径不变、视频字节恢复 |
| 93 `test_undo_with_unchanged_slide_root_restores_in_place` | 未改根时原位置及相对记录恢复 |
| 105 `test_undo_derives_relative_path_for_legacy_payload` | 旧记录缺 relative 时从 PPT 记录推导新根目标 |
| 126 `test_undo_conflict_in_current_slide_root_keeps_file_and_recycle` | 新根同名冲突不覆盖，旧图/历史保留，去掉冲突可重试 |
| 151 `test_folder_undo_after_media_rebind_restores_video_and_slides` | 文件夹恢复及截图到新根 |
| 168 `test_shared_slide_image_between_states_is_restored_once` | 同视频两个时间状态共图，只移动/恢复一次，保留两条状态 |
| 191 `test_undo_without_slide_root_restores_recorded_originals` | 未提供截图根时按原绝对路径恢复 |
| 203 `test_api_undo_after_media_first_bind_serves_slide_from_new_root` | TestClient 删除、直接写绑定配置、撤销、图片 API 字节相同 |

这些检查不证明视频/音频也恢复到新媒体根，不执行完整迁移接口；
当前视频/音频仍按回收记录的原绝对路径恢复，截图另有当前根映射。
应与存储迁移模块共同决定旧回收材料的目标位置。
同视频多个状态共图不等于跨视频共享同一物理图片的删除安全已验证。

### 统一撤销、重做与位置恢复

文件：[test_library_undo.py](../../tests/test_library_undo.py)，20 个声明。

| 行 / 测试声明 | 实际断言及归属 |
| --- | --- |
| 43 `test_mixed_move_order_and_delete_undo_in_persisted_reverse_order` | D3：重开后按删除、排序、移动逆序恢复精确位置；空历史 409 |
| 67 `test_folder_subtree_move_restores_parent_and_original_position` | D3：子树回原父目录/位置，后代层级和视频归属不变 |
| 81 `test_failed_and_noop_moves_do_not_consume_history` | D3：无变化不记历史，循环/非法排序不吞旧记录 |
| 98 `test_missing_parent_keeps_history_for_retry` | D5：原父目录不存在时位置/历史不变，补回后可重试 |
| 118 `test_new_untracked_position_is_not_overwritten` | D4：不覆盖后来未记入历史的位置变更 |
| 129 `test_undo_rejects_new_ancestry_cycle_without_losing_record` | D4：阻止新的目录关系导致撤销形成循环 |
| 141 `test_reorder_undo_is_atomic_and_retryable_on_database_failure` | D8：触发器中断排序更新，整次回滚，可重试 |
| 162 `test_legacy_recycle_records_migrate_before_new_layout_edits` | D3/D8：旧删除历史先迁入，再记录新移动，逆序可撤销 |
| 176 `test_direct_recycle_undo_updates_shared_history` | D3：旧撤销恢复后，共享历史不重复撤销同一删除 |
| 186 `test_new_siblings_are_kept_when_undoing_an_earlier_reorder` | D3/D4：恢复旧排序仍保留新同级目录 |
| 197 `test_undo_preserves_the_visible_order_even_when_server_positions_are_tied` | D3：移动/排序参数，持久保存原可见顺序，重开不漂移 |
| 224 `test_invalid_previous_order_does_not_change_positions_or_history` | D3：不存在/重复/非法类型/字符串 ID 不改位置与历史 |
| 234 `test_visible_reorder_is_undoable_even_if_the_server_already_has_the_requested_positions` | D3：数据库值不变但可见顺序变更仍可撤销 |
| 253 `test_mixed_history_redoes_in_reverse_undo_order_and_survives_reopen` | D3：全撤销、重开后按移动/排序/删除重做，仍可再撤销 |
| 281 `test_new_successful_edit_discards_redo_but_failed_and_noop_edits_do_not` | D3：失败/无变化保留重做，新成功编辑清空 |
| 296 `test_folder_delete_redo_rejects_new_descendants_and_preserves_retry` | D4：恢复后新子目录阻止重做，移走后可重试 |
| 315 `test_folder_delete_redo_protects_new_course_bindings_and_keeps_retry` | D2/D4：父/子及新/已有课程参数，后来绑定不被旧删除覆盖 |
| 344 `test_delete_redo_rejects_changed_metadata` | D4：恢复后改成 transcribed，重做拒绝且新状态/历史保留 |
| 355 `test_redo_layout_database_failure_is_atomic_and_retryable` | D8：重做布局更新失败全回滚，可重试 |
| 376 `test_delete_redo_keeps_files_and_history_on_failure_and_checks_changed_bytes` | D4/D8：改字节拒绝；真实 DELETE 失败保留原件及历史；解除后可重做/撤销 |

该文件 API 历史夹具的源文件在默认托管根外，
主要证明位置和历史，不应将其全部算成托管文件搬运证据。
376 行直接指定回收根，另有实际入库后的 API 测试补齐字节联动。

共享基线：[test_library_ordering.py](../../tests/test_library_ordering.py)，3 个声明。

| 行 / 测试声明 | 实际断言 |
| --- | --- |
| 19 `test_saved_mixed_api_order_survives_repeated_initialization` | 根/子目录、首项种类参数，重复初始化三次不改保存顺序 |
| 59 `test_old_library_schema_initializes_only_new_order_column` | 只在缺列时初始化 order，不重新解释已存位置 |
| 91 `test_multiple_zero_positions_are_not_reinterpreted_on_startup` | 多个零位置重开不重写，显示顺序稳定 |

### Windows 系统回收站

文件：[test_windows_recycle.py](../../tests/test_windows_recycle.py)，18 个声明。

| 行 / 测试声明 | 实际断言与边界 |
| --- | --- |
| 19 `test_real_shell_round_trip_preserves_files_and_removes_bin_entry` | 真实 Shell，中文/# 名称及嵌套文件往返字节相同，回收条目消失 |
| 45 `test_restore_after_windows_bin_was_emptied_never_recreates_an_empty_bundle` | 缺失回收项目不创建空目录 |
| 105 `test_delete_moves_one_bundle_to_windows_and_undo_cleans_local_staging` | 假回收站仅一份 bundle，重开撤销恢复字节/DB，清空暂存 |
| 124 `test_redo_recycles_a_new_bundle_and_keeps_future_undo` | 假回收站重做有新凭据，旧凭据失效，仍可撤销 |
| 138 `test_unavailable_windows_bin_rolls_back_files_and_library` | Shell 不可用，文件/DB 回原状，不建成功历史 |
| 152 `test_delete_commit_failure_restores_bundle_from_windows_before_file_rollback` | DB 提交失败先取回假回收 bundle，再恢复文件，DB 删除不提交 |
| 174 `test_emptied_bin_fails_undo_without_recreating_library_records` | 删除假回收材料后不造空记录，历史仍在 |
| 186 `test_bundle_already_restored_in_windows_can_be_undone_in_app` | 假 Windows 先还原，应用再恢复原位和登记 |
| 194 `test_undo_conflict_keeps_both_copies_and_allows_retry` | 原位新文件不覆盖，旧材料留回收站，解除冲突后恢复 |
| 211 `test_real_video_library_delete_undo_and_redo` | 真实 Shell，视频/文件夹参数，删除、重开撤销、重做、最终恢复 |
| 240 `test_shell_sink_refuses_a_permanent_delete` | 原生回调拒绝永久删除，未执行实际永久删除 |
| 246 `test_lost_worker_reply_uses_durable_receipt` | 假回收已完成、worker 回答丢失，持久凭据使删除正常完成且可撤销 |
| 265 `test_lost_receipt_rolls_back_via_original_shell_identity` | 假回收后无回执，按原 bundle 身份取回并补偿 |
| 279 `test_failed_compensation_recovers_before_retrying_delete` | DB/回退双失败保留日志，下次删除先补偿 |
| 311 `test_changed_windows_restored_bytes_never_restore_database` | 外部还原材料被改，不恢复 DB，保留材料/历史 |
| 328 `test_committed_delete_journal_does_not_restore_deleted_files` | 直接恢复已提交日志只清日志，不误还原已删视频 |
| 344 `test_real_shell_recovers_when_only_original_bundle_identity_is_known` | 真实 Shell 只凭原目录身份取回材料 |
| 359 `test_worker_timeout_is_a_recoverable_file_error` | 替换子进程超时，转为保留恢复记录的文件错误 |

246 行的 worker 回答丢失属于后端与系统 worker 的内部协议，
不能当作 D7 的浏览器 HTTP 成功响应丢失已经受测。

### API、任务与并发保护

文件：[test_job_file_races.py](../../tests/test_job_file_races.py)，13 个声明均作直接或关联证据。
任务/模型结果被替换，线程、锁、临时 SQLite 和文件操作实际执行。

| 行 / 测试声明 | 实际断言 |
| --- | --- |
| 128 `test_file_changes_are_rejected_while_a_job_is_active_or_paused` | running/paused × 删视频/删文件夹/旧撤销，409 且原件/状态不变 |
| 150 `test_a_submit_arriving_in_the_delete_window_is_rejected` | 视频/文件夹删除持锁时新转写不能提前读；删除后提交 404，无新任务 |
| 192 `test_a_delete_arriving_in_the_submit_window_is_rejected` | 转写先提交成功，随后删除 409，文件保留 |
| 259 `test_resume_rebuilds_the_queue_inside_the_job_lock` | 恢复批次时取消及删除不能抢先改变任务看到的视频 |
| 321 `test_resume_is_rejected_when_cancel_wins_the_lock_first` | 取消先拿锁，恢复拒绝，不重启已取消任务 |
| 382 `test_video_task_entries_validate_and_submit_inside_the_job_lock` | 四种任务入口验证与提交均受同一锁保护 |
| 424 `test_experiment_entry_validates_and_submits_inside_the_job_lock` | 实验入口验证及提交同锁，属于相关任务旁证 |
| 469 `test_question_analysis_validates_and_submits_inside_the_job_lock` | 题目分析不在无锁间隙读已删对象后再提交 |
| 520 `test_capture_upload_wins_against_a_waiting_delete` | 题图上传先成功，删除随后成功，不交错破坏 |
| 540 `test_capture_upload_after_a_delete_that_won_the_lock_is_rejected` | 删除先完成，随后上传 404，无新增题图 |
| 571 `test_material_save_wins_against_a_waiting_delete` | 题目资料/上下文先保存，再删除 |
| 592 `test_material_save_after_a_delete_that_won_the_lock_is_rejected` | 删除后再保存资料/上下文 404 |
| 602 `test_state_collect_cannot_delete_a_capture_restored_by_undo` | 删除尾部收集与撤销交错，恢复的题图记录/文件/字节仍存在 |

其他混合文件中明确纳入的相关声明：

| 文件 / 行 / 声明 | 实际断言与归属 |
| --- | --- |
| [test_video_library.py](../../tests/test_video_library.py) 78 `test_delete_moves_video_to_recycle_bin_and_undo_restores_it` | 先实际归档，再 API 删除/旧撤销；库文件字节和原路径恢复，移动来源不复活 |
| 同文件 475 `test_completed_journal_cleanup_failure_cannot_replay_later_file_changes` | 改名完成标记清理失败，后续删除/重新导入后启动不重放旧改名 |
| [test_api.py](../../tests/test_api.py) 414 `test_library_folders_can_be_created_moved_and_reordered` | 文件夹整组删除/撤销恢复来源信息和原归属 |
| [test_library_api.py](../../tests/test_library_api.py) 10 `test_library_folder_api_contract` | 文件夹/归属/排序接口共享基线，无直接回收断言 |
| 同文件 47 `test_folder_moves_preserve_subtree_files_and_persist` | 子树移动保留后代、视频与字节，重开仍在 |
| 同文件 74 `test_folder_move_rejects_cycles_and_missing_target_without_changes` | 环和不存在目标无副作用拒绝 |
| 同文件 88 `test_folder_move_to_same_parent_keeps_order_and_name` | 同父移动无变化，同名目标不强行合并 |
| [test_video_store.py](../../tests/test_video_store.py) 155 `test_video_store_logical_folders_and_mixed_order` | 混排及底层解散文件夹后的归属基线；底层 `delete_folder` 不等于 UI 回收删除 |

`test_video_store_migrations.py` 的声明及迁移/恢复相关段落核查后，
归为 schema 迁移相邻模块，没有计入本模块回收撤销清单。
`test_video_library.py` 的成员级任务保护主要断言导入或改名，不扩大到删除。

### 前端核心声明

文件：[App.library.test.tsx](../../frontend/src/App.library.test.tsx)，本范围 16 个核心声明；
其他移动/排序声明见后表。

| 行 / 声明 | 实际断言 |
| --- | --- |
| 246 `undoes deletion, movement and sorting in the order they happened` | 三次 Ctrl+Z 依次恢复，第四次不接管，无重复撤销 |
| 268 `loads persisted undo availability after the app is reopened` | 组件卸载/重挂后从替换 API 的历史恢复 |
| 280 `disables the persistent undo button until history is loaded after reopening` | 延迟读取时按钮禁用、快捷键不接管，完成后才可撤销 |
| 298 `keeps a failed undo available and retries it through the error action` | 模拟提交前拒绝，历史不变，再试恢复；不覆盖 D7 |
| 310 `preserves the restored position while directory and video refreshes finish at different times` | 列表延迟返回期间不拖动，返回后原顺序不漂移 |
| 326 `prevents repeated undo and new drags while restoration is pending` | 待定请求阻止第二次撤销和新拖动 |
| 341 `leaves native text undo and modal controls alone` | 编辑区及其他弹窗不接管 Ctrl+Z |
| 361 `rolls back a failed sort without adding an undo record` | 排序失败回退显示，不新增历史，原操作仍可撤销 |
| 376 `redoes a move through Ctrl+Y and the toolbar after reopening` | 快捷键及重挂后的工具栏重做移动 |
| 394 `keeps failed redo retryable and clears redo after a new edit` | 提交前拒绝后可试，新移动清空重做；不覆盖 D7 |
| 475 `shows the video name in an in-app dialog and cancels without a native prompt or delete request` | 对象名、精简后的回收文案、默认取消、焦点恢复，无原生确认/删除请求 |
| 492 `traps keyboard focus and supports Escape and backdrop cancellation` | Tab 圈定，Esc/背景取消不发删除 |
| 508 `submits only once, keeps the dialog open while pending and preserves Ctrl+Z undo` | 双击只发一次，等待中不关闭，成功后可撤销 |
| 536 `keeps API errors beside the confirmation and retries without a second prompt` | 模拟提交前错误就地显示，再试同对象；不覆盖已提交回包丢失 |
| 547 `confirms folders without opening them and preserves an open folder when a nested delete is canceled` | 对象及子树说明，取消嵌套删除保留窗口/焦点 |
| 2309 `undoes a folder move from inside a nested window and reveals its original parent` | 统一撤销返回原父及顺序，窗口切回原父，后代关系不变 |

文件：[shortcuts.test.ts](../../frontend/src/shortcuts.test.ts)，3 个核心声明。

| 行 / 声明 | 实际断言 |
| --- | --- |
| 89 `recognizes only plain Ctrl/Cmd+Z as the application undo command` | 精确修饰键，拒绝重复、输入法和已处理事件 |
| 101 `reserves undo keys and preserves unrelated preferences while removing old conflicting bindings` | 禁止其他命令占用撤销键，移除旧冲突而保留其他偏好 |
| 113 `recognizes redo combinations with exact modifiers and reserves them` | Ctrl+Y/Shift+Z 等精确识别及保留 |

前端核心共 19 个测试声明，不是 19 个独立业务场景，
不能与参数化展开数、后端声明数相加冒充覆盖场景数。

### 前端共享和相邻声明

以下用于解释统一移动/排序历史和读取状态，不算成额外的删除场景。
本表给出定位及断言摘要，避免要求维护者再审核相同规则。

| 文件 / 行 | 实际断言 |
| --- | --- |
| `App.library.test.tsx:994`、`:1008` | 移动成功须等回包；失败卡片不动，无提前成功提示 |
| 同文件 `:1028`、`:1627`、`:2089` | 发送新旧顺序；根/子目录排序独立；子目录排序不变成移动 |
| 同文件 `:1642`、`:1662` | 移回根更新两处列表及计数，保留窗口 |
| 同文件 `:1696`、`:1780` | 拖出或菜单移动失败保留原列表和计数 |
| 同文件 `:1708` | 重复拖出只发一次，等待服务端结果 |
| 同文件 `:2231`、`:2264` | 整子树移动保留后代，深层目录只移到直接父层 |
| 同文件 `:2290`、`:2336`、`:2357` | 失败重试同对象/目标，等待中不重复，自投/祖先移入后代被拒 |
| [App.library.sync.test.tsx](../../frontend/src/App.library.sync.test.tsx) 209、233、249、265、286 | 保留打开目录/排序，后台或拖动暂停轮询，返回刷新，读失败保留旧列表 |
| [useModalFocus.test.tsx](../../frontend/src/hooks/useModalFocus.test.tsx) 34 | 下层移除不抢上层焦点，Esc 仅关闭上层，最后释放滚动锁 |

`App.workbench.test.tsx` 检索声明并核查窗口相关片段后，
没有纳入直接删除历史断言；播放器本地历史、选题、书签单项撤销等另属其他业务。

### 浏览器脚本

| 文件 | 已读到的检查及边界 |
| --- | --- |
| [frontend_recycle_confirm.cjs](../../tests/frontend_recycle_confirm.cjs) | 26 行起全拦截 API；63 至 119 行检查长名、四种桌面宽度、焦点、取消、防双击、模拟错误重试、Ctrl+Z、减少动画。无实际文件删除 |
| [frontend_undo.cjs](../../tests/frontend_undo.cjs) | 10 至 12 行要求外部隔离服务及 fixture 根；66 行起核对数据身份，126 至 164 行实际排序/移动/删除/刷新/逆序撤销及子树移动。无重做场景 |
| [frontend_workbench.cjs](../../tests/frontend_workbench.cjs) | 269 至 282 行实际移动/拖出旁证，部分失败由 route 替换；不是完整删除历史验收 |
| [workbench_server.py](../../tests/fixtures/workbench_server.py) | 为真实撤销脚本提供合成库；不加载 pytest 的回收替换，因此 Windows 下删除会调用实际 Shell |

真实撤销脚本前半的复习页条目撤销属于其他业务，未纳入本范围。
本轮没有运行以上脚本，不复用导入模块的 workbench 执行结果。

### 已有跨模块保护

| 文件 / 声明 | 受保护内容及边界 |
| --- | --- |
| [test_study_bookmarks.py](../../tests/test_study_bookmarks.py) 79 `test_delete_undo_and_redo_restore_study_records` | 删除整目录后书签和续看消失，撤销恢复、重做移除、再撤销仍恢复 |
| [test_secondary_view.py](../../tests/test_secondary_view.py) 91 `test_recycle_and_undo_restore_secondary_association` | 删普通主/副视频参数，恢复偏移和主音频选择；不验证专属隐藏副文件回收 |
| 同文件 448 `test_secondary_upload_stays_out_of_library_counts_search_and_folder_batches` | 专属副视角不出现在普通列表/数量/搜索/批次 |
| 同文件 477 `test_secondary_upload_reuses_binding_and_stays_hidden_after_unlink_and_restart` | 解除关联后重开仍隐藏、文件保留；不是主视频删除测试 |
| [test_study_share.py](../../tests/test_study_share.py) 286 `test_import_receipt_survives_recycle_restore_and_is_cleared_by_retranscription` | 恢复分享导入回执，不冒充未导入；重新转写才失效 |
| [test_question_visuals.py](../../tests/test_question_visuals.py) 195 `test_bound_marker_survives_ai_cleanup_and_video_recycle` | 恢复题目身份及可用题图绑定；模型返回被替换 |
| [test_question_captures.py](../../tests/test_question_captures.py) 186 `test_video_deletion_cleans_screenshot_files` | 删除后题图原路径不再有文件；未单独断言撤销 |
| [test_slide_extractor.py](../../tests/test_slide_extractor.py) 532 `test_recycle_roundtrip_handles_shared_image_resource_and_temporal_metadata` | 合成提取的所有图片字节和时间字段回收往返相同 |
| [test_study_courses.py](../../tests/test_study_courses.py) 57 `test_course_identity_binds_folder_and_survives_rename_delete_restart` | 直接删文件夹后资料保留、解绑，重开可另行绑定；不检查回收撤销原绑定 |

### 建议修缮与缺口

以下包含已确认待实现的工作和仍待决定的候选项，不是已经全部实施或通过的项目。

| 编号 | 对应场景 | 候选处理及验证 |
| --- | --- | --- |
| G1 | D1 场景二 | 已确认专属 B 随 A 回收、也可在副视角设置单独回收 B；待实现及验证整组/单独撤销和重做，共享或独立入口边界另核实 |
| G2 | D2 | 资料退出后按保留课程身份重定验收；核实目录删除/撤销对课程、MCP 和片段讨论归属的影响，不为将退出的 PDF 阅读及选题新增修复 |
| G3 | D4 场景二 | 决定播放进度变化是否阻止重做，增加真实进度保存后的定向断言 |
| G4 | D6 | 保留或调整全库限制；补新版删除类 undo/redo 与任务、暂停、导入、迁移的接口保护 |
| G5 | D7 | 绑定首次操作结果；注入“后台已提交但成功响应丢失”，防止跨历史重试及假失败 |
| G6 | D8 场景二 | 改写/退役缺 files 仍只恢复 DB 的旧预期；同时断言不得生成无文件的假成功条目 |
| G7 | D8 场景一 | 补 API 启动时未提交日志恢复、损坏日志保留服务可用、已提交日志不重放 |
| G8 | D1/D2/共同依赖 | 为关键尚未逐项断言的数据挑选代表，包括同步基线/回执、实验记录和多种学习状态 |
| G9 | D3/D4 | 补真实后台浏览器重做链，覆盖根目录和文件夹窗口；现有脚本主要只有撤销 |
| G10 | 相邻存储/搜索 | 与迁移模块共同确认媒体新根恢复；语义索引允许重建及必要反馈单列，不误称字幕丢失 |

`study_sync_bases/receipts/schemes` 已在回收快照和恢复清单内，
但本次引用检索没有找到删除/撤销的专用往返测试，不能凭表在清单中就写成保护已验证。
语义向量表不在回收快照，删除与字幕重插触发索引失效；
正式字幕恢复与语义索引重建分别判断。字面搜索和谐音检索也不能一概称为全部丢失。
本轮没有扩大到扫描所有搜索、同步和迁移测试。

### 删除确认提示的局部验证（2026-11-17）

本次只修改确认框文案和已有文案断言，未实施 G1、G2 或其他后端修缮。
上述初次只读盘点的“未执行”记录保留；以下证据只证明本次提示修改。

| 检查 | 命令及结果 |
| --- | --- |
| 确认框组件相关用例 | `npm --prefix frontend test -- src/App.library.test.tsx --testNamePattern "in-app recycle confirmation" --maxWorkers=2 --minWorkers=1`：5 通过；124 项因筛选未执行，不代表完整文件通过 |
| 类型检查及生产构建 | `node tests/run_validation.cjs --label recycle-copy --build --serve -- node tests/frontend_recycle_confirm.cjs` 的构建阶段通过；保留既有大分块警告 |
| 首次浏览器启动 | 上述命令在默认 Playwright 模块不存在时退出，尚未运行浏览器断言；保留失败日志 |
| 浏览器复验 | 指向隔离 Python 环境内已有 Playwright 驱动，复用本轮构建后以 `--run-dir`、`--serve` 再跑同一脚本，通过 |
| 显示及交互 | 856、1316、1540、1920 像素四种桌面宽度，长名称无溢出；焦点、取消、防双击、错误重试及 Ctrl+Z 检查通过；主 Agent 查看 856 与 1920 截图 |

浏览器脚本拦截全部 API，本次没有删除真实文件或调用 Windows 回收站。
没有运行全套前端或后端，也没有据此宣布 D1 副视频联动或 D2 绑定恢复已实现。
组件仍有 React act、Router 和 Node 环境提示，本次未扩展修复这些无关问题。

本次组件测试和浏览器复验各自保留一轮产物，静态服务已关闭。
产物保存与清理见[测试产物目录](../testing-artifacts.md)。

</details>

## 决定与变更记录

| 日期 | 内容 | 实施与验证状态 |
| --- | --- | --- |
| 2026-11-17 | 用户同意开始第二个业务：视频库删除、撤销与重做 | 完成三份只读调查及主 Agent 汇总；未修改产品/测试、未运行验证 |
| 2026-11-17 | 按现有报告约定拆分具体场景、当前行为、建议和人工决定 | D1 至 D8 均待人工确认；没有把源码现状自动作为认可规格 |
| 2026-11-17 | 记录课程绑定、隐藏副视频、回执丢失和缺文件清单等风险 | 保留 G1 至 G10 候选修缮；需要确认的行为不先行实现 |
| 2026-11-17 | D1 场景一保持现有删除行为，精简提示框 | 已修改提示及既有文案断言；不增加其他解释性小字，运行结果另记 |
| 2026-11-17 | D1 场景二确认 A 连带回收专属 B，B 可单独回收且保留 A | 当前按钮仅解绑；真实回收与撤销/重做待整模块修缮，共享引用范围另核实 |
| 2026-11-17 | D2 采纳原关联恢复建议，同时澄清两套资料功能及移除影响 | 规则已确认待实现；没有删除资料功能、文件或表，也没有推断实际使用频率 |
| 2026-11-17 | 完成删除提示局部验证 | 5 项相关组件用例、构建及四种桌面宽度浏览器回归通过；首次缺 Playwright 路径的启动失败已定位并复验，产物保留供手动删除 |
| 2026-11-17 | 单独提交提示修复，确定资料功能退出方向并完成盘点 | 提交 `dddeb74`；两套资料库尚未删除，D2 按保留课程职责调整；视频区间 Codex 已实现、DSH 待接入 |

人工确认后，在本文件逐项写明决定及影响范围。
之后按已约定方式由同一实现者串行修缮整个确认范围，再独立审查、返修及验证回写。
测试运行范围依改动和共同依赖确定，不能把本次只读盘点写成修缮或验收完成。
