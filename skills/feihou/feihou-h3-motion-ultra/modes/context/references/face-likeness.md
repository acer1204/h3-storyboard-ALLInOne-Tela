# 近景脸不像参考图：原因和对策

## 现象

全身远景时脸像参考图，一到半身、胸像、脸部特写就明显像原片里的人。加大头图也不够，关掉 Remake LoRA 反而好一点。

## 原因

Remake 把原片按像素对齐当画布，模型会尽量保留画布上看得清的东西。远景里原人物的脸只有几十个像素，提示词和参考图说了算；近景里原人物的脸占了大半个画面、五官清清楚楚，原片的脸就压过了参考图。

## 对策（按顺序用）

1. **大头图放图卡 2**：设定图只管发型、衣服、身材；五官全部指向 `<Picture 2>`。见 `prompt-template.md`。
2. **原片白模**：「H3动作迁移预处理」节点在编码 `<Video 1>` 前，用人脸检测（默认 SCRFD `scrfd_det_10g`）找到要换的人，把他整个头部（头发 + 脸）画成灰色深度图，原片的五官和发型就进不了模型，只留下头的位置、朝向、表情起伏和嘴型。
   - 确认换人的块白模是开着的：Remake / `@mode swap` 的块看预处理节点的「原片白模」开关；H3 原生的块要在块里写 `@face_mode white`（见 `md-format.md`）。块里写了 `@face_mode off` 的要删掉。
   - 画面里还有不换的人露脸：写 `@blur_people`，只处理要换的人（见 `md-format.md`），不然可能处理到不换的人。
   - 提示词里配套写：`<Her/His> head in <Video 1> is shown as a grey depth model on purpose; only the position, movements and expressions of <her/his> head, eyes and mouth are taken from it.`，`retention_analysis` 不保留清单加 `the grey depth model over <her/his> head`，`detailed_description` 加 `<Her/His> face is sharp and clear in every frame, with natural skin and hair, as sharp as the rest of the frame.`
3. **对比句**：写出原人物最显眼的五官特征并逐条否定（`not <特征 1>, not <特征 2>…`），把模型从原片的脸上拉开。

## 白模之后还要注意的

白模保留了原片的表情和嘴型，脸像不像和对口型不再互相拉扯，不用在两者之间取舍。

模型仍会跟着原声动嘴——别人说话时替换的人也可能动嘴。用“只在自己说话时动嘴”那句压住（`field-lessons.md`）。

表情照样按时间写出来（`prompt-template.md` 第 5 节），换上去的人更稳地跟住原片的表情变化。

## 不要做的

- 用户说“不像”就是不像，人对脸比模型敏感得多；不要去量相似度、不要争辩，直接加强。
- 不要提议第三方修脸 / 换脸 / 后期修脸工具，也不要提议另外的修脸流程。
- 不要再用“钉帧”（拿重绘的帧当关键帧钉住），实测无效。
- 不要堆很多张参考图（重绘的半身、侧脸……）：一张多角度设定图 + 一张大头图就够。
