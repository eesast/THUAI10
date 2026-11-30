# NEON ARENA v0.6：备份、状态审计、性能、安全与运维

本轮修改基于合并他人改动后的 `THUAI10-dev`，继续使用 Python / FastAPI、MuJoCo / G1、浏览器与每名选手独立 Docker 容器的原框架。保留已有目录分工、下载器、选手接口及比赛独占规则。

## 1. 完整备份与恢复演练

管理员在“后台维护”选择“立即完整备份”。v2 快照包含数据库、全部原始提交 ZIP，以及已结束场次的完整尝试目录：轨迹、裁判事件、日志、配置、复现清单、回放索引与画面。正在退出的执行实例不纳入产物复制；有执行任务时推迟备份。

文件清单分别记录大小和 SHA-256；完成标记保存清单哈希。备份验证数据库完整性、外键和提交清单。文件不匹配、链接、越界路径和未完成快照都会被拒绝。

“恢复演练”先校验快照，恢复到独立临时目录，再检查轨迹、回放和日志的逐文件哈希，以及旧会话撤销情况。演练不会启动仿真、不修改正式账号，结束后移除演练副本。成功时间和结果保存在管理页。

实际恢复仍使用原入口：

```powershell
python dependency/shell/mujoco/restore_platform.py <快照目录> <全新目标目录>
```

恢复先写入目标旁的新暂存目录，全部成功后才改名为目标。旧版只含数据库和提交的快照继续兼容；未包含的回放标记为不可用。备份仍在本机磁盘，可另复制到其他磁盘。

## 2. 任务状态与审计

数据库维护允许的状态转移边，并通过触发器拒绝非法更新。正常执行为 `queued → preparing → running → completed`；节点不可用进入 `waiting_node`；取消进入 `cancelled`；异常进入 `failed`。检查任务可以从准备状态直接完成。恢复或重试只允许对应边进入队列，已完成场次不能重新开放。

`job_state_events` 自动记录初始状态和每次状态变化，包括直接 SQL 更新；既有任务导入一条历史状态基线。审计表只追加，不允许改写或删除。场次详情的“运行记录”同时展示状态轨迹。

正式比赛异常最多自动重试两次；主动终止不自动重试。队列还会检查未结束的尝试，避免任务表已经标为取消、底层进程仍在退出时启动下一局。选手访问正式场次的状态历史不会收到其他人的私人错误内容。

## 3. 城市与回放性能

- 将不透明、无贴图、无碰撞的静态装饰盒按材质与 8 米区域合并为网格。保留原三角形、材质与位置；不合并机器人、任务物、动态角色或碰撞体。
- 预先建立脚部几何体索引，避免每次观测反复查身体名称；展示字体复用缓存。
- 裁判总览遵循已有阴影设置，避免评测已经关闭阴影、总览仍进行阴影计算。
- 默认练习回放 2 Hz、正式比赛回放 1 Hz，JPEG 质量 76。管理员可在空闲的日常模式调整帧率和质量，或关闭裁判总览；选手视角与完整轨迹继续保存。
- 回放播放器按索引里的真实帧率播放。每次场次首次领取时固定回放设置，重试复用同一快照。
- 诊断分别记录策略、物理、观测渲染、回放和归档耗时。机器人 RGB-D 10 Hz、关节控制 50 Hz 和物理步长保持原值。

性能比较入口：

```powershell
python dependency/shell/mujoco/benchmark_performance.py --output logic/mujoco/artifacts/performance_v06/current.json
python dependency/shell/mujoco/benchmark_performance.py --no-spectator --output logic/mujoco/artifacts/performance_v06/lean.json
```

短时测量只反映本机、固定场景和同一参考关节指令下的开销，不承诺实时运行。固定输入的物理轨迹和射线遮挡分别有独立检查。

## 4. 容器与固定镜像安全检查

保留非 root、只读、禁外网、无 capabilities、禁止新增权限和 CPU / 内存 / 进程限制；继续使用固定镜像 ID 执行。额外限制共享内存、禁止 core dump，并为 `/tmp` 增加 `nodev`，大小上限仍为 128 MB，默认共享内存为 32 MB。PID 使用 Docker 默认独立命名空间，IPC 与 cgroup 命名空间明确设为私有。

使用 Docker 内置 seccomp 策略，真实自检要求进程状态中 `Seccomp=2`、`NoNewPrivs=1` 和有效 capabilities 为零，同时验证根目录不可写、挂载和新用户命名空间操作被拒绝、外网不可访问、临时目录与共享内存容量符合限额。该组有限探针用于检查隔离配置，不能视作完整容器逃逸渗透测试。

单个上传文件默认不得超过 256 MB，总 ZIP 与解压限额仍分别为 128 / 512 MB。模型和代码的执行继续在独立容器中发生。

安装已固定版本的官方漏洞扫描器：

```powershell
python dependency/shell/mujoco/install_security_tools.py
```

安装入口验证官方发行包 SHA-256，只安装到本项目忽略的数据目录。也可设置 `ARENA_TRIVY` 指向本机 Trivy。漏洞数据库默认使用官方 GHCR，可通过 `ARENA_TRIVY_DB` 指定官方镜像或组织的数据库镜像。首次扫描需要联网更新漏洞数据库。

管理员在日常模式、执行位置空闲时选择环境，点击“隔离自检并扫描漏洞”。扫描使用固定镜像 ID，核对结果中的实际身份，保存扫描器和数据库版本、等级计数、依赖名称、CVE 与修复版本。高危或严重条目以及扫描失败都会生成告警；检查完成不代表镜像没有漏洞。依赖更新应发布新环境版本，不覆盖历史固定镜像。

参考：[Docker seccomp](https://docs.docker.com/engine/security/seccomp/)、[Docker 容器约束](https://docs.docker.com/engine/containers/run/)、[Trivy 镜像扫描](https://trivy.dev/docs/latest/target/container_image/)、[官方漏洞数据库](https://trivy.dev/docs/latest/configuration/db/)。

## 6. 管理员运维

执行子进程每秒更新独立心跳，调度器监控自身进程句柄、退出状态和执行心跳。准备阶段允许初始化宽限；运行中心跳丢失或达到实际时间上限会停止该受管进程，清理本安装的容器，再按场次类型处理结果。不会根据用户传入的 PID 终止其他进程。

后台维护显示队列状态统计、当前尝试与心跳、清理状态、可用磁盘、产物大小、最近备份和恢复演练。磁盘、备份过期、心跳、孤立执行记录和调度器错误产生持久告警；比赛模式下继续做轻量健康检查，暂停备份和清理等工作。

运行查询支持按场次状态、类型、赛事、提交版本、运行次数和结束原因筛选，50 条分页；所有参数绑定查询。管理员可手动终止指定场次，等待受管进程与容器释放，主动终止不触发自动重试。

新增或扩展的管理员入口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/admin/backups` | 备份列表与完成状态 |
| `POST /api/admin/restore-drill` | `{"name":"快照名"}`，仅使用本数据目录中的快照 |
| `GET /api/jobs/{id}/history` | 按原场次权限查询状态轨迹 |
| `GET /api/admin/runs` | 组合筛选、分页的运行记录 |
| `POST /api/admin/jobs/{id}/terminate` | 终止该受管场次，不接受任意进程 ID |
| `POST /api/admin/performance` | 空闲时保存网页回放设置 |
| `GET /api/admin/security` | 完整扫描报告 |
| `POST /api/admin/security` | `{"environment":"已发布环境"}`，启动隔离检查和镜像扫描 |

## 验证

```powershell
python -m pytest -c logic/mujoco/pyproject.toml logic/mujoco/tests -q
python dependency/shell/mujoco/validate_lifecycle.py
python dependency/shell/mujoco/validate_security.py
node dependency/shell/mujoco/check_platform_browser.mjs
```

验证使用独立临时数据。既有的 `validate_platform.py` 仍覆盖上传、编译、关节适配、真实仿真与回放权限。


## 本轮实际结果（2026-11-27）

- 全量自动检查 102 项通过；最后的手动终止与移动布局修正后，14 项强化检查通过，合计覆盖 103 项不同的自动检查。保留原依赖的一条 Starlette / httpx 弃用提示。
- 真实 Docker / MuJoCo 取消、进程崩溃自动恢复、完整备份、恢复演练、状态审计、心跳和筛选，共 19 项检查通过。
- Chrome 真实网页检查 65 项通过，包括上传、仿真、比赛、回放、模式切换、运行筛选、回放设置、完整备份、恢复演练和手机运维页；未记录 JavaScript 异常。
- 真实容器约束自检全部通过，包括 seccomp、权限、网络、挂载与命名空间拒绝、128 MB 临时目录和 32 MB 共享内存。

本机固定 2 仿真秒城市短测：原版 9.389 实际秒，优化后默认总览为 8.372 实际秒，约降低 10.84%；关闭总览为 7.826 实际秒，约降低 16.65%。默认回放部分耗时从 1.415 秒降为 0.599 秒。装饰合并减少 231 个几何体，三组完整位置轨迹的 SHA-256 一致。单次短测受预热与机器负载影响，不代表长局或其他设备性能，也尚未达到实时速度。

固定镜像 `sha256:7e4de4952dd3e059e58a41025dffe27f3f670a7d67f609aadec78f62e57b36b7` 使用 Trivy 0.76.2 实际扫描完成。扫描到 HIGH 60 条、MEDIUM 108 条、LOW 80 条、UNKNOWN 15 条；这些是逐依赖扫描记录，不能简单视为不同漏洞的数量。未报告 CRITICAL 条目，不代表完成了所有安全审计。部分上游包没有提供修复版本；有修复版本的条目和原始报告均已保存。现有固定环境未被覆盖，整改依赖应发布新环境版本并重新验证。

整体验证索引：`logic/mujoco/artifacts/operations_v06/validation.json`。原始报告位于该索引指向的忽略目录，全部使用独立测试账号与数据，没有修改正式账号。
