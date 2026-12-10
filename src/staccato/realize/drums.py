"""Drums: play a genre's drum-machine grid, with swing, accents, fills and energy.

A grid has 16 steps per bar, so one step is a sixteenth note (0.25 beats):

    step:  1 . . . 2 . . . 3 . . . 4 . . .
    kick: "X.........x....."   -> hits on step 0 (accented) and step 10

X is an accented hit, x a hit, g a ghost note: a very soft hit between the main ones
that makes a beat groove. Swing pushes the off-beats late: the "and" of each beat
(steps 2, 6, 10, 14) moves by the full swing amount, the in-between sixteenths by half.

On top of the grid, a section can get (see realize/arrangement.py):

    a layer        extra drums on top, such as a tambourine in a loud chorus
    phrase ends    the last bar of every 4-bar phrase opens the hat on the "and" of 4
    a fill         in its last beats, leading into the next section:
                       light  two snare hits on the last two sixteenths
                       snare  a sixteenth-note snare run over beats 3 and 4, getting louder
                       toms   down the toms over beats 3 and 4
                       build  a snare roll over the last two bars, eighths then sixteenths,
                              getting louder, then a beat of silence before the drop
    a crash        on the first beat
"""

import random

from staccato.genres.profile import STEPS_PER_BAR, DrumPattern
from staccato.schema.instruments import DRUM_SOUNDS
from staccato.session.model import Note

STEP_BEATS = 4 / STEPS_PER_BAR  # 0.25: a sixteenth note
ACCENT_VELOCITY = 112  # X
HIT_VELOCITY = 88  # x
GHOST_VELOCITY = 42  # g
QUIETER = {"closed_hat": 18, "open_hat": 12, "shaker": 24, "ride": 14, "tambourine": 20}
HUMANIZE = 5  # random velocity change, plus or minus, so repeats don't sound robotic
PHRASE = 4  # bars in a phrase

# Fills, as (step, drum, velocity) in the last bar. A fill replaces everything but the
# kick from its first step on.
FILLS: dict[str, list[tuple[int, str, int]]] = {
    "light": [(14, "snare", 72), (15, "snare", 90)],
    "snare": [(s, "snare", v) for s, v in zip((8, 10, 11, 12, 13, 14, 15),
                                              (70, 74, 80, 86, 94, 102, 112), strict=True)],
    "toms": [(8, "high_tom", 98), (9, "high_tom", 80), (10, "mid_tom", 98), (11, "mid_tom", 82),
             (12, "low_tom", 102), (13, "low_tom", 86), (14, "floor_tom", 108),
             (15, "snare", 112)],
}  # fmt: skip
BUILD_GAP = 12  # a build goes silent from this step of the last bar: one beat before the drop

Hits = dict[tuple[int, int], dict[str, str | int]]  # (bar, step) -> drum -> X/x/g or velocity


def swing_offset(step: int, swing: float) -> float:
    """How late a step lands, in beats."""
    if step % 4 == 2:  # the "and" of a beat
        return swing
    if step % 2 == 1:  # the sixteenths in between
        return swing / 2
    return 0.0


def velocity(hit: str | int, drum: str, energy: float, rng: random.Random) -> int:
    if isinstance(hit, int):  # a fill's own velocity
        base = hit
    else:
        base = {"X": ACCENT_VELOCITY, "x": HIT_VELOCITY, "g": GHOST_VELOCITY}[hit]
        base -= QUIETER.get(drum, 0)
    scaled = base * (0.8 + 0.3 * energy)  # quiet sections hit softer
    return max(1, min(127, round(scaled) + rng.randint(-HUMANIZE, HUMANIZE)))


def with_layer(pattern: DrumPattern, layer: dict[str, str]) -> DrumPattern:
    """`pattern` with one-bar rows of extra drums laid on top. An open hat replaces the
    closed hat where both would hit."""
    steps = dict(pattern.steps)
    length = pattern.bars * STEPS_PER_BAR
    for drum, row in layer.items():
        row = (row * pattern.bars)[:length]
        old = steps.get(drum, "." * length)
        steps[drum] = "".join(new if new != "." else was for was, new in zip(old, row, strict=True))
    if "open_hat" in layer and "closed_hat" in steps:
        opened = steps["open_hat"]
        steps["closed_hat"] = "".join(
            "." if o != "." else c for c, o in zip(steps["closed_hat"], opened, strict=True)
        )
    return DrumPattern(swing=pattern.swing, steps=steps)


def _clear(hits: Hits, bar: int, first_step: int, keep: tuple[str, ...] = ("kick",)) -> None:
    for step in range(first_step, STEPS_PER_BAR):
        drums = hits.get((bar, step), {})
        for drum in [d for d in drums if d not in keep]:
            del drums[drum]


def _fill(hits: Hits, fill: str, bars: int) -> None:
    last = bars - 1
    if fill == "build":
        if bars >= 2:  # bar one of two: eighth-note snares over the beat
            for i, step in enumerate(range(0, STEPS_PER_BAR, 2)):
                hits.setdefault((last - 1, step), {})["snare"] = 50 + i * 4
        for step in range(BUILD_GAP):  # bar two: sixteenths, louder and louder
            hits.setdefault((last, step), {})["snare"] = 82 + step * 3
        _clear(hits, last, BUILD_GAP, keep=())  # then silence
        return
    steps = FILLS[fill]
    _clear(hits, last, steps[0][0])
    for step, drum, vel in steps:
        hits.setdefault((last, step), {})[drum] = vel


def drum_notes(
    pattern: DrumPattern,
    swing: float,
    bars: int,
    energy: float,
    rng: random.Random,
    fill: str = "none",
    crash: bool = False,
    phrases: bool = False,
) -> list[Note]:
    """Play `pattern` for `bars` bars (shorter patterns loop), then the extras: the
    phrase-end open hats (`phrases`), the `fill` at the end and the `crash` at the start."""
    pattern_steps = pattern.bars * STEPS_PER_BAR
    hits: Hits = {}
    for bar in range(bars):
        for drum, grid in pattern.steps.items():
            for step in range(STEPS_PER_BAR):
                hit = grid[(bar * STEPS_PER_BAR + step) % pattern_steps]
                if hit != ".":
                    hits.setdefault((bar, step), {})[drum] = hit
        phrase_end = (bar + 1) % PHRASE == 0 and bar != bars - 1
        if phrases and phrase_end and "closed_hat" in hits.get((bar, 14), {}):
            del hits[(bar, 14)]["closed_hat"]
            hits[(bar, 14)]["open_hat"] = "x"
    if fill != "none":
        _fill(hits, fill, bars)
    if crash:
        hits.setdefault((0, 0), {})["crash"] = "X"

    notes: list[Note] = []
    for (bar, step), drums in hits.items():
        start = bar * 4 + step * STEP_BEATS + swing_offset(step, swing)
        for drum, hit in drums.items():
            notes.append(
                Note(
                    pitch=DRUM_SOUNDS[drum],
                    start=round(start, 4),
                    length=STEP_BEATS,
                    velocity=velocity(hit, drum, energy, rng),
                )
            )
    return sorted(notes, key=lambda n: (n.start, n.pitch))
