# FireRed

[runtime.py](runtime.py) 管理独立环境。[worker.py](worker.py) 向[直接转写子进程](../../../scripts/firered_direct_worker.py)发请求。[transcriber.py](transcriber.py) 调用原生 VAD 和 AED，校验字词时间戳。[resilience.py](resilience.py) 管理资源选档与进度恢复。[vad.py](vad.py) 实现 Qwen 也会调用的离线 FireRedVAD。

长视频转写遇到资源暂停后，可沿用已校验的语音段结果。[转写恢复测试](../../../tests/test_firered_resilience.py) · [时间戳测试](../../../tests/test_firered_transcriber.py)
