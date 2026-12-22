"""Replacement film: video 1 -> shots -> who is where -> one prompt per shot -> storyboard md (PROMPTING.md 8.2).

Cuts, block lengths and appearances are measured or counted here. The model describes what it sees; the user
confirms the blocks and who becomes whom. All times below are seconds of the film, 0 = start of the trimmed range;
only the pictures for the model carry the time of the file, because they are printed that way.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Callable

from .. import md, numbers, video
from ..errors import ApiError, Cancelled
from . import mdfilm
from .mdfilm import finding, float_of, rows_of, schema, text_of

MIN_BLOCK_S = 1.0
REMAKE_SEGMENT = {"kind": "context", "window": 192, "overlap": 39}
MAX_SEGMENT_S = 45.0             # longest single take that is divided into windows only
MAX_BLOCKS = 120
SNAP_S = 0.25
ENTER_S = 1.0
SAME_S = 0.002
PROFILES = ("swap.short", "swap.long", "swap.dance", "swap.remake")
_DANCE = re.compile(r"舞蹈|跳舞|dance", re.IGNORECASE)
_SWAP_LORA = re.compile(r"character[ _-]*swap", re.IGNORECASE)
_TYPES = ("performer", "supporting", "crowd", "empty", "object")

VIEW_SCHEMA = schema(
    shots=[{"from": float, "to": float, "framing": str, "camera": str, "type": _TYPES, "action": str, "props": [str],
            "people": [dict(tmp=str, position=str, hair=str, top=str, bottom=str, shoes=str, accessories=[str],
                            face_traits=[str], visible_from=float, visible_to=float, speaking=("yes", "no", "unclear"),
                            voice=("male", "female", "unclear"))]}],
    missed_cuts=[float], false_cuts=[float], background=[dict(part=str, where=str)], light=str,
    overlay_text=[dict(what=str, where=str, colour=str)], last_frame_facing=str)
CENSUS_SCHEMA = schema(roles=[dict(id=str, look=str, members=[str], judgement=("main", "recurring", "once"),
                                   unsure_members=[str])], why=str)

VIEW_OUTPUT = """看图说明这一段影片。时间一律用格子下面印的秒数。字段：
shots：每个镜头一项，按时间顺序；from / to 秒数；framing 景别；camera 机位和运镜；action 一两句说明谁在做什么；props 手上或接触的道具。
type：performer 表演者，supporting 能看清个人的配角，crowd 看不清个人的群像，empty 空镜或风景，object 物体。
people：能辨认的每个人；tmp 用 p1、p2…，同一个人在这一段里用同一个 tmp；position 写在画面哪里、前景或后景；hair、top、bottom、shoes 写颜色和款式；visible_from / visible_to 是他出现和离开画面的秒数。
missed_cuts：没有红框、但前后其实换了镜头的秒数。false_cuts：有红框、但其实是同一个镜头的秒数。不确定就留空。
background：画面里固定的东西和位置。light：光线方向、冷暖、明暗。overlay_text：字幕、水印。
last_frame_facing：最后一张图里主要人物的朝向，例如 左前方三分之四侧面、正面、背面。"""
CENSUS_OUTPUT = """把各块里看到的人归成角色。字段：
roles：每个角色一项；id 用 R1、R2…{known}；look 一句外观（发型、服装、显著特征）；members 列出属于他的代号，例如 b1.p1；拿不准的放 unsure_members；judgement：main 主角，recurring 反复出现，once 只出现一次。
每个代号正好归到一个角色。why 一句话说明主角的依据。"""


# ------------------------------------------------------------------ measuring

class Source:
    """Video 1 of the job: file, used range and measured cuts."""

    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.card = ctx.draft["cards"].get("video:1")
        self.start, self.end = mdfilm.card_range(ctx.app, ctx.draft)
        assert self.card is not None
        self.path: Path = ctx.app.media.resolve(self.card["file"])
        self.info = ctx.app.media.info(self.card["file"])
        self.length = int((self.end - self.start) * 1000) / 1000
        self.fps = self.info.get("fps") or 24.0

    def cuts(self) -> list[dict[str, Any]]:
        """Measured cuts and suspected ones in film time."""
        def measure() -> list[dict[str, Any]]:
            found = video.cuts(self.ctx.app, self.path, self.start, self.end, cancelled=self.ctx.cancelled,
                               progress=lambda done: self.ctx.progress("尋找鏡頭切換", int(done * 100), 100))
            return [{"t": round(c["t"] - self.start, 3), "kind": c["kind"]} for c in found
                    if 0 < c["t"] - self.start < self.length]

        return self.ctx.step("cuts", [self.card["file"], self.start, self.end], measure, "尋找鏡頭切換")

    def last(self, end: float) -> float:
        """Film time of the last frame before `end`."""
        return max(0.0, end - 1.2 / self.fps)

    def frame(self, t: float, edge: int) -> bytes:
        return video.frame(self.ctx.app, self.path, self.start + t, edge)

    def sheet(self, start: float, end: float, cuts: list[dict[str, Any]]) -> bytes:
        seconds = end - start
        count = min(12, max(6, math.ceil(seconds * 2)))
        times = [self.start + start + seconds * (i + 0.5) / count for i in range(count)]
        inside = [c for c in cuts if start < c["t"] < end]
        return video.sheet(self.ctx.app, self.path, times,
                           cuts=[self.start + c["t"] for c in inside if c["kind"] == "cut"],
                           suspects=[self.start + c["t"] for c in inside if c["kind"] == "suspect"])


def _tag(a: float, b: float) -> str:
    """Name for the stored results of a block; the same times give the same name in every round."""
    return f"{round(a * 1000)}_{round(b * 1000)}"


def plan_blocks(source: Source, cuts: list[float], film: dict[str, Any], most: int) -> list[tuple[float, float]]:
    """One block per shot; short ones joined, long ones kept for windows or split where the picture is still."""
    edges = [0.0, *sorted({t for t in cuts if 0 < t < source.length}), source.length]
    longest = most / numbers.FPS
    least = MIN_BLOCK_S if film["merge_short"] else mdfilm.MIN_PIECE_S
    out: list[tuple[float, float]] = []
    for a, b, *_ in mdfilm.merge_short(edges, least, most=longest):
        limit = longest if film["long_take"] == "split" else MAX_SEGMENT_S
        parts = math.ceil((b - a) / limit - 1e-6) if numbers.pass_frames(a, b) > most else 1
        while parts > 1 and film["long_take"] == "split" and numbers.pass_frames(0, (b - a) / parts) > most:
            parts += 1
        points = source.ctx.step(f"still:{_tag(a, b)}_{parts}", [source.card["file"], source.start], lambda: [
            round(t - source.start, 3) for t in video.still_points(source.ctx.app, source.path, source.start + a,
                                                                   source.start + b, parts)]) if parts > 1 else []
        places = [a, *points, b]
        out += [(x, y) for x, y in zip(places, places[1:]) if y - x >= md.MIN_BLOCK_S]
    return out


# ------------------------------------------------------------------ call V

def clean_view(raw: Any, source: Source, start: float, end: float, cuts: list[dict[str, Any]]) -> dict[str, Any]:
    """The description of a block in film time; cut times count only where something was measured."""
    raw = raw if isinstance(raw, dict) else {}
    time = lambda value, other: min(end, max(start, round(float_of(value, source.start + other) - source.start, 2)))   # noqa: E731
    people: dict[str, dict[str, Any]] = {}
    shots = []
    for shot in rows_of(raw.get("shots"), 40):
        a, b = time(shot.get("from"), start), time(shot.get("to"), end)
        kind = shot.get("type") if shot.get("type") in _TYPES else "performer"
        shots.append({"from": a, "to": max(a, b), "type": kind,
                      "props": [text_of(p, 80) for p in shot.get("props") or [] if text_of(p)][:10]
                      if isinstance(shot.get("props"), list) else [],
                      **{key: text_of(shot.get(key), 600) for key in ("framing", "camera", "action")}})
        for row in rows_of(shot.get("people"), 8):
            ident = re.sub(r"\W", "", text_of(row.get("tmp"), 12)) or f"p{len(people) + 1}"
            first, last = time(row.get("visible_from"), a), time(row.get("visible_to"), b)
            if ident in people:
                people[ident]["from"] = min(people[ident]["from"], first)
                people[ident]["to"] = max(people[ident]["to"], last)
                continue
            traits = [text_of(x, 80) for key in ("accessories", "face_traits") if isinstance(row.get(key), list)
                      for x in row[key] if text_of(x)]
            looks = [text_of(row.get(key), 120) for key in ("hair", "top", "bottom", "shoes")] + traits[:8]
            people[ident] = {"id": ident, "position": text_of(row.get("position"), 200),
                             "look": "，".join(x for x in looks if x), "from": first, "to": max(first, last),
                             "speaking": row.get("speaking") == "yes"}

    def snapped(key: str, kind: str) -> list[float]:
        near = []
        for value in raw.get(key) if isinstance(raw.get(key), list) else []:
            t = float_of(value, -1e9) - source.start
            fits = [c["t"] for c in cuts if c["kind"] == kind and start < c["t"] < end and abs(c["t"] - t) <= SNAP_S]
            if fits:
                near.append(min(fits, key=lambda x: abs(x - t)))
        return sorted(set(near))

    listed = lambda key, *names: "；".join(" ".join(filter(None, (text_of(row.get(n), 120) for n in names)))      # noqa: E731
                                           for row in rows_of(raw.get(key), 20))
    return {"shots": shots, "people": list(people.values()), "missed": snapped("missed_cuts", "suspect"),
            "false": snapped("false_cuts", "cut"), "background": listed("background", "part", "where"),
            "light": text_of(raw.get("light"), 400), "overlay": listed("overlay_text", "what", "where", "colour"),
            "facing": text_of(raw.get("last_frame_facing"), 120)}


def view(ctx: Any, source: Source, a: float, b: float, cuts: list[dict[str, Any]], done: int, total: int) -> dict[str, Any]:
    """Pictures and description of one block. `{view, sheet, thumb}`"""
    def look() -> dict[str, Any]:
        ctx.progress("分析影片", done, total)
        sheet = source.sheet(a, b, cuts)
        inside = [c for c in cuts if a < c["t"] < b]
        facts = [f"这一段是影片的 {source.start + a:.2f}-{source.start + b:.2f} 秒，共 {b - a:.2f} 秒。",
                 "程序测到的切点（红框）: " + ("、".join(f"{source.start + c['t']:.2f}" for c in inside if c["kind"] == "cut") or "没有"),
                 "疑似切点（黄框）: " + ("、".join(f"{source.start + c['t']:.2f}" for c in inside if c["kind"] == "suspect") or "没有")]
        parts = ["\n".join(facts), ("下一张图 = 这一段的画面，左到右、上到下，格下是秒数", sheet),
                 ("下一张图 = 这一段中间的一帧", source.frame((a + b) / 2, 768)),
                 ("下一张图 = 这一段的最后一帧", source.frame(source.last(b), 768)), "现在输出这一段的 JSON。"]
        raw = ctx.llm_json("V", mdfilm.system(ctx, "V", VIEW_OUTPUT, flags=("film",)), parts, VIEW_SCHEMA,
                           temperature=0.2, max_tokens=1200)
        return {"view": clean_view(raw, source, a, b, cuts), "sheet": ctx.save_image(f"sheet_{_tag(a, b)}", sheet),
                "thumb": ctx.save_image(f"thumb_{_tag(a, b)}", source.frame((a + b) / 2, 320))}

    return ctx.step(f"view:{_tag(a, b)}", [source.card["file"], source.start], look, "分析影片")


# ------------------------------------------------------------------ call C and the tables

def census(ctx: Any, source: Source, spans: list[tuple[float, float]], views: list[dict[str, Any]],
           known: dict[str, Any], turn: int) -> dict[str, Any]:
    """Who is the same person. `{"roles": {id: look}, "members": {"<block tag>.<tmp>": role id}}`

    `known` = result of the round before; only people of changed blocks are asked for.
    """
    tags = [_tag(*span) for span in spans]
    roles: dict[str, str] = dict(known.get("roles") or {})
    members: dict[str, str] = {}
    fresh: list[tuple[str, str, dict[str, Any], int]] = []            # (name in the call, member, person, block index)
    for i, (tag, entry) in enumerate(zip(tags, views)):
        for person in entry["view"]["people"]:
            member = f"{tag}.{person['id']}"
            if member in (known.get("members") or {}):
                members[member] = known["members"][member]
            else:
                fresh.append((f"b{i + 1}.{person['id']}", member, person, i))
    if not fresh:
        return {"roles": roles, "members": members}
    if len(fresh) == 1 and not roles:
        return {"roles": {"R1": fresh[0][2]["look"]}, "members": {fresh[0][1]: "R1"}}

    def ask() -> dict[str, Any]:
        ctx.progress("整理角色", 0, 1)
        lines = [f"{name}（{spans[i][0]:.1f}-{spans[i][1]:.1f} 秒的块）：{p['look'] or '看不清'}；位置 {p['position'] or '不明'}"
                 for name, _, p, i in fresh]
        facts = "各块里看到的人:\n" + "\n".join(lines)
        if roles:
            facts += "\n\n已知角色（同一个人要沿用 id）:\n" + "\n".join(f"{k}：{v}" for k, v in roles.items())
        parts: list[Any] = [facts]
        for i in list(dict.fromkeys(i for *_, i in fresh))[:8]:
            parts.append((f"下一张图 = b{i + 1} 的中间一帧", source.frame(sum(spans[i]) / 2, 512)))
        output = CENSUS_OUTPUT.replace("{known}", "，新的人接着编号" if roles else "")
        return ctx.llm_json("C", mdfilm.system(ctx, "C", output), parts, CENSUS_SCHEMA, temperature=0.1, max_tokens=1500)

    raw = ctx.step(f"census:{turn}", [tags, sorted(member for _, member, *_ in fresh), roles], ask, "整理角色")
    by_name = {name: (member, person) for name, member, person, _ in fresh}
    for row in rows_of(raw.get("roles") if isinstance(raw, dict) else None, 60):
        names = [text_of(x, 40) for key in ("members", "unsure_members") if isinstance(row.get(key), list) for x in row[key]]
        mine = [by_name[name] for name in names if name in by_name and by_name[name][0] not in members]
        if not mine:
            continue
        ident = text_of(row.get("id"), 12)
        if ident not in roles or ident not in (known.get("roles") or {}):
            ident = _new_role(roles)
            roles[ident] = text_of(row.get("look"), 300) or mine[0][1]["look"]
        members.update({member: ident for member, _ in mine})
    for _, member, person, _ in fresh:                                # forgotten by the model: a role of its own
        if member not in members:
            members[member] = _new_role(roles)
            roles[members[member]] = person["look"]
    return {"roles": roles, "members": members}


def _new_role(roles: dict[str, str]) -> str:
    return next(f"R{n}" for n in range(1, 10_000) if f"R{n}" not in roles)


def _people_cards(ctx: Any) -> list[list[str]]:
    """Picture cards that show a new person, one list per person (letter of the card, else each card alone)."""
    groups: dict[str, list[str]] = {}
    for key, card in sorted(ctx.draft["cards"].items()):
        if key.startswith("image:") and card["role"] in ("", "person", "face", "sheet"):
            groups.setdefault(card["person"] or key, []).append(key)
    loose = [name for name, keys in groups.items() if name in keys and ctx.draft["cards"][name]["role"] == "face"]
    whole = [name for name in groups if name not in loose]
    if len(whole) == 1:                                               # a close-up beside the only person belongs to it
        for name in loose:
            groups[whole[0]] = sorted(groups[whole[0]] + groups.pop(name))
    return list(groups.values())


def tables(ctx: Any, spans: list[tuple[float, float]], views: list[dict[str, Any]], who: dict[str, Any],
           cuts: list[dict[str, Any]], before: dict[str, Any] | None, most: int) -> dict[str, Any]:
    """Blocks and roles for the confirmation; decisions of the round before stay where nothing changed."""
    tags = [_tag(*span) for span in spans]
    blocks_of: dict[str, list[int]] = {role: [] for role in who["roles"]}
    for n, tag in enumerate(tags, 1):
        for person in views[n - 1]["view"]["people"]:
            role = who["members"][f"{tag}.{person['id']}"]
            if n not in blocks_of[role]:
                blocks_of[role].append(n)
    old_roles = {row["id"]: row for row in (before or {}).get("roles", [])}
    order = sorted((role for role in blocks_of if blocks_of[role] or role in old_roles),
                   key=lambda r: (-len(blocks_of[r]), int(r[1:])))
    old_blocks = {_tag(row["start"], row["end"]): row for row in (before or {}).get("blocks", [])}
    people = _people_cards(ctx)
    roles = []
    for i, role in enumerate(order):
        old = old_roles.get(role)
        cards = old["cards"] if old else people[i] if i < len(people) else []
        roles.append({"id": role, "look": old["look"] if old else who["roles"][role],
                      "thumb": views[blocks_of[role][0] - 1]["thumb"] if blocks_of[role] else old_roles[role]["thumb"],
                      "blocks": blocks_of[role], "cards": cards, "keep": old["keep"] if old else not cards})
    swapped = {row["id"] for row in roles if row["cards"] and not row["keep"]}
    blocks = []
    for n, ((a, b), entry) in enumerate(zip(spans, views), 1):
        seen, inside = entry["view"], [c for c in cuts if a < c["t"] < b]
        mine = [role for role in order if n in blocks_of[role]]
        # a figure that was recognised (a puppet, a robot, an animal) is replaceable although the shot counts as "object"
        crowd = bool(seen["shots"]) and all(s["type"] == "crowd" or s["type"] in ("empty", "object") and not seen["people"]
                                            for s in seen["shots"])
        flags, notes = [], []
        if any(c["kind"] == "suspect" for c in inside):
            flags.append("suspect_cut")
            notes.append("可能有沒偵測到的切點：" + "、".join(f"{c['t']:.2f} 秒" for c in inside if c["kind"] == "suspect"))
        if any(c["kind"] == "cut" for c in inside) and any(
                y - x < MIN_BLOCK_S for x, y in _pieces(a, b, [c["t"] for c in inside if c["kind"] == "cut"])):
            flags.append("short")
            notes.append("含有不到 1 秒的鏡頭，已併在一起")
        if numbers.pass_frames(a, b) > most:
            flags.append("long")
            notes.append("超過一次能算的長度，會分窗口接續")
        for person in seen["people"]:
            if who["members"][f"{tags[n - 1]}.{person['id']}"] in swapped and b - a > 2 * ENTER_S:
                if person["from"] - a > ENTER_S:
                    notes.append(f"人物約在 {person['from']:.1f} 秒入畫，可以在這裡切開，前面沿用原片")
                if b - person["to"] > ENTER_S:
                    notes.append(f"人物約在 {person['to']:.1f} 秒出畫，可以在這裡切開，後面沿用原片")
                if notes and ("入畫" in notes[-1] or "出畫" in notes[-1]) and "enter" not in flags:
                    flags.append("enter")
        old = old_blocks.get(tags[n - 1])
        if old:
            mine = [role for role in old["roles"] if role in who["roles"]] or mine
        action = old["action"] if old else "swap" if set(mine) & swapped and not crowd else "keep"
        blocks.append({"n": n, "start": a, "end": b, "action": action, "roles": mine, "profile": old["profile"] if old else "auto",
                       "sheet": entry["sheet"], "thumb": entry["thumb"], "note": "；".join(dict.fromkeys(notes)), "flags": flags})
    for row in roles:                                                  # also those the user added to a block by hand
        row["blocks"] = sorted({*row["blocks"], *(b["n"] for b in blocks if row["id"] in b["roles"])})
    return {"blocks": blocks, "roles": roles, "cuts": cuts, "seconds": round(spans[-1][1], 3)}


def _pieces(a: float, b: float, cuts: list[float]) -> list[tuple[float, float]]:
    edges = [a, *cuts, b]
    return list(zip(edges, edges[1:]))


def clean_answer(answer: Any, data: dict[str, Any], cards: set[str]) -> dict[str, Any]:
    """Blocks and roles of the page with known fields; what the page cannot change comes from the question."""
    answer = answer if isinstance(answer, dict) else {}
    asked = {_tag(b["start"], b["end"]): b for b in data["blocks"]}
    known = {r["id"]: r for r in data["roles"]}
    roles = []
    for row in rows_of(answer.get("roles"), 200):
        ident = text_of(row.get("id"), 12)
        if ident in known and all(r["id"] != ident for r in roles):
            chosen = [c for c in row["cards"] if isinstance(c, str) and c in cards] if isinstance(row.get("cards"), list) else []
            roles.append({**known[ident], "look": text_of(row.get("look"), 300) or known[ident]["look"],
                          "cards": sorted(set(chosen)), "keep": row.get("keep") is True})
    roles += [row for ident, row in known.items() if all(r["id"] != ident for r in roles)]
    blocks = []
    for n, row in enumerate(rows_of(answer.get("blocks"), 1000), 1):
        a, b = round(float_of(row.get("start"), -1), 3), round(float_of(row.get("end"), -1), 3)
        mine = [x for x in row["roles"] if isinstance(x, str) and x in known] if isinstance(row.get("roles"), list) else []
        old = asked.get(_tag(a, b), {})
        blocks.append({"n": n, "start": a, "end": b, "action": "swap" if row.get("action") == "swap" else "keep",
                       "roles": list(dict.fromkeys(mine)), "profile": row.get("profile") if row.get("profile") in PROFILES else "auto",
                       "sheet": old.get("sheet"), "thumb": old.get("thumb"), "note": text_of(row.get("note"), 500),
                       "flags": old.get("flags", [])})
    return {"blocks": blocks, "roles": roles}


def _spans(blocks: list[dict[str, Any]]) -> list[tuple[float, float]]:
    return [(b["start"], b["end"]) for b in blocks]


def _changed(answer: dict[str, Any], data: dict[str, Any]) -> bool:
    mine, asked = _spans(answer["blocks"]), _spans(data["blocks"])
    return len(mine) != len(asked) or any(abs(x - y) > SAME_S for p, q in zip(mine, asked) for x, y in zip(p, q))


def problems(answer: Any, data: dict[str, Any], cards: set[str]) -> list[dict[str, Any]]:
    """Why the tables of the page cannot be used."""
    given = clean_answer(answer, data, cards)
    blocks = given["blocks"]
    if not blocks:
        return [finding("F0", "至少要有一段")]
    if len(blocks) > MAX_BLOCKS:
        return [finding("F0", f"分段太多（{len(blocks)}），上限 {MAX_BLOCKS}")]
    out, at = [], 0.0
    for block in blocks:
        if abs(block["start"] - at) > SAME_S:
            out.append(finding("F1", f"第 {block['n']} 段要從 {at:.3f} 秒開始，中間不能有空隙或重疊"))
        if block["end"] - block["start"] < mdfilm.MIN_PIECE_S - SAME_S:
            out.append(finding("F1", f"第 {block['n']} 段太短，至少 {mdfilm.MIN_PIECE_S:g} 秒"))
        at = block["end"]
    if abs(at - data["seconds"]) > SAME_S:
        out.append(finding("F1", f"最後一段要在 {data['seconds']:.3f} 秒結束"))
    if out or _changed(given, data):                                  # other questions come again after the new analysis
        return out
    ready = {row["id"] for row in given["roles"] if row["cards"] and not row["keep"]}
    swaps = [b for b in blocks if b["action"] == "swap"]
    if not swaps:
        out.append(finding("F2", "沒有任何一段要替換"))
    for block in swaps:
        if not set(block["roles"]) & ready:
            out.append(finding("F2", f"第 {block['n']} 段要替換，但畫面裡沒有指定了新人物圖片的角色"))
    return out


# ------------------------------------------------------------------ call W

def _is_remake(ctx: Any) -> bool:
    from .. import loras

    names = [ctx.draft["models"]["checkpoint"], *(row["lora"] for row in loras.expand(ctx.app, ctx.draft)[0])]
    return ctx.draft["form"]["preset"] == "remake" or any("remake" in name.replace("\\", "/").rsplit("/", 1)[-1].lower() for name in names)


def pick_profile(ctx: Any, tables_: dict[str, Any], cuts: int) -> str:
    """One way of writing for the whole film, because it goes with the LoRA."""
    ai = ctx.draft["ai"]
    if _is_remake(ctx):
        return "swap.remake"
    if ai["profile"] in PROFILES and ai["profile"] != "swap.remake":
        return ai["profile"]
    if ai["dance"] or _DANCE.search(ai["wish"]):
        return "swap.dance"
    ready = {row["id"] for row in tables_["roles"] if row["cards"] and not row["keep"]}
    used = {role for b in tables_["blocks"] if b["action"] == "swap" for role in b["roles"]} & ready
    return "swap.long" if len(used) > 1 or cuts >= max(4.0, tables_["seconds"] / 4) else "swap.short"


def segment_for(profile: str, start: float, end: float, most: int) -> dict[str, Any] | None:
    """`@segment` of a block that is longer than one pass; the Remake model has a window of its own."""
    segment, longest = (REMAKE_SEGMENT, REMAKE_SEGMENT["window"]) if profile == "swap.remake" else (mdfilm.SEGMENT, most)
    return dict(segment) if numbers.pass_frames(start, end) > longest else None


def _tone_fact(tone: dict[str, Any]) -> str:
    part = lambda row: f"色相 {row['hue']} 饱和 {row['sat']:.2f} rgb({', '.join(map(str, row['rgb']))})"      # noqa: E731
    return (f"色调读数: {tone['t']:.1f} 秒 中位亮度 {tone['median']}; 暗部 {part(tone['dark'])}; "
            f"中间调 {part(tone['mid'])}; 亮部 {part(tone['bright'])}")


def block_spec(ctx: Any, source: Source, block: dict[str, Any], data: dict[str, Any], entry: dict[str, Any], who: dict[str, Any],
               pictures: mdfilm.Pictures, profile: str, sound: str, cuts: list[dict[str, Any]], most: int) -> Any:
    from ..prompts.engine import Spec
    from ..prompts.hans import to_hans

    form, ai, seen = ctx.draft["form"], ctx.draft["ai"], entry["view"]
    a, b = block["start"], block["end"]
    frames = numbers.block_frames(a, b)
    seconds = frames / numbers.FPS
    roles = {row["id"]: row for row in data["roles"]}
    ready = [roles[r] for r in block["roles"] if roles[r]["cards"] and not roles[r]["keep"]]
    cards = pictures.mates(int(key.split(":")[1]) for row in ready for key in row["cards"])
    inner = [c["t"] for c in cuts if c["kind"] == "cut" and a < c["t"] < b and c["t"] not in seen["false"]]
    white = form["face"]["mode"] == "white"
    remake = profile == "swap.remake"
    position = {who["members"].get(f"{_tag(a, b)}.{p['id']}"): p for p in seen["people"]}
    facts = [f"任务: 人物替换   画幅: {source.info.get('w')}×{source.info.get('h')}   时长: {seconds:.2f} 秒（{frames} 帧，24 fps）",
             f"本段: 第 {block['n']} 段，共 {len(data['blocks'])} 段；片中 {a:.2f}-{b:.2f} 秒；"
             + (f"{len(inner) + 1} 个镜头，在本段 {'、'.join(f'{t - a:.2f}' for t in inner)} 秒切换" if inner else "一个连续镜头"),
             "素材: " + "; ".join([f"<Picture {n}> = {pictures.role(n)}" for n in cards] + ["<Video 1> = 要修改的影片"]
                                  + (["<Audio 1> = <Video 1> 的原声"] if sound == "reuse" else []))]
    for i, row in enumerate(ready):
        name = chr(ord("A") + i)
        mine = pictures.mates(int(key.split(":")[1]) for key in row["cards"])
        place = position.get(row["id"], {}).get("position", "")
        facts.append(f"替换: {place}{'、' if place else ''}{row['look']}的人 -> 新人物 {name}（{'、'.join(f'<Picture {n}>' for n in mine)}）")
    others = [p for ident, p in position.items() if ident not in {row["id"] for row in ready}]
    if others:
        facts.append("同框其他人（保留）: " + "；".join(f"{p['position']} {p['look']}".strip() for p in others))
    shots = seen["shots"]
    joined: Callable[[str], str] = lambda key: "；".join(dict.fromkeys(s[key] for s in shots if s[key]))
    for name, text in (("场景", seen["background"]), ("光线", seen["light"]), ("镜头", "；".join(filter(None, (joined("framing"), joined("camera"))))),
                       ("动作", joined("action")), ("道具", "；".join(dict.fromkeys(p for s in shots for p in s["props"]))),
                       ("画面文字", seen["overlay"])):
        if text:
            facts.append(f"<Video 1> 的{name}: {text}")
    if seen["facing"]:
        facts.append(f"最后一帧朝向: {seen['facing']}")
    facts.append(f"声音: {({'reuse': '使用原声', 'generate': '重新生成'}).get(sound, '无声')}   "
                 f"嘴型: {'闭嘴' if ai['mouth'] == 'closed' else '跟随原片'}   头部处理: {'白模' if white else '原片'}")
    tone = ctx.step(f"tone:{_tag(a, b)}", [source.card["file"], source.start],
                    lambda: video.tone(ctx.app, source.path, source.start + (a + b) / 2))
    facts.append(_tone_fact({**tone, "t": (b - a) / 2}))
    if block["note"] and block["note"] not in {row["note"] for row in data["asked"]}:
        facts.append(f"用户对这一段的要求: {block['note']}")          # our own hints are for the user, not for the model

    def images() -> list[tuple[str, bytes]]:                          # made only when the model is really asked
        return [*pictures.images(cards),
                (f"下一张图 = <Video 1> 这一段的多格画面，左到右、上到下，格下是来源影片的秒数（本段从 {source.start + a:.2f} 秒开始）",
                 source.sheet(a, b, cuts)),
                ("下一张图 = <Video 1> 放大的单格画面：这一段的最后一帧", source.frame(source.last(b), 768))]

    tags = [f"<Picture {n}>" for n in cards] + ["<Video 1>"] + (["<Audio 1>"] if sound == "reuse" else [])
    return Spec(unit=block["n"], profile=profile, seconds=seconds, facts=[to_hans(fact) for fact in facts], images=images, tags=tags,
                must_tags=[f"<Picture {n}>" for n in cards] + ["<Video 1>"], lines=[], shots=len(inner) + 1, time_rule="none",
                audio=sound, values={}, extra=[], wish=ai["wish"], lang="en" if remake else ai["lang"],
                whole=segment_for(profile, a, b, most) is not None, white=white)


def build_md(title: str, draft: dict[str, Any], blocks: list[dict[str, Any]], roles: list[dict[str, Any]],
             units: dict[int, dict[str, Any]], pictures: mdfilm.Pictures, sound: str, most: int, names: dict[int, str]) -> str:
    """md of the film. Kept, skipped and unwritten blocks show the source, so picture and sound stay in step."""
    ready = {row["id"]: row["cards"] for row in roles if row["cards"] and not row["keep"]}
    out: list[dict[str, Any]] = []
    kept: float | None = None
    face = draft["form"]["face"]
    for block in blocks:
        unit = units.get(block["n"])
        if unit is None or unit.get("state") == "skip":
            kept = block["start"] if kept is None else kept
            continue
        if kept is not None:
            out += mdfilm.passthrough(kept, block["start"])
            kept = None
        cards = pictures.mates(int(key.split(":")[1]) for role in block["roles"] for key in ready.get(role, []))
        new = {**md.new_block(), "start": block["start"], "end": block["end"], "pictures": cards,
               "sound": {"reuse": "source", "generate": "generated"}.get(sound, ""), "face": face["mode"],
               "depth": face["depth"] if face["mode"] == "white" else None,
               "prompt": mdfilm.usable_prompt({**unit, "n": block["n"]})}
        new["segment"] = segment_for(names[block["n"]], block["start"], block["end"], most)
        out.append(new)
    if not any(not b["passthrough"] for b in out):
        raise ApiError(422, "md_invalid", "要替換的分段都略過了，沒有東西可以產生")
    if kept is not None:
        out += mdfilm.passthrough(kept, blocks[-1]["end"])
    ratio = draft["form"]["ratio"]
    return mdfilm.assemble(title, ratio if ratio in md.ASPECTS_USED else "", out)


def _lora_hints(ctx: Any, profiles: set[str]) -> None:
    from .. import loras

    rows = loras.expand(ctx.app, ctx.draft)[0]
    on = any(_SWAP_LORA.search(row["lora"]) for row in rows)
    if profiles & {"swap.long", "swap.dance"} and not on:
        ctx.warn("這種寫法建議開啟 Character Swap LoRA，換人會更穩定。請自行在 LoRA 選單加入（會重新載入模型）")
    elif profiles == {"swap.short"} and on:
        ctx.warn("短片寫法建議關閉 Character Swap LoRA：它會影響臉型，也會讓環境色對不準")


def run(ctx: Any) -> dict[str, Any]:
    """Pipeline `replace_film`. May be started again at any time: finished steps give their stored result."""
    app, film = ctx.app, ctx.draft["film_in"]
    if "video:1" not in ctx.draft["cards"]:
        raise ApiError(400, "bad_field", "請先在影片 1 放入要替換的影片", {"field": "cards.video:1"})
    cards = {key for key in ctx.draft["cards"] if key.startswith("image:")}
    if not cards:
        raise ApiError(400, "bad_field", "請至少放一張新人物的圖片", {"field": "cards.image:1"})
    ctx.draft["form"]["mode"] = "replace"
    most = int(app.cfg.max_frames)
    source = Source(ctx)
    cuts = source.cuts()
    hard = [c["t"] for c in cuts if c["kind"] == "cut"]
    spans = plan_blocks(source, hard, film, most)
    if len(spans) > MAX_BLOCKS:
        raise ApiError(400, "bad_field", f"影片有 {len(spans)} 個鏡頭，一次最多 {MAX_BLOCKS} 個，請把範圍縮短", {"field": "cards.video:1"})
    pictures = mdfilm.Pictures(ctx)
    pictures.read()

    def look(blocks: list[tuple[float, float]]) -> list[dict[str, Any]]:
        out = []
        for i, (a, b) in enumerate(blocks):
            if ctx.cancelled():
                raise Cancelled()
            out.append(view(ctx, source, a, b, cuts, i, len(blocks)))
        return out

    views = look(spans)
    missed = sorted({t for entry in views for t in entry["view"]["missed"]})
    if missed:                                                         # a suspected cut that the model has confirmed
        cuts = [{**c, "kind": "cut"} if c["t"] in missed else c for c in cuts]
        spans = plan_blocks(source, sorted({*hard, *missed}), film, most)
        if len(spans) > MAX_BLOCKS:
            raise ApiError(400, "bad_field", f"影片有 {len(spans)} 個鏡頭，一次最多 {MAX_BLOCKS} 個，請把範圍縮短",
                           {"field": "cards.video:1"})
        views = look(spans)

    who: dict[str, Any] = {}
    before: dict[str, Any] | None = None
    turn = 0
    while True:
        who = census(ctx, source, spans, views, who, turn)
        if turn == 0 and not who["roles"]:
            ctx.warn("影片裡沒有看到可以替換的人物，請檢查範圍，或在表格裡手動指定")
            who["roles"]["R1"] = "主要人物"
        data = tables(ctx, spans, views, who, cuts, before, most)
        if not data["roles"]:                                          # nobody seen: one role the user can assign
            people = _people_cards(ctx)
            data["roles"] = [{"id": "R1", "look": who["roles"].get("R1", "主要人物"), "thumb": views[0]["thumb"], "blocks": [],
                              "cards": people[0] if people else [], "keep": False}]
        asked = data
        answer = clean_answer(ctx.ask("blocks", data, lambda given: problems(given, asked, cards), turn), data, cards)
        if not _changed(answer, data):
            break
        before, spans, turn = answer, _spans(answer["blocks"]), turn + 1
        edges = {a for a, _ in spans}
        # an edge the user has set is a cut; one that he has removed stays marked only as measured
        cuts = sorted([c for c in cuts if c["t"] not in edges]
                      + [{"t": a, "kind": "cut"} for a in edges if a > 0], key=lambda c: c["t"])
        views = look(spans)

    data = {**data, "asked": data["blocks"], "blocks": answer["blocks"], "roles": answer["roles"]}
    has_audio = bool(source.info.get("has_audio"))
    chosen = ctx.draft["form"]["audio"]
    sound = "reuse" if chosen == "forced" and has_audio else "generate" if chosen == "generate" else "none"
    default = pick_profile(ctx, data, sum(1 for c in cuts if c["kind"] == "cut"))
    todo = [b for b in data["blocks"] if b["action"] == "swap"]
    names = {b["n"]: default if default == "swap.remake" or b["profile"] in ("auto", "swap.remake") else b["profile"] for b in todo}
    for name in sorted(set(names.values())):
        app.prompts.registry.usable(name)
    ctx.set_skill(default, "你選的寫法" if ctx.draft["ai"]["profile"] == default else f"自動：要換 {len(todo)} 段")
    _lora_hints(ctx, set(names.values()))
    ctx.set_units([{"n": b["n"], "title": f"{b['start']:.2f}–{b['end']:.2f} 秒", "seconds": round(b["end"] - b["start"], 3),
                    "skip": False} for b in todo])
    units: dict[int, dict[str, Any]] = {}
    for block in todo:
        if ctx.cancelled():
            raise Cancelled()
        units[block["n"]] = ctx.write(block_spec(ctx, source, block, data, views[block["n"] - 1], who, pictures, names[block["n"]],
                                                 sound, cuts, most))
    title = ctx.draft["title"] or source.card["name"].rsplit(".", 1)[0] or "替換影片"
    text = build_md(title, ctx.draft, data["blocks"], data["roles"], units, pictures, sound, most, names)
    return {"md_text": text, "name": f"{text_of(title, 100)}.md", "plan": mdfilm.plan(app, text, ask=False)}
