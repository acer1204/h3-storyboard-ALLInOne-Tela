# H3 Storyboard Tela: architecture and contracts (v1.01.00)

This document is binding for all builders. It settles names, shapes and ownership. Where it is silent, follow the inputs in this order: `00-DECISIONS.md`, `FEATURES.md` "Corrections: tela", `PROMPTING.md`, "Corrections: reference", the F-rows and contracts C1-C9, then the detailed notes. Where this document deliberately differs from a note it says **[differs]**.

Contents: 1 goals and rules · 2 files and owners · 3 processes and wiring · 4 stored data and shared JSON · 5 HTTP · 6 events · 7 Python interfaces · 8 build and run rules · 9 JavaScript interfaces · 10 feature map · 11 later versions · 12 integration order

---

## 1. Goals and rules

1. One Python process plus one web page that drives the ComfyUI workflow "FeiHou Easy H3 tela Studio": all four modes, storyboard md, production packs, prompt writing with the bundled FeiHou skills, a queue that survives restarts, history and media.
2. Python 3.11 **standard library only**. No pip package at all, tests included. `ffmpeg`/`ffprobe` are external programs. Browser: ES modules, no build step, no CDN, no web font download.
3. ComfyUI runs on the **same PC**. A `comfy_url` that is not loopback is refused with `comfy_remote`. Docker is not supported. No Dockerfile, no compose file.
4. Our own MIT code. The plugin is GPL: no code, template, hint or six-section text from it enters the repo; its texts are shown at run time from the catalog. Skills are data, never executed, see `skills/feihou/NOTICE.md`. Reference WebUI CSS/JS may be reused, keeping its notice in `NOTICE.md`.
5. UI text: Traditional Chinese through `t(key)`. Text that goes to the model: Simplified Chinese. Values that go back to the plugin (`自动`, `开`, `顺序生成`, file names, `match`…) are never converted. Server messages are Traditional Chinese next to a stable `code`; the page may override a text by code.
6. One pass is at most `max_frames` = 243 frames (10.13 s). Longer needs a confirmation (section 8.2).
7. Private data (LLM address, API key, host names, e-mail, absolute paths) never appears in the repo, in logs or in an API answer to a non-local client. The LLM address and key are never returned to anybody.
8. Product name everywhere: **H3 Storyboard Tela**. Version only from the file `VERSION`.
9. The server is the only place that calculates: frames, size, nearest ratio, windows, effective preset, audio, checks, md, the file name example. The page shows what `/api/preflight`, `/api/md/plan` and Info return. No second implementation in JavaScript.
10. Every file has one owner. If you need a change in another owner's file, do not edit it; work with the contract. Builders write no extra files outside their list, except below a folder they own.
11. Python style: type hints, `from __future__ import annotations`, no global mutable state outside service objects, no `print` (use `app.log`). Never hold a lock during network, ffmpeg or file-copy work. Comments and docstrings in English.
12. No emoji in code, UI or docs. Icons are inline SVG from `core/icons.js`.

**Notation**: ids of jobs are lowercase uuid4 with hyphens; all other ids are 16 lowercase hex characters (`secrets.token_hex(8)`); asset ids are the full 64 character sha256. Times are integer epoch **milliseconds** (`created`, `ts`…); lengths are float **seconds**. JSON is UTF-8. A key listed in a shape is always present; "nullable" is written `|null`.

---

## 2. Files and owners

Files marked (stub) exist already and are frozen: change only after an integration problem.

| Path | Owner | Content |
|---|---|---|
| `VERSION`, `skills/feihou/**`, `.gitattributes`, `.gitignore`, `docs/ARCHITECTURE.md` | architect | exist; do not touch |
| `h3tela/__init__.py`, `h3tela/errors.py`, `h3tela/app.py`, `h3tela/prompts/__init__.py`, `tests/__init__.py` | architect (stub) | version, `ApiError`, wiring |
| `server.py` | B1 | CLI entry |
| `h3tela/config.py` `log.py` `store.py` `events.py` `httpd.py` `security.py` | B1 | base layer |
| `h3tela/settings.py` `drafts.py` `items.py` `about.py` `api_core.py` `api_items.py` | B1 | shared settings, drafts, 生成清單, about/update |
| `start.bat` `start_lan.bat` `README.md` `CHANGELOG.md` `LICENSE` `NOTICE.md` `config.example.json` `docs/USAGE.md` | B1 | project files |
| `h3tela/comfy.py` | B2 | HTTP + websocket client, monitor |
| `h3tela/catalog.py` `engine.py` `numbers.py` `forms.py` `graph.py` `preflight.py` `loras.py` `workflow_io.py` `api_comfy.py` | B2 | catalog, tela engine, C1, C2, C3/C5/C6, C7, LoRA, import/export |
| `h3tela/gate.py` `jobs.py` `chain.py` `live.py` `history.py` `explain.py` `api_jobs.py` | B3 | GPU gate, queue, chains, previews, history, error texts |
| `h3tela/tasks.py` `trash.py` `assets.py` `media.py` `ff.py` `video.py` `join.py` `cleanup.py` `refmod.py` `api_media.py` | B4 | background tasks, files, video tools, RefMod 製作 |
| `skills/skillmap.json` | B5 | extend with `profiles`, `patches`, `calls`, `choices` |
| `h3tela/prompts/engine.py` `registry.py` `llm.py` `budget.py` `facts.py` `writer.py` `single.py` `readcard.py` `validate.py` `windows_text.py` `stamp.py` `hans.py`, `h3tela/data/t2s.txt`, `h3tela/api_prompt.py` | B5 | prompt engine |
| `h3tela/experience.py` `api_experience.py`, `static/js/views/experience.js`, `static/js/i18n/experience.js` | B5, F5 | 模型經驗 (8.10) |
| `h3tela/md.py` `packs.py` `api_films.py`, `h3tela/films/__init__.py` `story.py` `replace.py` `mdfilm.py` | B6 | md grammar, packs, film pipelines |
| `tests/**` except the stub | B7 | fakes and tests; also `tests/README.md` |
| `static/index.html`, `static/favicon.svg`, `static/css/app.css`, `static/js/main.js`, `static/js/core/*.js`, `static/js/i18n/shell.js` | F1 | shell |
| `static/js/views/settings.js` `engine.js` `models.js` `about.js`, `static/js/shell/*.js` | F1 | F1 views and helpers |
| `static/js/views/generate.js`, `static/js/gen/*.js`, `static/css/generate.css`, `static/js/i18n/gen.js` | F2 | generate view |
| `static/js/prompt/*.js`, `static/css/prompt.css`, `static/js/i18n/prompt.js` | F3 | editor and AI writing |
| `static/js/views/md.js` `story.js` `rfilm.js` `packs.js`, `static/js/films/*.js`, `static/css/films.css`, `static/js/i18n/films.js` | F4 | long films |
| `static/js/views/jobs.js` `history.js` `library.js`, `static/js/records/*.js`, `static/css/records.css`, `static/js/i18n/records.js` | F5 | records |

B7 owns all committed tests. Other builders test in their scratch folder and do not commit test files.

---

## 3. Processes, threads, wiring

### 3.1 Process and threads

One process, started by `python server.py [--bind A] [--port N] [--config F] [--data D] [--open] [--version]`. Exit code 1 with a clear Traditional Chinese line when the port is in use (`allow_reuse_address=False`), the data folder is already locked by another instance, or Python is older than 3.11.

| Thread | Owner | Work |
|---|---|---|
| main | B1 | waits for Ctrl+C, then `app.stop()` |
| http accept + one per connection | B1 | `ThreadingHTTPServer`, `daemon_threads`, HTTP/1.1, at most 200 connections (then 503), idle socket timeout 65 s |
| `log` | B1 | writes a bounded queue to stderr and `data/log/server.log` (5 MB x 3) |
| `comfy-ws` | B2 | the only websocket to ComfyUI; calls subscribers |
| `comfy-monitor` | B2 | `/system_stats`, `/queue`, `/tela/status`; 3 s while a job is active, else 5 s; publishes `status` |
| `jobs` | B3 | render queue, one job at a time |
| `prompts` | B5 | LLM jobs, one call at a time |
| `tasks-1`, `tasks-2` | B4 | ffmpeg tasks (joins, cuts) |
| `experience` | B5 | reads changed ratings and lets the LLM condense them (8.10) |
| `items` | B1 | results of prompt jobs into 生成清單 and the automatic batches (8.6); the bus callback only queues the id |
| `live` | B3 | fetches the preview mp4 (8.4); one slot, the newest file wins, 404 ignored; created, started and stopped by the `jobs` service |

A subscriber (`bus.subscribe`, `comfy.subscribe`) runs in the publisher's thread: it only puts something in a queue or sets a flag. No network, no file copy, no `submit` in it.

Lock rule: each service has its own `RLock`; code that needs two takes them in the order of `SERVICES` in `app.py`; events are published after the lock is released.

### 3.2 Wiring (`h3tela/app.py`, frozen)

`create_app(overrides, config_path=, data_dir=, tuning=)` builds everything without threads or network. Each service module has `create(app) -> service`; a service may have `start()` and `stop()`. In `create` it may read `app.cfg`, `app.store`, `app.bus`, `app.log`, `app.tuning`, but must not touch other services. Each API module has `register(router, app)`. Missing modules are skipped and listed in `app.missing`, so everybody can run a partial server. `app.serve(bind, port)` returns the real address; port 0 is allowed. `app.tuning` holds all waiting times; use its keys, no literals (the keys are listed in `app.py`).

Logging: `Log()` starts without a folder and keeps lines in memory; `Store.__init__` calls `log.open(<root>/log)`, which writes them out. `Config.load` has no logger: it collects `Config.warnings: list[str]` (unknown keys, bad values), and `settings.create` logs them.

### 3.3 Limits and time budgets

JSON body 8 MiB (413 `too_large`), at most 100 levels deep and no number beyond a float (400 `bad_json`), asset upload `max_upload_mb`, prefix check before reading. Every handler consumes or closes its body. Before an upload is read and before a join or copy into `store/` starts, `ensure_space` (7.1) must find `min_free_gb` left after the expected size, else 507 `disk_full`.

| Kind | Server limit | Page limit |
|---|---|---|
| normal JSON | 20 s | 30 s |
| routes that ask ComfyUI or run a preflight (`catalog`, `fill_preview`, `preflight`, `md/plan`, engine, `POST /api/jobs`, `rerun`, `resume`) | 45 s | 60 s |
| `video/strip`, `video/scrub`, `assets/frame`, pack `prepare`, `items/send`, `items/write` | 170 s | 180 s |
| uploads, file bytes | idle 60 s without a byte | none; progress and abort |
| cuts, joins | task (202) | polled by events |

---

## 4. Stored data and shared JSON

### 4.1 Layout

`config.json` lies in the repo root (git-ignored). Everything else is under `data_dir` (default `<repo>/data`).

```
data/
  lock                         single instance lock (msvcrt.locking / fcntl)
  client_id                    persistent random ws client id
  settings.json                4.9
  experience.json, experience_notes.json    8.10
  drafts/<ws>.json             {"rev":int,"ts":ms,"draft":Draft}
  items/<id>.json              4.8
  jobs/<uuid>.json             4.6   (queue and history are the same documents)
  jobs/index.json              {"order":[ids of unfinished jobs],"rows":{id: JobRow}}; rebuilt from the files if missing or corrupt
  prompt_jobs/<id>.json        4.7
  prompt_cache/<key>.json      read_card results
  packs/<id>.json, packs/<id>.zip
  assets/index.json            {"<sha256>": Asset}
  assets/<first 2>/<sha256>.<ext>
  store/jobs/<job id>/…        our copies: source, white, unsaved results
  store/prompt/<prompt job id>/…   frames and sheets shown to the user
  store/films/…                joins when media_root is not writable
  cache/thumbs, cache/strip, cache/scrub, cache/cuts, cache/catalog.json     may be deleted any time
  refmod_models/vae            junction, exists only during a RefMod run (8.9); never inside cache/ or tmp/
  trash/<id>/manifest.json + files
  tmp/                         *.part; emptied at start
  log/
```

`Store.write_json` is atomic (unique tmp in the same folder, flush, `os.replace`, 10 tries of 50 ms on `PermissionError`). A corrupt file is renamed to `<name>.corrupt-<ms>` and reported by `notice`; it is never overwritten.

**Reparse points**: every recursive walk or delete in our code (cleanup, `tmp/`, trash, library scan) skips entries whose `os.lstat(p).st_file_attributes` has `stat.FILE_ATTRIBUTE_REPARSE_POINT`. Python 3.11's `os.walk` and `os.path.islink` do not see junctions, so a plain walk-and-delete could empty the owner's real model folder.

### 4.2 `config.json`

Order: CLI flag > environment `H3TELA_<KEY IN CAPITALS>` > file > default. Unknown keys are ignored with a log line. Relative paths start at the repo root. `media_root`, `input_root`, `skills_dir` and `ffmpeg` are `Path | None` as attributes of `Config`; `""` exists only in the file and in `values` of the API.

| Key | Default | Meaning |
|---|---|---|
| `comfy_url` | `http://127.0.0.1:9997` | loopback only |
| `llm_url` | `""` | OpenAI-compatible base without `/v1`; a trailing `/v1` is cut. Write-only through the API |
| `llm_api_key` | `""` | write-only |
| `llm_model` | `""` | `""` = first of `/v1/models` |
| `llm_ctx` | `0` | 0 = detect |
| `llm_shares_gpu` | `"auto"` | `auto` `yes` `no`; auto = yes when the host is loopback |
| `media_root` | `""` | ComfyUI `output`; `""` = first existing of `<repo>/../../ComfyUI/output`, `<repo>/../ComfyUI/output` |
| `input_root` | `""` | ComfyUI `input`; `""` = `input` beside `media_root` |
| `skills_dir` | `""` | `""` = bundled `skills/feihou` |
| `pack_roots` | `[]` | folders from which a folder pack may be read |
| `ffmpeg` | `""` | exe or folder; `""` = PATH, then folder `ffmpeg` of the Tela Studio reported by the engine |
| `bind`, `port` | `127.0.0.1`, `9995` | |
| `allowed_hosts` | `[]` | extra public names for the Host check |
| `local_actions` | `"auto"` | `auto` = on only while `allowed_hosts` is empty; `true` = on also with public names; `false` = nobody is local. Reason in 5.1 |
| `data_dir` | `"data"` | |
| `max_frames` | `243` | one-pass limit |
| `mem_warn_gb` | `20` | F101 |
| `gpu_free_mb` | `4000` | gate threshold |
| `max_upload_mb` | `4096` | |
| `min_free_gb` | `10` | free disk space that uploads, copies and joins must leave |

### 4.3 FileRef, Info, Asset

```json
FileRef = {"src":"asset|output|store|cache","path":"sub/name.mp4"}
Info    = {"kind":"image|video|audio","ext":"mp4","size":123,"w":1280,"h":720,"duration":12.4,"fps":25.0,"frames":310,"has_audio":true,"ratio":"16:9"}
Asset   = {"id":"<sha256>","file":FileRef,"info":Info,"names":["原檔名.mp4"],"created":ms,"used":ms}
```
- `asset`: `path` = `<sha256>.<ext>`. `output`: relative to `media_root` with `/`; never starts with `/`. `store`, `cache`: relative to those folders.
- URL: `/api/files/<src>/<path>`; small picture: `/api/thumbs/<src>/<path>?w=320`. Each path segment is percent-encoded.
- Unknown numbers in Info are `0`; `fps` 0 for pictures and audio. `ratio` = the nearest of the plugin's six ratios (`9:16 3:4 1:1 4:3 16:9 21:9`, from `numbers.nearest_ratio`), `""` for audio or unknown size.
- Allowed upload types: png jpg jpeg webp bmp / mp4 mov mkv webm m4v avi / wav mp3 flac m4a ogg aac. Others: 415 `media_type`. A picture ffmpeg cannot read: 415 `unreadable`, the text names HEIC when the header is `ftypheic|heix|mif1`.

### 4.4 Draft: the canonical form (shared by page, server, history)

`ws` = workspace, one saved draft each: `multi` `replace` `fl` `t2v` (generate view), `md`, `pack`, `story`, `rfilm`. A Draft is self-contained: the same object is saved, checked, submitted and stored in the job.

```json
Draft = {
 "schema":1, "ws":"replace", "title":"",
 "form":{…the complete object of FEATURES C2, same keys, same enum strings…},
 "models":{"checkpoint":"","text_encoder":"自动","vae_encode":"自动","spark":"开"},
 "loras":[{"on":true,"lora":"MiniMax H3\\x.safetensors","strength":1.0}],
 "recipe":"", "must":true, "triggers":true,
 "seed":{"mode":"random|fixed|inc|dec","value":42},
 "cards":{"image:1":Card,"video:1":Card,"audio:1":Card},
 "film":{"picks":null,"join":"auto","sound":"auto","cut":true},
 "pack":{"id":"","lang":"zh","transitions":{"<shot id>":"硬切|接续"}},
 "ai":{"profile":"auto","wish":"","lang":"zh","dance":false,"mouth":"source|closed","dialogue":"none|free|locked",
       "lines":[{"speaker":"","text":"","lang":"Chinese"}],"looks_in_text":true,"retries":2,"background":""},
 "film_in":null,
 "stamp":null
}
Card = {"file":FileRef,"name":"原檔名.mp4","info":Info,"trim":[0,0],"opts":null,
        "role":"","person":"","desc":"","no_bg":false,"gone":false}
```

Rules
- Card keys: `image:1`-`image:9`, `video:1`-`video:3`, `audio:1`-`audio:3`. An empty card is an absent key. `file.src` is `asset` or `output`. Store and cache files must first become an asset (`POST /api/assets/from`). `info` and `gone` are display copies: `drafts` and `items` (B1) refresh them for every card with `app.media.info` on PUT, GET, reset and apply, outside their lock (`file_gone` → `gone:true`, old `info` kept; no `app.media` → unchanged). `forms.normalize` is pure and does not touch them. Preflight reads Info itself and never trusts the draft.
- `trim` = `[start,end]` in seconds of the source, end 0 = to the end, `[0,0]` = whole. `opts` = null or `{"fps":24,"size":"720P"}` (video only). `skip`/`cap`/`mm:ss:mmm` exist only inside `graph.py`.
- `role`: images `""|person|face|sheet|scene|object|style|storyboard|other`; videos `""|source|motion|other`; audio `""|song|speech|timbre|other`. `person` = letter `A`-`I` for cards that show the same person. `desc` = user text (needed for audio: the LLM cannot hear). `no_bg` = 不用圖片背景.
- `form.mode` equals `ws` in the four generate workspaces; in `md`, `story`, `rfilm` it is free (`rfilm` = `replace`, `story` = `multi` or `t2v`); in `pack` it is `multi` (default) or `replace`.
- `form.md`: only `text`, `name`, `edits`, `render` are read. `start`, `numbers`, `merge` are always set by the server from `film.picks` and `film.join`. In the four generate workspaces `form.md.text` is always `""`; a storyboard lives in `md`. So the prompt box never competes with an md.
- `form.first`/`last` count only in mode `fl`. `form.looks` keys are picture numbers as strings.
- `film.picks`: null = all, else sorted block or shot numbers. `film.join`: `auto|plugin|own|none`. `film.sound`: `auto|keep|source|card:audio:1`. `film.cut` = cut pack shots to their seconds.
- `film_in`: only `story` and `rfilm`, see 4.7.
- `recipe` = id in settings `lora_recipes`; `must` = also use `lora_must`; `triggers` = insert trigger words.
- `forms.normalize` also keeps mode and values together: `audio:"forced"` and the presets `pika6`, `remake` exist only in `multi` and `replace`. A value the mode does not allow becomes that mode's default (`multi`, `replace`: `forced`, `turbo8`; `fl`, `t2v`: `generate`, `turbo8`).
- Unknown keys are dropped by `forms.normalize`; missing keys are filled. The page always gets complete drafts.

Defaults: C2 values with `face.mode:"off"`, `face_blur:"关"`, plus per workspace:

| ws | mode | audio | seconds | other |
|---|---|---|---|---|
| multi | multi | forced | 5 | `follow` true |
| replace | replace | forced | 5 | `follow` true |
| fl | fl | generate | 5 | first 1, last 0 |
| t2v | t2v | generate | 5 | ratio `16:9`, first 0 |
| md | multi | generate | 5 | `md.render` `blocks`, `window.on` false, `auto_fill` false |
| pack | multi | forced | 5 | `auto_fill` false, `window.on` false |
| story | multi | generate | 5 | ratio `16:9`, `film_in` |
| rfilm | replace | forced | 5 | `film_in` |

`md.render` defaults to `blocks` here **[differs]** from the plugin's `whole`, because picks, passthrough, chaining and the 10 s rule only work there.

### 4.5 Issue

```json
Issue = {"code":"long_pass","level":"block|confirm|warn","text":"繁中說明","field":"form.seconds","block":null,
         "actions":[{"id":"windows","label":"開啟分窗口"}],"details":{}}
```
`field` is a path in the Draft (`cards.video:1`, `models.checkpoint`, `loras.3`, `form.md.text`, `film.picks`); the control for it carries `data-field="<same path>"`. `block` = md block or pack shot number. All codes: section 8.2.

### 4.6 Job (`data/jobs/<id>.json`)

```json
Job = {
 "id":"uuid4","rev":3,"idem":"","ws":"replace","kind":"single|md|pack","title":"",
 "state":"queued|preparing|submitting|running|joining|done|reused|error|canceled","wait":"|comfy_offline|foreign|llm",
 "created":ms,"started":ms|null,"ended":ms|null,
 "draft":Draft,"confirm":["long_pass"],
 "seed":123,"check":Preflight (4.10, as computed at submit),
 "sent":{"prompt":{graph},"md_text":"","loras":[{"lora":"","strength":1.0}],"triggers":"","profile":{},"hash":"sha256",
         "pack":null|{"package_id":"","key":"","total":0}},
 "runs":[{"prompt_id":"uuid4","block":null,"start":"","numbers":"","state":"saved|sent|running|done|error|canceled","created":ms,"ended":ms|null}],"resumed":0,
 "results":[Result],"final":FileRef|null,"next":null,
 "film":{"state":"none|wait|run|done|error","by":"|plugin|own","file":FileRef|null,"head":"","bytes":0,"task":"","error":""},
 "error":null|{"code":"oom","title":"","advice":"","raw":"","block":null},
 "reused_from":"","cancel":false,
 "item":"","prompt":null|{"job":"","profile":"","skill":"","version":""},
 "in_queue":true,"fav":false,"rating":0,"tags":[],"note":"",
 "app_version":"","plugin_version":"","loaded_model":false,
 "seed_next":int|null,"plan":{"whole":false,"total":0,"picks":[],"blocks":[],"hold":0.0,"md_key":""}
}
Result = {"uid":"","block":null,"blocks":null,"range":"","mode":"replace","seed":1,"frames":124,"seconds":5.17,"elapsed":214,
 "size":"1312×736","preset":"加速 LoRA","time":ms,"edited":false,
 "video":FileRef,"source":FileRef|null,"white":FileRef|null,"compare":FileRef|null,"film":FileRef|null,
 "saved":true,"bytes":123,"head":"sha256 of the first MiB","gone":false,"record":{…raw plugin record…},"prompt_id":"uuid4 of its run"}
JobRow = {id,rev,ws,kind,title,state,wait,created,started,ended,seed,seconds,frames,size,"blocks":int,"picks":[2,4],"done_blocks":[2],
          "md_key":"",next,final,thumb:FileRef|null,"error":{code,title,block}|null,film_state,"cancel":bool,"resumed":0,fav,rating,in_queue,item,
          progress:Progress|null}
Progress = {"block":null,"state":"prepare|detect|depth|assets|render|save|loading|joining|waiting","label":"","detail":"",
            "sub":0.4|null,"overall":0.31,"step":1,"steps":3,"since":ms,"eta_s":120|null,
            "preview":{"tick":0,"state":"none|wait|live|unsupported","kind":"|linear|clear","step":0,"steps":0},"white":FileRef|null}
```

`note` (optional) is a sentence for the user about this result, e.g. that the source sound could not be added.
- `seed_next` for `inc`/`dec` is returned by the submit route; the page writes it into the draft. For `fixed` and `random` it is null and the draft stays as it is.
- `plan` = the blocks and picks as they were at submit; the runner reads only this, never the draft again.
- `block` may be the string `"1–4"` in whole mode. `next` = block to resume, null = nothing left.
- JobRow: `picks` = the picked block or shot numbers (all of them when the draft says null), `blocks` = how many, 0 and `[]` for `single`. `done_blocks` = picked numbers with a result; in whole mode all of them at once. `md_key` = `md.key(form.md.text)` (7.7), `""` without md; the same key is in MdPlan. The block list shows states only from the newest `md` job with the same `md_key`.
- `cancel:true` in an active state = 正在取消; the page locks the button.
- `progress.overall` counts the current run only. Progress of a film = `(done_blocks.length + overall) / blocks`.
- `progress.preview`: `wait` = 等第 1 步, `live` = `GET …/preview?v=<tick>` has a picture, `kind:"linear"` = 粗略, `step/steps` = sampling steps (`Progress.step/steps` are the stage numbers). `unsupported` = the render stage ended without any preview event (此引擎不支援). Progress lives in memory only.
- `runs[].start`, `numbers` = the md selection that run was sent with (a successor queued by the plugin inherits it). `resumed` = number of resumes.
- `final` = film if there is one, else the video of the last result. If one block has several results, the newest counts everywhere.
- History = jobs with a state in `done reused error canceled`. "Remove from queue" only sets `in_queue:false`.

### 4.7 Prompt job (`data/prompt_jobs/<id>.json`)

```json
PromptJob = {
 "id":"","rev":7,"idem":"","kind":"single|read_card|story_film|replace_film","state":"queued|waiting_gpu|running|needs_input|done|error|canceled",
 "step":"write","step_label":"撰寫提示詞","done":3,"total":12,"created":ms,"started":ms|null,"ended":ms|null,
 "input":{"draft":Draft,"card":"image:2"|null,"item":"","auto":false},
 "skill":{"id":"","version":"","profile":"swap.short","reason":"","sections":[{"id":"sw.tpl","sha256":"","tokens":751}]}|null,
 "llm":{"model":"","n_ctx":32768,"tier":"full|lean","degraded":["…"]},
 "steps":{"<step id>":{"key":"","state":"done","out":{},"ts":ms}},
 "units":[{"n":1,"state":"todo|writing|ok|warn|fail|stale|skip","title":"","seconds":8.0,"prompt":"","errors":[Finding],"warnings":[Finding],
           "zh_hant":"","tries":1,"edited":false,"rev":1}],
 "ask":null|{"step":"blocks","round":0,"data":{}},
 "calls":[{"step":"W","unit":1,"in":0,"out":0,"ms":0,"finish":"stop"}],
 "result":{…},"warnings":["…"],"error":null|{"code":"","title":"","advice":"","raw":""}
}
Finding = {"code":"S2","text":"","line":12|null}
```
`result`: `single` `{"prompt":""}`; `read_card` `{"card":"image:2","looks":{…keys of C2 looks…},"desc":""}`; films `{"md_text":"","name":"","plan":MdPlan}`. The prompt of a `single` job is unit 1; with windows there is one unit per part and `result.prompt` is the joined text.
Revisions: `PromptJob.rev` rises with every change, `units[].rev` only when that unit changes. Unit routes compare the unit's rev, so a hand edit of unit 3 works while unit 7 is being written; `answer` compares the job's rev (the job is paused then).

`film_in`
```json
story: {"text":"","title":"","visual":"","narrative":"","genre":"","release":"single","auto":[],"seconds":60,"shots":0,
        "style":"","dialogue":"locked|free|none","custom":{"visual":{"label":"","detail":""},"narrative":{"label":"","detail":""},"genre":{"label":"","detail":""}}}
rfilm: {"long_take":"segment|split","merge_short":true}
```
`film_in` IS one of these two objects, chosen by `ws`; there is no `story` or `rfilm` wrapper key. `visual/narrative/genre` are ids from `GET /api/films/choices`; `""` is invalid unless the field name is in `auto` (由 AI 代選). The id `custom` needs `custom.<field>` with label and detail, which go to the calls together with the skill's `custom` section. `style` = action style for the calls A, B and C: `""` = no action part, or in `auto` = call A decides per scene; the default of a new draft is `auto:["style"]`. `shots` 0 = automatic. Story cards and names come from `cards` (`desc` = name of the person or place). `rfilm` uses `cards.video:1` (its `trim` is the range) and the picture cards.

`ask` steps and answers

| kind | step | `data` | answer `data` |
|---|---|---|---|
| single | `who` | `{"people":[{"id":"p1","look":"","thumb":FileRef}]}` | `{"id":"p1"}` |
| story_film | `script` | `{"script":ScriptA,"issues":[Finding]}` | `{"script":ScriptA,"cards":{…}\|null}` |
| story_film | `shots` | `{"shots":[ShotB],"seconds":60.0,"issues":[Finding]}` | `{"shots":[ShotB]}` |
| replace_film | `blocks` | `{"blocks":[FilmBlock],"roles":[Role],"cuts":[{"t":4.1,"kind":"cut\|suspect"}],"seconds":58.2}` | `{"blocks":[FilmBlock],"roles":[Role]}` |

These step names are the only ones. `ask` is keyed by `(step, round)`.
- `script`: `cards` (complete card set) replaces the job's frozen `input.draft.cards`; call P then runs for the new pictures only. The step key of call A must not contain the cards, or the confirmed script would be written again.
- `blocks`: if a start or end in the answer differs from the data asked, the pipeline analyses the changed blocks and asks `blocks` again (`round` + 1, fresh data), until an answer changes no cut.

`ScriptA` and `ShotB` = the A and B answers of `skills-drama.md` 3.3, `join` values `接续|硬切`.
`FilmBlock` = `{"n":1,"start":0.0,"end":4.1,"action":"swap|keep","roles":["R1"],"profile":"auto","sheet":FileRef,"thumb":FileRef,"note":"","flags":["suspect_cut","short","long","enter"]}`.
`Role` = `{"id":"R1","look":"","thumb":FileRef,"blocks":[1,3],"cards":["image:1"],"keep":false}`.

### 4.8 Item: one card of 生成清單 (`data/items/<id>.json`)

```json
Item = {"id":"","rev":1,"ws":"replace","title":"","created":ms,"draft":Draft,"state":"pending|writing|ok|warn|fail|sent",
        "findings":[Finding],"issues":[Issue],"prompt_job":"","jobs":["uuid"],"auto":"","auto_confirm":[],"error":""}
```
`auto` = id of the automatic batch (section 8.6), `auto_confirm` = the codes confirmed for it (they must survive a restart). `issues` = why the last send was refused; emptied by the next successful send or edit. `sent` keeps the card until the user clears it.

### 4.9 Settings (`data/settings.json`)

`{"rev":12,"keys":{"templates":12,…rev at which each key last changed…},"values":{…}}`. Real JSON, known keys only; unknown keys are answered in `rejected`.

| Key | Value |
|---|---|
| `templates` | `[{"id","name","text","modes":["multi"]}]`, at most 200, text 20000 characters |
| `param_sets` | `[{"id","name","ws","form":{},"models":{},"loras":[],"recipe":""}]` without prompt, media, md |
| `param_default` | `{"<ws>":"<param set id>"}` |
| `lora_must` | `{"loras":[{"lora","strength"}],"words":""}`, at most 5 |
| `lora_recipes` | `[{"id","name","loras":[{"lora","strength"}],"words":""}]`, at most 20 x 10, name 40, words 500 characters |
| `prefs` | `{"preview":true,"translate":true}` |

Strength is clamped to -10..10. Per device only (localStorage, prefix `h3tela.`): `theme` `side` `cols` `promptH` `view` `histFilter` `ticks` `notify` `sound` (the browser permission is per device too) and `unsaved.<ws>` (9.1).

### 4.10 Preflight result

```json
Preflight = {"ok":true,"issues":[Issue],
 "numbers":{"frames":124,"seconds":5.17,"w":1312,"h":736,"size":"1312×736","side_high":false,"steps":8,"passes":1,
            "windowed":false,"windows":[{"start":0,"end":124,"new_start":0,"new_end":124}],"parts":1,"mem_gb":1.4},
 "effective":{"mode":"replace","preset":"turbo8","preset_name":"加速 LoRA","audio":"forced","audio_reason":"","cfg":1.0,"neg":false,
              "blend":"warmup","face":"off","remake":false,"autofill":false,"autofill_reason":"","save":true,"locked":["form.cfg"]},
 "cards":{"sent":["image:1","video:1"],"unsent":[{"card":"image:3","reason":"遮罩，不當參考圖"}]},
 "loras":[{"lora":"","strength":1.0,"from":"stack|must|recipe|preset"}],"triggers":"",
 "reload":{"will":false,"changes":[]},"same_as":"","hash":"",
 "film":{"blocks":[{"n":1,"frames":120,"windows":1,"picked":true,"used":true}],"join":"own","sound":"source"}|null,
 "output":{"folder":"EasyH3_TelaStudio","example":"EasyH3_TelaStudio/video_00001_.mp4"},
 "prompt_final":""}
```
`windows` are in frames; seconds = frames / 24. `prompt_final` is filled only with `fill:true` (auto-fill result + trigger words, display only). For md blocks and packs `numbers` describes the longest picked block, `film` the rest. `locked` = fields that have no effect now; the page disables them. `output` = 即時範例 of F068, relative to `media_root`, with tokens and the plugin's character replacement (T10) applied.

### 4.11 md document

```json
MdDoc = {"title":"","job_line":"","header":{"fps":24,"aspect":"","mode":"","segment":Segment|null,"face":null|"off"|"white","depth":null,
          "mask":null|[130,-10],"hold":0,"audio_block":false,"other":["原樣保留的標頭行"]},
         "blocks":[Block],"errors":[{"line":12,"block":1,"text":""}],"warnings":[same]}
Block = {"n":1,"start":0.0,"end":4.1,"pictures":null,"continue":false,"relay":false,"passthrough":false,"sound":""|"source"|"generated",
         "video":true,"first":0,"transition":0,"aspect":"","mode":"","segment":Segment|null,"face":null,"depth":null,"mask":null,
         "split":[],"other":[],"prompt":"","line":10}
Segment = {"kind":"whole|chain|context","window":192,"overlap":39}
```
`pictures` null = not written (all), `[]` = none. `transition` = crossfade frames, 0 = cut (0 also for the first block and for `@passthrough`, where the plugin ignores it). In a block `face:null` = inherit.
```json
MdPlan = {"doc":MdDoc,"md_key":"","issues":[Issue],"seconds":60.0,"blocks":[{"n","frames","tags":["…"],"windows":1}],
          "whole":{"frames":1450,"windows":14,"owner":[1,1,2],"unused":[4]},"plugin":{"checked":true,"fp":"","errors":[],"skipped":[]}}
```
`blocks[].frames` = `numbers.pass_frames`, the real length of the render (8.2), 0 for `@passthrough`.

### 4.12 Pack (`data/packs/<id>.json`)

```json
Pack = {"id":"","name":"","created":ms,"kind":"zip|folder","source":"<absolute path, only to local clients>","package_id":"",
        "aspect_ratio":"16:9","fps":24,"needs_browser":false,"shots":[{…prepare fields…, "id","title","seconds","transition","media":[{"kind":"image|video|audio","file":"<path inside the pack>"}]}],
        "errors":[{"id":"","text":""}],"prepared":{"key":"","package_id":"","total":0}|null}
```

---

## 5. HTTP

### 5.1 Security (B1, applies to every route)

- **local** = peer address is loopback AND the Host name is `127.0.0.1`, `localhost` or `[::1]` AND none of `Forwarded`, `X-Forwarded-*`, `X-Real-IP`, `Via` is present AND `local_actions` allows it (`"auto"`: only while `allowed_hosts` is empty). Otherwise a `L` route answers 403 `local_only`; if the cause is `auto` with `allowed_hosts`, the message says that `local_actions: true` in `config.json` switches it on again.
  Why `auto`: a TCP tunnel or port proxy on this PC gives every visitor a loopback peer, adds no header, and the visitor chooses `Host` himself. A page that is really used through such a tunnel needs its public name in `allowed_hosts`, so that key is the usable signal. `docs/USAGE.md` warns about tunnels and about `true`.
- Host check for all requests: loopback names always; an IP literal or this PC's host name only when `bind` is not loopback; `allowed_hosts`. Else 421 `bad_host`.
- Every request other than GET/HEAD needs the header `X-H3Tela: 1`; `Sec-Fetch-Site: cross-site` is refused; a present `Origin` must have the same host:port as `Host`. Else 403 `cross_site`. OPTIONS answers 403 without CORS headers. GET routes change nothing.
- Response headers: `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, page: `Content-Security-Policy: default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'`. JSON: `Cache-Control: no-store`.
- **Absolute paths**: `security.public(obj)` returns a copy in which the `source` of a pack loader node is `""` and every absolute path (drive, UNC) inside a string is replaced by its last segment (a drive letter counts only when no letter stands before it, so `http://` stays); the key `draft` is left as it is, because the page sends it back. Used for: every event (all clients); answers of `/api/status`, jobs, history, `/workflow`, tasks, prompt jobs and engine to non-local clients; `explain` for `raw`.
- **MIME types** come from a fixed table in `httpd.py` (html, js, css, svg, png, ico, json, txt, md and the media types of 4.3; text with `charset=utf-8`). Never call `mimetypes`: it reads the Windows registry, and a wrong entry for `.js` plus `nosniff` leaves an empty page.
- **File routes** (`files`, `thumbs`, pack media) serve only the extensions of 4.3 plus `gif`; anything else is 404 `not_found`, because an HTML or SVG file from ComfyUI's `output` would run with our origin. Their answers carry `Content-Security-Policy: sandbox; default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'`.
- Static: `/` and `/index.html`, `/static/**` only for `.html .js .css .svg .png .ico` whose real path is inside `static/`. `Cache-Control: no-cache` + ETag. `index.html` is sent with `{{VERSION}}` replaced.
- No generic proxy, no route takes a URL or an absolute path from a non-local client.

### 5.2 Error envelope and codes

`{"error":{"code":"needs_confirm","message":"繁中","details":{}}}` for every status >= 400, also for unknown routes. Raise `ApiError(status, code, message, details)`; an unexpected exception becomes 500 `internal` (message fixed, trace only in the log).

| Status | Codes |
|---|---|
| 400 | `bad_request` `bad_json` `bad_field` (`details.field`) `bad_path` `comfy_remote` |
| 403 | `local_only` `cross_site` |
| 404 | `not_found` `no_route` `file_gone` |
| 405 / 411 / 413 / 415 | `method` / `length_required` / `too_large` / `media_type`, `unreadable` |
| 409 | `conflict` (`details.current` = current document), `needs_confirm` (`details.issues`), `busy`, `exists`, `wrong_state` |
| 416 / 421 / 429 | `range` / `bad_host` / `too_many` |
| 422 | `preflight_failed` (`details.issues`), `md_invalid`, `pack_invalid`, `skills_missing`, `profile_locked` |
| 507 | `disk_full` (`details {need,free}` in bytes) |
| 502 / 503 / 504 | `comfy_error`, `llm_error`, `engine_error` / `comfy_offline`, `llm_unset`, `ffmpeg_missing`, `stopping`, `connections` / `comfy_timeout`, `llm_timeout`, `ffmpeg_timeout`, `engine_timeout` |

### 5.3 Routes

`A` = any client, `L` = local only. 200 unless noted. `{x}` = one path segment, `{path*}` = the rest. Bodies are JSON objects.

**Core (B1)**

| Method and path | | Request | Response |
|---|---|---|---|
| GET `/api/events?since=&boot=` | A | | section 6 |
| GET `/api/about` | A | | `{name,version,author,repo_url,license,plugin_version,tela_version,skills:[{id,title,version,author,terms}],local:bool}` |
| GET `/api/about/update?fresh=1` | A | | `{current,latest,newer,url,published,note}`; GitHub releases, cached 10 min, 404 there = `latest:""`, note 尚無發佈 |
| GET `/api/config` | L | | `{values:{all keys except llm_url, llm_api_key},llm_url_set,llm_key_set,sources:{key:"cli\|env\|file\|default"},found:{media_root,input_root,ffmpeg}}` |
| PATCH `/api/config` | L | `{set:{key:value}}`, `null` = default | same as GET + `restart:["port"]`; keys fixed by CLI/env → 400 |
| GET `/api/settings` | A | | `{rev,values}` |
| PATCH `/api/settings` | A | `{base_rev,set:{},delete:[]}` | `{rev,values,rejected:[]}`; 409 only if a touched key changed after `base_rev` |
| POST `/api/settings/reset` | A | `{confirm:"RESET"}` | `{rev,values}` |
| GET `/api/drafts` | A | | `{drafts:{ws:{rev,ts,draft}}}`, all 8 workspaces. A draft without a main model gets the installed default of its mode (`catalog.default_checkpoint`), here, in PUT and at the check |
| PUT `/api/drafts/{ws}` | A | `{base_rev,draft,client}`; `base_rev:null` = overwrite | `{rev,draft}` normalized; 409 |
| POST `/api/drafts/{ws}/reset` | A | `{base_rev}` | `{rev,draft}` default or `param_default` |
| POST `/api/drafts/{ws}/apply` | A | `{base_rev,prompt_job}` or `{base_rev,job}` | `{rev,draft,changes:[{field,label,from,to}],missing:["video:1"]}`. `{job}` sets `seed:{mode:"fixed",value:Job.seed}`, so the same graph comes out; if the recipe or 必載 of today expands to other rows than `sent.loras`, `changes` has an entry for it. `{prompt_job}`: same states as `GET /api/prompt/jobs/{id}/apply` |

**生成清單 (B1)**

| | | | |
|---|---|---|---|
| GET `/api/items?ws=` | A | | `{items:[Item]}` newest last |
| POST `/api/items` | A | `{drafts:[Draft]}` at most 50 | 201 `{items:[Item]}` |
| PUT `/api/items/{id}` | A | `{base_rev,draft,title}` | `Item`; 409 |
| POST `/api/items/delete` | A | `{ids}` or `{ws,states:[…]}` | `{ids}`; not while writing |
| POST `/api/items/write` | A | `{ids,auto:false,confirm:[]}` | `{jobs:[{item,prompt_job}],failed:[{item,code,error,issues:[]}]}` |
| POST `/api/items/send` | A | `{ids,confirm:[]}` | `{sent:[{item,job}],failed:[{item,code,error,issues:[]}]}` in the given order |
| POST `/api/items/stop` | A | `{ws}` | `{ids}`; cancels their waiting and running prompt jobs |
| GET `/api/items/export?ws=&fmt=json\|txt` | A | | download |

**ComfyUI, catalog, engine, checks (B2)**

| | | | |
|---|---|---|---|
| GET `/api/status` | A | | Status (section 6) |
| POST `/api/comfy/test` | A | `{}` | `{ok,version,plugin_version,message}` |
| POST `/api/comfy/free` | A | `{}` | `{ok}` |
| GET `/api/catalog?fresh=1` | A | | `{offline,ts,catalog:{…plugin catalog…}\|null,models:{checkpoints:[{name,group:"h3\|other",ascii:bool}],text_encoders:[],vae_encode:[],spark:[]},defaults:{ws:Draft},ranges:{path:{min,max,step,values}},multistep:[ids]}` |
| GET `/api/loras?fresh=1` | A | | `{loras:[{name,size,words:[],base,ascii:bool}],details:bool}` |
| POST `/api/preflight` | A | `{draft,fill:false}` | Preflight |
| POST `/api/comfy/fill_preview` | A | `{draft}` | `{prompt,filled,note,parts:[{prompt,filled}]}` |
| GET `/api/engine` | A | | `{status:Status.tela,settings:{…},gpus:[],auto_vram,ranges,job:{state,…}}`; `path cache_dir port extra_args` only to local clients |
| POST `/api/engine/recheck`, `/free` | A | `{}` | `{ok,message,status}`; busy = 409 `busy` |
| POST `/api/engine/stop` | L | `{confirm:true}` | `{ok}` |
| PATCH `/api/engine/settings` | A | `{set:{key:value}}`; `path cache_dir port extra_args` need L | `{settings}` as returned by the plugin |
| POST `/api/engine/download` | L | `{build:"auto",confirm:true}` or `{cancel:true}` | `{job}`; 409 when an engine is ready |
| GET `/api/history/{id}/workflow` | A | | ComfyUI workflow JSON download. Its `id` is never the job id: 8.3 takes every prompt with the id of a job for a run of that job |
| POST `/api/workflow/import` | A | `{workflow:{…}}` UI or API format | `{ws,draft,warnings:[]}` |

**Queue and history (B3)**

| | | | |
|---|---|---|---|
| GET `/api/jobs` | A | | `{rows:[JobRow],order:[ids]}` all with `in_queue`, finished ones at most 100; `foreign:int` |
| POST `/api/jobs` | A | `{draft,confirm:[],idem,title,item}` | 201 `{id,state,seed,seed_next}`; 200 for a known `idem`; 422 / 409 `needs_confirm`. `idem` = 1-64 characters `[A-Za-z0-9-]`, everywhere |
| GET `/api/jobs/{id}` | A | | Job + `progress` |
| POST `/api/jobs/{id}/cancel` | A | `{}` | `{state,cancel}`; also in `joining` |
| POST `/api/jobs/cancel_all` | A | `{}` | `{ids}` only our jobs |
| POST `/api/jobs/{id}/move` | A | `{before:"<id>"\|null}` | `{order}`; waiting jobs only |
| POST `/api/jobs/{id}/resume` | A | `{}` | `{state,warnings:[]}`; film with `next`, state error or canceled. Example warning: 第 4 塊不再接續上一塊的尾幀 |
| POST `/api/jobs/{id}/rerun` | A | `{seed:"new\|same",confirm:[]}` | as POST `/api/jobs`; `same` = fixed `Job.seed`, `sent.loras` differences as in `drafts/{ws}/apply` are a `warn` in the answer's `warnings:[]` |
| POST `/api/jobs/{id}/join` | A | `{sound:"keep"}` | 202 `{task}` own join of the finished blocks |
| POST `/api/jobs/{id}/save` | A | `{uid}` | `{file:FileRef}` copies an unsaved result to output |
| GET `/api/jobs/{id}/preview?v=` | A | | current live mp4, `no-store`; 404 when none |
| DELETE `/api/jobs/{id}` | A | | `{}` hides from the queue; 409 `wrong_state` while active |
| POST `/api/jobs/clear` | A | `{}` | `{ids}` hides all finished |
| GET `/api/history?ws=&state=&fav=1&rating=&tag=&q=&group=&before=&limit=` | A | | `{rows:[JobRow + versions:int, group:""],more:bool}`, newest first, limit 60 (max 200). Without `group` each group appears once, as its newest job; `group=<id>` lists all its versions |
| GET `/api/history/{id}` | A | | Job |
| PATCH `/api/history/{id}` | A | `{fav,rating,tags,note,title}` any subset; rating 0 (none) to 5 | JobRow |
| POST `/api/history/delete` | A | `{ids,files:false}` | `{trash:["id"]}` |
| POST `/api/history/clear` | L | `{confirm:"清空歷史"}` | `{trash}` |
| POST `/api/history/match?name=&size=` | A | raw first MiB | `{ids:[…]}`; compares with `head` and `bytes` of results and of `Job.film` |

`rating=` is a number, a range such as `4-5`, or `none`.

**模型經驗 (B5)**, section 8.10

| Route | Who | Body | Answer |
|---|---|---|---|
| GET `/api/experience` | A | | `{rev,use,auto,manual,manual_rev,rules:[{id,text,scope,jobs:[id]}],other:[""],count,updated,error,state:"idle\|waiting\|running",llm,limits}` |
| PATCH `/api/experience` | A | `{use,auto,manual,manual_rev}` any subset; `manual_rev` belongs to `manual` | same; 409 `conflict` with `current` |
| POST `/api/experience/update` | A | `{}` | same; condenses now |
| POST `/api/experience/rules/{id}` | A | `{action:"delete\|mine",text:""}` | same |

**Files and video (B4)**

| | | | |
|---|---|---|---|
| POST `/api/assets?name=` | A | raw bytes, `Content-Length` needed | 201 Asset, 200 if known. A clip stored turned (phone) is re-encoded upright, because the plugin ignores the turn; `id` stays the hash of the upload |
| POST `/api/assets/from` | A | `{file:FileRef,name}` | Asset |
| POST `/api/assets/frame` | A | `{file:FileRef,t:1.5\|"last"}` | Asset (png) |
| GET `/api/assets?kind=&q=&before=&limit=` | A | | `{assets:[Asset + uses:int],more}`, last used first; `before` = `used` of the last row |
| GET `/api/assets/{id}/uses` | A | | `{jobs:[JobRow],items:int,drafts:["replace"]}` |
| POST `/api/assets/delete` | A | `{ids,with_history:false}` | `{trash}`; 409 `busy` when an active job uses it |
| GET, HEAD `/api/files/{src}/{path*}?dl=1&name=` | A | Range | bytes; `asset`, `store` and `cache` immutable cache, `output` `no-cache`. A Range without an end (`bytes=N-`) is answered with at most 8 MiB (206, true `Content-Range` total), so a video element does not hold one of the six connections; not with `dl=1`, a resumed download needs the rest |
| GET `/api/info/{src}/{path*}` | A | | Info; 404 `file_gone` |
| GET `/api/thumbs/{src}/{path*}?w=320` | A | w 160, 320, 640 | jpg; a file that is gone or cannot be read = 1x1 png with `no-store`; a type or path that 5.1 refuses = 404 or 400 |
| POST `/api/video/strip` | A | `{file,width}` | `{file:FileRef,count,duration,w,h,fps}` |
| POST `/api/video/scrub` | A | `{file}` | `{file:FileRef,count,cols,cell_w,cell_h,step,duration}` |
| POST `/api/video/cuts` | A | `{file}` | 200 `{cuts:[{t,kind:"cut\|suspect",score}],duration}` if cached, else 202 `{task}` |
| GET `/api/media?fresh=1` | A | | `{files:[{path,name,kind,size,mtime,group:"\|film_blocks\|compare",job:""}],total,truncated}` max 5000 |
| POST `/api/media/delete` | A | `{paths}` | `{trash,failed:[{path,code,message}]}`; nothing deleted = the error of the first file |
| POST `/api/media/join` | A | `{files:[FileRef],name,sound:"keep\|none"}` 2-200 | 202 `{task}` |
| GET `/api/tasks` | A | | `{tasks:[Task]}` the running ones and the last 50 |
| GET `/api/tasks/{id}` | A | | Task |
| POST `/api/tasks/{id}/cancel` | A | `{}` | Task |
| POST `/api/refmod` | L | `{file:FileRef,name:"ascii_name",label:"",size:"1.0mp"}` | 202 `{task}`, section 8.9; 409 `busy`, 409 `exists` |
| GET `/api/cleanup` | L | | `{places:[{id,label,files,bytes}],busy:bool}` |
| POST `/api/cleanup` | L | `{id,confirm:true}` | `{files,bytes}`; 409 while any job is active |
| GET `/api/trash` | A | | `{entries:[{id,kind,title,ts,files,bytes}]}` |
| POST `/api/trash/restore` | A | `{ids}` | `{restored:[],failed:[{id,message}]}` |
| POST `/api/trash/empty` | L | `{ids}` or `{all:true}`, `confirm:true` | `{bytes}` permanent |

**Prompt engine (B5)**

| | | | |
|---|---|---|---|
| GET `/api/skills` | A | | `{dir:"bundled\|custom",ok,message,skills:[{id,title,author,terms,version,status:"ok\|changed\|missing\|broken",problems:[]}],profiles:[{id,name,skill,modes:[],status:"ok\|locked\|later",reason,tokens}],unused:[]}` |
| POST `/api/skills/reload` | L | `{}` | same |
| GET `/api/llm/status?fresh=1` | A | | `{configured,ok,model,models:[],n_ctx,n_ctx_source,vision,json_schema,tier:"full\|lean\|too_small",message}` |
| POST `/api/prompt/plan` | A | `{kind,draft}` | `{profile,profile_name,reason,mode_hint,facts:"text",windows:[],sections:[{id,file,tokens}],dropped:[],tokens,room,warnings:[],lora_hint:""}`, no LLM call |
| POST `/api/prompt/jobs` | A | `{kind,draft,card,idem}` | 201 `{id,state}`; 200 for a known `idem` |
| GET `/api/prompt/jobs?state=&limit=` | A | | `{rows:[PromptRow]}`, PromptRow = `{id,rev,kind,ws,state,step,step_label,done,total,created,ended,title,item,ask_step,units:{ok,warn,fail},error}` |
| GET `/api/prompt/jobs/{id}?since=<rev>` | A | | PromptJob or `{unchanged:true,rev}` |
| POST `/api/prompt/jobs/{id}/answer` | A | `{step,base_rev,data}` | PromptRow; 400 with findings |
| PUT `/api/prompt/jobs/{id}/units/{n}` | A | `{prompt,base_rev}` | `{unit,rev}`: the unit, checked again, and the job's rev. `base_rev` = the unit's `rev` here and in the next two routes; 409 only if that unit changed |
| POST `/api/prompt/jobs/{id}/units/{n}/rewrite` | A | `{note,base_rev}` | PromptRow |
| POST `/api/prompt/jobs/{id}/units/{n}/skip` | A | `{skip:true,base_rev}` | PromptRow; films only |
| POST `/api/prompt/jobs/{id}/cancel`, `/resume` | A | `{}` | PromptRow |
| DELETE `/api/prompt/jobs/{id}` | A | | `{}`; not while running |
| GET `/api/prompt/jobs/{id}/apply` | A | | Patch (section 7.6). `done` only, else 409 `wrong_state` **[differs]** from PROMPTING 8.2 (no rendering of a half-written film in v1.00); a film with a `fail` unit that is not skipped: 422 `md_invalid`, `details.units` |
| POST `/api/prompt/check` | A | `{draft}` | `{text,parts:[{errors,warnings,fixed}],stale:["…"],now}` (`now` = the stamp if the user keeps this text for the present settings) |
| POST `/api/prompt/split_shots` | A | `{text,windows:[Window]}` | `{text,parts:int,warnings:[]}` |
| POST `/api/prompt/brief` | A | `{draft}` | `{text}` 改寫要求 with window times |
| POST `/api/prompt/hans` | A | `{text}` | `{text,changed:bool}` |

**md, films, packs (B6)**

| | | | |
|---|---|---|---|
| POST `/api/md/plan` | A | `{text,draft:null}` | MdPlan; a bad md is 200 with `doc.errors` |
| POST `/api/md/write` | A | `{doc:MdDoc}` | `{text}` |
| POST `/api/md/from_cuts` | A | `{draft,cuts:[seconds of the source]}` | `{draft}` for ws `md`, not saved |
| GET `/api/films/choices` | A | | `{visual:[{id,name,hint}],narrative:[],genre:[],release:[],style:[]}`; `custom` is among the ids; `style` only matters for action |
| GET `/api/packs` | A | | `{packs:[Pack without shots + count]}` |
| POST `/api/packs?name=` | A | raw ZIP | 201 Pack |
| POST `/api/packs/folder` | L | `{path}` below a `pack_roots` entry | 201 Pack |
| GET `/api/packs/{id}` | A | | Pack |
| GET `/api/packs/{id}/media?file=&w=320` | A | | a file of the pack, or its thumb with `w`; `file` must be equal to a `shots[].media[].file` of this pack, types of 4.3 only; read from the ZIP member or through `inside()` below the pack folder; immutable cache. Else 404 |
| GET `/api/packs/{id}/page` | A | | sandboxed HTML, section 8.7 |
| POST `/api/packs/{id}/shots` | A | `{shots,aspect_ratio}` from the iframe, max 1000 | Pack; 409 `wrong_state` when the shots are known already |
| POST `/api/packs/{id}/prepare` | A | `{lang,transitions}` | Pack; a check before submit, the job prepares again (8.3) |
| DELETE `/api/packs/{id}` | A | | `{}` removes only our record and ZIP |

---

## 6. Browser events

**Decision: one polled event feed, no SSE and no browser websocket.** Reason: a browser allows six connections per origin, so permanent streams of several tabs would block the page; polling also passes proxies and phones. `GET /api/events?since=<seq>&boot=<id>` answers at once:

```json
{"boot":"hex","version":"v1.01.00","seq":412,"reset":false,"poll_ms":1000,"events":[{"seq":411,"ts":ms,"type":"job","data":{}}]}
```
- Without `since`, with another `boot`, or when the ring (2000 events) no longer reaches back: `reset:true`, `events:[]`; the page reloads its state from the GET routes and continues with `seq`.
- `poll_ms`: 1000 while a render, prompt job or task is active, else 4000. The page uses 10000 while hidden, except when something is active (then `poll_ms`). It polls once immediately after each own change.
- While our server cannot be reached the page backs off, see `core/events.js` in 9.1.
- Events with the same type and key replace the older one in the ring, so a slow client gets only the newest.

| Type | Key | Data | Publisher |
|---|---|---|---|
| `status` | `status` | Status | B2 |
| `catalog` | `catalog` | `{ts}` list changed | B2 |
| `job` | job id | JobRow with progress; any change of state, result, rating, order | B3 |
| `progress` | job id | `{id,progress:Progress}` at most 2 per second and job | B3 |
| `result` | uid | `{id,result:Result}` | B3 |
| `job_gone` | job id | `{id}` | B3 |
| `order` | `order` | `{order:[ids]}` | B3 |
| `prompt_job` | id | PromptRow | B5 |
| `prompt_gone` | id | `{id}` | B5 |
| `experience` | `experience` | `{rev,state,updated,error}` | B5 |
| `item` | item id | Item without `draft` + `ws` | B1 |
| `item_gone` | item id | `{id,ws}` | B1 |
| `draft` | ws | `{ws,rev,client}` | B1 |
| `settings` | `settings` | `{rev,keys:[]}` | B1 |
| `asset` | id | Asset, or `{id,gone:true}` | B4 |
| `media` | `media` | `{}` library changed | B4 |
| `task` | task id | Task | B4 |
| `trash` | `trash` | `{}` | B4 |
| `pack` | pack id | `{id,gone:bool}` | B6 |
| `notice` | none | `{level:"info\|warn\|error",code,text}` toast on all pages | any |

```json
Status = {"comfy":{"online":true,"version":"0.49.0","since":ms,"foreign":0},"plugin":{"ok":true,"version":""},
 "tela":{"state":"unknown|missing|stopped|loading|idle|busy|parked","version":"","source":"","update":false,"error":"","job":null|{"state":"","done":0.4,"text":""}},
 "gpu":{"used_mb":1,"total_mb":24576}|null,"llm":{"configured":true},"catalog":{"ts":ms,"offline":false},
 "roots":{"media":true,"input":true,"ffmpeg":true},"active":{"jobs":1,"prompts":0}}
Task = {"id":"","kind":"cuts|join|film|refmod","title":"","ref":"","created":ms,"state":"queued|running|done|error|canceled","done":0.4,"result":{}|null,"error":null|{"code","message"}}
```
`cuts` result = the answer of the 200 case; `join`/`film` result = `{"file":FileRef,"info":Info}`; `refmod` result = `{"file":"refmods/x.safetensors","name":"x"}`. `ref` = job id (`film`), `<src>/<path>` of the source (`cuts`), RefMod name (`refmod`), `""` (`join`). Tasks live in memory only.
`Status.tela.job` = engine download (F173), refreshed by the monitor every `monitor_active_s` while one runs, else null.

---

## 7. Python interfaces between owners

Only what another module calls. All raise `ApiError` for user errors. `cancelled` is a `Callable[[], bool]`; long functions raise `Cancelled` when it returns true.

### 7.1 B1

```python
# httpd.py
class Request:      # method, path, query: dict[str,str], params: dict[str,str], headers, peer: str, local: bool
    def json(self) -> dict                         # 400 bad_json / 413
    @property length -> int                        # 411 when absent
    def read(self, n: int) -> bytes                # raw body, b"" at the end
class Response:     # handlers may also return a dict (200) or (status, dict)
    @staticmethod json(obj, status=200); empty(status=204)
    @staticmethod file(path: Path, *, mime=None, download: str|None=None, cache="no-cache"|"immutable"|"no-store", cap=0, headers=None)   # Range, HEAD, ETag; cap = most bytes for a Range without an end
    @staticmethod data(body: bytes, mime: str, *, cache="no-store", headers=None)
    @staticmethod stream(chunks: Iterable[bytes], *, status, headers: dict)
class Router:                                      # Router(app)
    def add(self, method: str, pattern: str, handler: Callable[[Request], Any], *, local=False, raw=False) -> None   # raw = body not limited to 8 MiB
def start_server(app, bind, port) -> ThreadingHTTPServer      # serves in a thread; OSError if the port is taken

# config.py
class Config:       # attribute per key of 4.2, paths resolved
    data_dir: Path
    @classmethod load(path: Path, overrides: dict) -> Config
    def update(self, changes: dict) -> list[str]   # validates, writes the file, returns keys that need a restart
    def on_change(self, fn: Callable[[set[str]], None]) -> None
    comfy_loopback: bool; warnings: list[str]
    media_root: Path|None; input_root: Path|None; skills_dir: Path|None; ffmpeg: Path|None      # None = nothing found
    def local_ok(self) -> bool                     # local_actions resolved against allowed_hosts
# store.py
def ensure_space(app, folder: Path, size: int) -> None        # ApiError 507 disk_full
def is_reparse(path: Path) -> bool                            # symlink or junction, by lstat
class Store:                                       # Store(root: Path, log); log.open(root/"log"); takes data/lock, SystemExit(1) when it is held
    root: Path
    def path(self, *parts: str) -> Path            # creates parent folders, stays inside root
    def read_json(self, rel: str, default=None); def write_json(self, rel: str, obj) -> None
    def remove(self, rel: str) -> None; def ids(self, folder: str) -> list[str]       # stems of *.json except index
    def tmp(self, suffix="") -> Path               # unique name in tmp/
    def lock(self, name: str) -> threading.RLock; def close(self) -> None
# security.py
def inside(root: Path, rel: str) -> Path           # ApiError 400 bad_path for .., drive, UNC, junction
def public(obj: Any) -> Any                        # 5.1, copy without absolute paths
# events.py
class Bus:                                         # Bus()
    boot: str
    def publish(self, type: str, data: dict, key: str|None = None) -> None      # thread-safe, stores security.public(data)
    def subscribe(self, type: str, fn: Callable[[dict], None]) -> None          # called in the publisher's thread, must be quick
# log.py: Log(), open(folder: Path); app.log.info/warn/error(msg: str), app.log.exception(msg: str); removes URLs' hosts other than loopback
# settings.py
app.settings.get(key: str) -> Any                  # deep copy, default when unset
# drafts.py
app.drafts.get(ws) -> dict; app.drafts.uses(asset_id) -> list[str]
def apply_patch(draft: dict, patch: dict) -> tuple[dict, list[dict]]            # pure; returns new draft and changes
# items.py
app.items.uses(asset_id) -> int
```

### 7.2 B2

```python
# numbers.py (pure)
def frames_for(seconds: float) -> int
def size_for(ratio: str, side: int, cw: int, ch: int, aspect: float|None, mode: str) -> tuple[int, int] | None    # None = area or tela decides
def window_plan(frames: int, window: int, overlap: int) -> list[tuple[int, int]]
def window_table(frames: int, window: int, overlap: int) -> list[dict]          # Window dicts of Preflight.numbers.windows
def owner_map(blocks: list[dict], windows: list[dict]) -> list[int]             # block n per window; blocks have start/end seconds, first start = 0
def block_frames(start: float, end: float) -> int            # length of an md block in the film
def pass_frames(start: float, end: float, crossfade: int = 0, follows: bool = False) -> int   # length of its render, 8.2
def nearest_ratio(w: int, h: int) -> str                     # one of the six, "" when unknown
def mem_bytes(frames: int, w: int, h: int) -> int
# forms.py (pure; also used by B1 for drafts and items, by B5 and B6)
WORKSPACES: tuple[str, ...]
def default_draft(ws: str) -> dict
def normalize(draft: dict, ws: str|None=None) -> dict       # fills, drops unknown keys, clamps; ApiError bad_field for wrong types
def split_parts(prompt: str) -> list[str]; def join_parts(parts: list[str]) -> str
def trim_text(trim: list[float]) -> str                      # "00:02:500-00:07:000" or ""
def range_of(card: dict) -> tuple[float, float]              # real start and end in seconds
# catalog.py
app.catalog.default_checkpoint(mode) -> str                   # installed main model for a draft without one, "" = none fits; never Remake
app.catalog.fill_model(draft) -> dict                         # puts it into a normalized draft, in place; a choice stays
app.catalog.refresh() -> None                                # re-reads the plugin catalog and publishes `catalog`
app.catalog.get() -> dict | None; app.catalog.models() -> dict; app.catalog.loras(fresh=False) -> list[dict]
# loras.py
def expand(app, draft: dict) -> tuple[list[dict], str]       # rows with "from", trigger words
def insert_words(prompt: str, words: str) -> str             # idempotent
# preflight.py
def run(app, draft: dict, *, fill: bool = False, prompt: bool = True) -> dict     # Preflight; never raises for user errors
    # prompt=False leaves out the codes marked P in 8.2 (used by items before the LLM writes)
# graph.py
@dataclass class Built: prompt: dict; studio_node: str; loader_node: str; md_text: str; assets: list[str]; hash: str; profile: dict; loras: list; triggers: str
def build(app, draft: dict, check: dict, *, job_id: str, seed: int, run: dict | None = None) -> Built
    # run (made by chain.py): md {"md_text", "start", "numbers", "merge": bool}; pack {"package_id", "shot": int}
    # None = first run of the draft; a pack graph cannot be built without it
def body(built: Built, *, job_id: str, prompt_id: str, client_id: str) -> dict
# comfy.py
app.comfy.online: bool; app.comfy.client_id: str
app.comfy.status: dict                                       # last Status of section 6; the monitor composes it (gpu from app.gate, active from app.jobs / app.prompts)
app.comfy.get(path, timeout=…) -> dict; app.comfy.post(path, body, timeout=…, headers=None) -> dict      # ApiError comfy_*
app.comfy.submit(body) -> None                               # SubmitError(definite: bool, message, node_errors, code)
app.comfy.queue() -> list[QueueItem]                         # QueueItem(prompt_id, workflow_id, running: bool)
app.comfy.history(prompt_id) -> dict | None
app.comfy.find(workflow_id: str) -> list[str]                # all prompt ids of this workflow id: queue, running, history; by execution_start_time, not started last
    # GET /api/jobs?workflow_id=<id>, no `limit`; fallback GET /history?max_items=200 (prompt[3].extra_pnginfo.workflow.id) plus /queue
    # do not trust sort_order: successors copy extra_data and with it create_time
app.comfy.cancel(prompt_id) -> bool                          # jobs route, else delete + targeted interrupt
app.comfy.ensure_input(asset_id: str, cancelled) -> str      # "h3tela/<16 hex>.<ext>"; direct copy into input_root, else HTTP upload
app.comfy.fetch(file: dict, limit: int = 1 << 30) -> Iterator[bytes]    # {filename, subfolder, type}: /view or the studio preview route
app.comfy.subscribe(fn: Callable[[str, dict], None])         # every text event, plus ("ws_open", {}) and ("ws_closed", {})
# engine.py
app.engine.tela() -> dict                                    # raw {running, busy, parked, ready}
app.engine.free() -> tuple[bool, str]
app.engine.exe() -> Path | None                              # tela.exe from the last status, never sent to non-local clients
```

### 7.3 B3

```python
# gate.py
app.gate.gpu() -> dict | None
app.gate.llm(cancelled, on_wait: Callable[[str], None]) -> ContextManager[None]       # used by B5 around a run of LLM calls
app.gate.render(cancelled, on_wait) -> ContextManager[None]                           # used by jobs.py
# jobs.py
app.jobs.submit(draft: dict, *, confirm: list[str] = (), idem: str = "", title: str = "", item: str = "") -> dict   # {id,state,seed,seed_next}; ApiError 409/422
app.jobs.active() -> int                                     # queued or running
app.jobs.get(job_id) -> dict; app.jobs.row(job_id) -> dict
app.jobs.uses(asset_id) -> list[str]; app.jobs.active_uses(asset_id) -> bool
app.jobs.last_profile() -> dict | None; app.jobs.same_hash(hash: str) -> str           # id of the newest done job with this hash, "" = none
app.jobs.history.delete(ids: list[str], files: bool) -> list[str]   # trash ids
app.jobs.path_owner(rel: str) -> str                         # job id for an output path, "" = unknown
# explain.py (pure)
def explain(raw: str) -> dict                                # {code,title,advice,raw}
```

### 7.4 B4

```python
app.assets.get(asset_id) -> dict; app.assets.path(asset_id) -> Path
app.assets.add_file(path: Path, name: str, *, move=False) -> dict; app.assets.add_bytes(data: bytes, ext: str, name: str) -> dict
app.media.resolve(ref: dict) -> Path                         # any FileRef; ApiError file_gone / bad_path
app.media.ref_output(filename: str, subfolder: str) -> dict
app.media.info(ref_or_path) -> dict                          # Info, cached by path+size+mtime
app.media.output_dir() -> tuple[Path, str]                   # folder for our own joins and the src ("output" or "store")
app.tasks.run(kind: str, title: str, fn: Callable[[TaskCtx], dict], key: str = "") -> dict     # same key while running = same task; TaskCtx.progress(x), .cancelled()
app.tasks.active() -> int; app.tasks.get(id) -> dict
app.trash.put(kind: str, title: str, files: list[Path], docs: dict[str, Any] | None = None) -> str
app.trash.on_restore(kind: str, fn: Callable[[dict], None])
# ff.py
def tools(app) -> tuple[str, str]                            # ffmpeg, ffprobe; ApiError ffmpeg_missing
def run(app, args: list[str], *, stdin=None, timeout: float, cancelled=None) -> bytes          # no window on Windows, stderr tail in the error
# video.py (all take a Path)
def probe(app, p) -> dict
def cuts(app, p, start=0.0, end=0.0, cancelled=None, progress=None) -> list[dict]              # {t, kind, score}, absolute seconds
def frame(app, p, t: float, long_edge: int, quality=0.9) -> bytes                              # jpeg
def last_frame(app, p) -> bytes                                                                # png
def sheet(app, p, times: list[float], *, cuts=(), suspects=(), tile=320, max_edge=1600) -> bytes   # jpeg, times printed below tiles
def picture(app, p, long_edge: int) -> bytes                                                   # jpeg copy for the LLM
def tone(app, p, t: float) -> dict                                                             # {t, median, dark:{hue,sat,rgb}, mid:{…}, bright:{…}}
def still_points(app, p, start, end, parts: int) -> list[float]                                # quiet split times
# join.py
def join(app, clips: list[dict], out: Path, *, w=0, h=0, crf=19, sound="keep", song: Path|None=None, cancelled=None, progress=None) -> dict   # Info
    # clip = {"path": Path, "seconds": float|None, "audio": Path|None, "audio_range": [a, b]|None}
    # audio_range = seconds of the audio file; may start below 0 or end behind the file: those parts are silence of the right length
```

### 7.5 B5

```python
# prompts/engine.py  (service app.prompts)
app.prompts.create(kind, draft, *, card=None, idem="", item="", auto=False) -> dict    # PromptRow
app.prompts.get(id) -> dict; app.prompts.cancel(id); app.prompts.active() -> int
app.prompts.patch(id) -> dict                                # Patch of 7.6
app.prompts.check(draft) -> dict                             # answer of /api/prompt/check
def register_pipeline(kind: str, fn: Callable[[Ctx], dict]) -> None      # fn returns PromptJob.result; called on import of h3tela/films

class Ctx:                                                   # replay model: run() may be called again after a restart or an answer
    app; id: str; draft: dict; input: dict
    def step(self, id: str, key: Any, fn: Callable[[], Any], label: str = "") -> Any     # runs fn once per (id, key); stored result is returned later
    def ask(self, step: str, data: dict, check: Callable[[dict], list[dict]], round: int = 0) -> dict    # stored answer of (step, round), or pauses the job
                                                             # an answer with `cards` replaces input.draft.cards before the replay (4.7)
    def progress(self, label: str, done: int, total: int) -> None
    def cancelled(self) -> bool
    # parts: list of str | (label: str, jpeg: bytes); messages: list of {"role", "parts"}
    def llm_json(self, tag: str, system: str, parts: list, schema: dict, *, temperature: float, max_tokens: int, unit=0) -> dict
    def llm_text(self, tag: str, messages: list, *, temperature, max_tokens, unit=0) -> str
    def set_units(self, units: list[dict]) -> None           # {n,title,seconds,skip}; adds rev and the other keys of 4.7; existing prompts are kept when n and title match
    def write(self, spec: "Spec") -> dict                    # W + clean + check + at most `retries` repairs; stores and returns the unit
    def save_image(self, name: str, jpeg: bytes) -> dict     # FileRef in store/prompt/<id>/
    def read_card(self, card: str) -> dict                   # call P, cached: {"json":{…}, "looks":{…}}
    def warn(self, text: str) -> None

@dataclass class Spec:
    unit: int; profile: str; seconds: float
    facts: list[str]                                         # lines of PROMPTING 6.3
    images: list[tuple[str, bytes]]                          # (label text, jpeg)
    tags: list[str]                                          # allowed, e.g. ["<Picture 1>", "<Video 1>"]
    must_tags: list[str]; lines: list[dict]                  # {"id":"L1","sx":"S1","lang":"Chinese","text":""}
    shots: int | None; time_rule: str                        # "none" | "cuts"
    audio: str                                               # "none" | "reuse" | "timbre" | "generate"
    values: dict[str, str]                                   # choice sections: {"dr.visual":"live_action"}
    extra: list[str]                                         # optional section ids to add
    wish: str; lang: str; note: str = ""; whole: bool = False
# prompts/registry.py
def section(app, id: str, value: str = "") -> str            # patched text; ApiError profile_locked
def choices(app) -> dict                                     # answer of /api/films/choices
# prompts/validate.py (pure)
def check(text: str, spec: Spec) -> dict                     # {text, errors:[Finding], warnings:[Finding], fixed:[str]}
# prompts/hans.py (pure): to_hans(text: str) -> str          # text inside <d>…</d> is converted too unless its language is not Chinese
# prompts/stamp.py (pure): make(draft, profile, version, windows, audio) -> dict; stale(draft, check: dict) -> list[str]
```

### 7.6 Patch: from a prompt job into a workspace

```json
Patch = {"ws":"replace","form":{…only changed keys, nested…},"cards":{"video:1":{"trim":[0,6.7]}},"cards_replace":false,
         "film":{},"models":{},"loras":null|[…],"recipe":null|"","must":null|true,"triggers":null|true,"title":null|"",
         "ai":{},"stamp":Stamp|null,"looks":{},"warnings":["會取代目前的分鏡 md"]}
Stamp = {"job":"","profile":"","skill":"","version":"","mode":"","remake":false,"cards":["image:1:<sha16>:person"],"trim":[0,0],
         "frames":124,"windows":1,"audio":"forced","ratio":"16:9","prompt_sha":""}
```
`cards_replace:true` (films): the whole card set of the job replaces the one in `md`. null = keep the value of the workspace, except inside `film`, where it is a value. Values of the patch follow `PROMPTING.md` 10.2.
A **film** patch always carries, from the job's draft: `models`, `loras`, `recipe`, `must`, `triggers`, `title`, `seed` (only a film patch has this key) and `form.{mode, preset, sampler, steps, cfg, shift_v, shift_a, ratio, side, cw, ch, audio, output, up, ref_size, refmods, dials, inpaint, cn, engine, release_vram}`, so that nothing set for the film before stays active. `film` is always `{"picks":null,"join":"auto","sound":"auto"}`: all blocks, joined. The profile was chosen for these models; with whatever was last set in `md` the prompts would not fit and the stamp would be stale at once. `apply_patch` sets keys, never deletes others, except `cards_replace` and `looks` (merged per picture number). A `single` patch goes to the workspace of the job's draft; story and rfilm go to `md`.

### 7.7 B6

```python
# md.py (pure)
def parse(text: str) -> dict                                 # MdDoc; never raises
def write(doc: dict) -> str
def with_job_line(text: str, job_id: str) -> str             # "# webui-job: <id>" before the first block; replaces an older one
def map_prompts(text: str, fn: Callable[[int, str], str]) -> str     # changes only prompt bodies, keeps all other bytes
def pick_values(picks: list[int] | None, total: int) -> tuple[str, str]     # ("顺序生成","1!") / ("手动设置","2,4-6")
def fingerprint(text: str) -> str                            # sha256 of the text with LF, as the plugin computes it
def key(text: str) -> str                                    # md_key: first 16 characters of the fingerprint without the job line; "" for an empty text
def tags(block: dict) -> list[str]; def segment_window(seg: dict | None) -> tuple[int, int] | None
# packs.py
app.packs.prepare(pack_id: str, lang: str, transitions: dict, *, words: str = "", picks: list[int] | None = None, cut: Iterable[int] = ()) -> dict
    # Pack with fresh "prepared"; ApiError 422. words: loras.insert_words into prompt_zh and prompt_en before the plugin's prepare.
    # 硬切 is written into shot 1, every picked shot whose predecessor is not picked, and the numbers in cut. prepared.key covers all arguments.
app.packs.get(pack_id) -> dict; app.packs.source(pack_id) -> str
# films/mdfilm.py
def from_cuts(app, draft: dict, cuts: list[float]) -> dict
```
`h3tela/films/__init__.py` imports `story` and `replace`, which call `register_pipeline`; `prompts/engine.py` imports `h3tela.films` in `start()` and tolerates its absence.

---

## 8. Build and run rules

### 8.1 Draft to graph (B2, in this order)

1. `forms.normalize`. 2. LoRA rows: `draft.loras` with `on`, then recipe, then must; the same file once, priority stack > recipe > must; strength 0 dropped. 3. Remake detection and effective preset (F018, F026, T4, T5, T32): with Remake send `preset:"remake"`, `follow:true`, `sampler/steps/cfg/shift_* ""`. 4. Cards that are sent: mode rules of C5, minus mask and ControlNet source, minus audio in Remake; `t2v` none, `fl` only first/last. A ControlNet source or mask card is still written to `studio_media`, but counts as not sent (T1). 5. Extras that do not belong to the mode are reset to their defaults (`refmods`, `inpaint`, `face`, `ref_size`, `compare` in frame modes); `refmods[].name` is filled. 6. `face_blur:"关"`, `face.mode` `off` or `white`. 7. Film: see 8.3. 8. `neg:""` when windowed (T31), `follow` kept, `seconds` kept, blanks as `""`. 9. Trigger words into every part or block body (also into `edits`); for packs they go through `packs.prepare(words=…)`, because the prompts live in the plugin's snapshot. 10. `studio_media`: slot numbers of C3; path `h3tela/<sha16>.<ext>` or `<output path> [output]`; `trim [0,0]` and `opts` null → `trim:""` without `opts`; otherwise video gets both `trim` and `opts` (`fps`, `size` default 24/720P, `skip`, `cap`). 11. Nodes `2`, `5`, `6` (only with rows), `7` (packs), literal values of C5; for packs the loader always gets `start:"手动设置"` and `shot_index:"<one shot>"` (8.3). 12. `hash` = sha256 of the sorted graph JSON without the job line; `profile` = everything that reloads tela (F019).

**Canvas length with inpaint.** tela refuses a canvas shorter than the render (17k+5, rounded up). `graph._fit_canvas` reads the canvas a little past the chosen range, or shortens the render when the file ends (warn `canvas_short`), and sends `follow:false` with the exact length. Film blocks that would read past the end are blocked (`canvas_short`), and so is `@sound source` (`inpaint_sound`).

**Source sound with inpaint.** The plugin sends tela the path of the canvas as `audio`, and tela's server only takes `forced`, `generate`, `none` (HTTP 400, seen live). So `graph.sent_audio` asks for `none`, and `chain.add_source_sound` puts the matching piece of video 1 on every finished result (picture copied, metadata kept). A film is then joined by us. Whole mode and packs use generated sound instead.

### 8.2 Checks (`preflight.run`)

The page calls it 400 ms after the last change; `app.jobs.submit` runs it again and refuses.
`block` → 422. `confirm` → 409 `needs_confirm` unless its code is in `confirm`. `warn` → shown only. Codes marked P depend on the written prompt.
Second run in `preparing` (nobody is there to answer): only `block` codes count, new `confirm` codes are ignored. `comfy_offline`, or an engine state that is still `unknown`, puts the job back to `queued` with `wait:"comfy_offline"`; `engine_missing` needs a state that was really reported.

| Level | Codes |
|---|---|
| block | `comfy_offline` `engine_missing` `ffmpeg_missing` (only if ffmpeg is needed) `checkpoint_missing` `encoder_missing` `lora_missing` `preset_lora_missing` (`details {file,folder}`) `path_not_ascii` (T20) `prompt_empty` P `block_prompt_empty` P `video1_missing` `video1_reserved` `media_missing` `ratio_required` (multi without video, ratio auto; carries action `ratio` with the nearest ratio of picture 1) `first_missing` `last_missing` `remake_model_missing` `remake_edit_model` (Remake "edit" checkpoints need sigmas the plugin does not send) `remake_media_missing` `inpaint_mask_missing` `inpaint_mask_video1` `inpaint_canvas_missing` `canvas_short` `inpaint_sound` `inpaint_with_cn` `cn_file_missing` `cn_range` `cn_source_missing` `cn_windowed` `up_file_missing` `up_remake` `up_model_missing` `white_unavailable` `tag_not_sent` P (`details.tag`, per block) `md_invalid` `md_none_picked` `md_block_media` `md_passthrough` (whole mode, no video 1, over 20 s) `pack_missing` `pack_invalid` `prefix_invalid` `trim_invalid` `number_invalid` `file_gone` |
| confirm | `long_pass` `same_graph` `window_parts` P `prompt_failed` P `wish_changed` P (also for the options of the AI panel, `stamp.ask_sha`) `cards_changed` P (a card holds another file than the one the prompt was written for, or video 1 begins elsewhere; also when the prompt was changed by hand; in `md` only cards of the picked blocks) `path_unknown` (`details.name`; non-ASCII name whose file could not be located) |
| warn | `family_mismatch` `preset_changed` `accel_mix` `audio_generated` `cfg_windows` `neg_inactive` `canvas_short` `autofill_on` P `autofill_off` P `looks_unused` P `looks_env_dropped` P `same_person_cards` `cards_unsent` `tags_in_frame_mode` P `parts_one_window` P `reload` `memory` `size_high` `md_block_unused` `md_gap_included` `md_one_window` `md_union_pictures` `md_directive_ignored` `cn_video1` `face_skipped` `save_forced` `prompt_stale` P `weight_syntax` P `unverified_combo` `desc_missing_audio` `pack_cut_forced` (a picked shot asks for 接續 but its predecessor is not picked) |

- Length of a pass in an md block = the `17k+5` rounding of (`block_frames` + lead), lead = crossfade frames, at most the block's start frame, 0 with `@continue` or `@relay` (`numbers.pass_frames`). 10 s with a 12-frame crossfade is 260 frames, not 243. The same number decides `long_pass`, whether `@segment` applies (pass longer than its window) and `MdPlan.blocks[].frames`. `@passthrough` renders nothing and never counts.
- `long_pass`: any pass over `max_frames`; in `md` the actions are `segment` and `keep`, for packs only `keep`. In the generate view: `trim10` (follow + video 1), `by_cuts` (ref mode + video 1), `windows`, `seconds10` (not following), `keep`. `keep` = add the code to `confirm`; it is stored in `job.confirm`. This replaces `allow_long` and also covers F041.
- `window_parts` (F098): actions `back`, `split_shots`, `llm_parts`, `keep`.
- `same_graph`: actions `new_seed`, `show`, `keep`. Only with a fixed seed and without md.
- `prompt_failed`: the prompt equals `stamp.prompt_sha` and `app.prompts.check` reports errors. `app.prompts` may be None; then skip it and `prompt_stale`.
- `tag_not_sent`: when the source sound is used (`effective.audio` = `forced`) and no audio card is sent, `<Audio 1>` means the sound track of video 1 and is allowed.
- `hash` and `same_as` are filled only for a fixed seed: `run` calls `graph.build` with the seed of the draft. `submit` stores the hash of the graph really sent.
- A pack has no `hash` and no `same_graph`.
- When ComfyUI is offline the other checks still run with the cached catalog.
- The effective audio of F056, auto-fill prediction of F089/T29 and the warnings of F092 are computed here.

**Actions** (closed list; the page ignores unknown ids; handlers in `gen/submit.js` unless an owner is named)

| id | Effect |
|---|---|
| `trim10` | `cards.video:1.trim` = the first 10 s of the present range |
| `by_cuts` | cuts of video 1, `/api/md/from_cuts`, save as draft `md`, open `#/md` |
| `windows` / `seconds10` | `form.window.on:true` / `form.seconds:10` |
| `segment` (F4) | writes `@segment context,window=141,overlap=39` into the blocks of `details.blocks` through `/api/md/write` |
| `keep` | adds the issue's code to `confirm`, only for level `confirm` |
| `back` | closes the dialog and focuses `field` |
| `split_shots` | `/api/prompt/split_shots`, result into the prompt |
| `llm_parts`, `rewrite` (F3) | `startPromptJob("single", ws)` |
| `keep_prompt` | `stamp` = old stamp + `details.stamp`, so the next change is noticed again; `null` without it |
| `write_looks` (F3) | `writeLooks(ws)`: appends the look cards as sentences to the prompt and shows the change |
| `new_seed` | `seed.mode:"random"` |
| `show` | opens `#/history/<details.job>` |
| `ratio` | `form.ratio = details.value` |
| `copy_link` | copies `details.link` (F020) |
| `goto` | `go(details.route)` |

### 8.3 Films

- `md`: `md_text = md.with_job_line(text, job_id)`, start and numbers from `md.pick_values`. `render:"whole"`: copy the first picked block's `@segment` into `form.window` (T22), `window.on:true`, `save` free. `render:"blocks"`: `output.save:true`; `form.window` as chosen, default off (T23).
- Join `auto` for md = `plugin` when all picked blocks have the same size and sound, mode is not `replace`, there is no passthrough, more than one block and the job was never resumed; else `own`. `form.md.merge` = join is `plugin`. Whole mode and one single block: no join.
- Join for packs is always `own` (or `none`); `plugin` is treated as `own` and `record.film` of a pack run is ignored. The plugin joins uncut shots together with every old `block_*.mp4` in the pack's shared folder, only when the last shot of the pack ran, and does not read `merge` there.
- **Every resumed job ends with our own join** over `job.results`, one per block (newest), in block order; `merge:false` from the first resume on.
- Sound `auto` = `source` when mode is `replace`, video 1 has sound and every generated block keeps the source sound; else `keep`. `source` replaces each block's sound by video 1 in one filter graph, so it stays continuous. The piece for block b, in frames of the film timeline:
  - `end = round(range_end*24) - h`; `h` = crossfade frames of block b+1 if b+1 was the next block of the selection that b's run was sent with (`runs[].start/numbers`), else 0. The plugin holds these frames back and blends them into b+1.
  - `start = end - record.frames` (a crossfaded block starts early by its own lead, so do not use `range_start`).
  - `audio_range = [start/24 - hold, end/24 - hold]`, `hold` = the header's `@hold` rounded to frames, because `@range` counts from the held first frame; then add the card's trim start to both, and clip to the trimmed part. What lies before the trim start or behind the trim end is silence.
- Own join: scales and pads to the size of the first generated block, 24 fps, H.264 `output.crf`, AAC 192k, silence for silent clips; pack shots are cut to `seconds` when `film.cut`. The pictures are copied without loss when codec, size and audio layout match and nothing is cut; the sound is always built new with exactly 2000 samples per frame, because copied AAC brings the padding of every clip along. An empty `.part` reserves the name, then the film is written to it and renamed. Output `<media_root>/H3StoryboardTela/<yyyymmdd_HHMMSS>_<name>.mp4`.
- If the plugin's join is missing from the last record, start the own join.
- 按鏡頭分段 (F047) = `md.from_cuts`: one block per shot with the same prompt and settings, pieces under 0.5 s merged, `film.join:"own"`. It is one md job, not many jobs **[differs]**.
- **Resume of an md** (F111, T6, T7), same stored `md_text`. First `comfy.find(job id)` (8.4). Then read `<input_root>/feihou_h3_motion/<first 16 of md.fingerprint(md_text)>.state.json`. It is usable when `done` is false, `block` = `next` and `picks` = the list of the last run (`[]` for 顺序生成). It can be gone: the plugin prunes it after 48 h, `input` may have been cleaned.
  - usable: 顺序生成 `numbers:"<next>"` without `!`; 手动设置 the same list. The plugin continues in its old series.
  - not usable, or `input_root` unknown: 顺序生成 `numbers:"<next>"`; 手动设置 **only the picks without a result**, because the plugin would start the old list again at its first pick. The plugin makes a new series, so block `next` loses its tail frame or crossfade: if it has `@continue`, `@relay` or a crossfade, the resume route returns the warning.
- **Packs run one prompt per shot, driven by B3, for all shots and for picks alike [differs]** from C5h and C9: loader `start:"手动设置"`, `shot_index:"<k>"`, the rest as in C5h. With a list of one shot the plugin queues no successor, and its progress file, which is keyed by the pack and not by our job, cannot make a new job start in the middle. After the record of shot k is stored, B3 submits the next pick. `next` = first pick without a result; resume = go on there.
- Before the first shot of each start or resume B3 calls `packs.prepare(…, words, picks, cut)` and stores `sent.pack`; runs use this snapshot, not `Pack.prepared`, which another job may replace. All jobs on one pack share the plugin's folder with `tail_NNN.png`, so a 接續 shot whose predecessor is not picked must be 硬切 (`picks`), and also the next shot of a resume when another job ran the same pack since this job's last run (`cut`, plus a warning). The pack document remembers the job that ran it last (`_user`), so this also holds when that job is deleted from the history.

### 8.4 Job life (B3)

`queued` → take the oldest in `order` when ComfyUI is online and its queue has no foreign job → `gate.render` → `preparing` (preflight again, `ensure_input`, pack prepare) → mint `prompt_id`, append the run, **save**, `submitting` → POST → `running`. Then per C9:
- Accept ws events only for a known `prompt_id` or `workflow_id`/`workflow` = job id. A new `prompt_id` with our workflow id becomes a new run.
- `/history/{prompt_id}` is the truth. A record is taken once per `uid`. Copy `studio` files (`source`, `white`, unsaved `video`) into `store/jobs/<id>/` at once.
- After a finished md run with `md.is_last` false wait (packs: 8.3) for the successor at least `chain_grace_s` with repeated `/queue` reads; then `error` code `chain_broken` with `next` set.
- **Lost sight of the chain**: after our start, after every websocket reconnect, before a resume and before `chain_broken` or `lost`, call `comfy.find(job id)`, add unknown ids as runs and read `/history/{id}` of each. Blocks 2..n have random ids, and those that finished while our server was down are neither in `/queue` nor in `runs`.
- `node_errors` in a 200 answer: cancel that id, `error`. Definite refusal: `error`. Unknown result: look up `/queue`, `/history` every `job_poll_s`; not found after `miss_limit` misses with `/history` read last → `error` code `lost`.
- `execution_cached` containing node 2 and no new record: state `reused`, `reused_from` = `same_hash`, results copied from there.
- Cancel: set `cancel`, `comfy.cancel` for the live run, then re-read `/queue` for a successor until two empty reads. A cancel during `submitting` is honoured after the POST returns. `execution_interrupted` = `canceled`. A cancel in `joining` stops the join task: the job becomes `done` with `film.state:"error"`, `film.error:"canceled"`, and the own join can be started again.
- Resume clears `cancel`, `error` and `ended`, raises `resumed`, sets `in_queue:true` and puts the job at the front of `order`.
- ComfyUI unreachable: state stays, `wait:"comfy_offline"`.
- **Restart of our server**: `submitting` and `running` jobs are looked up by their saved ids and `find`, never submitted twice. `preparing` without an open run → `queued`. `joining`, or `film.state` `wait` or `run` → delete the `.part` file and start the own join again. A pack job between two shots goes on with `next`. Tasks are not restored.
- A job on its way into the trash is locked: every change, resume, join, save or second delete gets 409 `wrong_state`.
- 載入模型中: progress state `loading`, only when the last plugin state is `prepare` or `assets`, no event for `loading_quiet_s`, and `/tela/status` says not running or not busy (T9).
- Live preview: the event handler only hands the file name to thread `live`, which fetches it, keeps only the newest bytes in memory and raises `progress.preview.tick`; drop them at the end.
- ETA (F147): median of the last 4 comparable jobs, else null.

### 8.5 GPU gate (B3)

Two kinds of holders, `llm` and `render`; never both when the LLM shares the card. `render` is always exclusive: a job and a RefMod run cannot hold it together. If the LLM does not share the card, `llm` returns at once and `render` waits only for another `render` holder. Before `llm`: no active run of ours and an empty ComfyUI queue, `engine.free()`, `POST /free`, then wait until parked or stopped and used memory below `gpu_free_mb` (polled every `gate_poll_s`, at most `gate_free_s`, then go on with a warning). Before `render`: no LLM call running. No nvidia-smi: skip the memory test. B5 holds `llm` for a whole step sequence of a job and releases it at `needs_input`.

### 8.6 生成清單 and 一鍵全自動 (B1 with B5 and B3)

`items.write` creates one `single` prompt job per item (`item` set). With `auto:true` it first runs `preflight.run(…, prompt=False)` per item: items with `block` or unconfirmed `confirm` issues come back in `failed`, keep them in `issues` and are not written, so no LLM work is wasted.
The bus callback for `prompt_job` only queues the id. Thread `items` then calls `prompts.patch`, `apply_patch`, sets `ok` / `warn` / `fail` with the findings. All items of an automatic call share an `auto` id and `auto_confirm`; when none of them is `writing` any more, those with `ok` or `warn` are submitted in list order. While ComfyUI is offline the batch waits. A refused send stores `issues` and `error` in the item and the others go on.
`items` always passes `idem = "item-<id>-<rev>"` (the rev before the send) to `jobs.submit`, so a crash between submit and saving, or a second click, cannot double a render.
This runs in the server and survives a restart: on `start`, each item in `writing` is compared with its prompt job (the event may have been lost) and unfinished batches go on.

### 8.7 Packs (B6)

ComfyUI is on this PC, so a ZIP is stored in `data/packs/` and `inspect {source:<that path>}` is called; `upload` is not used. A static JSON script (`dh-project-data`, `mv-project-data`, `feihou-shotlist`) is parsed with `html.parser`. Without one `needs_browser:true`: the page opens `/api/packs/{id}/page` in `<iframe sandbox="allow-scripts">`. That answer has `Content-Security-Policy: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:` and our own collector script at the end, which reads the `article.unit` cards and sends `{type:"h3tela-pack",shots,aspect_ratio}` by `postMessage` to the parent. F4 accepts it only from that frame's window, then posts it to `/shots`. The server validates every field again.

### 8.8 Prompt engine (B5, B6)

`PROMPTING.md` sections 2-9 are the specification, with these additions:
- `skills/skillmap.json` gets `profiles` (section lists per call, full and lean), `patches` (3.3; each marked `lang:true` when it only turns English into Chinese), `choices` (ids and names) as data. For `ai.lang:"en"` the `lang` patches are not applied, OUTPUT asks for English and S14 is reversed.
- Retries: `ai.retries` 0-2, default 2. The 繁中對照 of a Chinese prompt is a character conversion in the page, no LLM call; only for `ai.lang:"en"` with `prefs.translate` the unit gets `zh_hant` from an LLM call; else it is `""`.
- numpy and Pillow are not used. `video.cuts` decodes 64x36 rgb24 frames through a pipe and applies the two rules of 8.2 step 2 in plain Python, plus the flash filter; `video.sheet` tiles raw rgb24 and draws digits from a built-in bitmap font, then encodes with ffmpeg.
- LLM errors shown to the user never contain the address. Context size: `llm_ctx`, else `meta.n_ctx` of `/v1/models`, else 32768. Do not depend on `/props`. A call ends with `llm_timeout` after `llm_idle_s` without a token (five times as long before the first one) or `llm_total_s` in all.
- Repairs without a new LLM call: a missing `(Sx)` after a speaker, and sound fields whose text follows from the settings (`N/A`). With generated sound or a timbre reference a missing or empty `overall_soundscape` is S1, the model must write it.
- `hans.py`: character table plus phrase exceptions (乾坤, 瞭望, 著作, 覆…). Create `t2s.txt` with the Windows function `LCMapStringEx` in a scratch script and correct the known errors (麼→么, 乾→干, 著→着 …); the running server only reads the file.
- Pipelines: `single` and `read_card` in B5, `story_film` and `replace_film` in B6 on the `Ctx` interface. Character Swap LoRA is only proposed (`lora_hint`, film `warnings`).
- **Profile `swap.remake` is in v1.00** (sections of call "Remake", without `rm.bg`). Auto-pick chooses it in `replace` when the effective preset is `remake`. It always writes English (`ai.lang` is ignored, S14 = no Chinese, negative wording required, S5 also allows `reference` for pictures). The writer may emit time-tagged expression lines `[mm:ss.xx-mm:ss.xx]`; `windows_text.split_timed(text, windows) -> list[str]` turns them into one part per window by the rule of `skills-motion.md` 4.1 and removes the tags, then S10 is checked. Longer than one window: window 192/39, `window.on:true`, one part per window; for one window the tags are only removed. In `multi` with a Remake model the plan route answers `mode_hint` 改用人物替換模式 and the profile is locked, because `transfer.remake` is later.
- Remake prompts are English, so with `prefs.translate` they get `zh_hant` as above.
- A speaker who is not the main person of the shot is reported in the shot table (B4); the validator has no check of its own for it.
- Story without any picture: mode `t2v`, profile `frames`, all joins 硬切.

### 8.9 RefMod 製作 (feature F214; B4, button in F2's RefMod section, local clients only)

Bakes one picture card into a RefMod with the engine's command line. `refmod.make(app, ref, name, label, size) -> task`:
1. `name` matches `^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$`; target `<media_root>/../models/refmods/<name>.safetensors` must not exist (409 `exists`, never overwrite); `size` one of `0.5mp 1.0mp 1.5mp`; `label` at most 60 characters, a leading `-` is removed, empty = name. The file is a picture (asset or output).
2. 409 `busy` unless no job of ours is active, the ComfyUI queue is empty and tela is not busy. Then hold `gate.render` for the whole run.
3. Find, below `models/vae`, the folder that holds `minimax_h3_video_vae_fp16.safetensors`, `minimax_h3_video_vae_int8_convrot.safetensors` and `minimax_h3_audio_vae_fp32.safetensors`; none = 422 `preflight_failed` naming the missing files. tela looks only in `<models dir>/vae`, not in subfolders: if the folder is not itself called `vae`, create `data/refmod_models/vae` as a junction to it (`_winapi.CreateJunction`) and remove the junction afterwards with `os.rmdir`, never with a recursive delete. A leftover from a killed run is removed the same way when the media service starts.
4. Run with an argument list, no shell: `[exe, "refmod", "--ref", "<picture>:<size>", "--name", label, "--concept", "character", "--models", dir, "-o", "<data>/tmp/<id>.safetensors"]`, limit `refmod_s`, cancel kills the process. The picture is first copied to an ASCII name in `data/tmp`.
5. Move the result to the target without replacing, refresh the catalog, finish the task. The page then offers to add it to `form.refmods`.

---

### 8.10 模型經驗 (`experience.py`)
- `data/experience.json` keeps two separate parts: `manual` (typed by the user, only changed by PATCH and by "mine") and `rules` (rebuilt from the newest 60 ratings; ratings with a note go first). `banned` holds deleted and moved rules; the same wording never comes back.
- `data/experience_notes.json` keeps a copy of the ratings (newest 500). Deleting a history entry copies its rating first (`remember`), so rules do not disappear; taking a rating back removes it.
- A change is noticed through `job` events and a digest of the ratings that have a note. `experience_s` after the last changed rating the LLM condenses once, under `gate.llm`. A rating without a note costs no call. A failure keeps the old rules and the digest, so only a new rating or the button tries again.
- Without an LLM the ratings wait; they are condensed after one is set up. With `auto:false` they are recorded, and condensed only by the button.
- A rule needs a source with a note, has a scope (`all`, a mode, `film`), and may not contain tags or section names.
- `block(ws)` gives the section "使用经验". It stands after the skill and before OUTPUT, so the format wins. The writer drops the rules, never `manual`, when the context is too small. Empty or `use:false` gives exactly the prompt of the skills. The story film adds it to calls A and B, where nothing is dropped.

## 9. JavaScript interfaces

ES modules under `/static/js/`. No globals. Every module exports named functions; views export `mount(el, params) -> {unmount(), update(params)?}`. At most four `<video>` elements have a `src` at a time; one that is not visible loses it (each open one can hold one of the six connections). Never rebuild an element that contains the focused field or a playing video: use `keyed` and change only what differs. All text through `t`; plugin text through `s2t` for display only.

### 9.1 F1 core

```js
// core/api.js
class ApiError extends Error { status; code; details }        // message = server text
get(path, opt), post(path, body, opt), put, patch, del         // opt {timeout ms, signal}; adds X-H3Tela; resolves to the JSON
upload(path, blob, {onProgress, signal})                       // XHR, raw body
fileUrl(ref, {dl, name}), thumbUrl(ref, w = 320)
// core/store.js: small observable state
get(key), set(key, value), on(key, fn) -> off, update(key, fn)
// core/draft.js
WS; load() ; get(ws) ; on(ws, fn(draft, origin)) -> off
patch(ws, path, value, origin)                                 // path "form.window.on", "cards.image:3"; undefined deletes; autosave after 900 ms
replace(ws, draft, origin); flush(ws); reset(ws); apply(ws, {prompt_job}|{job}) -> changes
swapCards(ws, a, b); setCard(ws, key, assetOrRef, name)        // rules below
unsaved(ws) -> bool                                            // drives 尚未儲存
// core/check.js
get(ws) -> Preflight|null; on(ws, fn) -> off; now(ws, {fill}) -> Promise<Preflight>; watch(ws) -> unwatch    // 400 ms after changes while watched
// core/events.js
start(); on(type, fn(data)) -> off; poke(); onReset(fn)        // sets store key `online`, rules below
// core/router.js: hash routes
go(name, params), current(), on(fn)
// core/focus.js
focusField(ws, field, block = null)                            // opens the route of ws, waits for mount, then dispatches h3:focus
// core/i18n.js: t(key, vars), has(key); core/s2t.js: s2t(text)
// core/ui.js
toast(text, {kind:"info|ok|warn|error", ms, action:{label, run}})
ask({title, body: string|Node, buttons:[{id, label, kind:"primary|ghost|danger"}], input:{value, placeholder, must}}) -> Promise<{id, value}|null>
sheet({title, body: Node, buttons, wide, onClose}) -> {el, close}
menu(anchorOrPoint, [{id, label, icon, disabled, why, run}]), popover(anchor, node) -> close
copy(text) -> Promise<bool>; busy(button, promise); longPress(el, fn)
// core/dom.js
h(tag, attrsOrNull, ...children), $, $$, clear(el), keyed(parent, list, keyFn, createFn, updateFn)
debounce, throttle, fmtTime(sec), fmtBytes, fmtDate(ms), fmtDur(sec), uid()      // uid: 32 hex characters from crypto.getRandomValues
// core/icons.js: icon(name, size=17) -> SVGElement
// shell/modelbar.js: mountModels(el, {ws}), mountLoras(el, {ws})      embedded by F2 and F4
```
Store keys set by F1: `status` (Status), `catalog` (answer of `/api/catalog`), `loras`, `settings` (values), `about`, `online` (bool, our server), `jobs` (Map id → JobRow), `order`, `promptJobs` (Map id → PromptRow), `items` (Map id → Item without draft), `tasks` (Map id → Task). `settings` is changed with `core/settings.js`: `setSetting(key, value)`, `deleteSetting(key)`.
**LAN over http is not a secure context**: `crypto.randomUUID`, `crypto.subtle`, clipboard and notifications are missing on a phone. Only `uid()` makes ids (also for `idem`); nobody uses the first two.
**Cards**: `setCard` and removing a card reset everything of the slot (`trim opts role person desc no_bg`) and delete `form.looks[N]` of a picture, so an old description never sticks to a new picture. In ws `multi`, without a video card and with `form.ratio` `auto`, `setCard` with a picture sets `form.ratio = info.ratio` (F022). `swapCards` also swaps the two `looks` entries; `first`, `last`, `inpaint.mask`, `cn.src`, `film.sound` and tags in the prompt keep their numbers, and a toast says so when one of them points at a swapped card.
**Saving** (F178): every change writes `localStorage["h3tela.unsaved.<ws>"] = {base_rev, draft}` at once (a full storage is ignored), a successful PUT removes it. On load, a copy with the server's `rev` is applied and saved, another `rev` opens the conflict dialog. One PUT at a time per ws; flush on `visibilitychange` and `pagehide`; a failed PUT is repeated after 2, 5, 10, then every 15 s, with 尚未儲存 visible. The normalized answer replaces the local draft only if nothing changed since it was sent, and never the focused field.
**Offline**: after two failed polls `online=false`: poll slower up to 10 s, submit buttons disabled, poll at once on `visibilitychange` and the window event `online`.
`main.js` starts events, keeps these keys up to date, loads each view with a dynamic `import()` and shows an error panel if a module fails.

Routes: `#/gen/multi|replace|fl|t2v`, `#/story`, `#/rfilm`, `#/md`, `#/packs[/<id>]`, `#/jobs`, `#/history[/<id>]`, `#/library[/output|assets|trash]`, `#/models`, `#/engine`, `#/settings`, `#/about`. Phone bar: 生成, 任務, 歷史, 媒體, 更多.
Window events: `h3:submit` (Ctrl+Enter; the visible view submits), `h3:focus` with `detail {ws, field, block}` (sent only by `focusField`; the view opens the tab or section that holds the `data-field`, on a phone also the right column, and the md block), `h3:prompt-insert` with `detail {ws, text}`.

### 9.2 Embeddable parts

| Export | Owner | Used by |
|---|---|---|
| `gen/cards.js` `mountCards(el, {ws, kinds:["image","video","audio"], roles:bool})` | F2 | F4 |
| `gen/controls.js` `mountControls(el, {ws, groups:["common","window","sampling","output","advanced","face"]})` (no mode switch: F4 places its own in `#/md` and `#/packs`, there only `multi`/`replace`; an imported md with `@mode swap` in the header preselects `replace`) | F2 | F4 |
| `gen/timeline.js` `mountTimeline(el, {ws, card:"video:1"})` | F2 | F4 |
| `gen/stage.js` `mountStage(el, {ws, jobId})` | F2 | F4 |
| `gen/player.js` `mountPlayer(el, {items:[{file:FileRef, kind:"video\|image", caption:"", offset:0}], main:index, view:"side\|slider\|single", onView}) -> {play, pause, seek, setItems, unmount}`: one to three items; time of an item = `main.currentTime + offset`; the slider needs exactly two; items other than `main` are muted. `fl` shows first picture, result, last picture; 原視頻 · 選區 (T39) is the whole video 1 with `offset` = selection start | F2 | F5 |
| `gen/submit.js` `submit(ws, {draft, confirm, title, item}) -> Promise<{id}\|null>` runs the confirm dialogs and their actions; `issueChip(el, {ws})`; `registerAction(id, fn(ws, issue, action))` for ids of 8.2 owned by others, called when their module loads | F2 | F3, F4, F5 |
| `gen/submit.js` `preview(ws)` 送出前預覽 dialog | F2 | F4 |
| `prompt/panel.js` `mountPrompt(el, {ws})` complete prompt area incl. negative, templates, windows, AI | F3 | F2 |
| `prompt/editor.js` `mountEditor(el, {value, onInput, cards:() => Map, readonly, rows}) -> {set, get, insert, focus, unmount}` | F3 | F4 |
| `prompt/looks.js` `openLooks(ws, n)`, `writeLooks(ws)` | F3 | F2 |
| `prompt/job.js` `mountPromptJob(el, {id})` progress, units, findings, rewrite; `startPromptJob(kind, ws, {card}) -> Promise<id>` | F3 | F4, F5 |
| `records/picker.js` `pick({kinds, multi, from:["assets","output","history"]}) -> Promise<[{file, name, info}]>`; returns only `asset` or `output` refs with `info` from `/api/info`; turns `store` and `cache` files into assets first | F5 | F2, F4 |
| `records/batch.js` `mountBatch(el, {ws})` 生成清單; `addToBatch(ws)` | F5 | F2 |
| `records/compare.js` `openCompare(idA, idB)`, `records/notify.js` `initNotify()` | F5 | F2, F1 |
| `films/blocks.js` `mountBlocks(el, {ws:"md"})` | F4 | F5 (read-only in history: `{plan, states}`) |

F2 places in the generate view, one column from top to bottom: submit bar (生成, 一鍵全自動, 加入清單, 預覽設定, state, issue chip; sticky at the top, on a phone at the bottom), media cards, timeline, prompt panels ① and ②, 影片設定, folded 模型與 LoRA, folded 進階設定 with tabs (`gen/settings.js` `mountSettings`), stage (hidden while there is nothing to show), batch list. The film pages use the same `mountSettings`.

### 9.3 CSS

`app.css` (F1) carries the tokens of the reference (`--bg --panel --fg --mut --faint --line --line2 --acc --ok --warn --code --btn --btnfg --side --hover --scroll --shadow`) plus **`--err`** (light `#b3261e`, dark `#ff8a80`); failed things use `--err`, selected things `--acc`. Theme = `data-theme="light|dark"` on `<html>`, absent = system. No rules on bare `button`, `label`, `input`, `textarea` except `font:inherit`.

Shared classes (F1): `.app .side .nav .nav.sub .main .view .vh .vs .panel .ph .grid .row .btn .btn.ghost .btn.mini .btn.danger .fld .flabel .inp .area .switch .seg .fchip .chip .badge` with `.b-ok .b-warn .b-err .b-run .b-mut`, `.hint .status .tabs .tab .bar` (progress, child `<i>`), `.slotgrid .slot .sno .sx .slab .plus` (slot markup as in ref-ui section 7), `.thumb .modal .sheet .toast .menu .popover .empty .on .busy .bad .sr-only`. A field = `<div class="fld" data-field="…"><span class="flabel">…</span><input class="inp"></div>`.
Own prefixes: F2 `g-`, F3 `pr-`, F4 `fm-`, F5 `rc-`. Breakpoints: 860 px (phone shell), 520 px. No horizontal page scroll at 375 px; touch targets at least 40 px; `:focus-visible`; respect `prefers-reduced-motion`.

i18n: each `static/js/i18n/<name>.js` has `export default { "gen.submit": "生成", … }`; key prefixes `shell.` `gen.` `prompt.` `films.` `records.`; issue texts may be overridden with `issue.<code>` in `gen.js`.

---

## 10. Feature map

All must rows and all should rows except F188-F190 are in v1.00.00, plus **F214 RefMod 製作** (B4, F2; decision 13, replaces that part of F212). First owner leads.

| Rows | Owners | | Rows | Owners |
|---|---|---|---|---|
| F001-F006 | F1 | | F102-F106 | F4, B6 |
| F007 | F1, F2 | | F107, F108 | B2, F4, B6 |
| F008 | F2 | | F109, F111 | B3, B2, F5 |
| F009-F015 | F1, B2 | | F110, F112 | B6, B2, F4 |
| F016, F017 | B2, F1, B1 | | F113 | B3, B4, F4, F5 |
| F018, F019 | B2, F2, B3 | | F114 | B6, B2, F4 |
| F020 | B2, F2 | | F115 | F4, B6 |
| F021 | F2, F4, B1, B2 | | F116 | B2 (import), F5 (button, with F162) |
| F022-F026 | B2, F2 | | F117-F119 | B6, F4 |
| F027, F028 | F2 | | F120 | B3, B2, B6, F4 |
| F029, F031 | B4, F2 | | F121 | B3, B4, F4 |
| F030 | B2, B4 | | F122-F125 | B5, F3 |
| F032-F034, F037-F040 | F2 | | F126 | B5, B1, F1 |
| F035 | F5, F2, B4 | | F127-F131, F133, F134, F136 | B5, F3 |
| F036, F043-F046 | B4, F2 | | F132 | B6, F4 |
| F041, F042 | B2, F2 | | F135 | F3 (B5 for en) |
| F047 | B6, F2, B3 | | F137 | B3, B5 |
| F048-F056, F059-F066 | F2, B2 | | F138, F139 | B2, F2 |
| F057, F058 | B3, B2, F2 | | F140-F143 | B3, B2, F5 (F143 with 正在取消) |
| F067 | B3, F2 | | F144-F147 | B3, F2, F5 |
| F068-F079 | F2, B2 | | F148 | F5 |
| F080 | B3, F2 | | F149 | B3, F5 |
| F081-F084, F086 | F3 | | F150 | B2, B3, F5 (等待連線) |
| F085 | B2, F3 | | F151-F154, F156 | F2, B4 |
| F087 | F3, B1 | | F155 | B4, F2 |
| F088, F091 | F3 | | F157 | F5, F2 |
| F089, F090, F092 | B2, F3 | | F158-F161 | B3, F5, B4 |
| F093 | F2, B2 | | F162 | B2, F5 |
| F094-F096, F101 | B2, F2, F3 | | F163 | B3, F5 |
| F097 | F3 | | F164-F166 | B4, F5 |
| F098 | F2, B2 | | F167 | B4, F1 |
| F099, F100 | B5, F3 | | F168-F175 | B2, F1 |
| F176, F181-F183, F185, F186 | B1 (F1 for the page) | | F179 | B2, F1 |
| F177, F178 | B1, F1 | | F184 | B1, B4 |
| F180 | B1, F2 | | F187, F191 | B1, F1 |

Corrections, reference: R1.1 done, R1.2 B1/F1, R2.1 B1/F5, R2.2 B1/B5, R2.3 B2/F1, R2.4 B2/F1 (recipe per draft and item), R2.5 B5/F2, R2.6 F2/B5, R2.8 B5/F3, R2.9 F5, R2.10 B3/F5 (group = same checkpoint-independent source: hash of `ws` + main card), R2.11 B5/B2, R2.12 B2/F1, R2.14 B4/F2, R2.15 B4/F5, R2.16 B1, R6 all.
Corrections, tela (they override the rows): T1-T5, T10-T13, T20, T22, T23, T25-T27, T31-T34, T43-T46 B2; T2, T3 F3; T6, T7, T9, T35-T37, T42 B3; T8, T21, T24 B6 (warnings in B2); T28 F4; T29, T30 B2; T38, T39, T41, T44 F2; T40 F4/B6; T14 is already applied here. The tests of "Corrections: tela" D are B7's.

Skipped rows F192-F213 stay skipped, except RefMod making (F214) and that F213's 自動更新 is only the release check F191. Also skipped: 運鏡分佈 statistics, drawing-ocr, style-skill tick boxes, the cutout brush.

**[differs]** in one place each: probe, strip, scrub and cuts (F036, F043, F044, F046) use our ffmpeg instead of the plugin routes, so they work with ComfyUI offline and before an upload. `/upload/image` is only the fallback when `input_root` is unknown.

### Test contract (B7)

`python -m unittest discover -s tests -t .` runs in under 60 s without ComfyUI, LLM, network or GPU; ffmpeg tests are skipped when it is missing. `tests/fake_comfy.py`: `FakeComfy(step_s=0.01).start() -> url`, `.stop()`, attributes `graphs` (all posted bodies), `queue`, `history`; `script(…)` for the next runs: ok, cached, `node_errors`, error at block n, slow loading, drop the socket, lose the answer of `/prompt`, broken film join. It serves all routes of C8, `/api/jobs?workflow_id=`, a real websocket and the md chain of C9 including the state file with its 48 h pruning, successors that copy `create_time`, and the pack loader with its state per pack and the plugin's own `_film` after the last shot. `tests/fake_llm.py`: `FakeLLM(answers).start()`, records requests, supports stream, 400 for `response_format`, context overflow, slow tokens. Tests build the app with `create_app(overrides, config_path=tmp, data_dir=tmp, tuning={small values})` and `serve("127.0.0.1", 0)`. Must cover: C1 vectors, every C5 graph, every code of 8.2, T-tests D1-D7, chains, hand-picked packs after an aborted job on the same pack, resume with and without the state file, successors that finished while our server was down, `source` sound with hold and crossfade, cancel in every state (also `joining`), restart in every state without a double render, a batch that crashes between submit and save, `public()` on every route it is used for, `local_actions` with a forged Host, a real junction that survives cleanup, trash and `tmp`, 507, HTML and SVG in `output` refused, conflicts, security rules of 5.1, md round trip, validators, skill selectors, no private data in answers, static page has no `alert(` / `confirm(` / `prompt(`, every `t("key")` exists, every file in 9 imports only existing exports.

---

## 11. Later versions

| Planned | Why later |
|---|---|
| Writing profiles `dh`, `mv`, `transfer.remake`; Remake "edit" models | need their own tests, or sigmas the plugin does not send; the registry lists the profiles with status `later` |
| Series (連載) in story films, chapters of very long stories | after the single film is proven |
| F188 自動檢查重抽 with its settings (R2.7) | needs measured thresholds |
| F189 chained films: Continue (I2V, REF2V) and Movie (R3) | separate project runner; until then md `@continue` and 尾幀接續 |
| F190 成片修臉 | untested way through inpaint |
| 去背 through ComfyUI core nodes (R4) | second render pipeline |
| Ratios 2:3, 3:2, 4:5, 5:4, 1:2, 2:1 (R2.13) | 自訂寬高 covers them |
| Simplified Chinese and English UI | texts already go through `t` |
| Docker, ComfyUI on another PC (R2.17, R2.18) | plugin routes and file roots are local |

The README lists these as planned.

---

## 12. Integration order

1. B1 base layer; until it is there, others test their pure functions and run against small local fakes with the signatures of section 7. 2. B2, B3, B4 against `tests/fake_comfy.py`. 3. B5, then B6. 4. Frontend against the running partial server; a missing route answers 404 `no_route` and the page must show that as an ordinary error. 5. B7 runs everything, then the live test matrix of the project owner runs, one short job at a time with an idle ComfyUI queue. Test media are never committed.

A builder is finished when his files exist, `python -c "from h3tela.app import create_app; create_app(data_dir=<tmp>)"` works, his routes answer the shapes above, and nothing in his files names a private host, person or path.
