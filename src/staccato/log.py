"""The run log: one JSON line per run in runs/runs.jsonl.

Every number in the eval (pass rate, retries, cost, latency) is computed from
these records, so they come from real runs rather than estimates.
"""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from staccato.config import Prices


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class RunRecord(BaseModel):
    run_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    kind: Literal["plan", "revise", "chat"] = "plan"  # a new song, a change, a chat turn
    started_at: str = Field(default_factory=_now)
    prompt: str
    model: str
    plan: dict[str, Any] | None = None
    issues_by_try: list[list[dict[str, Any]]] = []  # one list of issues per attempt
    retries: int = 0
    repaired: bool = False  # passed only after applying the verifiers' automatic fixes
    code_fixes: list[str] = []  # bookkeeping code fixed before checking, per try
    target: str | None = None  # revisions: the part of the plan aimed at; chat: the step
    changed: list[str] = []  # revisions: JSON Pointers to everything that changed
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0  # prompt to playable session
    step_latency_s: dict[str, float] = {}  # time spent in each step of the flow
    passed: bool = False
    error: str | None = None


def append_run(record: RunRecord, path: Path) -> None:
    """Add one record to the end of the log, creating the file if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(record.model_dump_json() + "\n")


def read_runs(path: Path) -> list[RunRecord]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [RunRecord.model_validate_json(line) for line in lines if line.strip()]


@contextmanager
def timed(record: RunRecord, step: str) -> Iterator[None]:
    """Record how long a block of code takes: `with timed(rec, "plan"): ...`"""
    start = time.perf_counter()
    try:
        yield
    finally:
        record.step_latency_s[step] = round(time.perf_counter() - start, 4)


def cost_usd(tokens_in: int, tokens_out: int, prices: Prices) -> float:
    return (tokens_in * prices.input + tokens_out * prices.output) / 1_000_000
