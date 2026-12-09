"""The revision eval: plain-English changes to the example plans, scored on whether
each change stays inside its target and does what was asked.

    eval/revisions.jsonl         one change per line: the plan, the words, and
                                   `within`: the paths the change may touch
    eval/results/revisions/*.jsonl  one run per change, per model

A revision succeeds when it passes every check, touches nothing outside `within`
(the request, which code keeps in step, and declared deviations do not count), and
does what the case checks for: a value set, a part muted or unmuted, a number up or
down. Subjective changes ("brighter chorus") are checked on scope alone.
"""

import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import Field

from staccato.brain import planner
from staccato.brain.llm import ChatModel
from staccato.brain.prompt import EXAMPLES
from staccato.brain.revise import revise
from staccato.config import Settings
from staccato.log import RunRecord, read_runs
from staccato.schema import SongPlan, load_plan
from staccato.schema.models import Strict
from staccato.schema.patch import inside, resolve

MANAGED = ("/request", "/deviations")  # changed by code, or declarations: never out of scope


class RevisionCase(Strict):
    id: str = Field(pattern=r"^[a-z]+-r\d{2}$")
    plan: str = Field(description="An example plan in examples/plans/good")
    text: str = Field(min_length=1)
    within: list[str] = Field(min_length=1, description="Paths the change may touch")
    values: dict[str, Any] = {}  # path -> the value it must have afterwards
    includes: dict[str, Any] = {}  # path of a list -> an item it must now contain
    excludes: dict[str, Any] = {}  # path of a list -> an item it must no longer contain
    increases: list[str] = []  # paths whose number must go up
    decreases: list[str] = []  # ...or down
    changes: list[str] = []  # paths whose value must differ

    @property
    def genre(self) -> str:
        return self.id.split("-")[0]

    def base(self) -> SongPlan:
        return load_plan(EXAMPLES / self.plan)


def load_revision_cases(path: Path) -> list[RevisionCase]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    cases = [RevisionCase.model_validate_json(line) for line in lines if line.strip()]
    for field in ("id", "text"):
        values = [getattr(c, field) for c in cases]
        repeated = sorted({v for v in values if values.count(v) > 1})
        if repeated:
            raise ValueError(f"{path}: each case needs a unique {field}; repeated: {repeated}")
    return cases


def _get(data: dict, path: str) -> Any:
    try:
        return resolve(data, path)
    except ValueError:
        return None


def unmet(case: RevisionCase, before: SongPlan, after: SongPlan) -> list[str]:
    """What the case checks for that the revised plan does not do."""
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    out = [f"{p} is {_get(new, p)!r}, not {v!r}" for p, v in case.values.items()
           if _get(new, p) != v]  # fmt: skip
    out += [f"{p} lacks {v!r}" for p, v in case.includes.items() if v not in (_get(new, p) or [])]
    out += [f"{p} still has {v!r}" for p, v in case.excludes.items() if v in (_get(new, p) or [])]
    for p in case.increases:
        if not (_get(new, p) or 0) > (_get(old, p) or 0):
            out.append(f"{p} did not go up")
    for p in case.decreases:
        if not (_get(new, p) or 0) < (_get(old, p) or 0):
            out.append(f"{p} did not go down")
    out += [f"{p} did not change" for p in case.changes if _get(new, p) == _get(old, p)]
    return out


@dataclass
class RevisionScore:
    case: RevisionCase
    record: RunRecord
    outside: list[str]  # changed paths outside `within`
    not_done: list[str]  # checks the revision did not meet

    @property
    def passed(self) -> bool:
        return self.record.passed

    @property
    def precise(self) -> bool:
        return self.passed and not self.outside

    @property
    def done(self) -> bool:
        return self.passed and not self.not_done

    @property
    def success(self) -> bool:
        return self.precise and self.done

    @property
    def target_right(self) -> bool:
        t = self.record.target
        # The allowed scope or something narrower; a broader target is not right.
        return t is not None and any(inside(t, w) for w in self.case.within)

    @property
    def misses(self) -> list[str]:
        if not self.passed:
            last = self.record.issues_by_try[-1] if self.record.issues_by_try else []
            return ["no revision passed: " + "; ".join(i["message"][:90] for i in last[:2])]
        return [f"changed {p}, outside {', '.join(self.case.within)}" for p in self.outside] + [
            f"not done: {m}" for m in self.not_done
        ]


def score_revision(case: RevisionCase, record: RunRecord) -> RevisionScore:
    if not record.passed or record.plan is None:
        return RevisionScore(case, record, [], [])
    allowed = [*case.within, *MANAGED]
    outside = [p for p in record.changed if not any(inside(p, a) for a in allowed)]
    after = SongPlan.model_validate(record.plan)
    return RevisionScore(case, record, outside, unmet(case, case.base(), after))


def score_revisions(cases: list[RevisionCase], records: list[RunRecord]) -> list[RevisionScore]:
    runs = {r.prompt: r for r in records if r.error is None and r.issues_by_try}
    return [score_revision(c, runs[c.text]) for c in cases if c.text in runs]


@dataclass
class RevisionSummary:
    name: str
    scores: list[RevisionScore]
    total_cases: int

    def rate(self, test, scores=None) -> float | None:
        group = self.scores if scores is None else scores
        return sum(1 for s in group if test(s)) / len(group) if group else None

    @property
    def mean_tries(self) -> float | None:
        if not self.scores:
            return None
        return statistics.mean(len(s.record.issues_by_try) for s in self.scores)

    def latency(self, q: float) -> float | None:
        times = sorted(s.record.latency_s for s in self.scores)
        return times[min(len(times) - 1, round(q * (len(times) - 1)))] if times else None


def run_revisions(
    cases: list[RevisionCase],
    settings: Settings,
    results: Path,
    model: ChatModel | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """Run every case not already in `results` (one revision each). Returns how many ran."""
    done = {r.prompt for r in read_runs(results) if r.error is None and r.issues_by_try}
    todo = [c for c in cases if c.text not in done]
    if len(todo) < len(cases):
        say(f"{len(cases) - len(todo)} of {len(cases)} revisions already done; resuming")
    if not todo:
        return 0
    settings = settings.model_copy(update={"runs_log": results})
    model = model or planner.model_for(settings)
    start = time.perf_counter()
    for n, case in enumerate(todo, 1):
        result = revise(case.base(), case.text, settings, model)
        scored = score_revision(case, result.record)
        outcome = "✓ success" if scored.success else "✗ " + "; ".join(scored.misses)[:120]
        left = (time.perf_counter() - start) / n * (len(todo) - n)
        say(
            f"[{n}/{len(todo)}] {case.id}: {outcome} ({len(result.record.issues_by_try)} "
            f"tries, {result.record.latency_s:.0f}s, about {left / 60:.0f} min left)"
        )
    return len(todo)
