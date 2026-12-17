# MaleCNS × AgiBot X2 _(malecns-x2)_

<img src="assets/head-screen/expression-poses.png" alt="Four of Pip’s compound-eye expressions: curious, winking, starry and heart-shaped" width="600">

[![Python 3.10+](assets/readme/python.svg)](pyproject.toml)

A fruit fly model for the AgiBot X2 robot.

English · [简体中文](README.zh-CN.md)

Hold **Turn left** on the touchscreen to see which neurons light up on the wall display. X2 turns only if the direction decoded from the fly brain matches the button. You can also rotate the atlas or ask Pip, “Why did the left side light up?”

## Install

On macOS or Linux, you need Python 3.10+ with venv and pip, curl, and about 38 GB of free space. Clone the repository and run this once from its root:

```sh
./init.sh
```

## Usage

Start locally without a robot or a cloud API key:

```sh
npm run dev
```

Open the pages printed in the terminal: the interactive home on the touchscreen and the read-only atlas on the wall display. Without npm, use `./run dev`.

- **Connect X2:** Follow the [venue setup guide](docs/展厅部署.md) to pair the robot, then run `npm run prod`. The legacy wired mode, `npm run prod:wired`, does not send movement commands.
- **Control the robot:** Hold a direction to move and release to stop. Choose a gesture such as a wave or a heart, or one of 28 facial expressions. The default manual mode lets you walk, perform gestures, play dances and change expressions before calibration. Before selecting bounded walking or autonomous mode, stand the robot at the center facing forward and confirm **Set arena center** in **Operator settings**.
- **Chat with Pip:** Type “Open DNd01” to explore offline. For open-ended questions, run `cp -n .env.example .env` and fill in the model and credentials from the [configuration template](.env.example) before starting. Requests to walk or turn need control-panel confirmation and expire after 60 seconds. In autonomous mode, Pip answers questions but declines movement requests.
- **Use voice:** After [voice setup](docs/语音对话.md), tap **Talk to Pip** and wait for the greeting before speaking. X2 uses its factory voice. For spoken replies on a development machine, run `npm run voice:setup` to download the voice pack from the GitHub release, then `X2_VOICE_PREVIEW=1 npm run dev`.
- **Factory dances:** In manual mode with open walking, select **Movements → Dances**. Wait for the robot to stand still. If calibrated, return to the center facing forward. Clear the performance area and have staff supervise with the original controller. Select a dance, check that there are no obstacles within 3 m of the robot, then tap **Start dance**. No PIN is needed. Only [routines reported by the robot](docs/X2-SDK能力清单.md) are available. Chat and autonomous mode cannot trigger them.

## Contributing

Use [Issues](https://github.com/shi-YangYang/malecns-x2/issues) for questions or suggestions. Pull requests are welcome. Describe the change and how you checked it, distinguishing simulation from hardware results. See the [project layout](constitution/tech-stack.md) for directory conventions.

## License

- Original project code: [MIT](LICENSE) © 2026 malecns-x2 contributors.
- Connectome data: [CC BY 4.0](assets/malecns-v1/upstream-manifest.json).
