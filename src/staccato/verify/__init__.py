"""The verifiers: check a song plan against named rules and report every issue at once.

    report = verify(plan)
    report.passed      # no errors
    report.lines()     # for the terminal

Rules run in the order of RULES. Hard rules are always errors when broken. A broken
style rule is accepted when the plan declares it as a deviation (with a reason) or
the request waives it; otherwise it is an error the planner must fix or declare.
"""

from collections.abc import Callable

from staccato.schema import Deviation, SongPlan
from staccato.verify.hard import genre_fit, request_honoured
from staccato.verify.report import Issue, Report, Tier
from staccato.verify.style import cadence, in_key

RULES: dict[str, tuple[Tier, Callable[[SongPlan], list[Issue]]]] = {
    "genre_fit": ("hard", genre_fit),
    "request_honoured": ("hard", request_honoured),
    "in_key": ("style", in_key),
    "cadence": ("style", cadence),
}


def _covers(d: Deviation, issue: Issue) -> bool:
    return (
        d.rule == issue.rule
        and d.section == issue.section
        and (d.chord is None or d.chord == issue.chord)
        and (d.part is None or issue.part is None or d.part == issue.part)
    )


def verify(plan: SongPlan) -> Report:
    issues: list[Issue] = []
    used: set[int] = set()  # deviations that cover at least one issue

    for tier, check in RULES.values():
        for issue in check(plan):
            if tier == "style":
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
