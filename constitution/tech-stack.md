# 技术栈与目录

展台是一个本机服务，向两个浏览器页面提供 HTTP 和 SSE。网页使用原生 [ES 模块](https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide/Modules) 和随包的 Pico CSS，不需要 Node 构建、CDN 或第二个前端服务器。Python 后端和共用库使用 [src 布局](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)，由根 [pyproject.toml](../pyproject.toml) 一起打包，前端资源也随 wheel 和展厅镜像交付。

| 位置 | 改什么来这里 |
|---|---|
| [frontend/pages/](../frontend/pages/) | 控制屏和大脑展示屏的 HTML。 |
| [frontend/src/components/](../frontend/src/components/) | `control/` 是方向键、动作选择、确认弹窗和相机；`display/` 是对话与实时消息；`atlas/` 是脑图渲染和探索；`shared/` 是两屏共用组件。 |
| [frontend/src/](../frontend/src/) | `app.js` 负责装配页面。`components/` 渲染界面并绑定交互；[hooks/](../frontend/src/hooks/) 管理重连、轮询、上下文等有生命周期的逻辑，不要求 React；[api/](../frontend/src/api/) 封装 HTTP、事件流和视图令牌，不操作 DOM。`styles/` 放页面样式。新增浏览器模块须登记到 [manifest.json](../frontend/manifest.json)。 |
| [frontend/public/](../frontend/public/) | 头屏表情视频、预览图，以及第三方 Pico 样式。 |
| [backend/src/malecns_backend/](../backend/src/malecns_backend/) | `application.py` 装配运行模式和展台会话；`api/server.py` 统一校验请求；[api/routes/](../backend/src/malecns_backend/api/routes/) 按控制、媒体、向导和状态/事件流分派。 |
| [src/malecns_lab/brain/](../src/malecns_lab/brain/) | 模型、稀疏参考图与生成身份。保留原始源码和 `malecns_lab` 导入名。 |
| [src/malecns_lab/exhibit/](../src/malecns_lab/exhibit/) | 神经读出、会话与 Agent 逻辑、方向租约和执行协议。仿真与 PC2 可以不运行网页服务；`atlas_data/` 是浏览器和向导共用的同一份图谱。 |
| [scripts/](../scripts/)、[deploy/](../deploy/) | 命令行、资源生成、仿真和部署入口；[scripts/voice/](../scripts/voice/) 存放语音识别、合成和回放工具，[scripts/headscreen/](../scripts/headscreen/) 存放头屏素材绘制和台词打包工具；[run](../run) 是日常启动捷径。 |
| [assets/](../assets/)、[vendor/](../vendor/)、[licenses/](../licenses/) | 版本锁定的来源清单、[预制台词](../assets/voice/clips/)、原厂 SDK 快照和各自的许可。原始数据、派生参考图及运行记录仍在未入库的 `data/`、`runs/`。 |
| [tests/](../tests/)、[specs/](../specs/) | 接口、领域行为与部署回归；已确定的产品和架构契约。 |

从仓库根目录用 `npm run dev`（或 `./run dev`）启动开发双屏，生产用 `npm run prod`（或 `./run prod`）。首次构建完整连接组仍用 [./init.sh](../init.sh)。官方 MuJoCo 运行包针对 Ubuntu x86-64；不为移动页面或目录而重新下载模型或运行真机。
