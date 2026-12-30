"""The planner: a request in plain English becomes a song plan that passes every rule.

    write  the model writes a plan (its shape is enforced by the JSON Schema)
    tidy   code fixes the bookkeeping: repeated sections, bars that chords do not fit
    check  the schema checks it, then the verifiers run every rule
    retry  if anything fails, the model gets the exact problems and fixes, and tries again
    repair if retries run out and every remaining problem has an automatic fix, apply them

Every attempt is logged: the problems at each try, tokens, cost, and time per step.
Those records are what the eval is computed from.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from staccato import trace
from staccato.brain.llm import ChatModel, OpenAICompatible
from staccato.brain.prompt import (
    feedback_message,
    report_problems,
    request_message,
    schema_problems,
    system_prompt,
)
from staccato.brain.request import explicit_asks, named_sounds, wants_melody
from staccato.brain.tidy import apply_sounds, drop_melody, tidy
from staccato.config import Settings
from staccato.log import RunRecord, append_run, cost_usd, timed
from staccato.schema import SongPlan
from staccato.schema.patch import apply_patch
from staccato.verify import Report, verify


@dataclass
class PlanResult:
    plan: SongPlan | None  # the last plan that was well-formed, passing or not
    report: Report | None
    record: RunRecord

    @property
    def passed(self) -> bool:
        return self.record.passed


@dataclass
class Attempt:
    plan: SongPlan | None
    report: Report | None
    problems: list[str]  # for the model, one line each
    issues: list[dict]  # for the log
    fixes: list[str] = field(default_factory=list)  # what code tidied, before checking
    text: str | None = None  # the reply after tidying, for the conversation


def model_for(settings: Settings) -> ChatModel:
    return OpenAICompatible(
        settings.model,
        temperature=settings.temperature,
        reasoning_effort=settings.reasoning_effort,
        timeout_s=settings.llm_timeout_s,
    )


def check_reply(text: str, request: str, asks: dict, seed: int) -> Attempt:
    """Parse and check one reply from the model."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        problem = f"the reply is not valid JSON ({e.msg} at line {e.lineno})"
        return Attempt(None, None, [problem], [{"stage": "json", "message": problem}])
    if not isinstance(data, dict):
        problem = "the reply must be one JSON object, the plan"
        return Attempt(None, None, [problem], [{"stage": "json", "message": problem}])

    # What the person said outright is fixed, however the model filled in `request`.
    given = data.get("request") if isinstance(data.get("request"), dict) else {}
    data["request"] = {**given, **asks, "text": request}
    fixes = drop_melody(data) if asks.get("melody") is False else []
    fixes += apply_sounds(data, named_sounds(request))
    fixes += tidy(data)
    tidied = json.dumps(data, ensure_ascii=False) if fixes else None

    try:
        plan = SongPlan.model_validate(data)
    except ValidationError as e:
        problems = schema_problems(e)
        issues = [{"stage": "schema", "message": p} for p in problems]
        return Attempt(None, None, problems, issues, fixes, tidied)

    report = verify(plan, seed=seed)
    issues = [
        {"stage": "verify", "rule": i.rule, "tier": i.tier, "where": i.where, "message": i.message}
        for i in report.errors
    ]
    return Attempt(plan, report, report_problems(report), issues, fixes, tidied)


def repair(plan: SongPlan, report: Report, seed: int) -> tuple[SongPlan, Report] | None:
    """Apply every remaining problem's automatic fix, if every problem has one."""
    if not report.errors or any(i.fix is None for i in report.errors):
        return None
    try:
        for issue in report.errors:
            plan = apply_patch(plan, issue.fix.patch)
    except (ValueError, ValidationError):
        return None
    repaired = verify(plan, seed=seed)
    return (plan, repaired) if repaired.passed else None


def make_plan(
    request: str,
    settings: Settings,
    model: ChatModel | None = None,
    progress: Callable[[int, list[str]], None] | None = None,
) -> PlanResult:
    """Write a plan for the request. `progress(try_number, problems)` is called after
    each try, so a slow local model can show what it is doing."""
    model = model or model_for(settings)
    record = RunRecord(prompt=request, model=model.name)
    start = time.perf_counter()
    # A melody is opt-in, decided by code from the words, like the tempo or key.
    asks = {**explicit_asks(request), "melody": wants_melody(request)}
    messages = [
        {"role": "system", "content": system_prompt(asks.get("genre"), asks["melody"])},
        {"role": "user", "content": request_message(request, asks["melody"])},
    ]
    schema = SongPlan.model_json_schema()
    best: Attempt | None = None

    try:
        for n in range(1, settings.max_retries + 2):
            with timed(record, f"try_{n}"), trace.purpose(f"plan try {n}"):
                reply = model.complete(messages, schema)
                with trace.span("tool", "tidy and check the plan", reply.text) as s:
                    attempt = check_reply(reply.text, request, asks, settings.seed)
                    s.output = attempt.problems
            record.tokens_in += reply.tokens_in
            record.tokens_out += reply.tokens_out
            record.issues_by_try.append(attempt.issues)
            record.retries = n - 1
            record.code_fixes += [f"try {n}: {f}" for f in attempt.fixes]
            if attempt.plan is not None:
                best = attempt
            if progress:
                progress(n, attempt.problems)
            if not attempt.problems:
                break
            messages += [
                {"role": "assistant", "content": attempt.text or reply.text},
                {"role": "user", "content": feedback_message(attempt.problems, attempt.fixes)},
            ]

        passed = best is not None and best.report is not None and best.report.passed
        if not passed and best is not None and best.report is not None:
            with timed(record, "repair"), trace.span("tool", "repair the plan"):
                fixed = repair(best.plan, best.report, settings.seed)
            if fixed:
                best = Attempt(fixed[0], fixed[1], [], [])
                record.repaired = passed = True
        record.passed = passed
        if best is not None:
            record.plan = best.plan.model_dump(mode="json")
    except RuntimeError as e:  # the model could not be reached, or refused
        record.error = str(e)
        raise
    except BaseException as e:  # Ctrl-C, or a bug: logged, but never as a finished run
        record.error = f"stopped: {type(e).__name__}"
        raise
    finally:
        record.cost_usd = cost_usd(record.tokens_in, record.tokens_out, settings.prices_per_million)
        record.latency_s = round(time.perf_counter() - start, 3)
        append_run(record, settings.runs_log)

    return PlanResult(best.plan if best else None, best.report if best else None, record)
