# Whisper

[transcriber.py](transcriber.py) 选择 CTranslate2 设备、加载本地权重并转换原生字词时间戳。[上层转写入口](../transcriber.py)负责查找权重和会话内复用。

批量为课程补字幕时，同一会话复用模型并在结束后释放。[会话与复用测试](../../../tests/test_asr_lifecycle.py)
