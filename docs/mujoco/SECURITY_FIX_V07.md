# v0.7 策略运行环境安全更新

本次修改位于合并他人最新修改后的 `THUAI10-dev`，沿用现有平台框架、机器人接口和比赛流程。修复范围是默认 Python CPU 策略镜像；PyTorch / CUDA 历史镜像需要分别扫描，不能套用本报告。

## 复查结果

2026-11-27 使用 Trivy 0.76.2、2026-11-26 更新的漏洞库，对固定镜像进行扫描：

| 等级 | 原 arena-python-v1 | 新 arena-python-v2 |
| --- | ---: | ---: |
| 严重 CRITICAL | 0 | 0 |
| 高危 HIGH | 60 | 0 |
| 中危 MEDIUM | 108 | 32 |
| 低危 LOW | 80 | 17 |
| 未评级 UNKNOWN | 15 | 2 |

数字为漏洞记录数，同一漏洞影响多个包时可能重复计数。本次没有添加忽略规则或降低严重等级。保留 Debian 动态库的真实包元数据；未复制的系统组件不再保留在最终镜像中。

- 原镜像：`sha256:7e4de4952dd3e059e58a41025dffe27f3f670a7d67f609aadec78f62e57b36b7`
- 新镜像：`sha256:6f07b5e027e2951379e9e9448e01af43108324a6cc8343248355a57b8d7c59a6`
- 新镜像标签：`thuai10-mujoco-policy:2`
- 新环境编号：`arena-python-v2`

复查证据位于 `logic/mujoco/artifacts/security_fix/`：`before.json`、`after.json`、原始扫描报告 `scan-v2.json`、实际库功能报告 `runtime.json`。被否决的中间方案和临时源码下载已在 v0.8 清理时移到 dev 外归档，不能当作最终验收结果。

## 实际修改

1. 使用固定摘要的官方 Python Debian bookworm 构建环境，更新可用系统安全包；最终镜像仅保留 Python、策略依赖和实际需要的动态库。
2. 升级 SQLite 至 3.54.1、zlib 至 1.4、Zstandard 至 1.6.0。源码下载使用固定 SHA-256 校验，来源与版本写入 `/usr/share/neon/source-manifest.json`。Pillow 内携带的旧 Zstandard 二进制也替换为修复版本，保留其依赖路径以兼容 TIFF。
3. 移除运行时 pip、ensurepip、shell、包管理器和无关系统工具。Python 运行时为 3.13.18；NumPy 2.5.5、Pillow 13.0.0、ONNX Runtime 1.32.0 保持原策略推理接口。
4. v2 不提供 curses、readline、tkinter 和 `_uuid` 扩展；`uuid` 保留标准库的纯 Python 实现。SSL 明确使用保留的 CA 证书文件。
5. 平台默认环境、部署配方、环境发布验证、前端提示、提交指南和分发包清单接入 v2；环境变量选择旧环境时同步选择相应镜像，避免 v1 编号误配 v2 镜像。
6. 安全验收脚本遇到 HIGH 或 CRITICAL 即失败。比赛隔离探针核对实际加载的 SQLite、zlib、Zstandard 版本，检查安装工具与 shell 已移除。

Trivy 扫描以其能识别的系统包和 Python 包为范围；自行编译的三项库额外依据上游版本、源码校验值和实际加载结果验收，不能将扫描零高危解释为所有组件均经过完整安全审计。剩余中低危和未评级记录保存在报告中。

## 已有平台如何切换

1. 结束当前比赛并保留完整备份，使用更新后的代码重启平台。
2. 在“比赛管理 → 运行环境”发布 `arena-python-v2`，或在仓库根目录执行：

   ```powershell
   .\logic\mujoco\.venv\Scripts\python.exe dependency/shell/mujoco/prepare_runtime.py arena-python-v2
   ```

3. 对 v2 运行后台安全检查。双方下载 v2 模板，将自己的代码和离线模型移入，重新上传、通过检查并练习，然后锁定新的报名版本。
4. 同一场比赛双方必须使用相同环境。原 v1 镜像摘要、提交、报名和历史运行记录不自动改写，也不通过重新标记旧镜像完成迁移。

新安装默认使用 v2。“一键部署并自检”会选择 `Dockerfile.secure`；已有平台保留的 v1 提交继续绑定原环境。保留 v1 是为了历史复现，不代表 v1 已修复。后续更新依赖应创建新的环境编号。

## 验证与复验

从仓库根目录使用已安装的项目 Python 环境执行：

```powershell
.\logic\mujoco\.venv\Scripts\python.exe dependency/shell/mujoco/validate_security.py
.\logic\mujoco\.venv\Scripts\python.exe dependency/shell/mujoco/validate_secure_runtime.py
.\logic\mujoco\.venv\Scripts\python.exe dependency/shell/mujoco/validate_platform.py
.\logic\mujoco\.venv\Scripts\python.exe dependency/shell/mujoco/validate_lifecycle.py
```

这些工具使用独立验收目录，不创建正式账号。实际功能检查包括 NumPy / ONNX Runtime 导入、PNG / JPEG / TIFF-Zstd 编解码、SQLite FTS5、压缩库、DBM、UUID、锁、子进程、SSL 证书加载，以及真实 MuJoCo 策略通信、练习、正式比赛与权限验证。

本轮全量自动测试通过 107 项；恢复目录修复后相关测试通过 19 项（包含新增的 Windows 占用重试测试）。平台闭环通过 21 项，真实取消 / 崩溃恢复 / 备份演练通过 19 项，浏览器流程和多种屏幕宽度检查通过 65 项。浏览器最终通过的记录位于 `artifacts/platform_validation/browser.json`，汇总位于 `artifacts/security_fix/verification.json`。另在比赛容器约束下使用 Holosoma G1 ONNX 权重进行真实 CPU 推理，检查输出形状与数值。

恢复演练另发现 Windows 会短暂占用刚提取的文件，使恢复目录原子改名失败；现在仅对 Windows 共享或访问冲突进行最多两秒的有限重试。其他错误仍报告失败，恢复目标仍须是全新目录。
