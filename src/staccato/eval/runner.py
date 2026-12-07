"""Run the planner on every prompt in the set, one at a time.

Each run is appended to eval/results/<label>.jsonl as soon as it finishes, so an
interrupted eval resumes where it stopped and a finished prompt is never paid for
twice. Prompts run one after another: a local model uses the whole machine, so running
two at once would not finish sooner.
"""

import re
import time
from collections.abc import Callable
from pathlib import Path

from staccato.brain import planner
from staccato.brain.llm import ChatModel
from staccato.config import Settings
from staccato.eval.cases import Case
from staccato.eval.score import latest_runs
from staccato.log import read_runs

MAX_ERRORS_IN_A_ROW = 3


def label_for(model_name: str) -> str:
    """A file name for a model: ollama/qwen3.5:9b -> ollama_qwen3.5_9b."""
    return re.sub(r"[^a-z0-9.]+", "_", model_name.lower()).strip("_")


def pending(cases: list[Case], results: Path) -> list[Case]:
    done = latest_runs(read_runs(results))
    return [c for c in cases if c.text not in done]


def run_cases(
    cases: list[Case],
    settings: Settings,
    results: Path,
    model: ChatModel | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """Run every case not already in `results`. Returns how many ran."""
    todo = pending(cases, results)
    if len(todo) < len(cases):
        say(f"{len(cases) - len(todo)} of {len(cases)} prompts already done; resuming")
    if not todo:
        return 0
    settings = settings.model_copy(update={"runs_log": results})
    model = model or planner.model_for(settings)
    errors_in_a_row, start = 0, time.perf_counter()

    for n, case in enumerate(todo, 1):
        try:
            result = planner.make_plan(case.text, settings, model)
        except RuntimeError as e:
            errors_in_a_row += 1
            say(f"[{n}/{len(todo)}] {case.id}: ✗ model error: {e}")
            if errors_in_a_row >= MAX_ERRORS_IN_A_ROW:
                raise RuntimeError(
                    f"stopped after {MAX_ERRORS_IN_A_ROW} model errors in a row; "
                    "fix the model, then run the same command again to resume"
                ) from e
            continue
        errors_in_a_row = 0
        record = result.record
        tries = len(record.issues_by_try)
        if result.passed:
            outcome = "✓ passed" + (" after repair" if record.repaired else "")
        else:
            outcome = "✗ failed"
        elapsed = time.perf_counter() - start
        left = elapsed / n * (len(todo) - n)
        say(
            f"[{n}/{len(todo)}] {case.id}: {outcome}, {tries} tr{'y' if tries == 1 else 'ies'}, "
            f"{record.latency_s:.0f}s (about {left / 60:.0f} min left)"
        )
    return len(todo)
