# Qwen 静音处理

应用转写默认保留非语音音频。仅选择 FireRed VAD 确定切分边界，
不会自动启用静音移除。

直接调用 `transcribe_qwen` 或 `QwenWorker.transcribe` 时，可以显式传入
`audio_profile="mostly-silent"`。只有调用方确认录音大部分没有对话时才使用，
不能仅凭音频嘈杂就启用。显式布尔值 `skip_non_speech` 优先于该配置；
未知配置或非布尔覆盖值在转写前报错。

启用后，检测到的语音保留前后文余量和短暂停顿。VAD 未检出语音时，
保守地保留原音频。处理按采样点建立压缩音频到来源音频的映射，
将字词和字幕时间戳还原到原视频时间轴。跨越拼接点的词元记录映射警告，
不将其当作已验证的精确对齐。

实现位于 `classcue/video_transcription/qwen/silence.py`、`classcue/video_transcription/qwen/transcriber.py`、
`classcue/video_transcription/qwen/resilience.py` 及 Qwen worker。
回归覆盖见 `tests/test_qwen_silence.py` 和 `tests/test_qwen_silence_routing.py`。
独立基准、语料审阅及比较实验不属于公开应用。
