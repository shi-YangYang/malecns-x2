# MaleCNS × 灵犀 X2

[English](README.md) · 简体中文

这个仓库包含[智元 X2 AimDK](vendor/aimdk-aarch64-a424add7-artifacts/README.md) 和从 MaleCNS Lab 移植的完整果蝇神经模型。在配置好官方仿真的 Ubuntu 电脑上，可以通过[实时双屏](specs/spec-001-arcade-exhibit/spec.md)选择 4 个基础动作或 SDK 文档的全部 29 个预设，看到同一次刺激的脑活动和仿真 X2 的身体反馈。实机复用同一套页面；本次展厅配置和手柄接管仍需现场验收。原项目训练过的 X2 行为读出权重不在本次移植范围内。

机器人开发：[X2 SDK 能力与仿真验证清单](docs/X2-SDK能力清单.md)。项目导航：[技术栈与目录](constitution/tech-stack.md)。

## 启动双屏

在已准备好连接组和运行环境的 Ubuntu 上，从仓库根目录选择：

```bash
.venv/bin/python scripts/start_exhibit.py                          # 9000p 开发：MuJoCo
.venv/bin/python scripts/start_exhibit.py --environment production  # 展厅：只连有线 X2
.venv/bin/python scripts/start_exhibit.py --mode real               # 有人值守的实机联调
```

直接在运行机器的浏览器打开[控制屏](http://127.0.0.1:8765/control)和[展示屏](http://127.0.0.1:8765/display)。生产开机只准备页面和大脑，不自动连接或发送动作；前后左右由手柄优先，29 个预设保留在仿真和有人值守的联调中。有线实机模式需要 ROS 2 Humble 和与机载 `v0.0.0-g14fe2e8` 匹配的 x86-64 AimDK。联调用已核验的开发网 Fast DDS 配置；默认生产模式会锁定指定有线网口，不会切到无线或仿真。若使用配对的 PC2，显式添加 `--pc2-client ~/.config/malecns-x2/wifi/site.json`，由 PC2 调用机内 SDK；本选项已离线测试、未部署。小主机选型、首装、无线访问和手柄接管见[展厅部署](docs/展厅部署.md)。

## 初始化连接组

在克隆后的仓库根目录执行：

```bash
./init.sh
```

需要 Linux 或 macOS、Python 3.10+（含 venv 和 pip）、curl，以及约 **38 GB 可用磁盘空间**。Ubuntu 22.04 若缺少 venv，可先安装 `sudo apt install python3-venv curl`。若默认 Python 较旧，可用 `PYTHON=python3.11 ./init.sh` 指定解释器。初始化不需要 GPU、ROS 或真机。

脚本创建项目自己的 `.venv`，从 [Janelia 官方发布页](https://male-cns.janelia.org/download/)对应的存储桶下载 **MaleCNS v1.0 flat-connectome 的全部 11 张表（31.32 GB）**。按固定发布版本、文件长度和官方 MD5 校验后，用原项目的构建器生成完整神经元参考图。下载中断可重跑同一命令继续；已有文件会先校验，不会重新下载。要把数据放到另一块盘，可运行 `./init.sh --data-dir /path/to/malecns-data`。

| 默认位置 | 内容 |
|---|---|
| `data/malecns_v1/` | 11 个原始 Feather 表，包含未裁剪的 segment 连接权重、突触点和配对表。不会用 traced-only 或 significant-only 子集替代全表。 |
| `data/malecns_v2/full_reference.npz` | 从全量权重表提取的神经元网络：166,700 个神经元、25,582,938 条有向连接、124,177,617 个突触。保留自环、孤立神经元和缺失注释，不另加弱边阈值。 |
| `data/malecns_v2/build_report.json` | 图的规模、内容哈希、来源身份和身份判定边界。初始化会将重建结果与原项目的图及来源身份比较。 |

“完整”指官方 v1.0、minconf-0.5 发布范围，不包括电镜体积、分割图和骨架等独立数据集。原始表、派生图和虚拟环境都不进 Git。

## 使用模型

初始化完成后，可在 CPU 上直接加载有符号稀疏连接图与 LIF（积分发放）网络：

```bash
.venv/bin/python - <<'PY'
from malecns_lab.brain.reference import load_reference
from malecns_lab.brain.lif import LIFNetwork
graph = load_reference("data/malecns_v2/full_reference.npz")
brain = LIFNetwork(graph.weights)
print(graph.n, graph.n_connections, graph.n_synapses)
PY
```

原项目的可训练核心也已保留。如需使用，先运行 `.venv/bin/python -m pip install -e '.[model]'` 安装可选的 PyTorch 依赖，再使用 `TrainableLIF.from_reference(path, input_body_ids=[])`（类位于 `malecns_lab.brain.trainable`）。完整连接图不等于已经训练好的动作策略；这里没有启动训练，也没有把原来的 Apple MPS 实现改成 NVIDIA CUDA 后端。

## 来源与许可

- 模型核心移自 MaleCNS Lab 提交 `aac53d8`，其中两份图构建源码取自生成原参考图的历史提交 `69f0711`，保留原始文件哈希。上游代码来自 [SpikeCalls/FlyDrones](https://github.com/SpikeCalls/FlyDrones)，保留[原 MIT 许可证](licenses/MaleCNS-Lab-MIT.txt)。LIF 方程参考 [Shiu 等人的模型](https://www.nature.com/articles/s41586-024-07763-9)。
- [MaleCNS v1.0](https://male-cns.janelia.org/) 由 HHMI Janelia FlyEM、University of Cambridge、MRC Laboratory of Molecular Biology、Google Research 等团队提供，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。仓库附有固定版本的[下载清单](assets/malecns-v1/upstream-manifest.json)、身份核对资料，以及从 v1.0 空间坐标和参考连接派生的[展示用采样脑图](src/malecns_lab/exhibit/web/atlas.json)。参考图是派生数据：节点按 superclass 身份选取，连接符号按突触前细胞递质赋值。
- 上述 MIT 与数据许可不覆盖智元 AimDK。SDK 内的版权及第三方许可证保持原样。
