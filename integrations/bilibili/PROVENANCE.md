# 移植来源与边界

2026-10-26 从 ClassCue-AI 移植为独立插件。2026-11-28 随批量分 P 和字幕检索功能
归入 `integrations/bilibili/`，以可选 Codex 插件分发。

| 来源文件 | 插件文件 | 调整 |
| --- | --- | --- |
| `classcue/bilibili.py` | `bili_mcp/client.py` | 独立导入、搜索分页与排序、热门接口、详情补充、禁用环境代理 |
| `classcue/bilibili_login.py` | `bili_mcp/login.py` | 独立导入、PNG 二维码、共享请求预算和暂停检查 |
| `classcue/local_credentials.py` | `bili_mcp/credentials.py` | 独立导入、DPAPI 用途描述 |
| `tests/test_bilibili_login.py` | `tests/test_login.py` | 独立导入、PNG 断言和仓库接口适配 |

独立新增 MCP 服务、SQLite 缓存、工具参数验证、字幕分页和过滤、浏览器打开、启动脚本、
插件清单、测试市场清单及集成测试。

来源的 `bilibili.py` 包含改编自 dsh-bili-humanism 的实现，其原参考提交为
`15874772cbb692bce1fc2457812eebaa6b2b3695`。未引入其人格、手账、互动写入和角色资源。

ClassCue-AI 的 MIT 许可见 `licenses/ClassCue-AI-MIT.txt`。
dsh-bili-humanism 的 MIT 许可见 `licenses/dsh-bili-humanism-MIT.txt`。
新增代码同样按 MIT 授权，见插件根目录 `LICENSE`。

## 原生分区与指标筛选

`0.2.0` 实现时核对了 B 站自己发布的网页代码与 API 响应（2026-10-26）：

- 分区页面：`https://www.bilibili.com/c/tech/`。
- 其加载的脚本：`https://s1.hdslb.com/bfs/static/shanks/channel/assets/index-bedd2c00.js`。
- 从该脚本确认动态配置接口 `/x/kv-frontend/namespace/data`，
  参数 `appKey=333.1339,nscode=10`；按 `channel_list.sort` 及 `channel_list.*` 读取当前分区。
- 从该脚本确认分区推荐接口 `/x/web-interface/region/feed/rcmd`，
  参数 `from_region,display_id,request_cnt,device=web,plat=30`；没有更多内容的状态为 `62013`。
- 搜索页面：`https://search.bilibili.com/all`。
- 其加载的脚本：`https://s1.hdslb.com/bfs/static/shanks/laputa-search/assets/index-ac4b081b.js`。
- 从搜索脚本确认 `duration=0..4` 为粗时长档位，搜索页仍保留旧分区编号。
- 实际响应核对了搜索卡片的 `duration/play` 和原生分区卡片的 `duration/stat.view`。

上述脚本仅用于核对接口和字段，没有复制或执行网页业务代码，也不在运行时抓取或执行
这些脚本。原生分区来自动态 JSON；精确区间筛选、多页扫描、去重、缺失指标处理及测试
为本插件新增实现。
