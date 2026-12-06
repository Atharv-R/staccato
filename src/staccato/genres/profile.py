"""Genre profiles: everything Staccato knows about a genre, kept as data.

Each genre is one YAML file next to this module. Adding a genre means adding a file,
plus its drum and bass templates; no agent code changes.
"""

from typing import Literal

from pydantic import Field, field_validator, model_validator

from staccato.schema.instruments import DRUM_SOUNDS, DrumKit, Instrument
from staccato.schema.models import (
    _ROMAN,
    BassPattern,
    ChordRhythm,
    Genre,
    Strict,
)

STEPS_PER_BAR = 16  # one step is a sixteenth note
GRID_CHARS = set("xX.")  # x hit, X accented hit, . rest


class DrumPattern(Strict):
    """A drum-machine grid: one string per drum, 16 steps per bar."""

    swing: float | None = Field(
        None, ge=0, le=0.25, description="Overrides the genre's swing for this pattern"
    )
    steps: dict[str, str]

    @field_validator("steps")
    @classmethod
    def _valid_grid(cls, steps: dict[str, str]) -> dict[str, str]:
        if not steps:
            raise ValueError("a drum pattern needs at least one drum")
        lengths = set()
        for drum, grid in steps.items():
            if drum not in DRUM_SOUNDS:
                raise ValueError(f"unknown drum '{drum}'; choose from {', '.join(DRUM_SOUNDS)}")
            bad = set(grid) - GRID_CHARS
            if bad:
                raise ValueError(f"{drum}: use only x, X and . in grids (found {''.join(bad)})")
            if len(grid) % STEPS_PER_BAR:
                raise ValueError(f"{drum}: a grid must be 16 steps per bar (got {len(grid)})")
            lengths.add(len(grid))
        if len(lengths) > 1:
            raise ValueError("every drum in a pattern must have the same number of steps")
        return steps

    @property
    def bars(self) -> int:
        return len(next(iter(self.steps.values()))) // STEPS_PER_BAR


class Defaults(Strict):
    drum_kit: DrumKit
    chords: Instrument
    bass: Instrument
    melody: Instrument


class GenreProfile(Strict):
    name: Genre
    description: str
    bpm_range: tuple[int, int]
    swing: float = Field(0.0, ge=0, le=0.25, description="Off-beat delay, in beats")
    ending: Literal["cadence", "turnaround", "either"] = Field(
        description="cadence: the song resolves home; turnaround: the last chord leads "
        "back to the first so it can loop; either: both are fine"
    )
    typical_sections: list[str]
    typical_progressions: list[list[str]]
    drum_patterns: dict[str, DrumPattern]
    bass_patterns: list[BassPattern]
    chord_rhythms: list[ChordRhythm]
    defaults: Defaults

    @field_validator("typical_progressions")
    @classmethod
    def _numerals(cls, progressions: list[list[str]]) -> list[list[str]]:
        for prog in progressions:
            for rn in prog:
                if not _ROMAN.match(rn):
                    raise ValueError(f"'{rn}' is not a valid Roman numeral")
        return progressions

    @model_validator(mode="after")
    def _bpm_order(self) -> "GenreProfile":
        low, high = self.bpm_range
        if not 40 <= low <= high <= 200:
            raise ValueError("bpm_range must be [low, high] between 40 and 200")
        return self

    def swing_for(self, pattern: str) -> float:
        p = self.drum_patterns[pattern]
        return self.swing if p.swing is None else p.swing
