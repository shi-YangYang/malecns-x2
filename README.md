# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

Hold **Turn left** on the touchscreen and watch neurons light up in the [fruit fly brain model](https://male-cns.janelia.org/) on the wall display. The system decodes a movement from that activity. The X2 turns only if the decoded direction matches your choice.

- **Explore the brain:** Rotate the atlas, open a region and follow connections between neurons. The wall display mirrors your view as you explore on the touchscreen.
- **Control the robot:** Hold a direction to move and release to stop. Wave, make a heart or choose from 28 expressions for the robot’s face. Switching to the controls leaves the brain visible on the wall.
- **Talk to Pip:** Pip is the exhibit’s fruit fly. After a movement, ask “Why did the left side light up?” and follow up with “What about the right?”

## Quick start

### Initialize the connectome

On macOS or Linux, you’ll need Python 3.10+ with venv and pip, curl, and about **38 GB** of free space. No robot or cloud API key is required. If you already have the repository, skip the first two lines:

```sh
git clone https://github.com/shi-YangYang/malecns-x2.git
cd malecns-x2
./init.sh
```

This one-time setup downloads the data and builds the reference graph. Rerun it to resume an interrupted download. It does not download a voice model.

### Start the two screens

From the project root, run the following command. No `npm install` is needed.

```sh
npm run dev
```

On the computer running the service, extend the desktop across both screens. Open the [interactive home page](http://127.0.0.1:8766/display) on the touchscreen and the [read-only mirror](http://127.0.0.1:8766/wall) on the wall display. A Mac can run both pages. To see X2 move in the official MuJoCo simulator, use an x86-64 Ubuntu host with the motion controller, simulation runtime and ROS 2 Humble.

**At a venue with a physical X2**, follow the [venue guide](docs/展厅部署.md) to pair the robot and set up the space, then choose a connection:

| Connection | Start command | Touchscreen | Wall display |
|---|---|---|---|
| Wi-Fi via PC2 (supports physical movement) | `npm run prod` | [Interactive home](http://127.0.0.1:8765/display) | [Read-only mirror](http://127.0.0.1:8765/wall) |
| Dedicated Ethernet (legacy path; no movement commands) | `npm run prod:wired` | [Interactive home](http://127.0.0.1:8765/display) | [Read-only mirror](http://127.0.0.1:8765/wall) |

Without npm, use `./run dev`, `./run prod` or `./run prod:wired`, respectively.

## Talk to Pip

Type “Open DNd01” on the touchscreen’s brain page to try a command without a cloud model. For open-ended questions, run `cp -n .env.example .env`, enter the endpoint, model and key as shown in the [configuration template](.env.example), then start the service.

Once [venue speech](docs/语音对话.md) is configured, tap **Talk to Pip**, wait for the greeting, then ask one question. No wake word is needed. The microphone stays off while Pip thinks and answers. Text appears as Pip writes; the complete reply is read aloud once. Refreshing, reconnecting or opening chat history won’t replay it. X2 uses its factory voice and needs no separate voice pack.

**Development audio:** For prerecorded lines only, use `X2_VOICE_PREVIEW=cues npm run dev`. To hear new text replies, run `npm run voice:setup` to download and verify the voice pack from the [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1), then start with `X2_VOICE_PREVIEW=1 npm run dev`. Neither preview opens the microphone.

## Manual and free modes

Manual mode is the default. When you ask Pip to walk or turn, by text or voice, select **Run** on the control screen. Cancel or let 60 seconds pass and X2 stays put. Voice requests for gestures and expressions run directly; typed requests still need confirmation.

With the model configured and positioning ready, enter the four-digit mode PIN (`X2_MODE_PIN`) on the control screen to switch to free mode. Pip chooses when to move, perform, change expression or speak. Visitors can still ask questions but cannot direct its actions. The play area extends 3 m left and right and 2 m forward and back from the startup point. This is not obstacle avoidance: [clear the venue space](docs/展厅部署.md#开机活动区) before starting and have a staff member supervise with the original handset.

## Documentation

- [Venue setup](docs/展厅部署.md) (Chinese): dual-screen wiring, Docker deployment and startup
- [Voice setup](docs/语音对话.md) (Chinese): local audio preview, Whisper configuration and X2 speech
- [Project layout and tech stack](constitution/tech-stack.md) · [X2 SDK capabilities](docs/X2-SDK能力清单.md) (Chinese)
