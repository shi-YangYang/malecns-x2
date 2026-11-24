# 技术栈与目录

项目是 Python src-layout 工程，不是 ROS 工作区本身。根目录 [pyproject.toml](../pyproject.toml) 定义 Python ≥3.10、setuptools 和 NumPy、SciPy、pandas、PyArrow；可训练核心另选 PyTorch。原厂 ROS 2 工程保留自己的包和构建入口。

| 位置 | 作用 |
|---|---|
| [src/malecns_lab/brain](../src/malecns_lab/brain/) | 自研维护的参考图、LIF 和可训练核心。Python 导入名仍为 `malecns_lab`。 |
| [init.sh](../init.sh) 与 [scripts](../scripts/) | 根目录提供初始化命令；下载、校验与构建实现在脚本层。 |
| [assets/malecns-v1](../assets/malecns-v1/) | 随仓库分发的版本清单与身份证据，不是 31.32 GB 原始数据。 |
| `data/`、`.venv/` | 本地下载和派生数据、运行环境；均不纳入版本控制。 |
| [tests](../tests/) | Python unittest，覆盖连接组下载中断、恢复、缓存和损坏处理。 |
| [X2 AimDK](../vendor/aimdk-aarch64-a424add7-artifacts/) | 智元原厂发布快照，不在此目录混入二开代码。 |
| [SDK 能力清单](../docs/X2-SDK能力清单.md) | 接口与示例、选装条件、仿真可验证项及真机边界。 |
| [licenses](../licenses/) | 适用于模型代码、开发规范的许可证；不替代 SDK 的独立声明。 |
| [constitution](./)、[specs](../specs/) | 项目边界、阶段规划和规格模板。 |

从仓库根目录执行 `./init.sh` 初始化连接组，已有环境可用 `.venv/bin/python -m unittest discover -s tests -p test_init_connectome.py` 定向检查下载逻辑，不需要重新取全量数据。CPU/MPS 模型实现不是 CUDA 后端；ROS、GPU 和真机都不是初始化条件。Linux x86-64 是随包 MuJoCo 仿真二进制的目标，不等于模型只支持 Linux。

仓库没有自有 Web 应用，也未定义 CI/CD、独立部署或整机联调流程。不要为填充目录引入前端脚手架、数据库或云服务。
