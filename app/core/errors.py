"""Structured API errors.

Every error response has the shape:
  {"success": false, "message": "...", "error": {"code": "...", "message": "...", "details": ...}}
`success` / `message` are kept at top level so the Bolt frontend's AssignmentResult-style
handling keeps working.
"""
from __future__ import annotations

from typing import Any


class APIError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def error_body(code: str, message: str, details: Any = None) -> dict:
    return {"success": False, "message": message, "error": {"code": code, "message": message, "details": details}}


def not_found(what: str, ident: str) -> APIError:
    return APIError(404, "NOT_FOUND", f"{what} '{ident}' was not found")


def conflict(code: str, message: str, details: Any = None) -> APIError:
    return APIError(409, code, message, details)


def unprocessable(code: str, message: str, details: Any = None) -> APIError:
    return APIError(422, code, message, details)
