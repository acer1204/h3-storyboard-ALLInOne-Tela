"""Routes of 模型經驗. ARCHITECTURE.md section 5.3."""
from __future__ import annotations

from typing import Any


def register(router: Any, app: Any) -> None:
    service = app.experience

    def rule(req: Any) -> dict:
        body = req.json()
        return service.rule(req.params["id"], body.get("action"), body.get("text"))

    router.add("GET", "/api/experience", lambda req: service.view())
    router.add("PATCH", "/api/experience", lambda req: service.patch(req.json()))
    router.add("POST", "/api/experience/update", lambda req: service.update())
    router.add("POST", "/api/experience/rules/{id}", rule)
