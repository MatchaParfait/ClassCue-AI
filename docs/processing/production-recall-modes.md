# 三种考点召回策略

每种召回模式对应一种独立提取政策，不使用三次请求投票。
单视频、批处理、React、旧版 Streamlit 和 CLI 共用以下模式；
多选与补充识别的请求行为见[召回多选](recall-processing.md)。

| 模式 | 提示词目录 | 判定政策 |
| --- | --- | --- |
| `high_recall` | `prompts/exam_lab/` | 考试、强调掌握及易错提示 |
| `medium_recall` | `prompts/exam_lab/precision/` | 排除仅针对当前局部解题步骤的指导 |
| `low_recall` | `prompts/exam_lab/low_recall/` | 明确考试、备考或强烈的掌握与记忆要求 |

这些名称表示政策，不是经过测量的召回率或精确率保证。
API、React 处理页和 CLI 默认使用 `medium_recall`；
旧 `strict_exam_intent` 模式和已保存结果仍可读取。

## 调用与执行

`ai_provider.create_judge` 将三种模式交给 `ExamPointJudge`。
正式处理与实验使用同一提取引擎，已有适配器继续服务旧调用方。

- 使用方案 B（`few_shot`），按 600 秒分块，重叠 30 秒。
- 独立字幕块共用连接配置的请求并发上限：默认 1，范围 1–16；
  修复请求也计入上限。运行中使用启动时的配置。
- 尽可能聚合到至少 20 个非空白字符，最长 30 秒、片段间隔最多 2 秒；
  原 ASR 片段之间保留空格。
- 只向模型发送 `{id} text`，后端根据元数据恢复首个片段的时间。
- 不要求模型返回置信度。数据库旧置信度列仅为兼容保留，不表示模型概率。
- Token 上限和请求超时可配置。
- 可选 `reasoning_effort` 保存于 AI 设置，并原样传入提取及修复请求。
  `null` 表示服务默认值；服务不支持时明确报错，不静默删除参数。
- 原有过滤和关键词选项仍生效，可能影响覆盖范围。

单模式请求示例：

```json
{
  "analysis_mode": "medium_recall",
  "filter_formula_noise": false,
  "force_retranscribe": false
}
```

提交至 `POST /api/videos/{video_id}/process` 或已有重试接口。
更换召回模式复用已保存的 ASR。CLI 示例：

```powershell
.\.venv\Scripts\python.exe -m classcue.batch_process --videos "D:\example-videos" --mode low_recall --reasoning-effort high --no-formula-noise-filter
```

## 证据与日志

后端先按允许的空白和口头语规则匹配证据，再把未解决的问题连同校验反馈交回模型。
每个响应最多一次 JSON 修复，每个候选最多两轮证据修复。
原始响应、API 返回的用量、重试和修复、校验错误、冻结提示词与配置、
字幕快照保存在 `video_experiments` 和 `llm_experiment_*` 表中。

正式运行命名为 `production:{mode}`，带有
`authorization.kind = production_processing_request`。
哈希绑定用于完整性检查，不表示每次请求都经过人工审核。
记录通过已有实验与日志接口读取，不自动将历史实验结果发布为正式考点。

`GET /api/videos/{video_id}/analysis-runs` 返回 `experiment_id` 和
`analysis_signature`，用于定位最后成功发布的运行。
复用要求字幕、提示词、模型及配置一致，不能只比较模式名称；
每次实际重跑都产生新日志。

只有完整校验通过的结果才原子发布为正式标记。失败、取消或证据修复耗尽时，
原标记保留；同一时间的不同对象保持独立。可匹配的掌握与排除状态随发布保留，
其他召回模式不受影响。成功重跑替换该模式的当前自动标记，历史输出仍留在日志。

## 验证

适配器测试使用假客户端和临时数据库，覆盖模式选择、ASR 复用、签名失效、
并发控制、有限修复、历史保留、同时间对象、人工复习状态及失败、取消。
这些测试不需要付费 API，不能代替真实模型效果评测。
