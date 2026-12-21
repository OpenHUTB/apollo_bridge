# 常见问题与实战排障手册（Apollo v8.0.0 + CARLA 0.9.14 / OpenHUTB v2.10.x）

本文档汇总了在 **Ubuntu 22.04（x86_64）** 物理机上部署、编译并长时运行 **Apollo v8.0.0 + CARLA 0.9.14 / OpenHUTB v2.10.x + `apollo_bridge`** 过程中实测定位的 **21 个典型故障**，按阶段分类列出完整现象、根本原因与可直接执行的解决方法。

> 基础搭建请参阅 [入门与完整部署指南](GettingStarted.md)，OpenHUTB `v2.10.x` 专项适配与中继启动流程请参阅 [Apollo v8.0.0 与 OpenHUTB 适配指南](OpenHUTB_Apollo8.md)。

---

## 一、网络、镜像与环境部署类

### 1. `git clone`、`pip3 install` 报 `403` / `gnutls_handshake()` 或 CARLA 下载失败
- **现象 / 日志**：终端配置有代理时克隆仓库出现 `gnutls_handshake() failed` / `EOF`；下载早期 AWS S3 `CARLA_0.9.14.tar.gz` 返回 `403`；或在部分网络下 `./install.sh` 使用清华 PyPI 源返回 `403`。
- **根本原因**：本地代理对 HTTPS 长连接分片握手不稳定；CARLA 0.9.14 官方分发已迁移至 Backblaze B2；部分校园网/云环境对特定 PyPI 镜像限流。
- **解决方案**：
  1. Git/GitHub 直连取消代理变量（且不要在 `dev_start.sh` 盲目加 `-g cn`）：
     `env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY git clone --depth 1 --branch v8.0.0 https://github.com/ApolloAuto/apollo.git`
  2. CARLA 0.9.14 优先从 Backblaze B2 下载：`https://carla-releases.s3.us-east-005.backblazeb2.com/Linux/CARLA_0.9.14.tar.gz`；
  3. 清华 PyPI 返回 `403` 时回退官方源：`pip3 install -i https://pypi.org/simple loguru==0.7.0 networkx transforms3d==0.4.1`。

### 2. 官方 `dev_start.sh -f -y` 在地图/模型数据卷处失败或占满磁盘
- **现象 / 日志**：运行 `bash docker/scripts/dev_start.sh -f -y` 时在 `map_volume-sunnyvale_big_loop-latest` 等阶段超时或下载失败。
- **根本原因**：`dev_start.sh` 会强制拉取 2 个 Sunnyvale 地图卷和 8 个感知/音频模型卷；而与 `carla_bridge` 联合仿真直接使用自带的 `carla_town*` 地图和仿真真值，完全不需要这 10 个大体积数据卷。
- **解决方案**：直接拉取主开发镜像 `apolloauto/apollo:dev-x86_64-18.04-20221124_1708`，改用 [入门与完整部署指南 §3.2](GettingStarted.md) 中的等效 `docker run` 命令创建容器。

### 3. 全量编译 / GPU 编译报错、`OOM` 或磁盘爆满
- **现象 / 日志**：执行 `./apollo.sh build_gpu` 时，RTX 40 系列（`compute_89`）在 Apollo 8.0 默认 CUDA 11.1 下 nvcc 编译失败；或内存 14–16 GiB 机器出现 OOM Killer / `--disk_cache` 产生双份构建产物撑爆磁盘。
- **根本原因**：Apollo `v8.0.0` 容器内置 CUDA 11.1 不支持 Ada Lovelace 架构（`compute_89`），且全量目标（含感知模型与单测）体积巨大。
- **解决方案**：
  1. 保证物理内存 + Swap 合计 `>= 30 GiB`；
  2. 使用 [入门与完整部署指南 §3.4](GettingStarted.md) 中的 `--config=cpu --disk_cache= --jobs=6 --local_ram_resources=8192`，按需仅编译联合仿真所需的核心模块。

### 4. 启动原生 CARLA 0.9.14 报 `libomp.so.5: cannot open shared object file`
- **现象 / 日志**：解压官方 `CARLA_0.9.14.tar.gz` 后运行 `./CarlaUE4.sh` 立即退出并报缺少 `libomp.so.5`。
- **根本原因**：Ubuntu 22.04 默认未预装 OpenMP 5 运行时库 `libomp5`。
- **解决方案**：有 `sudo` 权限时安装 `sudo apt-get install -y libomp5`；无 `sudo` 权限时通过 `apt-get download libomp5-14 && dpkg-deb -x libomp5-14_*.deb extra_libs` 解压后将其目录前置写入 `LD_LIBRARY_PATH`（详见 [入门与完整部署指南 §5](GettingStarted.md)）。

### 5. 运行 `python3 main.py` 报 `No module named 'transforms3d'` 或 `'carla'`
- **现象 / 日志**：容器内执行 `python3 main.py` 时报缺少 `transforms3d`、`loguru`、`networkx` 或 `carla`。
- **根本原因**：
  1. `install.sh` 通过 `pip3 install -r requirements.txt` 将依赖安装在普通用户 `$HOME/.local/lib/python3.6/site-packages` 下，如果用默认的 `docker exec`（`root` 身份）启动会找不到普通用户包目录；
  2. 非交互式 `docker exec ... bash -c` 不会自动读取 `~/.bashrc` 里的 `PYTHONPATH`。
- **解决方案**：启动仿真桥时务必指定 `-u "$USER" -e HOME="/home/${USER}"`，并在启动命令中显式导出完整 `PYTHONPATH`（包含 `carla-0.9.14-py3.7-linux-x86_64.egg` 与 `/apollo/bazel-bin/cyber/python/internal`）。

---

## 二、控制器编译与运动行为类

### 6. 编译合入后的 `refined_controller` 报 `vehicle_config.pb.h: No such file or directory`
- **现象 / 日志**：替换 `refined_controller/` 下 3 个文件后编译 `//modules/control:libcontrol_component.so`，`mpc_controller.h` 第 29 行编译失败。
- **根本原因**：`carla_bridge/refined_controller/mpc_controller.h` 第 29 行沿用了早期 Apollo 的头文件旧路径 `#include "modules/common/configs/proto/vehicle_config.pb.h"`，在 Apollo `v8.0.0` 中已迁移至 `modules/common_msgs/config_msgs/`。
- **解决方案**：将 `<WORKDIR>/apollo/modules/control/controller/mpc_controller.h` 第 29 行修改为 `#include "modules/common_msgs/config_msgs/vehicle_config.pb.h"` 后重编控制组件。

### 7. 下发路由后 Control 一直锁死在 `throttle=0, brake=50`，车完全不动
- **现象 / 日志**：路线已生成、Planning 已发布轨迹，但 `/apollo/control` 一直输出 `throttle = 0`、`brake = 50`，日志提示 `estop for empty planning trajectory`。
- **根本原因**：Apollo `control_conf.proto` 默认 `enable_persistent_estop = true`。只要在等待路由的初期出现过空轨迹，`ControlComponent` 内部 `estop_` 就会永久锁死为 `true`，之后即使出现合法轨迹也不会自动解除。
- **解决方案**：在 `<WORKDIR>/apollo/modules/control/conf/control_conf.pb.txt` 中加入 `enable_persistent_estop: false`（并注意 Dreamview 中不要选择自带旧配置覆盖该文件的 `Lincoln2017MKZ LGSVL` 车型）。

### 8. 待命态（未下发路线）或到站停车后，车辆以 `throttle=15.70%` 缓慢向前蠕行
- **现象 / 日志**：无导航路线（Planning `not_ready=True`）或已到达终点后，`Control` 依然输出 `throttle=15.70, brake=0.00`，导致自车以 `0.3~0.8 m/s` 缓慢向前滑行甚至撞入路口。
- **根本原因**：
  1. `refined_controller/control_conf.pb.txt` 的 `mpc_controller_conf.calibration_table` 在 `speed: 0.0` 处直接从 `(acceleration: -0.48, command: -2.82)` 跨跳至 `(acceleration: 0.09, command: 30.06)`。原有的 `standstill_acceleration: -0.3` 线性插值后落在正区间（`+7.56`），被 `vehicle_param_.throttle_deadzone()`（`15.7`）钳位为 `15.7%` 正油门（真实车轮死区内不动，CARLA 仿真车会直接起步）；
  2. Planning 在 `not_ready=True` 时发布的 30 点静态轨 `trajectory_type` 为 `UNKNOWN (0)`，绕过了 `mpc_controller.cc` 仅针对 `NORMAL` 轨迹的停驻保护。
- **解决方案**（详见 [入门与完整部署指南 §4.1](GettingStarted.md)）：
  1. 将 `mpc_controller_conf` 中的 `standstill_acceleration` 改为 `-1.0`；
  2. 在 `control_component.cc` 中增加 `local_view_.trajectory().decision().main_decision().has_not_ready()` 制动判断并重编 `libcontrol_component.so`。

---

## 三、Dreamview、模块启停与选点下发类

### 9. 网页端 `Module Controller` 点开关拉不起模块，或启动报 `libc10.so not found`
- **现象 / 日志**：在 Dreamview 左侧点击打开 `Planning` / `Prediction` 等开关后立即自动弹回关闭；或命令行 `cmd1 & cmd2 &` 启动后台模块时 `data/log/` 报错 `libc10.so: cannot open shared object file` / `CYBER_PATH not set`。
- **根本原因**：
  1. Bash 中 `source setup.bash && cmd1 & cmd2 &` 的 `&` 优先级低于 `&&`，`cmd2` 及之后进程未继承环境；
  2. `./scripts/dreamview.sh` 启动时会再次 `source apollo.bashrc`，在检测到 NVIDIA GPU 的主机上强制把 `/usr/local/libtorch_gpu/lib` 前置到 `LD_LIBRARY_PATH`，与 `--config=cpu` 编译的二进制冲突。
- **解决方案**：按 [入门与完整部署指南 §6.1](GettingStarted.md) 第 1 步，在 `source /apollo/scripts/apollo_base.sh` 之后显式执行 `export LD_LIBRARY_PATH="/usr/local/libtorch_cpu/lib:${LD_LIBRARY_PATH}"`，然后直接调用 shell 函数 `start monitor && start dreamview`。

### 10. 切换顶部地图/车型后车辆不走，或提示 `You haven't selected a vehicle yet!`
- **现象 / 日志**：原本模块已开启，在 Dreamview 顶部切换了一次地图（例如刷新地图切到 `Carla Town04` 再切回 `Carla Town01`）或切换模式/车型后，点 `Send Routing Request` 车没反应；或者选中 `Lincoln2017MKZ LGSVL` 后出现 `brake=50` 锁死。
- **根本原因**：
  1. Dreamview 后端 `HMIWorker::ChangeMap` / `ChangeVehicle` / `ChangeMode` 在切换时会调用 `ResetMode()` 自动停掉全部后台模块；
  2. `modules/calibration/data/Lincoln2017MKZ_LGSVL/` 目录自带有未调优、未关闭 `enable_persistent_estop` 的 `control_conf.pb.txt`，选中该车型会覆盖全局控制配置。
- **解决方案**：固定使用 **`Carla Bridge` \| `Mkz Example` \| `Carla Town01`**；若中途不小心切过顶部下拉框，切回上述三项后，直接在左侧 **`Module Controller`** 把 5 个模块开关重新点亮即可。

### 11. Dreamview 弹出红框 `Storytelling triggers safe mode:` 及 `System fault. Auto disengage.`
- **现象 / 日志**：Dreamview 顶部右侧长期弹出红色告警 `Storytelling triggers safe mode:`，且 `monitor` 日志出现 `System fault. Auto disengage.`。
- **根本原因**：`carla_bridge` 默认向 `/apollo/canbus/chassis` 上报 `COMPLETE_AUTO_DRIVE`，触发 `FunctionalSafetyMonitor::CheckSafety()` 检查当前 HMI 模式下的所有模块；由于 `hmi_mode.proto` 默认 `required_for_safety: true`，在 `Mkz Standard Debug` 模式下任何未启动的实车模块（`Storytelling`、`Camera`、`Canbus`、`Velodyne`、`GPS` 等）都会触发安全模式停机。
- **解决方案**：按照 [入门与完整部署指南 §4.2](GettingStarted.md) 创建精简的 5 模块模式 `/apollo/modules/dreamview/conf/hmi_modes/carla_bridge.pb.txt`，并在 Dreamview 中切换至 **`Carla Bridge`** 模式并打开全部 5 个开关。

### 12. 车辆前方出现白色带 X 的 `STOP` 墙 + 橙色沙漏，仪表盘显示 `Brake 50%`
- **现象 / 日志**：仿真正常启动后，Dreamview 中蓝色自车前出现白色 `STOP` 网格墙与橙色沙漏图标，车速 `0 km/h`。
- **根本原因**：这是 **尚未下发路由时的正常待命画面**。未收到有效路由时 Planning 发布 `not_ready`（Dreamview `UpdateMainStopDecision` 据此在自车位置渲染 `STOP_REASON_NOT_READY` 沙漏墙），同时 `Control` 依第 8 条补丁输出 `brake = 50%` 防止漂移。
- **解决方案**：无需特殊处理，确认处于 `Carla Bridge` 模式且 5 个模块开启后，通过 `Tasks → Default Routings` 或 `Route Editing` 下发合法终点，沙漏会自动清除并起步。

### 13. 在 `Route Editing` 选终点后点 `Send Routing Request` 车不走
- **现象 / 日志**：点击 `Send Routing Request` 后无路由线出现，查看 `data/log/dreamview.INFO` 可见：
  - `Expected lane ... to be CITY_DRIVING, but was SHOULDER`
  - `Selected point cannot be a routing point.`
  - `Failed to prepare a routing request with heading: ... cannot locate start point on map.`
- **根本原因**：在地图上点偏到边缘白色路肩（`SHOULDER`）、对向车道，或者误点 `Set Start Point` 改变了起点朝向导致与道路航向角偏差过大。
- **解决方案**：
  1. 推荐直接使用预置文件 `default_end_way_point.txt`，在左侧 **`Tasks → Default Routings`** 一键下发；
  2. 手动 `Route Editing` 时**千万不要点 `Set Start Point`**，只点 **`Add Point of Interest`**，放大地图并在自车前方**右侧正常行车道（绿色中心线内）**左键单击设置终点后再发送请求。

---

## 四、CARLA 仿真稳定与运维安全类

### 14. 容器内执行 `pkill -f` 误杀宿主机脚本或终端进程
- **现象 / 日志**：若容器通过 Apollo 原生 `dev_start.sh` 等开启了 `--pid=host`，在容器内用 `pkill -f "python3 main.py"` 等模糊命令清进程时，会把宿主机上同关键字的任务/脚本一并杀掉。
- **根本原因**：开启 `--pid=host` 后容器与宿主机共用同一套 PID 命名空间。
- **解决方案**：[入门与完整部署指南 §3.2](GettingStarted.md) 推荐的 `docker run` 默认已移除 `--pid=host`；如在 `--pid=host` 容器内操作，严禁使用模糊 `pkill -f`，停进程时先通过 `ps -eo pid,args | grep ...` 精准查出目标 PID，再执行 `kill <PID>`。

### 15. `SIGTERM` 强杀仿真桥后再重连或休眠唤醒后 CARLA `Signal 11` 崩溃，或 `get_actors()` 为空
- **现象 / 日志**：
  1. 用 `SIGTERM`/`SIGKILL` 杀掉运行中的 `carla_bridge` 后再次启动 `main.py`，或宿主机休眠唤醒后连接，CARLA 在 `load_world('Town01')` 瞬间段错误崩溃；
  2. 独立 Python 脚本连上 CARLA 调用 `world.get_actors()` 返回 `[]`。
- **根本原因**：
  1. `SIGTERM` 未触发 `main.py` 的 `finally:` 清理逻辑，上一轮开启的 `synchronous_mode` 与 GPU 传感器尚挂在 CARLA 内存中时二次 `load_world` 易引发 UE4 崩溃；
  2. 新建 `carla.Client` 尚未等待一帧世界快照同步。
- **解决方案**：停止 `carla_bridge` 先发 `kill -INT <PID>`（触发清理同步模式与传感器）；若已异常崩溃，连同 CARLA 一起成对重启。外部脚本读取 Actor 前先调用 `world.wait_for_tick(5.0)`。

### 16. 行车约 30 秒后 CARLA 窗口突然闪退，报 `NVRM Xid 31` / `VK_ERROR_DEVICE_LOST`
- **现象 / 日志**：仿真开始行驶约 31–33 秒后 CARLA 3D 窗口直接闪退，`carla_0.9.14.log` 报：
  `VulkanRHI::vkDeviceWaitIdle(Device) failed, VkResult=-4 ... VK_ERROR_DEVICE_LOST` 与 `Signal 11`；
  系统内核日志（`journalctl -k`）在崩溃前 1 秒出现：
  `NVRM: Xid (PCI:0000:01:00): 31 ... ENGINE GRAPHICS GPC2 GPCCLIENT_PROP_0 faulted @ 0x0_00004000. Fault is of type FAULT_PDE`。
- **根本原因**：部分新版 NVIDIA 驱动（如 `595.xx`）在 AMD+NVIDIA 双显卡笔记本的 Ubuntu Wayland / Xwayland PRIME 环境下运行 CARLA 0.9.14（UE4 4.26 Vulkan）时存在显存页面映射缺陷（即使调低相机分辨率与帧率仍会在行车约 30 秒后复现）。
- **解决方案**：
  1. **双显卡推荐（保留 3D 窗口）**：去掉 `__NV_PRIME_RENDER_OFFLOAD=1` 与 `-prefernvidia`，设置 `VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.x86_64.json`，改由 AMD Radeon 核显（RADV Vulkan）跑 CARLA 窗口（实测 62 秒连续行驶 200 米零故障、定位稳定 ~10.3 Hz）；
  2. **无头模式备选**：若机器无核显或不需桌面 3D 窗口，可在 CARLA 启动参数中使用 `-RenderOffScreen`，通过 Dreamview 观察车辆与相机画面。

---

## 五、OpenHUTB v2.10.x 适配专属问题

### 17. 连接 OpenHUTB `v2.10.x` 报 `Version mismatch` / `std::bad_alloc`，或 `hutb-*.whl` 无法在容器内安装
- **现象 / 日志**：容器内 Python `3.6.9` 使用旧版 `carla-0.9.14-py3.7-linux-x86_64.egg` 连接 OpenHUTB `v2.10.1` 立即报 `Client API version = 0.9.14` / `Simulator API version = 3826207bc-dirty` 并触发 `terminate called after throwing an instance of 'std::bad_alloc'`；同时官方提供的 `hutb-2.10.1-cp310-cp310-linux_x86_64.whl` 仅支持 Python `3.10`。
- **根本原因**：OpenHUTB `v2.10.x` 已升级至 CARLA `0.9.16` 协议及扩展 API，必须与匹配的 `hutb` 客户端配对，且其 `cp310` wheel 与 Apollo `v8.0.0` 容器的 `cyber_py3`（Python `3.6.9`）ABI 不同。
- **解决方案**：采用宿主机 Python `3.10` 虚拟环境 + 容器内 TCP Relay 模式：容器内运行 `cyber_relay.py`，宿主机虚拟环境安装 `carla_bridge/requirements_openhutb.txt`（含 `msgpack>=1.0.0`）与 `--no-deps` 安装 `hutb-*.whl` 后使用 `--relay` 参数启动 `carla_bridge/main.py`（注意宿主机 `PYTHONPATH` 需指向实际的宿主机 `bazel-bin` 目录，避免 `<WORKDIR>/apollo/bazel-bin` 绝对软链接失效；详见 [Apollo v8.0.0 与 OpenHUTB 适配指南](OpenHUTB_Apollo8.md)）。

### 18. 启动 OpenHUTB `CarlaUE4.sh` 缺少 `libc++.so.1` / `libc++abi.so.1`，或卡在 `"Choose Vehicle"` 弹窗无 RPC 响应
- **现象 / 日志**：Ubuntu 22.04 直接启动 `CarlaUE4.sh` 报找不到 `libomp.so.5`、`libc++.so.1`、`libc++abi.so.1` 或 `libunwind.so.1`；启动后端口 `2000` 虽处于监听状态，但桌面弹出 `"Choose Vehicle"` 对话框并导致 `carla.Client` 连接超时（部分系统若默认 `$HOME/Documents` 权限受限也会导致设置无法读取）。
- **根本原因**：OpenHUTB 二进制依赖 LLVM-14 C++ 运行库；此外 OpenHUTB 默认未指定 AirSim `SimMode` 时会在主线程阻塞等待用户弹窗选择载体类型。
- **解决方案**：安装或无 `sudo` 解包 `libomp5-14`、`libc++1-14`、`libc++abi1-14`、`libunwind-14` 并加入 `LD_LIBRARY_PATH`；在 `$HOME/Documents/AirSim/settings.json`（或通过独立 `HOME=<WORKDIR>/airsim_home`）写入 `"SettingsVersion": 1.2` 与 `"SimMode": "Multirotor"` 自动跳过弹窗。仅在使用纯车辆模式时选择 `"SimMode": "Car"`。

### 19. OpenHUTB 3D 窗口画面始终卡在半空中的静止载体，不随 Apollo 自车移动
- **现象 / 日志**：Dreamview 中自车已正常行驶几十米，前视相机也有变化，但 OpenHUTB 桌面窗口始终停留在高空斜视一辆静止载体（如黑色 `PhysXCar` 或原地悬停无人机）的视角。
- **根本原因**：OpenHUTB 默认 `GameMode` 为 `/Script/AirSim.SimWorldGameMode`，其为兼容 AirSim 输入刻意不接管 CARLA `SpectatorPawn`，导致 `ego_vehicle.py` 更新观察者位姿不会反映到主视口。
- **解决方案**：
  1. **推荐（保留默认无人机空地协同模式）**：在 `AirSim/settings.json` 中使用 `SimMode: "Multirotor"`，启动 `carla_bridge/main.py` 时不传 `--game-mode CARLA`，改为附加 **`--drone-follow`**（默认在自车后方 `10 m`、上方 `10 m` 处实时跟随）。仿真桥会自动连接 AirSim `:41451` 端口驱动 `airsim.drone` 跟踪 Apollo 自车，从而让 OpenHUTB 默认无人机 3D 视口与机载俯视相机同步跟随车辆移动；
  2. **备选（纯 CARLA 追尾模式）**：若不需要无人机，可在启动 `carla_bridge/main.py` 时附带 `--game-mode CARLA`（或在 `town` 后传 `Town01?GAME=CARLA`），通过 `load_world("...?GAME=CARLA")` 切换至纯 `CarlaGameMode` 恢复第三人称追尾视角。

若仍不跟随，检查 `carla.synchronous_mode: True` 和 `carla.passive: False`，以及 AirSim 主机和端口（默认 `127.0.0.1:41451`）。确保场景内只有一个 `airsim.drone`，并检查日志是否出现 `AirSim drone follower connected`。详见 [固定起点和跟随模式说明](OpenHUTB_Apollo8.md)。

### 20. Dreamview 长期停留在 `Please send car initial position and map data.`，左侧菜单置灰
- **现象 / 日志**：即使 `cyber_channel` 已确认持续输出 `/apollo/localization/pose` 与 `/apollo/canbus/chassis`，新打开或强制刷新 Dreamview 后仍只显示大 Logo 与 `Please send car initial position and map data.`，`Layer Menu` 与 `Route Editing` 不可点。
- **根本原因**：仓库 `carla_town*` 地图的 `signal` 元素缺少 `subsignal` 字段，而 Apollo `v8.0.0` Dreamview 默认 `showMapSignal: true`，渲染红绿灯时在 `traffic_signals.js` 抛出空值异常，阻断了 `STORE.setInitializationStatus(true)` 执行。
- **解决方案**：将 `<WORKDIR>/apollo/modules/dreamview/frontend/dist/parameters.json` 中的 `"showMapSignal":{"default":true,"menuId":"mapSignal"}` 改为 `false`，然后在浏览器按 `Ctrl + Shift + R` 强制刷新。

### 21. 高负载下 GPU 相机话题断流，或重连同名 `?GAME=CARLA` 地图时模拟器段错误崩溃
- **现象 / 日志**：开启 AMD 核显 RADV 或低配渲染跑双路相机时，`sensor.py` 偶发因 GPU 图像晚到几个毫秒被旧版严格帧号比对丢弃导致相机帧率跌零；或已加载 `Town01?GAME=CARLA` 后重启 `carla_bridge` 若再次触发 `load_world`，OpenHUTB 抛出 `Signal 11` 闪退。
- **根本原因**：旧版 `_update_synchronous_sensor` 仅接受完全等于当前步 `frame` 的图像；而 OpenHUTB 对已经处于 `Town01` 的实例再次 `load_world("Town01?GAME=CARLA")` 容易在场景重建阶段段错误。
- **解决方案**：当前 `sensor/sensor.py` 已改为保留并发布最新 `<= frame` 帧以消除低频相机断流，`main.py` 已在地图匹配前自动剥离 `?GAME=` 查询串（同名地图安全跳过重复 `load_world`，仅在确需重置时加 `--reload-world`）。

---

> 如在 **Windows 11 + WSL2** 环境下复现遇到编译掉线或 FastRTPS 跨进程问题，请参阅 [WSL2 复现与评审记录](PR3_reproduction_review.md)；更多实机对比效果请参阅 [实机截图与演示效果](videos.md)。
