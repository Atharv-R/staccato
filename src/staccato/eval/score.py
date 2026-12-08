"""Score runs against the prompt set.

A run succeeds when its plan passes every rule AND gives the person what they asked
for: the genre, key, mode, tempo and length in `expect`, and every rule the prompt
asked to break, actually broken and declared. Passing the rules alone is not enough:
a plan that ignores the request can pass every theory check.
"""

import statistics
from collections import Counter
from dataclasses import dataclass, field

from staccato.eval.cases import Case
from staccato.log import RunRecord
from staccato.schema import SongPlan
from staccato.theory import pitch_class
from staccato.verify import verify
from staccato.verify.hard import length_tolerance


@dataclass
class Score:
    case: Case
    record: RunRecord
    plan: SongPlan | None
    passed: bool  # every rule, after retries (and repair, if it was needed)
    first_try: bool  # every rule on the first try: the same as running with no retry loop
    honoured: dict[str, bool]  # each expected field: did the plan get it right?
    breaks: dict[str, bool]  # each rule the prompt asked to break: broken and declared?
    first_try_problems: set[str]  # rules (or "json", "schema") the first try broke
    final_problems: set[str]  # what was still wrong at the end, if it failed

    @property
    def tries(self) -> int:
        return len(self.record.issues_by_try)

    @property
    def success(self) -> bool:
        return self.passed and all(self.honoured.values()) and all(self.breaks.values())

    @property
    def misses(self) -> list[str]:
        """Why this run is not a success, in a few words each."""
        out = sorted(self.final_problems) if not self.passed else []
        out += [f"wrong {f}" for f, ok in self.honoured.items() if not ok]
        out += [f"did not break {r}" for r, ok in self.breaks.items() if not ok]
        return out


def _problems(issues: list[dict]) -> set[str]:
    return {i.get("rule") or i["stage"] for i in issues}


def honoured(case: Case, plan: SongPlan | None) -> dict[str, bool]:
    want = case.expect.fields()
    if plan is None:
        return {f: False for f in want}
    got = {}
    for f, value in want.items():
        if f == "key":
            got[f] = pitch_class(plan.key) == pitch_class(value)  # Eb and D# are one key
        elif f == "length_bars":
            got[f] = abs(plan.total_bars - value) <= length_tolerance(value)
        else:
            got[f] = getattr(plan, f) == value
    return got


def score(case: Case, record: RunRecord, seed: int = 7) -> Score:
    plan = SongPlan.model_validate(record.plan) if record.plan else None
    report = verify(plan, seed=seed) if plan else None
    accepted = {i.rule for i in report.accepted} if report else set()
    first = record.issues_by_try[0] if record.issues_by_try else [{"stage": "error"}]
    last = record.issues_by_try[-1] if record.issues_by_try else [{"stage": "error"}]
    if record.passed:
        final = set()
    elif report is not None:
        final = report.rules_broken()
    else:
        final = _problems(last)
    return Score(
        case=case,
        record=record,
        plan=plan,
        passed=record.passed,
        first_try=bool(record.issues_by_try) and not record.issues_by_try[0],
        honoured=honoured(case, plan),
        breaks={rule: rule in accepted for rule in case.expect.breaks},
        first_try_problems=_problems(first),
        final_problems=final,
    )


def latest_runs(records: list[RunRecord]) -> dict[str, RunRecord]:
    """The last finished run for each prompt text. Runs that stopped early (the model was
    down, or Ctrl-C) are skipped, so a rerun tries those prompts again."""
    return {r.prompt: r for r in records if r.error is None and r.issues_by_try}


def score_all(cases: list[Case], records: list[RunRecord], seed: int = 7) -> list[Score]:
    runs = latest_runs(records)
    return [score(c, runs[c.text], seed) for c in cases if c.text in runs]


def _rate(scores: list[Score], test) -> float | None:
    return sum(1 for s in scores if test(s)) / len(scores) if scores else None


def _progressions(plan: SongPlan) -> tuple:
    return tuple(tuple(c.rn for c in s.chords) for s in plan.sections)


@dataclass
class Summary:
    """One configuration's results: a model, or the baseline."""

    name: str
    scores: list[Score]
    total_cases: int
    rule_counts: Counter = field(default_factory=Counter)

    def __post_init__(self):
        for s in self.scores:
            self.rule_counts.update(s.first_try_problems)

    @property
    def ran(self) -> int:
        return len(self.scores)

    def rate(self, test, scores: list[Score] | None = None) -> float | None:
        return _rate(self.scores if scores is None else scores, test)

    @property
    def passed(self) -> float | None:
        return self.rate(lambda s: s.passed)

    @property
    def first_try(self) -> float | None:
        return self.rate(lambda s: s.first_try)

    @property
    def without_repair(self) -> float | None:
        return self.rate(lambda s: s.passed and not s.record.repaired)

    @property
    def success(self) -> float | None:
        return self.rate(lambda s: s.success)

    @property
    def fixed_by_code(self) -> float | None:
        return self.rate(lambda s: bool(s.record.code_fixes))

    @property
    def honoured(self) -> float | None:
        return self.rate(lambda s: all(s.honoured.values()))

    @property
    def breaks(self) -> float | None:
        asked = [s for s in self.scores if s.breaks]
        return self.rate(lambda s: all(s.breaks.values()), asked)

    @property
    def mean_tries(self) -> float | None:
        return statistics.mean(s.tries for s in self.scores) if self.scores else None

    def latency(self, q: float) -> float | None:
        times = sorted(s.record.latency_s for s in self.scores)
        if not times:
            return None
        return times[min(len(times) - 1, round(q * (len(times) - 1)))]

    @property
    def tokens(self) -> float | None:
        if not self.scores:
            return None
        return statistics.mean(s.record.tokens_in + s.record.tokens_out for s in self.scores)

    @property
    def cost(self) -> float | None:
        return statistics.mean(s.record.cost_usd for s in self.scores) if self.scores else None

    @property
    def variety(self) -> float | None:
        """Distinct chord progressions per plan: 1.0 means no two songs share their chords."""
        plans = [s.plan for s in self.scores if s.plan is not None and s.passed]
        return len({_progressions(p) for p in plans}) / len(plans) if plans else None
