"""Structured calls to Claude through the Claude Code command and its own sign-in.

This sends the prompt to Anthropic, so callers must leave out contact details.
"""

import json
import os
import shutil
import subprocess
import tempfile
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.services.llm import ModelOutputError, with_allowed_ids

MODEL = "claude-opus-5-6"
TIMEOUT = 300

T = TypeVar("T", bound=BaseModel)


def command() -> str:
    # Scheduled jobs run with a short PATH that leaves out Homebrew.
    found = shutil.which("claude") or shutil.which("claude", path="/opt/homebrew/bin")
    if not found:
        raise ModelOutputError("Claude Code is not installed. Run: brew install --cask claude-code")
    return found


def clean_env() -> dict[str, str]:
    """Drop API keys, which would bill an API account, and any outer session's variables."""
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_")) and k != "CLAUDECODE"
    }


def ask(output: type[T], system: str, user: str, ids: list[str] | None = None) -> T:
    schema = with_allowed_ids(output.model_json_schema(), ids or [])
    # The posting is untrusted, so Claude gets no tools, plugins or project files.
    args = [
        command(), "-p", "--safe-mode", "--strict-mcp-config", "--tools", "",
        "--no-session-persistence", "--model", MODEL, "--effort", "medium",
        "--system-prompt", system, "--json-schema", json.dumps(schema), "--output-format", "json",
    ]
    with tempfile.TemporaryDirectory() as folder:
        try:
            done = subprocess.run(
                args, input=user, capture_output=True, text=True,
                timeout=TIMEOUT, cwd=folder, env=clean_env(),
            )
        except subprocess.TimeoutExpired:
            raise ModelOutputError(f"Claude did not answer within {TIMEOUT} seconds") from None
    try:
        reply = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise ModelOutputError(f"Claude failed: {(done.stderr or done.stdout)[-300:]}") from None
    if done.returncode or reply.get("is_error"):
        raise ModelOutputError(f"Claude failed: {str(reply.get('result'))[:300]}")
    try:
        return output.model_validate(reply.get("structured_output"))
    except ValidationError as exc:
        raise ModelOutputError(f"Claude returned malformed output: {exc.errors()[0]['msg']}") from None
