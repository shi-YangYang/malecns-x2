# MaleCNS × 灵犀 X2 _(malecns-x2)_

<img src="assets/head-screen/expression-poses.png" alt="点点的四款头屏复眼表情：探头、眨眼、星星眼和爱心" width="600">

[![Python 3.10+](assets/readme/python.svg)](pyproject.toml)

基于智元X2机器人开发的果蝇模型

[English](README.md) · 简体中文

在触摸屏上按住「左转」，壁挂屏会显示果蝇脑模型中亮起的神经元。只有模型读出的方向与按键一致，X2 才会转身。你也可以旋转脑图，或问点点：「刚才为什么是左边亮了？」

## 安装

在 macOS 或 Linux 上准备 Python 3.10+（含 venv 和 pip）、curl 和约 38 GB 可用空间。克隆仓库后，在根目录运行一次：

```sh
./init.sh
```

## 使用

本地开发无需机器人或云端密钥：

```sh
npm run dev
```

按终端提示在触摸屏打开互动首页，在壁挂屏打开只读脑图。没有 npm 时可用 `./run dev`。

- **连接真机**：按[展厅部署指南](docs/展厅部署.md)完成配对，再运行 `npm run prod`。旧版有线模式 `npm run prod:wired` 不发送移动指令。
- **控制机器人**：长按方向键移动，松手收步；也可选择挥手、比心或 28 款头屏表情。每次开机后，工作人员须让机器人在场地中心站稳、面朝正前方，在控制页齿轮设置中确认「标定场地中心」，两种行走模式才能使用。不限区行走只适用于已解锁的人工方向键；点点自主活动时仍受区域限制。
- **和点点聊天**：输入「打开 DNd01」可离线探索。开放式问答需先运行 `cp -n .env.example .env`，按[配置模板](.env.example)填写模型和凭据后启动。让点点行走或转向须在控制页确认，60 秒后失效；自主模式下只接受提问，不接受动作指令。
- **语音**：配置[语音对话](docs/语音对话.md)后，点「语音提问」，等点点应声再开口。X2 使用原厂音色。开发机试听新回复可用 `npm run voice:setup` 从 GitHub Release 下载音色包，再运行 `X2_VOICE_PREVIEW=1 npm run dev`。
- **舞蹈**：先[查看 X2 已安装的作品](docs/X2-SDK能力清单.md)，缺少的通过智元灵创下发到机器人。控制页和点点暂不支持点播。

## 贡献

问题和建议请发到 [Issues](https://github.com/shi-YangYang/malecns-x2/issues)。欢迎提交 PR；请说明改了什么、如何验证，并注明结果来自仿真还是真机。目录约定见[项目结构](constitution/tech-stack.md)。

## 许可证

- 本项目原创代码：[MIT](LICENSE)，© 2026 malecns-x2 贡献者。
- 连接组数据：[CC BY 4.0](assets/malecns-v1/upstream-manifest.json)。
