# MuJoCo Python 选手接口

[调用手册](API.md) 介绍单机 API 1、双机 API 2 和每个公开函数。网页的基础、双机、行走模板都包含同一份 `api.py`（类型）、`actions.py`（动作）、`joints.py`（关节顺序）和 `API.md`。旧策略仍可直接返回字典。

选手在本目录或解压后的模板根目录运行下面两条命令即可检查基础示例。只有行走模板包含 `starter.json`、`models/walk.onnx` 和许可。仓库中的 `policy.py` 需要这些资源才能实例化。

```sh
python -m pip install "numpy>=2.1,<3"
python -X utf8 -m doctest -v API.md
```

```python
from actions import action


class Policy:
    def __init__(self, player_id=0, config=None):
        self.player_id = player_id

    def act(self, observation):
        return action(observation["proprio"]["q"])
```

上述最小示例只验证输入输出。完整行走示例和关节适配说明见平台下载包及 [提交指南](../../../docs/mujoco/SUBMISSION_GUIDE.md)。当前传输为受限 JSON / 数值数组，并非尚未定义的正式 Protobuf / gRPC 接口。
