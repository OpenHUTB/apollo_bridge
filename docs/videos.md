# 实机截图与演示效果

本页汇总 `apollo_bridge` 在 **原生 Ubuntu 22.04（Apollo `v8.0.0` + CARLA `0.9.14` / OpenHUTB `v2.10.1`）**、**Windows/WSL2（CARLA `0.9.14` / OpenHUTB `2.10.1`）** 以及上游调优控制器下的实测画面与闭环数据，对应操作流程请参阅 [入门与完整部署指南](GettingStarted.md)、[Apollo v8.0.0 与 OpenHUTB 适配指南](OpenHUTB_Apollo8.md) 与 [改进 MPC 控制器说明](RefinedController.md)。

---

## 1. 原生 Ubuntu 22.04 闭环自动驾驶实测（Apollo `v8.0.0` + CARLA `0.9.14`）

### 1.1 Dreamview 实机联调画面（`Carla Bridge` 模式 + 路由成功）

以下为原生 Ubuntu 22.04 物理机启动 5 模块精简模式 `Carla Bridge`（`Routing`、`Prediction`、`Planning`、`Control`、`Storytelling`）、选定车型 `Mkz Example` 与地图 `Carla Town01` 并下发导航终点后的真实控制台界面（无任何 `Storytelling triggers safe mode` 红框告警）：

![Dreamview Carla Bridge 模式路由成功界面](images/ubuntu_dreamview_carla_bridge.png)

### 1.2 Town01 前视相机闭环自动驾驶动画与关键帧

从仿真桥 `/apollo/sensor/camera/front_6mm/image/compressed`、`/apollo/canbus/chassis`、`/apollo/control` 与 `/apollo/localization/pose` 实时采集的闭环行驶过程（自动起步、加速巡航并随规划轨迹沿道路转向）：

![Apollo v8.0.0 + CARLA 0.9.14 原生 Ubuntu 前视相机闭环行驶演示](images/ubuntu_carla_town01_driving.gif)

前视关键帧清晰画面（实测速度约 `18.3 km/h`）：

![原生 Ubuntu 闭环行驶前视关键帧](images/ubuntu_carla_town01_front_cam.png)

### 1.3 原生 Ubuntu 闭环实测核心指标

在 `Carla Bridge | Mkz Example | Carla Town01` 配置下，实测通过以下 4 项验证：

| 验证项目 | 实测关键指标 |
| :--- | :--- |
| **无路由待命零蠕动验证（3.5 秒）** | 自车位移 `0.0000 m`，车速 `0.0000 m/s`，`Control` 稳定输出 `throttle = 0.00`、`brake = 50.00`，`require_emergency_stop = False` |
| **WebSocket 短途闭环（13 秒）** | 由 `(131.419, -133.428)` 平滑行驶至 `(162.569, -133.519)`，累计位移 `31.15 m`，最高油门 `58.61`，到站前施以 `14.5` 制动稳停 |
| **前视实时采集闭环（25 秒，主干道巡航）** | 由 `(299.400, -129.750)` 平滑直行至 `(219.818, -129.524)`，累计位移 `79.58 m`，最高车速 `7.74 m/s`，同步采集 `79` 帧高清前视图 |
| **AMD RADV Vulkan 长时压测（62.1 秒）** | 连续行驶路径 `200.53 m`（净位移 `170.64 m`，最高车速 `19.61 m/s`），`/apollo/localization/pose` 稳定 `10.30 Hz`，零 GPU 报错与急停告警 |

---

## 2. 原生 Ubuntu 22.04 闭环实测（Apollo `v8.0.0` + OpenHUTB `v2.10.1`）

### 2.1 OpenHUTB 纯 CARLA 第三人称追尾视角（`Town01?GAME=CARLA`）

使用 `--game-mode CARLA` 切换出 OpenHUTB 默认 AirSim `SimWorldGameMode` 后，模拟器主窗口实时追尾显示 `Town01` 路段上的 Lincoln MKZ 自车：

![OpenHUTB Town01 纯 CARLA 追尾视角](images/ubuntu_openhutb_carla_mode.jpg)

### 2.2 OpenHUTB 前视相机与四画面闭环关键帧

来自 `/apollo/sensor/camera/front_6mm/image/compressed` 的实时前视相机画面：

![OpenHUTB Town01 前视相机行驶画面](images/ubuntu_openhutb_town01_front_cam.jpg)

同步采集的 Dreamview + OpenHUTB 3D + 前视相机 + CyberRT 遥测四画面闭环过程关键帧（含待命、直线加速、90° 左转与平稳进站，完整流程与启动命令详见 [Apollo v8.0.0 与 OpenHUTB 适配指南](OpenHUTB_Apollo8.md)）：

![Apollo v8.0.0 与 OpenHUTB 2.10.1 四画面闭环关键帧](images/ubuntu_openhutb_closed_loop_4panel.jpg)

| 验收项目 | OpenHUTB `v2.10.1` 实测关键指标 |
| :--- | :--- |
| **无路由待命零蠕动** | 位移 `0.0000 m`，车速 `0.0000 m/s`，`brake = 50%` |
| **62.36 秒长时压测** | 累计行驶 `134.34 m`（净位移 `115.37 m`），最高车速 `13.55 m/s`，定位 & LiDAR `13.01 Hz`（`811` 帧），前视相机 `3.24 Hz`（`202` 帧），零 `Xid 31` |
| **72.0 秒四画面闭环** | 由 `(339.296, -183.888)` 出发经 90° 左转驶向 `Town01 North Road`，累计路径 `153.75 m`（净位移 `133.37 m`），最高车速 `12.21 m/s`，规划最高 `201` 点 |

### 2.3 OpenHUTB 默认 `Town10HD` + 默认无人机模式（`Multirotor`）空地协同实测

保留 OpenHUTB 默认 `Town10HD` 场景与 AirSim 多旋翼模式（`SimMode: "Multirotor"`），通过 `--drone-follow` 驱动 `airsim.drone` 实时跟踪 Apollo `v8.0.0` 自车。下图来自固定起点的弯道复测，左侧是机载相机，右侧是 Apollo 前视相机及控制指令。详见[复现步骤和两种跟随模式的实测结果](OpenHUTB_Apollo8.md)。

![Town10HD 固定起点转弯跟拍实测](images/ubuntu_openhutb_town10_drone_turn.jpg)

以下截图及表格记录早期版本的主视口、机载相机和四画面测试。

![OpenHUTB Town10HD 默认无人机跟踪 3D 视角](images/ubuntu_openhutb_town10_drone_view.jpg)

无人机机载俯视相机（AirSim Camera `0`，俯仰 `-30°`）实时视角与四画面空地协同闭环关键帧（OpenHUTB 3D 视口 + 无人机俯视相机 + Dreamview `Carla Town10hd` + 前视相机遥测）：

![OpenHUTB Town10HD 无人机机载俯视相机画面](images/ubuntu_openhutb_town10_drone_fpv.jpg)

![Apollo v8.0.0 与 OpenHUTB Town10HD 空地协同四画面关键帧](images/ubuntu_openhutb_town10_drone_4panel.jpg)

| 验收项目 | `Town10HD` + 默认无人机模式实测关键指标 |
| :--- | :--- |
| **无路由待命零蠕动（Gate A）** | 位移 `0.0000 m`，车速 `0.0000 m/s`，`brake = 50.0%`，无人机水平跟踪误差 `0.0000 m` |
| **64.43 秒 `Town10HD` 长时闭环** | 累计行驶 `111.82 m`（净位移 `78.18 m`），最高车速 `15.998 m/s`，`planning_ready_count = 371/413`（最高 `216` 点）；无人机同步飞行 `115.9 m`，水平平均跟踪误差 **`0.286 m`**（最大 `0.802 m`），零 `Xid 31` |
| **68.0 秒四画面空地协同录制** | 同步采集 OpenHUTB 3D（`498` 帧）+ 无人机俯视相机（`46` 帧）+ Dreamview（`102` 帧）+ 前视相机遥测，无人机水平平均跟踪误差 **`0.1374 m`**（最大 `0.2359 m`） |

---

## 3. CARLA / OpenHUTB 3D 场景与系统架构

### 3.1 系统双向通信架构

![仿真桥系统架构图](images/bridge_architecture.svg)

### 3.2 CARLA 0.9.14 Town01 与 OpenHUTB 2.10.1 Town10HD 仿真场景

CARLA 0.9.14 原生 Town01 中 Lincoln MKZ 自车运行画面：

![CARLA 0.9.14 Town01 自车画面](images/carla_town01_ego_driving.png)

OpenHUTB 2.10.1 Town10HD 仿真世界加载实测（RPC `:2000`、24 个场景 Actor；协议适配说明请参阅 [Apollo 12 适配指南](configuration_apollo12.md)）：

![OpenHUTB 2.10.1 Town10HD 仿真场景](images/openhutb_town10hd.png)

---

## 4. 上游参考联仿动图与控制器演示

上游仓库联合仿真综合视角动图（Dreamview + CARLA 协同视角）：

![上游联仿综合演示动图](images/demo.gif)

| Dreamview 控制台参考视角 | CARLA 仿真端参考视角 |
| :---: | :---: |
| ![Dreamview 界面参考](images/Apollo.png) | ![CARLA 视角参考](images/CarlaUE4.png) |

上游 90 度急弯对比视频（YouTube，需外网访问）：
- [Town01 90 度急左转演示](https://www.youtube.com/watch?v=XBq-kF-m2Us)
- [Town01 90 度急右转演示](https://www.youtube.com/watch?v=oOJiw21AAGk)
- 控制器参数详情请参阅：[改进 MPC 控制器与调参说明](RefinedController.md)
