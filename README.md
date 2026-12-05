# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

Use one touchscreen to control the AgiBot X2 or explore the [fruit fly connectome](https://male-cns.janelia.org/) on a wall display. Choosing a movement stimulates the fly brain model. The X2 performs the movement only if the action decoded from neural activity matches your choice.

- **Touchscreen · Robot controls:** Hold a direction to move or turn, then release to stop. Choose a gesture such as a wave or a heart, or choose from 28 expressions in four groups. The left pane shows the simulator or the robot’s camera.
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

Before power-on, place X2 on the centre mark, facing along the **4 m axis**. Keep it there until localization is ready. The floor marks extend 2 m forward/back and 3 m left/right. Keep an 8 × 5.5 m area clear around the same centre. The robot slows near the marks, can use a limited buffer and can move back in. Gestures need extra room. The factory handset is independent of this software boundary. Use the PC2 receiver for physical motion; the legacy wired sender has no boot reference and will not send motion. See [venue setup](docs/展厅部署.md#开机活动区).

### Start with speech (optional)

**At the venue:** X2 reads replies in its factory voice. Tap **Talk to Pip** in the touchscreen chat, wait for Pip’s greeting and ask your question. No wake word is needed. Until you tap, the exhibit neither subscribes to X2’s microphone nor runs speech recognition. Whisper transcribes locally; the exhibit’s agent answers. No wake model, voice pack or `voice:setup` is needed. Use the [venue template](assets/voice/dialogue.venue.example.json) for `dialogue.json`, enable `voice_enabled` on the paired PC2 receiver, then run:

```sh
VENUE_VOICE_BUNDLE=/absolute/path/to/asr-bundle npm run prod
```

**Development preview:** Without an X2, you can preview the bundled expression, touch and wake-up clips. To read new replies locally in the cartoon-boy voice (B), run this once:

```sh
npm run voice:setup
```

Setup downloads the pinned voice pack (**91.52 MB** ZIP) from the [GitHub Release](https://github.com/shi-YangYang/malecns-x2/releases/tag/voice-pip-toon-b-v1), verifies its SHA-256 and installs it in `data/voice/pip-toon-b-v1/`. Running setup again verifies and reuses the installed model. Cloning, pulling and starting the exhibit do not download the voice pack.

On the development machine, use the following command **instead of** `npm run dev` when you want spoken replies. It enables playback without opening the microphone:

```sh
X2_VOICE_PREVIEW=1 npm run dev
```

One tap records one question. The microphone overlay closes as soon as you finish speaking. To ask a follow-up, wait for Pip to finish the reply and tap again. You can cancel while listening; silence, leaving the page, or disconnecting also closes the microphone. See the [voice setup guide (Chinese)](docs/语音对话.md).

## Talk to Pip

On Ubuntu, run `sh deploy/install-venue-launchers.sh` as the signed-in desktop user. Open the exhibit from its shortcut and tap the chat field to use the built-in on-screen keyboard and Chinese input method. No separate keyboard is needed.

Type “Open DNd01” on the touchscreen’s brain page to try a command without a cloud model. For open-ended questions, run `cp -n .env.example .env`, enter the full Chat Completions endpoint, model name and API key using the [configuration template](.env.example), then start the service. Whether you type or tap **Talk to Pip**, walking and turning require you to select **Run** on the control screen. Cancel or let 60 seconds pass and the robot stays put. Voice commands for gestures and expressions run directly; typed requests still need confirmation. Walking is a short two-second move, not a measured distance. Turns target a quarter turn using odometry.

## Let Pip take the lead

**Manual** is the default. On the player control screen, tap **Free mode**. Clear the play area and have a staff member hold the original handset before entering the four-digit mode PIN. Pip chooses its next move, gesture, expression, comment or pause; it does not follow a playlist. Only the manual controls are locked. Visitors can type or tap the microphone on the brain page. Pip answers questions first, but won’t move, perform or change expression on request. Tap **Take control** to return to manual.

Set `X2_MODE_PIN` in the local `.env` and restart the exhibit. Both directions require the PIN; handset takeover does not.

A configured Pip model, a ready simulator or robot, and fresh positioning are required. For a real X2, update both the kiosk and the PC2 receiver. From the startup point, the play area extends 3 m left/right and 2 m forward/back. The controller reserves space for the body, arms and braking. This is not obstacle avoidance; odometry does not replace supervision. Keep the same touchscreen tab open; you can switch between the control and brain pages. Losing the operator connection or positioning, or handset takeover, ends autonomy; reconnecting does not replay commands. An accepted factory gesture may finish on its own.

Both manual chat and free mode can use the venue weather and recent science news. For Open-Meteo weather, set `X2_VENUE_NAME`, `X2_VENUE_LATITUDE` and `X2_VENUE_LONGITUDE` in the local `.env`. News comes from the Chinese Academy of Sciences in Chinese and NASA in English. Unavailable sources are not presented as current facts. Without audio output, narration appears as captions.

## Project layout

| Contents | Location |
|---|---|
| Touchscreen and wall display pages | [frontend/](frontend/) |
| Exhibit service and HTTP API | [backend/src/malecns_backend/](backend/src/malecns_backend/) |
| Fly brain model and shared exhibit logic | [src/malecns_lab/](src/malecns_lab/) |
| Voice tools and head display asset tools | [scripts/voice/](scripts/voice/), [scripts/headscreen/](scripts/headscreen/) |
| User guides and deployment files | [docs/](docs/), [deploy/](deploy/) |

Downloaded models and data live in `data/`; run output goes in `runs/`. Neither is tracked by Git.
