"""Client for an OpenAI-compatible language model. Error texts never contain its address."""
from __future__ import annotations

import base64
import copy
import http.client
import json
import re
import socket
import ssl
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from ..errors import ApiError, Cancelled
from . import budget

STATUS_S = 30.0
CONNECT_S = 10.0
FIRST_TOKEN = 5             # the first token may take this many idle limits: a long prompt is read before it
MAX_ANSWER = 1 << 20


class Refused(Exception):
    """HTTP 4xx answer that another request form may avoid."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


class Overflow(Exception):
    """The input does not fit; `n_ctx` = size from the error text or 0."""

    def __init__(self, n_ctx: int):
        super().__init__("context")
        self.n_ctx = n_ctx


def find_object(text: str) -> Any:
    """The first complete JSON object in a text; ValueError without one."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    problem = "没有 JSON 对象"
    start = text.find("{")
    decoder = json.JSONDecoder(strict=False)
    tries = 0
    while start >= 0 and tries < 50:
        try:
            value, _ = decoder.raw_decode(text, start)
            if isinstance(value, dict):
                return value
        except (ValueError, RecursionError) as error:
            if not tries:
                problem = str(error)
        tries += 1
        start = text.find("{", start + 1)
    raise ValueError(problem)


def _overflow(text: str) -> int | None:
    """None = another error; else the context size named in the text or 0."""
    if not re.search(r"context|too long|too many tokens|exceed", text, re.I) or not re.search(r"token|context|length", text, re.I):
        return None
    m = re.search(r"\"?n_ctx\"?\D{0,5}(\d{3,7})|context (?:size|length|window)[^\d]{0,40}(\d{3,7})|maximum[^\d]{0,40}(\d{3,7})", text, re.I)
    return int(next(g for g in m.groups() if g)) if m else 0


class Client:
    """One request at a time is made by the prompt worker; `status` may be asked from other threads."""

    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.Lock()
        self._status: dict[str, Any] | None = None
        self._status_at = 0.0
        self.reset()
        app.cfg.on_change(self._changed)

    def _changed(self, keys: set[str]) -> None:
        if any(k.startswith("llm_") for k in keys):
            self.reset()

    def reset(self) -> None:
        with self._lock:
            self._status = None
            self.no_schema = self.no_stream = self.no_template = self.no_usage = False
            self.halved = 0                 # context size learned from an error
            self.image_factor = 1.0
            self.vision: bool | None = None

    # -- transport

    def _connect(self, timeout: float) -> tuple[http.client.HTTPConnection, str]:
        url = str(self.app.cfg.llm_url or "").strip()
        if not url:
            raise ApiError(503, "llm_unset", "還沒設定 AI（語言模型）。請到「系統設定」填入「AI 位址」")
        try:
            parts = urlsplit(url if "://" in url else "http://" + url)
            host, port = parts.hostname or "", parts.port
        except ValueError:
            raise ApiError(502, "llm_error", "語言模型的位址格式不對，請檢查設定", {"retry": False}) from None
        if host.lower() == "localhost":
            host = "127.0.0.1"
        if parts.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=timeout,
                                                                           context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        return conn, re.sub(r"/v1$", "", parts.path.rstrip("/"))

    def _headers(self) -> dict[str, str]:
        out = {"Accept": "application/json, text/event-stream", "Connection": "close"}
        if self.app.cfg.llm_api_key:
            out["Authorization"] = "Bearer " + str(self.app.cfg.llm_api_key)
        return out

    def _get(self, path: str, timeout: float) -> Any:
        conn, base = self._connect(timeout)
        try:
            conn.request("GET", base + path, headers=self._headers())
            answer = conn.getresponse()
            raw = answer.read(MAX_ANSWER)
            if answer.status != 200:
                raise _http_error(answer.status)
            return json.loads(raw)
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise _lost(error) from None
        finally:
            conn.close()

    # -- what is there

    def status(self, fresh: bool = False) -> dict[str, Any]:
        """Answer of GET /api/llm/status; never raises."""
        with self._lock:
            if not fresh and self._status is not None and time.monotonic() - self._status_at < STATUS_S:
                return copy.deepcopy(self._status)
        cfg = self.app.cfg
        out: dict[str, Any] = {"configured": bool(cfg.llm_url), "ok": False, "model": str(cfg.llm_model or ""), "models": [],
                               "n_ctx": 0, "n_ctx_source": "", "vision": self.vision, "json_schema": not self.no_schema,
                               "tier": "too_small", "message": ""}
        try:
            rows = self._get("/v1/models", CONNECT_S)
            rows = [r for r in (rows.get("data") if isinstance(rows, dict) else None) or [] if isinstance(r, dict) and r.get("id")]
            out["models"] = [str(r["id"])[:200] for r in rows][:200]
            out["model"] = out["model"] or (out["models"][0] if out["models"] else "")
            row = next((r for r in rows if r["id"] == out["model"]), rows[0] if len(rows) == 1 else {})
            size = (row.get("meta") or {}).get("n_ctx") if isinstance(row.get("meta"), dict) else None
            out["n_ctx"], out["n_ctx_source"] = self._size(size)
            caps = row.get("capabilities") or (row.get("meta") or {}).get("capabilities") if row else None
            if isinstance(caps, list) and caps and self.vision is None:
                out["vision"] = any(c in ("multimodal", "vision", "image") for c in caps)
            out["tier"] = budget.tier(out["n_ctx"])
            if not out["model"]:
                out["message"] = "語言模型伺服器沒有列出模型，請到「系統設定」填入「AI 模型名稱」"
            elif out["tier"] == "too_small":
                out["message"] = f"AI 可讀長度太短（{out['n_ctx']} tokens），請把語言模型的 context 調到 16K 以上，建議 32K"
            else:
                out["ok"] = True
                if cfg.llm_model and out["models"] and cfg.llm_model not in out["models"]:
                    out["message"] = "設定的模型不在伺服器的清單裡"
                elif out["n_ctx_source"] == "assumed":
                    out["message"] = f"語言模型沒有回報可讀長度，先以 {out['n_ctx']} tokens 計算；可以在「系統設定」填入「AI 可讀長度」"
                elif out["tier"] == "lean":
                    out["message"] = "可讀長度較短，會用精簡的寫作規則"
        except ApiError as error:
            out["message"] = error.message
        with self._lock:
            self._status, self._status_at = copy.deepcopy(out), time.monotonic()
        return out

    def _size(self, reported: Any) -> tuple[int, str]:
        if self.app.cfg.llm_ctx:
            size, source = int(self.app.cfg.llm_ctx), "config"
        elif isinstance(reported, (int, float)) and reported > 0:
            size, source = int(reported), "server"
        else:
            size, source = budget.ASSUMED_CTX, "assumed"
        if self.halved and self.halved < size:
            return self.halved, "error"
        return size, source

    def need(self) -> dict[str, Any]:
        """The status, or ApiError when no text can be written."""
        found = self.status()
        if not found["ok"]:
            found = self.status(fresh=True)
        if not found["configured"]:
            raise ApiError(503, "llm_unset", "還沒設定 AI（語言模型）。請到「系統設定」填入「AI 位址」")
        if not found["ok"]:
            raise ApiError(502, "llm_error", found["message"] or "語言模型無法使用")
        return found

    # -- chat

    def chat(self, messages: list[dict[str, Any]], *, temperature: float, max_tokens: int, cancelled: Callable[[], bool],
             schema: dict | None = None, on_text: Callable[[int], None] | None = None) -> dict[str, Any]:
        """`{text, finish, in, out, ms, images}`. messages: {"role", "parts": [str | (label, jpeg)]}.

        Raises Overflow, Cancelled or ApiError llm_*.
        """
        model = self.need()["model"]
        began = time.monotonic()
        for _ in range(6):
            body: dict[str, Any] = {"model": model, "temperature": temperature, "top_p": 0.95, "max_tokens": int(max_tokens),
                                    "stream": not self.no_stream, "messages": [_message(m) for m in messages]}
            if not self.no_template:
                body["chat_template_kwargs"] = {"enable_thinking": False}
            if body["stream"] and not self.no_usage:
                body["stream_options"] = {"include_usage": True}
            if schema is not None and not self.no_schema:
                body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
            try:
                out = self._send(body, cancelled, on_text)
            except Refused as error:
                size = _overflow(error.text)
                if size is not None:
                    raise Overflow(size) from None
                if not self._simpler(body, error):
                    raise self._refused(error, messages) from None
                continue
            out["ms"] = round((time.monotonic() - began) * 1000)
            out["images"] = sum(1 for m in messages for p in m["parts"] if not isinstance(p, str))
            if out["images"]:
                self.vision = True
                self._learn(messages, out["in"])
            return out
        raise ApiError(502, "llm_error", "語言模型伺服器不接受請求")

    def _refused(self, error: Refused, messages: list[dict[str, Any]]) -> ApiError:
        if re.search(r"image|vision|multimodal|mmproj", error.text, re.I) and any(not isinstance(p, str) for m in messages
                                                                                for p in m["parts"]):
            self.vision = False
            return ApiError(502, "llm_error", "這個語言模型不能看圖片，請改用支援圖片的模型", {"retry": False})
        return ApiError(502, "llm_error", f"語言模型伺服器不接受請求（HTTP {error.status}）", {"retry": False})

    def _simpler(self, body: dict[str, Any], error: Refused) -> bool:
        """Leaves out one optional field after a refusal; False when nothing is left to leave out."""
        text = error.text.lower()
        order = [("response_format", "no_schema", ("response_format", "schema", "grammar")),
                 ("stream_options", "no_usage", ("stream_options", "include_usage")),
                 ("chat_template_kwargs", "no_template", ("chat_template", "enable_thinking")),
                 ("stream", "no_stream", ("stream",))]
        there = [(key, flag, words) for key, flag, words in order if body.get(key)]
        named = [x for x in there if any(w in text for w in x[2])]
        if error.status not in (400, 404, 415, 422, 500, 501) or (not named and error.status in (404, 500)) or not there:
            return False
        if re.search(r"image|vision|multimodal|mmproj", text) and not named:
            return False
        flag = (named or there)[0][1]
        setattr(self, flag, True)
        self.app.log.info(f"llm: server refuses {(named or there)[0][0]}, sent without it from now on")
        return True

    def _learn(self, messages: list[dict[str, Any]], used: int) -> None:
        """Corrects the estimate for pictures with the count of the server."""
        if used <= 0:
            return
        words = sum(budget.text_tokens(p if isinstance(p, str) else p[0]) for m in messages for p in m["parts"])
        guess = sum(budget.image_tokens(p[1]) for m in messages for p in m["parts"] if not isinstance(p, str))
        if guess > 500 and used > words:
            self.image_factor = round(max(0.3, min(4.0, (used - words) / guess)), 2)

    def _send(self, body: dict[str, Any], cancelled: Callable[[], bool], on_text: Callable[[int], None] | None) -> dict[str, Any]:
        tuning = self.app.tuning
        idle, total = float(tuning["llm_idle_s"]), float(tuning["llm_total_s"])
        if cancelled():
            raise Cancelled()
        conn, base = self._connect(CONNECT_S)
        watch = _Watch(conn, cancelled, idle, total)
        try:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8", "replace")
            conn.connect()
            conn.sock.settimeout(total + 5)             # the watchdog ends a silent connection earlier
            watch.start()
            conn.request("POST", base + "/v1/chat/completions", body=data,
                         headers={**self._headers(), "Content-Type": "application/json"})
            answer = conn.getresponse()
            if answer.status != 200:
                text = answer.read(20000).decode("utf-8", "replace")
                if 400 <= answer.status < 500 and answer.status not in (401, 403, 408, 429) or answer.status in (500, 501) \
                        and re.search(r"context|schema|grammar|image|template|not support|mmproj", text, re.I):
                    raise Refused(answer.status, text)
                raise _http_error(answer.status)
            kind = (answer.getheader("Content-Type") or "").lower()
            out = _stream(answer, watch, on_text) if "event-stream" in kind else _whole(answer)
            if watch.why == "cancel" or cancelled():
                raise Cancelled()
            if watch.why:
                raise watch.error()
            return out
        except (OSError, http.client.HTTPException, ValueError, AttributeError) as error:
            # http.client drops its socket object when the watchdog closes it, hence AttributeError
            if watch.why == "cancel":
                raise Cancelled() from None
            if watch.why:
                raise watch.error() from None
            raise _lost(error) from None
        finally:
            watch.stop()
            conn.close()


class _Watch(threading.Thread):
    """Closes the connection on cancel, silence or after the total time, so that a blocked read ends."""

    def __init__(self, conn: http.client.HTTPConnection, cancelled: Callable[[], bool], idle: float, total: float):
        super().__init__(name="llm-watch", daemon=True)
        self._conn, self._cancelled, self._idle = conn, cancelled, idle
        self._sock: Any = None
        self._end = time.monotonic() + total
        self._quiet = time.monotonic() + min(total, idle * FIRST_TOKEN)
        self._done = threading.Event()
        self.why = ""

    def start(self) -> None:
        self._sock = self._conn.sock                    # `Connection: close` detaches it from the connection later
        super().start()

    def alive(self) -> None:
        self._quiet = time.monotonic() + self._idle

    def stop(self) -> None:
        self._done.set()

    def error(self) -> ApiError:
        return ApiError(504, "llm_timeout", "語言模型太久沒有回應，已停止" if self.why == "idle" else "語言模型寫得太久，已停止",
                        {"retry": self.why == "idle"})

    def run(self) -> None:
        while not self._done.wait(0.1):
            now = time.monotonic()
            why = "cancel" if self._cancelled() else "total" if now > self._end else "idle" if now > self._quiet else ""
            if why:
                self.why = why
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except (OSError, AttributeError):
                    pass
                try:
                    # Windows wakes a blocked read only when the handle itself is closed. `detach` makes sure that
                    # nobody closes the same number a second time.
                    socket.close(self._sock.detach())
                except (OSError, AttributeError):
                    pass
                return


def _stream(answer: http.client.HTTPResponse, watch: _Watch, on_text: Callable[[int], None] | None) -> dict[str, Any]:
    pieces: list[str] = []
    size, finish, usage, ended = 0, "", {}, False
    while True:
        line = answer.readline(1 << 20)
        if not line:
            break
        watch.alive()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            ended = True
            break
        event = json.loads(data)
        if event.get("error"):
            text = json.dumps(event["error"])[:2000]
            raise Refused(400, text) if _overflow(text) is not None else ApiError(502, "llm_error", "語言模型回報錯誤")
        usage = event.get("usage") or usage
        for choice in event.get("choices") or []:
            text = (choice.get("delta") or {}).get("content") or ""
            if text:
                pieces.append(text)
                size += len(text)
                if on_text is not None:
                    on_text(size)
            finish = choice.get("finish_reason") or finish
        if size > MAX_ANSWER:
            raise ApiError(502, "llm_error", "語言模型的回答太長")
    if not finish and not ended:
        raise http.client.IncompleteRead(b"")
    return _answer("".join(pieces), finish, usage)


def _whole(answer: http.client.HTTPResponse) -> dict[str, Any]:
    data = json.loads(answer.read(8 * MAX_ANSWER))
    choice = (data.get("choices") or [{}])[0]
    return _answer(str((choice.get("message") or {}).get("content") or ""), choice.get("finish_reason") or "", data.get("usage") or {})


def _answer(text: str, finish: str, usage: dict[str, Any]) -> dict[str, Any]:
    return {"text": text, "finish": finish or "stop", "in": int(usage.get("prompt_tokens") or 0),
            "out": int(usage.get("completion_tokens") or 0)}


def _message(message: dict[str, Any]) -> dict[str, Any]:
    parts = message["parts"]
    if all(isinstance(p, str) for p in parts):
        return {"role": message["role"], "content": "\n".join(parts)}
    content: list[dict[str, Any]] = []
    for part in parts:
        if isinstance(part, str):
            content.append({"type": "text", "text": part})
        else:
            content.append({"type": "text", "text": part[0]})
            content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(part[1]).decode("ascii")}})
    return {"role": message["role"], "content": content}


def _http_error(status: int) -> ApiError:
    if status in (401, 403):
        return ApiError(502, "llm_error", "語言模型伺服器拒絕連線，請檢查 API 金鑰", {"retry": False})
    if status == 404:
        return ApiError(502, "llm_error", "語言模型伺服器沒有這個功能，請檢查位址", {"retry": False})
    return ApiError(502, "llm_error", f"語言模型伺服器回報錯誤（HTTP {status}）", {"retry": status >= 500 or status in (408, 429)})


def _lost(error: BaseException) -> ApiError:
    if isinstance(error, (socket.timeout, TimeoutError)):
        return ApiError(504, "llm_timeout", "連不上語言模型：等待逾時", {"retry": True})
    if isinstance(error, ssl.SSLError):
        return ApiError(502, "llm_error", "語言模型的安全連線（HTTPS）失敗", {"retry": False})
    if isinstance(error, ConnectionRefusedError):
        return ApiError(502, "llm_error", "連不上語言模型：伺服器沒有開啟", {"retry": True})
    if isinstance(error, (ValueError, http.client.HTTPException)):
        return ApiError(502, "llm_error", "語言模型的回答不完整", {"retry": True})
    return ApiError(502, "llm_error", "連不上語言模型", {"retry": True})
