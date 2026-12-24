"""Structured output: strict JSON schema, one repair attempt, then a safe failure."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from riskguard.providers.base import ChatModel, ModelRequest, ModelTurn, user_message


class StructuredOutputError(RuntimeError):
    """The model did not produce valid output. Callers route the case to a human."""


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema in the strict form: closed objects, every property required, no defaults."""

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return {"$ref": node["$ref"]}
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "default":
                continue
            if key in ("properties", "$defs"):  # keys here are names, not schema keywords
                out[key] = {name: walk(child) for name, child in value.items()}
            else:
                out[key] = walk(value)
        if out.get("type") == "object":
            if "properties" not in out:
                raise TypeError("free-form objects are not allowed in structured output")
            out["additionalProperties"] = False
            out["required"] = list(out["properties"])
        return out

    return walk(model.model_json_schema())


def complete_structured[M: BaseModel](
    model: ChatModel, request: ModelRequest, output_type: type[M]
) -> tuple[M, list[ModelTurn]]:
    """Return the validated output and every turn used, so the caller can count its budget."""
    request = request.model_copy(
        update={
            "output_schema": strict_schema(output_type),
            "output_schema_name": output_type.__name__,
        }
    )
    turns: list[ModelTurn] = []
    for _ in range(2):
        turn = model.complete(request)
        turns.append(turn)
        try:
            return output_type.model_validate_json(turn.text or ""), turns
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'output'}: {e['type']}" for e in exc.errors()[:5]
            )
        request = request.model_copy(
            update={
                "input_items": [
                    *request.input_items,
                    *turn.output_items,
                    user_message(
                        f"The output failed validation ({problems}). Return corrected JSON."
                    ),
                ]
            }
        )
    raise StructuredOutputError(f"invalid {output_type.__name__} after one repair: {problems}")
