"""A stand-in for an OpenAI-compatible llama.cpp server.

    llm = FakeLLM(answers).start()

`answers`: a list (used one after another, the last one repeats) or a function (request body) -> answer.
An answer is a string, a dict/list (sent as JSON text) or an Answer. None = `auto(body)`: an instance of
the JSON schema for JSON calls, else a six-section or three-field prompt that passes the validator.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable

from .media import QuietServer


@dataclass
class Answer:
    text: Any = ""
    finish: str = "stop"
    token_s: float = 0.0            # wait before each piece
    first_s: float = 0.0            # wait before the first piece
    status: int = 200               # other than 200: an error answer
    error: str = "boom"
    drop: bool = False              # close the connection in the middle


def system_text(body: dict) -> str:
    return "\n".join(_text(m["content"]) for m in body["messages"] if m["role"] == "system")


def user_text(body: dict) -> str:
    return "\n".join(_text(m["content"]) for m in body["messages"] if m["role"] == "user")


def images(body: dict) -> int:
    return sum(1 for m in body["messages"] if isinstance(m["content"], list)
               for p in m["content"] if p.get("type") == "image_url")


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", "") for p in content if p.get("type") == "text")


def schema_of(body: dict) -> dict | None:
    form = body.get("response_format") or {}
    if form.get("type") == "json_schema":
        inner = form.get("json_schema") or {}
        return inner.get("schema") or inner
    return form.get("schema") if form else None


def instance(schema: dict, root: dict | None = None, name: str = "") -> Any:
    """The smallest sensible value for a JSON schema."""
    root = root or schema
    if "$ref" in schema:
        node: Any = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return instance(node, root, name)
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        if schema.get(key):
            return instance(schema[key][0], root, name)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next(k for k in kind if k != "null")
    if kind == "object" or "properties" in schema:
        return {k: instance(v, root, k) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return [instance(schema.get("items") or {"type": "string"}, root, name)
                for _ in range(max(1, schema.get("minItems", 1)))]
    if kind in ("integer", "number"):
        return schema.get("minimum", 1)
    if kind == "boolean":
        return False
    return "短发女人"[:schema.get("maxLength", 40)]


# long enough for the length rule, true for any picture
PADDING = ("她的步子不快，手臂自然摆动，衣摆随着步伐轻轻晃动。阳光从画面右上方照进来，在地面上留下柔和的影子，空气里有一点薄雾，远处的线条显得很淡。"
           "镜头保持在她的腰部高度，跟着她一起向前移动，画面始终平稳，焦点一直落在她的脸上。她望向前方，呼吸平静，嘴角带着一点笑意，走到最后停下脚步，"
           "身体朝向左前方。背景里的物件安静地待在原处，颜色偏暖，亮部不过曝，暗部仍能看到细节，整个画面干净、清楚、真实。")
SWAPPED = ("从第一帧起，<Video 1> 画面左侧短黑发、灰外套的男人换成 <Subject 1>：短发、白色外套、深色长裤。"
           "皮肤、头发和衣服都带着现场偏暖的色调，明暗和周围的人一致。")


def six_sections(*, pictures: list[int] = (1,), video: bool = True, audio: str = "", prefix: str = "",
                 shots: int = 1, lines: list[str] = (), rel: str = "weak_reference", times: list[str] = ()) -> str:
    """A prompt in FeiHou's six-section form that meets PROMPTING 9.2."""
    first = pictures[0] if pictures else 0
    prefix = prefix or ("[video editing" if video else "[reference generation") + (" + audio reuse]" if audio else "]")
    who = f"来自 <Picture {first}> 的短发女人，穿白色外套" if first else "一个短发女人，穿白色外套"
    out = ["subject_definitions:", f"<Subject 1>: {who}，皮肤、头发和衣服的色调与 <Video 1> 一致。" if video else
           f"<Subject 1>: {who}。"]
    out += [f"<Subject {i}>: 来自 <Picture {p}> 的场景。" for i, p in enumerate(pictures[1:], 2)]
    out += ["", "summary:", f"{prefix} <Subject 1> 走过明亮的房间。", "", "retention_analysis:",
            "<Subject 1>: attribute_transfer - 保留脸和衣服。"]
    out += [f"<Subject {i}>: partially_preserved - 保留场景。" for i, _ in enumerate(pictures[1:], 2)]
    out += [f"<Picture {p}>: attribute_transfer - 提供外观。" for p in pictures]
    if video:
        out.append(f"<Video 1>: {rel} - 保留动作和镜头。")
    if audio:
        out.append(f"<Audio 1>: {audio} - 使用声音。")
    out += ["", "detailed_description:"]
    for n in range(1, shots + 1):
        when = f" At {times[n - 2]}" if n > 1 and len(times) >= n - 1 else ""
        base = SWAPPED if video else ""
        more = "" if n > 1 and not video else PADDING
        out.append(f"[Shot {n}]{when} {base}<Subject 1> 从左侧走到窗前，光线柔和，镜头缓慢推进，动作连贯自然。{more}")
    for line in lines:
        out.append(f"<Subject 1> (S1) 说：{line}")
    out += ["", "overall_soundscape:", "脚步声和轻微的风声。", "", "non_diegetic_music:", "N/A"]
    return "\n".join(out)


def three_fields(*, shots: int = 1, lines: list[str] = (), times: list[str] = ()) -> str:
    body = ["integrated_multimodal_description:"]
    for n in range(1, shots + 1):
        when = f" At {times[n - 2]}" if n > 1 and len(times) >= n - 1 else ""
        body.append(f"[Shot {n}]{when} 清晨的海边，一个穿白色长裙的女人沿着沙滩慢慢走，镜头平稳跟随，海浪轻轻拍打岸边。"
                    + ("" if n > 1 else PADDING))
    body += [f"女人 (S1) 说：{line}" for line in lines]
    return "\n".join(body + ["", "overall_soundscape:", "海浪声和风声。", "", "non_diegetic_music:", "N/A"])


def auto(body: dict) -> str:
    """Reads the rules of the request and writes a prompt that keeps them."""
    schema = schema_of(body)
    if schema:
        return json.dumps(instance(schema), ensure_ascii=False)
    system, user = system_text(body), user_text(body)
    rules = system + "\n" + user
    lines = sorted(set(re.findall(r"\{\{L\d+\}\}", rules)), key=lambda s: int(s[3:-2]))
    output = rules[rules.rfind("只输出提示词正文"):] if "只输出提示词正文" in rules else rules
    count = re.search(r"共\s*(\d+)\s*个镜头", output)
    shots = int(count.group(1)) if count else 1
    timed = "At MM:SS" in output
    total = re.search(r"时长[:：]\s*([\d.]+)", user)
    seconds = float(total.group(1)) if total else 5.0
    times = [f"00:{seconds * n / shots:06.3f}" for n in range(1, shots)] if timed else []
    if "integrated_multimodal_description" in output:
        return three_fields(shots=shots, lines=lines, times=times)
    allowed = re.search(r"可用标签只有[：:]([^\n]*)", output)
    tags = allowed.group(1) if allowed else user
    pictures = sorted({int(n) for n in re.findall(r"<Picture (\d+)>", tags)})
    prefix = re.search(r"(\[(?:video editing|reference generation)[^\]\n]*\])\s*开头", output)
    rel = re.search(r"<Video 1>\s*的关系标记写\s*([a-z_]+)", output)
    audio = "<Audio 1>" in tags
    marker = re.search(r"(fully_copy|partially_copy|\breference\b)", output[output.find("<Audio"):]) if audio else None
    return six_sections(pictures=pictures, video="<Video 1>" in tags, shots=shots, lines=lines, times=times,
                        prefix=prefix.group(1) if prefix else "", rel=rel.group(1) if rel else "fully_preserved",
                        audio=(marker.group(1) if marker else "partially_copy") if audio else "")


class FakeLLM:
    def __init__(self, answers: list | Callable[[dict], Any] | None = None, *, n_ctx: int = 32768,
                 json_schema: bool = True, model: str = "fake-vl", stream: bool = True):
        self.answers, self.n_ctx, self.json_schema, self.model, self.stream = answers, n_ctx, json_schema, model, stream
        self.requests: list[dict] = []          # bodies of /v1/chat/completions
        self.headers: list[dict] = []
        self.broken = 0                         # clients that closed the connection early
        self.active = 0
        self.peak = 0
        self.gate = threading.Event()           # cleared = calls wait before they answer
        self.gate.set()
        self.schemas: dict[str, dict] = {}      # system text -> schema: a real model reads the wanted fields there
        self._lock = threading.Lock()
        self._httpd: QuietServer | None = None
        self.url = ""

    def start(self) -> "FakeLLM":
        fake = self

        class Handler(_Handler):
            llm = fake

        self._httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def stop(self) -> None:
        self.gate.set()
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def answer_for(self, body: dict) -> Answer:
        source = self.answers
        if callable(source):
            value = source(body)
        elif source:
            with self._lock:
                value = source.pop(0) if len(source) > 1 else source[0]
        else:
            value = None
        if value is None:
            value = auto(body)
        answer = value if isinstance(value, Answer) else Answer(value)
        if not isinstance(answer.text, str):
            answer = Answer(json.dumps(answer.text, ensure_ascii=False), answer.finish, answer.token_s, answer.first_s,
                            answer.status, answer.error, answer.drop)
        return answer


class _Handler(BaseHTTPRequestHandler):
    llm: FakeLLM
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        pass

    def send(self, data: dict, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            meta = {"n_ctx": self.llm.n_ctx, "n_ctx_train": 262144} if self.llm.n_ctx else {}
            return self.send({"object": "list", "models": [{"name": self.llm.model,
                                                            "capabilities": ["completion", "multimodal"]}],
                              "data": [{"id": self.llm.model, "object": "model", "meta": meta}]})
        if self.path == "/props":
            return self.send({"error": {"code": 401, "message": "Unauthorized"}}, 401)
        self.send({"error": {"code": 404, "message": "File Not Found", "type": "not_found_error"}}, 404)

    def do_POST(self) -> None:
        llm = self.llm
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path != "/v1/chat/completions":
            return self.send({"error": {"code": 404, "message": "File Not Found", "type": "not_found_error"}}, 404)
        body = json.loads(raw)
        llm.requests.append(body)
        llm.headers.append(dict(self.headers.items()))
        with llm._lock:
            llm.active += 1
            llm.peak = max(llm.peak, llm.active)
        try:
            self.complete(body)
        except OSError:
            llm.broken += 1
            self.close_connection = True
        finally:
            with llm._lock:
                llm.active -= 1

    def complete(self, body: dict) -> None:
        llm = self.llm
        schema = schema_of(body)
        if schema:
            llm.schemas[system_text(body)] = schema
        if body.get("response_format") and not llm.json_schema:
            return self.send({"error": {"code": 400, "message": "response_format is not supported",
                                        "type": "invalid_request_error"}}, 400)
        if body.get("stream") and not llm.stream:
            return self.send({"error": {"code": 400, "message": "stream is not supported"}}, 400)
        words = "".join(_text(m["content"]) for m in body["messages"])
        tokens = int(sum(0.91 if ord(c) > 0x2E7F else 0.26 for c in words)) + 600 * images(body)
        if llm.n_ctx and tokens + 16 > llm.n_ctx:
            return self.send({"error": {
                "code": 400, "type": "exceed_context_size_error", "n_prompt_tokens": tokens, "n_ctx": llm.n_ctx,
                "message": f"the request exceeds the available context size ({llm.n_ctx} tokens), try increasing it"}},
                400)
        known = llm.schemas.get(system_text(body))
        answer = llm.answer_for({**body, "response_format": {"schema": known}} if known and not schema else body)
        if answer.status != 200:
            return self.send({"error": {"code": answer.status, "message": answer.error}}, answer.status)
        if answer.first_s:
            time.sleep(answer.first_s)
        usage = {"prompt_tokens": tokens, "completion_tokens": len(answer.text) // 2, "total_tokens": tokens}
        if not body.get("stream"):
            llm.gate.wait(30)
            return self.send({"id": "x", "object": "chat.completion", "model": llm.model, "usage": usage,
                              "choices": [{"index": 0, "finish_reason": answer.finish,
                                           "message": {"role": "assistant", "content": answer.text}}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.event({"choices": [{"index": 0, "delta": {"role": "assistant", "content": None}, "finish_reason": None}]})
        while not llm.gate.wait(0.05):          # a held call notices when the client leaves
            self.chunk(b": waiting\n\n")
        size = max(1, len(answer.text) // 12)
        for i in range(0, len(answer.text), size):
            if answer.token_s:
                time.sleep(answer.token_s)
            if answer.drop and i:
                self.close_connection = True
                self.connection.close()
                return
            self.event({"choices": [{"index": 0, "delta": {"content": answer.text[i:i + size]},
                                     "finish_reason": None}]})
        self.event({"choices": [{"index": 0, "delta": {}, "finish_reason": answer.finish}]})
        self.event({"choices": [], "usage": usage})
        self.chunk(b"data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def event(self, data: dict) -> None:
        self.chunk(b"data: " + json.dumps({"object": "chat.completion.chunk", "model": self.llm.model, **data},
                                          ensure_ascii=False).encode() + b"\n\n")

    def chunk(self, data: bytes) -> None:
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()
