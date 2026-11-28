# AI 连接

桌面设置和批处理命令行从这里保存或解析连接。视频分析根据已选连接构建模型请求。 [入口](../../api/main.py)

| 文件 | 职责 |
| --- | --- |
| [provider.py](provider.py) | 配置与密钥选择。 |
| [credentials.py](credentials.py) | Windows DPAPI 凭据读写。 |
| [openai_judge.py](openai_judge.py) | 请求、重试和输出校验。 |
| [deepseek.py](deepseek.py) | DeepSeek 默认适配。 |
| [failure.py](failure.py) | 共用错误分类。 |

### 业务用例

处理一个视频时遇到服务端暂不支持 JSON 模式，兼容请求按原有规则降级。认证错误仍按认证失败报告。 [回归测试](../../tests/test_openai_judge.py)
