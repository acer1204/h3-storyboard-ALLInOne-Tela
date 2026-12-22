"""Starts H3 Storyboard Tela. Options: python server.py --help"""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    sys.stderr.write("需要 Python 3.11 或更新的版本，目前是 %d.%d。請到 https://www.python.org/downloads/ 安裝。\n"
                     % sys.version_info[:2])
    raise SystemExit(1)

import argparse
import signal
import socket
import threading
import urllib.request
import webbrowser
from pathlib import Path

from h3tela import NAME, REPO, VERSION
from h3tela.app import create_app
from h3tela.config import Config
from h3tela.errors import ApiError
from h3tela.security import is_loopback


def say(text: str) -> None:
    """Console only: addresses of this PC do not belong in the log file."""
    if sys.stdout is not None:
        try:
            sys.stdout.write(text + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass


def lan_addresses() -> list[str]:
    try:
        rows = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({row[4][0] for row in rows if not is_loopback(row[4][0]) and not row[4][0].startswith("169.254.")})


def already_running(port: int) -> bool:
    """True when our own server answers on this port."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/about", timeout=2) as answer:
            return NAME.encode() in answer.read(65536)
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="server.py", description=f"{NAME} {VERSION}")
    parser.add_argument("--bind", metavar="IP", help="監聽位址；0.0.0.0 = 開放區域網路（預設 127.0.0.1）")
    parser.add_argument("--port", type=int, help="連接埠（預設 9995）")
    parser.add_argument("--config", type=Path, metavar="FILE", help="設定檔（預設 config.json）")
    parser.add_argument("--data", metavar="DIR", help="資料夾（預設 data）")
    parser.add_argument("--open", action="store_true", help="啟動後開啟瀏覽器")
    parser.add_argument("--version", action="version", version=f"{NAME} {VERSION}")
    args = parser.parse_args(argv)
    overrides = {"bind": args.bind, "port": args.port, "data_dir": args.data}
    overrides = {key: value for key, value in overrides.items() if value is not None}

    try:
        app = create_app(overrides, config_path=args.config)
    except ApiError as error:
        say(f"無法啟動：{error.message}")
        return 1
    except SystemExit:
        port = Config.load(args.config or REPO / "config.json", overrides).port
        if args.open and already_running(port):
            say("已經在執行，為你開啟網頁。")
            webbrowser.open(f"http://127.0.0.1:{port}/")
        raise

    try:
        host, port = app.serve(app.cfg.bind, app.cfg.port)
    except OSError as error:
        say(f"無法啟動：連接埠 {app.cfg.port} 已被其他程式使用，或位址 {app.cfg.bind} 不屬於這台電腦。"
            f"可用 --port 換一個。（{error.strerror or type(error).__name__}）")
        app.stop()
        return 1

    done = threading.Event()
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: done.set())
    try:
        app.start()
        app.log.info(f"{NAME} {VERSION} started")
        if not app.cfg.comfy_loopback:
            app.log.warn("comfy_url 不是這台電腦，不支援遠端的 ComfyUI，所有生成都會被拒絕")
        if app.missing:
            app.log.warn("missing modules: " + ", ".join(app.missing))
        page = f"http://127.0.0.1:{port}/" if host in ("0.0.0.0", "::", "127.0.0.1", "::1") else f"http://{host}:{port}/"
        say(f"\n{NAME} {VERSION}\n網頁：{page}")
        if not is_loopback(host):
            for address in lan_addresses() if host in ("0.0.0.0", "::") else []:
                say(f"同一個區域網路的手機或電腦：http://{address}:{port}/")
            say("注意：沒有密碼，同一網路上的任何人都能使用。請勿開放到網際網路。")
        say("按 Ctrl+C 結束。\n")
        if args.open:
            webbrowser.open(page)
        while not done.wait(1.0):               # a timeout keeps Ctrl+C working on Windows
            pass
    except KeyboardInterrupt:
        pass
    finally:
        say("正在結束…")
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
