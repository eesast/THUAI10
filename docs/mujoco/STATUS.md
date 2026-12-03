# 当前实现状态

更新：2026-11-30。本文仅描述合并后的 THUAI10-dev 当前能力。早期独立原型的旧入口、端口、界面计划和重复验收叙述已清理；清理清单与可恢复副本见 CLEANUP_V08.md。

## 使用入口

- 完整部署：`dependency/shell/mujoco/deploy.cmd`；日常启动：`start.cmd`，网页端口 8767。
- 使用步骤：[WEB_PLATFORM.md](WEB_PLATFORM.md)。机器人与提交要求：[SUBMISSION_GUIDE.md](SUBMISSION_GUIDE.md)、[INTERFACE.md](INTERFACE.md)。
- 当前四队架构：[ARCHITECTURE_V24.md](ARCHITECTURE_V24.md)；比赛独占与尝试历史：[ARCHITECTURE_V05.md](ARCHITECTURE_V05.md)；备份、监控和性能：[OPERATIONS_V06.md](OPERATIONS_V06.md)。
- 安全环境与升级：[SECURITY_FIX_V07.md](SECURITY_FIX_V07.md)；本轮补强：[MAINTENANCE_V08.md](MAINTENANCE_V08.md)。
- 地图：[CYBER_CITY.md](CYBER_CITY.md)。正式故事和裁判规则：[RULES_V24.md](RULES_V24.md)；[GAME_DESIGN.md](GAME_DESIGN.md) 保留为历史玩法素材库。

2026-11-30 已确认并发布 [正式规则 2.4](RULES_V24.md)。四队双机使用独立 API 2、规则版本与四队页面 `/arena`；历史二机模式保留。最新功能与实际验收见 [平台 2.4 接入说明](PLATFORM_V24.md)。

## 已实现

1. MuJoCo / Unitree G1，29 关节位置控制，50 Hz 动作、10 Hz RGB-D；两条街、20 个可进入区域及可复现的动态交通。
2. 历史二机模式保留公共与个人视觉搜索、射线命中、伤害、禁火、倒地与复位，以任务分确定成绩。正式2.4另有四队救援、击倒贡献、终端控制和共同失败结算。
3. 邀请注册、不可覆盖的策略版本、隔离接口检查、练习、固定报名、正式比赛、成绩发布、私有日志和真实多视角回放。
4. 同一布局交换出生位置与个人任务组的循环赛。比赛模式立即取消练习和检查、禁止上传，结束后由管理员手动退出；已取消任务不自动恢复。
5. 单仿真进程、固定配置与源码摘要、心跳、异常重试最多两次、每次尝试分别留档和状态审计。
6. 完整快照、校验、恢复演练、回放性能控制、管理员监控和任务终止。
7. 默认 arena-python-v2，旧环境按原摘要保留。安全扫描保留原始记录，明确报告环境、库更新时间、可修复与未修复记录。

## 已知边界

- 单机、单仿真队列；复杂城市慢于实时。历史模式默认60仿真秒；2.4正式赛每局360仿真秒，实际等待时间另计。
- 示例支持基本行走和简单避障；稳定起身、完整城市导航、视觉识别和射击策略仍由选手实现。
- 默认 CPU 推理；PyTorch 可选环境与 CUDA 配方有独立环境编号，本机 GPU 未完成验收。
- 仍有发行版暂无修复包的中低危或未评级漏洞，详见最新原始报告；零高危不等于不存在安全风险。
- 正式 Protobuf / gRPC / Unity 接入、远程执行集群与公网持续负载验收未完成。
- 2.4 已加入四队双机、虚拟携带与掉落、限时委托、护盾、控点和共同救援计分；真实抓取、资源购买、主动敌对智械和复杂天气未纳入规则。八机性能与导航质量以专项验收为准。

## 验收证据

正式2.4最新结果以 `logic/mujoco/artifacts/team_validation/verification.json` 为索引。此前维护结果保留在 `artifacts/maintenance_v08/`，历史 v0.7 证据保留在 `artifacts/security_fix/`；原二机平台、生命周期和网页验收分别位于 `artifacts/platform_validation/`、`artifacts/lifecycle_validation/`。

源码仓库中的可复现入口和限制见 [VALIDATION_V24.md](VALIDATION_V24.md)。上述运行产物属于本机验证记录，均在忽略目录，不随源码提交；远程检查结果以 PR 的 GitHub Actions 为准。

测试目录与正式 `var/platform/` 分开。完整结果只用于说明已经执行的检查，不将旧硬件、旧源码或旧环境的记录当作当前性能承诺。
