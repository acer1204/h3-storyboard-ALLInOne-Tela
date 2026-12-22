"""Who may do what, safe paths and answers without private paths. ARCHITECTURE.md section 5.1."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import stat
from pathlib import Path
from typing import Any, Mapping

from .errors import ApiError

LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")
PACK_LOADER = "FeiHouEasyH3ProductionPackLoader"
_RESERVED = re.compile(r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³]) *(\..*)?$", re.I)
_HOST = re.compile(r"^(?:\[(?P<v6>[0-9a-fA-F:.]+)\]|(?P<name>[A-Za-z0-9._-]+))(?::(?P<port>[0-9]{1,5}))?$")
_PROXY_HEADERS = ("forwarded", "x-real-ip", "via", "cf-connecting-ip", "true-client-ip")


# ---------------------------------------------------------------- paths

def is_reparse(path: Path) -> bool:
    """True for a symlink or a junction. os.path.islink does not see junctions in Python 3.11."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _bad_path() -> ApiError:
    return ApiError(400, "bad_path", "檔案路徑不正確")


def inside(root: Path, rel: str) -> Path:
    """Path of `rel` below `root`. Refuses .., drives, UNC, device names, streams and links below root."""
    if not isinstance(rel, str) or not rel or len(rel) > 4096:
        raise _bad_path()
    text = rel.replace("\\", "/")
    if text.startswith("/") or any(ord(c) < 32 for c in text):
        raise _bad_path()
    current = Path(root)
    for part in text.split("/"):
        # Windows drops trailing dots and spaces, so "x." and "x" would be the same file
        if (part in ("", ".", "..") or ":" in part or part != part.rstrip(". ")
                or _RESERVED.match(part)):
            raise _bad_path()
        current = current / part
        if is_reparse(current):
            raise _bad_path()
    return current


# ---------------------------------------------------------------- absolute paths out of answers

_SEG = r"[^\\/:*?\"<>|\r\n\t]"
_ABS = re.compile(
    r"(?:"
    r"(?<![A-Za-z])(?:[\\/]{2}[?.][\\/])?[A-Za-z]:[\\/]+"        # C:\  E:/  \\?\C:\
    r"|(?<![\w:\\/])(?:\\{2,}|//)(?=[^\\/\s:*?\"<>|]+[\\/])"     # \\server\share  //server/share
    r"|(?<![\w:\\/.])/(?=(?:home|Users|root)/)"                  # POSIX home folders
    r")"
    rf"(?:{_SEG}{{1,255}}[\\/]+)*"
    r"(?P<last>[^\\/:*?\"<>|\s,;，；、。）)\]}]*)"
)


def _strip_paths(text: str) -> str:
    if "/" not in text and "\\" not in text:
        return text
    if not _ABS.search(text):
        return text
    if text[:1] in "{[":                        # JSON inside a string: escapes would confuse the pattern
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            value = None
        if isinstance(value, (dict, list)):
            return json.dumps(public(value), ensure_ascii=False)

    def last(match: re.Match[str]) -> str:
        if match.group("last"):
            return match.group("last")
        parts = [p for p in re.split(r"[\\/]+", match.group(0)) if p and not p.endswith(":")]
        return parts[-1] if parts else ""

    return _ABS.sub(last, text)


def public(obj: Any) -> Any:
    """A copy without absolute paths. The key `draft` is left as it is: the page sends it back."""
    if isinstance(obj, str):
        return _strip_paths(obj)
    if isinstance(obj, dict):
        loader = obj.get("class_type") == PACK_LOADER or obj.get("type") == PACK_LOADER
        out: dict[Any, Any] = {}
        for key, value in obj.items():
            name = _strip_paths(key) if isinstance(key, str) else key
            if key == "draft":
                out[name] = value
            elif loader and key == "inputs" and isinstance(value, dict):
                clean = public(value)
                if "source" in clean:
                    clean["source"] = ""
                out[name] = clean
            elif loader and key == "widgets_values" and isinstance(value, list):
                out[name] = ["" if isinstance(v, str) and _ABS.search(v) else public(v) for v in value]
            else:
                out[name] = public(value)
        return out
    if isinstance(obj, (list, tuple)):
        return [public(v) for v in obj]
    return obj


# ---------------------------------------------------------------- hosts and clients

def is_loopback(address: str) -> bool:
    """True for a loopback IP literal or `localhost`."""
    name = (address or "").strip().strip("[]").rstrip(".").lower()
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def split_host(value: str | None) -> tuple[str, int | None] | None:
    """(`name in lower case`, port) of a Host header, None when it is malformed."""
    match = _HOST.match((value or "").strip())
    if not match:
        return None
    name = (match.group("v6") or match.group("name")).lower()
    if not match.group("v6"):
        name = name.rstrip(".")
    port = int(match.group("port")) if match.group("port") else None
    if not name or (port is not None and port > 65535):
        return None
    return name, port


def _own_names() -> set[str]:
    name = socket.gethostname().lower()
    return {name, name + ".local"} if name else set()


def host_allowed(cfg: Any, bind: str, host_header: str | None) -> bool:
    """Protects against DNS rebinding: only names that belong to this server are answered."""
    parsed = split_host(host_header)
    if parsed is None:
        return False
    name = parsed[0]
    if name in LOOPBACK_NAMES or name in cfg.allowed_hosts:
        return True
    if is_loopback(bind):
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name in _own_names()


def forwarded(headers: Mapping[str, str]) -> bool:
    """True when a proxy header shows that the peer is not the real client."""
    return any(k.lower() in _PROXY_HEADERS or k.lower().startswith("x-forwarded") for k in headers.keys())


def is_local(cfg: Any, peer: str, headers: Mapping[str, str]) -> bool:
    if not is_loopback(peer) or forwarded(headers) or not cfg.local_ok():
        return False
    parsed = split_host(headers.get("Host"))
    return parsed is not None and parsed[0] in LOOPBACK_NAMES


def local_only_error(cfg: Any, peer: str, headers: Mapping[str, str]) -> ApiError:
    text = "為了安全，要在執行本程式的電腦上，用 127.0.0.1 的網址打開才能操作"
    parsed = split_host(headers.get("Host"))
    would_be = (is_loopback(peer) and not forwarded(headers) and parsed is not None
                and parsed[0] in LOOPBACK_NAMES)
    if would_be and cfg.local_actions == "auto" and cfg.allowed_hosts:
        text = ("為了安全，填了網域名稱（allowed_hosts）後，這個操作連這台電腦也關閉了。"
                "確定只有自己用時，在 config.json 把 local_actions 改成 true 再重新啟動")
    elif would_be and cfg.local_actions is False:
        text = "config.json 的 local_actions 是 false，所以這個操作在每台裝置都關閉"
    return ApiError(403, "local_only", text)


def _same_origin(origin: str, host_header: str | None) -> bool:
    match = re.match(r"^(https?)://([^/?#@]+)$", origin.strip(), re.I)
    if not match:
        return False
    there, here = split_host(match.group(2)), split_host(host_header)
    if there is None or here is None or there[0] != here[0]:
        return False
    default = 443 if match.group(1).lower() == "https" else 80
    return (there[1] or default) == (here[1] or default)


def check_write(headers: Mapping[str, str]) -> None:
    """Every request that may change something must come from our own page."""
    if headers.get("X-H3Tela") != "1":
        raise ApiError(403, "cross_site", "缺少 X-H3Tela 標頭，請從本網頁操作")
    if (headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
        raise ApiError(403, "cross_site", "拒絕來自其他網站的請求")
    origin = headers.get("Origin")
    if origin is not None and not _same_origin(origin, headers.get("Host")):
        raise ApiError(403, "cross_site", "拒絕來自其他網站的請求")
