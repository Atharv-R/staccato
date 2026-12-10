"""The realizer: turn a song plan into a session of tracks, clips and notes.

It walks the form in order. Every time a section plays, each part that is not muted
gets one clip, so a section that plays twice gives two clips per part. That keeps
revisions cheap: changing the chorus only rebuilds the chorus clips.

The same plan and seed always give exactly the same notes.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field

from staccato.genres import GenreProfile, load_genre
from staccato.realize.arrangement import Arrangement, arrange
from staccato.realize.bass import bass_notes
from staccato.realize.chords import chord_events, chord_notes
from staccato.realize.drums import drum_notes, with_layer
from staccato.realize.feel import apply_feel
from staccato.realize.harmony import harmony_spans
from staccato.realize.melody import melody_notes
from staccato.schema import Section, SongPlan
from staccato.session.model import Clip, Marker, Note, Session, Track

BEATS_PER_BAR = 4


@dataclass
class Context:
    """What a part realizer needs to know about where it is in the song."""

    plan: SongPlan
    profile: GenreProfile
    section: Section
    occurrence: int  # position in the form, counted from 0
    rng: random.Random
    arrangement: Arrangement  # how this occurrence plays: patterns, fill, crash
    state: dict = field(default_factory=dict)  # carried from one section to the next

    @property
    def swing(self) -> float:
        """The swing of the drum pattern playing here, so every part grooves together."""
        if self.arrangement.drum_pattern is None:
            return self.profile.swing
        return self.profile.swing_for(self.arrangement.drum_pattern)


def _drums(ctx: Context) -> list[Note]:
    arr = ctx.arrangement
    assert arr.drum_pattern is not None
    pattern = ctx.profile.drum_patterns[arr.drum_pattern]
    if arr.drum_layer:
        pattern = with_layer(pattern, arr.drum_layer)
    return drum_notes(
        pattern,
        ctx.swing,
        ctx.section.bars,
        ctx.section.energy,
        ctx.rng,
        fill=arr.fill,
        crash=arr.crash,
        phrases=True,
    )


def _chords(ctx: Context) -> list[Note]:
    part = ctx.plan.parts.chords
    assert part is not None
    events = chord_events(ctx.section.chords, ctx.section.bars * BEATS_PER_BAR)
    notes, ctx.state["voicing"] = chord_notes(
        events,
        ctx.plan.key,
        ctx.plan.mode,
        part.voicing,
        ctx.arrangement.chord_rhythm or part.rhythm,
        ctx.swing,
        ctx.section.energy,
        ctx.rng,
        previous=ctx.state.get("voicing"),
    )
    return notes


def _bass(ctx: Context) -> list[Note]:
    part = ctx.plan.parts.bass
    assert part is not None
    events = chord_events(ctx.section.chords, ctx.section.bars * BEATS_PER_BAR)
    notes, ctx.state["root"] = bass_notes(
        events,
        ctx.plan.key,
        ctx.plan.mode,
        ctx.arrangement.bass_pattern or part.pattern,
        ctx.swing,
        ctx.section.energy,
        ctx.rng,
        previous=ctx.state.get("root"),
        approach_chance=ctx.profile.feel.bass_approach,
    )
    return notes


def _melody(ctx: Context) -> list[Note]:
    part = ctx.plan.parts.melody
    assert part is not None
    return melody_notes(
        part.motif,
        part.develop,
        ctx.plan.key,
        ctx.plan.mode,
        part.pitch_range,
        ctx.section.bars * BEATS_PER_BAR,
        ctx.swing,
        ctx.section.energy,
        ctx.rng,
        octave_shift=ctx.section.overrides.melody_octave,
        harmony=harmony_spans(ctx.plan, ctx.section),
        hook=part.hook,
        play_hook=ctx.arrangement.melody == "hook",
        tune=ctx.section.tune,
    )


# One function per part. Parts without one yet are skipped.
PART_REALIZERS: dict[str, Callable[[Context], list[Note]]] = {
    "drums": _drums,
    "chords": _chords,
    "bass": _bass,
    "melody": _melody,
}


def _track(plan: SongPlan, role: str) -> Track:
    part = getattr(plan.parts, role)
    if role == "drums":
        return Track(name="drums", role="drums", instrument=part.kit, is_drum=True, mix=part.mix)
    return Track(name=role, role=role, instrument=part.instrument, mix=part.mix)


def realize(plan: SongPlan, seed: int = 7) -> Session:
    profile = load_genre(plan.genre)
    roles = [r for r in plan.parts.active() if r in PART_REALIZERS]
    tracks = {role: _track(plan, role) for role in roles}
    markers: list[Marker] = []
    arrangements = arrange(plan, profile, seed)
    states: dict[str, dict] = {role: {} for role in roles}  # e.g. the last chord voicing

    position = 0.0
    for occurrence, name in enumerate(plan.form):
        section = plan.section(name)
        length = section.bars * BEATS_PER_BAR
        markers.append(Marker(name=name, start=position))
        for role in roles:
            if role in section.mute:
                continue
            # A separate, repeatable random stream per part and occurrence.
            rng = random.Random(f"{seed}:{role}:{occurrence}")
            ctx = Context(
                plan, profile, section, occurrence, rng, arrangements[occurrence], states[role]
            )
            notes = PART_REALIZERS[role](ctx)
            feel_rng = random.Random(f"{seed}:feel:{role}:{occurrence}")
            notes = apply_feel(notes, role, profile.feel, length, feel_rng)
            if notes:
                clip = Clip(
                    name=f"{occurrence + 1:02d}_{name}", start=position, length=length, notes=notes
                )
                tracks[role].clips.append(clip)
        position += length

    return Session(
        title=plan.title,
        bpm=plan.bpm,
        length=position,
        tracks=[t for t in tracks.values() if t.clips],
        markers=markers,
    )
