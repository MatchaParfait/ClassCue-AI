# 字幕空间

字幕空间是单视频处理页的可选 3D 展示。它用实时字幕和考点进度呈现转写、分析和处理完成的过程。可在「设置 → 视觉效果」中开启，默认关闭。语音转写和考点分析使用同一个开关和所选动画主题。

| 文件 | 职责 |
| --- | --- |
| [`runtime.js`](runtime.js) | 将处理进度传给场景，并管理渲染循环和释放资源。 |
| [`scenes/`](scenes) | 字幕、文字粒子和重力等场景，以及它们共用的布局、动画和演示数据。 |
| [`taskState.ts`](taskState.ts)、[`preferences.ts`](preferences.ts) | 整理任务状态，保存和读取字幕空间的展示偏好。 |

[单视频处理页](../components/ProcessPage.tsx)通过[处理展示组件](../components/ProcessingExperience.tsx)显示当前任务的字幕空间。[字幕空间演示](../components/CyberspaceDemo.tsx)用合成数据加载同一个渲染入口。

转写期间实时字幕的接续由[前端单元测试](stage-handoff.test.js)和[浏览器回归](../../../tests/frontend_cyberspace.cjs)覆盖。
