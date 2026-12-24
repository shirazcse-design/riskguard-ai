from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from riskguard.config import Settings
from riskguard.observability.audit import AuditIntegrityError, AuditOutcome
from riskguard.observability.redaction import REDACTED, content_ref, redact
from riskguard.observability.tracing import LangfuseTracer
from riskguard.providers.base import ModelRequest, ModelTurn, user_message
from riskguard.providers.pricing import TokenUsage
from riskguard.providers.scripted import ReplayModel, ScriptedModel
from riskguard.providers.traced import TracedModel


class FakeObservation:
    def __init__(self):
        self.fields = {}

    def update(self, **fields):
        for key, value in fields.items():
            if key == "metadata":
                self.fields.setdefault("metadata", {}).update(value)
            else:
                self.fields[key] = value


class FakeClient:
    def __init__(self):
        self.spans, self.scores = [], []

    @contextmanager
    def start_as_current_observation(self, *, as_type, name):
        span = FakeObservation()
        self.spans.append((name, as_type, span))
        yield span

    def create_score(self, **fields):
        self.scores.append(fields)

    def get_current_trace_id(self):
        return "trace-1"

    def flush(self):
        return None


class BrokenClient:
    def __getattr__(self, name):
        raise ConnectionError("langfuse is down")


@pytest.mark.parametrize(
    "secret",
    ["jane.doe@vendor.example", "+1 415-555-0133", "(415) 555-0133", "123-45-6789",
     "sk-lf-1234567890abcdef", "Bearer abc.def-ghi", "password: hunter2hunter2"],
)  # fmt: skip
def test_secrets_and_personal_data_are_redacted(secret):
    assert secret not in json.dumps(redact({"note": f"contact {secret} today"}))


def test_redaction_keeps_useful_values():
    value = {"input_tokens": 12, "at": "2026-12-23T10:15:30+00:00", "case": "case-001",
             "sha": "a1" * 32, "id": "3f2b8c1e-1234-4abc-9def-001122334455"}  # fmt: skip
    assert redact(value) == value
    assert redact({"api_key": "x"}) == {"api_key": REDACTED}


def test_span_redacts_and_marks_errors():
    client = FakeClient()
    tracer = LangfuseTracer(client, base_metadata={"harness_version": "v1"})
    with pytest.raises(ValueError):
        with tracer.span("s", input={"to": "a@b.example"}):
            raise ValueError("failed for a@b.example")
    fields = client.spans[0][2].fields
    assert fields["level"] == "ERROR"
    assert fields["metadata"] == {"harness_version": "v1", "failure_code": "ValueError"}
    assert "a@b.example" not in json.dumps(fields)


def test_langfuse_outage_never_breaks_a_run():
    tracer = LangfuseTracer(BrokenClient())
    with tracer.span("s") as span:
        span.update(output="x")
        result = 42
    tracer.score("ok", 1, trace_id="t")
    tracer.flush()
    assert result == 42 and tracer.current_trace_id() is None


def test_outage_does_not_hide_application_errors():
    with pytest.raises(KeyError):
        with LangfuseTracer(BrokenClient()).span("s"):
            raise KeyError("real error")


def test_real_client_applies_mask_hook():
    settings = Settings(
        _env_file=None, LANGFUSE_PUBLIC_KEY="pk-lf-test", LANGFUSE_SECRET_KEY="sk-lf-test",
        LANGFUSE_BASE_URL="http://localhost:9",
    )  # fmt: skip
    client = LangfuseTracer.from_settings(settings)._client
    assert client._mask(data={"m": "a@b.example"}) == {"m": REDACTED}


def test_generation_records_usage_cost_and_no_evidence_text():
    client = FakeClient()
    turn = ModelTurn(
        text="done", cost_usd=0.01,
        usage=TokenUsage(input_tokens=1000, cached_tokens=400, output_tokens=50),
    )  # fmt: skip
    model = TracedModel(ScriptedModel(lambda _: turn), LangfuseTracer(client))
    model.complete(
        ModelRequest(instructions="i", input_items=[user_message("SECRET EVIDENCE")], purpose="uc1")
    )
    name, kind, span = client.spans[0]
    assert (name, kind) == ("uc1", "generation")
    assert span.fields["usage_details"] == {
        "input": 600, "input_cached": 400, "output": 50, "total": 1050,
    }  # fmt: skip
    expected = (600 * 0.75 + 400 * 0.075 + 50 * 4.5) * 1.1 / 1e6
    assert span.fields["cost_details"]["total"] == pytest.approx(expected)
    assert "SECRET EVIDENCE" not in json.dumps(span.fields)


def test_replay_costs_nothing():
    turn = ReplayModel([ModelTurn(text="x", cost_usd=0.5)], source="run-1").complete(
        ModelRequest(instructions="i", input_items=[user_message("hi")])
    )
    assert turn.cost_usd == 0


def test_content_ref_has_no_text():
    assert set(content_ref("hello")) == {"sha256", "chars"}


def test_audit_chain_detects_tampering(audit_log):
    for n in range(3):
        audit_log.append(
            tenant_id="t", case_id="c", actor_id="a", actor_role="r", action="x",
            outcome=AuditOutcome.SUCCEEDED, details={"n": n, "mail": "a@b.example"},
        )  # fmt: skip
    audit_log.verify()
    assert audit_log.events[0].details["mail"] == REDACTED
    audit_log._events[1] = audit_log._events[1].model_copy(update={"details": {"n": 99}})
    with pytest.raises(AuditIntegrityError):
        audit_log.verify()
