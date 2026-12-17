"""Thin client for Fireworks Nexus Auto.

Nexus Auto is OpenAI-compatible: point the OpenAI SDK at
``https://api.fireworks.ai/inference/v1`` and call it with model ``"auto"``.
The response's ``model`` field names the model Nexus actually served, which is
what the routing log displays.

API key resolution order: an explicit ``secrets`` mapping (the app passes
Streamlit's ``st.secrets`` in a deployment), then the ``FIREWORKS_API_KEY``
environment variable, then a ``KEY=VALUE`` line in a ``.env`` file in the
working directory (the file is gitignored).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openai import OpenAI

from experiment_flight_sim.routing import RoutingLog, extract_usage

DEFAULT_BASE_URL = "https://api.fireworks.ai/inference/v1"
AUTO_MODEL = "auto"
# Nexus Auto may route to reasoning models whose hidden reasoning tokens count
# against max_tokens. deepseek-v4p1-flash used 1,009-1,024 reasoning tokens on
# an intake turn, leaving 0-51 chars of answer at a 1,024 cap
# (finish_reason="length"). Only generated tokens are billed, so a roomy cap
# costs nothing on calls that finish early.
DEFAULT_MAX_TOKENS = 4096


@dataclass(frozen=True)
class NexusResponse:
    """One Nexus completion, with the info the routing log needs."""

    text: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    # "stop" when the model finished; "length" when max_tokens cut it off.
    finish_reason: str | None = None


def find_api_key(secrets: Mapping[str, Any] | None = None) -> str | None:
    """Return the Fireworks API key from secrets, the environment, or .env."""
    if secrets is not None:
        secret_key = secrets.get("FIREWORKS_API_KEY")
        if secret_key and str(secret_key).strip():
            return str(secret_key).strip()

    env_key = os.environ.get("FIREWORKS_API_KEY")
    if env_key and env_key.strip():
        return env_key.strip()

    env_file = Path(".env")
    if env_file.is_file():
        for line in env_file.read_text().splitlines():
            if line.startswith("FIREWORKS_API_KEY="):
                value = line.split("=", 1)[1].strip().strip("'\"")
                return value or None
    return None


class NexusClient:
    """Chat-completions client for Nexus Auto, with routing-log integration.

    ``client`` is injectable so tests can pass a fake OpenAI-style client and
    stay offline.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        model: str = AUTO_MODEL,
        client: Any = None,
    ) -> None:
        self.model = model
        self._client = client or OpenAI(api_key=api_key, base_url=base_url)

    @classmethod
    def from_env(
        cls, secrets: Mapping[str, Any] | None = None, **kwargs: Any
    ) -> NexusClient | None:
        """Build a client if a key is available, else ``None``."""
        api_key = find_api_key(secrets)
        if not api_key:
            return None
        return cls(api_key, **kwargs)

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        log: RoutingLog | None = None,
        step: str = "agent",
        response_format: dict[str, Any] | None = None,
    ) -> NexusResponse:
        """One chat completion, logged to ``log`` under ``step`` if given.

        ``response_format`` is passed through when given, e.g.
        ``{"type": "json_object"}`` to force a JSON reply.
        """
        if log is not None:
            with log.step(step, model=self.model) as record:
                response = self._create(
                    messages, temperature, max_tokens, response_format
                )
                record.model = response.model or self.model
                record.add_usage(getattr(response, "usage", None))
        else:
            response = self._create(messages, temperature, max_tokens, response_format)

        prompt, completion, total = extract_usage(getattr(response, "usage", None))
        choice = response.choices[0]
        return NexusResponse(
            text=choice.message.content or "",
            model=response.model or self.model,
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
            finish_reason=getattr(choice, "finish_reason", None),
        )

    def _create(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        response_format: dict[str, Any] | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        return self._client.chat.completions.create(**kwargs)
