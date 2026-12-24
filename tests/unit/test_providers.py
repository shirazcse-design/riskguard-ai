from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

import httpx
import openai
import pytest

from riskguard.providers.base import ModelCallError, ModelRequest, ModelTurn, user_message
from riskguard.providers.foundry import FoundryChatModel, FoundryEmbedder
from riskguard.providers.pricing import ModelTier, TokenUsage, default_prices
from riskguard.providers.scripted import ScriptedModel
from riskguard.providers.spend import SpendCapExceeded, SpendLedger
from riskguard.providers.structured import (
    StructuredOutputError,
    complete_structured,
    strict_schema,
)
from riskguard.schemas.common import StrictModel

REQUEST = ModelRequest(instructions="i", input_items=[user_message("hi")], max_output_tokens=100)
HTTP = httpx.Request("POST", "https://example.invalid")


def status_error(code: int) -> openai.APIStatusError:
    return openai.APIStatusError("boom", response=httpx.Response(code, request=HTTP), body=None)


class Item(NS):
    def model_dump(self, **_):
        return dict(self.__dict__)


def reply(text="ok", output=()):
    usage = NS(input_tokens=100, output_tokens=10, input_tokens_details=NS(cached_tokens=40))
    return NS(output_text=text, output=list(output), usage=usage, status="completed")


class FakeResponses:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def ledger(tmp_path):
    return SpendLedger(tmp_path / "spend.db")


def chat(ledger, *results):
    responses = FakeResponses(*results)
    model = FoundryChatModel(
        "dep", ModelTier.SMALL, NS(responses=responses), ledger, sleep=lambda _: None
    )
    return model, responses


# --- spend cap ---------------------------------------------------------------


def test_cap_cannot_be_raised(tmp_path):
    with pytest.raises(ValueError):
        SpendLedger(tmp_path / "s.db", cap_usd=10.01)


def test_reservation_blocks_before_the_cap_and_persists(tmp_path):
    path = tmp_path / "s.db"
    SpendLedger(path, 1.0).reserve(0.9, purpose="a", tier="small")
    with pytest.raises(SpendCapExceeded):
        SpendLedger(path, 1.0).reserve(0.2, purpose="b", tier="small")


def test_concurrent_reservations_never_exceed_the_cap(tmp_path):
    ledger = SpendLedger(tmp_path / "s.db", 1.0)

    def attempt(_):
        try:
            return bool(ledger.reserve(0.3, purpose="x", tier="small"))
        except SpendCapExceeded:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(12))) == 3


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0])
def test_invalid_amounts_are_refused(ledger, bad):
    with pytest.raises(ValueError):
        ledger.reserve(bad, purpose="x", tier="small")


def test_model_is_not_called_when_the_cap_is_reached(tmp_path):
    ledger = SpendLedger(tmp_path / "s.db", 0.000001)
    model, responses = chat(ledger, reply())
    with pytest.raises(SpendCapExceeded):
        model.complete(REQUEST)
    assert responses.calls == []


# --- chat provider -----------------------------------------------------------


def test_success_settles_actual_cost(ledger):
    model, responses = chat(ledger, reply())
    turn = model.complete(REQUEST)
    usage = TokenUsage(input_tokens=100, cached_tokens=40, output_tokens=10)
    assert turn.usage == usage
    assert ledger.committed_usd == pytest.approx(default_prices().cost(ModelTier.SMALL, usage))
    assert ledger.committed_usd < default_prices().cost(ModelTier.SMALL, model.worst_case(REQUEST))
    assert responses.calls[0]["store"] is False


def test_tool_calls_are_parsed(ledger):
    call = Item(type="function_call", call_id="c1", name="get_vendor_profile", arguments="{}")
    turn = chat(ledger, reply("", [call]))[0].complete(REQUEST)
    assert turn.tool_calls[0].name == "get_vendor_profile" and turn.text is None


def test_rejected_request_is_not_retried_or_charged(ledger):
    model, responses = chat(ledger, status_error(400))
    with pytest.raises(ModelCallError):
        model.complete(REQUEST)
    assert len(responses.calls) == 1 and ledger.committed_usd == 0


def test_rate_limit_is_retried(ledger):
    model, responses = chat(ledger, status_error(429), reply())
    assert model.complete(REQUEST).text == "ok" and len(responses.calls) == 2


def test_timeouts_stay_charged_and_retries_are_bounded(ledger):
    model, responses = chat(ledger, *[openai.APITimeoutError(HTTP)] * 5)
    with pytest.raises(ModelCallError):
        model.complete(REQUEST)
    worst = default_prices().cost(ModelTier.SMALL, model.worst_case(REQUEST))
    assert len(responses.calls) == 3
    assert ledger.committed_usd == pytest.approx(3 * worst)


def test_embedder_checks_dimensions_and_order(ledger):
    def client(size):
        data = [NS(index=1, embedding=[1.0] * size), NS(index=0, embedding=[0.0] * size)]
        response = NS(data=data, usage=NS(prompt_tokens=4))
        return NS(embeddings=NS(create=lambda **_: response))

    vectors = FoundryEmbedder("e", client(1536), ledger).embed(["a", "b"])
    assert vectors[0][0] == 0.0 and vectors[1][0] == 1.0
    with pytest.raises(ModelCallError):
        FoundryEmbedder("e", client(8), ledger).embed(["a", "b"])


# --- structured output -------------------------------------------------------


class Inner(StrictModel):
    default: str = "d"  # a property that shares its name with a schema keyword


class Out(StrictModel):
    inner: Inner
    note: str | None = None


def scripted(*texts):
    queue, seen = list(texts), []

    def policy(request):
        seen.append(request)
        return ModelTurn(text=queue.pop(0))

    return ScriptedModel(policy), seen


def test_strict_schema_closes_objects_and_keeps_property_names():
    schema = strict_schema(Out)
    assert schema["required"] == ["inner", "note"] and schema["additionalProperties"] is False
    assert schema["$defs"]["Inner"]["required"] == ["default"]


def test_strict_schema_rejects_free_form_objects():
    class Free(StrictModel):
        data: dict[str, str]

    with pytest.raises(TypeError):
        strict_schema(Free)


def test_one_repair_then_success():
    model, seen = scripted("nope", '{"inner": {"default": "x"}, "note": null}')
    output, turns = complete_structured(model, REQUEST, Out)
    assert output.inner.default == "x" and len(turns) == 2
    assert len(seen[1].input_items) > len(seen[0].input_items)


def test_second_failure_is_final():
    model, seen = scripted("nope", "still nope", "never used")
    with pytest.raises(StructuredOutputError):
        complete_structured(model, REQUEST, Out)
    assert len(seen) == 2
