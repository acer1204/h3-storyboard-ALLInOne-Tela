# Tests

Python 3.11 and `ffmpeg`/`ffprobe` in PATH are enough. No packages, no ComfyUI, no language model, no GPU.
`test_page` also uses Chrome, Chromium or Edge (headless, no network) and is skipped without one.

```
python -m unittest discover -s tests -t .   # everything, in several processes (under a minute)
python -m tests                             # the same
python -m tests test_jobs test_md           # some suites, in several processes
python -m unittest tests.test_md -v         # one suite in this process
```

`TELA_TEST_SERIAL=1` runs everything in one process (about three minutes).

Nothing leaves the PC: all servers are fakes on `127.0.0.1` with a free port, all data lies in temporary folders that
are deleted at the end. A real ComfyUI may run at the same time.

## Fakes

| File | Stands for |
|---|---|
| `fake_comfy.py` | ComfyUI with the FeiHou Easy H3 plugin: queue, history, websocket, catalog, md and pack chains, state files, previews, engine routes. Writes real small mp4 files |
| `fake_llm.py` | an OpenAI-compatible server with streaming, JSON schema, small contexts and errors |
| `media.py` | pictures, clips and sounds made by ffmpeg. `steps` sound has another tone each second, so a joined film tells where its sound was cut |
| `parallel.py` | hands the tests to worker processes; every suite needs `from .parallel import load_tests` |
| `base.py` | `AppCase`: a whole app in a temporary folder with short waits, an HTTP client, draft builders, `crash()` (what a killed process leaves behind) |

`FakeComfy.script(...)` decides what the next runs do:

```python
self.fake.script({"do": "error", "block": 2})     # block 2 fails, all others work
self.fake.script("hang")                          # runs until self.fake.release()
self.fake.script("lose")                          # takes the prompt, the answer gets lost
```

At the POST: `node_errors refuse lose vanish`. While running: `ok error hang slow_load drop_ws broken_film no_successor
no_preview unsaved_gone`. Also `offline() online() restart() add_foreign() forget_state() drop_sockets()`.

The fake also watches us: a forbidden route, a missing plugin header, a browser header sent on, a prompt id used twice
or an interrupt without id ends in `fake.violations`, and every test that uses it fails then.

## Suites

| Suite | Content |
|---|---|
| `test_numbers` `test_forms` `test_md` `test_graph` `test_preflight` | pure rules: windows, sizes, drafts, md grammar, every graph, every check |
| `test_jobs` `test_chain` `test_cancel_restart` | a job from the click to the history, films, packs, sound, resume, cancel and restart in every state |
| `test_media` | uploads, ranges, thumbs, cuts, joins, trash, cleanup with real junctions, full disk |
| `test_prompt` `test_prompt_review` `test_real_answers` `test_items` `test_films` | skills, validator, prompt jobs, answers as real models write them, the batch list, story and replacement films |
| `test_experience` | 模型經驗: ratings, condensing, what the prompt writer gets |
| `test_page` `test_prompt_page` `test_films_page` `test_records_page` | the page in a real browser: what is typed is what is sent, layout, touch sizes; an old prompt or old inputs are never rendered unasked |
| `test_security` `test_core_api` `test_engine_api` `test_base_layer` | who may call what, private data, config, settings, drafts, events |
| `test_static` `test_complete` | the page's texts, imports and exports; that no file, module or route of the contract is missing |
| `test_integration` | paths across several services: RefMod with a stand-in engine, assets with their history, cancel, restart and resume, limits |
| `test_fakes` | the promises of the fakes themselves |

A test is skipped while a module it needs does not exist; `test_complete` fails for the gap.

Write tests from `docs/ARCHITECTURE.md`, not from the code. The fakes end connections abruptly on purpose
(`media.hang_up`): thousands of normally closed connections would use up the local ports of Windows for two minutes.
