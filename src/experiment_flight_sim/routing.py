"""Routing-log wrapper for agent steps.

Every agent step (Parse, Plan, Simulate, Recommend) should run inside
``RoutingLog.step`` so the demo can show which model ran, how long it took,
and how many tokens it used.

Nexus Auto's response shape is still an open question, so ``add_usage``
accepts either a mapping or an object and understands both the
``prompt_tokens``/``completion_tokens`` and ``input_tokens``/``output_tokens``
conventions. If a call cannot report the model, pass ``model="auto"`` and the
log will show that verbatim.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd

ROUTING_COLUMNS: tuple[str, ...] = (
    "step",
    "model",
    "seconds",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "status",
)


def _get(source: Any, *names: str) -> Any:
    for name in names:
        if isinstance(source, Mapping) and name in source:
            return source[name]
        if hasattr(source, name):
            return getattr(source, name)
    return None


def _extract_usage(usage: Any) -> tuple[int | None, int | None, int | None]:
    """Pull prompt/completion/total tokens out of a mapping or response object."""
    if usage is None:
        return None, None, None

    nested = _get(usage, "usage")
    if nested is not None and nested is not usage:
        usage = nested

    prompt = _get(usage, "prompt_tokens", "input_tokens")
    completion = _get(usage, "completion_tokens", "output_tokens")
    total = _get(usage, "total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return prompt, completion, total


@dataclass
class StepRecord:
    """One logged agent step."""

    step: str
    model: str
    seconds: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    status: str = "ok"
    error: str | None = None

    def add_usage(self, usage: Any) -> None:
        """Record token usage from a model response or its ``usage`` object."""
        self.prompt_tokens, self.completion_tokens, self.total_tokens = _extract_usage(usage)


class RoutingLog:
    """Collects ``StepRecord`` entries for the routing-log panel."""

    def __init__(self) -> None:
        self._records: list[StepRecord] = []

    @contextmanager
    def step(self, step: str, model: str = "auto") -> Iterator[StepRecord]:
        """Time a step; records ok or error status and re-raises on failure.

        Example
        -------
        >>> log = RoutingLog()
        >>> with log.step("parse", model="fast") as record:
        ...     response = call_model(prompt)
        ...     record.add_usage(response)
        """
        record = StepRecord(step=step, model=model)
        start = time.perf_counter()
        try:
            yield record
        except Exception as exc:
            record.status = "error"
            record.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            record.seconds = round(time.perf_counter() - start, 3)
            self._records.append(record)

    def record(
        self,
        step: str,
        model: str,
        seconds: float,
        usage: Any = None,
        status: str = "ok",
    ) -> StepRecord:
        """Log a step whose timing was measured elsewhere."""
        record = StepRecord(step=step, model=model, seconds=round(seconds, 3), status=status)
        record.add_usage(usage)
        self._records.append(record)
        return record

    @property
    def records(self) -> list[StepRecord]:
        return list(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self) -> Iterator[StepRecord]:
        return iter(self._records)

    def to_dataframe(self) -> pd.DataFrame:
        """One row per step, in call order."""
        rows = [asdict(record) for record in self._records]
        return pd.DataFrame(rows, columns=list(ROUTING_COLUMNS))

    def totals(self) -> dict[str, int | float]:
        """Aggregate seconds and tokens across all logged steps."""
        return {
            "steps": len(self._records),
            "seconds": round(sum(r.seconds for r in self._records), 3),
            "prompt_tokens": sum(r.prompt_tokens or 0 for r in self._records),
            "completion_tokens": sum(r.completion_tokens or 0 for r in self._records),
            "total_tokens": sum(r.total_tokens or 0 for r in self._records),
        }
