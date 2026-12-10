"""Melody: the plan's motif, developed phrase by phrase.

The motif is a short idea in scale degrees. Each section plays it again and again,
and each statement is changed by the next `develop` step:

    repeat       the motif as written
    step_up      every note one scale step higher (a sequence)
    step_down    every note one scale step lower
    vary_rhythm  same notes, new rhythm (durations reversed, or long-short pairs)
    invert       the contour turned upside down around the first note
    answer       the motif's notes in reverse order, as a reply to the original
    resolve      the motif, ending on the tonic

So `["repeat", "step_up", "repeat", "resolve"]` gives a four-statement phrase that
lands home. Every section starts the phrase again, and its last statement resolves
when `resolve` is in the list. Working in scale steps keeps every change in key.

Loud sections (a chorus, a drop) play the hook instead: the plan's own, or one made
from the motif, its first half and then that half answered (the same notes backwards),
a third higher. It is new, but it uses only the motif's own steps, and it sits above
the verse, so the chorus lifts.

A section with a `tune` plays that instead: the melody written out note by note, in
the same home octave as the motif, repeated as written to fill the section.

Then the melody is fitted to the chords: a strong note (on the bar, or held on a beat)
that sits a half step above a chord note clashes, so it moves down onto that chord
note. F over C major becomes E. A clash the plan declares on purpose is kept.
"""

import math
import random
from dataclasses import dataclass, replace

from staccato.realize.drums import swing_offset
from staccato.realize.harmony import HarmonySpan, is_strong, span_at
from staccato.schema.tune import parse_tune
from staccato.session.model import Note
from staccato.theory import avoid_note, degree_midi

# Where the melody's average note should sit for each pitch_range.
MID = 67  # G4: a "mid" melody averages within half an octave of it
OCTAVE_FOR = {"low": -1, "mid": 0, "high": 1}  # low and high are an octave either side
LOWEST, HIGHEST = 40, 96  # E2 to C7: outside this a melody is mud or a whistle
BASE_VELOCITY = 84
HUMANIZE = 4
LEGATO = 0.92  # each note sounds for this share of its time, so notes are distinct


@dataclass(frozen=True)
class Step:
    """One motif note: `index` counts scale steps up from the tonic (None is a rest)."""

    index: int | None
    accidental: int
    beats: float


def motif_steps(motif) -> list[Step]:
    """The plan's motif as scale-step indexes (degree 1 in octave 0 is index 0)."""
    return [
        Step(
            None if n.degree is None else (n.degree - 1) + 7 * n.octave,
            n.accidental,
            n.beats,
        )
        for n in motif
    ]


def hook_from(steps: list[Step]) -> list[Step]:
    """A hook made from the motif: its first half, answered, two scale steps higher."""
    pitched = [i for i, s in enumerate(steps) if s.index is not None]
    cell = steps
    if len(pitched) >= 3:
        cell = steps[: pitched[(len(pitched) + 1) // 2 - 1] + 1]
    return _shift(cell + _answer(cell), 2)


def tune_steps(tune: str) -> list[Step]:
    """A section's tune as steps, bar after bar."""
    return [
        Step(None if n.degree is None else (n.degree - 1) + 7 * n.octave, n.accidental, n.beats)
        for bar in parse_tune(tune)
        for n in bar
    ]


def _pitched(steps: list[Step]) -> list[int]:
    return [s.index for s in steps if s.index is not None]


def _shift(steps: list[Step], by: int) -> list[Step]:
    return [s if s.index is None else replace(s, index=s.index + by) for s in steps]


def _vary_rhythm(steps: list[Step]) -> list[Step]:
    durations = [s.beats for s in steps][::-1]
    if durations == [s.beats for s in steps]:  # all the same: make long-short pairs
        durations = []
        for i, s in enumerate(steps):
            pair = i + 1 < len(steps) and i % 2 == 0
            durations.append(s.beats * (1.5 if pair else 0.5 if i % 2 else 1))
    return [replace(s, beats=d) for s, d in zip(steps, durations, strict=True)]


def _invert(steps: list[Step]) -> list[Step]:
    axis = _pitched(steps)[0]
    return [s if s.index is None else replace(s, index=2 * axis - s.index) for s in steps]


def _answer(steps: list[Step]) -> list[Step]:
    pitches = iter(_pitched(steps)[::-1])
    return [s if s.index is None else replace(s, index=next(pitches)) for s in steps]


def _resolve(steps: list[Step]) -> list[Step]:
    pitched = [i for i, s in enumerate(steps) if s.index is not None]
    last = pitched[-1]
    before = steps[pitched[-2]].index if len(pitched) > 1 else steps[last].index
    tonic = 7 * round(before / 7)  # the tonic closest to the note before
    out = list(steps)
    out[last] = Step(tonic, 0, steps[last].beats)
    return out


DEVELOP = {
    "repeat": lambda s: s,
    "step_up": lambda s: _shift(s, 1),
    "step_down": lambda s: _shift(s, -1),
    "vary_rhythm": _vary_rhythm,
    "invert": _invert,
    "answer": _answer,
    "resolve": _resolve,
}


def phrase_plan(develop: list[str], statements: int) -> list[str]:
    """Which develop step each statement in a section uses."""
    steps = develop or ["repeat"]
    plan = [steps[i % len(steps)] for i in range(statements)]
    if "resolve" in steps and plan:
        plan[-1] = "resolve"  # the section ends at home
    return plan


def _midi(step: Step, key: str, mode: str, base: int) -> int:
    degree, octave = step.index % 7 + 1, step.index // 7
    return degree_midi(key, mode, degree, octave, step.accidental, base)


def base_octave(steps: list[Step], key: str, mode: str, pitch_range: str) -> int:
    """The octave for the tonic: the one that centres the motif on G4, then moved an
    octave down for "low" or up for "high"."""

    def average(base: int) -> float:
        notes = [_midi(s, key, mode, base) for s in steps if s.index is not None]
        return sum(notes) / len(notes)

    mid = min(range(2, 7), key=lambda b: abs(average(b) - MID))
    return mid + OCTAVE_FOR[pitch_range]


def slot_beats(steps: list[Step]) -> float:
    """Each statement gets whole bars; a motif shorter than a bar leaves a breath."""
    return 4.0 * math.ceil(sum(s.beats for s in steps) / 4)


def melody_notes(
    motif,
    develop: list[str],
    key: str,
    mode: str,
    pitch_range: str,
    section_beats: float,
    swing: float,
    energy: float,
    rng: random.Random,
    octave_shift: int = 0,
    harmony: list[HarmonySpan] | None = None,
    hook: list | None = None,
    play_hook: bool = False,
    tune: str | None = None,
) -> list[Note]:
    """The melody for one section: its `tune` if it has one, else the motif, or with
    `play_hook` the hook (the plan's `hook`, or one made from the motif). All of them
    share the motif's home octave."""
    steps = motif_steps(motif)
    base = base_octave(steps, key, mode, pitch_range) + octave_shift
    if tune:
        steps, develop = tune_steps(tune), ["repeat"]  # played as written
    elif play_hook:
        steps = motif_steps(hook) if hook else hook_from(steps)
    slot = slot_beats(steps)
    statements = math.ceil(section_beats / slot)  # a long motif plays what fits
    velocity_base = BASE_VELOCITY * (0.8 + 0.3 * energy)
    notes: list[Note] = []

    for n, name in enumerate(phrase_plan(develop, statements)):
        statement = DEVELOP[name](steps)
        slot_start = n * slot
        onsets, pos = [], 0.0
        for s in statement:
            onsets.append(pos)
            pos += s.beats
        # Swing the onsets that fall on the sixteenth-note grid, like the drums.
        swung = [
            t + (swing_offset(round(t * 4), swing) if (t * 4).is_integer() else 0.0) for t in onsets
        ]
        ends = swung[1:] + [pos]
        for s, start, end in zip(statement, swung, ends, strict=True):
            end = min(end, section_beats - slot_start)
            if s.index is None or start >= end:
                continue
            accent = 6 if start == 0 else 0
            velocity = round(velocity_base) + accent + rng.randint(-HUMANIZE, HUMANIZE)
            notes.append(
                Note(
                    pitch=_midi(s, key, mode, base),
                    start=round(slot_start + start, 4),
                    length=round(max(0.1, (end - start) * LEGATO), 4),
                    velocity=max(1, min(127, velocity)),
                )
            )
    notes = fit_to_chords(notes, harmony or [])
    # A low range plus an octave-down override (or high plus up) could leave the
    # playable range: fold the section back by octaves.
    while notes and max(n.pitch for n in notes) > HIGHEST:
        notes = [n.model_copy(update={"pitch": n.pitch - 12}) for n in notes]
    while notes and min(n.pitch for n in notes) < LOWEST:
        notes = [n.model_copy(update={"pitch": n.pitch + 12}) for n in notes]
    return notes


def fit_to_chords(notes: list[Note], harmony: list[HarmonySpan]) -> list[Note]:
    """Move each strong note that clashes with its chord down a half step, onto the
    chord note it was rubbing against."""
    fitted = []
    for note in notes:
        span = span_at(harmony, note.start)
        if (
            span
            and not span.clash_allowed
            and is_strong(note)
            and avoid_note(note.pitch, span.pitch_classes)
        ):
            note = note.model_copy(update={"pitch": note.pitch - 1})
        fitted.append(note)
    return fitted
