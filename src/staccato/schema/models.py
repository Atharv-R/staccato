"""The song plan: what a song is, written down once.

The LLM writes a SongPlan, the verifiers check it, the realizer turns it into notes,
and revisions patch it.

This file only checks *shape*: do the parts of the plan fit together? (Do the chords
fill each section? Does the form name real sections?) Whether the music follows theory
rules, such as staying in key, is the verifiers' job in Block 4.
"""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from staccato.schema.instruments import DrumKit, Instrument
from staccato.schema.tune import TuneError, parse_tune

Genre = Literal["lofi", "pop", "house"]
Mode = Literal["major", "minor"]
PartRole = Literal["drums", "bass", "chords", "melody"]
PART_ROLES: tuple[str, ...] = ("drums", "bass", "chords", "melody")

# Style rules can be broken on purpose (declared in `deviations`, or waived by the
# request). Hard rules, such as honouring the request, can never be waived.
StyleRule = Literal["in_key", "cadence", "voice_leading", "melody_leap", "melody_harmony"]

DevelopStep = Literal[
    "repeat", "step_up", "step_down", "vary_rhythm", "invert", "answer", "resolve"
]
BassPattern = Literal[
    "root_whole", "root_fifth", "root_eighths", "root_offbeat", "octave_pump", "walking"
]
ChordRhythm = Literal[
    "sustain",  # held for the chord's length
    "pulse_quarters",  # every beat
    "pulse_eighths",  # every eighth, the off-beats softer: driving pop piano
    "stabs_offbeat",  # short hits on the "and" of each beat
    "syncopated_stabs",  # house piano: hits on 1, the "a" of 1, the "and" of 2, 3 and 4
    "charleston",  # on 1, held, then on the "and" of 2: jazzy keys
    "broken",  # piano broken chords: low note, top, middle, top, held like a pedal
    "arp_up",  # eighth notes up through the chord
]
# The drum fill at the end of a section: "auto" picks one from what comes next.
Fill = Literal["auto", "none", "light", "snare", "toms", "build"]

BEATS_PER_BAR = 4  # v1 is 4/4 only
TONIC_PATTERN = r"^[A-G][#b]?$"

# A Roman numeral relative to the key: optional flat or sharp, the numeral (uppercase
# major, lowercase minor), optional quality (o diminished, ø half-diminished,
# + augmented), optional extension. Examples: i, IV, V7, VImaj7, iiø7, bVII, i9.
ROMAN_PATTERN = (
    r"^[b#]?(VII|VI|V|IV|III|II|I|vii|vi|v|iv|iii|ii|i)"
    r"(o|ø|\+)?(maj7|maj9|7|9|11|13|6|add9|sus2|sus4)?$"
)
_ROMAN = re.compile(ROMAN_PATTERN)


class Strict(BaseModel):
    # Unknown fields are errors: a misspelled field must not be silently ignored.
    model_config = ConfigDict(extra="forbid")


class Request(Strict):
    """What the person asked for, as the planner understood it. Empty means not specified."""

    text: str = Field(min_length=1, description="The request, word for word")
    genre: Genre | None = None
    key: str | None = Field(None, pattern=TONIC_PATTERN)
    mode: Mode | None = None
    bpm: int | None = Field(None, ge=40, le=200)
    length_bars: int | None = Field(None, ge=4, le=256)
    mood: list[str] = []
    melody: bool = Field(
        False,
        description="The person asked for a melody (a lead, hook or topline). Without one, "
        "the song is a beat: drums, bass and chords",
    )
    waived_rules: list[StyleRule] = Field(
        [], description="Style rules the request explicitly asks to break"
    )


class Chord(Strict):
    rn: str = Field(
        description="Roman numeral relative to the key, e.g. i7, VImaj7, V7, iiø7, bVII",
        json_schema_extra={"pattern": ROMAN_PATTERN},
    )
    beats: float = Field(gt=0, le=16, multiple_of=0.5)

    @field_validator("rn")
    @classmethod
    def _known_numeral(cls, v: str) -> str:
        if not _ROMAN.match(v):
            raise ValueError(
                f"'{v}' is not a Roman numeral Staccato understands "
                "(examples: i, IV, V7, VImaj7, iiø7, bVII)"
            )
        return v


class Mix(Strict):
    volume: float = Field(0.8, ge=0, le=1)
    pan: float = Field(0.0, ge=-1, le=1, description="-1 left, 0 centre, 1 right")
    reverb: float = Field(0.2, ge=0, le=1)


class Drums(Strict):
    pattern: str = Field(description="A drum pattern name from the genre profile")
    kit: DrumKit = "standard"
    mix: Mix = Mix()


class Bass(Strict):
    pattern: BassPattern
    instrument: Instrument = "finger_bass"
    mix: Mix = Mix()


class Chords(Strict):
    voicing: Literal["triads", "sevenths", "extended"] = "triads"
    rhythm: ChordRhythm = "sustain"
    instrument: Instrument = "electric_piano"
    mix: Mix = Mix()


class MotifNote(Strict):
    degree: int | None = Field(ge=1, le=7, description="Scale degree 1-7, or null for a rest")
    octave: int = Field(0, ge=-1, le=1)
    accidental: Literal[-1, 0, 1] = Field(0, description="-1 flat, 1 sharp (a chromatic note)")
    beats: float = Field(gt=0, le=4, multiple_of=0.25)


class Melody(Strict):
    motif: list[MotifNote] = Field(min_length=2, max_length=16)
    develop: list[DevelopStep] = Field([], description="How the motif changes across the song")
    hook: list[MotifNote] | None = Field(
        None,
        min_length=2,
        max_length=16,
        description="The chorus melody, played in loud sections (energy 0.8 or more). Unset, it "
        "is made from the motif: its first half, then answered, a third higher",
    )
    pitch_range: Literal["low", "mid", "high"] = Field("mid", description="Where the melody sits")
    instrument: Instrument = "vibraphone"
    mix: Mix = Mix()

    @model_validator(mode="after")
    def _motif_is_playable(self) -> "Melody":
        total = sum(n.beats for n in self.motif)
        if total > 16:
            raise ValueError(f"the motif lasts {total:g} beats; keep it to 16 or fewer")
        if all(n.degree is None for n in self.motif):
            raise ValueError("the motif is all rests")
        return self


class Parts(Strict):
    drums: Drums | None = None
    bass: Bass | None = None
    chords: Chords | None = None
    melody: Melody | None = None

    def active(self) -> list[str]:
        return [role for role in PART_ROLES if getattr(self, role) is not None]

    @model_validator(mode="after")
    def _at_least_one(self) -> "Parts":
        if not self.active():
            raise ValueError("a song needs at least one part")
        return self


class SectionOverrides(Strict):
    """What this section does differently. Unset, the section's energy decides: quiet
    sections thin out, loud ones fill up (the genre says how)."""

    drum_pattern: str | None = Field(None, description="Use a different drum pattern here")
    bass_pattern: BassPattern | None = Field(None, description="Use a different bass pattern here")
    chord_rhythm: ChordRhythm | None = Field(None, description="Play the chords differently here")
    fill: Fill = Field(
        "auto",
        description="The drum fill at the end of this section: auto picks one from what comes "
        "next; none, light, snare, toms, or build (a snare roll and a gap, before a drop)",
    )
    melody_octave: int = Field(0, ge=-1, le=1, description="Move the melody up or down here")
    melody: Literal["motif", "hook"] | None = Field(
        None, description="Which tune plays here; unset, loud sections play the hook"
    )


class Section(Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=24)
    bars: int = Field(ge=1, le=64)
    energy: float = Field(0.5, ge=0, le=1)
    chords: list[Chord] = Field(
        min_length=1,
        max_length=32,
        description="Fills the section exactly, or repeats a whole number of times",
    )
    mute: list[PartRole] = Field([], description="Parts that sit out in this section")
    tune: str | None = Field(
        None,
        max_length=1200,
        description="The melody here, note by note: degree:beats, bars split by |, each bar "
        '4 beats, e.g. "3:1 5:1 6:2 | 5:3 r:1". \' after a degree is an octave up, , down; '
        "b or # before it a half step; r is a rest. It repeats to fill the section",
    )
    overrides: SectionOverrides = SectionOverrides()

    @model_validator(mode="after")
    def _tune_fits(self) -> "Section":
        if self.tune is None:
            return self
        try:
            bars = len(parse_tune(self.tune))
        except TuneError as e:
            raise ValueError(f"section '{self.name}': tune: {e}") from e
        if bars > self.bars or self.bars % bars:
            fits = [b for b in (1, 2, 4, 8, 16) if self.bars % b == 0 and b <= self.bars]
            raise ValueError(
                f"section '{self.name}': its tune is {bars} bars, which does not fit "
                f"{self.bars} bars; it must fill the section or repeat a whole number of "
                f"times. Fix: write {_or(fits[-3:])} bars"
            )
        return self

    @model_validator(mode="after")
    def _chords_fit(self) -> "Section":
        # Count in half beats so the arithmetic stays in whole numbers.
        section_halves = self.bars * BEATS_PER_BAR * 2
        chord_halves = round(sum(c.beats for c in self.chords) * 2)
        if chord_halves > section_halves or section_halves % chord_halves:
            raise ValueError(
                f"section '{self.name}': its chords last {chord_halves / 2:g} beats, which "
                f"does not fit {self.bars} bars ({section_halves // 2} beats). The chords must "
                "fill the section exactly or repeat a whole number of times. "
                + _fit_options(self.bars, chord_halves / 2)
            )
        return self


def _or(items: list) -> str:
    words = [f"{x:g}" for x in items]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def _fit_options(bars: int, chord_beats: float) -> str:
    """The concrete ways out, so a model need not do the arithmetic: chord totals that fit
    the section, and section lengths that fit the chords."""
    section_beats = bars * BEATS_PER_BAR
    totals = [t for t in (section_beats / k for k in (1, 2, 4, 8)) if t >= BEATS_PER_BAR]
    fix = f"Fix: change the chords' beats to add up to {_or(totals[:3])}"
    whole_bars = chord_beats / BEATS_PER_BAR
    if whole_bars.is_integer() and whole_bars <= 64:
        options = [b for b in (whole_bars, whole_bars * 2) if b <= 64]
        fix += f", or set bars to {_or(options)}"
    return fix + "."


class Deviation(Strict):
    """A style rule the plan breaks on purpose, with the reason."""

    rule: StyleRule
    section: str
    chord: int | None = Field(None, ge=1, description="1-based chord position in that section")
    part: PartRole | None = None
    what: str = Field(min_length=1)
    why: str = Field(min_length=1)


class PatchOp(Strict):
    """One JSON Patch (RFC 6902) operation on the plan."""

    op: Literal["add", "remove", "replace"]
    path: str = Field(pattern=r"^/.*")  # ".*": Ollama reads a pattern as a whole match
    value: Any = None


class ProducerNote(Strict):
    """A suggestion, with a ready-made patch that applies it."""

    message: str = Field(min_length=1)
    patch: list[PatchOp] = Field(min_length=1)


class SongPlan(Strict):
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=80)
    request: Request
    genre: Genre
    key: str = Field(pattern=TONIC_PATTERN, description="The tonic, e.g. D, F#, Bb")
    mode: Mode
    bpm: int = Field(ge=40, le=200)
    time_sig: Literal["4/4"] = "4/4"
    sections: list[Section] = Field(min_length=1, max_length=12)
    form: list[str] = Field(
        min_length=1, max_length=32, description="Section names in the order they play"
    )
    parts: Parts
    deviations: list[Deviation] = []
    producer_notes: list[ProducerNote] = []

    def section(self, name: str) -> Section:
        return next(s for s in self.sections if s.name == name)

    @property
    def total_bars(self) -> int:
        return sum(self.section(name).bars for name in self.form)

    @model_validator(mode="after")
    def _parts_fit_together(self) -> "SongPlan":
        # Collect every problem at once, so a retry can fix them all in one go.
        problems: list[str] = []
        names = [s.name for s in self.sections]
        by_name = {s.name: s for s in self.sections}

        repeated = sorted({n for n in names if names.count(n) > 1})
        if repeated:
            problems.append(
                f"section names must be unique; repeated: {', '.join(repeated)}. Define each "
                "section once and list its name in `form` every time it plays"
            )

        unknown = [n for n in self.form if n not in by_name]
        if unknown:
            problems.append(
                f"form uses sections that are not defined: {', '.join(unknown)} "
                f"(defined: {', '.join(names)})"
            )
        unused = [n for n in names if n not in self.form]
        if unused:
            problems.append(f"sections defined but never played: {', '.join(unused)}")

        if not unknown:
            total = sum(by_name[n].bars for n in self.form)
            if total > 256:
                problems.append(f"the song is {total} bars long; the limit is 256")

        for d in self.deviations:
            if d.section not in by_name:
                problems.append(f"deviation points at section '{d.section}', which does not exist")
            elif d.chord is not None and d.chord > len(by_name[d.section].chords):
                count = len(by_name[d.section].chords)
                problems.append(
                    f"deviation points at chord {d.chord} of section '{d.section}', "
                    f"which has {count} chords"
                )
            if d.part is not None and getattr(self.parts, d.part) is None:
                problems.append(f"deviation is about the {d.part} part, which the song lacks")

        for s in self.sections:
            for role in s.mute:
                if getattr(self.parts, role) is None:
                    problems.append(f"section '{s.name}' mutes {role}, which the song lacks")
            if s.overrides.drum_pattern and self.parts.drums is None:
                problems.append(
                    f"section '{s.name}' changes the drum pattern, but there are no drums"
                )
            asks = [
                (s.overrides.bass_pattern, "bass", "changes the bass pattern"),
                (s.overrides.chord_rhythm, "chords", "changes the chord rhythm"),
                (s.overrides.fill not in ("auto", "none"), "drums", "asks for a drum fill"),
                (s.overrides.melody, "melody", "picks a tune"),
                (s.tune, "melody", "has a tune"),
            ]
            for asked, role, what in asks:
                if asked and getattr(self.parts, role) is None:
                    problems.append(f"section '{s.name}' {what}, but the song has no {role}")
            if s.overrides.melody_octave and self.parts.melody is None:
                problems.append(f"section '{s.name}' moves the melody, but there is no melody")

        if problems:
            raise ValueError("\n".join(problems))
        return self
