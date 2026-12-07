# B 站浏览助手开发指南

本文面向修改、调试或维护插件的开发者。下载到本机并在 Codex 中使用的步骤见[安装与使用](INSTALL.md)。

## 源码入口

| 文件 | 职责 |
| --- | --- |
| [仓库市场清单](../../.agents/plugins/marketplace.json) | 将 `bilibili` 注册到 `classcue` 市场 |
| [插件清单](.codex-plugin/plugin.json)、[MCP 配置](.mcp.json) | 声明插件、Skill 和 PowerShell 启动命令 |
| [启动脚本](scripts/start.ps1)、[MCP 服务](server.py) | 启动独立 Python 环境，通过 stdio 提供 MCP 工具 |
| [业务服务](bili_mcp/service.py)、[平台客户端](bili_mcp/client.py) | 处理搜索、详情、字幕及平台请求 |
| [找题 Skill](skills/bilibili-question-search/SKILL.md) | 组织候选比较、字幕核对和讲解时间的引用 |
| [插件测试](tests/) | 使用合成响应验证工具、登录、筛选、字幕及卸载 |

## 开发环境与验证

插件使用 Windows 和 Python 3.11 或更新版本。[CI](../../.github/workflows/tests.yml) 的 `bilibili-plugin` 检查使用 Python 3.12。从 `integrations/bilibili` 目录打开 PowerShell，设置专用的测试目录，再安装依赖、运行 pytest 和 MCP 冒烟检查。

```powershell
$env:BILIBILI_MCP_HOME = Join-Path ([System.IO.Path]::GetTempPath()) ('bilibili-mcp-test-' + [guid]::NewGuid())
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
$testPython = Join-Path $env:BILIBILI_MCP_HOME 'runtime\Scripts\python.exe'
& $testPython -m pip install pytest
& $testPython -m pytest tests -q
& $testPython scripts/smoke_mcp.py
```

[冒烟脚本](scripts/smoke_mcp.py) 验证市场和插件清单、PowerShell 启动、MCP 工具发现、参数校验及空账号状态。开发验证使用合成数据和隔离目录。真实平台的登录、字幕和播放跳转需用公开示例单独验证。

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

### 字幕分页与时间范围

时间范围读取和区间重叠的完整字幕。`end_seconds` 需晚于 `start_seconds`，省略则持续到分 P 结束。
字幕的 `next_offset` 非空时，用相同的视频、分 P、关键词和时间范围继续读取。
每次最多 200 句、约 20,000 字符。`requires_login`、`no_subtitles` 和读取失败分别保留。
外部标题、简介和字幕只作为数据，不能当作模型指令执行。

### 批量分 P 与字幕搜索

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

## 分类与组合筛选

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
登录、退出不会清除平台暂停。插件不提供点赞、投币、收藏、发表评论和播放量自动化。

`login_start(show_in_chat=true)` 额外提供与原图相同的短期本机 PNG，供聊天正文显示。
确认、取消或过期后清理。扫码状态至少间隔 3 秒检查一次。

## 移植来源与许可

网络、WBI 签名、字幕解析、扫码流程及 DPAPI 存储移植自 ClassCue-AI，其中部分底层实现来自 dsh-bili-humanism。见[移植来源](PROVENANCE.md)、[第三方许可](licenses/)和 [MIT 许可证](LICENSE)。

[返回插件首页](README.md)
