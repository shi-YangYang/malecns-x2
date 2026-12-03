# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

Use one touchscreen to control the AgiBot X2 or explore the [fruit fly connectome](https://male-cns.janelia.org/) on a wall display. Choosing a movement stimulates the fly brain model. The X2 performs the movement only if the action decoded from neural activity matches your choice.

- **Touchscreen · Robot controls:** Hold a direction to move or turn, then release to stop. Choose a gesture such as a wave or a heart, or change the robot’s facial expression. The left pane shows the simulator or the robot’s camera.
- **Touchscreen · Brain atlas:** Drag to rotate the brain, open a region and follow connections between neurons. You can also ask Pip the fruit fly, “Why did the left side light up just now?”

## Quick start

To open both screens on a Mac or Linux computer, follow the two steps below. No robot or cloud API key is needed. Already initialized? Skip to [Start the two screens](#start-the-two-screens). For a first-time installation on a venue PC with a physical X2, follow the [venue setup guide (Chinese)](docs/展厅部署.md) first.

### Initialize the connectome

You need Python 3.10+ with venv and pip, curl, and about **38 GB** of free disk space. If you already have the repository, skip the first two lines:

```sh
git clone https://github.com/shi-YangYang/malecns-x2.git
cd malecns-x2
./init.sh
```

`./init.sh` creates the development environment and builds the brain model’s reference graph at `data/malecns_v2/full_reference.npz`. Run it once, or rerun it to resume an interrupted download. It does not install Pip’s voice model.

### Start the two screens

From the project root, choose one command below. **No `npm install` is needed.** Open both links on the computer running the service, with the desktop in extended mode: open Home on the touchscreen and Wall on the non-touch display. Switch between Robot controls and Explore brain on the touchscreen; the wall stays on the atlas and continues to show neural activity.

| Mode | Start command | Touchscreen home | Wall display |
|---|---|---|---|
| Local development (no physical robot) | `npm run dev` | [Home · 8766](http://127.0.0.1:8766/display) | [Wall · 8766](http://127.0.0.1:8766/wall) |
| Venue · Wi-Fi to X2 | `npm run prod` | [Home · 8765](http://127.0.0.1:8765/display) | [Wall · 8765](http://127.0.0.1:8765/wall) |
| Venue · dedicated Ethernet to X2 | `npm run prod:wired` | [Home · 8765](http://127.0.0.1:8765/display) | [Wall · 8765](http://127.0.0.1:8765/wall) |

A Mac can run both pages. To see the X2 move in the official MuJoCo simulator, use an x86-64 Ubuntu host with the vendor’s simulation runtime, motion controller and ROS 2 Humble. At the venue, use the original handset to stand the X2 upright before opening the controls. Without npm, use `./run dev`, `./run prod` or `./run prod:wired`, respectively.

### Start with speech (optional)

The six clips for wake-up, head touch and the four expressions ship with the repository. To have Pip read **new chat replies** in the selected cartoon-boy voice (B), run this once:

```sh
npm run voice:setup
```

Setup downloads the pinned voice pack (**91.52 MB** ZIP) from the [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1), verifies its SHA-256 and installs it in `data/voice/pip-toon-b-v1/`. Running setup again verifies and reuses the installed model. Cloning, pulling and starting the exhibit do not download the voice pack.

On the development machine, use the following command **instead of** `npm run dev` when you want spoken replies. It enables playback without opening the microphone:

```sh
X2_VOICE_PREVIEW=1 npm run dev
```

To ask questions by voice, see the [voice chat setup guide (Chinese)](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话). The wake phrase is **“你好点点”** (“Hello, Pip”). The X2 microphone and speaker still need an on-site test.

## Talk to Pip

Type “Open DNd01” on the touchscreen’s brain page to try a command without a cloud model. For open-ended questions, run `cp -n .env.example .env`, enter the full Chat Completions endpoint, model name and API key using the [configuration template](.env.example), then start the service. When Pip suggests moving the physical robot, the player has 60 seconds to confirm on the control screen before the request expires.
