# 重试修正提示词模板

重试必须按问题类型定向修正。不要把所有问题混在一个大提示词里；每次只修一个主要问题，并明确不改变其他内容。

## VPR 或几何失败：回原图重生成

适用：视角、裁切、比例、透视、边界、建筑、招牌、中文文字、路牌、护栏、道路几何等发生变化。

```text
上一轮失败原因：{failure_summary}

从原图重新生成，不要在错误结果图上继续修。
This must be a same-photo conservative flood retouch.
Keep camera view, crop, image ratio, perspective, road geometry, and all borders exactly unchanged.
Do not rotate, straighten, upright, correct orientation, normalize composition, or make the scene look more level.
Preserve fixed VPR landmarks and Chinese text glyphs exactly.
Only add {level} floodwater on the existing road and low-lying areas.
Apply the {weather_mode} weather rule without reconstructing the scene.
If the source image is rotated or tilted, preserve the exact image orientation but infer the real physical ground plane correctly. Floodwater must lie only on real ground, pavement, entrance floor, road, and curb-adjacent low areas; never paint water texture onto vertical walls, building facades, signboards, gates, fences, or image side borders. Never create a vertical water-texture band following the image edge or side border.
```

## 水深不足：在上一张结果图上只加强水面

```text
上一轮问题：水深不足或水面不连续。

Edit only the previous result.
Only strengthen floodwater on the existing road surface, low-lying areas, crosswalk areas, curb-adjacent areas, and tire-contact zones. For light flooding, make the shallow water continuous across the main visible road and foreground low areas; connect isolated puddles into one thin shallow water sheet, but do not make it deep enough to look moderate.
Do not change camera view, crop, image ratio, perspective, road geometry, borders, buildings, signs, Chinese text, vehicles, people, sky, or weather style.
Do not rotate, straighten, upright, correct orientation, normalize composition, or make the scene look more level.
If the image is rotated or tilted, strengthen water only on the real physical ground plane. Do not add water texture to vertical walls, facades, gates, fences, signboards, or image side borders. Never create a vertical water-texture band following the image edge or side border.
Target level: {level}.
```

## 水深偏深：在上一张结果图上只降低水深

```text
上一轮问题：水深超过目标等级。

Edit only the previous result.
Only reduce the floodwater depth to match {level}.
Keep all scene structure, fixed landmarks, dynamic objects, sky, lighting, and weather unchanged.
Do not remove the flood effect completely.
```

## 天气不一致：只修天气光照

```text
上一轮问题：天气版本不符合 {weather_mode}。

Edit only weather and lighting.
Do not change water depth, water extent, camera geometry, image borders, buildings, signs, Chinese text, vehicles, people, road layout, or fixed street objects.
For overcast, make sky, buildings, vehicles, trees, road surface, and floodwater share coherent diffuse lighting.
For non_overcast, restore the original sky and natural weather feeling while keeping the floodwater.
```

## 动态物体不自然：只修接触关系

```text
上一轮问题：动态物体与水面接触不自然。

Only fix the low-contact relationship between dynamic objects and floodwater.
Add natural wet contact, reflection, partial low-level occlusion, or small ripples where needed.
Do not change the number, identity, position, pose, or main shape of vehicles, pedestrians, or riders.
Do not alter fixed VPR landmarks or camera geometry.
```
