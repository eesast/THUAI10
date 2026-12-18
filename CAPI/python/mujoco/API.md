# G1 选手调用手册

选手先查看 `submission.json` 的 `api_version`。版本 1 的策略控制一台机器人，版本 2 的策略在规则 2.4 下同时控制两台机器人。平台读取 `policy:Policy`，选手无需创建网络连接或编写主循环。

## 1. 在本机检查接口

选手在下载包根目录或仓库的 `CAPI/python/mujoco` 目录中，用 Python 3.11 或更高版本执行以下命令。Windows 可以用 `py`，macOS 和 Linux 可以用 `python3` 代替 `python`。两条命令应使用同一个解释器。

```sh
python -m pip install "numpy>=2.1,<3"
python -X utf8 -m doctest -v API.md
```

第二条命令会离线执行本文所有带 `>>>` 的例子。`0 failed` 表示基础示例通过；这项检查不会运行选手的 `policy.py`，也不会验证物理稳定性。选手应在平台练习场验证真实策略。选手提交时应保留模板中的模块、`submission.json` 和策略需要的资源，不应打包虚拟环境。

## 2. 平台如何调用策略

平台每次初始化策略时调用一次 `Policy(player_id=0, config=None)`。`player_id` 是单机编号或队伍槽位，`config` 是平台提供的配置字典或 `None`。策略可以在构造函数中加载模型并缓存常量。随后平台每个控制周期同步调用一次 `policy.act(observation)`，策略必须直接返回动作字典。策略不应在 `act` 中等待下一帧。

### 单机 API 1：返回 Action

```python
from actions import action
from api import Action, Observation


class Policy:
    def __init__(self, player_id=0, config=None):
        self.player_id = player_id

    def act(self, observation: Observation) -> Action:
        return action(observation["proprio"]["q"])
```

### 双机 API 2：返回 TeamAction

```python
from actions import robot_action, team_action
from api import TeamAction, TeamObservation


class Policy:
    def __init__(self, player_id=0, config=None):
        self.team = player_id

    def act(self, observation: TeamObservation) -> TeamAction:
        left, right = observation["robots"]
        choice = 0 if observation["mission"]["selected"] is None else None
        return team_action(
            robot_action(left["proprio"]["q"], interact="scan"),
            robot_action(right["proprio"]["q"]),
            choice=choice,
        )
```

两个例子都把当前关节角作为下一帧目标。这个操作只演示接口，不保证机器人站稳。双机例子还会请求第一张委托和扫描；裁判根据距离、姿态、视线和持续时间决定交互结果。

## 3. 观测字段速查

`api.py` 中的 `TypedDict` 提供编辑器类型提示。平台实际传入普通字典。下表中 `r` 表示单机的 `observation` 或双机的 `observation["robots"][i]`。

| 读取方式 | 含义与使用方法 |
| --- | --- |
| `observation["schema_version"]`、`["time"]` | 接口版本和仿真秒数。控制频率为 50 Hz，策略应按仿真时间计时。 |
| `r["reset_count"]` | 该机重置计数。计数变化时，策略应清空该机历史动作、相位等状态。 |
| `r["proprio"]` | `joint_names` 指定 `q`（关节角，rad）和 `dq`（角速度，rad/s）的顺序；`base_quat` 按 w、x、y、z 排列；`gyro` 是三轴角速度，`foot_contacts` 是双脚接触计数。 |
| `r["visual"]` | 相机关闭时为 `None`。否则包含帧时间 `time`、`rgb`（高×宽×3）、`depth`（高×宽，米）、`depth_unit` 和垂直视场角 `fovy_degrees`。相机以 10 Hz 更新，同一画面可能出现多次。 |
| `r["game"]` | 两版都有 `health`、`alive` 和 `cooldown_remaining`。单机另有 `score`、`stun_remaining`、`remaining`；双机另有 `shield`、`shield_active`、`shield_ready_in`、`protection_remaining`、`cargo`。时间量以秒计。 |
| 单机 `player`、`tasks` | 玩家编号和任务列表。任务包含 `id`、`kind`（`public` 或 `private`）、`text` 和 `reference_rgb`。 |
| 双机 `team`、`robots`、`remaining`、`rules_version` | 队伍槽位、按 `robot` 编号 0 和 1 排列的两机观测、剩余秒数和规则版本。 |
| 双机 `mission`、`public_tasks` | `mission` 包含候选委托 `cards`、选择 `selected`、进度 `stage`、已知信息 `known` 和公开局势 `public`。`public_tasks` 提供公共任务的特征、场所和参考图。 |

## 4. 动作函数：actions.py

函数签名中的 `*` 表示后续参数必须写参数名。三个函数都返回普通字典；旧策略也可以自行构造字典。平台仍会独立校验结果。

### `action(joint_targets, *, fire=False) -> Action`

`joint_targets` 是长度为 29 的一维实数列表或数组，单位为弧度，默认顺序与 `proprio.joint_names` 一致。函数复制目标为 `float64` 数组。`fire=True` 请求开火。单机动作只允许 `joint_targets` 和 `fire` 两个键。

```pycon
>>> import numpy as np
>>> from actions import action, robot_action, team_action
>>> q = np.zeros(29)
>>> shot = action(q, fire=True)
>>> shot["joint_targets"].shape, shot["fire"]
((29,), True)

```

### `robot_action(joint_targets, *, fire=False, shield=False, interact=None) -> RobotAction`

双机策略用该函数控制其中一台机器人。`shield=True` 请求开盾。`interact` 每帧只能指定一个请求：`scan` 扫描、`pickup` 拾取、`transfer` 转交、`accept` 接收、`drop` 放下、`upload` 上传、`control` 控制，或 `None` 不交互。持续交互需要策略逐帧重复请求。

### `team_action(first, second, *, choice=None) -> TeamAction`

`first` 和 `second` 分别对应槽位 0 和 1。每个参数可以是 `robot_action` 的返回值，也可以是 `None`。`None` 让该机沿用上一有效目标并停止开火、开盾和交互；这与返回当前测量值 `q` 不同。`choice` 为委托索引 0、1、2 或 `None`（本帧不选）。函数会重新检查传入的机器人字典。

```pycon
>>> give = robot_action(q, interact="transfer")
>>> take = robot_action(q, interact="accept")
>>> pair = team_action(give, take)
>>> [r["interact"] for r in pair["robots"]]
['transfer', 'accept']
>>> team_action(robot_action(q, shield=True), None, choice=0)["robots"][1] is None
True

```

动作构造函数遇到形状错误、非实数、NaN、无穷值、非法交互或非法委托索引时会抛出 `ValueError`。`fire` 和 `shield` 只接受 Python `bool`，选手可用 `bool(condition)` 转换 NumPy 的比较结果。函数不检查关节物理限位或技能是否冷却完毕。

## 5. 关节顺序：joints.py

`JointMap(observed, controller)` 根据观测名称和控制器名称预计算双向索引。两个序列必须包含相同且不重复的非空关节名。策略可以在首帧创建映射，在后续帧复用。下面的三个关节只用于演示排列，真实动作仍需 29 个关节。

```pycon
>>> from joints import JointMap
>>> mapping = JointMap(["hip", "knee", "ankle"], ["ankle", "hip", "knee"])
>>> mapping.matches(["hip", "knee", "ankle"])
True
>>> mapping.to_controller([10, 20, 30]).tolist()
[30, 10, 20]
>>> mapping.to_observation([30, 10, 20]).tolist()
[10, 20, 30]

```

| 方法 | 用途和返回值 |
| --- | --- |
| `mapping.matches(observed)` | 返回布尔值，表示观测顺序是否仍与构造时一致。观测或控制器顺序改变时，策略应重建映射。 |
| `mapping.to_controller(values)` | 把观测中的 `q` 或 `dq` 转为控制器顺序，返回新数组。 |
| `mapping.to_observation(values)` | 把控制器输出转回观测顺序，返回新数组。 |

构造函数遇到缺失或重复名称、转换方法遇到向量形状不匹配时会抛出 `ValueError`。默认提交方式是 `action(mapping.to_observation(targets))`。如果选手已在 `submission.json` 的 `action_joint_names` 中声明控制器输出顺序，服务端会转换输出，策略应直接调用 `action(targets)`，避免重复转换。

## 6. 入门行走包：policy.py

以下函数仅属于行走模板。基础和双机模板有自己的 `policy.py`。行走策略在构造时才导入 `onnxruntime`，选手本机若要实例化该策略，还需安装 `onnxruntime>=1.20,<2` 并保留下载包的 `robot.json`、`starter.json` 和 `models/walk.onnx`。

| 调用 | 功能与返回值 |
| --- | --- |
| `gravity([1, 0, 0, 0])` | 将 w、x、y、z 顺序的单位四元数转换为机体坐标系中的重力方向。示例返回 `[0, 0, -1]`。 |
| `walk_command(obs, elapsed=3.0, speed=0.15, avoid_obstacles=True)` | 返回 `[前进速度, 横移速度, 偏航角速度]` 数组，单位分别为 m/s、m/s、rad/s。`elapsed` 是重置后经过的秒数。前 2 秒或机器人失活时，函数返回零向量。前进速度限制为 0 至 0.25；启用避障且中央有效深度的第 20 百分位低于 1.4 米时，函数改为原地转向。 |
| `controller = Policy(player_id=0, config=None)` | 加载本地权重和参数；示例从 `starter.json` 读取 `speed` 和 `avoid_obstacles`，不使用这两个构造参数调速。 |
| `controller.act(obs)` | 接受单机观测，更新步态历史并调用 ONNX 模型，返回按观测排列的 29 个位置目标和 `fire=False`。机器人重置后，策略重新初始化步态历史。 |

行走示例没有导航、识别、射击或自主起身功能。选手若希望始终请求零速度，应同时设置 `speed` 为 `0` 且 `avoid_obstacles` 为 `false`，否则近距离障碍仍可能触发转向。
