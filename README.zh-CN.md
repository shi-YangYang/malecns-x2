# MaleCNS × 灵犀 X2

[English](README.md) · 简体中文

在一块屏上控制灵犀 X2，在另一块屏上探索[果蝇的神经连接图](https://male-cns.janelia.org/)。当你选择动作时，程序会刺激果蝇脑模型；只有从神经活动中读出的动作与你的选择一致，X2 才会执行。

- **控制屏**：按住方向键移动或转身，松手收步；点选挥手、比心或头屏表情。左侧显示仿真画面或真机相机画面。
- **大脑展示屏**：拖动旋转脑图，点进脑区，沿连接探索神经元。也可以问果蝇点点：「刚才为什么是左边亮了？」

## 初始化连接组

首次使用，在 Linux 或 macOS 上准备 Python 3.10+（含 venv 和 pip）、curl 和约 **38 GB** 可用空间。在项目根目录运行：

```bash
./init.sh
```

下载中断后，重跑同一条命令即可续传。只研究脑模型的话，到这一步就够了：生成的参考图是 `data/malecns_v2/full_reference.npz`。

## 启动双屏

在运行服务的电脑上打开下面两个页面，每块屏幕放一个。无需 `npm install`。

| 使用场景 | 启动命令 | 控制屏 | 大脑展示屏 |
|---|---|---|---|
| 开发 · MuJoCo 仿真 | `npm run dev` | [打开控制屏](http://127.0.0.1:8766/control) | [打开脑图](http://127.0.0.1:8766/display) |
| 展厅 · Wi-Fi 连接 X2 | `npm run prod` | [打开控制屏](http://127.0.0.1:8765/control) | [打开脑图](http://127.0.0.1:8765/display) |

**开发**：Mac 可以打开双屏。要看到 X2 在官方 MuJoCo 里运动，需要在配有原厂仿真运行包、运控和 ROS 2 Humble 的 Ubuntu x86-64 主机上启动。

**展厅**：首次使用按[展厅部署指南](docs/展厅部署.md)配置 Ubuntu 小主机和机载接收器。开场先用原厂手柄让 X2 站稳，再打开控制屏。使用专用网线时改用 `npm run prod:wired`，页面地址不变。没有 Node.js 也可以用 `./run dev`、`./run prod` 或 `./run prod:wired`。

## 和点点聊天

不配云端也能输入「打开 DNd01」这样的指令。想让点点回答自由提问，先运行 `cp -n .env.example .env`，再按[配置模板](.env.example)填写完整的 Chat Completions 地址、模型名和所需的 API Key，然后启动服务。点点提议的真机肢体动作需要在控制屏确认，60 秒内未确认就会取消。

**点点语音（可选）**：唤醒、摸头和表情的六段台词随仓库提供。要让点点用 B 版「动画小男孩」的声音朗读新回复，在项目根目录运行：

```sh
npm run voice:setup
X2_VOICE_PREVIEW=1 npm run dev
```

首次安装会从 [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1) 下载模型，校验后放到本机；普通 clone 和启展都不会下载。上面的命令只启用播音，不打开麦克风。

想用声音聊？按[语音配置指南](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话)准备好模型，就能在电脑上说「你好点点」，听它用清亮的小男孩声音回答。这套语音对话已在本机离线跑通，X2 的麦克风和扬声器还待现场联调。
