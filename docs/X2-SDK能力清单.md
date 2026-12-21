# 灵犀 X2 SDK 能力清单

适用版本：[AimDK v1.0.0-ga424add][version]。下表依据随包接口手册和示例源码，不代表已在本项目的真机上验证。

## 展台里可以选什么

| 类别 | 控制页现状 |
|---|---|
| 肢体动作 | [动作目录](../src/malecns_lab/exhibit/catalog.json)已收录原厂标准表的 **29 个动作与部位组合**（18 个动作编号）。「精选动作」只显示 6 个；完整目录分在「问候与互动」「手势与表达」「趣味动作」。收录不等于每项都已在本机演过。 |
| 头屏表情 | 玩家可选 [28 款 X 复眼动画](../src/malecns_lab/exhibit/face_catalog.py)：招牌 4 款，好心情、小情绪、小剧场各 8 款。它们是展台原创动画，不是原厂 ID 的逐项翻版。待机、摸头、聆听和思考随状态触发。随包手册列有 **28 个原厂表情 ID**，本机 PC3 的现场文件清单有 **27 个原厂视频文件名**。两种计数都不等于按钮数；充电、异常等系统提示不当作娱乐表情。 |
| 原厂舞蹈 | 现场 PC2 返回的全身动作中，[控制页](../src/malecns_lab/exhibit/dances.py)只允许《快乐崇拜》、其视频版、查尔斯顿舞、扇子舞和扭扭舞。与 29 个手势分开，非灵创点播，也不加载仿真 ONNX。 |
| 灵创作品 | 可按下方说明查询，不通过原厂舞蹈入口播放。 |

**现场接收器**：此功能使用本机 v1.1.5 固件的 `GetMcMotions` / `SetMcMotion`。PC2 容器需要只读挂载同机的 `/agibot/software/common` 到同一路径。旧容器若没有此挂载，单独更新源码或重启不会增加挂载；请在下次维护时按原有配对和登记重建接收器容器。无相应接口或机上未列出时，舞蹈按钮不可用。

**演出范围**：人工不限区模式下，未标定时也可点播，仍须有实时里程计反馈且机器人站稳。已有有效标定时，应在中心 25 厘米内、朝向误差 10° 内站稳。起点校验不保证全程留在 6 × 4 米内，须预先核实整段舞蹈的净空。控制页只请求原厂动作，不另播音乐。

要知道**这台机器人装了哪些灵创作品**，可在已接入机器人 ROS 网络、加载匹配 AimDK 的 Ubuntu 终端运行只读查询：

```bash
timeout 10s ros2 service call /aimdk_5Fmsgs/srv/GetRobotResources aimdk_msgs/srv/GetRobotResources '{}'
```

在成功响应的 `robot_resources` 里看作品名、资源键和当前版本。超时或服务不可用表示**未查到**，不是“没有作品”。这条命令不调用播放服务 `ExecuteActionResource`。

## 原厂接口

**直接调用**指 SDK 已公开服务或话题；**选装**指需要额外开通的能力。手型、控制模式和机上动作资源属于使用条件，不等同于软件选装。**自行开发**指这版 SDK 没有提供完成该任务的现成调用，也可以集成其他组件。

| 模块 | 可直接调用 | 选装或使用条件 | 需要我们开发 | 对应示例文件 |
|---|---|---|---|---|
| 走跑与转向 | 查询、切换运动模式；给定前后、侧移和转向速度，也可用键盘遥控。 | 速度指令要注册控制源，并由运控仲裁。 | “走两米后停”“转向来宾”要根据位置或朝向反馈判断何时结束。上下楼梯虽有枚举，但不在本版手册列出的开放模式中。 | [set_mc_action.py][mode]、[mc_locomotion_velocity.py][velocity]、[keyboard.py][keyboard] |
| 预设动作与灵创动作 | 用 `SetMcPresetMotion` 触发挥手、握手、鞠躬、敬礼、鼓掌、比心等；也可以列出并播放机上的灵创动作。 | 预设动作要求先进入稳定站立；灵创只能播放已部署的资源。 | 制作未收录的动作；编排动作、语音及触发时机。播放已有动作无需训练模型。 | [preset_motion_client.py][preset]、[play_linkcraft.py][linkcraft] |
| 身体关节 | 读取关节状态，按组控制手臂、腿、腰和受支持的头部关节；示例用 Ruckig 平滑移动到目标关节角。 | 头部自由度依硬件而定；直接控关节时要处理与原生运控的控制权交接。 | “把手伸到桌面某个点”需要把目标位置换算成关节角，并规划轨迹、检查碰撞。 | [motocontrol.py][joints] |
| 夹爪与灵巧手 | 查询手型；控制夹爪开合或灵巧手手指，读取手部状态及支持的触觉数据。 | 取决于实装手型。自主控手的同时保留原生走跑，需要系统侧适配。 | “抓起杯子”还要识别目标、选择抓取位置、协调手臂，并判断是否抓稳。 | [hand_control.py][gripper]、[omnihand_control.py][hand]、[omnihand_touch.py][touch] |
| 相机、雷达、IMU 与头部触摸 | 读前向 RGB-D、双目、后视 RGB 图像，可拍照；读雷达点云、IMU 和头部触摸事件。 | 高带宽的原始相机图像应在传感器所在的开发计算单元 PC2 上订阅。 | 从图像中找人或物、持续跟踪、识别障碍，以及决定触摸后的响应。开放的是传感器数据，高层视觉感知在本版手册中仍标为待发布。 | [take_photo.py][photo]、[echo_lidar_data.py][lidar]、[echo_imu_data.py][imu]、[echo_head_touch_sensor.py][headtouch] |
| 建图、定位与导航 | 开通后可开始、停止并保存建图，按名称取图，给定初始位姿做重定位，并读取定位结果。 | **SLAM 是选装模块，默认未启用**，需联系售后开通，见[随包 SLAM 手册][slamdoc]。 | 建图或定位不等于自主到点。本包未见“下发目的地并等待到达”的公开调用示例；带路、巡逻要另接导航服务，或自行集成规划、避障和到达判断。 | [slam.py][slam]、[get_map.py][map]、[relocate.py][relocate] |
| 语音与音频 | 用 `PlayTts` 朗读指定文字；播放音频文件或音频流，调音量、静音、选择麦克风，取得原始音频或降噪后的语音片段。 | 音频文件须放在交互计算单元 PC3；语音活动检测与唤醒、运行模式有关。 | 音频片段不是识别文字。面向二开的语音识别（ASR）在本版仍待开放；自定义问答要接入识别、对话逻辑和业务数据。 | [play_tts.py][tts]、[play_audio_stream.py][audio]、[mic_receiver.py][mic]、[mic_raw_receiver.py][rawmic] |
| 屏幕、表情与胸前灯带 | 播放预设表情、指定视频；设置灯带颜色及常亮、呼吸、闪烁或流水模式。 | 视频文件须放在 PC3；播放视频和控制灯带时需协调原生任务管理器的控制权。 | 准备自定义内容，并让表情、音频、动作与业务事件同步。 | [play_emoji.py][emoji]、[play_video.py][video]、[play_lights.py][lights] |
| 电源与系统状态 | 订阅电量、电压、电流、温度和异常标志；查询系统状态，切换开发者模式。 | 开发者模式会停用对应的原生模块，不是开启新技能；通用故障处理和权限管理接口仍待发布。 | 低电量提醒、告警上报、任务暂停与恢复策略。 | [migrate_system_state.py][sys]；电源遥测无独立示例，见消息定义 [PmuState.msg][pmu] |
| 自定义运动策略 | 随包提供 ONNX 舞蹈策略、推理控制器与 MuJoCo 仿真示例，不是真机通用动作服务。 | **仅仿真示例**；发布说明未将该策略列为已验证的真机能力。 | 获取或训练新策略，适配模型输入输出和关节参数，再做仿真与真机验证。 | [motion_control_node.cc][rlcode]、[motion_control.yaml][rlcfg]、[部署说明][rldoc] |

例如，**按按钮让 X2 挥手并说“欢迎”**，只需串起预设动作和 TTS；**有人走近时主动欢迎**，要再加来宾检测和触发逻辑；**把来宾带到展台**，还要确认定位能力已开通，并接入能规划路线、避障和判断到达的导航功能。

## 不接真机能验证到哪一步？

随包的 MuJoCo 是**关节和运动策略仿真**，不是整机固件模拟器。默认模型是 `lx2501_3_t2d5`，仿真程序面向 Linux x86-64，示例依赖 ROS 2 Humble。以下按[默认仿真话题][simtopics]、[关节与传感器映射][simmap]、[机器人模型][simxml]和[控制器源码][rlcode]判断；本次未启动仿真或连接真机。

“**仅离线**”指需要自己提供模拟服务、录制数据或测试输入，只能验证自己的程序，不算验证 X2 的接口实现。

| 模块 | 不接真机能验证什么 | 哪部分要上真机确认 |
|---|---|---|
| 走跑与转向 | **部分。** 可用仿真里程计检查自写控制器的位移、转角和停止判据。随包控制器响应 `/joy` 切换零力矩、阻尼、位控和舞蹈策略；它不是原生走跑控制器。 | 原生速度话题能否驱动走跑、控制源优先级、实际转角和停距。随包仿真未配置原生速度指令的接收端。 |
| 预设动作与灵创动作 | **部分。** 自写挥手轨迹可在模型上看姿态和关节反馈；用模拟服务可测动作编排。两者都不是在调用原厂挥手。 | 稳定站立后调用 `SetMcPresetMotion` 的实际效果，以及查询、播放本机已部署的灵创资源。 |
| 身体关节 | **可仿真。** 臂、腿、腰、头四组均配置了指令与状态话题，可比较目标角与反馈、检查轨迹。模型有 31 个关节；[Python 关节示例][joints]默认只驱动左膝。 | 实装自由度和限位、负载下的跟踪误差、执行延迟，以及与原生运控交接时的行为。 |
| 夹爪与灵巧手 | **仅离线。** 模型关节到手腕为止，没有手指、夹爪驱动或手部触觉话题；可用模拟读数测试抓取流程。 | 手型查询、开合或手指动作、接触读数、抓力，以及物体是否滑落。 |
| 相机、雷达、IMU 与头部触摸 | **部分。** 模型有胯部 IMU；胸部 IMU 虽配置了发布话题，XML 未见对应的第二组有效传感器，数据待运行确认。默认未发布相机、雷达点云或头部触摸；可用录制数据测算法。 | 实际视野、深度与点云质量、IMU 噪声和时延、摸头事件。仿真窗口画面不是 X2 相机输出。 |
| 建图、定位与导航 | **部分。** 可用仿真里程计 `/aima/hal/odom/state` 测自己的坐标换算和到点判断；它不是 SLAM 的 `/slam/lidar_odom`，也不产生地图。 | 在已开通 SLAM 的机器上验证建图、存取地图、重定位；实际带路和避障还需接入导航服务后单独验证。 |
| 语音与音频 | **仅离线。** 用录音或模拟 TTS 服务测对话流程、文本和调用顺序；仿真未接入 X2 音频服务。 | 机上 TTS 是否出声、麦克风输入、唤醒、降噪、打断及播放延迟。 |
| 屏幕、表情与胸前灯带 | **仅离线。** 可预览素材、用模拟服务测表情和灯效的触发顺序；默认仿真没有对应设备。 | 机上资源能否播放、面屏显示效果、胸前灯色与节奏，以及与原生任务的控制权协调。 |
| 电源与系统状态 | **仅离线。** 可注入低电量、温度异常或状态切换失败等输入，测告警和恢复逻辑。 | PMU 真实读数与异常位、开发者模式切换，以及原生模块是否按预期停用和恢复。 |
| 自定义运动策略 | **可仿真。** 随包舞蹈模型走通的是“关节与 IMU 观测 → ONNX 推理 → 29 维动作 → 模型关节反馈”。换策略后可先查关节顺序、动作幅度及模型是否失稳。 | 实机上的平衡、摩擦、负载和控制时延；[部署说明][rldoc]只声明示例经仿真验证，上机需重新适配参数。 |

[version]: ../vendor/aimdk-aarch64-a424add7-artifacts/version
[mode]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/set_mc_action.py
[velocity]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/mc_locomotion_velocity.py
[keyboard]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/keyboard.py
[preset]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/preset_motion_client.py
[linkcraft]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_linkcraft.py
[joints]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/motocontrol.py
[gripper]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/hand_control.py
[hand]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/omnihand_control.py
[touch]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/omnihand_touch.py
[photo]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/take_photo.py
[lidar]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/echo_lidar_data.py
[imu]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/echo_imu_data.py
[headtouch]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/echo_head_touch_sensor.py
[slamdoc]: ../vendor/aimdk-aarch64-a424add7-artifacts/docs/cn/_build/html/zh-cn/dev/Interface/perception/SLAM.html
[slam]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/slam.py
[map]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/get_map.py
[relocate]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/relocate.py
[tts]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_tts.py
[audio]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_audio_stream.py
[mic]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/mic_receiver.py
[rawmic]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/mic_raw_receiver.py
[emoji]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_emoji.py
[video]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_video.py
[lights]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/play_lights.py
[sys]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/py_examples/py_examples/migrate_system_state.py
[pmu]: ../vendor/aimdk-aarch64-a424add7-artifacts/src/aimdk_msgs/interface/robot/hal/msg/PmuState.msg
[rlcode]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/x2_rl_deploy_controller/src/motion_control_node.cc
[rlcfg]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/x2_rl_deploy_controller/config/motion_control.yaml
[rldoc]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/README.md
[simtopics]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/x2_rl_deploy_mujoco/configuration/robot/lx2501_3_t2d5/simulator/default.yaml
[simmap]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/x2_rl_deploy_mujoco/configuration/robot/lx2501_3_t2d5/model_info/default.yaml
[simxml]: ../vendor/aimdk-aarch64-a424add7-artifacts/extra/x2_rl_deploy/x2_rl_deploy_mujoco/configuration/robot/lx2501_3_t2d5/model_info/x2.xml
