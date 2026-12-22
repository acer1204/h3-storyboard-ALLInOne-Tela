# H3 Storyboard Tela

在瀏覽器裡使用 ComfyUI 工作流「FeiHou Easy H3 tela Studio」：生成 MiniMax H3 影片、用 AI 寫提示詞、製作分鏡長片、管理任務和檔案。

一個 Python 程式加一個網頁，不必安裝任何 Python 套件。介面是繁體中文。

## 需要準備

| 項目 | 說明 |
|---|---|
| Windows 10 / 11 和 NVIDIA 顯示卡 | tela 引擎和模型的需求請看 [H3-tela Studio](https://github.com/FX-FeiHou/H3-tela-Studio) |
| Python 3.11 以上 | 安裝時勾選「Add python.exe to PATH」 |
| ComfyUI | 必須和本程式在**同一台電腦**。預設連線 `http://127.0.0.1:9997` |
| 外掛 [ComfyUI-FeiHou-Easy-H3](https://github.com/FX-FeiHou/ComfyUI-FeiHou-Easy-H3) | 開發時使用 v2.3.0；tela 引擎可在外掛裡或本程式的「引擎」頁下載 |
| FFmpeg | 影片資訊、縮圖、切點和合併都要用。放在 PATH，或在設定裡指定；Tela Studio 內附的也會自動使用 |
| LLM（選用） | OpenAI 相容、能看圖片的模型，例如 llama.cpp server。沒有它也能手寫提示詞和生成 |

不支援：Docker、ComfyUI 在另一台電腦。

## 安裝與啟動

1. 下載本專案（`git clone` 或 ZIP）。放在 ComfyUI 資料夾旁邊或它旁邊的 `tools/` 裡，就會自動找到 ComfyUI 的 `output` 和 `input`；放在別處時請在設定裡指定。
2. 啟動 ComfyUI。
3. 雙擊 `start.bat`，瀏覽器會開啟 `http://127.0.0.1:9995/`。第一次會先在本資料夾建立這個網站專用的 Python 環境（`venv`），不會用到、也不會改動 ComfyUI 或其他程式的環境。
4. 到「引擎」頁確認 tela 已就緒，到「系統設定」檢查 ComfyUI 連線；要用 AI 寫提示詞，就在那裡填入 LLM 位址。

也可以用命令列：

```
venv\Scripts\python server.py [--bind IP] [--port N] [--config FILE] [--data DIR] [--open] [--version]
```

`venv` 由 `start.bat` 在第一次啟動時建立。只用標準函式庫，所以也可以直接用 Python 3.11 以上的 `python server.py`。

按 Ctrl+C 結束。生成中的任務會留在 ComfyUI，下次啟動時自動接回，不會重複送出。

## 區域網路和它的風險

雙擊 `start_lan.bat`，手機或其他電腦就能用視窗裡顯示的位址連線。Windows 第一次可能會詢問防火牆，只勾選「私人網路」。

**本程式沒有密碼。** 開放後，同一個網路上的任何人都能看到你的影片、圖片和提示詞，也能生成和刪除檔案（刪除會先進回收桶）。只在信任的網路使用，不要用路由器轉埠或通道把它放到網際網路。

下列操作只有本機（`http://127.0.0.1:9995/`）能做：修改伺服器設定、停止或下載引擎、讀取資料夾製作包、製作 RefMod、重新讀取 Skills、清空歷史、清理暫存檔、永久刪除。詳細規則見 [使用說明](docs/USAGE.md#區域網路與安全)。

## 功能

- **四種模式**：多圖參考、人物替換、首尾幀、文生影片
- **模型與 LoRA**：LoRA 堆疊、配方、必載、觸發詞；送出前顯示實際生效的設定
- **進階**：分窗口、局部重繪、ControlNet、latent 二採、RelayVSR / SeedVR2 超分、RefMod（可從圖片製作）、Dial、白模、Viggle Remake 換人
- **長片**：分鏡 md、製作包、故事長片、影片替換長片；中斷後續跑、自動合併、保留原片聲音
- **AI 撰寫提示詞**：依模式選用 FeiHou Skills，寫完自動檢查；提示詞用簡體中文寫，介面顯示繁體對照
- **生成清單和一鍵全自動**：先寫完全部提示詞再逐一生成，關掉網頁也會繼續
- **任務與歷史**：重新啟動後保留佇列、即時預覽、取消、再來一次、比較、匯出 ComfyUI 工作流
- **媒體庫**：輸出檔、素材、合併影片、回收桶

單次生成預設以 10 秒（243 幀）為上限，更長時會先詢問。長片請用分窗口、分鏡 md 或製作包。

操作細節見 [docs/USAGE.md](docs/USAGE.md)。

## 模型檔案

放在 ComfyUI 的 `models` 底下。主模型、文字編碼器和 LoRA 可以放在子資料夾。缺少檔案時，網頁會在送出前說明檔名和位置，不會自動下載。

| 資料夾 | 檔案 | 用途 |
|---|---|---|
| `diffusion_models` | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | 多圖參考、人物替換 |
| `diffusion_models` | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` | 首尾幀、文生影片 |
| `diffusion_models` | `viggle_remake_swap_pruned_int8_convrot.safetensors` | Remake 換人（選用；只支援 swap，不支援 edit） |
| `text_encoders` | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 文字編碼器 |
| `vae` | `minimax_h3_video_vae_fp16.safetensors`、`minimax_h3_video_vae_int8_convrot.safetensors`、`minimax_h3_audio_vae_fp32.safetensors` | 影像與聲音 VAE；製作 RefMod 時三個要在同一個資料夾 |
| `loras` | `minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16.safetensors` | 預設「加速 LoRA」（多圖參考、人物替換） |
| `loras` | `minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors` | 預設「加速 LoRA」（首尾幀、文生影片） |
| `loras` | `pika_h3_flex_ref2va_v1_bf16.safetensors` | 預設「Pika Flex 6 步」（選用） |
| `vae_approx` | `taeh3_decoder_int8.safetensors` 或 `taeh3.safetensors` | 清楚的即時預覽（選用） |
| `model_patches` | 檔名含 `h3` 或 `minimax` 的 ControlNet | ControlNet（選用） |
| `latent_upscale_models` | 檔名含 `h3` 或 `minimax` 的 latent 放大模型 | latent 二採（選用） |
| `dials`、`refmods` | 各自的 `.safetensors` | Dial、RefMod（選用） |

- 主模型、文字編碼器和 LoRA 的**路徑不可含中文**，tela 會讀不到。網頁會標示並拒絕送出，不會改你的檔名。
- 選用功能的檔案只在 ComfyUI 主要的 `models` 資料夾搜尋，`extra_model_paths.yaml` 對它們無效。

## 設定

在網頁的「系統設定」修改，或把 `config.example.json` 複製成 `config.json` 再編輯。優先順序：命令列 > 環境變數 `H3TELA_<大寫名稱>` > `config.json` > 預設值。全部項目見 [docs/USAGE.md](docs/USAGE.md#設定項目)。

`config.json`、`data/` 和 `venv/` 已排除在 git 之外。LLM 位址和 API key 只存在 `config.json`，不會傳給瀏覽器，也不會寫進記錄檔。

## 計畫中

- 數字人與 MV 的提示詞寫法、多圖參考的 Remake 寫法、Remake edit 模型
- 連載故事、超長故事分章
- 自動檢查與重抽
- 串接長片（以上一段的結尾繼續）和多張分鏡圖組成的影片
- 成片修臉、去背
- 更多比例：2:3、3:2、4:5、5:4、1:2、2:1（目前可用自訂寬高）
- 簡體中文和英文介面
- Docker、ComfyUI 在另一台電腦

## 授權

本專案的程式碼採用 [MIT](LICENSE) 授權。

**`skills/feihou/` 不屬於 MIT。** 這些 Skills 由三層樓的小肥猴（FeiHou）製作，免費，僅限非商業使用。模型、ComfyUI 外掛和 FFmpeg 也各有自己的授權。完整說明見 [NOTICE.md](NOTICE.md)。

## 致謝

- [三層樓的小肥猴 / FX-FeiHou](https://github.com/FX-FeiHou)：Easy H3 外掛、H3-tela Studio 和 Skills
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI)
- MiniMax：H3 模型
- [h3-storyboard-ALLInOne](https://github.com/acer1204/h3-storyboard-ALLInOne)：介面和操作方式的來源

本專案是獨立作品，與上述作者和公司沒有隸屬關係。
