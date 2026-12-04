# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""OpenTelemetry wiring and privacy-safe structured logging."""

from __future__ import annotations

import contextlib
import json
import logging
import sys
import time
from collections.abc import Iterator, Mapping
from typing import Any

from dw_sdk.config.schemas import TelemetrySettings
from dw_sdk.errors.base import is_sensitive_key, redact_text

_LOG_EXTRA_FIELDS = (
    "package_id",
    "graph_id",
    "execution_id",
    "attempt_id",
    "node_id",
    "correlation_id",
    "event_id",
    "flowable_task_id",
    "error_code",
    "trigger",
    "resume_mode",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage(), limit=2000),
        }
        for field in _LOG_EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", *, json_logs: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_logs else logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root.handlers = [handler]


def _sanitize_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    if not attributes:
        return {}
    safe: dict[str, Any] = {}
    for key, value in attributes.items():
        if is_sensitive_key(str(key)):
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe[str(key)] = redact_text(value, limit=200) if isinstance(value, str) else value
        elif isinstance(value, (list, tuple)):
            safe[str(key)] = [item for item in value if isinstance(item, (str, int, float, bool))][:20]
        else:
            safe[str(key)] = str(value)[:200]
    return safe


class Telemetry:
    """Thin, failure-tolerant wrapper around OpenTelemetry APIs."""

    def __init__(
        self,
        *,
        service_name: str = "ai-node-service",
        tracer: Any | None = None,
        meter: Any | None = None,
        enabled: bool = True,
    ) -> None:
        self.service_name = service_name
        self.enabled = enabled
        if tracer is None:
            from opentelemetry import trace

            tracer = trace.get_tracer(service_name)
        if meter is None:
            from opentelemetry import metrics

            meter = metrics.get_meter(service_name)
        self._tracer = tracer
        self._meter = meter
        self._histograms: dict[str, Any] = {}
        self._counters: dict[str, Any] = {}

    @contextlib.contextmanager
    def span(
        self,
        name: str,
        attributes: Mapping[str, Any] | None = None,
        *,
        context: Any | None = None,
    ) -> Iterator[Any]:
        if not self.enabled:
            yield None
            return
        try:
            span_manager = self._tracer.start_as_current_span(name, context=context)
        except TypeError:
            span_manager = self._tracer.start_as_current_span(name)
        except Exception:  # telemetry must never break business execution
            logging.getLogger(__name__).debug("telemetry span failed", exc_info=True)
            yield None
            return
        with span_manager as span:
            try:
                for key, value in _sanitize_attributes(attributes).items():
                    span.set_attribute(key, value)
            except Exception:
                logging.getLogger(__name__).debug("telemetry attributes failed", exc_info=True)
            yield span

    def record_completed_span(
        self,
        name: str,
        duration_ms: float,
        attributes: Mapping[str, Any] | None = None,
        *,
        error: bool = False,
    ) -> None:
        """Record an already-finished operation as a span (e.g. a query log)."""

        if not self.enabled:
            return
        try:
            span = self._tracer.start_span(name)
            for key, value in _sanitize_attributes(attributes).items():
                span.set_attribute(key, value)
            span.set_attribute("duration_ms", duration_ms)
            if error:
                span.set_attribute("error", True)
            span.end()
        except Exception:
            logging.getLogger(__name__).debug("telemetry span record failed", exc_info=True)

    def record_histogram(self, name: str, value: float, attributes: Mapping[str, Any] | None = None) -> None:
        if not self.enabled:
            return
        try:
            histogram = self._histograms.get(name)
            if histogram is None:
                histogram = self._meter.create_histogram(name)
                self._histograms[name] = histogram
            histogram.record(value, attributes=_sanitize_attributes(attributes))
        except Exception:
            logging.getLogger(__name__).debug("telemetry histogram failed", exc_info=True)

    def increment(self, name: str, value: int = 1, attributes: Mapping[str, Any] | None = None) -> None:
        if not self.enabled:
            return
        try:
            counter = self._counters.get(name)
            if counter is None:
                counter = self._meter.create_counter(name)
                self._counters[name] = counter
            counter.add(value, attributes=_sanitize_attributes(attributes))
        except Exception:
            logging.getLogger(__name__).debug("telemetry counter failed", exc_info=True)

    def record_duration(self, name: str, started: float, attributes: Mapping[str, Any] | None = None) -> None:
        self.record_histogram(name, (time.perf_counter() - started) * 1000.0, attributes)


def setup_telemetry(settings: TelemetrySettings) -> Telemetry:
    if not settings.enabled:
        return Telemetry(service_name=settings.service_name, enabled=False)
    try:
        from opentelemetry import metrics, trace
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": settings.service_name})
        provider = TracerProvider(resource=resource)
        meter_provider = MeterProvider(resource=resource)
        if settings.otlp_endpoint:
            from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint)))
            meter_provider = MeterProvider(
                resource=resource,
                metric_readers=[
                    PeriodicExportingMetricReader(
                        OTLPMetricExporter(endpoint=settings.otlp_endpoint)
                    )
                ],
            )
        trace.set_tracer_provider(provider)
        metrics.set_meter_provider(meter_provider)
        return Telemetry(
            service_name=settings.service_name,
            tracer=provider.get_tracer(settings.service_name),
            meter=meter_provider.get_meter(settings.service_name),
            enabled=True,
        )
    except Exception:
        logging.getLogger(__name__).warning("OpenTelemetry setup failed; continuing without export", exc_info=True)
        return Telemetry(service_name=settings.service_name, enabled=False)


def logger_for(component: str, **context: Any) -> logging.LoggerAdapter:
    base = logging.getLogger(component)
    safe_context = {key: redact_text(str(value), limit=120) for key, value in context.items() if value is not None}
    return logging.LoggerAdapter(base, safe_context)
