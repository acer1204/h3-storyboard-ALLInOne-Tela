"""Wiring of all services. The contract is in docs/ARCHITECTURE.md section 3.2."""
from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
from typing import Any

from . import REPO

# name on App -> module with create(app). Order = creation and start order; stop runs in reverse.
SERVICES: list[tuple[str, str]] = [
    ("settings", "h3tela.settings"),
    ("drafts", "h3tela.drafts"),
    ("tasks", "h3tela.tasks"),
    ("trash", "h3tela.trash"),
    ("assets", "h3tela.assets"),
    ("media", "h3tela.media"),
    ("comfy", "h3tela.comfy"),
    ("catalog", "h3tela.catalog"),
    ("engine", "h3tela.engine"),
    ("gate", "h3tela.gate"),
    ("jobs", "h3tela.jobs"),
    ("prompts", "h3tela.prompts.engine"),
    ("experience", "h3tela.experience"),
    ("packs", "h3tela.packs"),
    ("items", "h3tela.items"),
]

# modules with register(router, app)
APIS: list[str] = [
    "h3tela.api_core",
    "h3tela.api_items",
    "h3tela.api_comfy",
    "h3tela.api_jobs",
    "h3tela.api_media",
    "h3tela.api_prompt",
    "h3tela.api_experience",
    "h3tela.api_films",
]

# waits in seconds; tests make them small
TUNING: dict[str, float] = {
    "monitor_active_s": 3.0,
    "monitor_idle_s": 5.0,
    "ws_retry_s": 3.0,
    "ws_ping_s": 15.0,
    "queue_wait_s": 2.0,
    "chain_grace_s": 10.0,
    "chain_poll_s": 1.0,
    "miss_limit": 12,
    "llm_retry_s": 8.0,
    "loading_quiet_s": 5.0,
    "gate_free_s": 120.0,
    "gate_poll_s": 1.0,
    "llm_idle_s": 60.0,
    "llm_total_s": 600.0,
    "job_poll_s": 2.0,
    "refmod_s": 600.0,
    "experience_s": 20.0,
}


class App:
    """Holds the shared objects. Services are attributes named as in SERVICES (None if absent)."""

    def __init__(self, cfg: Any, store: Any, bus: Any, log: Any):
        self.repo: Path = REPO
        self.cfg = cfg
        self.store = store
        self.bus = bus
        self.log = log
        self.tuning = dict(TUNING)
        self.router: Any = None
        self.httpd: Any = None
        self.stopping = False
        self.missing: list[str] = []
        for name, _ in SERVICES:
            setattr(self, name, None)

    def start(self) -> None:
        for name, _ in SERVICES:
            svc = getattr(self, name)
            if svc is not None and hasattr(svc, "start"):
                svc.start()

    def serve(self, bind: str | None = None, port: int | None = None) -> tuple[str, int]:
        """Binds, serves in a background thread and returns the real (host, port). Port 0 = any."""
        from .httpd import start_server

        self.httpd = start_server(self, bind, port)
        return self.httpd.server_address[:2]

    def stop(self) -> None:
        self.stopping = True
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
        for name, _ in reversed(SERVICES):
            svc = getattr(self, name)
            if svc is not None and hasattr(svc, "stop"):
                svc.stop()
        self.store.close()


def _exists(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except ModuleNotFoundError:
        return False


def create_app(overrides: dict[str, Any] | None = None, *, config_path: Path | None = None,
               data_dir: Path | None = None, tuning: dict[str, float] | None = None) -> App:
    """Builds everything without starting threads or touching the network."""
    from .config import Config
    from .events import Bus
    from .httpd import Router
    from .log import Log
    from .store import Store

    cfg = Config.load(config_path or REPO / "config.json", overrides or {})
    log = Log()
    store = Store(Path(data_dir) if data_dir else cfg.data_dir, log)
    try:
        app = App(cfg, store, Bus(), log)
        app.tuning.update(tuning or {})
        for name, mod in SERVICES:
            if not _exists(mod):
                app.missing.append(mod)
                continue
            setattr(app, name, importlib.import_module(mod).create(app))
        app.router = Router(app)
        for mod in APIS:
            if not _exists(mod):
                app.missing.append(mod)
                continue
            importlib.import_module(mod).register(app.router, app)
    except BaseException:
        store.close()                               # else data/lock stays held in this process
        raise
    return app
