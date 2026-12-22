# 第三方內容與授權範圍

本專案自己的程式碼採用 MIT 授權（見 `LICENSE`）。下面的內容不同，或另有來源。

## FeiHou Skills（`skills/feihou/`）：不屬於 MIT

- 作者：三層樓的小肥猴（FeiHou）
- 來源：H3-tela Studio 2.5 的 `assets/skills/`，https://github.com/FX-FeiHou/H3-tela-Studio
- 使用條件：作者標示「免費，僅限非商業使用」
- 檔案內容未修改；各 skill 內附的 MiniMax 官方 skill 資料夾沒有收錄。版本見 `skills/feihou/NOTICE.md`
- 本專案只把文字當作寫提示詞的規則讀取，不執行裡面的腳本

要用於商業用途，請先取得作者同意，或移除 `skills/feihou/`（其餘功能仍可使用，只有 AI 撰寫提示詞會停用）。

## h3-storyboard-ALLInOne（MIT）

介面樣式、部分頁面程式與操作方式來自 https://github.com/acer1204/h3-storyboard-ALLInOne

> MIT License
>
> Copyright (c) 2026 acer1204
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## 需要另外安裝，不在本專案內

| 軟體 | 來源 | 說明 |
|---|---|---|
| ComfyUI | https://github.com/comfyanonymous/ComfyUI | 只透過 HTTP 和 WebSocket 連線 |
| ComfyUI-FeiHou-Easy-H3 | https://github.com/FX-FeiHou/ComfyUI-FeiHou-Easy-H3 | GPL 授權的外掛。本專案不含它的程式碼、範本或提示文字；這些文字在執行時才從外掛讀取並顯示 |
| H3-tela Studio（tela 引擎） | https://github.com/FX-FeiHou/H3-tela-Studio | 由外掛安裝與啟動 |
| FFmpeg | https://ffmpeg.org/ | 只當外部程式呼叫 |

MiniMax H3 和其他模型各有自己的授權，使用前請看模型頁面的說明。

## 修改本專案前的檢查

- 沒有從 GPL 外掛複製程式碼、範本或提示文字
- 沒有修改 `skills/feihou/` 裡的檔案
- 沒有放入 LLM 位址、API key、個人路徑、測試用的照片或影片
