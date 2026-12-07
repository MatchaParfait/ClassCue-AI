# FireRed

[runtime.py](runtime.py) 管理独立环境。[worker.py](worker.py) 向[可恢复的 GPU 进程](../../../scripts/firered_worker.py)和[直接转写进程](../../../scripts/firered_direct_worker.py)发请求。[transcriber.py](transcriber.py) 调用原生 VAD 和 AED，校验字词时间戳。[resilience.py](resilience.py) 管理资源选档与进度恢复。[vad.py](vad.py) 实现 Qwen 也会调用的离线 FireRedVAD。

同一个转写任务中的连续 GPU 视频复用 VAD 和 AED。切换到 CUDA PPT、结束或取消任务时释放进程。尝试失败后释放进程，后续重试仍按已有资源规则选档，并读取当前视频的检查点。每次尝试的记录包含实际加载用时和是否复用模型。

长视频转写遇到资源暂停后，可沿用已校验的语音段结果。[转写恢复测试](../../../tests/test_firered_resilience.py) · [时间戳测试](../../../tests/test_firered_transcriber.py)
