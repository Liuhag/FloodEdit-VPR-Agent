# 质检输出结构

使用 Codex 当前可用的视觉理解能力评估后，输出结构化结果。可以使用如下字段组织结论。

```json
{
  "target_level": "light | moderate | severe",
  "target_weather": "overcast | non_overcast",
  "true_hard_fail": false,
  "hard_fail_reasons": [],
  "candidate_eligible": false,
  "dataset_save_preferred": false,
  "fixed_vpr_score": 0,
  "geometry_score": 0,
  "water_depth_score": 0,
  "weather_realism_score": 0,
  "dynamic_object_naturalness_score": 0,
  "score": 0,
  "water_gate_pass": false,
  "weather_gate_pass": false,
  "failure_type": [],
  "failure_reasons": [],
  "score_notes": {
    "fixed_vpr": "",
    "geometry": "",
    "water_depth": "",
    "weather": "",
    "dynamic_objects": ""
  },
  "retry_route": "",
  "retry_instruction": "",
  "candidate_conclusion_zh": ""
}
```

## 字段解释

- `true_hard_fail`：是否存在真正一票否决。
- `hard_fail_reasons`：只记录固定识别物或几何边界硬失败。
- `candidate_eligible`：无真正一票否决即可进入候选池。
- `dataset_save_preferred`：无真正一票否决，且水深和天气门槛同时通过。
- `score`：五项评分总和。
- `failure_type`：用于重试路由，可包括 `vpr_geometry_failure`、`water_too_shallow`、`water_too_deep`、`weather_inconsistent`、`dynamic_object_unnatural`。
- `retry_route`：下一步建议路线。

## 结论模板

```text
该生成图 {是否存在一票否决}。
固定识别物保护：{fixed_vpr_score}/40；几何保持：{geometry_score}/30。
水深：{water_depth_score}/15，目标门槛 {water_gate}。
天气：{weather_realism_score}/10，目标门槛 {weather_gate}。
动态物体自然性：{dynamic_object_naturalness_score}/5。
候选结论：{candidate_conclusion_zh}
建议重试路线：{retry_route}
```
