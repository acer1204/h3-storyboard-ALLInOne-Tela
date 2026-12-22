"""Shared error type. Frozen: see docs/ARCHITECTURE.md section 5.2."""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """Raised anywhere below an HTTP handler; httpd turns it into the error envelope.

    status   HTTP status (4xx/5xx)
    code     stable snake_case identifier, never translated
    message  Traditional Chinese text for the user, without host names or absolute paths
    details  JSON-serialisable extra data (always an object)
    """

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = details or {}

    def envelope(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


class Cancelled(Exception):
    """Work stopped because the user cancelled it or the server is shutting down."""


def bad_request(message: str, **details: Any) -> ApiError:
    return ApiError(400, "bad_request", message, details)


def not_found(message: str = "找不到這個項目", **details: Any) -> ApiError:
    return ApiError(404, "not_found", message, details)


def conflict(current: Any, message: str = "內容已在別處更新") -> ApiError:
    return ApiError(409, "conflict", message, {"current": current})
