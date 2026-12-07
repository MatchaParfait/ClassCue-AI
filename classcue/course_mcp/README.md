# 课程 MCP

外部 Agent 可以查找课程、读取已有资料并提交后台处理任务。课程范围沿用视频库中的课程与文件夹身份。课程 MCP 和片段 MCP 共享本机连接，各自提供一组工具。

| 文件 | 负责什么 |
| --- | --- |
| [tools.py](tools.py) | 校验课程工具参数，查询课程范围、字幕、PPT、视频帧及分析结果，组织后台任务的预览、提交、查询和重试。 |
| [本地转写准备](../video_transcription/setup.py) | `plan_setup` 给出本机建议，`start_setup` 沿用现有模型准备队列和任务中心。 |
| [connection.py](connection.py) | 认证请求并校验本机服务、视频库和实例身份。服务未运行时按需启动。需要打开桌面回放时通过 IPC 请求导航。 |

用户运行 `connect.ps1 -Scope Courses` 生成客户端配置。Agent 通过 stdio 调用工具，Python 入口将请求转给本机 HTTP 路由。路由再调用 `CourseTools` 执行课程操作。片段模式走自己的读取路由。 [连接配置](../../integrations/agent/connect.ps1) · [stdio 入口](../../integrations/agent/server.mjs) · [Python 入口](../../scripts/classcue_mcp_tools.py) · [课程路由](../../api/course_tools.py) · [片段讲解](../discussion/README.md)

## 业务用例

**找回课堂讲解。** 用户按课程范围查找教师提到的术语，再读取命中视频的字幕和相关 PPT。当字幕超过返回容量时，Agent 可从上一次的位置续读。回放链接带有视频库身份与原视频时间。 [课程搜索](../../tests/test_course_retrieval.py) · [字幕续读与回放链接](../../tests/test_course_tools.py)

**一批处理不同范围。** `preview_batch` 和 `start_batch_processing` 使用相同的 `groups`，每组指定课程、视频集合或本机目录，并选择转写、提 PPT 或分析。重叠范围按视频合并操作，提交后用 `get_job` 查询各视频的步骤状态。重试操作可复用已保存结果，回执丢失时用相同的 `request_id` 和参数找回原任务。 [批处理回归](../../tests/test_course_batch.py) · [操作参数与示例](../../integrations/agent/docs/course-tools-reference.md#按范围提交处理批次)

**从聊天打开一段回放。** `open_video` 请求定位到已验证的本机应用。桌面仍在启动时等待就绪，有未保存修改时先唤起窗口并提示用户。 [连接与桌面导航回归](../../tests/test_course_connection.py)
