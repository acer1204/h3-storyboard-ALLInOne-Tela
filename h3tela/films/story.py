"""Story film: text -> script -> shot list -> one prompt per shot -> storyboard md (PROMPTING.md 8.3).

Everything that can be counted is counted here: used paragraphs, dialogue, seconds, cards, joins and speaker
numbers. The model only decides about content. The user confirms the script and the shot list.
"""
from __future__ import annotations

import math
import re
from typing import Any

from .. import md, numbers
from ..errors import ApiError, Cancelled
from . import mdfilm
from .mdfilm import finding, float_of, int_of, rows_of, schema, text_of

MAX_TEXT = 200_000
MAX_SHOTS = 120
SHOT_S = (4.0, 10.0)
SHOT_IDEAL_S = 7.0
USER_SHOT_S = (1.0, 10.0)
GROUP = 8
CHAPTER = {"full": 15_000, "lean": 4_000}
PARAGRAPH = 1500
SPEECH_CPS = 4.0
MAX_JOINS = 4
JOIN, CUT = "接续", "硬切"
_JOIN_WORDS = {"接续", "接續", "续接", "连续", "無縫", "无缝", "continue"}

_QUOTES = re.compile(r"「([^「」]{1,500})」|『([^『』]{1,500})』|“([^“”]{1,500})”|\"([^\"\n]{1,500})\"")
_SCRIPT_LINE = re.compile(r"\s*([^\s：:，。！？,.!?「」“”()（）\[\]【】]{1,12})\s*(?:[（(][^（）()]{0,40}[）)])?\s*[：:](?!//)\s*(\S.*)")
_NEXT_SPEAKER = re.compile(r"(?:^|[\s。！？!?」』”\"])([^\s：:，。！？,.!?「」“”()（）\[\]【】]{1,12})\s*(?:[（(][^（）()]{0,40}[）)])?\s*[：:]\s*$")
_STAGE = re.compile(r"^(?:\s*[（(][^（）()]*[）)])+\s*|\s*(?:[（(][^（）()]*[）)]\s*)+$")      # （低聲）, （轉身離開）
_SPOKEN_BEFORE = re.compile(r"(?:[：:，,]|[說说道問问喊叫答吼罵骂講讲念唸嘆叹笑哭回喃])\s*$")
_SENTENCE = re.compile(r"[，。！？…,!?~～、—]")
_NO_SPEAKER = {"場景", "场景", "時間", "时间", "地點", "地点", "人物", "角色", "鏡頭", "镜头", "畫面", "画面", "音樂", "音乐", "音效", "字幕",
               "備註", "备注", "標題", "标题", "片名", "動作", "动作", "內容", "内容", "場", "场", "景", "日", "夜", "注", "提示", "風格",
               "风格", "配樂", "配乐", "聲音", "声音", "道具", "服裝", "服装", "環境", "环境", "簡介", "简介", "大綱", "大纲"}
_TOKEN = re.compile(r"\{\{\s*T(\d+)\s*\}\}")

SCRIPT_SCHEMA = schema(
    creative_approach=str, analysis=str,
    cast=[dict(id=str, name=str, card=int, voice=str)], places=[dict(id=str, name=str, card=int)],
    missing_cards=[dict(name=str, why=str)],
    scenes=[dict(id=str, episode=int, source=[int], place=str, summary=str, has_action=bool, action_style=str,
                 beats=[dict(who=str, do=str, line=str, locked=bool)])])
SHOT_SCHEMA = schema(shots=[dict(
    id=str, scene=str, title=str, seconds=float, cards=[int], join=(JOIN, CUT), join_reason=str, start_state=str,
    end_state=str, soundscape=str, music=str,
    sub=[dict(at=float, focus=str, camera=str, action=str, line=dict(who=str, text=str, tone=str, offscreen=bool))])])


# ------------------------------------------------------------------ the text of the user

def paragraphs(text: str) -> list[str]:
    """Numbered pieces of the story: its lines, very long ones divided at the end of a sentence."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        rest = line.strip()
        while len(rest) > PARAGRAPH:
            at = max(rest.rfind(mark, PARAGRAPH // 3, PARAGRAPH) for mark in "。！？!?；;")
            at = at + 1 if at > 0 else PARAGRAPH
            while at < len(rest) and rest[at] in "」』”\"）)":
                at += 1
            out.append(rest[:at].strip())
            rest = rest[at:].strip()
        if rest:
            out.append(rest)
    return out


def find_lines(pieces: list[str]) -> list[dict[str, Any]]:
    """Dialogue that the story spells out: `名字：台詞` and quoted speech. `{source, speaker, text}` in order."""
    out: list[dict[str, Any]] = []
    is_name = lambda name: name not in _NO_SPEAKER and not name[-1:].isdigit() and not _SPOKEN_BEFORE.search(name)  # noqa: E731
    for number, piece in enumerate(pieces, 1):
        script = _SCRIPT_LINE.fullmatch(piece)
        speaker = script.group(1) if script and is_name(script.group(1)) else ""
        if script and speaker:
            spoken = _STAGE.sub("", script.group(2)).strip()
            if not _QUOTES.match(spoken):
                if spoken:
                    out.append({"source": number, "speaker": speaker, "text": spoken})
                continue
        end = 0
        for match in _QUOTES.finditer(piece):
            text = next(group for group in match.groups() if group).strip()
            between, end = piece[end:match.start()], match.end()
            named = _NEXT_SPEAKER.search(between)
            if named and is_name(named.group(1)):
                speaker = named.group(1)
            elif between.strip():                                     # after a narration anybody may speak
                speaker = ""
            # a quoted name or term is no speech
            if text and (speaker or _SPOKEN_BEFORE.search(piece[:match.start()]) or _SENTENCE.search(text)):
                out.append({"source": number, "speaker": speaker, "text": text})
    return out


def _same(text: str) -> str:
    from ..prompts.hans import to_hans

    return re.sub(r"[\W_]+", "", to_hans(text)).casefold()


def _language(text: str) -> str:
    if re.search(r"[\u3040-\u30ff]", text):
        return "Japanese"
    if re.search(r"[\uac00-\ud7af]", text):
        return "Korean"
    return "Chinese" if re.search(r"[\u3400-\u9fff]", text) else "English"


def _say_seconds(text: str) -> float:
    wide = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text))
    return wide / SPEECH_CPS + len(re.findall(r"[A-Za-z0-9']+", text)) / 2.5


# ------------------------------------------------------------------ choices

def _check_form(app: Any, film: dict[str, Any]) -> None:
    if not film["text"].strip():
        raise ApiError(400, "bad_field", "還沒有輸入故事或劇本", {"field": "film_in.text"})
    if len(film["text"]) > MAX_TEXT:
        raise ApiError(400, "bad_field", f"故事太長，上限 {MAX_TEXT} 字，請分成幾部片", {"field": "film_in.text"})
    known = app.prompts.registry.choices()
    names = {"visual": "畫面形式", "narrative": "敘事方式", "genre": "故事題材", "release": "單片或連載", "style": "動作風格"}
    for key, name in names.items():
        value, ids = film[key], {row["id"] for row in known.get(key, [])}
        if key in film["auto"] or key == "style" and not value:
            continue
        if value not in ids:
            raise ApiError(400, "bad_field", f"請選擇「{name}」，或按「由 AI 代選」", {"field": f"film_in.{key}"})
        custom = film["custom"].get(key)
        if value == "custom" and custom is not None and not (custom["label"].strip() and custom["detail"].strip()):
            raise ApiError(400, "bad_field", f"自訂的「{name}」要寫名稱和說明", {"field": f"film_in.custom.{key}"})
    count = film["shots"] or round(film["seconds"] / SHOT_IDEAL_S)
    if count > MAX_SHOTS or film["seconds"] / SHOT_S[1] > MAX_SHOTS:
        raise ApiError(400, "bad_field", f"一部片最多 {MAX_SHOTS} 個分鏡（約 {MAX_SHOTS * SHOT_IDEAL_S / 60:.0f} 分鐘），請縮短或分成幾部",
                       {"field": "film_in.shots" if film["shots"] else "film_in.seconds"})


def _choices(ctx: Any, film: dict[str, Any], pieces: list[str]) -> dict[str, str]:
    """The ids of all choices; one small call for those left to the model."""
    from ..prompts.hans import to_hans

    known = ctx.app.prompts.registry.choices()
    chosen = {key: "" if key in film["auto"] else film[key] for key in ("visual", "narrative", "genre", "release")}
    chosen["release"] = chosen["release"] or "single"
    open_ = [key for key in ("visual", "narrative", "genre") if not chosen[key]]
    if not open_:
        return chosen
    ids = {key: tuple(row["id"] for row in known[key] if row["id"] != "custom") for key in open_}
    lists = "\n".join(f"{key}: " + "；".join(f"{row['id']}＝{to_hans(row['name'])}（{to_hans(row['hint'])}）"
                                              for row in known[key] if row["id"] != "custom") for key in open_)
    story = to_hans("\n".join(pieces)[:4000])

    def pick() -> dict[str, str]:
        answer = ctx.llm_json("A0", mdfilm.JSON_ADAPTER + "\n\n=== OUTPUT ===\n为这个故事选最合适的一项，只输出一个 JSON 对象，值只能是列出的 id。",
                              [f"可选项：\n{lists}\n\n故事：\n{story}"], schema(**ids), temperature=0.1, max_tokens=200)
        answer = answer if isinstance(answer, dict) else {}
        return {key: answer.get(key) if answer.get(key) in ids[key] else ids[key][0] for key in open_}

    return {**chosen, **ctx.step("choices", [ids, story], pick, "選擇風格")}


def _learned(ctx: Any) -> str:
    """模型經驗 for the script and the shot list. Not part of a step's key: an answer the user confirmed stays."""
    service = ctx.app.experience
    text = service.block(ctx.draft["ws"])[0] if service is not None else ""
    return "\n\n" + text if text else ""


def _choice_facts(app: Any, film: dict[str, Any], chosen: dict[str, str], keys: tuple[str, ...]) -> list[str]:
    from ..prompts.hans import to_hans

    names = {"visual": "画面形式", "narrative": "叙事方式", "genre": "故事题材", "release": "发行"}
    known = app.prompts.registry.choices()
    out = []
    for key in keys:
        custom = film["custom"].get(key) if chosen[key] == "custom" else None
        name = custom["label"] if custom else next((r["name"] for r in known.get(key, []) if r["id"] == chosen[key]), chosen[key])
        out.append(to_hans(f"{names[key]}: {text_of(name, 80)}" + (f"（{text_of(custom['detail'], 2000)}）" if custom else "")))
    return out


# ------------------------------------------------------------------ call A: script

A_OUTPUT = """字段：
creative_approach：2-4 句具体执行决策。analysis：人物目标、冲突、转折，3 句以内。
cast：出场人物，id 用 C1、C2…；card 是代表他的图卡编号，没有写 0；voice 写年龄、性别、音高、音色、语速，只写正面描述。画外旁白也算一个人物。
places：地点，id 用 P1、P2…；card 是场景图卡编号，没有写 0。
missing_cards：故事需要但没有图卡的重要人物或地点。
scenes：场次，按故事顺序，id 用 SC1、SC2…；episode 写 1；source 是这一场用到的段落编号；place 是地点 id。
has_action：这一场是否以打斗、追逐、竞技等动作为主；是的话 action_style 从「动作风格」列表选 id，否则空字符串。
beats：这一场的动作和台词，按发生顺序。who 是人物 id，没有人物写空字符串；do 是可拍出来的动作；line 是他说的话，没有就空字符串；locked 表示是锁定台词。
每一个段落编号都要在 scenes 里用到，场次的先后和段落一致。
{lines}"""

_LINE_RULES = {
    "locked": "锁定台词只写它的代号，例如 {{T3}}，每个代号正好用一次、按顺序；不写任何其他台词。",
    "free": "有代号的台词只写代号，例如 {{T3}}，每个代号正好用一次、按顺序；可以按剧情补写其他简短自然的台词。",
    "none": "这部片没有台词，所有 line 都是空字符串。",
}


def clean_script(raw: Any, given: list[dict[str, Any]], count: int, cards: set[int], dialogue: str
                 ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A script with known fields, `{{Tn}}` replaced by the dialogue of the user, and what is wrong with it."""
    raw = raw if isinstance(raw, dict) else {}
    found: list[dict[str, Any]] = []
    out: dict[str, Any] = {"creative_approach": text_of(raw.get("creative_approach")), "analysis": text_of(raw.get("analysis"))}
    for key, letter in (("cast", "C"), ("places", "P")):
        rows, seen = [], set()
        for row in rows_of(raw.get(key), 60):
            name, ident = text_of(row.get("name"), 60), text_of(row.get("id"), 20)
            if not name and not ident:
                continue
            if not ident or ident in seen:
                ident = next(f"{letter}{n}" for n in range(1, 200) if f"{letter}{n}" not in seen)
            seen.add(ident)
            card = int_of(row.get("card"))
            rows.append({"id": ident, "name": name or ident, "card": card if card in cards else 0})
            if key == "cast":
                rows[-1]["voice"] = text_of(row.get("voice"), 300)
        out[key] = rows
    out["missing_cards"] = [{"name": text_of(row.get("name"), 60), "why": text_of(row.get("why"), 200)}
                            for row in rows_of(raw.get("missing_cards"), 30) if text_of(row.get("name"), 60)]
    people = {row["id"]: row["id"] for row in out["cast"]} | {row["name"]: row["id"] for row in out["cast"]}
    places = {row["id"]: row["id"] for row in out["places"]} | {row["name"]: row["id"] for row in out["places"]}
    by_text = {_same(line["text"]): n for n, line in reversed(list(enumerate(given, 1)))}
    used: list[int] = []
    last = 0
    out["scenes"] = []
    for number, row in enumerate(rows_of(raw.get("scenes"), 200), 1):
        source = [n for n in (int_of(x) for x in row.get("source") or [] if not isinstance(x, (dict, list)))
                  if 1 <= n <= count] if isinstance(row.get("source"), list) else []
        if source and min(source) < last:
            found.append(finding("A2", f"第 {number} 場的段落順序和故事不同"))
        last = max([last, *source[:1]])
        scene = {"id": f"SC{number}", "episode": max(1, int_of(row.get("episode"), 1)), "source": source,
                 "place": places.get(text_of(row.get("place"), 60), ""), "summary": text_of(row.get("summary"), 600),
                 "has_action": row.get("has_action") is True, "action_style": text_of(row.get("action_style"), 40), "beats": []}
        for beat in rows_of(row.get("beats"), 60):
            line = text_of(beat.get("line"), 1000)
            locked = False
            token = _TOKEN.search(line)
            known = int(token.group(1)) if token else by_text.get(_same(line), 0) if line else 0
            if 1 <= known <= len(given):
                line, locked = given[known - 1]["text"], True
                used.append(known)
            elif token or dialogue != "free":
                line = ""
            who = people.get(text_of(beat.get("who"), 60), "")
            if locked:
                who = people.get(given[known - 1]["speaker"], who)
            if line and not who:                                      # every line needs a voice
                found.append(finding("A4", f"第 {number} 場的台詞「{line[:30]}」沒有寫由誰說，先當成旁白"))
                who = people.get("旁白", "")
                if not who:
                    who = next(f"C{n}" for n in range(1, 300) if f"C{n}" not in people)
                    out["cast"].append({"id": who, "name": "旁白", "card": 0, "voice": ""})
                    people[who] = people["旁白"] = who
            clean = {"who": who, "do": text_of(beat.get("do"), 1000), "line": line,
                     "locked": locked or not given and beat.get("locked") is True}
            if clean["do"] or clean["line"]:
                scene["beats"].append(clean)
        if scene["beats"] or scene["summary"]:
            out["scenes"].append(scene)
    if not out["scenes"]:
        found.append(finding("A0", "劇本裡沒有任何場次"))
        return out, found
    missing = sorted(set(range(1, count + 1)) - {n for scene in out["scenes"] for n in scene["source"]})
    if missing:
        found.append(finding("A1", f"沒有用到故事的第 {_names(missing)} 段"))
    left = [n for n in range(1, len(given) + 1) if n not in used]
    if left:
        found.append(finding("A3", "漏掉了台詞：" + "；".join(f"{{{{T{n}}}}}「{given[n - 1]['text'][:30]}」" for n in left[:10])))
    if any(used.count(n) > 1 for n in used):
        twice = sorted({n for n in used if used.count(n) > 1})
        found.append(finding("A3", "台詞重複了：" + "；".join(f"{{{{T{n}}}}}「{given[n - 1]['text'][:30]}」" for n in twice[:10])))
    elif used != sorted(used):
        found.append(finding("A3", "台詞的順序和故事不同"))
    return out, found


def _names(items: list[int]) -> str:
    return "、".join(map(str, items[:12])) + ("…" if len(items) > 12 else "")


def _chapters(pieces: list[str], limit: int) -> list[tuple[int, int]]:
    """Runs of paragraphs [a, b) that fit into one call."""
    out, start, size = [], 0, 0
    for i, piece in enumerate(pieces):
        if size and size + len(piece) > limit:
            out.append((start, i))
            start, size = i, 0
        size += len(piece) + 6
    return out + [(start, len(pieces))]


def _join_scripts(whole: dict[str, Any], part: dict[str, Any], shift: int) -> dict[str, Any]:
    """Adds the script of a chapter; people and places with a known name keep their id."""
    maps: dict[str, dict[str, str]] = {}
    for key, letter in (("cast", "C"), ("places", "P")):
        names = {row["name"]: row for row in whole[key]}
        maps[key] = {}
        for row in part[key]:
            if row["name"] not in names:
                new = {**row, "id": f"{letter}{len(whole[key]) + 1}"}
                whole[key].append(new)
                names[row["name"]] = new
            maps[key][row["id"]] = names[row["name"]]["id"]
    whole["missing_cards"] += [m for m in part["missing_cards"] if m["name"] not in {x["name"] for x in whole["missing_cards"]}]
    for scene in part["scenes"]:
        whole["scenes"].append({**scene, "id": f"SC{len(whole['scenes']) + 1}", "source": [n + shift for n in scene["source"]],
                                "place": maps["places"].get(scene["place"], ""),
                                "beats": [{**beat, "who": maps["cast"].get(beat["who"], "")} for beat in scene["beats"]]})
    return whole


def _write_script(ctx: Any, film: dict[str, Any], chosen: dict[str, str], pieces: list[str], pictures: mdfilm.Pictures
                  ) -> dict[str, Any]:
    """Call A for every chapter. `{script, issues}`"""
    from ..prompts.hans import to_hans

    given = find_lines(pieces) if film["dialogue"] != "none" else []
    if film["dialogue"] == "locked" and not given:
        ctx.warn("故事裡沒有找到台詞，這部片不會有對白。要讓 AI 寫台詞，請把台詞改成「可改寫」")
    style = "" if "style" in film["auto"] else film["style"]
    action = bool(style) or chosen["narrative"] == "action"
    styles = ctx.app.prompts.registry.choices().get("style", [])
    if not style and "style" not in film["auto"]:
        styles = []
    message = mdfilm.system(ctx, "A", A_OUTPUT.replace("{lines}", _LINE_RULES[film["dialogue"]]), values={
        "dr.visual": chosen["visual"], "dr.narr": chosen["narrative"], "dr.genre": chosen["genre"],
        "dr.release": chosen["release"], "dr.style": style}, flags=("action",) if action else ())
    limit = CHAPTER.get(mdfilm.tier(ctx), CHAPTER["full"])
    chapters = _chapters(pieces, limit)
    cards = set(pictures.cards)
    whole: dict[str, Any] | None = None
    issues: list[dict[str, Any]] = []
    total = sum(map(len, pieces)) or 1
    for number, (a, b) in enumerate(chapters, 1):
        mine = [line for line in given if a < line["source"] <= b]
        share = film["seconds"] * sum(map(len, pieces[a:b])) / total
        facts = ["FACTS", *_choice_facts(ctx.app, film, chosen, ("visual", "narrative", "genre", "release")),
                 f"片长: {film['seconds']:g} 秒" + (f"，这一部分约 {share:.0f} 秒" if len(chapters) > 1 else "")
                 + f"；一个镜头 {SHOT_S[0]:g}-{SHOT_S[1]:g} 秒，内容要和片长相称",
                 "动作风格: " + ("；".join(f"{row['id']}＝{to_hans(row['name'])}" for row in styles if not style or row["id"] == style)
                                 if styles else "没有动作戏，has_action 都写 false")]
        facts += [f"图卡 {n}: {pictures.role(n)}" for n in pictures.cards] or ["图卡: 没有，card 都写 0"]
        if whole:
            facts += ["前面章节的人物（沿用 id）: " + "；".join(f"{c['id']} {c['name']}" for c in whole["cast"]),
                      "前面章节的地点（沿用 id）: " + "；".join(f"{p['id']} {p['name']}" for p in whole["places"]),
                      f"上一场: {whole['scenes'][-1]['summary'] if whole['scenes'] else ''}"]
        if ctx.draft["ai"]["wish"].strip():
            facts.append(f"用户要求: {ctx.draft['ai']['wish'].strip()}")
        if mine:
            facts.append("台词代号:\n" + "\n".join(f"{{{{T{n}}}}} 段落 {line['source'] - a}{' ' + line['speaker'] if line['speaker'] else ''}"
                                                   f"：{line['text']}" for n, line in enumerate(mine, 1)))
        text = to_hans("\n".join(facts) + "\n\n故事（方括号里是段落编号）:\n"
                       + "\n".join(f"[{n}] {p}" for n, p in enumerate(pieces[a:b], 1)))
        ctx.progress("撰寫劇本", number - 1, len(chapters))
        # every chapter is a step of its own, so that a restart does not begin again with the first
        script, found = ctx.step(f"script:{number}", [message, text], lambda: mdfilm.best_of(
            lambda note: ctx.llm_json("A", message + _learned(ctx), [text] + ([note] if note else []), SCRIPT_SCHEMA, temperature=0.6, max_tokens=4000),
            lambda raw: clean_script(raw, mine, b - a, cards, film["dialogue"])), "撰寫劇本")
        mark = f"第 {number} 部分（段落從故事第 {a + 1} 段起算）：" if len(chapters) > 1 else ""
        issues += [{**f, "text": mark + f["text"]} for f in found]
        if whole is None:
            whole = {**script, "scenes": [], "cast": [], "places": [], "missing_cards": []}
        whole = _join_scripts(whole, script, a)
    assert whole is not None
    if not whole["scenes"]:
        raise ApiError(502, "llm_error", "AI 沒有寫出可以用的劇本，請再試一次或換一個模型")
    return {"script": whole, "issues": issues}


def _script_problems(answer: Any) -> list[dict[str, Any]]:
    """Why the page's script cannot be used."""
    raw = answer.get("script") if isinstance(answer, dict) else None
    if not isinstance(raw, dict):
        return [finding("A0", "劇本的資料不完整")]
    script = user_script(raw, set(range(1, 10)))
    if not script["scenes"]:
        return [finding("A0", "劇本裡至少要有一個場次")]
    out = []
    people = {row["id"] for row in rows_of(raw.get("cast"))}
    for number, scene in enumerate(rows_of(raw.get("scenes")), 1):
        for beat in rows_of(scene.get("beats")):
            who = text_of(beat.get("who"), 60)
            if text_of(beat.get("line")) and who not in people:
                out.append(finding("A4", f"第 {number} 場的台詞「{text_of(beat.get('line'), 30)}」沒有選擇由誰說"))
    return out


def user_script(raw: dict[str, Any], cards: set[int]) -> dict[str, Any]:
    """The confirmed script: dialogue is kept as the user left it."""
    return clean_script(raw, [], 100_000, cards, "free")[0]


# ------------------------------------------------------------------ call B: shots

B_OUTPUT = """字段 shots 是这一部分的分镜，按顺序，共 {count} 个左右：
id 写 S001、S002…；scene 是场次 id；title 不超过 12 字；seconds 在 {low:g}-{high:g} 之间，这一部分合计 {seconds:.0f} 秒。
cards：这一镜出现的图卡编号{cards}。
join：画面直接从上一镜最后一帧继续演才写 接续，而且要在同一地点；换机位、景别或地点写 硬切。第一镜写 硬切，连续接续不超过 {joins} 次。join_reason 一句话。
start_state / end_state：这一镜开头和结尾的站位、姿势、朝向、持物。soundscape：现场声。music：配乐，没有写空字符串。
sub：镜头内的 1-3 个子镜头；at 是从这一镜开头算的秒数，第一个是 0；focus 是画面主体的人物 id；camera 写景别和运镜；action 写动作。
line：台词。text 只写代号，例如 {{{{T3}}}}，没有台词写空字符串；who 是说话人 id，除非 offscreen 为 true，否则必须和 focus 相同；tone 写这句的语气。
每个代号正好用一次，按顺序，不写其他台词。每秒大约说 {cps:g} 个字，时间要够说完。"""


def script_lines(script: dict[str, Any]) -> list[dict[str, Any]]:
    """Every spoken line of the script in order: `{scene, beat, who, text}`; its number is the position."""
    return [{"scene": s["id"], "beat": i, "who": beat["who"], "text": beat["line"]}
            for s in script["scenes"] for i, beat in enumerate(s["beats"]) if beat["line"]]


def plan_groups(script: dict[str, Any], seconds: float, wanted: int) -> list[dict[str, Any]]:
    """Parts of the script for one call each, with their seconds and number of shots."""
    lines = {(line["scene"], line["beat"]): n for n, line in enumerate(script_lines(script), 1)}
    units = []
    for scene in script["scenes"]:
        beats = [{**beat, "t": lines.get((scene["id"], i), 0)} for i, beat in enumerate(scene["beats"])]
        speech = sum(_say_seconds(beat["line"]) for beat in beats)
        units.append({"scene": scene, "beats": beats, "weight": max(2.0, 2.5 * len(beats), speech * 1.2)})
    count = max(len(units), wanted or round(seconds / SHOT_IDEAL_S), 1)
    whole = sum(unit["weight"] for unit in units)
    # largest remainder, at least one shot per scene
    shares = [unit["weight"] / whole * count for unit in units]
    shots = [max(1, int(share)) for share in shares]
    for i in sorted(range(len(units)), key=lambda k: shares[k] - shots[k], reverse=True):
        if sum(shots) >= count:
            break
        shots[i] += 1
    while sum(shots) < count:
        shots[max(range(len(units)), key=lambda k: shares[k] - shots[k])] += 1
    while sum(shots) > count and max(shots) > 1:
        shots[max((k for k in range(len(units)) if shots[k] > 1), key=lambda k: shots[k] - shares[k])] -= 1
    parts = []
    for unit, n in zip(units, shots):
        pieces = min(math.ceil(n / GROUP), max(1, len(unit["beats"])))
        for k in range(pieces):
            beats = unit["beats"][len(unit["beats"]) * k // pieces:len(unit["beats"]) * (k + 1) // pieces]
            some = n * (k + 1) // pieces - n * k // pieces
            parts.append({"scene": {**unit["scene"], "beats": beats}, "shots": some, "seconds": seconds * some / sum(shots)})
    groups: list[dict[str, Any]] = []
    for part in parts:
        if not groups or groups[-1]["shots"] + part["shots"] > GROUP:
            groups.append({"scenes": [], "shots": 0, "seconds": 0.0})
        groups[-1]["scenes"].append(part["scene"])
        groups[-1]["shots"] += part["shots"]
        groups[-1]["seconds"] += part["seconds"]
    return groups


def clean_shots(raw: Any, script: dict[str, Any], cards: set[int], tokens: dict[int, dict[str, Any]] | None,
                scenes: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Shots with known fields. `tokens` = the lines this answer must place; None = text is the user's own."""
    rows = rows_of(raw.get("shots") if isinstance(raw, dict) else None, MAX_SHOTS + 1)
    people = {row["id"]: row for row in script["cast"]}
    by_name = {row["name"]: row["id"] for row in script["cast"]}
    places = {row["id"]: row["card"] for row in script["places"]}
    scene_of = {scene["id"]: scene for scene in script["scenes"]}
    by_text = {_same(line["text"]): n for n, line in reversed(list((tokens or {}).items()))}
    who_is = lambda value: value if value in people else by_name.get(value, "")      # noqa: E731
    out, found, used = [], [], []
    scene = scenes[0] if scenes else ""
    for number, row in enumerate(rows, 1):
        given = text_of(row.get("scene"), 20)
        scene = given if given in scenes else scene
        shot: dict[str, Any] = {"id": f"S{number:03d}", "scene": scene, "title": text_of(row.get("title"), 60),
                                "seconds": round(float_of(row.get("seconds"), SHOT_IDEAL_S), 1)}
        chosen = {int_of(n) for n in row["cards"]} & cards if isinstance(row.get("cards"), list) else set()
        shot["join"] = JOIN if text_of(row.get("join"), 20) in _JOIN_WORDS else CUT
        shot["join_reason"] = text_of(row.get("join_reason"), 200)
        for key in ("start_state", "end_state", "soundscape", "music"):
            shot[key] = text_of(row.get(key), 600)
        shot["sub"] = []
        for sub in rows_of(row.get("sub"), 6):
            line = sub.get("line") if isinstance(sub.get("line"), dict) else {}
            text = text_of(line.get("text"), 1000)
            who, off = who_is(text_of(line.get("who"), 60)), line.get("offscreen") is True
            if tokens is not None and text:
                match = _TOKEN.search(text)
                known = int(match.group(1)) if match else by_text.get(_same(text), 0)
                if known in tokens:
                    text, who = tokens[known]["text"], tokens[known]["who"] or who
                    used.append(known)
                else:
                    text = ""
            clean = {"at": max(0.0, round(float_of(sub.get("at")), 1)), "focus": who_is(text_of(sub.get("focus"), 60)),
                     "camera": text_of(sub.get("camera"), 400), "action": text_of(sub.get("action"), 1200),
                     "line": {"who": who if text else "", "text": text, "tone": text_of(line.get("tone"), 200) if text else "",
                              "offscreen": off if text else False}}
            if text and not clean["focus"] and not off:
                clean["focus"] = who
            if clean["action"] or text or clean["camera"]:
                shot["sub"].append(clean)
            for ident in {clean["focus"], "" if off else clean["line"]["who"]} - {""} if tokens is not None else ():
                chosen |= {people[ident]["card"]} & cards
        if not chosen and cards:                                      # the node refuses a block without a picture
            chosen = {places.get(scene_of.get(scene, {}).get("place", ""), 0)} & cards
            chosen = chosen or {row["card"] for row in script["cast"]} & cards or {min(cards)}
            chosen = {min(chosen)}
        shot["cards"] = sorted(chosen)
        if not shot["sub"]:
            shot["sub"] = [{"at": 0.0, "focus": "", "camera": "", "action": shot["title"] or shot["start_state"],
                            "line": {"who": "", "text": "", "tone": "", "offscreen": False}}]
        shot["sub"].sort(key=lambda s: s["at"])
        shot["sub"][0]["at"] = 0.0
        out.append(shot)
    if tokens is not None:
        left = [n for n in tokens if n not in used]
        if left:
            found.append(finding("B3", "漏掉了台詞：" + "；".join(f"{{{{T{n}}}}}「{tokens[n]['text'][:30]}」" for n in left[:10])))
        twice = sorted({n for n in used if used.count(n) > 1})
        if twice:
            found.append(finding("B3", "台詞重複了：" + "；".join(f"{{{{T{n}}}}}「{tokens[n]['text'][:30]}」" for n in twice[:10])))
        elif used != sorted(used):
            found.append(finding("B3", "台詞的順序和劇本不同"))
    if not out:
        found.append(finding("B0", "沒有任何分鏡"))
    return out, found


def fit_seconds(shots: list[dict[str, Any]], target: float) -> None:
    """Brings the sum to the target; every shot stays inside 4-10 s and long enough for its dialogue."""
    low = [min(SHOT_S[1], max(SHOT_S[0], _shot_speech(shot) + 0.5)) for shot in shots]
    want = [max(0.1, shot["seconds"]) for shot in shots]
    a, b = 0.0, 100.0
    value = lambda f: [min(SHOT_S[1], max(lo, w * f)) for lo, w in zip(low, want)]       # noqa: E731
    if abs(sum(value(1.0)) - target) <= target * 0.05:
        a = b = 1.0
    for _ in range(60):
        middle = (a + b) / 2
        if sum(value(middle)) < target:
            a = middle
        else:
            b = middle
    for shot, seconds in zip(shots, value((a + b) / 2)):
        shot["seconds"] = round(seconds, 1)


def _shot_speech(shot: dict[str, Any]) -> float:
    return sum(_say_seconds(sub["line"]["text"]) for sub in shot["sub"])


def finish_shots(shots: list[dict[str, Any]], script: dict[str, Any], pictures: bool) -> list[dict[str, Any]]:
    """Numbers and joins over the whole film: 接续 only inside one place and at most four in a row."""
    place = {scene["id"]: scene["place"] or scene["id"] for scene in script["scenes"]}
    chain, before = 0, None
    for number, shot in enumerate(shots, 1):
        shot["id"] = f"S{number:03d}"
        ok = shot["join"] == JOIN and pictures and before is not None and chain < MAX_JOINS \
            and place.get(before["scene"]) == place.get(shot["scene"])
        if ok and before is not None:
            chain += 1
            shot["start_state"] = before["end_state"] or shot["start_state"]
        else:
            chain, shot["join"] = 0, CUT
        limit = shot["seconds"] - 0.5
        for i, sub in enumerate(shot["sub"]):                         # times rise and stay inside the shot
            floor = shot["sub"][i - 1]["at"] + 0.3 if i else 0.0
            sub["at"] = round(min(max(sub["at"], floor), max(limit, floor)), 1) if i else 0.0
        before = shot
    return shots


def shot_notes(shots: list[dict[str, Any]], target: float) -> list[dict[str, Any]]:
    """Hints for the confirmation table."""
    out = []
    total = sum(shot["seconds"] for shot in shots)
    if abs(total - target) > target * 0.05:
        out.append(finding("B1", f"分鏡合計 {total:.1f} 秒，和目標的 {target:g} 秒不同"))
    for number, shot in enumerate(shots, 1):
        speech = _shot_speech(shot)
        if speech > shot["seconds"]:
            out.append(finding("B2", f"第 {number} 鏡的台詞大約要 {speech:.1f} 秒，但鏡頭只有 {shot['seconds']:g} 秒，會說得太快"))
        if any(s["line"]["text"] and not s["line"]["offscreen"] and s["focus"] != s["line"]["who"] for s in shot["sub"]):
            out.append(finding("B4", f"第 {number} 鏡說話的人不是畫面主體，聲音可能會對錯人"))
    return out


def _write_shots(ctx: Any, film: dict[str, Any], chosen: dict[str, str], script: dict[str, Any], pictures: mdfilm.Pictures
                 ) -> dict[str, Any]:
    """Call B for every group of scenes. `{shots, issues}`"""
    from ..prompts.hans import to_hans

    cards = set(pictures.cards)
    lines = dict(enumerate(script_lines(script), 1))
    groups = plan_groups(script, film["seconds"], film["shots"])
    style = _film_style(film, script)
    message_flags = ("action",) if style else ()
    shots: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for number, group in enumerate(groups, 1):
        output = B_OUTPUT.format(count=group["shots"], low=SHOT_S[0], high=SHOT_S[1], seconds=group["seconds"], joins=MAX_JOINS,
                                 cps=SPEECH_CPS, cards="，至少一张" if cards else "，没有图卡，写空数组")
        message = mdfilm.system(ctx, "B", output, values={"dr.narr": chosen["narrative"], "dr.visual": chosen["visual"],
                                                          "dr.style": style}, flags=message_flags)
        mine = {beat["t"]: lines[beat["t"]] for scene in group["scenes"] for beat in scene["beats"] if beat["t"]}
        facts = ["FACTS", *_choice_facts(ctx.app, film, chosen, ("visual", "narrative", "genre")),
                 "人物: " + "；".join(f"{c['id']} {c['name']}" + (f"（图卡 {c['card']}）" if c["card"] else "") for c in script["cast"]),
                 "地点: " + "；".join(f"{p['id']} {p['name']}" + (f"（图卡 {p['card']}）" if p["card"] else "") for p in script["places"]),
                 *(f"图卡 {n}: {pictures.role(n)}" for n in pictures.cards),
                 f"创作方向: {script['creative_approach']}"]
        if shots:
            facts.append(f"上一镜: {shots[-1]['title']}，场次 {shots[-1]['scene']}，结尾：{shots[-1]['end_state']}")
        if ctx.draft["ai"]["wish"].strip():
            facts.append(f"用户要求: {ctx.draft['ai']['wish'].strip()}")
        for scene in group["scenes"]:
            facts.append(f"\n场次 {scene['id']}，地点 {scene['place'] or '未定'}：{scene['summary']}")
            facts += [f"- {beat['who'] or '画面'}：{beat['do']}" + (f" 台词 {{{{T{beat['t']}}}}}「{beat['line']}」" if beat["t"] else "")
                      for beat in scene["beats"]]
        text = to_hans("\n".join(facts))
        ctx.progress("安排分鏡", number - 1, len(groups))
        names = [scene["id"] for scene in group["scenes"]]
        some, found = ctx.step(f"shots:{number}", [message, text], lambda: mdfilm.best_of(
            lambda note: ctx.llm_json("B", message + _learned(ctx), [text] + ([note] if note else []), SHOT_SCHEMA, temperature=0.5, max_tokens=4000),
            lambda raw: clean_shots(raw, script, cards, mine, names)), "安排分鏡")
        if not some:
            raise ApiError(502, "llm_error", "AI 沒有排出可以用的分鏡，請再試一次或換一個模型")
        issues += [f for f in found if f["code"] != "B0"]
        shots += some
    fit_seconds(shots, film["seconds"])
    return {"shots": finish_shots(shots[:MAX_SHOTS], script, bool(cards)), "issues": issues}


def _film_style(film: dict[str, Any], script: dict[str, Any]) -> str:
    """Action style of the film: the chosen one, or the one call A gave to most scenes; "" = no action."""
    if "style" not in film["auto"]:
        return film["style"]
    known = [scene["action_style"] for scene in script["scenes"] if scene["has_action"] and scene["action_style"]]
    return max(set(known), key=lambda s: (known.count(s), s)) if known else ""


def _shot_problems(answer: Any, script: dict[str, Any], cards: set[int]) -> list[dict[str, Any]]:
    """Why the page's shot list cannot be used."""
    rows = rows_of(answer.get("shots") if isinstance(answer, dict) else None)
    if not rows:
        return [finding("B0", "至少要有一個分鏡")]
    if len(rows) > MAX_SHOTS:
        return [finding("B0", f"分鏡太多（{len(rows)}），上限 {MAX_SHOTS}")]
    people = {row["id"] for row in script["cast"]}
    place = {scene["id"]: scene["place"] or scene["id"] for scene in script["scenes"]}
    out, chain = [], 0
    for number, row in enumerate(rows, 1):
        seconds = float_of(row.get("seconds"), -1)
        if not USER_SHOT_S[0] <= seconds <= USER_SHOT_S[1]:
            out.append(finding("B1", f"第 {number} 鏡的長度要在 {USER_SHOT_S[0]:g}–{USER_SHOT_S[1]:g} 秒之間"))
        chosen = [int_of(n) for n in row["cards"]] if isinstance(row.get("cards"), list) else []
        gone = [n for n in chosen if n not in cards]
        if gone:
            out.append(finding("B5", f"第 {number} 鏡用了不存在的圖片 {_names(gone)}"))
        elif cards and not chosen:
            out.append(finding("B5", f"第 {number} 鏡至少要用一張圖片"))
        subs = rows_of(row.get("sub"))
        if not any(text_of(sub.get("action")) or text_of((sub.get("line") or {}).get("text") if isinstance(sub.get("line"), dict) else "")
                   for sub in subs):
            out.append(finding("B0", f"第 {number} 鏡沒有寫畫面內容"))
        for sub in subs:
            line = sub.get("line") if isinstance(sub.get("line"), dict) else {}
            if text_of(line.get("text")) and text_of(line.get("who"), 60) not in people:
                out.append(finding("B4", f"第 {number} 鏡的台詞沒有選擇由誰說"))
        joined = number > 1 and text_of(row.get("join"), 20) in _JOIN_WORDS
        chain = chain + 1 if joined else 0
        if joined and cards and place.get(text_of(row.get("scene"), 20)) != place.get(text_of(rows[number - 2].get("scene"), 20)):
            out.append(finding("B6", f"第 {number} 鏡換了地點，不能接續上一鏡，請改成硬切"))
        if chain == MAX_JOINS + 1:
            out.append(finding("B6", f"第 {number} 鏡是連續第 {chain} 次接續，超過 {MAX_JOINS} 次畫質無法保證，請把其中一鏡改成硬切"))
    return out


# ------------------------------------------------------------------ call C: prompts

def speakers(shots: list[dict[str, Any]]) -> dict[str, str]:
    """S1, S2 … by the first voice in the film; a character keeps the number in every shot."""
    out: dict[str, str] = {}
    for shot in shots:
        for sub in shot["sub"]:
            if sub["line"]["text"] and sub["line"]["who"] not in out:
                out[sub["line"]["who"]] = f"S{len(out) + 1}"
    return out


def shot_spec(ctx: Any, film: dict[str, Any], chosen: dict[str, str], script: dict[str, Any], shots: list[dict[str, Any]],
              number: int, pictures: mdfilm.Pictures, aspect: str, ids: dict[str, str]) -> Any:
    """Everything the writer needs for one shot; it never sees another one."""
    from ..prompts.engine import Spec
    from ..prompts.hans import to_hans
    from ..prompts.validate import line_text

    shot = shots[number - 1]
    scene = next((s for s in script["scenes"] if s["id"] == shot["scene"]), None)
    people = {row["id"]: row for row in script["cast"]}
    cards = pictures.mates(shot["cards"])
    ai = ctx.draft["ai"]
    seconds = numbers.block_frames(0, shot["seconds"]) / numbers.FPS
    card_of = {row["card"]: row["name"] for row in [*script["places"], *script["cast"]] if row["card"]}
    lines, plan = [], []
    for i, sub in enumerate(shot["sub"], 1):
        text = f"[Shot {i}]" + (f" 约 {sub['at']:.1f} 秒起" if i > 1 else "")
        focus = people.get(sub["focus"])
        text += (f"；画面主体：{focus['name']}" if focus else "") + (f"；镜头：{sub['camera']}" if sub["camera"] else "")
        text += f"；动作：{sub['action']}" if sub["action"] else ""
        said = sub["line"]
        if said["text"]:
            ident = f"L{len(lines) + 1}"
            sx = ids.get(said["who"], "S1")
            lines.append({"id": ident, "sx": sx, "lang": _language(said["text"]), "text": said["text"],
                          "name": people[said["who"]]["name"] if said["who"] in people else "旁白"})
            text += f"；台词 {{{{{ident}}}}}，由 {lines[-1]['name']} ({sx}) {'在画面外' if said['offscreen'] else ''}说" \
                    + (f"，语气：{said['tone']}" if said["tone"] else "")
        plan.append(text)
    voices = {sub["line"]["who"] for sub in shot["sub"] if sub["line"]["text"]}
    present = [people[i] for i in dict.fromkeys(s["focus"] for s in shot["sub"]) if i in people]
    facts = [f"任务: 故事分镜   画幅: {aspect or '自订'}   时长: {seconds:.2f} 秒（{numbers.block_frames(0, shot['seconds'])} 帧，24 fps）",
             f"本段: 第 {number} 个分镜，共 {len(shots)} 个；这一段单独生成，不提到其他分镜",
             *_choice_facts(ctx.app, film, chosen, ("visual", "narrative", "genre"))]
    if cards:
        facts.append("素材: " + "; ".join(f"<Picture {n}> = {pictures.role(n)}"
                                          + (f"（{card_of[n]}）" if n in card_of and card_of[n] not in pictures.role(n) else "")
                                          for n in cards))
    if present:
        facts.append("画面人物: " + "；".join(row["name"] + (f" = <Picture {row['card']}>" if row["card"] in cards else "") for row in present))
    if voices:
        facts.append("声音: " + "；".join(f"{people[i]['name']} ({ids[i]})：{people[i]['voice'] or '自然的声音'}" for i in sorted(voices, key=lambda x: ids[x])
                                          if i in people))
    if scene:
        place = next((p["name"] for p in script["places"] if p["id"] == scene["place"]), "")
        facts.append(f"场景: {place}{'；' if place else ''}{scene['summary']}")
    joined = shot["join"] == JOIN
    if shot["start_state"]:
        facts.append(("开头状态（画面从这个状态直接继续）: " if joined else "开头状态: ") + shot["start_state"])
    facts.append("镜头安排:\n" + "\n".join(plan))
    for key, name in (("end_state", "结尾状态"), ("soundscape", "现场声"), ("music", "配乐")):
        if shot[key]:
            facts.append(f"{name}: {shot[key]}")
        elif key == "music":
            facts.append("配乐: 没有")
    facts = [to_hans(fact) for fact in facts]
    for line in lines:                                                # a line in another language stays as it is
        facts.append(f"台词: {{{{{line['id']}}}}} = {to_hans(line['name'])} ({line['sx']})：「{line_text(line)}」"
                     f"（约 {_say_seconds(line['text']):.1f} 秒）")
    values = {"dr.visual": chosen["visual"]}
    extra: list[str] = []
    style = "" if scene is None or not scene["has_action"] else scene["action_style"]
    style = film["style"] if "style" not in film["auto"] else style
    if style and any(row["id"] == style for row in ctx.app.prompts.registry.choices().get("style", [])):
        values["dr.style"] = style
        extra = ["dr.act", "dr.ad.syntax", "dr.ad.comp", "dr.ad.fx"]
    tags = [f"<Picture {n}>" for n in cards]
    return Spec(unit=number, profile="film" if cards else "frames", seconds=seconds, facts=facts,
                images=lambda: pictures.images(cards),            # read only when the model is really asked
                tags=tags, must_tags=[f"<Picture {n}>" for n in shot["cards"]],
                lines=[{k: line[k] for k in ("id", "sx", "lang", "text")} for line in lines], shots=len(shot["sub"]),
                time_rule="cuts" if len(shot["sub"]) > 1 else "none", audio="generate", values=values, extra=extra,
                wish=ai["wish"], lang=ai["lang"])


def build_md(title: str, aspect: str, shots: list[dict[str, Any]], units: list[dict[str, Any]], pictures: mdfilm.Pictures,
             sound: bool) -> str:
    """md of all shots that are not left out."""
    blocks: list[dict[str, Any]] = []
    at, before = 0.0, 0
    for number, (shot, unit) in enumerate(zip(shots, units), 1):
        if unit.get("state") == "skip":
            continue
        end = round(at + shot["seconds"], 3)
        cards = pictures.mates(shot["cards"])
        blocks.append({**md.new_block(), "start": at, "end": end, "video": False, "face": "off",
                       "pictures": cards if cards else None, "sound": "generated" if sound else "",
                       "continue": shot["join"] == JOIN and before == number - 1 and bool(blocks),
                       "prompt": mdfilm.usable_prompt({**unit, "n": number})})
        at, before = end, number
    if not blocks:
        raise ApiError(422, "md_invalid", "所有分鏡都略過了，沒有東西可以產生")
    return mdfilm.assemble(title, aspect, blocks)


def run(ctx: Any) -> dict[str, Any]:
    """Pipeline `story_film`. May be started again at any time: finished steps give their stored result."""
    app, film = ctx.app, ctx.draft["film_in"]
    _check_form(app, film)
    pieces = paragraphs(film["text"])
    pictures = mdfilm.Pictures(ctx)
    pictures.read()
    form = ctx.draft["form"]
    form["mode"] = "multi" if pictures.cards else "t2v"
    if not pictures.cards:
        ctx.warn("沒有圖片：整部片用文生影片，每個分鏡都是硬切，人物長相可能不一致")
    chosen = _choices(ctx, film, pieces)

    # the cards are not part of the key: the answer may bring new ones and must not start the script again
    key = [film["text"], chosen, film["custom"], film["seconds"], film["shots"], film["dialogue"], film["style"], film["auto"],
           ctx.draft["ai"]["wish"]]
    first = ctx.step("script", key, lambda: _write_script(ctx, film, chosen, pieces, pictures), "撰寫劇本")
    answer = ctx.ask("script", first, _script_problems)
    script = user_script(answer["script"], set(pictures.cards))

    cards = set(pictures.cards)
    second = ctx.step("shots", [key, script, sorted(cards)], lambda: _write_shots(ctx, film, chosen, script, pictures), "安排分鏡")
    data = {"shots": second["shots"], "seconds": round(sum(s["seconds"] for s in second["shots"]), 1),
            "issues": second["issues"] + shot_notes(second["shots"], film["seconds"])}
    answer = ctx.ask("shots", data, lambda given: _shot_problems(given, script, cards))
    shots = clean_shots(answer, script, cards, None, [scene["id"] for scene in script["scenes"]])[0]
    shots = finish_shots(shots, script, bool(cards))

    aspect = mdfilm.ratio_of(ctx.draft, lambda: _picture_ratio(pictures, script))
    if form["ratio"] == "auto":
        form["ratio"] = aspect
    ctx.set_units([{"n": n, "title": shot["title"] or shot["id"], "seconds": shot["seconds"], "skip": False}
                   for n, shot in enumerate(shots, 1)])
    ids = speakers(shots)
    units = []
    for number in range(1, len(shots) + 1):
        if ctx.cancelled():
            raise Cancelled()
        units.append(ctx.write(shot_spec(ctx, film, chosen, script, shots, number, pictures, aspect, ids)))
    title = film["title"] or ctx.draft["title"] or pieces[0][:20]
    text = build_md(title, aspect, shots, units, pictures, form["audio"] != "none")
    return {"md_text": text, "name": f"{text_of(title, 100)}.md", "plan": mdfilm.plan(app, text, ask=False)}


def _picture_ratio(pictures: mdfilm.Pictures, script: dict[str, Any]) -> str:
    """Ratio for 自動: that of the first place picture, else 16:9."""
    for card in [row["card"] for row in script["places"]] + [n for n, c in pictures.cards.items() if c["role"] == "scene"]:
        info = pictures.cards[card]["info"] if card in pictures.cards else {}
        found = numbers.nearest_ratio(int(info.get("w") or 0), int(info.get("h") or 0))
        if found:
            return found
    return "16:9"
