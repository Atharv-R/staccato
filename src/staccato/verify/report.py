"""What the verifiers report: issues, each tied to a named rule.

Two tiers of rule:
    hard   never waived. The plan must fit its genre and honour the request.
    style  music theory habits (stay in key, end on a cadence, ...). A plan may break
           one on purpose by declaring a deviation with a reason, or because the
           request asks for it (`request.waived_rules`).

Each issue has a status:
    error     must be fixed before the plan passes
    warning   unusual but allowed
    accepted  a style rule broken on purpose; shown with the reason, does not fail

An issue can carry a fix: a producer note with a JSON Patch that applies it.
"""

from typing import Literal

from pydantic import BaseModel

from staccato.schema import ProducerNote

Tier = Literal["hard", "style"]
Status = Literal["error", "warning", "accepted"]


class Issue(BaseModel):
    rule: str
    tier: Tier
    status: Status = "error"
    where: str
    message: str
    fix: ProducerNote | None = None
    reason: str | None = None  # why an accepted issue is allowed
    # What a deviation must name to cover this issue.
    section: str | None = None
    chord: int | None = None  # 1-based, as in deviations
    part: str | None = None

    def __str__(self) -> str:
        return f"{self.rule} ({self.tier}) at {self.where}: {self.message}"


class Report(BaseModel):
    issues: list[Issue] = []

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.status == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.status == "warning"]

    @property
    def accepted(self) -> list[Issue]:
        return [i for i in self.issues if i.status == "accepted"]

    @property
    def passed(self) -> bool:
        return not self.errors

    def rules_broken(self) -> set[str]:
        return {i.rule for i in self.errors}

    def lines(self) -> list[str]:
        """The report as text, errors first, for the terminal."""
        out = []
        for issue in self.errors:
            out.append(f"✗ {issue}")
            if issue.fix:
                out.append(f"    fix: {issue.fix.message}")
        for issue in self.warnings:
            out.append(f"! {issue}")
        for issue in self.accepted:
            out.append(f"• {issue}")
            out.append(f"    on purpose: {issue.reason}")
        return out

    def summary(self) -> dict:
        """The report as plain JSON, for tool results and logs."""

        def short(issue: Issue) -> dict:
            out = {"rule": issue.rule, "tier": issue.tier, "where": issue.where}
            out["message"] = issue.message
            if issue.fix:
                out["fix"] = issue.fix.model_dump(mode="json")
            if issue.reason:
                out["on_purpose"] = issue.reason
            return out

        return {
            "passed": self.passed,
            "errors": [short(i) for i in self.errors],
            "warnings": [short(i) for i in self.warnings],
            "accepted": [short(i) for i in self.accepted],
        }
