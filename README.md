# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

Control an AgiBot X2 on one screen and explore the [fruit fly connectome](https://male-cns.janelia.org/) on the other. Choosing a movement stimulates the fly brain model. The X2 performs the movement only if the action decoded from neural activity matches your choice.

- **Control screen:** Hold a direction to move or turn, then release to stop. Choose a gesture such as a wave or a heart, or change the robot’s facial expression. The left pane shows the simulator or the robot’s camera.
- **Brain display:** Drag to rotate the brain, open a region and follow connections between neurons. You can also ask Pip the fruit fly, “Why did the left side light up just now?”

## Initialize the connectome

On Linux or macOS, you’ll need Python 3.10+ with venv and pip, curl, and about **38 GB** of free disk space. From the project root, run:

```bash
./init.sh
```

If the download stops, rerun the same command to resume it. If you only want to work with the brain model, you can stop here: the reference graph is at `data/malecns_v2/full_reference.npz`.

## Start the two screens

On the computer running the service, open one page on each screen. No `npm install` is needed.

| Mode | Start command | Control screen | Brain display |
|---|---|---|---|
| Development · MuJoCo | `npm run dev` | [Open controls](http://127.0.0.1:8766/control) | [Open brain atlas](http://127.0.0.1:8766/display) |
| Venue · Wi-Fi to X2 | `npm run prod` | [Open controls](http://127.0.0.1:8765/control) | [Open brain atlas](http://127.0.0.1:8765/display) |

**Development:** A Mac can run both pages. To see the X2 move in the official MuJoCo simulator, start the service on an x86-64 Ubuntu host with the vendor’s simulation runtime, motion controller and ROS 2 Humble.

**Venue:** Follow the [venue setup guide (Chinese)](docs/展厅部署.md) to configure the Ubuntu mini PC and the onboard receiver. Use the original handset to stand the X2 upright before opening the controls. For a dedicated Ethernet connection, use `npm run prod:wired`; the page addresses stay the same. Without Node.js, use `./run dev`, `./run prod` or `./run prod:wired`.

## Talk to Pip

Commands such as “Open DNd01” work without a cloud model. For open-ended questions, run `cp -n .env.example .env`, fill in the full Chat Completions endpoint, model name and required API key using the [configuration template](.env.example), then start the service. If Pip suggests moving the physical robot, confirm on the control screen within 60 seconds or the request expires.

**Optional speech:** The six wake, touch and expression clips ship with the repository. To read new replies in Pip’s cartoon-boy voice, run:

```sh
npm run voice:setup
X2_VOICE_PREVIEW=1 npm run dev
```

Setup installs the verified model from the [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1). Cloning and starting the exhibit do not download it. This preview plays audio without opening the microphone.

To try voice chat on your computer, follow the [voice setup guide (Chinese)](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话). Say **“你好点点”** (“Hello, Pip”) to hear Pip reply in a bright little boy’s voice. Voice chat has been tested offline on the development machine; the X2 microphone and speaker still need an on-site test.
