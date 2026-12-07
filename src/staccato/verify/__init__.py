"""The verifiers: check a song plan against named rules and report every issue at once.

    report = verify(plan)
    report.passed      # no errors
    report.lines()     # for the terminal

Rules run in the order of RULES. Plan rules read the plan; note rules read the
realized session (realized here unless one is passed in, and skipped if the plan does
not fit its genre, since it cannot be played).

Hard rules are always errors when broken. A broken style rule is accepted when the
plan declares it as a deviation (with a reason) or the request waives it; otherwise
it is an error the planner must fix or declare.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from staccato.realize import realize
from staccato.schema import Deviation, SongPlan
from staccato.session.model import Session
from staccato.verify.hard import genre_fit, request_honoured
from staccato.verify.notes import melody_harmony, voice_leading
from staccato.verify.report import Issue, Report, Tier
from staccato.verify.style import cadence, in_key, melody_leap


@dataclass(frozen=True)
class Rule:
    tier: Tier
    reads: Literal["plan", "notes"]
    check: Callable[..., list[Issue]]  # check(plan) or check(plan, session)


RULES: dict[str, Rule] = {
    "genre_fit": Rule("hard", "plan", genre_fit),
    "request_honoured": Rule("hard", "plan", request_honoured),
    "in_key": Rule("style", "plan", in_key),
    "cadence": Rule("style", "plan", cadence),
    "melody_leap": Rule("style", "plan", melody_leap),
    "voice_leading": Rule("style", "notes", voice_leading),
    "melody_harmony": Rule("style", "notes", melody_harmony),
}


def _covers(d: Deviation, issue: Issue) -> bool:
    # An issue with no section (the melody's motif) is covered from any section.
    return (
        d.rule == issue.rule
        and (issue.section is None or d.section == issue.section)
        and (d.chord is None or d.chord == issue.chord)
        and (d.part is None or issue.part is None or d.part == issue.part)
    )


def verify(plan: SongPlan, session: Session | None = None, seed: int = 7) -> Report:
    issues: list[Issue] = []
    used: set[int] = set()  # deviations that cover at least one issue

    found: list[Issue] = []
    for rule in RULES.values():
        if rule.reads == "plan":
            found += rule.check(plan)
    playable = not any(i.rule == "genre_fit" and i.status == "error" for i in found)
    if playable:
        session = session or realize(plan, seed=seed)
        for rule in RULES.values():
            if rule.reads == "notes":
                found += rule.check(plan, session)

    for issue in found:
        if issue.tier == "style":
            covering = [i for i, d in enumerate(plan.deviations) if _covers(d, issue)]
            if covering:
                used.update(covering)
                issue.status = "accepted"
                issue.reason = plan.deviations[covering[0]].why
            elif issue.rule in plan.request.waived_rules:
                issue.status = "accepted"
                issue.reason = "the request asks to break this rule"
        issues.append(issue)

    # A deviation for a rule we check, that covers nothing, is probably a mistake.
    for i, d in enumerate(plan.deviations):
        if d.rule in RULES and i not in used:
            where = f"section '{d.section}'" + (f", chord {d.chord}" if d.chord else "")
            issues.append(
                Issue(
                    rule=d.rule,
                    tier="style",
                    status="warning",
                    where=f"deviations[{i}]",
                    message=f"declares a deviation at {where}, but nothing there breaks it",
                )
            )
    return Report(issues=issues)


__all__ = ["RULES", "Issue", "Report", "verify"]
