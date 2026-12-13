"""Typed application errors. The API turns each into the one error envelope."""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class: ``code`` is machine readable, ``status`` is the HTTP status."""

    code = "app_error"
    status = 500

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ValidationFailed(AppError):
    code, status = "validation_failed", 422


class NotFound(AppError):
    code, status = "not_found", 404


class Forbidden(AppError):
    code, status = "forbidden", 403


class Unauthenticated(AppError):
    code, status = "unauthenticated", 401


class Conflict(AppError):
    code, status = "conflict", 409


class ProviderError(AppError):
    """A model, embedding or vector provider failed (transient or not)."""

    code, status = "provider_error", 502

    def __init__(self, message: str, *, transient: bool = True, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details)
        self.transient = transient


class ProviderTimeout(ProviderError):
    code = "provider_timeout"


class BudgetExceeded(AppError):
    code, status = "budget_exceeded", 402
