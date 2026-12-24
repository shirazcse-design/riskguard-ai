"""Tracing facade with mandatory redaction (PRD §15).

`NoopTracer` is the default, so offline code and tests make no network calls. `LangfuseTracer`
wraps the Langfuse client and guarantees three things:

1. Two redaction layers: every field passes through `redact()` here, and the client's own `mask`
   hook runs it again on whatever reaches the SDK.
2. Errors are visible: an exception inside a span marks it ERROR with a failure code (the
   exception type) and a redacted message, then propagates unchanged.
3. Tracing is never load-bearing: a Langfuse failure is logged and the run continues.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal, Protocol

from riskguard.observability.redaction import redact, redact_text

if TYPE_CHECKING:
    from riskguard.config import Settings

logger = logging.getLogger(__name__)

ObservationType = Literal[
    "span", "agent", "generation", "embedding", "tool", "retriever", "guardrail", "evaluator"
]
ScoreType = Literal["BOOLEAN", "NUMERIC", "CATEGORICAL"]


class Span(Protocol):
    def update(self, **fields: Any) -> None: ...


class Tracer(Protocol):
    def span(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Any: ...

    def trace_attributes(
        self,
        *,
        trace_name: str | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, str] | None = None,
        version: str | None = None,
    ) -> Any: ...

    def score(
        self,
        name: str,
        value: float | str,
        *,
        trace_id: str | None,
        data_type: ScoreType = "BOOLEAN",
        comment: str | None = None,
    ) -> None: ...

    def current_trace_id(self) -> str | None: ...

    def flush(self) -> None: ...


class _NoopSpan:
    def update(self, **fields: Any) -> None:
        return None


class NoopTracer:
    @contextmanager
    def span(self, name: str, **fields: Any) -> Iterator[_NoopSpan]:
        yield _NoopSpan()

    @contextmanager
    def trace_attributes(self, **attributes: Any) -> Iterator[None]:
        yield None

    def score(self, name: str, value: float | str, **fields: Any) -> None:
        return None

    def current_trace_id(self) -> str | None:
        return None

    def flush(self) -> None:
        return None


def _safely[T](operation: str, call: Callable[[], T]) -> T | None:
    try:
        return call()
    except Exception as exc:  # tracing must never break a run
        logger.warning("tracing %s failed: %s", operation, type(exc).__name__)
        return None


class _RedactingSpan:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def update(self, **fields: Any) -> None:
        if self._inner is None:
            return
        clean = {key: redact(value) for key, value in fields.items()}
        _safely("update", lambda: self._inner.update(**clean))


class LangfuseTracer:
    def __init__(self, client: Any, *, base_metadata: dict[str, Any] | None = None) -> None:
        self._client = client
        self._base_metadata = base_metadata or {}

    @classmethod
    def from_settings(
        cls, settings: Settings, *, base_metadata: dict[str, Any] | None = None
    ) -> LangfuseTracer:
        import os

        from langfuse import Langfuse

        if not (settings.langfuse_public_key and settings.langfuse_secret_key):
            raise RuntimeError("Langfuse keys are not configured")
        os.environ.setdefault("OTEL_SERVICE_NAME", "riskguard-ai")
        client = Langfuse(
            public_key=settings.langfuse_public_key.get_secret_value(),
            secret_key=settings.langfuse_secret_key.get_secret_value(),
            base_url=settings.langfuse_base_url,
            environment=settings.environment,
            mask=lambda *, data, **_: redact(data),
        )
        return cls(client, base_metadata=base_metadata)

    @property
    def client(self) -> Any:
        """The Langfuse client, for read-only queries and dashboard setup."""
        return self._client

    @contextmanager
    def _guarded(self, operation: str, open_: Callable[[], Any]) -> Iterator[Any]:
        """Enter a client context manager, swallowing its failures but never the caller's."""
        manager = _safely(operation, open_)
        entered = _safely(operation, manager.__enter__) if manager is not None else None
        try:
            yield entered
        finally:
            if manager is not None:
                _safely(operation, lambda: manager.__exit__(None, None, None))

    @contextmanager
    def span(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Iterator[_RedactingSpan]:
        def open_() -> Any:
            return self._client.start_as_current_observation(as_type=as_type, name=name)

        with self._guarded("span", open_) as inner:
            span = _RedactingSpan(inner)
            fields: dict[str, Any] = {"metadata": {**self._base_metadata, **(metadata or {})}}
            if input is not None:
                fields["input"] = input
            if model is not None:
                fields["model"] = model
            span.update(**fields)
            try:
                yield span
            except BaseException as exc:
                span.update(
                    level="ERROR",
                    status_message=redact_text(str(exc))[:300],
                    metadata={"failure_code": type(exc).__name__},
                )
                raise

    @contextmanager
    def trace_attributes(
        self,
        *,
        trace_name: str | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, str] | None = None,
        version: str | None = None,
    ) -> Iterator[None]:
        """Applies to every observation created inside."""

        def open_() -> Any:
            from langfuse import propagate_attributes

            return propagate_attributes(
                trace_name=trace_name,
                session_id=session_id,
                user_id=user_id,
                tags=[redact_text(tag)[:200] for tag in tags or []] or None,
                metadata={k: str(redact({k: v})[k])[:200] for k, v in (metadata or {}).items()}
                or None,
                version=version,
            )

        with self._guarded("attributes", open_):
            yield None

    def score(
        self,
        name: str,
        value: float | str,
        *,
        trace_id: str | None,
        data_type: ScoreType = "BOOLEAN",
        comment: str | None = None,
    ) -> None:
        if trace_id:
            _safely(
                "score",
                lambda: self._client.create_score(
                    name=name,
                    value=value,
                    trace_id=trace_id,
                    data_type=data_type,
                    comment=redact_text(comment) if comment else None,
                ),
            )

    def current_trace_id(self) -> str | None:
        return _safely("trace id", lambda: self._client.get_current_trace_id())

    def flush(self) -> None:
        _safely("flush", lambda: self._client.flush())
