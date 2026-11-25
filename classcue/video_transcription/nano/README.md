# Fun-ASR-Nano

[runtime.py](runtime.py) 保留旧运行环境与权重路径。[worker.py](worker.py) 定义旧进程请求，[transcriber.py](transcriber.py) 保留原有 CTC 时间戳实现。模型目录中的退役规则负责处理旧选择。

读取旧配置时使用当前默认模型，旧缓存仍可供管理。[退役兼容测试](../../../tests/test_nano_integration.py)
