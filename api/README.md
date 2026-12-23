# Local FastAPI API

Run from the repository root after installing the API extras:

```powershell
python -m pip install fastapi uvicorn httpx
python -m api.main
```

The server binds to `127.0.0.1` by default. `CLASSROOM_API_PORT` controls the
port, and `CLASSROOM_API_HOST` can be set by an explicit local startup
configuration when a different bind address is intentionally required.
The API uses one database for its entire lifetime, resolved by `app_storage.py`.
`GET /api/library/status` reports its identity and job state. There are no
workspace creation or switching endpoints. `CLASSROOM_DATA_ROOT` isolates a
development/test installation; ordinary launches use the saved library data directory.

The ASGI entry point is `api.main:app`, and the direct module entry point is
`python -m api.main`. The default port is `8765`.

Batch processing is available at `POST /api/batch/process` with a JSON body
containing `folders: string[]` (or existing `folder_ids: number[]`) plus the
same analysis options as the single-video endpoint. Each selected physical
folder is registered as a logical library folder, and its videos are processed
sequentially in one durable job. The job can be inspected through
`GET /api/jobs/{job_id}` or its SSE endpoint.

课程 MCP 的 `start_batch_processing` 使用同一个任务队列。一次提交按视频保存所选步骤，
任务详情的 `batch_entries[].steps` 提供各步骤状态及结果数量。追加的提交按任务排队。
发生资源暂停或部分失败时，通过现有继续和重试入口补做剩余步骤。参见
[视频处理模块](../classcue/video_processing/README.md)。

Video responses include `file_change_block_reason` (`null` when unlocked).
`PATCH /api/videos/{video_id}/filename` checks only that video's membership in
queued, running or resource-paused jobs, including every member of durable or
legacy batch queues. Unrelated files can be renamed while processing continues.
The backend rechecks under the submission lock; a disabled frontend control is
not the safety boundary. Completed, failed, stopped and `awaiting_api` jobs no
longer reserve files. Storage relocation still locks all files. Web batch and
interactive import requests retain their existing global exclusion.

Cross-video subtitle search is available at `GET /api/library/search?q=...`.
It returns matching subtitle text, video metadata, millisecond jump positions,
highlight parts, and paginated counts from the single video library. Search
implementation and tests are linked in the [library search module](../classcue/library_search/README.md).

## 视频导入控制

桌面路径导入和本机程序化客户端传送视频字节时，可以先 `POST /api/videos/imports?filename=...`，
再将返回的操作 ID 作为 `POST /api/videos/register` 的 `operation_id` 字段，
或 `POST /api/videos/upload` 的同名查询参数。创建操作不代表文件已导入。

导入副视角时，在创建操作的请求中添加 `secondary_for=<主视频 ID>`。本机路径通过
`POST /api/videos/{主视频 ID}/secondary-view/import` 提交 `operation_id`；
程序化客户端传送文件时，通过 `/api/videos/upload` 提交 `operation_id` 和 `secondary_for`。
预留时指定的主视频必须与提交目标一致，成功回执包含 `secondary_view`。

普通浏览器的产品界面不创建新视频，文件上传请求会提示改用桌面应用。本机程序化接口保留既有调用方式，不增加新的导入凭证；这是网页端行为限制，不是对程序调用方的身份认证。已入库课程的复习、搜索和处理不受影响。

| 接口 | 用途 |
| --- | --- |
| `GET /api/videos/imports` | 列出当前视频库未确认的普通导入。带 `secondary_for` 时列出对应主视频未确认的副视角导入 |
| `GET /api/videos/imports/{id}` | 查询运行、取消、清理或最终结果 |
| `POST /api/videos/imports/{id}/cancel` | 请求停止；提交段先安全收尾，最终结果通过查询核实 |
| `POST /api/videos/imports/{id}/cleanup` | 重试该操作拥有的未登记产物清理 |
| `POST /api/videos/imports/{id}/acknowledge` | 确认已接收终结结果；未完成或清理失败时拒绝确认 |

状态包含 `ready`、`running`、`cancelling`、`succeeded`、`failed`、
`cancelled` 和 `cleanup_failed`。返回的 `result` 可能包含已入库结果；
清理失败同时返回失败文件与 `remaining_bytes`，不能仅凭请求报错或断开判定未入库。
副视角只有绑定成功后才生成成功回执。绑定失败时，已登记的视频可以留待下次导入复用。
操作仅保存在当前后台进程内；不提供后台强杀、断电或重启后的持久恢复保证。
兼容未传操作 ID 的既有调用者，但这些调用者不具备上述控制闭环。

# Storage relocation

`POST /api/settings/directories/preview` accepts the directory settings and
returns a read-only inventory, disk capacity and `plan_id`. Submit those settings
and the plan ID to `POST /api/settings/directories/migrate` to start a background
`storage_migration` job. `GET /api/jobs/{id}` reports copy/verification progress;
`GET /api/settings/directories` includes the latest `migration_job`.

Use `media_storage_root` to relocate videos and audio together. The server derives
and creates its `videos` and `audio` subdirectories. Bound children cannot be
overridden independently. Old separate paths remain in use until an explicit
migration; GET also returns `media_storage_root`, `media_storage_bound`, and
`media_storage_default_root` for the single-directory picker.

The compatible directory `PUT` now performs the same verified relocation
synchronously. Database files, external video sources, installed Python
environments and historical logs are excluded. See the [storage module](../classcue/storage/README.md).

Small application data has a separate offline flow. Preview with
`POST /api/settings/application-data/preview` (`destination`, `library_id`),
then explicitly confirm via `POST /api/settings/application-data/migrate`
with the returned `plan_id`. The latter returns `202 {id, status: "restarting"}`
and immediately invokes the verified launcher to stop, copy/verify and restart.
This is not a deferred migration. The UI must warn about the immediate restart
before submitting. Database and encrypted configuration copies go under
`library/` and `config/`; originals remain as backups. The library ID and
navigation scope remain stable. Read `application_data.migration` from
`GET /api/settings/directories` after reconnecting to inspect the result.

## 旧向量检索升级

旧的 /api/semantic 功能已撤下。课程 MCP 关键词／同音检索、字幕原文与回看接口继续使用原路径。GET /api/maintenance/retired-search 查询是否存在旧资源，POST /preview 查看当前课程库的旧派生索引及保留的旧模型／环境路径。POST /clean 只接受检查后的 plan_id、显式确认及 release 操作来移除当前库的已知旧索引。模型、环境和暂存文件不移动也不删除。详见[旧向量检索缓存说明](../docs/retired-vector-search.md)。
