"""ComfyUI on this PC: HTTP client, the one websocket, file transfer and the monitor that composes Status."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import quote, urlencode, urlsplit

from .errors import ApiError, Cancelled

PLUGIN = "/api/feihou_easy_h3"
INPUT_FOLDER = "h3tela"                       # our subfolder of ComfyUI's input
CHUNK = 1 << 20
MAX_JSON = 256 << 20
MAX_MESSAGE = 64 << 20                        # one websocket message
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_STUDIO_FILE = re.compile(r"[\w.-]+\.(?:mp4|jpg)", re.ASCII)
_LOADING_STATES = ("prepare", "assets")


class SubmitError(Exception):
    """`/prompt` did not give a clean yes.

    definite     True = ComfyUI will not run it. False = unknown, look into /queue and /history.
    node_errors  not empty: an output node was refused. The prompt has been cancelled again.
    """

    def __init__(self, definite: bool, message: str, node_errors: dict[str, Any] | None = None, code: str = "comfy_error"):
        super().__init__(message)
        self.definite = definite
        self.message = message
        self.node_errors = node_errors or {}
        self.code = code


@dataclass(frozen=True)
class QueueItem:
    prompt_id: str
    workflow_id: str
    running: bool


@dataclass
class _Answer:
    status: int
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)


def _public(text: str) -> str:
    from .security import public
    return public(str(text))


def error_text(body: bytes) -> str:
    """Readable text of a ComfyUI or plugin error answer."""
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        text = re.sub(r"<[^>]+>", " ", body[:2000].decode("utf-8", "replace"))
        return " ".join(text.split())[:300]
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        parts = [str(error.get("message") or error.get("type") or ""), str(error.get("details") or "")]
        return _public("：".join(p for p in dict.fromkeys(parts) if p))[:900]
    return _public(str(error or (data.get("message") if isinstance(data, dict) else "") or ""))[:900]


def node_errors_text(errors: Any) -> str:
    """One line per refused node: class and reason."""
    lines: list[str] = []
    for node, item in (errors.items() if isinstance(errors, dict) else ()):
        item = item if isinstance(item, dict) else {}
        reasons = "；".join("：".join(str(e.get(k)) for k in ("message", "details") if e.get(k))
                           for e in item.get("errors") or [] if isinstance(e, dict))
        lines.append(f"節點 {node} {item.get('class_type') or ''} {reasons}".strip())
    return _public("\n".join(lines))[:900]


# ---------------------------------------------------------------- websocket client (RFC 6455)

class _Closed(Exception):
    pass


class WebSocket:
    """Client side of one websocket. Text messages only; pings are answered, silence is probed."""

    def __init__(self, url: str, ping_s: float, timeout: float = 10.0):
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        sock = socket.create_connection((parts.hostname, port), timeout=timeout)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if parts.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
            self.sock = sock
            self.ping_s = ping_s
            self._buffer = bytearray()
            self._silent = 0
            self._send_lock = threading.Lock()
            self._handshake(parts.path + ("?" + parts.query if parts.query else ""), f"{parts.hostname}:{port}")
            sock.settimeout(ping_s)
        except BaseException:
            sock.close()
            raise

    def _handshake(self, path: str, host: str) -> None:
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
        while b"\r\n\r\n" not in self._buffer:
            data = self.sock.recv(4096)
            if not data or len(self._buffer) > 65536:
                raise _Closed("handshake")
            self._buffer += data
        head, _, rest = bytes(self._buffer).partition(b"\r\n\r\n")
        self._buffer = bytearray(rest)
        lines = head.decode("latin-1").split("\r\n")
        if not re.match(r"HTTP/1\.1 101\b", lines[0]):
            raise _Closed("handshake: " + lines[0][:80])
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        if headers.get("sec-websocket-accept") != accept:
            raise _Closed("handshake key")

    def _read(self, count: int) -> bytes:
        while len(self._buffer) < count:
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                self._silent += 1
                if self._silent > 3:
                    raise _Closed("no answer") from None
                self._send(0x9, b"h3tela")
                continue
            if not data:
                raise _Closed("connection closed")
            self._silent = 0
            self._buffer += data
        out = bytes(self._buffer[:count])
        del self._buffer[:count]
        return out

    def _send(self, opcode: int, data: bytes) -> None:
        """One masked frame. Only control frames are sent, so the length fits into 7 bits."""
        mask = secrets.token_bytes(4)
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(data[:125]))
        with self._send_lock:
            self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(body)]) + mask + body)

    def messages(self) -> Iterator[str]:
        """Text messages until the connection ends (raises)."""
        kind, parts, size = 0, [], 0
        while True:
            first, second = self._read(2)
            opcode, length = first & 0x0F, second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            if length + size > MAX_MESSAGE:
                raise _Closed("message too large")
            mask = self._read(4) if second & 0x80 else b""
            data = self._read(length)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise _Closed("closed by ComfyUI")
            if opcode == 0x9:
                self._send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                kind, parts, size = opcode, [], 0
            if kind == 0x1:                         # binary previews are of no use here
                parts.append(data)
                size += len(data)
            if first & 0x80:
                if kind == 0x1:
                    yield b"".join(parts).decode("utf-8", "replace")
                kind, parts, size = 0, [], 0

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


# ---------------------------------------------------------------- service

class Comfy:
    def __init__(self, app: Any):
        self.app = app
        self.online = False
        self.client_id = self._client_id()
        self.version = ""
        self.since = int(time.time() * 1000)
        self._subscribers: list[Callable[[str, dict], None]] = []
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ws: WebSocket | None = None
        self._ws_lock = threading.Lock()
        self._timeouts = 0
        self._stage: dict[str, Any] = {}              # last plugin state event: {workflow, state, at}
        self._queue: list[QueueItem] = []
        self._root_ok: dict[str, bool] = {}
        self._ffmpeg: tuple[float, bool] = (0.0, False)
        self._status_lock = threading.Lock()
        self._sent: str = ""
        self.status: dict[str, Any] = self._compose(False)
        app.cfg.on_change(self._changed)

    # -- lifecycle

    def start(self) -> None:
        if self._threads:
            return
        for name, target in (("comfy-ws", self._ws_loop), ("comfy-monitor", self._monitor_loop)):
            thread = threading.Thread(target=target, name=name, daemon=True)
            self._threads.append(thread)
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._drop_ws()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(3)

    def wake(self) -> None:
        """Monitor looks now instead of at the end of its pause."""
        self._wake.set()

    def _changed(self, keys: set[str]) -> None:
        if "comfy_url" in keys:
            self._root_ok.clear()
            self._timeouts = 0
            self._drop_ws()
        self.wake()

    def _client_id(self) -> str:
        """Persistent random id: a second client with the same id would steal the events."""
        path = self.app.store.path("client_id")
        try:
            text = path.read_text("ascii").strip()
            if re.fullmatch(r"[0-9a-f]{32}", text):
                return text
        except (OSError, UnicodeDecodeError):
            pass
        text = uuid.uuid4().hex
        try:
            path.write_text(text, "ascii")
        except OSError as error:
            self.app.log.warn(f"comfy: client id not saved: {error.__class__.__name__}")
        return text

    # -- HTTP

    def _connect(self, timeout: float) -> tuple[http.client.HTTPConnection, str]:
        """A connection and the path prefix. http.client: no proxy, no redirect, no cookies."""
        if not self.app.cfg.comfy_loopback:
            raise ApiError(400, "comfy_remote", "只支援同一台電腦上的 ComfyUI（127.0.0.1 或 localhost）")
        parts = urlsplit(self.app.cfg.comfy_url)
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        return cls(parts.hostname, parts.port, timeout=timeout), parts.path.rstrip("/")

    def _open(self, method: str, path: str, *, body: Any = None, headers: dict[str, str] | None = None,
              timeout: float = 20.0) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        if self._stop.is_set() and method == "GET" and threading.current_thread() in self._threads:
            raise ApiError(503, "stopping", "伺服器正在關閉")
        conn, prefix = self._connect(timeout)
        try:
            conn.request(method, prefix + path, body=body, headers={"Accept": "*/*", **(headers or {})})
            return conn, conn.getresponse()
        except TimeoutError:
            conn.close()
            raise ApiError(504, "comfy_timeout", "ComfyUI 太久沒有回應") from None
        except (OSError, http.client.HTTPException) as error:
            conn.close()
            raise ApiError(503, "comfy_offline", "連不上 ComfyUI，請確認它已經啟動",
                           {"refused": isinstance(error, ConnectionRefusedError)}) from None
        except BaseException:                       # cancelled in the middle of an upload
            conn.close()
            raise

    def _ask(self, method: str, path: str, *, body: Any = None, headers: dict[str, str] | None = None,
             timeout: float = 20.0) -> _Answer:
        conn, resp = self._open(method, path, body=body, headers=headers, timeout=timeout)
        try:
            data = resp.read(MAX_JSON + 1)
            if len(data) > MAX_JSON:
                raise ApiError(502, "comfy_error", "ComfyUI 的回應太大")
            return _Answer(resp.status, data, {k.lower(): v for k, v in resp.getheaders()})
        except TimeoutError:
            raise ApiError(504, "comfy_timeout", "ComfyUI 太久沒有回應") from None
        except (OSError, http.client.HTTPException):
            raise ApiError(503, "comfy_offline", "和 ComfyUI 的連線中斷了") from None
        finally:
            conn.close()

    @staticmethod
    def _json(answer: _Answer) -> Any:
        if answer.status >= 400:
            text = error_text(answer.body)
            raise ApiError(502, "comfy_error", "ComfyUI 回報錯誤" + (f"：{text}" if text else f"（HTTP {answer.status}）"),
                           {"status": answer.status, "raw": text})
        if not answer.body.strip():
            return {}
        try:
            return json.loads(answer.body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise ApiError(502, "comfy_error", "看不懂 ComfyUI 的回應", {"status": answer.status}) from None

    def get(self, path: str, timeout: float = 20.0) -> Any:
        return self._json(self._ask("GET", path, timeout=timeout))

    def post(self, path: str, body: Any, timeout: float = 20.0, headers: dict[str, str] | None = None) -> Any:
        """JSON or raw bytes. The headers that the plugin wants for its own routes are added here."""
        sent = {"Content-Type": "application/json"}
        if "/feihou_easy_h3/tela/" in path:
            sent["X-FeiHou-Tela-Download"] = "1"
        elif "/feihou_easy_h3/production_pack/" in path:
            sent["X-FeiHou-Pack"] = "1"
        sent.update(headers or {})
        data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body if body is not None else {},
                                                                           ensure_ascii=False).encode("utf-8")
        return self._json(self._ask("POST", path, body=data, headers=sent, timeout=timeout))

    def plugin(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        """A Tela route of the plugin; success is `ok:true`, whatever the HTTP status says."""
        data = self.get(PLUGIN + path, timeout) if method == "GET" else self.post(PLUGIN + path, body or {}, timeout)
        if not isinstance(data, dict) or data.get("ok") is not True:
            text = _public(str(data.get("error") or "")) if isinstance(data, dict) else ""
            raise ApiError(502, "comfy_error", "FeiHou Easy H3 外掛回報錯誤" + (f"：{text}" if text else ""), {"raw": text})
        return data

    # -- queue and history

    def submit(self, body: dict[str, Any]) -> None:
        """Posts a prompt. The caller has saved `prompt_id` before. Raises SubmitError."""
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            answer = self._ask("POST", "/prompt", body=data, headers={"Content-Type": "application/json"}, timeout=60)
        except ApiError as error:
            definite = error.code == "comfy_remote" or bool(error.details.get("refused"))
            raise SubmitError(definite, error.message, code=error.code) from None
        try:
            reply = json.loads(answer.body.decode("utf-8")) if answer.body else {}
        except ValueError:
            reply = {}
        reply = reply if isinstance(reply, dict) else {}
        errors = reply.get("node_errors") or {}
        if answer.status == 200:
            if errors:                               # another output node would run without giving a video
                try:
                    self.cancel(str(reply.get("prompt_id") or body.get("prompt_id") or ""))
                except ApiError:
                    pass
                raise SubmitError(True, "ComfyUI 不接受這個工作：" + node_errors_text(errors), errors)
            return
        text = "\n".join(t for t in (error_text(answer.body), node_errors_text(errors)) if t)
        raise SubmitError(answer.status < 500, "ComfyUI 不接受這個工作" + (f"：{text}" if text else f"（HTTP {answer.status}）"),
                          errors)

    @staticmethod
    def _workflow_id(extra: Any) -> str:
        node = extra
        for key in ("extra_pnginfo", "workflow", "id"):
            node = node.get(key) if isinstance(node, dict) else None
        return node if isinstance(node, str) else ""

    def queue(self) -> list[QueueItem]:
        data = self.get("/queue", 10)
        out: list[QueueItem] = []
        for key, running in (("queue_running", True), ("queue_pending", False)):
            for item in data.get(key) or [] if isinstance(data, dict) else []:
                if isinstance(item, list) and len(item) >= 2:
                    out.append(QueueItem(str(item[1]), self._workflow_id(item[3] if len(item) > 3 else None), running))
        self._queue = out
        return out

    def history(self, prompt_id: str) -> dict[str, Any] | None:
        """The history entry of one prompt; None while it waits or runs, or after a restart of ComfyUI."""
        data = self.get("/history/" + quote(str(prompt_id), safe=""), 20)
        item = data.get(prompt_id) if isinstance(data, dict) else None
        return item if isinstance(item, dict) else None

    def find(self, workflow_id: str) -> list[str]:
        """All prompt ids of one of our jobs, in the order they ran; those that did not start come last."""
        try:
            data = self.get("/api/jobs?" + urlencode({"workflow_id": workflow_id}), 20)
            rows = data["jobs"]
        except ApiError as error:
            if error.code != "comfy_error":
                raise
            return self._find_old(workflow_id)
        except (KeyError, TypeError):
            return self._find_old(workflow_id)
        order = {"in_progress": 1, "pending": 2}
        found = [(order.get(str(r.get("status")), 0), r.get("execution_start_time") or 0, r.get("priority") or 0, str(r["id"]))
                 for r in rows if isinstance(r, dict) and r.get("id") and r.get("workflow_id", workflow_id) == workflow_id]
        return list(dict.fromkeys(row[3] for row in sorted(found)))

    def _find_old(self, workflow_id: str) -> list[str]:
        done: list[tuple[int, str]] = []
        history = self.get("/history?max_items=200", 20)
        for prompt_id, item in history.items() if isinstance(history, dict) else ():
            prompt = item.get("prompt") if isinstance(item, dict) else None
            if not isinstance(prompt, list) or len(prompt) < 4 or self._workflow_id(prompt[3]) != workflow_id:
                continue
            times = [m[1].get("timestamp") or 0 for m in (item.get("status") or {}).get("messages") or []
                     if isinstance(m, list) and len(m) > 1 and m[0] == "execution_start" and isinstance(m[1], dict)]
            done.append((times[0] if times else 0, str(prompt_id)))
        rest = sorted((q for q in self.queue() if q.workflow_id == workflow_id), key=lambda q: not q.running)
        return list(dict.fromkeys([p for _, p in sorted(done)] + [q.prompt_id for q in rest]))

    def cancel(self, prompt_id: str) -> bool:
        """Stops exactly this prompt, waiting or running. False = it was neither."""
        if not _UUID.fullmatch(prompt_id):
            raise ApiError(400, "bad_request", "工作編號不正確")
        answer = self._ask("POST", f"/api/jobs/{prompt_id}/cancel", body=b"{}",
                           headers={"Content-Type": "application/json"}, timeout=10)
        if answer.status not in (404, 405):
            return bool(self._json(answer).get("cancelled"))
        # an older ComfyUI: never call /interrupt without the id, it would stop anybody's work
        known = any(q.prompt_id == prompt_id for q in self.queue())
        self.post("/queue", {"delete": [prompt_id]}, 10)
        self.post("/interrupt", {"prompt_id": prompt_id}, 10)
        return known

    # -- files

    def ensure_input(self, asset_id: str, cancelled: Callable[[], bool]) -> str:
        """Makes an asset readable for ComfyUI and returns its name there: `h3tela/<16 hex>.<ext>`."""
        path: Path = self.app.assets.path(asset_id)
        try:
            size = path.stat().st_size
        except OSError:
            raise ApiError(404, "file_gone", "素材檔案已經不在了", {"asset": asset_id}) from None
        name = f"{asset_id[:16]}{path.suffix.lower()}"
        root = self.app.cfg.input_root
        if root is not None and self._root_ok.get(str(root)) is not False:
            try:
                self._copy_input(path, Path(root), name, size, cancelled)
                if str(root) not in self._root_ok:
                    self._root_ok[str(root)] = self._seen(name)
                if self._root_ok[str(root)]:
                    return f"{INPUT_FOLDER}/{name}"
                self.app.log.warn("comfy: input_root is not the input folder of this ComfyUI, files are uploaded instead")
            except OSError as error:
                self.app.log.warn(f"comfy: copy into input failed ({error.__class__.__name__}), trying the upload")
        if not self._seen(name):
            self._upload(path, name, size, cancelled)
        return f"{INPUT_FOLDER}/{name}"

    def _copy_input(self, source: Path, root: Path, name: str, size: int, cancelled: Callable[[], bool]) -> None:
        folder = root / INPUT_FOLDER
        target = folder / name
        if target.is_file() and target.stat().st_size == size:
            return
        from .store import ensure_space, retry
        folder.mkdir(parents=True, exist_ok=True)
        ensure_space(self.app, folder, size)
        part = folder / f"{name}.{secrets.token_hex(4)}.part"
        try:
            with open(source, "rb") as reader, open(part, "wb") as writer:
                while chunk := reader.read(CHUNK):
                    if cancelled():
                        raise Cancelled()
                    writer.write(chunk)
            retry(lambda: os.replace(part, target))
        finally:
            part.unlink(missing_ok=True)

    def _seen(self, name: str) -> bool:
        """Does ComfyUI itself find this input file?"""
        query = urlencode({"filename": name, "subfolder": INPUT_FOLDER, "type": "input"})
        answer = self._ask("GET", "/view?" + query, headers={"Range": "bytes=0-0"}, timeout=20)
        return answer.status in (200, 206)

    def _upload(self, path: Path, name: str, size: int, cancelled: Callable[[], bool]) -> None:
        """Streams the file as multipart/form-data. The field is called `image` for every kind of file."""
        mark = "h3tela" + secrets.token_hex(12)
        head = "".join(f"--{mark}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n"
                       for k, v in (("type", "input"), ("subfolder", INPUT_FOLDER), ("overwrite", "true")))
        head += (f"--{mark}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
                 "Content-Type: application/octet-stream\r\n\r\n")
        tail = f"\r\n--{mark}--\r\n"

        def chunks() -> Iterator[bytes]:
            yield head.encode("ascii")
            with open(path, "rb") as reader:
                while chunk := reader.read(CHUNK):
                    if cancelled():
                        raise Cancelled()
                    yield chunk
            yield tail.encode("ascii")

        too_big = ApiError(413, "too_large", "這個檔案超過 ComfyUI 的上傳上限。請在設定填好 input_root（ComfyUI 的 input 資料夾），"
                                             "就會直接複製，不受限制", {"size": size})
        try:
            answer = self._ask("POST", "/upload/image", body=chunks(), timeout=600, headers={
                "Content-Type": f"multipart/form-data; boundary={mark}", "Content-Length": str(len(head) + size + len(tail))})
        except ApiError as error:
            # ComfyUI hangs up in the middle of a body that is too long
            raise too_big if error.code == "comfy_offline" and size > 100 << 20 and self._alive() else error
        if answer.status == 413:
            raise too_big
        reply = self._json(answer)
        if reply.get("name") != name or str(reply.get("subfolder") or "").replace("\\", "/").strip("/") != INPUT_FOLDER:
            raise ApiError(502, "comfy_error", "ComfyUI 把上傳的素材存成了別的名稱")

    def _alive(self) -> bool:
        try:
            return self._ask("GET", "/system_stats", timeout=5).status == 200
        except ApiError:
            return False

    def fetch(self, file: dict[str, Any], limit: int = 1 << 30) -> Iterator[bytes]:
        """Bytes of a result file {filename, subfolder, type}. Errors are raised at once, not at the first chunk."""
        name = str(file.get("filename") or "")
        kind = str(file.get("type") or "output")
        if kind == "studio":
            if not _STUDIO_FILE.fullmatch(name):
                raise ApiError(400, "bad_path", "檔案名稱不正確")
            path = f"{PLUGIN}/tela/studio/preview/{quote(name, safe='')}"
        else:
            if kind not in ("input", "output", "temp") or not name:
                raise ApiError(400, "bad_path", "檔案名稱不正確")
            path = "/view?" + urlencode({"filename": name, "subfolder": str(file.get("subfolder") or ""), "type": kind})
        conn, resp = self._open("GET", path, timeout=60)
        if resp.status != 200:
            conn.close()
            if resp.status == 404:
                raise ApiError(404, "file_gone", "ComfyUI 已經沒有這個檔案")
            raise ApiError(502, "comfy_error", f"ComfyUI 不給這個檔案（HTTP {resp.status}）")
        if (resp.length or 0) > limit:
            conn.close()
            raise ApiError(502, "comfy_error", "檔案太大")
        return self._chunks(conn, resp, limit)

    @staticmethod
    def _chunks(conn: http.client.HTTPConnection, resp: http.client.HTTPResponse, limit: int) -> Iterator[bytes]:
        total = 0
        expected = resp.length
        try:
            while chunk := resp.read(CHUNK):
                total += len(chunk)
                if total > limit:
                    raise ApiError(502, "comfy_error", "檔案太大")
                yield chunk
            if expected is not None and total != expected:
                raise ApiError(503, "comfy_offline", "檔案傳到一半中斷了")
        except TimeoutError:
            raise ApiError(504, "comfy_timeout", "ComfyUI 太久沒有回應") from None
        except (OSError, http.client.HTTPException):
            raise ApiError(503, "comfy_offline", "和 ComfyUI 的連線中斷了") from None
        finally:
            conn.close()

    # -- websocket

    def subscribe(self, fn: Callable[[str, dict], None]) -> None:
        """fn(type, data) for every text event, plus ws_open and ws_closed. Called in the websocket thread."""
        self._subscribers.append(fn)

    def _emit(self, kind: str, data: dict[str, Any]) -> None:
        for fn in list(self._subscribers):
            try:
                fn(kind, data)
            except Exception:
                self.app.log.exception(f"comfy: subscriber failed on {kind}")

    def _drop_ws(self) -> None:
        with self._ws_lock:
            ws, self._ws = self._ws, None
        if ws is not None:
            ws.close()

    def _ws_loop(self) -> None:
        failed = False
        while not self._stop.is_set():
            opened = False
            try:
                if not self.app.cfg.comfy_loopback:
                    raise _Closed("not a loopback address")
                ws = WebSocket(self.app.cfg.comfy_url.rstrip("/") + "/ws?clientId=" + self.client_id,
                               self.app.tuning["ws_ping_s"])
                with self._ws_lock:
                    if self._stop.is_set():
                        ws.close()
                        return
                    self._ws = ws
                opened, failed = True, False
                self.app.log.info("comfy: websocket open")
                self._emit("ws_open", {})
                self.wake()
                for text in ws.messages():
                    self._message(text)
            except (_Closed, OSError, ValueError) as error:
                if not self._stop.is_set() and (opened or not failed):
                    self.app.log.info(f"comfy: websocket closed ({error.__class__.__name__}: {str(error)[:80]})")
                failed = True
            except Exception:
                self.app.log.exception("comfy: websocket worker")
            finally:
                self._drop_ws()
                if opened:
                    self._emit("ws_closed", {})
                    self.wake()
            self._stop.wait(self.app.tuning["ws_retry_s"])

    def _message(self, text: str) -> None:
        try:
            message = json.loads(text)
            kind, data = message["type"], message.get("data")
        except (ValueError, KeyError, TypeError, RecursionError):
            return
        data = data if isinstance(data, dict) else {}
        if kind == "feihou_tela_studio_state":
            self._stage = {"workflow": data.get("workflow"), "state": data.get("state"), "at": time.monotonic()}
        elif kind in ("execution_success", "execution_error", "execution_interrupted"):
            self._stage = {}
            self.wake()
        if isinstance(kind, str):
            self._emit(kind, data)

    # -- monitor

    def _monitor_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:
                self.app.log.exception("comfy: monitor")
            if self._stop.is_set():
                return
            busy = bool(self._queue) or self._active("jobs") > 0 or self._downloading()
            self._wake.wait(self.app.tuning["monitor_active_s" if busy and self.online else "monitor_idle_s"])
            self._wake.clear()

    def _stats(self) -> Any:
        """`/system_stats`; one lost connection says nothing while the websocket is still up."""
        try:
            return self.get("/system_stats", 5)
        except ApiError as error:
            if error.code != "comfy_offline" or self._ws is None or not self.online or self._stop.wait(0.2):
                raise
        return self.get("/system_stats", 5)

    def check(self) -> dict[str, Any]:
        """One look at ComfyUI; also used by 測試連線 and 重新檢查."""
        came_back = False
        try:
            data = self._stats()
            system = data.get("system") if isinstance(data, dict) else None
            if not isinstance(system, dict):
                raise ApiError(502, "comfy_error", "這個位址不是 ComfyUI")
            self.version = str(system.get("comfyui_version") or "")
            self._timeouts = 0
            came_back = not self.online
            self._set_online(True)
        except ApiError as error:
            # while weights load ComfyUI can be deaf for some seconds
            self._timeouts += 1
            if error.code != "comfy_timeout" or self._timeouts >= 3 or not self.online:
                self._set_online(False)
        if self.online:
            try:
                self.queue()
            except ApiError:
                pass
            engine = getattr(self.app, "engine", None)
            if engine is not None:
                engine.poll()
        else:
            self._queue = []
        self.publish()
        catalog = getattr(self.app, "catalog", None)
        if self.online and catalog is not None and (came_back or catalog.offline):
            try:
                catalog.refresh()
            except ApiError as error:
                self.app.log.warn(f"catalog: {error.code}")
            self.publish()
        return self.status

    def _set_online(self, online: bool) -> None:
        if online != self.online:
            self.online = online
            self.since = int(time.time() * 1000)
            self.app.log.info("comfy: online" if online else "comfy: offline")

    def _active(self, name: str) -> int:
        service = getattr(self.app, name, None)
        try:
            return int(service.active()) if service is not None else 0
        except Exception:
            return 0

    def _downloading(self) -> bool:
        engine = getattr(self.app, "engine", None)
        return bool(engine is not None and engine.download())

    def _ours(self, workflow_id: str) -> bool:
        jobs = getattr(self.app, "jobs", None)
        if jobs is None or not _UUID.fullmatch(workflow_id or ""):
            return False
        try:
            return bool(jobs.get(workflow_id))
        except Exception:
            return False

    def _loading(self) -> bool:
        """Weights are being loaded (T9): the plugin has handed over the files, tela does not work yet."""
        stage = self._stage
        return bool(stage.get("state") in _LOADING_STATES and any(q.running for q in self._queue)
                    and time.monotonic() - stage["at"] >= self.app.tuning["loading_quiet_s"])

    def _has_ffmpeg(self) -> bool:
        at, value = self._ffmpeg
        if not at or time.monotonic() - at > 60:
            value = self.app.cfg.ffmpeg is not None
            if not value:
                try:
                    from . import ff
                    ff.tools(self.app)
                    value = True
                except (ImportError, ApiError):
                    value = False
            self._ffmpeg = (time.monotonic(), value)
        return value

    def _compose(self, running: bool = True) -> dict[str, Any]:
        """The Status of architecture section 6. `running` False: other services do not exist yet."""
        app, cfg = self.app, self.app.cfg
        engine = getattr(app, "engine", None) if running else None
        catalog = getattr(app, "catalog", None) if running else None
        gate = getattr(app, "gate", None) if running else None
        gpu = None
        if gate is not None:
            try:
                gpu = gate.gpu()
            except Exception:
                app.log.exception("comfy: gpu")
        return {
            "comfy": {"online": self.online, "version": self.version, "since": self.since,
                      "foreign": sum(not self._ours(q.workflow_id) for q in self._queue)},
            "plugin": engine.plugin_info() if engine is not None else {"ok": False, "version": ""},
            "tela": engine.summary(self.online, self._loading()) if engine is not None else
            {"state": "unknown", "version": "", "source": "", "update": False, "error": "", "job": None},
            "gpu": gpu, "llm": {"configured": bool(cfg.llm_url)},
            "catalog": {"ts": catalog.ts if catalog is not None else 0,
                        "offline": catalog.offline if catalog is not None else True},
            "roots": {"media": cfg.media_root is not None, "input": cfg.input_root is not None,
                      "ffmpeg": self._has_ffmpeg() if running else cfg.ffmpeg is not None},
            "active": {"jobs": self._active("jobs") if running else 0, "prompts": self._active("prompts") if running else 0},
        }

    def publish(self) -> None:
        """Composes Status and tells the pages when something changed (GPU memory in steps of 200 MB)."""
        status = self._compose()
        gpu = status["gpu"]
        seen = json.dumps({**status, "gpu": [gpu["used_mb"] // 200, gpu["total_mb"]] if gpu else None}, sort_keys=True)
        with self._status_lock:
            self.status = status
            changed, self._sent = seen != self._sent, seen
        if changed:
            self.app.bus.publish("status", status, "status")


def create(app: Any) -> Comfy:
    return Comfy(app)
