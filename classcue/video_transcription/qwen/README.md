# Qwen

[runtime.py](runtime.py) 管理独立环境。[worker.py](worker.py) 向[常驻子进程](../../../scripts/qwen_worker.py)发请求，[transcriber.py](transcriber.py) 装载识别器和强制对齐模型。[resilience.py](resilience.py) 协调分阶段处理和检查点，[loading.py](loading.py) 负责按阶段加载权重，[preview.py](preview.py) 发布阶段字幕。

[boundaries.py](boundaries.py) 规划分段，[vad.py](vad.py) 请求 FireRedVAD 检测，[silence.py](silence.py) 压缩静音并将对齐结果还原到原时间轴。

长视频对齐触及音频末尾时，只对可恢复的对齐错误做有界重试。[对齐恢复测试](../../../tests/test_qwen_alignment_recovery.py) · [阶段恢复测试](../../../tests/test_qwen_resilience.py)
