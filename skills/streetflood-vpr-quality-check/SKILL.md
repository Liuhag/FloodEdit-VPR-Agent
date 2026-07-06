---
name: streetflood-vpr-quality-check
description: "Use this skill when the user wants Codex to evaluate whether a generated StreetFlood image preserves VPR place identity, score it for dataset suitability, choose candidates, or recommend retry routes."
---

# StreetFlood VPR Quality Check

本 Skill 用于评估生成图是否适合加入 VPR 洪涝街景数据集。执行时使用 Codex 当前可用的视觉理解能力进行评估。

## 快速流程

1. 同时查看原图和生成图。
2. 确认目标组合：`light`、`moderate`、`severe` 中的一个洪涝等级，以及 `overcast` 或 `non_overcast` 天气版本。
3. 阅读本 Skill 的相关 reference：
   - 一票否决：`references/hard_fail_rules.md`
   - 评分规则：`references/scoring_rules.md`
   - 输出结构：`references/quality_check_schema.md`
   - 重试路由：`references/retry_router.md`
   - 候选选择：`references/candidate_selection.md`
4. 对固定识别物、几何、水深、天气和动态物体分别打分。
5. 输出结构化评估、候选结论和重试建议。

## 核心判断

真正一票否决只针对：

- 视角、裁切、比例、透视、图像边界变化。
- 固定 VPR 识别物被新增、删除、移动、重绘、扩展或改写。
- 中文文字被改写、替换、新增、移动或语义化重排。

以下问题不直接一票否决：

- 水深不足或偏深。
- 天气不一致。
- 动态物体与水面接触不自然。
- 水面反光、浑浊度或连续性不足。

## 输出要求

返回中文评估，包含：

- 是否存在真正一票否决。
- 五项评分和总分。
- 是否达到水深门槛与天气门槛。
- 是否可作为正式候选。
- 若不合格，给出明确重试路线。
