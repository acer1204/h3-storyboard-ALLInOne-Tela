---
name: feihou-dance
description: 小肥猴舞蹈动作迁移：用 MiniMax H3 Ref2VA（FeiHou Easy H3 动作迁移工作流）做舞蹈视频，开工先让用户二选一：「动作迁移」（人物图里的人在新场景里跳参考视频的舞，背景来自场景图或文字）或「人物替换」（保留原视频的背景、镜头和动作，只把舞者换成人物图里的人）。写六段式提示词或可直接跑的分镜 md，含全身图与脸部特写分工、开头背景锁定、真实画质、不时变化的表情、动态灯光下人物受光、摄像机跟随舞者摆动等实测写法。只要用户提到跳舞、舞蹈视频、舞蹈迁移、舞蹈换人、把舞换到某人身上、改写舞蹈提示词，都用这个 skill，即使没说“动作迁移”。先口播再跳舞用 feihou-h3-talk-dance；不是跳舞的普通人物替换和动作迁移用 feihou-h3-motion-ultra。不负责运行 ComfyUI 或生成视频。
compatibility: Portable to any agent that can read local files — no external API calls; generating the video needs a local ComfyUI with the FeiHou Easy H3 nodes (Media / Setup / 分镜提示词 / 动作迁移分段 / 动作迁移收束).
trigger-words: [舞蹈动作迁移, 舞蹈迁移, 舞蹈换人, 舞蹈人物替换, 跳舞视频, 舞蹈提示词, dance transfer, dance swap]
---

# 小肥猴舞蹈动作迁移

> **版本 2026-11-14 · 通用写法（不带具体题材的范例，人物不限性别）；分镜 md 字段一律写英文、参数用英文逗号分隔；开工先选「动作迁移 / 人物替换」；含开头背景锁定、脸部特写只加强面部、动态灯光下人物受光、摄像机跟随舞者摆动。** 回答里带一句版本号，方便核对。三处副本内容一致：`F:\Codex\H3\skills\feihou-dance`、`C:\Users\wangfan\.claude\skills\feihou-dance`、`C:\Users\wangfan\.agents\skills\feihou-dance`。

## 第一步：让用户选功能（每次开工都做）

用环境自带的选择框问（Claude Code 的 `AskUserQuestion`、Codex 的 `request_user_input`；没有就列编号选项），第一题固定是：

**「这次要做哪一种？」**

| 选项 | 背景和环境 | 镜头 | 动作 | 人物 | 任务类型 |
|---|---|---|---|---|---|
| **动作迁移** | 场景图 > 用户文字 > 人物图的环境 | 默认跟 `<Video 1>`，用户可另外指定 | 来自 `<Video 1>` | 来自人物图 | `[reference generation]` |
| **人物替换** | 全部保留 `<Video 1>` | 全部保留 `<Video 1>` | 来自 `<Video 1>` | 来自人物图 | `[video editing + audio reuse]` |

- 用户已经写明「换到某个场景跳」或「背景不变只换人」，就算选好了，直接说明按哪种做，不再问。skill 名字里的「动作迁移」不算用户选了迁移。
- 想改背景、灯光却选了人物替换时，说明这些属于动作迁移，让用户改选。
- 同一个框里一起问：提示词语言（中文，标签和字段名保持英文／英文）。其余问题见 `references/intake.md`。

选完只读对应的规则：**动作迁移读 `references/transfer-rules.md`，人物替换读 `references/swap-rules.md`。** 两边都先读 `references/dance-field-notes.md`（用户提过的舞蹈优化要求和实测结论）。

## 两种交付

- **改写或单段提示词**：用户贴一份提示词要改写，或视频是单镜头且不超过 5 秒左右。只交六段式提示词，放进代码块方便复制，不跑切点检测。
- **完整舞蹈视频**：交分镜 md，能拖进「分镜提示词」节点一次跑完，走下面的工作流程。

## 工作流程（完整舞蹈视频）

1. **确认素材**：按 `references/intake.md` 检查，缺了先说缺什么。
2. **分析舞蹈视频**：用有 torch 的 Python（如 `F:\Ai\ComfyUI-aki-v3.2\python\python.exe`）运行
   `scripts/detect_cuts.py <视频> --json <临时目录>\cuts.json`，再用 `scripts/review_blocks.py` 出拼图逐块复核（步骤见 `references/shot-prompts-md.md`）。没装 TransNetV2 时先问用户，同意才运行 `scripts/install_transnetv2.py`。看清景别、画面上下边界、人物位置、运镜和有几个舞者。
3. **分块**：按硬切分块。连续镜头每 5 秒一个 `@split`；块内各段共用一份提示词。规则见选定模式的规则文件和 `references/shot-prompts-md.md`。人物替换有多个角色时，先按 `references/role-census.md` 做角色普查。
4. **写提示词**：按选定模式的模板写，短而准（`references/prompt-style.md`），用户补充的要求优先于默认写法。
5. **自检**：跑规则文件末尾的清单，确认没有 TODO、没有悬空标签。
6. **交付**：`<素材根目录>\分镜_舞蹈.md`，并写明运行要点（规则文件里有）。切点 JSON、拼图等中间文件放会话临时目录。用户要求改提示词时直接覆盖当前 md，用户说要新版本才另存。

## 标签和语言

- 分镜 md 里一律写规范标签 `<Picture N>`、`<Video N>`、`<Audio N>`、`<Subject N>`。
- 用户贴来的提示词是 `@图片1` 写法、要贴回 Setup 的，保留 `@` 写法，这样可以直接粘贴。
- 中文模式：正文中文；标签、六个字段名、`fully_preserved` 等关系标记、任务类型都保持英文。`references/h3-six-section-rules.md` 里“全部英文”的要求只在英文模式下适用。
- 用户中途改语言时整份重写。

## 资料

- `references/intake.md`：开工选择框和素材检查。
- `references/transfer-rules.md`、`references/swap-rules.md`：两种模式的规则、模板、自检和运行要点。
- `references/dance-field-notes.md`：舞蹈优化要求和实测结论，含灯光、镜头的写法。
- `references/h3-six-section-rules.md`：六段式规则。`references/prompt-style.md`：短而准写法。
- `references/shot-prompts-md.md`：分镜 md 字段（`@range`、`@pictures`、`@split`、`@continue`、`@sound`、`@passthrough`）。
- `references/role-census.md`：多角色普查，人物替换片子里有多人时用。
- `references/field-notes-2026-10-25.md`：换不掉人、接线、颜色问题的排查记录。
