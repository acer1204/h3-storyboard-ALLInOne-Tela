# 分时间段动作参考：前五秒 + 后十秒

本例假设 Video 3 已实际加载：Video 1 提供人物，Video 2 提供前五秒动作，Video 3 提供后十秒循环动作，Picture 1 提供神社。这里是目标时间表，不是源视频截取点。

| 目标时间 | 动作角色 | 来源 | 处理 |
| --- | --- | --- | --- |
| 0–5 秒 | Subject 2 | Video 2 | 连续动作段，不默认循环 |
| 5–15 秒 | Subject 3 | Video 3 | 按用户要求循环，持续十秒 |

本例按要求只有一个镜头，五秒处只改变动作参考，不把单镜头作为所有任务的默认值。人物只绑定参考与演出身份，不复述外貌服装。若用户没有要求循环，应删除循环要求；如果用户随后改成完整使用 Video 2，改用完整动作范例并清除 Video 3 和旧时间段。本分段范例没有新增视频生成验证。

```text
subject_definitions:
<Subject 1> is the woman from <Video 1>, the dancer.
<Subject 2> is the dance choreography performed in <Video 2>, providing the movement sequence, coordinated gestures, footwork, weight shifts, and rhythm for the first five seconds.
<Subject 3> is the dance choreography performed in <Video 3>, providing the recognizable movement sequence and repeatable dance cycle for the following ten seconds.
<Subject 4> is the traditional Japanese shrine environment in <Picture 1>, featuring a red-painted main hall with a dark tiled roof, stone lanterns, a stone-paved path, and blooming cherry blossom trees.

summary:
[reference generation] The target video is a fifteen-second, single-shot anime dance performance featuring <Subject 1> in <Subject 4>. During the first five seconds, <Subject 1> performs the choreography of <Subject 2>. From five seconds until the end, she performs the choreography of <Subject 3> in a continuous loop. A fixed frontal full-body camera captures the entire performance without cuts.

retention_analysis:
<Subject 1> (appears throughout [Shot 1]): fully_preserved - the referenced character identity is retained.
<Subject 2> ([Shot 1], first five seconds): attribute_transfer - transfer its choreography to <Subject 1>, preserving the recognizable movement sequence, body coordination, gestures, footwork, and rhythm. Exclude the source performer's appearance, clothing, background, and visual style.
<Subject 3> ([Shot 1], from five to fifteen seconds): attribute_transfer - transfer its choreography to <Subject 1> and repeat its recognizable dance cycle throughout this ten-second interval, connecting repetitions smoothly. Exclude the source performer's appearance, clothing, background, and visual style.
<Subject 4> (appears throughout [Shot 1]): fully_preserved - retain the shrine architecture, stone lanterns, stone-paved path, and cherry blossom trees as the consistent environment.

detailed_description:
The target video uses polished cel-shaded 2D anime rendering, clean line art, and soft daylight. Shrine red, blossom pink, and stone grey establish the environmental color palette.

[Shot 1] A fixed frontal full-body view establishes <Subject 4>. The red shrine hall stands behind the stone-paved path, framed by stone lanterns and blooming cherry blossom trees. <Subject 1> occupies the center of the frame, facing the camera as the performance begins. Her entire body, both hands, and both feet remain visible, with generous space around her for the dance. Keep the path clear enough that every step and shift in balance can be read against the ground.

During the first five seconds, <Subject 1> performs a continuous passage of the choreography of <Subject 2>. Her arm movements, hand gestures, steps, torso coordination, and weight shifts follow that reference in their original order. Preserve the recognizable relationship between upper-body gestures and lower-body movement rather than replacing the choreography with unrelated poses. Her feet maintain believable contact with the stone path, producing subtle footfalls as the support changes from one leg to the other. During this interval, <Subject 2> alone supplies the choreography.

At 00:05.000, <Subject 1> switches to the choreography of <Subject 3>. Connect the ending position of the first passage to the opening movement of the second through a brief, natural transfer of weight. The transition occurs entirely within the uninterrupted shot, without a pose snap, teleportation, or camera change.

For the remaining ten seconds, <Subject 1> performs the choreography of <Subject 3> in a continuous loop. Retain its recognizable movement order, coordinated gestures, footwork, and rhythm through each repetition. Connect the ending movement of each cycle naturally to the beginning of the next. Keep her body moving through these joins, avoiding freezes or visible resets. During this interval, <Subject 3> alone supplies the choreography; do not return to the earlier movement sequence.

Throughout the performance, grounded steps carry visible weight rather than sliding across the path. Contact shadows stay consistent with each foot placement. Light movement sounds accompany the steps, with quiet outdoor ambience beneath the continuous music. The camera remains stationary at a constant distance, and the shrine background stays stable. Keep the performance readable through the final movement, with enough lateral space for the full motion. The shot continues through the final frame without cuts, zooms, close-up inserts, or a change of viewpoint.

overall_soundscape:
Quiet outdoor shrine ambience continues throughout, with subtle footfalls and light clothing movement following the dance. Maintain continuous ambience across the choreography change at five seconds.

non_diegetic_music:
A continuous 132 BPM, 4/4 Japanese electronic pop track with driving drums, a melodic synth lead, and non-semantic vocal chops. Maintain a steady rhythmic drive throughout the fifteen-second performance, with no musical break at the choreography change.
```
