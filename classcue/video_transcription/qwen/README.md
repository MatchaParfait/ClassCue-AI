# Qwen

[runtime.py](runtime.py) 管理独立环境。[resilience.py](resilience.py) 协调识别、强制对齐和检查点。每次阶段尝试启动一个[独立子进程](../../../scripts/qwen_resilient_worker.py)，只加载当前阶段的权重，由进程退出释放模型。下一阶段读检查点继续。批量转写按同样的方式逐视频执行。[loading.py](loading.py) 管理权重加载配置，[preview.py](preview.py) 发布阶段字幕。

[boundaries.py](boundaries.py) 规划分段，[vad.py](vad.py) 请求 FireRedVAD 检测，[silence.py](silence.py) 压缩静音并将对齐结果还原到原时间轴。

长视频对齐触及音频末尾时，只对可恢复的对齐错误做有界重试。[对齐恢复测试](../../../tests/test_qwen_alignment_recovery.py) · [阶段恢复测试](../../../tests/test_qwen_resilience.py)
