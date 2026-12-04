# MaleCNS × 灵犀 X2

[English](README.md) · 简体中文

在触摸板上控制灵犀 X2，或与壁挂大屏一起探索[果蝇的神经连接图](https://male-cns.janelia.org/)。当你选择动作时，程序会刺激果蝇脑模型；只有从神经活动中读出的动作与你的选择一致，X2 才会执行。

- **触摸板 · 控制机器人**：按住方向键移动或转身，松手收步；点选挥手、比心或头屏表情。左侧显示仿真画面或真机相机画面。
- **触摸板 · 脑图首页**：拖动旋转脑图，点进脑区，沿连接探索神经元。也可以问果蝇点点：「刚才为什么是左边亮了？」

## 快速开始

第一次在 Mac 或 Linux 上打开双屏，按下面两步即可，不需要机器人或云端密钥。已经初始化过？直接跳到[启动双屏](#启动双屏)。在展厅小主机上首次部署真机，请先看[展厅部署指南](docs/展厅部署.md)。

### 初始化连接组

准备 Python 3.10+（含 venv 和 pip）、curl 和约 **38 GB** 可用空间。已有仓库就跳过前两行：

```sh
git clone https://github.com/shi-YangYang/malecns-x2.git
cd malecns-x2
./init.sh
```

`./init.sh` 创建开发环境，并生成脑模型所需的 `data/malecns_v2/full_reference.npz`。只需初始化一次；下载中断时重跑即可续传。它不安装点点的语音模型。

### 启动双屏

在项目根目录选一行运行，**不需要 `npm install`**。然后在运行服务的电脑上打开右侧两个链接，Ubuntu 选「扩展显示」：触摸板打开首页，在「控制机器人」与「探索脑图」之间切换；无触摸大屏固定打开壁挂页。切换到控制页不会切走大屏，脑活动仍会闪烁。

| 场景 | 启动命令 | 触摸板首页 | 壁挂大屏 |
|---|---|---|---|
| 本地开发（不连真机） | `npm run dev` | [打开首页 · 8766](http://127.0.0.1:8766/display) | [打开大屏 · 8766](http://127.0.0.1:8766/wall) |
| 展厅 · Wi-Fi 连接 X2 | `npm run prod` | [打开首页 · 8765](http://127.0.0.1:8765/display) | [打开大屏 · 8765](http://127.0.0.1:8765/wall) |
| 展厅 · 专用网线直连 X2 | `npm run prod:wired` | [打开首页 · 8765](http://127.0.0.1:8765/display) | [打开大屏 · 8765](http://127.0.0.1:8765/wall) |

Mac 可以运行两个页面；要看到 X2 在官方 MuJoCo 中运动，需要配有原厂仿真运行包、运控和 ROS 2 Humble 的 Ubuntu x86-64 主机。展厅真机开场时，先用原厂手柄让 X2 站稳，再打开控制屏。没有 npm 时，三个启动命令分别可换成 `./run dev`、`./run prod`、`./run prod:wired`。

### 启动时让点点朗读（可选）

**展台真机：** X2 用原厂音色朗读。在触摸屏聊天框点「语音提问」，等点点应声即可开口，不用喊名字。未点时展台不订阅机器人麦克风，也不运行唤醒词检测或语音识别。提问由小主机上的 Whisper 转写、点点 Agent 回答；不需要唤醒模型、音色包或 `voice:setup`。按[实机模板](assets/voice/dialogue.venue.example.json)准备 `dialogue.json`，在已配对的 PC2 接收器启用 `voice_enabled`，然后启动：

```sh
VENUE_VOICE_BUNDLE=/绝对路径/语音识别包 npm run prod
```

**开发机试听：** 没有 X2 时，六段固定台词可直接预览。要在本机用 B 版「动画小男孩」朗读新回复，首次运行：

```sh
npm run voice:setup
```

它从 [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1) 下载固定版本的语音包（ZIP **91.52 MB**），校验 SHA-256 后安装到 `data/voice/pip-toon-b-v1/`。再次运行时会校验并复用已有模型；`git clone`、`git pull` 和正常启动都不会下载这份语音包。

以后在开发机上想听点点说话，用下面的命令**代替** `npm run dev`。它启用扬声器，不打开麦克风：

```sh
X2_VOICE_PREVIEW=1 npm run dev
```

一次只收一个问题。说完稍停，收音遮罩会自动关闭。点点思考、回答时都不开麦；等它说完，再点麦克风即可追问。收音中可以取消；安静约 32 秒、离开页面或断线也会关麦。详见[语音对话配置](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话)。

## 和点点聊天

在 Ubuntu 上，用已登录桌面的用户运行 `sh deploy/install-venue-launchers.sh`。从桌面快捷方式进入脑图，轻点聊天输入框即可使用系统屏幕键盘和中文拼音，无需另装键盘。

在触摸板的脑图首页输入「打开 DNd01」，不配云端也能使用。要让点点回答自由提问，先运行 `cp -n .env.example .env`，按[配置模板](.env.example)填写完整的 Chat Completions 地址、模型名和 API Key，再启动服务。无论打字还是点「语音提问」，要求前进、倒退或转向后，都要在控制屏点「执行」。点「取消」或 60 秒内不确认，机器人就不会移动。挥手等肢体动作和头屏表情，语音可直接触发，打字仍需确认。前后走固定约 2 秒，不按米定位；转向以本轮里程计为准。
