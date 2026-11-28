# Windows 桌面

由 [桌面宿主](../../scripts/desktop_app.py) 启动窗口并连接本机后端。[主启动脚本](../../scripts/desktop_launcher.vbs) 负责开始准备，[后端](../../api/main.py) 提供已构建的页面和路径选择接口。

| 文件 | 职责 |
|---|---|
| [runtime.py](runtime.py) | 单实例通信、启动和停止本机服务、关窗和退出时协调任务。 |
| [startup.py](startup.py) | 读取启动插画和过渡页面，首次导航沿用选中的画面。 |
| [video_drop.py](video_drop.py) | 把 WebView2 接收的原生文件拖放交给视频导入界面。 |
| [windows.py](windows.py) | 保存关窗偏好和快捷键，维护托盘与 Windows 快捷方式。 |
| [frontend_host.py](frontend_host.py) | 从后端提供已构建的 React 页面、静态资源和页面路由。 |
| [path_picker.py](path_picker.py) | 启动并回收原生文件和文件夹选择器进程。 |
| [picker_manager.py](picker_manager.py) | 按应用实例追踪选择器，提供查询、取消和过期回收。 |

- 启动桌面进入视频库，窗口先显示启动插画，再加载已就绪的本机页面。[启动测试](../../tests/test_desktop_startup.py)
- 正在转写时关闭窗口，可以选择后台继续。明确退出时由桌面协调停止任务和所属服务。[桌面生命周期测试](../../tests/test_desktop_runtime.py)
- 设置中打开 Windows 文件夹选择器，完成选择后由页面读取结果，应用负责回收对话框进程。[路径选择测试](../../tests/test_picker_lifecycle.py)
