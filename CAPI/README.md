# CAPI

## 选手入口

当前可用的接口是 [Python / MuJoCo](python/mujoco/README.md)。[中文调用手册](python/mujoco/API.md) 包含单机、双机、关节适配和行走示例。选手只需要实现 `policy.py` 中的 `Policy`，平台负责传输观测、接收动作和处理超时。

## 平台与依赖

历史客户端依赖 Windows 工具链和预编译 gRPC 库。当前 MuJoCo 原型使用受限 JSON 和数值数组，基础选手接口只依赖 Python 3.11+ 与 NumPy。选手可以在 Windows、macOS 或 Linux 上离线检查动作，无需编译 C++、部署服务器或下载模型。入门行走包另需 ONNX Runtime 和模型。

这条路径不改变服务器、容器或安装器的系统要求。仓库尚未提供正式的 Protobuf 服务定义或 C++ 通信实现；[C++](cpp/README.md) 和 [Python](python/README.md) 中的 gRPC 目标是后续规划。

## 开发目标

- 实现完备的鲁棒的面向选手的与 Server 交互的通信接口
- 想办法优化目前编译运行流程或找到全新的办法

开发文档和规范参见 `cpp` 和 `python` 内的 `README.md`
