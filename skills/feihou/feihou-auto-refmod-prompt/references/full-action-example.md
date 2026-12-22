# 完整动作参考：十五秒单镜头

本例保留本次最后修改的提示词：人物为 Video 1，完整动作源为 Video 2，神社为 Picture 1。只使用一组完整动作，不需要 Video 3，不循环、不分段切换。源动作须实际提供完整十五秒的可用参考；不从潜帧数推算源时长。

本例的构图、场景和音乐供按新任务替换。人物只绑定参考和演出身份，不复述外貌服装；本例的单镜头要求不适用于所有任务。此前用户反馈该配置可复刻动作；本次文本更新没有重新生成视频。

```text
subject_definitions:
<Subject 1> is the woman from <Video 1>, the dancer.
<Subject 2> is the complete fifteen-second dance choreography performed in <Video 2>, providing the full movement sequence, coordinated gestures, footwork, weight shifts, transitions, and rhythm.
<Subject 3> is the traditional Japanese shrine environment in <Picture 1>, featuring a red-painted main hall with a dark tiled roof, stone lanterns, a stone-paved path, and blooming cherry blossom trees.

summary:
[reference generation] The target video is a fifteen-second, single-shot anime dance performance featuring <Subject 1> in <Subject 3>. Throughout the entire video, <Subject 1> performs the complete choreography of <Subject 2>, following its original movement order, timing, and rhythm from beginning to end. A fixed frontal full-body camera captures the entire performance without cuts.

retention_analysis:
<Subject 1> (appears throughout [Shot 1]): fully_preserved - the referenced character identity is retained.
<Subject 2> (guides the complete fifteen seconds of [Shot 1]): attribute_transfer - transfer the full choreography to <Subject 1>, preserving its opening movement, complete sequence, transitions, timing, rhythm, and ending movement. Exclude the source performer's appearance, clothing, background, camera work, and visual style.
<Subject 3> (appears throughout [Shot 1]): fully_preserved - retain the shrine architecture, stone lanterns, stone-paved path, and cherry blossom trees as the consistent environment.

detailed_description:
The target video uses polished cel-shaded 2D anime rendering, clean line art, and soft daylight. Shrine red, blossom pink, and stone grey establish the environmental color palette.

[Shot 1] A fixed frontal full-body view establishes <Subject 3>. The red shrine hall stands behind the stone-paved path, framed by stone lanterns and blooming cherry blossom trees. <Subject 1> occupies the center of the frame, facing the camera at the beginning of the performance. Her entire body, both hands, and both feet remain visible, with generous space above, below, and beside her for the complete dance. The path provides a clear performance area, and the background stays sufficiently separated to keep every change in posture readable.

From the opening frame through the end of the fifteen-second shot, <Subject 1> performs the complete choreography of <Subject 2>. Begin with its original opening movement and follow the entire sequence chronologically through its ending movement. Match the timing of the referenced actions across the full duration, retaining the original rhythm, movement accents, pauses, and transitions wherever they occur. Do not substitute a short excerpt, repeat an earlier passage, skip an intermediate movement, or accelerate the sequence to reach the ending.

Her arm movements, hand gestures, steps, torso coordination, and weight shifts follow the choreography as one connected performance. Preserve the relationship between upper-body gestures and lower-body movement rather than replacing the dance with a collection of isolated poses. Where the choreography changes direction or emphasis, her body moves continuously through the corresponding transition, with believable balance and consistent body proportions.

Her feet maintain convincing contact with the stone path during grounded movements. Shifts of balance pass through the supporting leg before the next movement develops, rather than sliding the body across the ground. Contact shadows respond consistently to the changing distance between her feet and the path. Keep both hands readable when they pass in front of the torso, and keep the framing wide enough that the referenced movement never becomes cropped by the image boundary.

Subtle footfalls and light clothing rustles follow the visible movements, while quiet outdoor shrine ambience remains beneath the continuous music. The camera stays stationary at a constant distance, and the shrine background remains stable. Preserve the complete final movement of <Subject 2> within the fifteen-second duration, without adding an unrelated finishing pose. The uninterrupted shot ends without cuts, zooms, close-up inserts, or changes of viewpoint.

overall_soundscape:
Quiet outdoor shrine ambience continues throughout, with subtle footfalls and light clothing movement synchronized to the visible dance.

non_diegetic_music:
A continuous 132 BPM, 4/4 Japanese electronic pop track with driving drums, a melodic synth lead, and non-semantic vocal chops. Maintain a steady rhythmic drive throughout the fifteen-second performance without changing the timing of the referenced choreography to fit the music.
```
