# PPT 提取与导出

这个目录负责从视频中提取 PPT 截图、保存截图和对应的时间范围，以及把已有截图导出成 PDF。

| 文件 | 负责什么 |
| --- | --- |
| [extraction.py](extraction.py) | 网页和课程 MCP 共用的提取流程。确定设备和截图目录，判断能否复用旧结果，保存新截图及其记录，再尝试为已有题目配图。 |
| [extractor.py](extractor.py) | 读取视频并按时间采样，使用判页规则整理截图的时间轴，把选中的画面编码成 JPEG。 |
| [rules.py](rules.py) | 判断画面是否稳定、两张截图是否属于同一页，以及哪些画面适合成为精选截图。包含 CPU 的画面差异计算和 CUDA 共用的判定逻辑。 |
| [runtime.py](runtime.py) | 管理 PPT 的 CPU 和 GPU 运行方式，包括 GPU 环境检查、子进程启动与复用，以及自动模式下何时回退到 CPU。 |
| [worker.py](worker.py) | GPU 子进程入口。接收提取和取消指令，调用提取器，向主进程回传进度和结果。 |
| [cuda.py](cuda.py) | 用 GPU 加速两帧画面之间的差异计算，把结果交给共用规则判断。 |
| [features.py](features.py) | 暂存精选过程使用的画面特征，限制内存占用，并支持在比较时忽略反复变动的字幕区域。 |
| [models.py](models.py) | 定义裁剪区域、候选截图和提取结果等共享数据。 |
| [read.py](read.py) | 网页和课程 MCP 共用的 PPT 读取逻辑。按时间范围查找已保存的截图，核对截图属于哪个视频，再定位视频库内的图片文件。 |
| [export.py](export.py) | 把已保存的截图逐张写入 PDF，在页脚标注页码、时间范围和代表帧时间。 |
| [\_\_init\_\_.py](__init__.py) | 标识 `classcue.slides` 是一个 Python 包。 |

想读懂一次提取，先看 `extraction.py` 的 `prepare_extraction()`，再看 `runtime.py` 怎样选择设备，最后看 `extractor.py` 怎样调用 `rules.py` 识别页面。
要改翻页或精选效果，从 `rules.py` 入手。要改 PDF 的排版，从 `export.py` 入手。

### 用例与验证

**业务用例。** 用户为同一视频再次提取 PPT。视频、裁剪范围和提取参数都没有变，而且原截图仍在时，复用现有截图和时间范围。

**调用示例。** 已初始化视频库 `store` 后，调用提取入口并读取处理状态。

```python
from classcue.slides.extraction import extract_and_store_slides

result = extract_and_store_slides(store, video_id, slide_root, backend="cpu")
print(result["status"], result["count"])
```

**自动测试。** [缓存失效用例](../../tests/test_slide_extractor.py) 用合成视频检查初次提取、再次命中缓存，以及修改裁剪或忽略区后重新提取。可从仓库根目录运行：

```powershell
python -m pytest tests/test_slide_extractor.py -k cache_identity -q
```
