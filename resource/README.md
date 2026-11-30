# Resource

本目录用于存放主目录 README 的所有资源

## 规则 2.4 平台框架

- `structure_v24.svg`：当前四队八机平台的可编辑矢量源图。
- `structure_v24.png`：README 展示图，对应浏览器、可信裁判、四个策略容器、评分和回放路径。
- 图中虚线表示待完成的 .NET / Protobuf / gRPC / Unity 集成，具体边界见 [架构说明](../docs/mujoco/ARCHITECTURE_V24.md)。

下列 `structure.*` 为此前通用架构源文件，保留供历史设计参考，当前 README 使用 `structure_v24.png`。

## structure

+ structure.svg：代码架构图矢量图，由 structure.pptx 生成
+ structure.png：代码架构图像素图，由 structure.pptx 生成
+ structure_compressed.png：将 structure.png 长宽各缩小为原来的 1/3 得到，以缩短加载时间
+ structure.pptx：用于制作 structure.svg 和 structure.png。将 structure.pptx 在 Microsoft Powerpoint 中打开，全选并右键点击另存为图片，保存格式选择 svg 或 png 即可

