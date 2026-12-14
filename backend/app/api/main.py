"""FastAPI application factory, error envelope and request-id middleware."""
from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from app.bootstrap import build_deps, load_saved_config
from app.container import Deps
from app.db.schema import create_schema
from app.domain.errors import AppError
from app.observability import ids
from app.observability.logging import setup_logging

log = logging.getLogger("app.api")
MAX_BODY_BYTES = 5 * 1024 * 1024


def envelope(code: str, message: str, details: dict | None = None, status: int = 400) -> JSONResponse:  # type: ignore[type-arg]
    """The one error shape: ``{code, message, request_id, details}``."""
    return JSONResponse({"code": code, "message": message, "request_id": ids.get("request_id"),
                         "details": details or {}}, status_code=status)


def create_app(deps: Deps | None = None, *, init_schema: bool = False) -> FastAPI:
    """Build the app. Tests pass a ``Deps`` full of fakes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        d = deps or build_deps()
        app.state.deps = d
        setup_logging(d.redactor, d.log_buffer)
        if init_schema or d.settings.database_url.startswith("sqlite"):
            await create_schema(d.engine)
        await load_saved_config(d)
        worker = None
        if hasattr(d.queue, "take"):  # demo mode: no Redis, run jobs in this process
            from app.ingestion.restore import restore_indexes  # noqa: PLC0415
            from app.jobs.worker import LocalWorker  # noqa: PLC0415

            await restore_indexes(d)
            worker = LocalWorker(d)
            worker.start()
        yield
        if worker:
            await worker.stop()
        await d.engine.dispose()

    app = FastAPI(title="llm-wiki-hyb-rag", version="1.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    if deps is not None:  # lifespan is not always run under test clients
        app.state.deps = deps
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:3000", "http://localhost:3000"],
                       allow_credentials=True, allow_methods=["GET", "POST", "PUT", "DELETE"],
                       allow_headers=["content-type", "x-csrf-token", "idempotency-key"])

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = ids.new_id()
        tp = ids.parse_traceparent(request.headers.get("traceparent"))
        start = time.perf_counter()
        with ids.bind(request_id=rid, trace_id=(tp[0] if tp else ids.new_trace_id())):
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            log.info("request", extra={"x_path": request.url.path, "x_method": request.method,
                                       "x_status": response.status_code,
                                       "x_duration_ms": round((time.perf_counter() - start) * 1000, 1)})
            return response

    @app.middleware("http")
    async def hardening(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Request-size limit (5 MiB) and security headers on every response."""
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            resp: Response = envelope("payload_too_large", f"Request body is larger than {MAX_BODY_BYTES // (1024 * 1024)} MiB", status=413)
        else:
            resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/api/docs") and not request.url.path.startswith("/api/openapi"):
            resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return resp

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return envelope(exc.code, exc.message, exc.details, exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return envelope("validation_failed", "Request validation failed",
                        {"errors": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}, 422)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=exc)
        return envelope("internal_error", "Something went wrong", status=500)

    from app.api.routes import register  # noqa: PLC0415

    register(app)
    return app
