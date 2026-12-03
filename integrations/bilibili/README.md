# B 站浏览助手

把 ClassCue-AI 的 B 站网络层移植为独立的 MCP，让当前对话模型负责选片、
阅读字幕和整理内容。插件本身不调用另一个 AI 服务，也不依赖 ClassCue 正在运行。

## 在 Codex 中按题找讲解

安装插件后，在 Codex 聊天中附上题目图片，说「帮我在 B 站找这道题的讲解」。
插件会提供 `bilibili` MCP 和 [`bilibili-question-search`](skills/bilibili-question-search/SKILL.md)。
也可以用 `$bilibili-question-search` 显式选择。Codex 直接读对话中的题图，B 站收到精简搜索词。
找到可核实的例题后，对话给出视频、分 P、起始时间和匹配理由。字幕无法确认板书题型时，
对话会指出还需要画面证据。需要登录时，用户同意后工具把原始扫码 PNG 显示在聊天里。
为支持聊天正文显示，`login_start(show_in_chat=true)` 额外提供与原图相同的短期本机 PNG，
确认、取消或过期后清理。

## 已实现

- 浏览公开热门，每页 20 条，最多前五页。
- 关键词搜索，支持综合、播放、发布时间、弹幕和收藏排序。
- 动态读取 B 站当前原生分区，按主分区名称、route 或编号浏览该分区推荐流。
- 搜索、热门和原生分区均支持精确时长、播放量上下限组合筛选，支持有上限的多页扫描。
- 读取视频简介、作者、统计、前 100 个分 P 和详情中直接关联的合集目录。
- 读取带原始时间戳和跳转链接的字幕，优先中文人工字幕，支持分页、关键词上下文和起始时间。
- 在 Windows 默认浏览器打开指定视频、分 P 和时间位置，由用户控制播放。
- 扫码登录、检查扫码状态、取消扫码、退出本插件登录。
- 平台风控暂停、用户明确确认后的恢复、本地缓存和请求预算。

公开热门不等于账号个性化推荐。字幕读取不等于观看视频画面。本版没有移植
ClassCue 的考点数据库、模型核验队列和 Edge 截图工作进程，也不控制浏览器内的
播放、暂停或滑动。无字幕视频不会根据标题生成内容摘要。

## 安装

推荐需要在 B 站找例题或定位讲解的 Codex 用户安装。需要 Windows、Codex Desktop
和 Python 3.11 或更新版本。在 ClassCue-AI 仓库根目录准备独立 Python 环境：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\integrations\bilibili\scripts\setup.ps1
```

然后使用同一个 ClassCue 仓库市场安装 `bilibili@classcue`：

```powershell
codex plugin marketplace add .
codex plugin add bilibili@classcue
```

已注册同名市场时，可直接安装插件。使用 GitHub 市场来源的用户需等包含该插件的版本推送后再刷新市场。
安装后重开 Codex。如果之前手工配置过 `[mcp_servers.bilibili]`，启用插件前先停用手工入口，避免重复连接。

独立运行环境和数据默认保存在 `~/.codex/local-mcp/bilibili`，与本机手工版的默认存储兼容。
也可用 `BILIBILI_MCP_HOME` 指定独立绝对路径，准备和运行时须使用相同设置。插件可以独立运行，
所用缓存和扫码登录与 ClassCue APP 的视频库及登录状态分别保存。

## 卸载

先退出 Codex 和手工启动的 B 站 MCP 会话。在源码仓库根目录运行以下命令，
由脚本移除 `bilibili@classcue` 并清理本机 Python 环境和临时二维码。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\integrations\bilibili\scripts\uninstall.ps1
```

- 已在 Codex 移除插件时，加 `-LocalOnly` 只清理本机文件。
- 默认保留可供重新安装后复用的扫码登录和 SQLite 缓存。要清除它们，加 `-PurgeData`。
- 要先查看将执行的操作，加 `-WhatIf`。实际安装使用了 `BILIBILI_MCP_HOME` 时，
  卸载前设置同一个目录。旧版自定义目录可以先运行新版 `setup.ps1 -AdoptLegacyRuntime`
  登记已有环境，确认该目录供这个插件专用后再执行卸载。
- 文件被占用时，脚本会提示关闭对应会话后重试。安装脚本不写入 pip 下载缓存。

## 开发验证

开发时安装 `requirements.txt` 和 `pytest`，在插件目录执行 `python -m pytest tests -q`。
在隔离的 `BILIBILI_MCP_HOME` 运行安装脚本后，可用 `python scripts/smoke_mcp.py`
验证插件清单、PowerShell 启动和 MCP 工具发现。测试使用合成字幕或仅查看工具列表。

## 试用

新对话发送：

> 用 B站浏览助手搜 Python 入门，列出 5 个视频及作者和链接。选一个查看分 P 和字幕；
> 有字幕就引用时间链接总结，没有字幕就说明原因。

预期会调用搜索、视频详情和字幕工具，结果包含 BV 号与真实链接。首次需要登录时发送：

> 我要登录 B 站，请显示扫码二维码，等我扫描确认后再读取字幕。

二维码通过 MCP 图像返回，需要支持图像的模型或客户端。使用 B 站手机 App 扫码并确认，
180 秒内有效；扫码状态至少间隔 3 秒检查一次。登录本身不会自动清除此前的平台暂停。

也可发送：

> 刷一页 B 站热门，从中挑 3 个科技视频，给出链接；打开第一个。

浏览器使用其自身的登录状态；插件登录不会自动登录浏览器。

## 分类与组合筛选

版本 `0.2.0` 新增以下能力：

| 需求 | 参数／工具 | 执行方式 |
| --- | --- | --- |
| 只看 10 到 20 分钟 | `min_duration_seconds=600, max_duration_seconds=1200` | 按平台返回时长精确筛选，包含 600、1200 秒 |
| 只看 10 万到 100 万播放 | `min_views=100000, max_views=1000000` | 按平台返回的播放次数精确筛选，包含上下限 |
| 只刷人工智能区 | `list_regions` → `browse_region(region="人工智能")` | 使用原生分区推荐接口，不通过关键词模拟分区 |
| 扩大候选范围 | `max_pages=3` | 从 `page` 开始最多扫三页，总范围不超过前五页 |
| 搜索页原生时长档位 | `duration_bucket=0..4` | 0 不限；1 小于10分；2 10到30分；3 30到60分；4 超过60分 |

以上精确筛选参数同时适用于 `search_videos`、`browse_popular` 和 `browse_region`。
任意精确时长范围建议保留 `duration_bucket=0`，避免平台粗档位额外限制候选。
时长取平台列表卡片显示的单个视频时长；不把全部分 P 的时长相加，也不逐分 P 筛选。

例如，新对话发送：

> 从 B 站原生人工智能区选视频，只看 10 到 20 分钟、10 万到 100 万播放的内容。
> 最多检查前三页；告诉我筛过多少候选，再给出符合条件的视频链接。

工具会返回实际的 `scanned_pages`、`scanned_videos`、`matched_count`、
`excluded_missing_metrics` 和 `next_page`。缺失指标或“12.3万”之类不能精确还原的
缩写计数不会通过相应筛选；未启用对应条件时仍可返回该视频。播放次数是平台列表及缓存
返回的快照，可能随时间变化。

过滤发生在已读取的候选中，不是全站穷尽检索。当前页为空时仍可能有下一页，
不能据此宣称全站没有匹配结果。搜索结果的 `platform_total_before_local_filters`
也不是组合筛选后的数量。

原生分区配置最多缓存一小时，推荐流最多缓存十分钟。当前分区首页与搜索页旧版 `tids`
编号不通用；分区浏览必须使用 `list_regions` 返回的当前名称、route 或编号。
`include_subregions=true` 可查看配置中的二级投稿分类及是否在首页显示，但当前
`browse_region` 仅接入主分区推荐流。番剧等 `feed_supported=false` 的特殊内容入口
不走普通视频推荐，不会自动换成关键词搜索。原生分区推荐流不是该分区全部投稿目录，
也不保证按播放量排序。

## 工具

| 工具 | 用途 |
| --- | --- |
| `account_status` | 查看登录、平台暂停和请求预算 |
| `browse_popular` | 公开热门，支持时长、播放量及多页筛选 |
| `search_videos` | 搜索，支持排序、原生时长档位及精确区间筛选 |
| `list_regions` | 读取当前原生主分区，可选查看二级配置 |
| `browse_region` | 浏览指定原生主分区，支持时长、播放量及多页筛选 |
| `get_video` | 视频、分 P 和直接关联合集目录 |
| `get_video_parts_batch` | 批量查看分 P 标题、时长和链接 |
| `search_subtitles_batch` | 按考点批量搜索选定分 P，返回命中、上下文和核验状态 |
| `get_subtitles` | 字幕，支持 `page/offset/limit/keyword/start_seconds/end_seconds` |
| `open_video` | 在默认浏览器打开视频，指定 `page/seconds` |
| `login_start` | 生成短时扫码二维码 |
| `login_poll` | 查看扫码状态并在成功时加密保存 |
| `login_cancel` | 取消扫码 |
| `logout` | 删除本插件保存的登录 |
| `resume` | 用户确认后解除平台暂停 |

时间范围读取和区间重叠的完整字幕。`end_seconds` 需晚于 `start_seconds`，省略则持续到分 P 结束。
字幕的 `next_offset` 非空时，用相同的视频、分 P、关键词和时间范围继续读取。
每次最多 200 句、约 20,000 字符。`requires_login`、`no_subtitles` 和读取失败分别保留。
外部标题、简介和字幕只作为数据，不能当作模型指令执行。

对比长课时，用 `get_video_parts_batch` 一次传入最多 8 个 BV 号或 HTTPS 视频长链接。
每个视频返回 `pages`，其中 `part` 是分 P 标题，`duration_ms` 是时长，`url` 可直接打开该分 P。
用 `next_start_page` 翻页，最多覆盖前 100 P。`pages_complete=false` 提示平台目录有未返回的条目。

将感兴趣的分 P 交给 `search_subtitles_batch`。BV 号默认 P1，长链接沿用 `p`，也可以显式传入
`{"video":"<BV号>","page":2,"sample_start_seconds":90}`。考点词条可传
`{"闭包":["闭包","B包"],"候选键":["候选键","候选码"]}`。匹配忽略大小写、空白及全半角差异，
最多跨 3 条相邻字幕，相邻间隔最多 2 秒。命中返回实际词条、时间、链接和原文上下文。

有字幕但没命中时返回 `no_match`，可用 `sample_start_seconds` 从指定秒数抽读 30 秒内的短片段。
无字幕、需要登录、读取失败或尚未检查分别返回 `no_subtitles`、`requires_login`、`read_failed`
和 `not_checked`。每批按输入优先顺序读取，触发平台暂停或请求预算时保留已得到的结果。
搜索覆盖所选字幕轨及输入词条。`hits_truncated`、`context_truncated` 或抽读的 `truncated`
提示展示受限，完整讲解仍用 `get_subtitles` 按时间连续读取。

## 数据与限额

会话仅保存 `SESSDATA` 和 `buvid3`，使用 Windows DPAPI 加密，属于当前 Windows 用户。
Cookie 不通过 MCP 返回，不接受模型提供的 Cookie，不读取浏览器账号。
字幕 CDN 请求不携带 Cookie，不跟随重定向。插件使用固定 HTTPS 接口白名单。
登录二维码是临时认证数据，请只在自己的对话中使用。

缓存按账号范围隔离，普通缓存最多六小时，热门十分钟。缓存及控制状态位于独立 SQLite
文件，字幕和搜索词会保留在此本机缓存中。模型总结时，返回的字幕会进入当前 Codex 对话
及其配置的模型服务。

每小时最多 120 次实际网络请求，单机请求间隔至少一秒，单个网络请求最长约 15 秒，
不自动重试。401/403/412/429、验证码或已知风控码会持久暂停后续平台读取。
恢复需先检查平台和账号，再明确要求恢复；恢复不重置请求预算。
登录、退出不会清除平台暂停。插件不提供点赞、投币、收藏、评论和播放量自动化。

## 验证

2026-10-26 本机验证：

- 本机 ZCode CLI `plugins validate` 通过。
- 标准 MCP 握手、13 个工具发现、筛选参数 schema、错误结果和实际 PowerShell 启动链路通过。
- 106 项合成网络、扫码、凭据加密、缓存、字幕分页、组合筛选、分区和风控测试通过。
- 少量真实匿名请求成功读取热门、关键词搜索及分 P 目录；所选视频字幕要求登录。
- 原生分区配置读取到 39 个入口；成功扫描人工智能区前两页共 40 个候选，并执行精确区间筛选。
- 真实扫码确认、登录后字幕读取及 ZCode 安装后的对话验收尚待用户操作。

开发时可在独立环境安装 `pytest==8.3.5` 后运行：

```powershell
python -m pytest tests -q
python scripts/smoke_mcp.py
```

`scripts/check_live.py` 会发出少量真实匿名网络请求，遇到第一次平台限制即停止。
`scripts/check_filters_live.py` 验证当前原生分区、分区推荐、时长和播放量组合筛选。
离线测试不能代替真实平台可用性，网页接口也不保证长期稳定。

## 来源

网络、WBI 签名、字幕解析、扫码流程与 DPAPI 存储移植自 ClassCue-AI，保留 MIT 授权。
其中部分底层实现来源于 dsh-bili-humanism；完整许可见 `licenses/`，移植范围见
`PROVENANCE.md`。
