# FloodEdit-VPR-Agent

FloodEdit-VPR-Agent 是一个面向视觉地点识别（Visual Place Recognition, VPR）研究的洪涝街景图像编辑与质量控制系统。

本项目的目标是在尽量保持原始街景图像的视角、裁切、透视关系和固定 VPR 识别锚点不变的前提下，自动生成轻度、中度、重度洪涝场景图像，并通过 VLM 对生成结果进行质量评估与多轮重试，从而构建可用于 VPR 模型测试与对比实验的洪涝场景数据。

## 项目背景

视觉地点识别（VPR）通常依赖建筑立面、道路结构、交通标志、店招、护栏、路缘石等固定视觉特征完成地点匹配。

但在洪涝灾害场景下，道路积水、车辆遮挡、水面反光、天气光照变化等因素会显著改变街景图像外观，进而影响 VPR 模型的识别稳定性。

因此，本项目尝试构建一个自动化图像编辑流程，用于生成不同洪涝强度下的街景图像，并重点约束生成过程中不能破坏 VPR 所依赖的固定视觉锚点。

## 核心功能

- 支持三种洪涝等级生成：
  - 轻度积水 `light`
  - 中度洪涝 `moderate`
  - 重度洪涝 `severe`

- 支持天气模式控制：
  - 阴天版 `overcast`
  - 非阴天版 `non_overcast`

- 固定 VPR 锚点保护：
  - 建筑立面
  - 中文店招
  - 广告牌
  - 交通标志
  - 路牌
  - 护栏
  - 路缘石
  - 道路边界
  - 树干、杆件等固定物

- 多轮自动重试机制：
  - 如果视角、裁切、透视或固定物被破坏，则回到原图重新生成
  - 如果水深不足，则在上一轮结果基础上加强水面
  - 如果水深过深，则局部降低水面
  - 如果阴天光照不一致，则进行天气光照修正

- VLM 自动质检：
  - 固定物是否被新增、删除、移动或重绘
  - 原始视角和裁切是否保持一致
  - 水深是否符合轻度、中度、重度要求
  - 阴天光照是否作用于天空、建筑、车辆、树木、路面和水面
  - 动态物体与水面的交互是否自然

- Gradio 可视化界面：
  - 上传原图
  - 选择洪涝等级与天气模式
  - 查看生成结果
  - 查看每轮中文日志
  - 查看候选图和最终保存结果

## 项目流程

1. 上传原始街景图像
2. 根据目标等级生成洪涝候选图
3. 使用 VLM 对生成图进行质量评估
4. 判断是否存在一票否决问题
5. 检查水深门槛和天气门槛
6. 如果不达标，则根据失败原因进入下一轮重试
7. 最终只保存同时满足以下条件的结果：
   - 固定 VPR 锚点未被破坏
   - 视角、裁切、透视和图像边界保持一致
   - 水深符合目标等级
   - 天气效果符合目标模式

## 质量控制标准

本项目中，以下问题会被视为严重失败：

- 原图视角发生变化
- 图像被放大、缩小、裁切或扩图
- 建筑、店招、路牌、护栏、路缘石等固定物被新增、删除、移动或重绘
- 中文文字被改写、替换或新增
- 道路几何结构发生明显变化

以下问题不会直接一票否决，但会影响评分和是否保存：

- 水深偏浅或偏深
- 天气光照不一致
- 水面反光不自然
- 车辆、行人等动态物体与水面交互不自然

## 技术栈

- Python
- Gradio
- Pillow
- Requests
- DashScope / Qwen 兼容接口
- 图像编辑模型 API
- VLM 视觉质量评估

## API Key 配置

本仓库不包含任何真实 API Key。

运行项目前，需要在本地配置环境变量，或根据 `.env.example` 新建 `.env` 文件：

```env
DASHSCOPE_API_KEY=your_api_key_here
PLANNER_MODEL=qwen3-max
VLM_MODEL=qwen3-vl-235b-a22b-instruct
IMAGE_EDIT_MODEL=qwen-image-2.0
```

---

## Codex Skills

本项目同时提供两个可复用的 Codex Skill。Skill 版本将 FloodEdit-VPR-Agent 的洪涝生成规则和质量检查流程整理为 Codex 可读取的工作流，不需要运行本项目的 Python 程序。

### 包含的 Skills

#### 1. streetflood-image-generation

用于将普通街景图像编辑为洪涝街景图像。

支持：

- `light`：轻度洪涝
- `moderate`：中度洪涝
- `severe`：重度洪涝
- `overcast`：阴天天气
- `non_overcast`：保持原始天气

生成过程中要求尽量保持相机视角、裁切、透视、道路几何、建筑、店招、路牌、护栏和其他 VPR 固定识别物不变。

#### 2. streetflood-vpr-quality-check

用于评估生成图像是否适合作为 VPR 洪涝街景数据。

主要检查：

- 相机视角、裁切和图像边界是否发生变化
- 建筑、店招、文字、路牌等固定识别物是否保留
- 洪涝水深是否符合目标等级
- 天气和光照是否自然
- 车辆、行人与水面的接触关系是否合理
- 是否需要重新生成或局部修正

### 目录结构

```text
skills/
├── streetflood-image-generation/
│   ├── SKILL.md
│   └── references/
└── streetflood-vpr-quality-check/
    ├── SKILL.md
    └── references/
```

### 安装方法

首先下载或克隆本仓库：

```bash
git clone https://github.com/Liuhag/FloodEdit-VPR-Agent.git
cd FloodEdit-VPR-Agent
```

#### Windows

在 PowerShell 中执行：

```powershell
New-Item -ItemType Directory -Force "$HOME\.codex\skills"

Copy-Item -Recurse `
  "skills\streetflood-image-generation" `
  "$HOME\.codex\skills\"

Copy-Item -Recurse `
  "skills\streetflood-vpr-quality-check" `
  "$HOME\.codex\skills\"
```

#### macOS / Linux

```bash
mkdir -p ~/.codex/skills

cp -r skills/streetflood-image-generation ~/.codex/skills/
cp -r skills/streetflood-vpr-quality-check ~/.codex/skills/
```

安装完成后重新启动 Codex。

### 使用方法

生成中度阴天洪涝图：

```text
使用 $streetflood-image-generation，将这张街景原图生成
moderate overcast 洪涝版本。保持相机视角、裁切、
道路几何和 VPR 固定识别物不变。
```

生成轻度非阴天洪涝图：

```text
使用 $streetflood-image-generation，将这张街景原图生成
light non_overcast 洪涝版本。
```

对生成结果进行质量检查：

```text
使用 $streetflood-vpr-quality-check，对原图和生成图进行
VPR 数据集适用性检查。目标等级为 moderate，天气版本为
overcast。请给出评分、是否通过以及建议的修正路线。
```

依次执行生成和检查：

```text
先使用 $streetflood-image-generation 生成 severe non_overcast
洪涝图，再使用 $streetflood-vpr-quality-check 检查生成结果。
```

### Python 版与 Skill 版的区别

- Python 版需要自行配置模型服务和 `DASHSCOPE_API_KEY`。
- Codex Skill 版使用 Codex 当前可用的图像编辑和视觉理解能力。
- 两个版本使用相近的洪涝等级、VPR 固定物保护和质量检查规则。
