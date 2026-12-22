"""HTTP server: routing, limits, error envelope, files with Range. ARCHITECTURE.md section 5."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterable, Mapping
from urllib.parse import parse_qsl, quote, unquote_to_bytes

from . import VERSION
from .errors import ApiError, Cancelled
from .security import check_write, host_allowed, inside, is_local, is_loopback, local_only_error, public
from .store import dumps

MAX_BODY = 8 * 1024 * 1024
MAX_CONNECTIONS = 200
IDLE_S = 65.0
BODY_IDLE_S = 60.0
CHUNK = 256 * 1024
DRAIN = 1024 * 1024             # unread bodies up to this size are read so that the connection can stay
LINGER_S = 5.0
MAX_DEPTH = 100                 # nested lists and objects in a body; copying a deeper one ends in a RecursionError

MIME = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".webm": "video/webm",
    ".m4v": "video/x-m4v", ".avi": "video/x-msvideo",
    ".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
    ".aac": "audio/aac",
    ".zip": "application/zip",
}
STATIC_EXT = (".html", ".js", ".css", ".svg", ".png", ".ico")
PAGE_CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; frame-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'self'")
FILE_CSP = "sandbox; default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'"
CACHE = {"no-cache": "no-cache", "immutable": "private, max-age=31536000, immutable", "no-store": "no-store"}
# answers that may name a file of this PC; other clients get them without absolute paths
PRIVATE = ("/api/status", "/api/jobs", "/api/history", "/api/tasks", "/api/prompt/jobs", "/api/engine",
           "/api/packs", "/api/about", "/api/comfy")
QUIET = ("/api/drafts/", "/api/preflight", "/api/prompt/check", "/api/md/plan")


def mime_for(name: str) -> str:
    """Fixed table; never the Windows registry."""
    return MIME.get(os.path.splitext(name)[1].lower(), "application/octet-stream")


def disposition(name: str) -> str:
    """Content-Disposition value for a download with any file name."""
    name = re.sub(r"[\x00-\x1f\x7f\\/:*?\"<>|]", "_", name).strip(" .") or "download"
    plain = re.sub(r"[^A-Za-z0-9._ ()-]", "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def open_shared(path: Path) -> BinaryIO:
    """Opens for reading without blocking a rename or delete (Windows blocks both otherwise)."""
    if os.name == "nt":
        import _winapi
        import msvcrt

        handle = _winapi.CreateFile(str(path), 0x80000000, 7, 0, 3, 0x80, 0)     # GENERIC_READ, share all, OPEN_EXISTING
        return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")
    return open(path, "rb")


# ---------------------------------------------------------------- request and response

class Request:
    """What a handler sees of one HTTP request."""

    def __init__(self, method: str, path: str, *, query: dict[str, str] | None = None,
                 params: dict[str, str] | None = None, headers: Mapping[str, str] | None = None,
                 peer: str = "127.0.0.1", local: bool = True, body: BinaryIO | None = None,
                 length: int | None = None, before_read: Callable[[], None] | None = None):
        self.method = method
        self.path = path
        self.query = query or {}
        self.params = params or {}
        self.headers: Mapping[str, str] = headers if headers is not None else {}
        self.peer = peer
        self.local = local
        self.left = length or 0                 # bytes of the body not read yet
        self._length = length
        self._body = body
        self._before_read = before_read

    @property
    def length(self) -> int:
        if self._length is None:
            raise ApiError(411, "length_required", "上傳需要 Content-Length")
        return self._length

    def read(self, n: int) -> bytes:
        """At most n bytes of the raw body, b"" at its end. A broken upload raises."""
        if self.left <= 0 or n <= 0 or self._body is None:
            return b""
        if self._before_read is not None:
            self._before_read()
            self._before_read = None
        try:
            data = self._body.read1(min(n, self.left)) if hasattr(self._body, "read1") else self._body.read(min(n, self.left))
        except (TimeoutError, ConnectionError, OSError):
            data = b""
        if not data:
            self.left = -1                      # the stream is unusable
            raise ApiError(400, "bad_request", "上傳中斷，請再試一次")
        self.left -= len(data)
        return data

    def json(self) -> dict:
        """The body as an object. 400 bad_json for anything else, 413 above 8 MiB."""
        if (self._length or 0) > MAX_BODY:
            raise too_large(MAX_BODY)
        parts = []
        while self.left > 0:
            parts.append(self.read(self.left))
        try:
            value = json.loads(b"".join(parts).decode("utf-8"), parse_constant=_no_constant, parse_float=_finite,
                               parse_int=_whole)
        except (ValueError, RecursionError):
            raise ApiError(400, "bad_json", "請求內容不是正確的 JSON") from None
        if _too_deep(value):
            raise ApiError(400, "bad_json", f"請求內容的層數太多，上限 {MAX_DEPTH} 層")
        if not isinstance(value, dict):
            raise ApiError(400, "bad_json", "請求內容必須是 JSON 物件")
        return value


def _no_constant(text: str) -> Any:
    raise ValueError(text)


def _finite(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError(text)
    return value


def _whole(text: str) -> int:
    if len(text) > 300:                         # float() and math.isfinite() fail above 1e308
        raise ValueError("number too large")
    return int(text)


def _too_deep(value: Any) -> bool:
    level = [value]
    for _ in range(MAX_DEPTH + 1):
        level = [child for box in level if isinstance(box, (dict, list))
                 for child in (box.values() if isinstance(box, dict) else box)]
        if not level:
            return False
    return True


def too_large(limit: int) -> ApiError:
    return ApiError(413, "too_large", f"內容太大，上限 {limit / 2**20:.0f} MB", {"limit": limit})


class Response:
    """Made with the static methods; a handler may also return a dict or (status, dict)."""

    def __init__(self, status: int = 200, headers: dict[str, str] | None = None):
        self.status = status
        self.headers = dict(headers or {})
        self.body = b""
        self.obj: Any = None
        self.kind = "data"
        self.path: Path | None = None
        self.cap = 0
        self.chunks: Iterable[bytes] = ()

    @staticmethod
    def json(obj: Any, status: int = 200) -> "Response":
        res = Response(status, {"Content-Type": MIME[".json"], "Cache-Control": "no-store"})
        res.kind, res.obj = "json", obj
        return res

    @staticmethod
    def empty(status: int = 204) -> "Response":
        return Response(status, {"Cache-Control": "no-store"})

    @staticmethod
    def file(path: Path, *, mime: str | None = None, download: str | None = None, cache: str = "no-cache",
             cap: int = 0, headers: dict[str, str] | None = None) -> "Response":
        """Range, HEAD and ETag. `cap` = most bytes for a Range without an end."""
        res = Response(200, {"Content-Type": mime or mime_for(Path(path).name), "Cache-Control": CACHE.get(cache, cache),
                             "Accept-Ranges": "bytes"})
        if download:
            res.headers["Content-Disposition"] = disposition(download)
        res.headers.update(headers or {})
        res.kind, res.path, res.cap = "file", Path(path), cap
        return res

    @staticmethod
    def data(body: bytes, mime: str, *, cache: str = "no-store", headers: dict[str, str] | None = None) -> "Response":
        res = Response(200, {"Content-Type": mime, "Cache-Control": CACHE.get(cache, cache), **(headers or {})})
        res.body = body
        return res

    @staticmethod
    def stream(chunks: Iterable[bytes], *, status: int, headers: dict[str, str]) -> "Response":
        """Without Content-Length in `headers` the body is sent chunked."""
        res = Response(status, headers)
        res.kind, res.chunks = "stream", chunks
        return res


# ---------------------------------------------------------------- routes

class Router:
    """Patterns: `{x}` = one path segment, `{path*}` = the rest. Literal segments win over parameters."""

    def __init__(self, app: Any):
        self.app = app
        self._routes: list[tuple[tuple[str, ...], str, Callable[[Request], Any], bool, bool]] = []

    def add(self, method: str, pattern: str, handler: Callable[[Request], Any], *, local: bool = False,
            raw: bool = False) -> None:
        method = method.upper()
        parts = tuple(pattern.strip("/").split("/"))
        if any(r[0] == parts and r[1] == method for r in self._routes):
            self.app.log.error(f"route registered twice, the first one counts: {method} {pattern}")
            return
        self._routes.append((parts, method, handler, local, raw))
        self._routes.sort(key=lambda r: [2 if p.endswith("*}") else 1 if p.startswith("{") else 0 for p in r[0]])

    def find(self, method: str, segments: list[str]) -> tuple[Callable[[Request], Any], dict[str, str], bool, bool]:
        """(handler, params, local, raw). HEAD uses the GET route when it has none of its own."""
        allowed: set[str] = set()
        head: tuple[Callable[[Request], Any], dict[str, str], bool, bool] | None = None
        for parts, verb, handler, local, raw in self._routes:
            params = _match(parts, segments)
            if params is None:
                continue
            if verb == method:
                return handler, params, local, raw
            if method == "HEAD" and verb == "GET" and head is None:
                head = (handler, params, local, raw)
            allowed.add(verb)
        if head is not None:
            return head
        if allowed:
            raise ApiError(405, "method", "這個網址不支援此操作", {"allow": sorted(allowed)})
        raise ApiError(404, "no_route", "沒有這個功能網址")


def _match(parts: tuple[str, ...], segments: list[str]) -> dict[str, str] | None:
    params: dict[str, str] = {}
    for n, part in enumerate(parts):
        if part.startswith("{") and part.endswith("*}"):
            if n >= len(segments):
                return None
            params[part[1:-2]] = "/".join(segments[n:])
            return params
        if n >= len(segments):
            return None
        if part.startswith("{"):
            if not segments[n]:
                return None
            params[part[1:-1]] = segments[n]
        elif part != segments[n]:
            return None
    return params if len(parts) == len(segments) else None


# ---------------------------------------------------------------- handler

class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_S
    disable_nagle_algorithm = True
    server: "_Server"

    def version_string(self) -> str:
        return "H3StoryboardTela"

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def __getattr__(self, name: str) -> Any:
        if name.startswith("do_"):              # every method ends in our own error envelope
            return self._serve
        raise AttributeError(name)

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionError, TimeoutError, OSError, ValueError):
            self.close_connection = True

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Called by the base class for requests it cannot parse."""
        self.close_connection = True
        self._sent = False
        self._request = None
        if not hasattr(self, "request_version") or self.request_version == "HTTP/0.9":
            self.request_version = "HTTP/1.1"
        self._error(ApiError(code, "bad_request", "無法解析的 HTTP 請求"))

    # -- one request

    def _serve(self) -> None:
        app = self.server.app
        started = time.monotonic()
        self._sent = False
        self._status = 0
        self._request: Request | None = None
        if self.request_version == "HTTP/0.9":    # the base class would build no header lines for it
            self.request_version = "HTTP/1.0"
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        self.server.busy(self.connection, True)
        try:
            try:
                result = self._dispatch(app, path)
                self._reply(result)
            except ApiError as error:
                self._error(error)
            except Cancelled:
                self._error(ApiError(503, "stopping", "工作已停止"))
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception:
                app.log.exception(f"{self.command} {path[:200]} failed")
                self._error(ApiError(500, "internal", "伺服器內部錯誤，詳細內容在記錄檔"))
        except (ConnectionError, TimeoutError, OSError):
            self.close_connection = True
        finally:
            self.server.busy(self.connection, False)
        if app.stopping:
            self.close_connection = True
        change = self.command not in ("GET", "HEAD", "OPTIONS") and not path.startswith(QUIET)
        if path.startswith("/api/") and (change or self._status >= 500):
            app.log.info(f"{self.command} {path[:200]} {self._status} {1000 * (time.monotonic() - started):.0f} ms")

    def _dispatch(self, app: Any, path: str) -> Any:
        length = self._length()
        peer = str(self.client_address[0])
        local = is_local(app.cfg, peer, self.headers)
        request = Request(self.command, path, headers=self.headers, peer=peer, local=local, body=self.rfile, length=length,
                          before_read=lambda: self.connection.settimeout(BODY_IDLE_S))
        self._request = request
        if len(self.headers.get_all("Host") or []) != 1 or not host_allowed(app.cfg, self.server.bind_host, self.headers.get("Host")):
            raise ApiError(421, "bad_host", "不接受這個主機名稱；公開名稱要先寫進 config.json 的 allowed_hosts")
        if self.command == "OPTIONS":
            raise ApiError(403, "cross_site", "不允許跨網站存取")
        if self.command not in ("GET", "HEAD"):
            check_write(self.headers)
        if app.stopping:
            raise ApiError(503, "stopping", "伺服器正在關閉")
        if not path.startswith("/"):
            raise ApiError(404, "no_route", "沒有這個功能網址")
        try:
            segments = [unquote_to_bytes(s).decode("utf-8") for s in path[1:].split("/")]
            query = dict(parse_qsl(self.path.split("?", 1)[1] if "?" in self.path else "", keep_blank_values=True,
                                   errors="strict", max_num_fields=100))
        except ValueError:
            raise ApiError(400, "bad_path", "網址編碼不正確") from None
        if any("\x00" in s for s in segments):
            raise ApiError(400, "bad_path", "網址編碼不正確")
        request.query = query
        if segments[0] != "api":
            return self._static(app, segments)
        handler, request.params, only_local, raw = app.router.find(self.command, segments)
        if only_local and not local:
            raise local_only_error(app.cfg, peer, self.headers)
        if not raw and (length or 0) > MAX_BODY:
            raise too_large(MAX_BODY)
        return handler(request)

    def _length(self) -> int | None:
        """Content-Length; anything ambiguous closes the connection."""
        values = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            raise ApiError(411, "length_required", "不支援分塊上傳，需要 Content-Length")
        if not values:
            return None
        if len(set(values)) != 1 or not re.fullmatch(r"[0-9]{1,15}", values[0].strip()):
            self.close_connection = True
            raise ApiError(400, "bad_request", "Content-Length 不正確")
        return int(values[0])

    def _static(self, app: Any, segments: list[str]) -> Any:
        if self.command not in ("GET", "HEAD"):
            raise ApiError(405, "method", "這個網址不支援此操作", {"allow": ["GET", "HEAD"]})
        root = app.repo / "static"
        if segments in ([""], ["index.html"]):
            try:
                page = (root / "index.html").read_text(encoding="utf-8")
            except OSError:
                raise ApiError(404, "not_found", "缺少網頁檔案 static/index.html，請重新下載本專案") from None
            body = page.replace("{{VERSION}}", VERSION).encode("utf-8")
            tag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
            headers = {"ETag": tag, "Content-Security-Policy": PAGE_CSP}
            if _tag_matches(self.headers.get("If-None-Match"), tag):
                res = Response.empty(304)
                res.headers.update(headers, **{"Cache-Control": "no-cache"})
                return res
            return Response.data(body, MIME[".html"], cache="no-cache", headers=headers)
        if segments[0] == "static" and len(segments) > 1 and segments[-1].lower().endswith(STATIC_EXT):
            path = inside(root, "/".join(segments[1:]))
            if path.is_file():
                return Response.file(path, headers={"Content-Security-Policy": PAGE_CSP})
        raise ApiError(404, "not_found", "找不到這個檔案")

    # -- answers

    def _error(self, error: ApiError, headers: dict[str, str] | None = None) -> None:
        if self._sent:                          # too late for an answer; the client sees a broken transfer
            self.close_connection = True
            return
        request = self._request
        envelope = error.envelope()
        res = Response.json(envelope if request is not None and request.local else public(envelope), error.status)
        if error.code == "method" and error.details.get("allow"):
            res.headers["Allow"] = ", ".join(error.details["allow"])
        res.headers.update(headers or {})
        self._reply(res)

    def _reply(self, result: Any) -> None:
        if not isinstance(result, Response):
            if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], int):
                result = Response.json(result[1], result[0])
            else:
                result = Response.json({} if result is None else result)
        if result.kind == "json":
            obj, request = result.obj, self._request
            if request is not None and not request.local and request.path.startswith(PRIVATE):
                obj = public(obj)
            result.body = dumps(obj)
        if result.kind == "file":
            self._file(result)
        elif result.kind == "stream":
            self._stream(result)
        else:
            if result.status not in (204, 304):
                result.headers["Content-Length"] = str(len(result.body))
            self._head(result.status, result.headers, b"" if self.command == "HEAD" else result.body)
        self._finish_body()

    def _head(self, status: int, headers: dict[str, str], body: bytes = b"") -> None:
        request = self._request
        if request is not None and request.left > 0:
            self._drain(request, DRAIN, 2.0)
        if request is not None and request.left != 0:
            self.close_connection = True
        self._sent = True
        self._status = status
        self.send_response_only(status)
        self.send_header("Date", self.date_time_string())
        base = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
        for name, value in {**base, **headers}.items():
            self.send_header(name, re.sub(r"[\r\n]", " ", str(value)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self._headers_buffer.append(b"\r\n")
        data = b"".join(self._headers_buffer)
        self._headers_buffer = []
        self.connection.settimeout(BODY_IDLE_S)
        self.wfile.write(data + body if len(body) <= CHUNK else data)
        if len(body) > CHUNK:
            for start in range(0, len(body), CHUNK):
                self.wfile.write(body[start:start + CHUNK])
        self.connection.settimeout(IDLE_S)

    def _drain(self, request: Request, limit: int, seconds: float) -> None:
        """Reads the rest of a small body, so that the next request on this connection is understood."""
        if request.left > limit:
            return
        end = time.monotonic() + seconds
        try:
            while request.left > 0 and time.monotonic() < end:
                self.connection.settimeout(max(0.05, end - time.monotonic()))
                data = self.rfile.read1(min(CHUNK, request.left))
                if not data:
                    request.left = -1
                    break
                request.left -= len(data)
        except OSError:
            request.left = -1

    def _finish_body(self) -> None:
        """Closing with unread bytes would reset the connection before the client sees our answer."""
        request = self._request
        if request is None or request.left <= 0:
            return
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_WR)
        except OSError:
            return
        self._drain(request, request.left, LINGER_S)

    def _stream(self, res: Response) -> None:
        chunked = "Content-Length" not in res.headers and self.request_version != "HTTP/1.0"
        if chunked:
            res.headers["Transfer-Encoding"] = "chunked"
        elif "Content-Length" not in res.headers:
            self.close_connection = True
        try:
            self._head(res.status, res.headers)
            if self.command == "HEAD":
                return
            self.connection.settimeout(BODY_IDLE_S)
            for chunk in res.chunks:
                if chunk:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk) if chunked else chunk)
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
        except BaseException:
            self.close_connection = True
            raise
        finally:
            close = getattr(res.chunks, "close", None)
            if close is not None:
                close()

    def _file(self, res: Response) -> None:
        assert res.path is not None
        try:
            file = open_shared(res.path)
        except (FileNotFoundError, NotADirectoryError):
            raise ApiError(404, "file_gone", "檔案已經不在了") from None
        except PermissionError:
            if res.path.is_dir():
                raise ApiError(404, "not_found", "找不到這個檔案") from None
            raise ApiError(409, "busy", "檔案正被其他程式使用，請稍後再試") from None
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.EINVAL, errno.ENAMETOOLONG):
                raise ApiError(404, "file_gone", "檔案已經不在了") from None
            raise
        with file:
            info = os.fstat(file.fileno())
            size = info.st_size
            tag = f'"{size:x}-{info.st_mtime_ns:x}"'
            if self._request is not None and self._request.path.startswith("/api/"):
                res.headers.setdefault("Content-Security-Policy", FILE_CSP)
            res.headers["ETag"] = tag
            wanted = self.headers.get("Range")
            if _tag_matches(self.headers.get("If-None-Match"), tag):
                res.headers.pop("Content-Type", None)
                self._head(304, res.headers)
                return
            if self.headers.get("If-Range") not in (None, tag):
                wanted = None
            part = _range(wanted, size, res.cap)
            if part == "bad":
                self._error(ApiError(416, "range", "要求的檔案範圍不存在"), {"Content-Range": f"bytes */{size}"})
                return
            start, end = part if isinstance(part, tuple) else (0, size - 1)
            status = res.status
            if isinstance(part, tuple):
                status = 206
                res.headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            res.headers["Content-Length"] = str(end - start + 1)
            self._head(status, res.headers)
            if self.command == "HEAD":
                return
            file.seek(start)
            left = end - start + 1
            self.connection.settimeout(BODY_IDLE_S)
            while left > 0:
                data = file.read(min(CHUNK, left))
                if not data:                    # the file became shorter
                    self.close_connection = True
                    return
                self.wfile.write(data)
                left -= len(data)
            self.connection.settimeout(IDLE_S)


def _tag_matches(header: str | None, tag: str) -> bool:
    if not header:
        return False
    return any(t.strip().removeprefix("W/") in (tag, "*") for t in header.split(","))


def _range(header: str | None, size: int, cap: int) -> tuple[int, int] | str | None:
    """(first, last), None = whole file, "bad" = 416. Several ranges are answered with the whole file."""
    match = re.fullmatch(r"\s*bytes\s*=\s*([0-9]{0,18})\s*-\s*([0-9]{0,18})\s*", header or "")
    if not match or match.group(1) == match.group(2) == "":
        return None
    first, last = match.groups()
    if first == "":
        count = int(last)
        return (max(0, size - count), size - 1) if count > 0 and size > 0 else "bad"
    start = int(first)
    if last != "" and int(last) < start:
        return None
    if start >= size:
        return "bad"
    if last == "":
        return start, min(size, start + cap if cap > 0 else size) - 1
    return start, min(int(last), size - 1)


# ---------------------------------------------------------------- server

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = os.name != "nt"       # on Windows two processes could share the port otherwise
    request_queue_size = 64

    def __init__(self, app: Any, bind: str, port: int):
        self.app = app
        self.bind_host = bind
        self._guard = threading.Lock()
        self._open: dict[Any, bool] = {}        # socket -> a request is being handled
        if ":" in bind:
            self.address_family = socket.AF_INET6
        super().__init__((bind, port), _Handler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind asks DNS for the full host name, which can take seconds
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) if self.allow_reuse_address else None
        if self.address_family == socket.AF_INET6 and self.bind_host == "::":
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name = self.bind_host
        self.server_port = self.server_address[1]

    def busy(self, sock: Any, value: bool) -> None:
        with self._guard:
            if sock in self._open:
                self._open[sock] = value

    def process_request(self, request: Any, client_address: Any) -> None:
        with self._guard:
            full = len(self._open) >= MAX_CONNECTIONS
            if not full:
                self._open[request] = False
        if not full:
            try:
                super().process_request(request, client_address)
            except BaseException:
                with self._guard:
                    self._open.pop(request, None)
                raise
            return
        body = dumps(ApiError(503, "connections", "連線太多，請關掉一些分頁再試").envelope())
        head = (f"HTTP/1.1 503 Service Unavailable\r\nContent-Type: {MIME['.json']}\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\nRetry-After: 2\r\n\r\n").encode("ascii")
        try:
            request.settimeout(0.2)
            request.sendall(head + body)
        except OSError:
            pass
        self.shutdown_request(request)

    def shutdown_request(self, request: Any) -> None:
        with self._guard:
            self._open.pop(request, None)
        super().shutdown_request(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        self.app.log.exception("connection failed")

    def server_close(self) -> None:
        """Running requests get two seconds, then every connection is closed."""
        super().server_close()
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            with self._guard:
                if not any(self._open.values()):
                    break
            time.sleep(0.02)
        with self._guard:
            sockets = list(self._open)
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _in_use(bind: str, port: int) -> bool:
    """Windows allows 0.0.0.0 and 127.0.0.1 on the same port, so binding alone does not notice it."""
    if bind not in ("0.0.0.0", "::") and not is_loopback(bind):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def start_server(app: Any, bind: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    """Binds and serves in a thread; port 0 = any free port. OSError when the port is taken."""
    bind = bind or app.cfg.bind
    if bind == "localhost":
        bind = "127.0.0.1"
    port = app.cfg.port if port is None else port
    if port and _in_use(bind, port):
        raise OSError(errno.EADDRINUSE, "port in use")
    server = _Server(app, bind, port)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="http", daemon=True).start()
    return server
