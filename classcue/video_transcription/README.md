# 视频转写

网页单视频、批处理与 MCP 课程任务共用这套流程。调用方提供已经核对的视频记录、模型选项、进度和停止回调。共享代码负责复用字幕、读取音轨、生成并保存字幕，以及记录耗时。

| 文件 | 负责什么 |
| --- | --- |
| [preparation_progress.py](preparation_progress.py) | 模型准备及共享资源下载的进度、日志与停止检查。 |
| [setup.py](setup.py) | 检查硬件与空间，给出初始化或更换模型的计划。复用现有安装入口，验证模型后按计划应用默认设置。 |
| [execution.py](execution.py) | `ensure_video_transcript()` 复用或保存正式字幕。`retranscribe_video()` 在新结果就绪后替换字幕和旧分析结果。 |
| [media.py](media.py) | 根据视频库配置定位音频缓存。优先读取原视频音轨，解码失败时使用临时 WAV。Qwen 和 FireRed 使用各自的工作缓存。 |
| [models.py](models.py)、[transcriber.py](transcriber.py)、[errors.py](errors.py) | 管理模型选择、权重与准备错误。`asr_session()` 管理会话内资源，`transcribe_audio()` 按模型调用对应适配器。 |
| [audio_decode.py](audio_decode.py)、[subtitle_timing.py](subtitle_timing.py) | 按原视频时间轴解码音轨，将模型给出的字词时间戳校验并组成字幕段。 |
| [resident_worker.py](resident_worker.py)、[worker_protocol.py](worker_protocol.py)、[transcript_events.py](transcript_events.py)、[live_transcript.py](live_transcript.py) | 处理常驻进程的生命周期、模型事件、增量字幕和预览。跨业务的进程树归属由 [owned_process.py](../owned_process.py) 管理。 |
| [cpu.py](cpu.py)、[gpu_status.py](gpu_status.py)、[hardware.py](hardware.py)、[memory.py](memory.py) | 计算 CPU 线程预算，检查 CUDA 与内存，识别硬件资源错误。 |
| [fsmn_vad.py](fsmn_vad.py)、[funasr_checkpoint.py](funasr_checkpoint.py)、[torch_worker.py](torch_worker.py) | 复用离线语音检测、FunASR 权重装载和 PyTorch 进程设置。 |
| [checkpoint_io.py](checkpoint_io.py)、[status_cache.py](status_cache.py)、[model_downloads.py](model_downloads.py) | 读写转写检查点，缓存模型状态，记录模型下载进度和续传信息。 |

[视频处理](../video_processing/pipeline.py)在字幕就绪后准备关键词和 AI 分析。HTTP 和 [MCP 课程任务](../course_mcp/tools.py)的仅转写入口直接调用本模块。首次转写为空时使用同一条错误提示。[视频库](../video_store.py)负责数据库事务。

各模型目录保管自己的加载、推理、设备和恢复策略。独立解释器从 `scripts/` 的 worker 入口调用对应适配器。

| 模型 | 适配器职责 |
| --- | --- |
| [Whisper](whisper/README.md) | 进程内 CTranslate2 推理与原生字词时间戳。 |
| [Qwen](qwen/README.md) | 识别与强制对齐，长音频分段、静音压缩和分阶段重试。 |
| [FireRed](firered/README.md) | 原生 VAD 与 AED，按语音段保存进度并恢复。 |
| [Paraformer](paraformer/README.md) | BiCIF 时间戳，CPU 和 CUDA 独立环境及显存选档。 |
| [Dolphin](dolphin/README.md) | 批量解码、CTC 对齐和增量字幕预览。 |
| [Fun-ASR-Nano](nano/README.md) | 退役模型的旧缓存与运行环境兼容。 |

模型运行和临时 WAV 提取期间都处理停止请求。WAV 回退时仍保留停止和资源暂停状态，并清理临时文件。仅转写和重转在写入前再检查一次。完整处理支持转写与 AI 分析重叠，停止时保留已经完整生成的字幕，后续可复用。

批次重转把原批次标识与已核对的视频和字幕版本交给写入接口，完成记录随字幕替换一起提交。批次从记录恢复的规则见[视频处理任务](../video_processing/README.md)。

调用结果包含字幕和本次是否写入了新字幕。后台用它区分新保存和复用。若新字幕已保存，耗时统计写入失败只记入日志。仅转写任务成功处理所有视频后，即使随后收到停止请求，仍显示已完成。完整处理收到停止请求时，可以保留字幕并停止后续分析。

### 业务用例

**首次准备本地转写。** 连接课程 MCP 后，用户让 Agent 负责选型。可运行时推荐 FireRed GPU 或 Dolphin GPU，没有可用 NVIDIA 时推荐 Dolphin CPU。模型通过加载及设备检查后才保存默认设置。任务中心可以查看和停止，暂停下载后继续时沿用原计划。 [初始化回归](../../tests/test_course_setup.py)

**为课程补字幕。** 用户通过 MCP 请求为一组课程视频补字幕。系统跳过已保存字幕的视频，为缺字幕的视频生成并保存字幕。若某个视频未识别到语音，系统提示检查音轨并继续处理其余视频。[MCP 转写测试](../../tests/test_course_tools.py)

**用另一个模型重新转写。** 用户在处理页为已有字幕的视频选择新模型并开启重新转写。新字幕成功保存后，系统替换旧字幕，并按所选处理方案重新分析。转写失败、提前停止或识别结果为空时，用户仍可使用原字幕和复习结果。[重新转写测试](../../tests/test_asr_pipeline.py)
