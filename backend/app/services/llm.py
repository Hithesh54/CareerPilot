"""Structured calls to the local Ollama server. No tools are ever offered."""

from typing import TypeVar

from ollama import Client
from pydantic import BaseModel, ValidationError

HOST = "http://127.0.0.1:11434"
EVAL_MODEL = "qwen3:8b"
DRAFT_MODEL = "qwen3.6:27b-q4_K_M"
# Stops a repeating answer from running on for minutes.
MAX_OUTPUT = {EVAL_MODEL: 700, DRAFT_MODEL: 1800}
CONTEXT = {EVAL_MODEL: 8192, DRAFT_MODEL: 12288}
ATTEMPTS = 2

T = TypeVar("T", bound=BaseModel)


class ModelOutputError(Exception):
    """The model did not return usable output."""


def client() -> Client:
    return Client(host=HOST, timeout=900)


def with_allowed_ids(schema: dict, ids: list[str]) -> dict:
    """Limit every evidence field to real fact IDs."""

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "evidence_ids" and isinstance(value, dict) and "items" in value:
                    value["items"] = {"type": "string", "enum": ids}
                elif key == "evidence_id" and isinstance(value, dict):
                    node[key] = {"type": "string", "enum": ids}
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    if ids:
        walk(schema)
    return schema


def ask(
    model: str, output: type[T], system: str, user: str, ids: list[str] | None = None,
    temperature: float = 0,
) -> T:
    schema = with_allowed_ids(output.model_json_schema(), ids or [])
    problem = ""
    for attempt in range(ATTEMPTS):
        response = client().chat(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            format=schema,
            think=False,
            options={
                "num_ctx": CONTEXT[model],
                "num_predict": MAX_OUTPUT[model],
                "temperature": temperature + 0.3 * attempt,
            },
            keep_alive="5m",
        )
        try:
            return output.model_validate_json(response.message.content or "")
        except ValidationError as exc:
            problem = f"{exc.error_count()} errors, first: {exc.errors()[0]['msg']}"
    raise ModelOutputError(f"{model} returned malformed output: {problem}")


def unload(model: str) -> None:
    client().generate(model=model, prompt="", keep_alive=0)
