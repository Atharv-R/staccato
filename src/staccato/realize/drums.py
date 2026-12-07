"""Drums: play a genre's drum-machine grid, with swing, accents and energy.

A grid has 16 steps per bar, so one step is a sixteenth note (0.25 beats):

    step:  1 . . . 2 . . . 3 . . . 4 . . .
    kick: "X.........x....."   -> hits on step 0 (accented) and step 10

Swing pushes the off-beats late: the "and" of each beat (steps 2, 6, 10, 14) moves
by the full swing amount, the in-between sixteenths by half of it.
"""

import random

from staccato.genres.profile import STEPS_PER_BAR, DrumPattern
from staccato.schema.instruments import DRUM_SOUNDS
from staccato.session.model import Note

STEP_BEATS = 4 / STEPS_PER_BAR  # 0.25: a sixteenth note
ACCENT_VELOCITY = 112  # X
HIT_VELOCITY = 88  # x
QUIETER = {"closed_hat": 18, "open_hat": 12, "shaker": 24, "ride": 14, "tambourine": 20}
HUMANIZE = 5  # random velocity change, plus or minus, so repeats don't sound robotic


def swing_offset(step: int, swing: float) -> float:
    """How late a step lands, in beats."""
    if step % 4 == 2:  # the "and" of a beat
        return swing
    if step % 2 == 1:  # the sixteenths in between
        return swing / 2
    return 0.0


def velocity(hit: str, drum: str, energy: float, rng: random.Random) -> int:
    base = (ACCENT_VELOCITY if hit == "X" else HIT_VELOCITY) - QUIETER.get(drum, 0)
    scaled = base * (0.8 + 0.3 * energy)  # quiet sections hit softer
    return max(1, min(127, round(scaled) + rng.randint(-HUMANIZE, HUMANIZE)))


def drum_notes(
    pattern: DrumPattern, swing: float, bars: int, energy: float, rng: random.Random
) -> list[Note]:
    """Play `pattern` for `bars` bars. Patterns shorter than the section loop."""
    pattern_steps = pattern.bars * STEPS_PER_BAR
    notes: list[Note] = []
    for bar in range(bars):
        for drum, grid in pattern.steps.items():
            for step in range(STEPS_PER_BAR):
                hit = grid[(bar * STEPS_PER_BAR + step) % pattern_steps]
                if hit == ".":
                    continue
                start = bar * 4 + step * STEP_BEATS + swing_offset(step, swing)
                notes.append(
                    Note(
                        pitch=DRUM_SOUNDS[drum],
                        start=round(start, 4),
                        length=STEP_BEATS,
                        velocity=velocity(hit, drum, energy, rng),
                    )
                )
    return sorted(notes, key=lambda n: (n.start, n.pitch))
