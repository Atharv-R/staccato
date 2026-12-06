"""Check a song plan against its genre profile.

Errors are things the realizer cannot play: a drum pattern, bass pattern or chord
rhythm the genre does not define. Warnings are unusual but allowed, such as a tempo
outside the genre's usual range. A tempo the request asked for is never a warning:
the request wins.

This becomes one of the hard rules when the theory verifiers are built.
"""

from dataclasses import dataclass
from typing import Literal

from staccato.genres import load_genre
from staccato.schema import SongPlan


@dataclass(frozen=True)
class GenreIssue:
    level: Literal["error", "warning"]
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


def _options(names) -> str:
    return ", ".join(names)


def check_against_genre(plan: SongPlan) -> list[GenreIssue]:
    profile = load_genre(plan.genre)
    issues: list[GenreIssue] = []

    def error(where: str, message: str) -> None:
        issues.append(GenreIssue("error", where, message))

    patterns = profile.drum_patterns
    if plan.parts.drums and plan.parts.drums.pattern not in patterns:
        error(
            "parts.drums.pattern",
            f"'{plan.parts.drums.pattern}' is not a {plan.genre} drum pattern "
            f"(choose from: {_options(patterns)})",
        )
    for s in plan.sections:
        override = s.overrides.drum_pattern
        if override and override not in patterns:
            error(
                f"sections.{s.name}.overrides.drum_pattern",
                f"'{override}' is not a {plan.genre} drum pattern "
                f"(choose from: {_options(patterns)})",
            )

    if plan.parts.bass and plan.parts.bass.pattern not in profile.bass_patterns:
        error(
            "parts.bass.pattern",
            f"'{plan.parts.bass.pattern}' is not a {plan.genre} bass pattern "
            f"(choose from: {_options(profile.bass_patterns)})",
        )
    if plan.parts.chords and plan.parts.chords.rhythm not in profile.chord_rhythms:
        error(
            "parts.chords.rhythm",
            f"'{plan.parts.chords.rhythm}' is not a {plan.genre} chord rhythm "
            f"(choose from: {_options(profile.chord_rhythms)})",
        )

    low, high = profile.bpm_range
    requested = plan.request.bpm is not None and plan.request.bpm == plan.bpm
    if not low <= plan.bpm <= high and not requested:
        issues.append(
            GenreIssue(
                "warning",
                "bpm",
                f"{plan.bpm} BPM is outside the usual {plan.genre} range ({low}-{high}); "
                "fine if intended, but the request did not ask for it",
            )
        )
    return issues
