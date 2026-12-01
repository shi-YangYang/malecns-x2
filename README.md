# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

Control an AgiBot X2 using a fruit fly connectome. A visitor selects an action, the exhibit stimulates the MaleCNS model, and a readout decodes the resulting neural activity. The action goes to the simulator or robot only if the readout matches the request.

- **Control screen:** Hold a direction to move and release to stop. Watch the simulated X2 during development, or see the robot’s front camera and choose a face animation when connected to hardware.
- **Brain display:** Explore the atlas, neurons and connections, or ask the fly what happened during the last interaction. Pip can open a named neuron, play a face animation, or try an action. Simulation can run directly; physical motion requires confirmation at the control screen.

## Start the two screens

Once the environment is set up, run one command from the project root and open both screens on that host:

| Mode | Start command | Control screen | Brain display |
|---|---|---|---|
| Development · simulation | `npm run dev` | [Open controls](http://127.0.0.1:8766/control) | [Open display](http://127.0.0.1:8766/display) |
| Production · Wi-Fi to PC2 | `npm run prod` | [Open controls](http://127.0.0.1:8765/control) | [Open display](http://127.0.0.1:8765/display) |

No `npm install` is needed. Without Node.js, use `./run dev` or `./run prod` instead.

**Configure chat with Pip the fruit fly:** On the exhibit host, run this once from the repository or unpacked venue kit:

```bash
cp -n .env.example .env
chmod 600 .env
```

In `.env`, set `X2_AGENT_CHAT_URL` (the full HTTPS Chat Completions endpoint), `X2_AGENT_MODEL`, and `X2_AGENT_API_KEY` if your provider requires it. Development, the wired service and the wireless Docker deployment use the same file. Only the [empty template](.env.example) belongs in Git. Pip uses LangGraph; the cloud model must support Chat Completions with automatic function calling. Leave the file blank to use explicit offline requests such as “Open DNd01” or “Play starry eyes”. In an existing development environment, install the new dependency with `.venv/bin/python -m pip install -e .`. Both languages use the same [Chinese persona prompt](src/malecns_lab/exhibit/prompts/guide.zh-CN.txt).

For hands-free questions, say **“你好点点”**. See [local voice setup and offline WAV replay](specs/spec-001-arcade-exhibit/spec.md#点点的语音对话) for recordings, models and venue audio.

Pip requests low reasoning effort and streams the public answer without an application-level output-token cap. The provider must support streaming Chat Completions, low reasoning effort and tools. Model reasoning stays off screen.

In a source checkout, run `npm run eval:agent -- --rounds 2` to replay the offline cases. Add `--live --out runs/pip-eval.json` to use the configured model and save public answers, rubric results and time to first text. Both modes use fixed observations and never connect to a robot.

Physical motion opens a control-screen dialog naming the action, with a **60-second countdown**. Tap Execute for a gesture; hold to move and release to stop for directions. Cancellation, expiry and handset takeover never start a pending action. Head-display animations do not move the body and need no motion confirmation.

### Development: official MuJoCo simulator

On x86-64 Ubuntu, set up the official X2 motion controller, MuJoCo runtime and ROS 2 Humble. The simulation runtime is not bundled with this repository. [Initialize the connectome](#initialize-the-connectome) on first use, then use the development command above. A Mac can serve the two web pages; to see the robot move in the official simulator, run development mode on the configured Ubuntu host.

Development starts the simulator once; the web page does not poll to reconnect or require a robot. Try forward, backward, left turn or right turn, or choose from the [29 motion and body-part combinations documented in the SDK](specs/spec-001-arcade-exhibit/spec.md#能选哪些动作).

### Venue: connect to an X2

One x86-64 Ubuntu mini PC drives two separate touchscreens. The CPU runs the neural model; integrated graphics drive the displays. The exhibit does not require a discrete GPU. If you already have a reference graph (`full_reference.npz`), copy it to the host instead of downloading the raw dataset again.

| Connection to the robot | One-time setup | Start command (choose one) |
|---|---|---|
| Wi-Fi to the onboard PC2 | Install Docker Engine and Compose on the mini PC. Set up and pair the PC2 receiver; it calls the SDK on the robot. | `npm run prod` |
| Dedicated Ethernet to the X2 | Install ROS 2 Humble and an x86-64 AimDK matching the robot’s `v0.0.0-g14fe2e8` build; configure the wired interface. | `npm run prod:wired` (or `./run prod:wired`) |

Install Chrome or Chromium **on the Ubuntu host**. The deployment script starts the service, not the browser. Open one page on each screen manually; automatic dual-screen Kiosk startup is not included.

At opening time, use the original handset to stand the X2 upright, then open the control screen. It connects automatically, retrying after 5, 10 and 20 seconds, then every 30 seconds. Both modes use the same layout and controls: four directions, 29 body presets and face animations. Release a direction to return to neutral and press another to steer. With no new input, the robot settles to a stand. Reconnecting never replays an action. A preset already playing on the X2 may finish after the wireless link drops. Check the wireless receiver, camera and handset takeover on site before admitting visitors.

[Hardware, wiring and opening procedure](docs/展厅部署.md) · [Offline kit and one-command deployment](docs/展厅部署.md#一键部署) · [SDK capabilities and simulation coverage](docs/X2-SDK能力清单.md) (guides in Chinese)

## Project layout

[Frontend](frontend/) contains the two pages, UI components and browser API client. [Backend](backend/src/malecns_backend/) serves the HTTP API and event stream. The [shared Python library](src/malecns_lab/) contains the connectome, action readout and execution adapters. See the [directory guide](constitution/tech-stack.md) for file locations.

If you already have an editable development environment from before the split, run `.venv/bin/python -m pip install --no-deps -e .` once to refresh its local package paths. No connectome download is needed.

## Initialize the connectome

Use Linux or macOS with Python 3.10+ (including venv and pip), curl, and about **38 GB of free disk space**. On Ubuntu 22.04, install missing tools with `sudo apt install python3-venv curl`. From the repository root, run:

```bash
./init.sh
```

The script creates `.venv`, downloads the 11 flat-connectome tables (31.32 GB) from the [official MaleCNS v1.0 release](https://male-cns.janelia.org/download/), verifies their sizes and MD5 checksums, and builds the reference graph. Rerun the command to resume an interrupted download. To use another drive, run `./init.sh --data-dir /path/to/malecns-data`; to select an interpreter, use `PYTHON=python3.11 ./init.sh`. No GPU, ROS or robot is needed.

| Default path | Contents |
|---|---|
| `data/malecns_v1/` | All 11 original Feather tables, including full segment weights, synapse locations and partners. |
| `data/malecns_v2/full_reference.npz` | 166,700 neurons, 25,582,938 directed connections and 124,177,617 synapses. Self-loops and isolated neurons are retained; no additional weak-edge cutoff is applied. |
| `data/malecns_v2/build_report.json` | Graph counts, content hash and provenance for comparison with the MaleCNS Lab reference. |

“Full” refers to the published v1.0 minconf-0.5 tables, not the separate EM volumes, segmentations or skeletons. Raw data, generated graphs and virtual environments are not tracked in Git.

## Use the model

You can run the model without the exhibit. After initialization, load the signed sparse graph and create a leaky integrate-and-fire (LIF) network on CPU:

```bash
.venv/bin/python - <<'PY'
from malecns_lab.brain.reference import load_reference
from malecns_lab.brain.lif import LIFNetwork

graph = load_reference("data/malecns_v2/full_reference.npz")
brain = LIFNetwork(graph.weights)
print(graph.n, graph.n_connections, graph.n_synapses)
PY
```

Training is optional. Install PyTorch dependencies with `.venv/bin/python -m pip install -e '.[model]'`, then use `TrainableLIF.from_reference(path, input_body_ids=[])` from `malecns_lab.brain.trainable`. The old project’s trained X2 behavior readout weights are not included. The original Apple MPS training implementation has not been ported to CUDA.

## Sources and licenses

- The neural core comes from MaleCNS Lab commit `aac53d8`; two graph-builder files use the original `69f0711` versions to preserve source hashes. Code derived from [SpikeCalls/FlyDrones](https://github.com/SpikeCalls/FlyDrones) retains its [MIT license](licenses/MaleCNS-Lab-MIT.txt). The LIF equations are based on [Shiu et al.](https://www.nature.com/articles/s41586-024-07763-9).
- [MaleCNS v1.0](https://male-cns.janelia.org/) is provided by HHMI Janelia FlyEM, the University of Cambridge, MRC Laboratory of Molecular Biology, Google Research and collaborators under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This repository includes the [pinned download manifest](assets/malecns-v1/upstream-manifest.json) alongside neuron identity evidence and a [sampled display atlas](src/malecns_lab/exhibit/atlas_data/atlas.json) derived from v1.0 coordinates and reference connections. The graph selects neurons by superclass and assigns edge signs by presynaptic neurotransmitter.
- These licenses do not cover the [AgiBot X2 AimDK](vendor/aimdk-aarch64-a424add7-artifacts/README.en.md). Its copyright notices and third-party licenses are preserved.
