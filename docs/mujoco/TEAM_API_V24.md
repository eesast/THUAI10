# 正式规则 2.4 团队接口

每个账号管理一支队伍，提交一个 `policy:Policy`，由一个受限容器联合控制两台 G1。四队同场，接口版本为 2；历史 API 1 保留。

清单增加 `api_version: 2`、`rules_version: "2.4"`、`robots_per_team: 2`。网页的“双机团队模板”已包含这些字段。

构造签名仍为 `Policy(player_id=0, config=None)`，此时 player_id 表示本局队伍槽位 0–3。`act` 接收：

- `robots`：两机自己的 `proprio`、`visual`、`reset_count` 与生命、盾、背包和冷却。
- `mission.cards`：三选一委托，包含视觉特征、参考图、线索场所、交付场所及期限。
- `mission.selected/stage/known`：本队选择、已完成阶段和近距扫描得知的对象信息。
- `mission.public`：公开比分、城市恢复、交通和维护、当前及即将开始的控制窗口。
- `public_tasks`：公共载体参考特征、场所；不含真值坐标。
- `time/remaining`：仿真时间和本局剩余时间。

动作格式：

```python
{"choice": 0, "robots": [
    {"joint_targets": q0, "fire": False, "shield": False, "interact": "scan"},
    {"joint_targets": q1, "fire": False, "shield": False, "interact": None}
]}
```

`choice` 为 0/1/2 或 None；`robots` 严格两项，每机 29 个有限关节位置目标。`interact` 可为 scan、pickup、upload、transfer、accept、drop、control 或 None。机器人用自身姿态对准对象；没有通过目标 ID 查询全场隐藏状态的接口。

持续交互须每步重复请求并保持距离、姿态和视线。转交时另一机需同时请求 accept。缺失的单机动作可用 None，沿用上一有效关节目标，停止主动技能。整个动作或类型无效会记录错误；整队超时沿用两机上一有效关节目标并停止新增主动行为。

示例仅展示接口，不保证自主站立、导航或识别。正式规则见 RULES_V24.md。
