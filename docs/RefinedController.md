# 改进 MPC 控制器与调参说明

本文介绍 `apollo_bridge` 内置的改进模型预测控制器（[`carla_bridge/refined_controller`](https://github.com/OpenHUTB/apollo_bridge/tree/master/carla_bridge/refined_controller)）及其参数调优方法，旨在提升 **Apollo `v8.0.0` + CARLA `0.9.14`** 联合仿真中的轨迹跟踪精度与过弯稳定性。

> 相关文档：完整搭建与补丁步骤请参阅 [入门与完整部署指南](GettingStarted.md)，实机运行画面请参阅 [实机截图与演示效果](videos.md)。

---

## 1. 联合仿真控制效果演示

### 1.1 原生 Ubuntu 22.04 闭环实测（Apollo `v8.0.0` + CARLA `0.9.14`）

启用 `refined_controller` 与 [入门指南 §4.1](GettingStarted.md) 防蠕动/防急停补丁后，在 Ubuntu 22.04 物理机上完成的 Town01 闭环自动驾驶前视效果如下：

![原生 Ubuntu 闭环前视行驶演示](images/ubuntu_carla_town01_driving.gif)

更多 Dreamview 界面、OpenHUTB 场景及实测指标可查看 [实机截图与演示效果](videos.md)。

### 1.2 上游参考演示视频（YouTube，需外网环境）

以下为原作者使用调优后 MPC 控制器搭配仿真桥转向缩放比例在 Town01 完成 90 度急转弯的参考效果，代表本项目期望达到的默认联合仿真控制基准：

- **左转演示（Town01 90 度急左转）**：

  [![演示：Town01 急左转](https://img.youtube.com/vi/XBq-kF-m2Us/0.jpg)](https://www.youtube.com/watch?v=XBq-kF-m2Us)

- **右转演示（Town01 90 度急右转）**：

  [![演示：Town01 急右转](https://img.youtube.com/vi/oOJiw21AAGk/0.jpg)](https://www.youtube.com/watch?v=oOJiw21AAGk)

---

## 2. 核心调优参数一览

为达到上述跟踪表现，仿真桥与控制器侧默认采用以下关键参数：

1. **仿真桥转向缩放系数**（[`carla_bridge/actor/ego_vehicle.py#L57-L58`](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/actor/ego_vehicle.py#L57-L58)）：用于抑制 CARLA 动力学下转向过冲，其中右转缩放为 `0.7`（70%）、左转缩放为 `0.85`（85%）：

   ```python
   self.right_turn_ratio = 0.7
   self.left_turn_ratio = 0.85
   ```

2. **MPC 代价矩阵权重**（[`carla_bridge/refined_controller/control_conf.pb.txt#L9370`](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/refined_controller/control_conf.pb.txt#L9370)）：

   ```protobuf
   matrix_q: 3.0
   matrix_q: 0.0
   matrix_q: 18.45
   matrix_q: 0.0
   matrix_q: 30.0
   matrix_q: 10.0
   matrix_r: 3.25
   matrix_r: 1.75
   ```

---

## 3. 如何使用改进后的 MPC 控制器

1. 先按 [入门与完整部署指南](GettingStarted.md) 搭建好 Apollo `v8.0.0` 与 CARLA `0.9.14` 联合仿真基础环境。
2. 将本仓库 [`carla_bridge/refined_controller/`](https://github.com/OpenHUTB/apollo_bridge/tree/master/carla_bridge/refined_controller) 中的以下 3 个文件覆盖到 [Apollo v8.0.0](https://github.com/ApolloAuto/apollo/tree/v8.0.0) 对应路径并重新编译控制模块：

   ```text
   modules/control/conf/control_conf.pb.txt
   modules/control/controller/mpc_controller.cc
   modules/control/controller/mpc_controller.h
   ```

> **Apollo `v8.0.0` 必做补充修复**：直接覆盖上述 3 个文件后，在 `v8.0.0` 下还需同步落实以下改动才能正常编译且待命不蠕行（具体代码与行号见 [入门指南 §4.1](GettingStarted.md)）：
> - 将 `modules/control/controller/mpc_controller.h` 第 29 行头文件路径修正为 `#include "modules/common_msgs/config_msgs/vehicle_config.pb.h"`；
> - 在 `modules/control/conf/control_conf.pb.txt` 中添加 `enable_persistent_estop: false` 并将 `mpc_controller_conf.standstill_acceleration` 由 `-0.3` 改为 `-1.0`；
> - 在 `modules/control/control_component.cc` 中补充 `has_not_ready()` 制动保持逻辑，随后增量重编 `//modules/control:libcontrol_component.so`。

---

## 4. 改进内容拆解

相比原始 [Apollo v8.0.0 控制源码](https://github.com/ApolloAuto/apollo/tree/v8.0.0)，`refined_controller` 主要做了以下两方面改进：

### 4.1 控制器配置与标定表优化（`modules/control/conf/control_conf.pb.txt`）

该文件是控制模块的核心参数与油门/刹车标定配置文件，定义了**期望加速度到油门/刹车指令的映射关系**。[原版 `control_conf.pb.txt`](https://github.com/ApolloAuto/apollo/blob/v8.0.0/modules/control/conf/control_conf.pb.txt) 在联合仿真中存在起步加速度偏低、加速度-油门映射不匹配等缺陷，`refined_controller` 对 `calibration_table` 与 MPC 权重矩阵进行了重新标定。

### 4.2 MPC 控制算法修复（`mpc_controller.cc` / `mpc_controller.h`）

MPC（模型预测控制）作为协同横纵向控制的高级控制器，[Apollo `v8.0.0` 原版实现](https://github.com/ApolloAuto/apollo/blob/v8.0.0/modules/control/controller/mpc_controller.cc) 存在轨迹查询点选择不一致、规划查询缺少前瞻预瞄时间（look-ahead time）、最终控制量存在冗余反馈等问题，本仓库中的改动已针对性修复。

### 4.3 详细机理与缺陷分析参考

如需深入了解 Apollo 控制器结构（文档以 Apollo 9.0 为例，核心思想与 8.0 一致）及详细问题定位过程，可参阅：

- [Apollo 控制模块官方中文说明](https://github.com/ApolloAuto/apollo/blob/master/modules/control/control_component/README_cn.md)
- [原仓库控制缺陷分析讨论（guardstrikelab/carla_apollo_bridge#159）](https://github.com/guardstrikelab/carla_apollo_bridge/issues/159)

---

## 5. 自行调优控制器的建议

由于自动驾驶系统与仿真车辆动力学均较为复杂，如在特定地图或车型下认为默认参数仍有改进空间，可按以下方向自行微调：

1. **调整仿真桥转向输出权重**：直接修改 [`carla_bridge/actor/ego_vehicle.py#L57-L58`](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/actor/ego_vehicle.py#L57-L58) 中的 `right_turn_ratio`（默认 `0.7`，即右转 70%）与 `left_turn_ratio`（默认 `0.85`，即左转 85%），抑制急弯过冲。
2. **微调控制参数配置**：结合实测日志修改 `control_conf.pb.txt` 中的 `matrix_q`、`matrix_r` 及油门/刹车标定表（注意 Dreamview 顶部车型应选择 `Mkz Example`，避免选 `Lincoln2017MKZ LGSVL` 导致默认配置被覆盖）。
3. **切换横纵向解耦控制器**：在 `control_conf.pb.txt` 中将 `active_controllers` 从 `MPC_CONTROLLER` 改为 `LAT_CONTROLLER` 与 `LON_CONTROLLER`（横向 LQR + 纵向双环 PID），以对比测试不同控制器的表现。
4. **参考或二次修改控制器源码**：可进一步对照 [apollo-8.0.0_control_opt](https://github.com/PhilWallace/apollo-8.0.0_control_opt) 中的 [`lat_controller.cc`](https://github.com/PhilWallace/apollo-8.0.0_control_opt/blob/main/modules/control/controller/lat_controller.cc)、[`lon_controller.cc`](https://github.com/PhilWallace/apollo-8.0.0_control_opt/blob/main/modules/control/controller/lon_controller.cc) 与 [`mpc_controller.cc`](https://github.com/PhilWallace/apollo-8.0.0_control_opt/blob/main/modules/control/controller/mpc_controller.cc) 进行代码级优化。

---

## 6. 后续方向与社区共建

在联合仿真环境下调出兼具舒适性与强跟踪鲁棒性的控制器具有一定挑战性，既受 Apollo 原生控制实现影响，也与 CARLA/OpenHUTB 车辆动力学模型特征密切相关。欢迎在实际测试后通过 Issue 或 Pull Request 分享你的调参结果与代码改进。
