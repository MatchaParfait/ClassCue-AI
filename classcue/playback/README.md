# 播放与复习记录

播放器和视频库读取播放链接、封面和复习记录。课程工具使用同一套播放位置和链接。 [入口](../../api/study_bookmarks.py)

| 文件 | 职责 |
| --- | --- |
| [links.py](links.py) | 视频库中的播放链接与时间定位。 |
| [bookmarks.py](bookmarks.py) | 观看进度和书签。 |
| [thumbnail.py](thumbnail.py) | 封面和指定时间点的缓存。 |
| [denoise.py](denoise.py) | 本机播放降噪和临时音轨。 |

### 业务用例

用户离开后重开同一视频，按原视频时间续看。封面和时间点预览按源文件身份使用派生缓存。 [回归测试](../../tests/test_study_bookmarks.py)
