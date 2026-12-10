"""Send one trace per run to Langfuse. Without keys, every call here does nothing."""

import base64
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import NoOpTracerProvider, Span, StatusCode
from pydantic_ai import Agent
from pydantic_ai.models.instrumented import InstrumentationSettings


def _on(name: str) -> bool:
    return os.getenv(name, '').strip().lower() == 'true'


class Tracing:
    def __init__(self) -> None:
        self.provider: TracerProvider | None = None
        self.capture = False

    def configure(self, exporter: SpanExporter | None = None) -> bool:
        """Content (your complaint, emails, receipts) is recorded only with both capture flags."""
        self.capture = _on('LANGFUSE_CAPTURE_CONTENT') and _on('LANGFUSE_CAPTURE_PRIVATE_CONTENT')
        public, secret = os.getenv('LANGFUSE_PUBLIC_KEY', ''), os.getenv('LANGFUSE_SECRET_KEY', '')
        if exporter is None:
            if not public or not secret:
                return False
            base = os.getenv('LANGFUSE_BASE_URL', 'http://127.0.0.1:3000').rstrip('/')
            exporter = OTLPSpanExporter(endpoint=f'{base}/api/public/otel/v1/traces', timeout=5, headers={
                'Authorization': 'Basic ' + base64.b64encode(f'{public}:{secret}'.encode()).decode(),
                'x-langfuse-ingestion-version': '4'})
        self.provider = TracerProvider(resource=Resource.create({'service.name': 'redress'}), shutdown_on_exit=False)
        self.provider.add_span_processor(BatchSpanProcessor(exporter))
        Agent.instrument_all(InstrumentationSettings(tracer_provider=self.provider, include_content=self.capture,
            include_binary_content=False, include_model_request_parameters=False))
        return True

    @contextmanager
    def span(self, name: str, *, kind: str = 'span', inputs: Any = None, **attributes: str | int) -> Iterator[Span]:
        provider = self.provider or NoOpTracerProvider()
        # Exception text can quote private content, so only the error status is recorded.
        with provider.get_tracer('redress').start_as_current_span(name, record_exception=False,
                set_status_on_exception=False, attributes={'langfuse.observation.type': kind, **attributes}) as span:
            if self.capture and inputs is not None:
                span.set_attribute('langfuse.observation.input', json.dumps(inputs, ensure_ascii=False))
            try:
                yield span
            except BaseException:
                span.set_status(StatusCode.ERROR)
                raise

    def output(self, span: Span, value: Any) -> None:
        if self.capture:
            span.set_attribute('langfuse.observation.output', json.dumps(value, ensure_ascii=False))

    def close(self) -> None:
        if self.provider is not None:
            self.provider.shutdown()  # Flushes what is left.
            self.provider = None
            Agent.instrument_all(False)


tracing = Tracing()
