---
name: streetflood-image-generation
description: "Use this skill when the user wants Codex to turn an uploaded street-view image into VPR-preserving StreetFlood flood variants, including light, moderate, and severe flood levels with overcast or non_overcast weather versions."
---

# StreetFlood Image Generation

本 Skill 用于把街景原图洪涝化，同时尽量保持 VPR 视觉地点识别所依赖的地点身份不变。执行时使用 Codex 内置图像生成/图像编辑能力完成。

核心原则：地点不变，灾害可变。

## 快速流程

1. 读取用户上传的街景原图。
2. 明确目标组合：`light`、`moderate`、`severe` 中的一个洪涝等级，以及 `overcast` 或 `non_overcast` 天气版本。
3. 先阅读本 Skill 的相关 reference：
   - 固定识别物保护：`references/vpr_landmark_rules.md`
   - 洪涝等级：`references/flood_level_rules.md`
   - 天气版本：`references/weather_rules.md`
   - 第一轮生成模板：`references/generation_prompt_templates.md`
   - 重试修正模板：`references/retry_prompt_templates.md`
4. 使用 Codex 内置图像生成/图像编辑能力生成目标图像。
5. 输出生成图，并附简要说明：目标等级、天气版本、保留的固定识别物、允许改变的区域。

## 必须保持

- 相机视角、裁切、比例、透视、道路几何、图像边界。
- 建筑立面、店招、中文文字纹理、路牌、交通标志、护栏、路缘石、道路边界、固定杆件、树干和固定街道设施。
- 原图边缘的截断状态；不要补全原图边缘被截断的物体。

## 允许改变

- 道路、低洼区域、路缘附近、斑马线附近和轮胎接触区域的积水。
- 湿路、水面反光、浑浊度、浅水或深水遮挡。
- 动态物体与水面的自然接触关系。
- `overcast` 版本的全图天气光照。

## 输出格式

返回生成后的图像，并用 3-5 句中文说明：

- 洪涝等级与天气版本。
- 哪些 VPR 固定识别物被要求保持。
- 水面主要添加在哪些区域。
- 若有不确定处，指出后续应使用 `streetflood-vpr-quality-check` 进行评估。
