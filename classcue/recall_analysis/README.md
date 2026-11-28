# 召回与考点分析

视频处理收到字幕后，从这里准备召回规则、分析快照、引文验证和结果发布。 [入口](../video_processing/pipeline.py)

| 文件 | 职责 |
| --- | --- |
| [schemes.py](schemes.py) | 召回方案和版本。 |
| [exam_point_judge.py](exam_point_judge.py) | 正式考点与视频题模式。 |
| [early_extraction.py](early_extraction.py) | 利用稳定字幕提前分析。 |
| [events.py](events.py) | 分析进度和实时结果。 |
| [citation_matching.py](citation_matching.py) | 回查实际字幕引文。 |
| [llm_experiments.py](llm_experiments.py) | 快照、分块请求及证据核验。 |
| [implementation_id.py](implementation_id.py) | 保留目录迁移前已确认的快照及缓存身份。 |

### 业务用例

在已有字幕上启用多个召回方案。系统分别保存结果，并按相同字幕、方案和配置复用成功的分析。 [回归测试](../../tests/test_recall_analysis.py)
