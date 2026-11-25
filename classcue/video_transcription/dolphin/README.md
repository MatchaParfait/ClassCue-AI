# Dolphin

[runtime.py](runtime.py) 准备独立环境和官方源码。[worker.py](worker.py) 向[独立子进程](../../../scripts/dolphin_worker.py)发请求。[checkpoint.py](checkpoint.py) 校验权重，[decode.py](decode.py) 管理批量解码和重打分，[transcriber.py](transcriber.py) 运行批次并生成原生 CTC 字词字幕。

用户选择 CPU 后，常驻进程在导入推理依赖前屏蔽 CUDA。转写过程中可发布预览，最终输出沿用原视频时间轴。[设备切换测试](../../../tests/test_dolphin_integration.py) · [预览与时间戳测试](../../../tests/test_dolphin_transcriber.py)
