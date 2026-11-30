# 网络架构与部署原理

本文说明 `apollo_bridge`（`carla_bridge`）与 **CARLA / OpenHUTB 仿真器**、**百度 Apollo** 容器之间的网络拓扑与 CyberRT 通信原理。如需按当前仓库目录结构直接上手部署，请参阅 [入门与完整部署指南](GettingStarted.md) 与 [常见问题与排障手册](Troubleshooting.md)。

---

## 1. 当前仓库推荐部署架构（宿主机 / 容器直连）

当前推荐将 `carla_bridge` 直接放入 Apollo 开发容器内部的 CyberRT 环境中运行（容器采用 `--net host` 模式），与宿主机上原生运行（或由 `carla_scripts/carla-compose.yml` 同网络启动）的 CARLA/OpenHUTB 通过本地 RPC 端口 `:2000` 通信：

![仿真桥整体通信架构](images/bridge_architecture.svg)

其关键优势在于：

- **Apollo 模块与 `carla_bridge` 同容器、同共享内存（SHM）与进程环境**：无需跨越多个 Docker 网桥做 CyberRT 跨容器节点发现，定位、感知真值、底盘反馈（`172.17.0.1` / `127.0.0.1`）与控制指令零额外网桥开销。
- **CARLA 脚本已统一整理至 `carla_scripts/`**：Docker 版 CARLA 可通过 `carla_scripts/carla-compose.yml`（或 `carla_scripts/docker_run_carla.sh`）一键启动，原生 Ubuntu 物理机亦可直接运行 `./CarlaUE4.sh -carla-rpc-port=2000`。

---

## 2. 上游历史三容器网络拓扑与通信原理（参考）

> **目录变更提示**：以下翻译并保留了上游最初使用“三容器分离部署”时的网络原理说明，便于理解 `CYBER_IP`、Docker `host` / `bridge` 网络发现与 Dreamview WebSocket 机制。请注意，早期示例中的 `carla_apollo_bridge/scripts`、`carla_apollo_bridge/docker` 目录及 `build_docker.sh` / `run_docker.sh` 在当前仓库中**已不存在**（CARLA Compose 与启停脚本已迁移至 `carla_scripts/`）。

在早期三容器架构中，需要分别启动 **Apollo 容器**、**CARLA 容器** 与 **Carla Apollo Bridge 容器**：

### 2.1 Apollo 容器

```bash
bash docker/scripts/dev_start.sh
bash docker/scripts/dev_into.sh
# 容器内执行：
./apollo.sh build_gpu
./scripts/bootstrap.sh
```

上述命令启动了 Apollo 的 CyberRT 运行环境与 Dreamview 服务。其中 CyberRT 的对外通信地址 `CYBER_IP` 为容器外部可达地址；由于容器通常使用 Docker `host` 网络启动，在 Ubuntu 宿主机上默认的 `CYBER_IP` 对应为 `docker0` 网桥地址 **`172.17.0.1`**。

### 2.2 CARLA 容器

```bash
cd carla_scripts
./docker_run_carla.sh
```

该命令同样以 `host` 网络模式启动 CARLA 仿真器容器，因此 `carla_bridge`（`config/settings.yaml` 默认 `host: '172.17.0.1'`）可以直接通过 `172.17.0.1:2000`（或宿主机 `127.0.0.1:2000`）访问 CARLA RPC 服务。

### 2.3 独立桥容器（历史方式，当前已合入 Apollo 容器内）

```bash
# 历史脚本目录 carla_apollo_bridge/docker 在当前仓库已移除，仅作网桥原理示意：
cd carla_apollo_bridge/docker
./build_docker.sh
./run_docker.sh
docker exec -ti carla_cyber_0.9.14 bash
```

当桥作为独立容器运行并接入 Docker 默认 `bridge` 网络时，其地址为 `172.17.0.X`，与处于 `172.17.0.1` 的 Apollo 容器同属一个 CyberRT 拓扑子网，双方节点可以通过 CyberRT 自动发现并互相收发 Topic。

早期三容器网络拓扑示意如下：

![早期三容器网络拓扑示意](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/XJ9LnWvpz0eZlvDe/img/dbc28719-8e19-4311-a9f4-01ceb490ba4a.png)

### 2.4 Dreamview 节点与 WebSocket 通信

在 Apollo 容器内执行 `./scripts/bootstrap.sh`（或按 [入门指南 §6.1](GettingStarted.md) 显式拉起 `start monitor && start dreamview`）会启动 Dreamview 后台服务。Dreamview 本身也是一个标准 **CyberRT 节点**，在配置好环境变量的 CyberRT 终端中运行 `cyber_node list` 即可看到该节点与其它已启停的模块节点：

![CyberRT 节点与 Dreamview 通信示意](https://alidocs.oss-cn-zhangjiakou.aliyuncs.com/res/XJ9LnWvpz0eZlvDe/img/f172e57e-b22a-4a8c-b1f3-39ff0bf12a00.png)

浏览器中的 **Dreamview Web UI** 与后台 **Dreamview 服务** 之间通过 **WebSocket（`ws://127.0.0.1:8888/websocket`）** 实时双向通信，完成模块开关控制（`HMIAction`）、路径合法性检查（`CheckRoutingPoint`）、路由下发（`SendRoutingRequest`）及地图/点云/轨迹渲染数据推送。

---

## 3. 延伸参考资料

- [**Cyber RT 拓扑发现原理（Cyber RT Topology Discovery）**](https://developer.baidu.com/article/detail.html?id=290450)
- [**CyberRT 基础架构解析**](https://zhuanlan.zhihu.com/p/479518561)
- [**百度自动驾驶仿真体系简介**](https://zhuanlan.zhihu.com/p/398401943)
