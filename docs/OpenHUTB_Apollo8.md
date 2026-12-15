# Apollo v8.0.0 与 OpenHUTB v2.10.x 仿真桥适配指南

本文档记录 `OpenHUTB/apollo_bridge` 在 **原生 Ubuntu 22.04（x86_64）** 物理机上将 **Apollo `v8.0.0`** 接入 **OpenHUTB `v2.10.1`**（内部版本号 `3826207bc-dirty`）的完整适配方案、核心代码改造、标准启动流程与端到端闭环实测指标。

> CARLA `0.9.14` 与 Apollo `v8.0.0` 的基础编译和控制器补丁细节请先参阅 [入门与完整部署指南](GettingStarted.md)；更多排障条目请参阅 [常见问题与排障手册 §五](Troubleshooting.md)。

---

## 1. 适配背景与核心难点

相比 CARLA `0.9.14`，接入 OpenHUTB `v2.10.x` 存在以下关键兼容差异：

1. **模拟器通信协议不兼容（`std::bad_alloc`）**：OpenHUTB 自 `v2.2` 起已同步至 **CARLA `0.9.16` 协议**并包含扩展接口。沿用仓库原 `carla-0.9.14-py3.7-linux-x86_64.egg` 连接 `v2.10.1` 会在 `get_world()` 阶段触发 `Client API version = 0.9.14` / `Simulator API version = 3826207bc-dirty` 版本不匹配并抛出 C++ `std::bad_alloc` 崩溃。
2. **Python 版本跨代（`3.10` vs `3.6.9`）**：OpenHUTB `v2.10.1` 官方 Linux 发行包内置客户端 wheel 为 Python `3.10`（`hutb-2.10.1-cp310-cp310-linux_x86_64.whl`），而 Apollo `v8.0.0` 容器默认 Python 为 `3.6.9`，且 CyberRT Python 封装（`cyber_py3` / `_cyber_wrapper.so`）绑定在 `3.6.9` ABI 下，无法直接在同一解释器内同时加载两个版本扩展。
3. **默认 GameMode 与阻塞弹窗差异**：OpenHUTB 默认启用 AirSim 的 `/Script/AirSim.SimWorldGameMode`，若未配置 `SimMode` 会弹出阻塞式 `"Choose Vehicle"` 对话框卡死 `:2000` RPC；同时该模式下 CARLA `SpectatorPawn` 不会被接管，导致 3D 窗口画面停留在静态 SUV 上而不随 Apollo 自车移动。

---

## 2. 跨 Python 版本 TCP CyberRT Relay 架构

为在不修改或重编 Apollo `v8.0.0` 容器内置 Python `3.6.9` 与 `cyber_py3` 二进制的前提下直接复用 OpenHUTB 官方 Python `3.10` 客户端，`carla_bridge` 新增了轻量级 **TCP CyberRT Relay** 模式：

```mermaid
flowchart LR
  UE["OpenHUTB v2.10.1 (:2000 Town01?GAME=CARLA)"] <-->|"CARLA 0.9.16 / OpenHUTB API"| Bridge["宿主机 Python 3.10: carla_bridge/main.py --relay (hutb wheel + *_pb2.py)"]
  Bridge -->|"TCP 127.0.0.1:20005 MSG_WRITE (Protobuf bytes)"| Relay["Apollo 容器 Python 3.6.9: cyber_relay.py (_RawBytesMessage + cyber_py3)"]
  Relay -->|"TCP MSG_READER_DATA (/apollo/control)"| Bridge
  Relay <-->|"CyberRT SHM / UDP"| Apollo["Apollo v8.0.0 模块与 Dreamview (:8888)"]
```

- **帧协议与低延迟**：[relay_protocol.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/relay_protocol.py) 使用 5 字节定长二进制帧头（`!BI`：1 字节消息类型 + 4 字节负载长度）并开启 `TCP_NODELAY`，支持 `MSG_REGISTER_WRITER`、`MSG_REGISTER_READER`、`MSG_WRITE`、`MSG_READER_DATA`、`MSG_PING` / `MSG_PONG`。
- **零反序列化直写**：Apollo 生成的纯 Python `*_pb2.py` 可跨 Python `3.10` 与 `3.6.9` 通用。宿主机 [relay_client.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/relay_client.py) 序列化传感器/定位消息直接通过 TCP 发送；容器侧 [cyber_relay.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/cyber_relay.py) 通过 `_RawBytesMessage` 直接向 `cyber_py3` 写入原始字节并自动在断线重连后重绑 `/apollo/control` Reader。
- **完全向后兼容**：当 `settings.yaml` 保持 `cyber_relay.enabled: False` 且未传 `--relay` / `CYBER_RELAY_HOST` 时，[node.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/node.py) 保持原生容器内 `cyber_py3` 直连行为，不影响既有 CARLA `0.9.14` 流程。

---

## 3. 核心代码改动与缺陷修复清单

| 模块 / 文件 | 改动与修复内容 |
| :--- | :--- |
| [relay_protocol.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/relay_protocol.py) / [relay_client.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/relay_client.py) / [cyber_relay.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/cyber_relay.py) | 新增跨 Python 版本 TCP CyberRT 中继协议、宿主机客户端与容器侧持久化转发服务 |
| [drone_follower.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/drone_follower.py) | 新增轻量级纯 Python MsgPack-RPC AirSim 客户端与 `AirSimDroneFollower`，自动标定 CARLA ↔ AirSim NED 坐标偏移并控制默认 `airsim.drone` 实时跟踪 Apollo 自车（支持 `pose` / `flight` 双模式） |
| [requirements_openhutb.txt](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/requirements_openhutb.txt) | 声明宿主机 Python 3.10 虚拟环境所需的 `numpy==1.26.4`、`opencv-python-headless`、`protobuf==3.20.3`、`msgpack>=1.0.0` 等依赖 |
| [main.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/main.py) | 修复 `.daemo = True` 拼写错误为 `.daemon = True`；修复 `finally:` 判空与 `3.0s` 异常断连超时；新增 `--config`、`--host`、`--port`、`--town`、`--game-mode`、`--reload-world`、`--objects-file`、`--relay`、`--drone-follow`、`--drone-mode`、`--drone-back`、`--drone-height`、`--drone-pitch` 等参数及 `_map_name_matches` 地图匹配逻辑 |
| [settings.yaml](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/config/settings.yaml) | 新增 `game_mode: ''`、`cyber_relay` 与 `drone_follow`（默认均 `enabled: False` 保持向后兼容）配置段 |
| [object_sensor.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/object_sensor.py) | 显式忽略 `airsim` / `drone` Actor，避免跟踪无人机进入 `/apollo/perception/obstacles` 干扰规控 |
| [carla_town10hd/default_end_way_point.txt](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/map/carla_town10hd/default_end_way_point.txt) | 新增 `Town10HD` 3 个通过 Dreamview `CheckRoutingPoint` 校验的预设路由终点 |
| [node.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/node.py) | 统一封装原生 `cyber_py3` 与 TCP Relay 双模式，并将 `destroy()` 内误调的 `self.shutdown()` 修正为 `CyberNode.shutdown(self)` |
| [sensor.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/sensor.py) / [gnss.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/gnss.py) / [imu.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/imu.py) | 改用 `self.node.get_time()` 解除对 `cyber_time` 的强耦合；修复 `_update_synchronous_sensor` 在 GPU 相机渲染慢于仿真步长时丢弃滞后帧导致低频相机断流的问题 |
| [camera.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/camera.py) / [lidar.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/sensor/lidar.py) | `.tostring()` → `.tobytes()`、`numpy.bool` → `bool`、`numpy.fromstring(bytes(...))` → `numpy.frombuffer(...).copy()`，兼容 NumPy `1.26` |
| [traffic.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/actor/traffic.py) / [actor_factory.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/actor_factory.py) / [carla_spawn_objects.py](https://github.com/OpenHUTB/apollo_bridge/blob/master/carla_bridge/core/carla_spawn_objects.py) | 修复 `traffic.py` 导入路径及 `light_waypoint is None` 判空；为 `world.get_actor()` 增加空指针保护；支持 `--objects-file` 传入与退出轮询保护 |

---

## 4. 环境准备与关键配置

### 4.1 磁盘空间与 OpenHUTB 获取

OpenHUTB `v2.10.1` Linux 压缩包约 `21 GiB`，解压后约 **`44 GiB`**。下载前请先用 `df -h` 确认目标分区余量充足（建议放到大容量分区目录 `<OPENHUTB_DIR>`）：

- 发布主页：`https://github.com/OpenHUTB/hutb/releases`
- Linux 官方一键下载脚本：`env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY curl -fsSL -o dl.sh https://openhutb.github.io/dl.sh`

### 4.2 安装 Ubuntu 22.04 缺失共享库

OpenHUTB `v2.10.1` 运行依赖 `libomp.so.5`、`libc++.so.1`、`libc++abi.so.1` 与 `libunwind.so.1`：

```bash
# 方式一（有 sudo 权限）
sudo apt-get update && sudo apt-get install -y libomp5 libc++1 libc++abi1 libunwind-14

# 方式二（无 sudo 权限本地解包至 <WORKDIR>/extra_libs）
mkdir -p <WORKDIR>/extra_libs && cd /tmp
apt-get download libomp5-14 libc++1-14 libc++abi1-14 libunwind-14
for deb in libomp5-14_*.deb libc++1-14_*.deb libc++abi1-14_*.deb libunwind-14_*.deb; do
  dpkg-deb -x "$deb" <WORKDIR>/extra_libs
done
```

### 4.3 配置 AirSim `settings.json`（支持默认无人机跟踪或纯 CARLA 模式）

在启动 OpenHUTB 前配置 `Documents/AirSim/settings.json`（若当前用户 `$HOME/Documents` 权限受限，可通过独立环境变量 `HOME=<WORKDIR>/airsim_home` 隔离）：

**推荐：保留默认无人机模式（`Multirotor`，用于空地协同跟踪 Apollo 自车）：**

```json
{
  "SeeDocsAt": "https://github.com/Microsoft/AirSim/blob/main/docs/settings.md",
  "SettingsVersion": 1.2,
  "SimMode": "Multirotor",
  "Vehicles": {
    "SimpleFlight": {
      "VehicleType": "SimpleFlight",
      "AutoCreate": true,
      "Cameras": {
        "0": {
          "CaptureSettings": [
            { "ImageType": 0, "Width": 640, "Height": 360 }
          ],
          "X": 0.5, "Y": 0.0, "Z": 0.1,
          "Pitch": -30.0, "Roll": 0.0, "Yaw": 0.0
        }
      }
    }
  }
}
```

**备选：纯地面车辆模式（配合 `--game-mode CARLA`）：**

```json
{
  "SeeDocsAt": "https://github.com/Microsoft/AirSim/blob/main/docs/settings.md",
  "SettingsVersion": 1.2,
  "SimMode": "Car"
}
```

### 4.4 建立宿主机 Python 3.10 虚拟环境

```bash
python3 -m venv <WORKDIR>/openhutb_venv
source <WORKDIR>/openhutb_venv/bin/activate
pip install -r <WORKDIR>/apollo_bridge/carla_bridge/requirements_openhutb.txt
pip install --no-deps <OPENHUTB_DIR>/PythonAPI/carla/dist/hutb-2.10.1-cp310-cp310-linux_x86_64.whl
```

### 4.5 Dreamview 地图信号默认显示开关适配

仓库内置 `carla_town*` 地图的 `signal` 元素不包含 `subsignal` 字段，Apollo `v8.0.0` Dreamview 默认 `showMapSignal: true` 会在 `traffic_signals.js` 触发异常，使页面持续停留在 `"Please send car initial position and map data."`。在 `<WORKDIR>/apollo/modules/dreamview/frontend/dist/parameters.json` 中将 `"showMapSignal":{"default":true,"menuId":"mapSignal"}` 改为 `false`，刷新浏览器（`Ctrl + Shift + R`）即可正常渲染 3D 地图并解锁 `Route Editing`。

---

## 5. 四步标准启动流程（SOP）

以下假设容器名为 `apollo_dev_<USER>`，代码已同步至 `<WORKDIR>/apollo/modules/carla_bridge`（`config/objects.json` 可按需调低相机分辨率如 `640x480`、`sensor_tick: 0.2`）：

1. **容器内启动 Monitor 与 Dreamview（强制使用 `libtorch_cpu`）**：
   ```bash
   docker exec -u "$USER" -e HOME="/home/${USER}" -e USER="$USER" "apollo_dev_${USER}" bash -c '
     cd /apollo && source /apollo/scripts/apollo_base.sh
     export LD_LIBRARY_PATH="/usr/local/libtorch_cpu/lib:${LD_LIBRARY_PATH}"
     start monitor && start dreamview
   '
   ```
2. **容器内启动 CyberRT TCP Relay**：
   ```bash
   docker exec -d -u "$USER" -e HOME="/home/${USER}" -e USER="$USER" "apollo_dev_${USER}" bash -c '
     cd /apollo/modules/carla_bridge && source /apollo/cyber/setup.bash
     export LD_LIBRARY_PATH="/usr/local/libtorch_cpu/lib:${LD_LIBRARY_PATH}"
     export PYTHONPATH="/apollo/cyber:/apollo/cyber/python:/apollo:/apollo/modules:/apollo/bazel-bin:/apollo/bazel-bin/cyber/python/internal"
     exec python3 -u cyber_relay.py --host 127.0.0.1 --port 20005 > /apollo/data/log/cyber_relay.log 2>&1
   '
   ```
3. **宿主机启动 OpenHUTB（双显卡推荐 AMD RADV Vulkan 规避 NVIDIA `Xid 31`）**：
   ```bash
   XAUTH=$(ls /run/user/$(id -u)/.mutter-Xwaylandauth.* 2>/dev/null | head -n 1)
   DISPLAY="${DISPLAY:-:0}" XAUTHORITY="$XAUTH" \
   VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.x86_64.json \
   LD_LIBRARY_PATH="<WORKDIR>/extra_libs/usr/lib/x86_64-linux-gnu:<WORKDIR>/extra_libs/usr/lib/llvm-14/lib:${LD_LIBRARY_PATH:-}" \
   <OPENHUTB_DIR>/CarlaUE4.sh -nosound -windowed -ResX=960 -ResY=540 -quality-level=Low -carla-rpc-port=2000
   ```
4. **宿主机 Python 3.10 启动 `carla_bridge`**：
   > 若 `<WORKDIR>/apollo/bazel-bin` 为指向容器内 `/apollo/.cache/...` 的绝对软链接，宿主机侧请将 `PYTHONPATH` 中的 `bazel-bin` 解析为宿主机实际缓存路径（`<WORKDIR>/apollo/.cache/bazel/<hash>/execroot/apollo/bazel-out/k8-fastbuild/bin`），否则宿主机 Python 将报 `ModuleNotFoundError: No module named 'cyber.proto.clock_pb2'`。

   **推荐方式 A：默认 `Town10HD` 地图 + 默认 `Multirotor` 无人机空地协同跟踪（`--drone-follow`）**：
   ```bash
   BAZEL_BIN=$(find <WORKDIR>/apollo/.cache/bazel -path "*/execroot/apollo/bazel-out/k8-fastbuild/bin" -maxdepth 6 | head -n 1)
   PYTHONPATH=<WORKDIR>/apollo_bridge:<WORKDIR>/apollo/modules:<WORKDIR>/apollo:${BAZEL_BIN} \
   <WORKDIR>/openhutb_venv/bin/python -u <WORKDIR>/apollo_bridge/carla_bridge/main.py \
     --host 127.0.0.1 --port 2000 --town Town10HD \
     --relay --relay-host 127.0.0.1 --relay-port 20005 --drone-follow \
     --objects-file <WORKDIR>/apollo/modules/carla_bridge/config/objects.json
   ```
   随后在浏览器访问 `http://localhost:8888/`，选择 **`Carla Bridge` | `Mkz Example` | `Carla Town10hd`**（使用默认 `Town10HD` 时请同步将 `global_flagfile.txt` 末尾设为 `--map_dir=/apollo/modules/map/data/carla_town10hd`），开启 5 个核心模块（`Routing`、`Prediction`、`Planning`、`Control`、`Storytelling`），在 `Route Editing` 或 `Tasks → Default Routing` 下发预设终点即可。

   **方式 B：切为纯 CARLA 第三人称追尾视角（`Town01?GAME=CARLA`）**：
   ```bash
   PYTHONPATH=<WORKDIR>/apollo_bridge:<WORKDIR>/apollo/modules:<WORKDIR>/apollo:${BAZEL_BIN} \
   <WORKDIR>/openhutb_venv/bin/python -u <WORKDIR>/apollo_bridge/carla_bridge/main.py \
     --host 127.0.0.1 --port 2000 --town Town01 --game-mode CARLA \
     --relay --relay-host 127.0.0.1 --relay-port 20005 \
     --objects-file <WORKDIR>/apollo/modules/carla_bridge/config/objects.json
   ```
   随后在 Dreamview 选择 **`Carla Bridge` | `Mkz Example` | `Carla Town01`** 即可。

---

## 6. 原生 Ubuntu 22.04 实机闭环验收数据与截图

在 `Town01?GAME=CARLA` 与 `Carla Bridge | Mkz Example | Carla Town01` 配置下，实测完成全套验收：

| 验收项目 | 实测关键指标 |
| :--- | :--- |
| **无路由待命零蠕动** | 静止漂移 `0.0000 m`，车速 `0.0000 m/s`，`Control` 稳定保持 `brake = 50%`，无安全模式告警 |
| **62.36 秒长时闭环压测** | 由 `(307.398, -199.061)` 行驶至 `(339.293, -88.185)`，累计路径 `134.34 m`（净位移 `115.37 m`），最高车速 `13.55 m/s`，最大油门 `78.81%`，`/apollo/localization/pose` `13.01 Hz`（`811` 帧），`/apollo/sensor/lidar128/compensator/PointCloud2` `13.01 Hz`（`811` 帧），`/apollo/sensor/camera/front_6mm/image/compressed` `3.24 Hz`（`202` 帧），`/apollo/control` `6263` 条，`estop_after_route = False`，零 `Xid 31` 崩溃 |
| **72.0 秒四画面闭环演示** | 前 5 秒待命漂移 `0.0 m`，从 `(339.296, -183.888)` 出发完成 90° 左转驶向 `Town01 North Road`（停于 `(305.774, -54.802)`），累计路径 `153.75 m`（净位移 `133.37 m`），最高车速 `12.21 m/s`，最大油门 `80.81%`，规划轨迹最高 `201` 点，同步采集 `110` 帧 Dreamview + `396` 帧 3D 追尾 + `185` 帧前视画面 |
| **退出与重连稳定性** | `SIGINT` 优雅退出约 `0.54 s` 并自动恢复异步模式；`cyber_relay.py` 支持客户端重连后自动重绑 `/apollo/control`；同名地图带 `?GAME=CARLA` 再次连接安全跳过重复 `load_world` |

### OpenHUTB 纯 CARLA 第三人称视角画面（`--game-mode CARLA`）

![OpenHUTB Town01 纯 CARLA 追尾视角](images/ubuntu_openhutb_carla_mode.jpg)

### 前视相机行驶实时采集画面（`/apollo/sensor/camera/front_6mm/image/compressed`）

![OpenHUTB Town01 前视相机行驶画面](images/ubuntu_openhutb_town01_front_cam.jpg)

### Dreamview + OpenHUTB 3D + 前视相机 + 遥测四画面闭环关键帧

![Apollo v8.0.0 与 OpenHUTB 2.10.1 四画面闭环关键帧](images/ubuntu_openhutb_closed_loop_4panel.jpg)

---

## 7. `Town10HD` 默认地图 + 默认 `Multirotor` 无人机空地协同实测验收

响应对默认场景与无人机跟随视角的评审要求，在 **不切换 `--game-mode CARLA`** 的条件下保留 OpenHUTB 默认 `Town10HD` 地图与 `SimMode: "Multirotor"`（`SimpleFlight`）无人机模式，通过 `--drone-follow` 连接 AirSim `:41451` 端口，实现无人车规划控制与无人机空中跟拍协同闭环：

| 验收项目 | `Town10HD` + 默认无人机模式实测关键指标 |
| :--- | :--- |
| **无路由待命零蠕动（Gate A）** | 自车漂移 `0.0000 m`，车速 `0.0000 m/s`，`brake = 50.0%`，无人机水平跟踪误差 `0.0000 m` |
| **64.43 秒 `Town10HD` 长时闭环压测** | 由 `(-48.582, 60.628)` 自动起步并在街区转弯驶向 `(-89.122, 127.474)`，累计行驶 `111.82 m`（净位移 `78.18 m`），最高车速 `15.998 m/s`，`planning_ready_count = 371/413`（最高 `216` 点），`/apollo/control` `7483` 条；无人机同步飞行 `115.9 m`，水平平均跟踪误差 **`0.286 m`**（最大 `0.802 m`），相对车身平均高度 `10.424 m`，零 `Xid 31` |
| **68.0 秒四画面空地协同录制验收** | 从非路口主干道 `(-67.253, -27.984)` 出发经 `6.0 s` 待命后穿过中心路口（`first_brake = 50.0% → min_brake = 0.0%`，`max_throttle = 84.38%`，`estop_seen = False`），无人机水平平均误差 **`0.1374 m`**（最大 `0.2359 m`）；同步采集 OpenHUTB 3D 视口（`498` 帧）+ 无人机机载相机（`46` 帧）+ Dreamview `Carla Town10hd`（`102` 帧，零 JS 异常）+ 前视相机遥测，输出 `5.43 MiB` H.264 视频 |
| **Gate C 优雅退出与兼容保护** | `SIGINT` 后 `0.411 s`–`0.817 s` 退出并恢复异步模式；`object_sensor.py` 自动过滤 `airsim.drone`，不会误将无人机发布为路面障碍物 |

### OpenHUTB `Town10HD` 默认无人机跟踪 3D 主视口画面

![OpenHUTB Town10HD 默认无人机跟踪 3D 视角](images/ubuntu_openhutb_town10_drone_view.jpg)

### 无人机机载下视相机实时画面（AirSim Camera 0, Pitch -30°）

![OpenHUTB Town10HD 无人机机载俯视相机画面](images/ubuntu_openhutb_town10_drone_fpv.jpg)

### `Town10HD` 空地协同四画面闭环关键帧

![Apollo v8.0.0 与 OpenHUTB Town10HD 空地协同四画面关键帧](images/ubuntu_openhutb_town10_drone_4panel.jpg)
