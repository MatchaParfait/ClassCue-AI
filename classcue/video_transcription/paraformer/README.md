# Paraformer

[runtime.py](runtime.py) 准备 CPU 和 CUDA 环境并检查实际 CUDA 运算。[worker.py](worker.py) 向[独立子进程](../../../scripts/paraformer_worker.py)发请求。[routing.py](routing.py) 按显存容量选档，[transcriber.py](transcriber.py) 运行 BiCIF 识别并恢复字幕顺序。

切换设备后，下一次转写使用匹配的解释器。显存不足时按原有批次降档规则重试。[设备与批次测试](../../../tests/test_paraformer_transcriber.py) · [资源恢复测试](../../../tests/test_paraformer_recovery.py)
