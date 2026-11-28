# MaleCNS × AgiBot X2

English · [简体中文](README.zh-CN.md)

This repository contains the full MaleCNS fly neural model ported from MaleCNS Lab and the [AgiBot X2 AimDK](vendor/aimdk-aarch64-a424add7-artifacts/README.en.md). On a prepared Ubuntu simulation host, the [live two-screen exhibit](specs/spec-001-arcade-exhibit/spec.md) offers four base actions and all 29 documented SDK motion/area presets, with live brain activity and measured X2 body feedback. Hardware uses the same screens; the new venue configuration and handset handoff still need on-site acceptance. The previous project’s trained behavior readouts are not included.

See the [X2 SDK capability and simulation guide](docs/X2-SDK能力清单.md) and the [repository layout](constitution/tech-stack.md) (both in Chinese).

## Start the two screens

On a prepared Ubuntu host, run one of the following from the repository root:

```bash
.venv/bin/python scripts/start_exhibit.py                          # 9000p development: MuJoCo
.venv/bin/python scripts/start_exhibit.py --environment production  # venue: wired X2 only
.venv/bin/python scripts/start_exhibit.py --mode real               # supervised hardware commissioning
```

Open [control](http://127.0.0.1:8765/control) and [display](http://127.0.0.1:8765/display) directly in the host's browser. Production boots the screens and brain without connecting or moving the robot. It offers the four handset-preemptible directions; all 29 presets remain available in simulation and supervised commissioning. Wired hardware mode needs ROS 2 Humble and the matching x86-64 AimDK (`v0.0.0-g14fe2e8`). Commissioning uses the site's verified Fast DDS profile; default wired production pins DDS to the designated interface without wireless or simulation fallback. For a paired onboard PC2 instead, explicitly add `--pc2-client ~/.config/malecns-x2/wifi/site.json`: the PC2, not the operator host, calls the SDK. This option is tested offline, not deployed. See the [venue deployment guide (Chinese)](docs/展厅部署.md) for hardware, setup, wireless browser access and handset handoff.

## Initialize the connectome

From the repository root:

```bash
./init.sh
```

You need Linux or macOS, Python 3.10+ with venv and pip, curl, and about **38 GB of free disk space**. On Ubuntu 22.04, install missing tools with `sudo apt install python3-venv curl`. To select a different interpreter, use `PYTHON=python3.11 ./init.sh`. Initialization does not require ROS, a GPU, or a robot.

The script creates a project-local `.venv`, downloads the **11 MaleCNS v1.0 flat-connectome tables (31.32 GB)** from the [official Janelia release](https://male-cns.janelia.org/download/), verifies the pinned versions, sizes and MD5 checksums, then builds the reference graph. Rerun the same command to resume a download or reuse verified files. To use another drive, run `./init.sh --data-dir /path/to/malecns-data`.

| Default path | Contents |
|---|---|
| `data/malecns_v1/` | All 11 Feather tables, including full segment weights, synapse locations and partners. Traced-only and significant-only subsets do not replace the full graph. |
| `data/malecns_v2/full_reference.npz` | 166,700 neurons, 25,582,938 directed connections and 124,177,617 synapses. Self-loops, isolated neurons and missing annotations are retained, with no additional weak-edge cutoff. |
| `data/malecns_v2/build_report.json` | Counts, content hash, provenance and neuron identification criteria. Initialization compares the rebuilt graph and source identities with those from MaleCNS Lab. |

“Full” refers to the published v1.0 minconf-0.5 tables, not separate EM volumes, segmentations or skeletons. Neither the downloaded data, derived graph nor virtual environment belongs in Git.

## Use the model

Load the signed sparse graph and the leaky integrate-and-fire (LIF) model on CPU:

```bash
.venv/bin/python - <<'PY'
from malecns_lab.brain.reference import load_reference
from malecns_lab.brain.lif import LIFNetwork
graph = load_reference("data/malecns_v2/full_reference.npz")
brain = LIFNetwork(graph.weights)
print(graph.n, graph.n_connections, graph.n_synapses)
PY
```

For the trainable core, install optional PyTorch dependencies with `.venv/bin/python -m pip install -e '.[model]'`, then use `TrainableLIF.from_reference(path, input_body_ids=[])` from `malecns_lab.brain.trainable`. This does not start training or supply a trained action policy. The original Apple MPS implementation has not been ported to CUDA.

## Sources and licenses

- The neural core comes from MaleCNS Lab commit `aac53d8`; two graph-builder files use the original `69f0711` versions to preserve source hashes. Code derived from [SpikeCalls/FlyDrones](https://github.com/SpikeCalls/FlyDrones) retains its [MIT license](licenses/MaleCNS-Lab-MIT.txt). The LIF equations are based on [Shiu et al.](https://www.nature.com/articles/s41586-024-07763-9).
- [MaleCNS v1.0](https://male-cns.janelia.org/) is provided by HHMI Janelia FlyEM, the University of Cambridge, MRC Laboratory of Molecular Biology, Google Research and collaborators under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This repository includes the [pinned download manifest](assets/malecns-v1/upstream-manifest.json) alongside neuron identity evidence and a [sampled display atlas](src/malecns_lab/exhibit/web/atlas.json) derived from v1.0 coordinates and reference connections. The graph selects neurons by superclass and assigns edge signs by presynaptic neurotransmitter.
- These licenses do not cover the AgiBot SDK. Its copyright notices and third-party licenses are preserved.
