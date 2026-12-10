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
GRID_CHARS = set("xXg.")  # x hit, X accented hit, g ghost note (very soft), . rest
FillStyle = Literal["light", "snare", "toms", "build"]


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
                raise ValueError(f"{drum}: use only x, X, g and . in grids (found {''.join(bad)})")
            if len(grid) % STEPS_PER_BAR:
                raise ValueError(f"{drum}: a grid must be 16 steps per bar (got {len(grid)})")
            lengths.add(len(grid))
        if len(lengths) > 1:
            raise ValueError("every drum in a pattern must have the same number of steps")
        return steps

    @property
    def bars(self) -> int:
        return len(next(iter(self.steps.values()))) // STEPS_PER_BAR


class Level(Strict):
    """How a section plays at this level, in place of the plan's own choices."""

    drums: str | None = Field(None, description="A drum pattern from this genre")
    drum_layer: dict[str, str] = Field(
        {}, description="Drums added on top of whatever pattern plays: one 16-step row each"
    )
    bass: BassPattern | None = None
    chords: ChordRhythm | None = None


def _level_words(level: Level) -> str:
    words = []
    if level.drums:
        words.append(f"{level.drums} drums")
    if level.drum_layer:
        words.append(f"adds {' and '.join(d.replace('_', ' ') for d in level.drum_layer)}")
    if level.bass:
        words.append(f"{level.bass} bass")
    if level.chords:
        words.append(f"{level.chords} chords")
    return ", ".join(words) or "no change"


class ArrangementRules(Strict):
    """How the genre arranges a song: what quiet and loud sections change, and its fills."""

    sparse: Level = Level()  # sections with energy 0.4 or less
    full: Level = Level()  # sections with energy 0.8 or more
    fills: list[FillStyle] = Field(["snare"], min_length=1, description="Fills it uses")
    crash: bool = Field(True, description="A crash cymbal after a big fill")

    def summary(self) -> str:
        """In words, for the model's menu."""
        return (
            f"energy 0.4 or less plays sparse ({_level_words(self.sparse)}); 0.8 or more "
            f"plays full ({_level_words(self.full)}); fills between sections are automatic"
        )


class Feel(Strict):
    """How the genre sits on the beat. Times are in beats (at 80 BPM, 0.03 beats is
    about 22 ms). The melody always stays on the grid."""

    late: dict[str, float] = Field(
        {}, description="Lateness by part (bass, chords) or drum (snare, ...), in beats"
    )
    jitter: float = Field(0.0, ge=0, le=0.05, description="Random lateness, up to this")
    roll: float = Field(0.0, ge=0, le=0.08, description="Chords: beats between notes, low to high")
    bass_approach: float = Field(
        0.3, ge=0, le=1, description="Chance the bass steps into a new chord, not jumps"
    )

    @field_validator("late")
    @classmethod
    def _known(cls, late: dict[str, float]) -> dict[str, float]:
        for name, beats in late.items():
            if name not in DRUM_SOUNDS and name not in ("bass", "chords"):
                raise ValueError(f"feel.late: '{name}' is not a drum, bass or chords")
            if not 0 <= beats <= 0.1:
                raise ValueError(f"feel.late.{name}: keep it between 0 and 0.1 beats")
        return late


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
    arrangement: ArrangementRules = ArrangementRules()
    feel: Feel = Feel()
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

    @model_validator(mode="after")
    def _arrangement_uses_the_menu(self) -> "GenreProfile":
        for name in ("sparse", "full"):
            level: Level = getattr(self.arrangement, name)
            if level.drums and level.drums not in self.drum_patterns:
                raise ValueError(f"arrangement.{name}.drums: no drum pattern '{level.drums}'")
            if level.bass and level.bass not in self.bass_patterns:
                raise ValueError(f"arrangement.{name}.bass: '{level.bass}' is not on the menu")
            if level.chords and level.chords not in self.chord_rhythms:
                raise ValueError(f"arrangement.{name}.chords: '{level.chords}' is not on the menu")
            if level.drum_layer:
                DrumPattern(steps=level.drum_layer)  # same rules as any grid
                if any(len(row) != STEPS_PER_BAR for row in level.drum_layer.values()):
                    raise ValueError(f"arrangement.{name}.drum_layer: rows are one bar, 16 steps")
        return self

    def swing_for(self, pattern: str) -> float:
        p = self.drum_patterns[pattern]
        return self.swing if p.swing is None else p.swing
