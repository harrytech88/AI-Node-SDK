# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""FastAPI reference application for event ingress and Graph invocation."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from dw_sdk.contracts.envelopes import (
    GraphInvocation,
    ResumeRequest,
)
from dw_sdk.errors.base import BusinessError, ErrorCategory, TechnicalError
from dw_sdk.execution.models import ExecutionStatus
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError

from ai_node_service.runtime.service import ServiceRuntime
from ai_node_service.security import APIAuthenticator, RateLimiter
from ai_node_service.settings import AppSettings, load_app_settings

logger = logging.getLogger(__name__)

_HTTP_STATUS_BY_CATEGORY = {
    ErrorCategory.VALIDATION: 422,
    ErrorCategory.RESOURCE: 500,
    ErrorCategory.CORRELATION: 404,
    ErrorCategory.CONCURRENCY: 409,
    ErrorCategory.CANCELLATION: 409,
    ErrorCategory.TIMEOUT: 504,
}


def _error_response(exc: TechnicalError) -> JSONResponse:
    status_code = _HTTP_STATUS_BY_CATEGORY.get(exc.category, 502)
    return JSONResponse(
        status_code=status_code,
        content={"status": "technical_error", "error": exc.to_error_info().model_dump(mode="json")},
    )


def create_app(
    runtime: ServiceRuntime | None = None,
    *,
    settings: AppSettings | None = None,
    package_target: str | None = None,
    start_workers: bool = True,
    **injections: Any,
) -> FastAPI:
    settings = settings or load_app_settings()
    if package_target:
        settings.service.package = package_target
    runtime = runtime or ServiceRuntime(
        settings, start_workers=start_workers, **injections
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            await runtime.start()
        except Exception as exc:
            runtime.startup_error = str(exc)
            logger.exception("AI Node Service failed to start")
            raise
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(
        title="Digital Worker AI Node Service",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.service.expose_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.service.expose_docs else None,
    )
    app.state.runtime = runtime
    authenticator = APIAuthenticator(runtime.settings.api)
    rate_limiter = RateLimiter(runtime.settings.api)
    metrics = runtime.metrics

    def authorize(request: Request, scope: str) -> None:
        authenticator.check(request, scope)

    @app.middleware("http")
    async def _limits(request: Request, call_next):
        path = request.url.path
        if path in {"/healthz", "/readyz"}:
            return await call_next(request)
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit():
            if int(content_length) > runtime.settings.api.max_body_bytes:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "request_body_too_large"},
                )
        body = await request.body()
        if len(body) > runtime.settings.api.max_body_bytes:
            return JSONResponse(
                status_code=413,
                content={"detail": "request_body_too_large"},
            )
        if not await rate_limiter.allow(rate_limiter.key_for(request)):
            return JSONResponse(
                status_code=429,
                content={"detail": "rate_limit_exceeded"},
                headers={"retry-after": str(int(runtime.settings.api.rate_limit_window_seconds))},
            )
        from opentelemetry.propagate import extract

        started = time.perf_counter()
        with runtime.telemetry.span(
            "http.request",
            {"http.method": request.method, "http.target": path},
            context=extract(dict(request.headers)),
        ) as span:
            response = await call_next(request)
            route = request.scope.get("route")
            route_path = getattr(route, "path", path)
            status = response.status_code
            if span is not None:
                span.set_attribute("http.status_code", status)
                span.set_attribute("http.route", route_path)
            metrics.increment(
                "http_requests_total",
                {"method": request.method, "route": route_path, "status": str(status)},
            )
            metrics.observe(
                "http_request_duration_seconds",
                time.perf_counter() - started,
                {"method": request.method, "route": route_path},
            )
            return response

    @app.exception_handler(TechnicalError)
    async def _technical(_: Request, exc: TechnicalError):
        return _error_response(exc)

    @app.exception_handler(BusinessError)
    async def _business(_: Request, exc: BusinessError):
        return JSONResponse(
            status_code=200,
            content={"status": "business_error", "error": exc.to_error_info().model_dump(mode="json")},
        )

    @app.exception_handler(RequestValidationError)
    async def _request_validation(_: Request, exc: RequestValidationError):
        error = TechnicalError(
            ErrorCategory.VALIDATION,
            "Request validation failed",
            details={
                "errors": [
                    {
                        "loc": ".".join(str(part) for part in item.get("loc", ())),
                        "type": item.get("type"),
                        "msg": item.get("msg"),
                    }
                    for item in exc.errors()
                ]
            },
            retryable=False,
        )
        return _error_response(error)

    @app.exception_handler(PydanticValidationError)
    async def _pydantic_validation(_: Request, exc: PydanticValidationError):
        error = TechnicalError(
            ErrorCategory.VALIDATION, "Payload validation failed", retryable=False
        )
        return _error_response(error)

    def require_debug(token: str | None) -> None:
        debug = runtime.settings.debug
        if not debug.enabled:
            raise HTTPException(status_code=404, detail="debug_endpoints_disabled")
        expected = debug.api_token.get_secret_value() if debug.api_token else None
        if expected and token != expected:
            raise HTTPException(status_code=401, detail="invalid_debug_token")

    @app.get("/v1/debug/executions")
    async def debug_executions(
        limit: int = Query(default=50, ge=1, le=200),
        x_debug_token: str | None = Header(default=None, alias="x-debug-token"),
    ):
        require_debug(x_debug_token)
        records = await runtime.store.list_executions(limit=limit)  # type: ignore[union-attr]
        return {"executions": [item.model_dump(mode="json") for item in records]}

    @app.get("/v1/debug/executions/{execution_id}/trace")
    async def debug_trace(
        execution_id: str,
        limit: int = Query(default=2000, ge=1, le=10000),
        x_debug_token: str | None = Header(default=None, alias="x-debug-token"),
    ):
        require_debug(x_debug_token)
        record = await runtime.store.get_execution(execution_id)  # type: ignore[union-attr]
        if record is None:
            raise HTTPException(status_code=404, detail="execution_not_found")
        attempts = await runtime.store.list_attempts(execution_id)  # type: ignore[union-attr]
        events = await runtime.store.list_trace_events(  # type: ignore[union-attr]
            execution_id, limit=min(limit, runtime.settings.debug.max_events)
        )
        return {
            "execution": record.model_dump(mode="json"),
            "attempts": [item.model_dump(mode="json") for item in attempts],
            "events": [item.model_dump(mode="json") for item in events],
        }

    @app.get("/v1/debug/executions/{execution_id}/state")
    async def debug_state(
        execution_id: str,
        x_debug_token: str | None = Header(default=None, alias="x-debug-token"),
    ):
        require_debug(x_debug_token)
        if runtime.engine is None:
            raise HTTPException(status_code=503, detail="service_not_ready")
        snapshot = await runtime.engine.debug_snapshot(execution_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="execution_not_found")
        return snapshot

    @app.get("/metrics")
    async def prometheus_metrics():
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse(
            metrics.render(), media_type="text/plain; version=0.0.4"
        )

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        ready, details = await runtime.readiness()
        return JSONResponse(status_code=200 if ready else 503, content=details)

    @app.get("/v1/package")
    async def package_info():
        package = runtime.package
        if package is None:
            return JSONResponse(status_code=503, content={"ready": False})
        return {
            "package_id": package.package_id,
            "version": package.version,
            "compatibility_id": package.compute_compatibility_id(),
            "graphs": {
                graph_id: {
                    "description": spec.description,
                    "allowed_resume_modes": sorted(mode.value for mode in spec.allowed_resume_modes),
                }
                for graph_id, spec in package.graphs.items()
            },
            "capabilities": package.resources.capability_ids(),
        }

    @app.post("/v1/invocations")
    async def invoke(
        invocation: GraphInvocation,
        request: Request,
        mode: str = Query(default="sync", pattern="^(sync|async)$"),
    ):
        authorize(request, "invoke")
        metadata = dict(invocation.metadata)
        traceparent = request.headers.get("traceparent")
        if traceparent:
            metadata.setdefault("traceparent", traceparent)
        prepared = invocation.model_copy(update={"metadata": metadata})
        if mode == "async" or request.headers.get("prefer", "").lower() == "respond-async":
            if not runtime.settings.runtime.async_invocation_enabled:
                raise HTTPException(status_code=409, detail="async_invocation_disabled")
            record = await runtime.engine.prepare_async(prepared, trigger="api")  # type: ignore[union-attr]
            return JSONResponse(
                status_code=202,
                content={
                    "status": "accepted",
                    "execution_id": record.execution_id,
                    "graph_id": record.graph_id,
                    "current_status": record.status.value,
                    "status_url": f"/v1/executions/{record.execution_id}",
                },
            )
        result = await runtime.engine.invoke(prepared, trigger="api")  # type: ignore[union-attr]
        return result.model_dump(mode="json")

    @app.post("/v1/invocations/{execution_id}/resume")
    async def resume(execution_id: str, body: ResumeRequest, request: Request):
        authorize(request, "resume")
        payload = body.resume_payload()
        result = await runtime.engine.resume(  # type: ignore[union-attr]
            execution_id,
            body.graph_id,
            trigger=body.resume_mode.value,
            resume_mode=body.resume_mode,
            payload=payload,
            metadata=body.metadata,
        )
        return result.model_dump(mode="json")

    @app.post("/v1/events")
    async def events(request: Request):
        body = await request.body()
        signature = request.headers.get(runtime.settings.events.signature_header)
        outcome = await runtime.ingress.handle(body, signature)  # type: ignore[union-attr]
        if outcome.outcome == "rejected":
            status = 401 if outcome.reason == "invalid_signature" else 400
        elif outcome.outcome in {"accepted", "quarantined"}:
            status = 202
        else:
            status = 200
        return JSONResponse(status_code=status, content=outcome.model_dump(mode="json"))

    @app.get("/v1/executions")
    async def list_executions(
        request: Request,
        status: ExecutionStatus | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ):
        authorize(request, "read")
        records = await runtime.store.list_executions(status=status, limit=limit)  # type: ignore[union-attr]
        return {"executions": [item.model_dump(mode="json") for item in records]}

    @app.get("/v1/executions/{execution_id}")
    async def get_execution(execution_id: str, request: Request):
        authorize(request, "read")
        record = await runtime.store.get_execution(execution_id)  # type: ignore[union-attr]
        if record is None:
            return JSONResponse(status_code=404, content={"detail": "execution_not_found"})
        return record.model_dump(mode="json")

    @app.post("/v1/executions/{execution_id}/cancel")
    async def cancel_execution(execution_id: str, request: Request):
        authorize(request, "cancel")
        cancelled = await runtime.engine.cancel(execution_id)  # type: ignore[union-attr]
        return {"execution_id": execution_id, "cancelled": cancelled}

    return app
