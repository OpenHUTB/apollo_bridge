title: 主页

# [OpenHUTB 与 Apollo 的仿真桥](https://github.com/OpenHUTB/apollo_bridge)

欢迎使用 **OpenHUTB / CARLA 与百度 Apollo 的仿真桥（apollo_bridge）** 中文文档。

---

## 1. 文档导航 <span id="introduction"></span>

### 1.1 [__入门与完整部署指南__](./GettingStarted.md)
从环境准备、Apollo `v8.0.0` 编译与补丁配置、CARLA `0.9.14` 部署，到 Dreamview 交互与闭环验证的完整手把手操作手册。

### 1.2 [__Apollo v8.0.0 与 OpenHUTB v2.10 适配指南__](./OpenHUTB_Apollo8.md)
说明基于跨 Python 版本 TCP CyberRT Relay 将 Apollo `v8.0.0` 接入 OpenHUTB `v2.10.1` 的系统架构、核心修复、四步启动 SOP 与闭环验收指标。

### 1.3 [__常见问题与排障手册__](./Troubleshooting.md)
汇总部署、编译、控制器防蠕动/防急停、Dreamview 安全模式告警与路由选点、以及 CARLA / OpenHUTB Vulkan `Xid 31` 闪退等实战问题与解决方案。

### 1.4 [__实机截图与演示效果__](./videos.md)
展示原生 Ubuntu 22.04 闭环驾驶前视动画、Dreamview 界面、CARLA/OpenHUTB 场景及实测性能指标。

### 1.5 [__改进控制器与调参说明__](./RefinedController.md)
介绍仓库内置的 `refined_controller` 调优 MPC 控制器原理、桥侧转向比例参数及调参方法。

### 1.6 [__网络架构与部署原理__](./deployment_introduction.md)
说明当前宿主机/容器直连方案及早期三容器网络拓扑、`CYBER_IP` 与 Dreamview WebSocket 通信原理。

### 1.7 [__Apollo 12 与 OpenHUTB 适配指南__](./configuration_apollo12.md)
对比 Apollo v8 与 v9–v12 的架构演进差异，整理升级适配核对清单与 OpenHUTB 环境配置参考。

### 1.8 [__WSL2 复现与评审记录__](./PR3_reproduction_review.md)
记录 Windows 11 + WSL2 环境下的编译保活机制、OpenHUTB 2.10.1 兼容性验证结论及跨进程通信差异。

---

如果对文档或仿真桥适配存在任何问题，欢迎在 [Issue 页面](https://github.com/OpenHUTB/apollo_bridge/issues) 讨论，或参考 [贡献指南](https://github.com/OpenHUTB/.github/blob/master/CONTRIBUTING.md) 提交拉取请求（Pull Request）。
