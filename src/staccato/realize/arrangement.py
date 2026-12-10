"""Arrangement: how each section plays, from its energy and from what comes next.

A plan names one pattern per part. Played the same all the way through, that is a
loop; real songs thin out and fill up. So every time a section plays, it gets:

    a level, from its energy: sparse (0.4 or less), normal, or full (0.8 or more).
        The genre says what changes at each level: a lo-fi intro falls back to a lazy
        beat and held chords; a pop chorus adds tambourine and open hats and drives the
        bass in eighths. At the normal level the plan's own patterns play.
    a fill at its end, leading into the next section: none at the end of the song, a
        light one when the music stays level or drops, a bigger one (snare or toms) when
        it rises, and a build (a snare roll, then a beat of silence) before a big drop.
    a crash on its first beat, after a big fill, in genres that use one.
    a tune: its own written-out tune if it has one; otherwise full sections play the
        melody's hook, the rest its motif.

A section's overrides always win: they are what the plan, or the person, asked for.
The same plan and seed always give the same arrangement.
"""

import random
from dataclasses import dataclass, field
from typing import Literal

from staccato.genres import GenreProfile
from staccato.schema import Section, SongPlan

SPARSE_MAX = 0.4  # energy at or below this plays sparse
FULL_MIN = 0.8  # energy at or above this plays full
RISE = 0.2  # an energy rise this big into a full section earns a build
BIG_FILLS = ("snare", "toms", "build")  # fills big enough to land on a crash

LevelName = Literal["sparse", "normal", "full"]


@dataclass(frozen=True)
class Arrangement:
    """How one occurrence of a section plays."""

    section: str
    level: LevelName
    drum_pattern: str | None  # None when the song has no drums
    drum_layer: dict[str, str] = field(default_factory=dict)  # drums added on top
    bass_pattern: str | None = None
    chord_rhythm: str | None = None
    fill: str = "none"  # at the end: none, light, snare, toms or build
    crash: bool = False  # on the first beat
    melody: str | None = None  # "tune", "motif" or "hook"; None when there is no melody

    def describe(self) -> dict:
        """For people (and the page): what plays here, in plain words."""
        return {
            "section": self.section,
            "level": self.level,
            "drums": self.drum_pattern,
            "drums_added": sorted(self.drum_layer),
            "bass": self.bass_pattern,
            "chords": self.chord_rhythm,
            "fill": self.fill,
            "crash": self.crash,
            "melody": self.melody,
        }


def level_of(energy: float) -> LevelName:
    if energy <= SPARSE_MAX:
        return "sparse"
    if energy >= FULL_MIN:
        return "full"
    return "normal"


def auto_fill(
    section: Section, following: Section | None, profile: GenreProfile, rng: random.Random
) -> str:
    """The fill leading out of `section` into `following`."""
    if following is None:
        return "none"
    fills = profile.arrangement.fills
    rise = following.energy - section.energy
    if (
        "build" in fills
        and rise >= RISE
        and level_of(following.energy) == "full"
        and section.bars >= 2
    ):
        return "build"
    if rise > 0 or (following.name != section.name and level_of(following.energy) != "sparse"):
        return rng.choice([f for f in fills if f != "build"] or ["snare"])
    return "light"


def arrange(plan: SongPlan, profile: GenreProfile, seed: int = 7) -> list[Arrangement]:
    """One Arrangement per entry in the form, in order."""
    sections = [plan.section(name) for name in plan.form]
    parts = plan.parts
    arranged: list[Arrangement] = []
    previous_fill = "none"
    for i, section in enumerate(sections):
        level = level_of(section.energy)
        rules = getattr(profile.arrangement, level) if level != "normal" else None
        asked = section.overrides
        drums_play = parts.drums is not None and "drums" not in section.mute

        drum_pattern = None
        layer: dict[str, str] = {}
        if parts.drums is not None:
            drum_pattern = asked.drum_pattern or (rules and rules.drums) or parts.drums.pattern
            if rules and not asked.drum_pattern:
                layer = dict(rules.drum_layer)
        bass = None
        if parts.bass is not None:
            bass = asked.bass_pattern or (rules and rules.bass) or parts.bass.pattern
        chords = None
        if parts.chords is not None:
            chords = asked.chord_rhythm or (rules and rules.chords) or parts.chords.rhythm

        melody = None
        if parts.melody is not None:
            melody = asked.melody or ("hook" if level == "full" else "motif")
            if section.tune:
                melody = "tune"

        following = sections[i + 1] if i + 1 < len(sections) else None
        rng = random.Random(f"{seed}:fill:{i}")
        fill = asked.fill if asked.fill != "auto" else auto_fill(section, following, profile, rng)
        if not drums_play:
            fill = "none"
        crash = (
            drums_play
            and profile.arrangement.crash
            and previous_fill in BIG_FILLS
            and level != "sparse"
        )
        arranged.append(
            Arrangement(
                section=section.name,
                level=level,
                drum_pattern=drum_pattern,
                drum_layer=layer,
                bass_pattern=bass,
                chord_rhythm=chords,
                fill=fill,
                crash=crash,
                melody=melody,
            )
        )
        previous_fill = fill
    return arranged
