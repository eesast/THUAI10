# 规则 2.4 实现与验证

日期：2026-11-30。功能与启动说明见 [PLATFORM_V24.md](PLATFORM_V24.md)，正式条文见 [RULES_V24.md](RULES_V24.md)。本页区分实际执行的验证与尚未验收的能力，不把规则定稿等同于赛事正式开放。

## 已执行的功能验证

原合并工作目录已通过 143 项 Python 回归、22 项 Chrome 页面检查、13 项真实物理玩法检查和 4 项实际启动入口检查。此前四队集成通过 21 项，包括四个真实策略容器、八机短局、四局轮换、评分核对、第三和第四队权限、整组发布与完整备份恢复。

真实玩法验证由开发者显式布置可信状态，使用 MuJoCo 相机、射线和物理推进核验线索、认证、拾取、交付、遮挡、护盾、掉落、道路维护与共同失败结算；不代表模板自主走完了这些路线。后续补充的回归还验证了转交接收方不能同时开火，以及倒地复位的载体留在原位置附近。

从上游 `dev`（`44dac8d`）建立的干净功能分支，已使用 CI 同款 Dockerfile 重新构建 Linux 无界面环境，断网执行全部 143 项测试通过，耗时 208.20 秒；Windows 以 `python -m pytest` 执行同样 143 项也全部通过，耗时 333.87 秒。两者均保留一条 Starlette / httpx 弃用提示。Ruff 检查与格式检查、固定版本 Prettier 检查通过，README 与 MuJoCo 文档共 75 个本地链接均有效。

本机只有 .NET 9 SDK，构建上游 .NET 10 项目时报 `NETSDK1045`，因此未声称本地 .NET 构建通过。相关工程和原有工作流没有修改，远程 .NET 10 构建与格式检查以 PR 的 GitHub Actions 为准。完整 360 秒容量未验收，因此 PR 保持草稿，等待审查和后续容量确认。

PR 首次远程 Python 检查在拉取 ECR 基础镜像时遭遇 `429 Too Many Requests`，尚未进入测试。测试专用 Dockerfile 改用 Docker Hub 的同一官方 Python manifest，并固定为本地已验证的 `sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`；已通过 registry API 核对摘要一致。比赛策略运行环境与其镜像编号不变。受本机 Docker Hub 连接限制，新来源是否可在 GitHub 下载以补丁后的 CI 为准。

## 复现入口

先按 [网页平台指南](WEB_PLATFORM.md) 准备固定版本 Python 环境、Docker 和校验资源，然后从仓库根目录运行：

```powershell
python -m pytest -c logic/mujoco/pyproject.toml logic/mujoco/tests -q
python -m ruff check --config logic/mujoco/pyproject.toml logic/mujoco/embodied_arena logic/mujoco/tests CAPI/python/mujoco dependency/shell/mujoco playback/mujoco
python -m ruff format --check --config logic/mujoco/pyproject.toml logic/mujoco/embodied_arena logic/mujoco/tests CAPI/python/mujoco dependency/shell/mujoco playback/mujoco
npm ci --ignore-scripts --prefix interface/mujoco
npm run format:check --prefix interface/mujoco
python dependency/shell/mujoco/validate_team_platform.py
python dependency/shell/mujoco/validate_crisis_gameplay.py
python dependency/shell/mujoco/validate_team_capacity.py --duration 10
node dependency/shell/mujoco/check_team_browser.mjs
```

团队集成工具建立独立测试目录；后续容量与浏览器工具使用其 `latest.json`。浏览器工具需要 Chrome，非默认环境可设置 `ARENA_PYTHON`。测试账号仅用于隔离验证数据，不是正式账号或默认密码。

运行产物保存在忽略目录 `logic/mujoco/artifacts/team_validation/`，包括 `verification.json`、`latest.json`、`gameplay/verification.json`、`browser.json`、`capacity-*.json` 与实际场次记录。账号数据库、上传 ZIP、模型、截图、录像和私有日志不随源码 PR 上传。

## 性能与未覆盖范围

本机四个真实容器、八台 G1 的 10 仿真秒持续测试实际耗时 263.49 秒，包含准备和保存，且与其它测试共用机器。随后用合并目录独立环境的 1 秒复测耗时 63.91 秒；短局初始化开销不能线性外推为长局速度。图像与参考图缓存命中，最终评分及状态轨迹摘要核对一致。

完整 360 仿真秒的运行时长、内存与录像容量尚未验收，不能承诺实时或生产负载能力。自主导航、任务距离与识别难度的平衡、多种子竞赛表现、GPU、远程集群、正式 Protobuf / gRPC / Unity 接口也未验收。正式赛排程前仍需完成这些与实际赛事有关的检查。
