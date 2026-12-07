"""The eval's prompt set: one JSON line per prompt, with what a good plan must contain.

The expectations are written by hand, not read by the planner's request reader, so the
eval checks the reader too: "seventy-five beats per minute" is in `expect`, even though
the reader only understands "75 BPM".
"""

from pathlib import Path
from typing import Literal

from pydantic import Field

from staccato.schema.models import TONIC_PATTERN, Genre, Mode, Strict, StyleRule


class Expect(Strict):
    genre: Genre | None = None
    key: str | None = Field(None, pattern=TONIC_PATTERN)
    mode: Mode | None = None
    bpm: int | None = None
    length_bars: int | None = None
    breaks: list[StyleRule] = Field(
        [], description="Style rules the prompt asks to break: the plan must break and declare them"
    )

    def fields(self) -> dict:
        """The plan fields this prompt pins down."""
        return self.model_dump(exclude_none=True, exclude={"breaks"})


class Case(Strict):
    id: str = Field(pattern=r"^[a-z]+-\d{2}$")
    level: Literal["easy", "hard"]
    kind: Literal["words", "described", "breaks", "unusual"] | None = Field(
        None,
        description="What makes a hard prompt hard: asks written in words, a genre described "
        "but not named, a rule to break on purpose, or an unusual tempo or length",
    )
    text: str = Field(min_length=1)
    expect: Expect

    @property
    def genre(self) -> str:
        return self.expect.genre or "any"


def load_cases(path: Path) -> list[Case]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    cases = [Case.model_validate_json(line) for line in lines if line.strip()]
    for field in ("id", "text"):
        values = [getattr(c, field) for c in cases]
        repeated = sorted({v for v in values if values.count(v) > 1})
        if repeated:
            raise ValueError(f"{path}: each prompt needs a unique {field}; repeated: {repeated}")
    return cases


def select(
    cases: list[Case],
    ids: list[str] | None = None,
    genre: str | None = None,
    level: str | None = None,
    limit: int | None = None,
) -> list[Case]:
    chosen = [
        c
        for c in cases
        if (not ids or c.id in ids)
        and (not genre or c.expect.genre == genre)
        and (not level or c.level == level)
    ]
    return chosen[:limit] if limit else chosen
