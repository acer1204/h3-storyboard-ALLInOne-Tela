"""Turns an error text of ComfyUI, the plugin or the engine into a title and an advice (F149). Pure."""
from __future__ import annotations

import re

from .security import public

MAX_RAW = 6000

_SMALLER = "把尺寸或秒數調小；長片改用分窗口或分鏡；確認 Spark 是「開」，並先到「引擎」頁按「釋放顯示卡記憶體」再試一次。"
_RECHECK = "到「引擎」頁按重新檢查，確認 H3-tela Studio 還在原來的位置，再試一次。"
_MEDIA = "到素材區檢查這張卡，重新選檔後再送出。"
_MD = "打開分鏡 md，照訊息修改這一塊後重新送出。"

# (code, pattern, title, advice). The first match wins: special cases stand before general ones.
_RULES: list[tuple[str, str, str, str]] = [
    ("oom", r"out of memory|outofmemory|cuda_error_out_of_memory|(?<![a-z])OOM(?![a-z])|not enough (?:gpu )?memory|vram budget|显存不足|爆显存",
     "顯示卡記憶體不足", _SMALLER),
    ("ram", r"bad_?alloc|DefaultCPUAllocator|\bMemoryError\b|Unable to allocate|paging file|error 1455\b",
     "電腦記憶體不足", "關閉其他程式，或縮短這一段的長度後再試一次。"),
    ("disk_full", r"no space left|disk full|not enough space on the disk|WinError 112|Errno 28",
     "磁碟空間不足", "到「系統設定 → 磁碟空間」清理，或清空回收桶後再試一次。"),
    ("driver", r"driver (?:is )?too old|update your (?:nvidia )?driver|driver version is insufficient|驱动.{0,6}(?:太旧|过旧|更新)|nvcuda",
     "顯示卡驅動程式太舊", "更新 NVIDIA 驅動程式後重新啟動電腦。"),
    ("no_gpu", r"no (?:cuda|gpu) device|no cuda-capable|cuda (?:is )?not available|找不到.{0,8}显卡|没检测到 NVIDIA",
     "引擎找不到顯示卡", "檢查「引擎」頁選的顯示卡，並確認驅動程式正常。"),
    ("path_not_ascii", r"路径里有中文|硬链接|hard ?link|名字带中文|建链接也没成功|找不到能放 tela 临时文件的英文路径",
     "模型檔名含中文，tela 無法讀取", "把模型或 LoRA 的檔名與資料夾改成英文後，重新讀取模型清單。"),
    ("lora_missing", r"要用的 LoRA 不在|lora.{0,40}(?:not found|no such file|does not exist)",
     "找不到這個預設需要的 LoRA", "下載缺少的 LoRA 放進 models/loras，或改用其他採樣預設。"),
    ("model_missing", r"模型文件不在了|模型目录里没找到|模型目录的 vae 里没找到|找不到模型文件|(?:checkpoint|model|safetensors).{0,60}(?:not found|no such file|does not exist)",
     "找不到模型檔", "檔案可能被移動或改名。重新讀取模型清單，再選一次。"),
    ("model_bad", r"unreadable model|not a pruned|needs? (?:a |the )?pruned|pruned (?:file|model|checkpoint) (?:is )?(?:needed|required)|要.{0,8}pruned|unsupported (?:tensor|model|architecture)|invalid safetensors|header too large|missing (?:tensor|key)|shape mismatch|size mismatch",
     "引擎讀不了這個模型", "tela 需要檔名含 pruned 的 MiniMax H3 模型。檢查主模型與 LoRA 是否選對，檔案是否下載完整。"),
    ("engine_missing", r"没找到可用的 tela|读不出 tela 的版本|tela_executable",
     "找不到可用的 tela 引擎", _RECHECK),
    ("engine_load_timeout", r"加载模型超过",
     "載入模型太久，引擎已停止", "關閉其他占用顯示卡的程式後再試一次。"),
    ("engine_load", r"tela 加载模型时退出了|failed to load (?:the )?model",
     "引擎載入模型時結束了", "看下方原始訊息。常見原因：顯示卡記憶體不足、模型檔不完整、選到不支援的模型。"),
    ("engine_stopped", r"连不上 tela 后台|后台在生成时退出了|connection (?:refused|reset|aborted)|remotedisconnected",
     "引擎在執行中停止了", "可能是有人按了停止引擎，或引擎當掉。再送一次即可，模型會重新載入。"),
    ("engine_start", r"tela 启动不了|tela 运行不起来|没有返回任务编号|failed to (?:launch|start)",
     "引擎無法啟動", _RECHECK),
    ("engine_refused", r"tela 拒绝了请求",
     "引擎不接受這組設定", "看下方原始訊息，先把「進階設定」裡的「附加功能」都關掉再試一次。"),
    ("engine_output", r"输出的视频没有画面",
     "引擎沒有產生畫面", "換一個種子再試一次；一再發生時請改用預設參數。"),
    ("face_model_missing", r"insightface|scrfd|det_10g|buffalo_l",
     "白模缺少找臉用的模型或套件", "需要兩樣東西：insightface 官方的 buffalo_l（放在 ComfyUI/models/insightface/models/buffalo_l/），以及 ComfyUI 的 Python 環境裡的 "
     "insightface 套件。裝好後重新啟動 ComfyUI；或把面部處理改成「不處理」。"),
    ("white_missing", r"depth[- ]anything|selfie_multiclass|mediapipe",
     "白模需要的模型不齊", "把缺少的模型放好，或把面部處理改成「不處理」。"),
    ("prompt_empty", r"先写提示词|分镜 \d+ 没有提示词",
     "沒有完整提示詞", "寫好「完整提示詞」後再送出。"),
    ("remake_model_missing", r"viggle_remake|Remake 6 步",
     "Remake 需要專用模型", "主模型選 viggle_remake，或改用其他採樣預設與模式。"),
    ("remake_media_missing", r"Viggle Remake 要视频 1|人物替换（Remake）需要",
     "Remake 需要影片 1 和人物圖", "放入影片 1，再加至少一張人物圖或一個 RefMod。"),
    ("controlnet", r"ControlNet", "ControlNet 設定不能執行", "檢查 ControlNet 模型、控制來源與起訖；它不能和局部重繪或分窗口一起用。"),
    ("inpaint", r"局部重绘", "局部重繪的素材不對", "檢查影片 1 與遮罩卡，再重新送出。"),
    ("upscale", r"放大|upscal|二次采样|二采|latent second pass", "放大步驟不能執行", "檢查放大模型是否齊全，或先關閉放大。"),
    ("media_missing", r"在 Media 里是空的|放要换人的原视频|至少放一张人物图|要在 Media 的视频 1|需要至少一个?参考视频|需要参考视频 1|video 1 (?:is )?(?:missing|empty|required)|找不到这段视频|Embedded media file does not exist",
     "缺少需要的素材", _MEDIA),
    ("media_bad", r"不是有效的图片|读不了视频|Invalid data found|moov atom|could not decode|cannot identify image|读不出画面|没有画面|读不到画面",
     "素材檔案讀不了", _MEDIA),
    ("md_invalid", r"第 \d+ 行|检查 md|原片直出|(?<!\w)@(?:passthrough|mode|range|split|transition|segment|pictures|aspect|blur_people|relay|continue|sound|face_\w+)\b|没有这个块号|不存在的块号|只接受块号|FEIHOU_SHOT|分镜 md[：:]|md_path|\bmd 文件|无法识别的时间",
     "分鏡 md 有錯誤", _MD),
    ("pack_invalid", r"制作包|production[_ -](?:shot|pack)|package_id|分镜加载器|shotlist|\bpackage (?:path|folder|escapes|has|/)|unsafe (?:windows )?package|not in this package|\bZIP (?:exceeds|contains|files)|接续视频|前序视频|transition must be|ordered (?:image|video) references|reference audio needs|missing image: |\basset \S+ (?:has|is) ",
     "製作包無法使用", "重新匯入製作包並按「準備」，再送出一次。"),
    ("form_invalid", r"面板的设置读不出来|h3_bundle|h3_context|h3_media|Value not in list|Required input is missing|value_not_in_list|prompt_outputs_failed_validation|invalid_prompt",
     "ComfyUI 不接受這個工作流程", "重新讀取模型清單後再試；一再發生時請更新 FeiHou Easy H3 外掛。"),
    ("node_missing", r"does not exist\. The custom node|missing_node_type|class_type|Node '.+' not found",
     "ComfyUI 缺少需要的節點", "安裝或更新 FeiHou Easy H3 外掛，再重新啟動 ComfyUI。"),
    ("prefix_invalid", r"outside the output folder|output folder|invalid (?:file ?name|path)",
     "輸出檔名不能使用", "檢查「輸出」的檔名前綴，不能離開 output 資料夾。"),
    ("permission", r"PermissionError|Permission denied|WinError (?:5|32)\b|Access is denied",
     "檔案被占用或沒有權限", "關閉正在使用這個檔案的程式後再試一次。"),
    ("file_missing", r"FileNotFoundError|No such file or directory|WinError [23]\b|\[Errno 2\]",
     "執行時找不到檔案", "檔案可能剛被移動或清除。重新選素材後再送出。"),
    ("engine_failed", r"tela 生成失败",
     "引擎生成失敗", "原因在下方原始訊息。先把「進階設定」裡的「附加功能」都關掉，或換一個種子再試一次。"),
]
_COMPILED = [(code, re.compile(pattern, re.I | re.S), title, advice) for code, pattern, title, advice in _RULES]


def explain(raw: str) -> dict[str, str]:
    """{code, title, advice, raw}: our explanation next to the original text (without absolute paths)."""
    original = str(raw or "").replace("\x00", "").strip()
    shown = str(public(original))
    if len(shown) > MAX_RAW:
        shown = shown[:MAX_RAW] + "…"
    for code, pattern, title, advice in _COMPILED:
        if pattern.search(original):
            return {"code": code, "title": title, "advice": advice, "raw": shown}
    if not original:
        return {"code": "unknown", "title": "執行失敗，沒有收到原因",
                "advice": "看 ComfyUI 視窗的訊息；多半再送一次就會好。", "raw": ""}
    return {"code": "unknown", "title": "執行失敗", "advice": "原因在下方原始訊息。修改設定後再送一次。", "raw": shown}
