# MaleCNS × 灵犀 X2

[English](README.md) · 简体中文

用果蝇连接组控制灵犀 X2：访客选择动作，程序给 MaleCNS 模型施加刺激，再从神经活动中读出动作。只有读出与请求一致，程序才把动作交给仿真器或机器人。

- **控制屏**：按住方向键移动，松手收步。开发时看 MuJoCo 里的 X2；连接实机后看前置相机，也可以点选头屏表情。
- **大脑展示屏**：旋转脑图、点选神经元和连接，也可以在「思考过程」问果蝇刚才发生了什么，让点点打开指定神经元、播放表情或试一个动作。仿真可以直接试；真机动作必须在控制屏确认。

## 启动双屏

环境准备好后，在项目根目录运行一条命令，再在这台电脑上打开两块屏：

| 模式 | 启动命令 | 控制屏 | 大脑展示屏 |
|---|---|---|---|
| 开发 · 仿真 | `npm run dev` | [打开控制屏](http://127.0.0.1:8766/control) | [打开展示屏](http://127.0.0.1:8766/display) |
| 生产 · Wi-Fi 连接 PC2 | `npm run prod` | [打开控制屏](http://127.0.0.1:8765/control) | [打开展示屏](http://127.0.0.1:8765/display) |

无需 `npm install`。没装 Node.js 的电脑直接运行 `./run dev` 或 `./run prod`，效果相同。

**配置小果蝇「点点」（Pip）的问答**：在展台主机的仓库或离线包根目录执行一次：

```bash
cp -n .env.example .env
chmod 600 .env
```

在 `.env` 中填写 `X2_AGENT_CHAT_URL`（完整的 HTTPS Chat Completions 地址）、`X2_AGENT_MODEL` 和服务商需要的 `X2_AGENT_API_KEY`。开发、有线服务和无线 Docker 部署共用这份文件；只提交[空模板](.env.example)。点点使用 LangGraph；云模型需要支持 Chat Completions 的 function calling（自动选工具）。留空仍可用明确指令离线探索，例如「打开 DNd01」或「播放星星眼」。已有开发环境更新后运行 `.venv/bin/python -m pip install -e .` 安装新依赖。[点点的人设](src/malecns_lab/exhibit/prompts/guide.zh-CN.txt)只维护一份中文原文。

语音对话的唤醒词是**「你好点点」**。模型准备、录音回放和展台接线见[点点的语音对话](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话)。

点点的云端问答使用低思考强度（`reasoning_effort=low`），正文实时显示，没有应用自设的输出 token 上限。服务商需支持流式 Chat Completions、low 和工具调用；访客不会看到模型内部推理。

在源码仓库运行 `npm run eval:agent -- --rounds 2` 重放离线用例；加 `--live --out runs/pip-eval.json` 会调用同一份配置的真实模型，逐题保存公开答复、评分及首段耗时。两种评测都用固定的脑活动样本，不连接机器人。

真机动作会在控制屏弹出动作名称和 **60 秒倒计时**。肢体动作点「执行」，方向键按住执行、松开收步；取消、到期或手柄接管都不会补执行。头屏表情不带动机身，不需要运动确认。

### 开发：官方 MuJoCo

在 Ubuntu x86-64 上先配置官方 X2 运控、MuJoCo 运行包和 ROS 2 Humble（仓库未附带仿真运行环境）。首次使用先[初始化连接组](#初始化连接组)。Mac 可以运行双屏网页；要看到机器人在官方仿真里运动，请在配好仿真的 Ubuntu 主机上运行开发模式。

启动时只连一次仿真；网页不会反复重连，也不需要真机。可体验前进、倒退、左转、右转，以及 SDK 文档中的 [29 种预设动作组合](specs/spec-001-arcade-exhibit/spec.md#能选哪些动作)。

### 展厅：连接 X2

一台 Ubuntu x86-64 小主机接两块独立触摸屏。展台在 CPU 上计算神经活动，核显负责双屏显示；不需要为展出单独购买显卡。有现成的参考图 `full_reference.npz` 就直接复制，不必在展台重新下载原始数据。

| 展台如何连接机器人 | 首次准备 | 启动命令（二选一） |
|---|---|---|
| Wi-Fi → 机载 PC2 | 小主机安装 Docker Engine 和 Compose；先配对并配置好 PC2 接收器，由它调用机内 SDK。 | `npm run prod` |
| 专用网线 → X2 | 小主机安装 ROS 2 Humble 和匹配机载 `v0.0.0-g14fe2e8` 的 x86-64 AimDK，完成有线配置。 | `npm run prod:wired`（或 `./run prod:wired`） |

Chrome 或 Chromium 装在 **Ubuntu 宿主机**上。部署脚本只启动服务；目前要手动在两块屏上打开页面，未包含开机自动进入双屏的 Kiosk 配置。

每次开场先用原厂手柄让 X2 站稳，再打开控制屏。控制屏会自动连接，失败后分别等 5、10、20 秒，此后每 30 秒再试。两个模式的控制页布局与操作相同：四个方向键、29 种肢体动作和头屏表情。松开方向键即回中，可直接改按另一方向；没有新的按压就收步停稳。重连不重播；X2 已开始的预设动作可能在断网后继续播完。无线接收器、相机和手柄接管须在现场确认后再对访客开放。

[设备、接线与开场](docs/展厅部署.md) · [离线打包和一键部署](docs/展厅部署.md#一键部署) · [SDK 能力与仿真对照](docs/X2-SDK能力清单.md)

## 项目目录

[frontend/](frontend/) 放双屏页面、交互组件和浏览器 API 客户端；[backend/](backend/src/malecns_backend/) 放 HTTP 接口和事件流服务；[src/malecns_lab/](src/malecns_lab/) 是共用的脑模型、动作读出和执行库。详细位置见[技术栈与目录](constitution/tech-stack.md)。

从旧版升级且已有开发虚拟环境时，运行一次 `.venv/bin/python -m pip install --no-deps -e .` 更新本地包路径，不必重新下载连接组。

## 初始化连接组

在 Linux 或 macOS 上准备 Python 3.10+（含 venv 和 pip）、curl 和约 **38 GB 可用空间**。Ubuntu 22.04 缺少工具时可运行 `sudo apt install python3-venv curl`。从仓库根目录执行：

```bash
./init.sh
```

脚本创建 `.venv`，下载 [MaleCNS v1.0 官方发布](https://male-cns.janelia.org/download/)的 11 张 flat-connectome 表（31.32 GB），按文件长度和 MD5 校验后构建参考图。中断后重跑同一命令即可续传。要换磁盘，用 `./init.sh --data-dir /path/to/malecns-data`；要指定 Python，用 `PYTHON=python3.11 ./init.sh`。初始化不需要 GPU、ROS 或机器人。

| 默认位置 | 内容 |
|---|---|
| `data/malecns_v1/` | 11 张原始 Feather 表，包含完整的 segment 连接权重、突触位置和配对。 |
| `data/malecns_v2/full_reference.npz` | 166,700 个神经元、25,582,938 条有向连接、124,177,617 个突触。保留自环与孤立神经元，不另加弱边阈值。 |
| `data/malecns_v2/build_report.json` | 重建结果的规模、内容哈希和来源，可用来与 MaleCNS Lab 参考图核对。 |

“完整”指 v1.0 minconf-0.5 的发布范围，不包含另行发布的电镜体积、分割图或骨架。原始表、生成的图和虚拟环境均不入库。

## 使用模型

只研究脑模型时，无需启动双屏。初始化完成后，可以在 CPU 上加载有符号稀疏连接图，创建积分发放（LIF）网络：

```bash
.venv/bin/python - <<'PY'
from malecns_lab.brain.reference import load_reference
from malecns_lab.brain.lif import LIFNetwork

graph = load_reference("data/malecns_v2/full_reference.npz")
brain = LIFNetwork(graph.weights)
print(graph.n, graph.n_connections, graph.n_synapses)
PY
```

训练是可选的。用 `.venv/bin/python -m pip install -e '.[model]'` 安装 PyTorch 依赖，再调用 `malecns_lab.brain.trainable` 中的 `TrainableLIF.from_reference(path, input_body_ids=[])`。仓库不含旧项目训练好的 X2 行为读出权重；原 Apple MPS 训练实现未移植到 CUDA。

## 来源与许可

- 模型核心移自 MaleCNS Lab 提交 `aac53d8`，其中两份图构建源码取自生成原参考图的历史提交 `69f0711`，保留原始文件哈希。上游代码来自 [SpikeCalls/FlyDrones](https://github.com/SpikeCalls/FlyDrones)，保留[原 MIT 许可证](licenses/MaleCNS-Lab-MIT.txt)。LIF 方程参考 [Shiu 等人的模型](https://www.nature.com/articles/s41586-024-07763-9)。
- [MaleCNS v1.0](https://male-cns.janelia.org/) 由 HHMI Janelia FlyEM、University of Cambridge、MRC Laboratory of Molecular Biology、Google Research 等团队提供，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。仓库附有固定版本的[下载清单](assets/malecns-v1/upstream-manifest.json)、身份核对资料，以及从 v1.0 空间坐标和参考连接派生的[展示用采样脑图](src/malecns_lab/exhibit/atlas_data/atlas.json)。参考图是派生数据：节点按 superclass 身份选取，连接符号按突触前细胞递质赋值。
- 上述 MIT 与数据许可不覆盖[智元 X2 AimDK](vendor/aimdk-aarch64-a424add7-artifacts/README.md)。SDK 内的版权及第三方许可证保持原样。
