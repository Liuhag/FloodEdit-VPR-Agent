# 第一轮基础生成提示词模板

使用 Codex 内置图像生成/图像编辑能力时，优先采用短而明确的模板。模板可以中英结合，但必须保留固定识别物锁定、水深等级和天气版本约束。

## 通用模板

```text
任务：对上传的街景照片进行同图编辑，生成 {level} 洪涝版本，天气版本为 {weather_mode}。

核心约束：
1. This is a same-photo flood retouch, not scene reconstruction.
2. Keep the original camera view, crop, image ratio, perspective, road geometry, image orientation, and all image borders unchanged.
3. Do not zoom, crop, reframe, outpaint, expand, complete, reconstruct, rotate, straighten, upright, correct orientation, normalize composition, or make the scene look more level.
4. Preserve all fixed VPR landmarks: building facades, shop signs, Chinese text glyphs, road signs, traffic signs, railings, curbs, road boundaries, poles, tree trunks, and fixed street furniture.
5. Add floodwater only on the existing road surface, low-lying ground, curb-adjacent areas, crosswalk areas, and tire-contact zones.
6. If the source photo is rotated or tilted, preserve that exact image orientation and all borders, but infer the real physical ground plane correctly. Floodwater must lie on real ground, pavement, road, entrance floor, and low curb areas only; do not paint water onto vertical walls, building facades, signboards, gates, fences, image side borders, or any non-ground surface. Never create a vertical water-texture band following the image edge or side border.
7. Let movable dynamic objects such as cars, pedestrians, bicycles, and other vehicles be handled naturally by the image editing process; do not over-protect them in a way that prevents the target floodwater depth from being achieved.

目标水深：
{level_rule}

目标天气：
{weather_rule}

输出：一张保持地点身份不变的 StreetFlood 图像。
```

## level_rule 填充

- `light`：create a continuous thin shallow water sheet across the main visible road and foreground low areas, not merely wet asphalt, isolated puddles, or local reflections; connect small puddles into one shallow water surface while keeping most markings, curbs, wheel outlines, and road texture visible. If pedestrians are visible, water should stay below or just around ankle level.
- `moderate`：create continuous opaque muddy water clearly deeper than light; zebra stripes and low road markings should be invisible or almost invisible; most visible tires should be largely submerged. If pedestrians are visible, water should rise above the ankles but remain below the knees.
- `severe`：create continuous deep muddy floodwater, the strongest level; zebra stripes, low road markings, curbs, and vehicle tires should be almost invisible because they are covered by floodwater. If pedestrians are visible, water should be around knee level, clearly higher than moderate flooding.

## weather_rule 填充

- `non_overcast`：do not edit the sky or weather; preserve original daylight, cloud style, brightness, and natural weather feeling; only add floodwater and wet road effects.
- `overcast`：make sky, buildings, vehicles, trees, road surface, and floodwater share coherent diffuse overcast lighting; remove direct sunlight, warm highlights, hard shadows, and bright mirror-like reflections.
