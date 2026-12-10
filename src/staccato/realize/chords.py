"""Chords: which notes, where to put them, and when to play them.

1. Which notes. The Roman numeral gives the chord's notes (theory core). The part's
   voicing shapes them: "triads" keeps three; "sevenths" adds the key's own seventh
   when the numeral has none; "extended" also adds a ninth when it fits the key.
2. Where. Voice leading: of every way to stack those notes inside the chord range,
   pick the one closest to the previous chord, so the harmony glides instead of
   jumping. A gentle pull toward the middle of the range stops it drifting.
3. When. The part's rhythm, one bar at a time: held (sustain), on every beat or
   eighth (pulse_quarters, pulse_eighths), short off-beat or syncopated hits
   (stabs_offbeat, syncopated_stabs), on 1 and the "and" of 2 (charleston), broken up
   like a pianist's left hand (broken), or arpeggiated (arp_up). Off-beats are softer.
"""

import itertools
import random
from dataclasses import dataclass

from staccato.realize.drums import swing_offset
from staccato.session.model import Note
from staccato.theory import chord_tones, scale_pitch_classes

LOW, HIGH, CENTER = 50, 76, 62  # D3 to E5, centred on D4
MAX_SPAN = 16  # semitones from lowest to highest note: keeps voicings compact
BASE_VELOCITY = {
    "sustain": 66,
    "pulse_quarters": 72,
    "pulse_eighths": 70,
    "stabs_offbeat": 80,
    "syncopated_stabs": 80,
    "charleston": 70,
    "broken": 66,
    "arp_up": 70,
}
SYNCOPATED_STEPS = (0, 3, 6, 10, 12)  # sixteenths: the house piano's push
HUMANIZE = 4


@dataclass(frozen=True)
class ChordEvent:
    rn: str
    start: float  # beats from the start of the section
    beats: float


def chord_events(chords, section_beats: float) -> list[ChordEvent]:
    """Lay the section's chords along it, looping the progression until it is full."""
    events, pos = [], 0.0
    while pos < section_beats:
        for c in chords:
            events.append(ChordEvent(c.rn, pos, c.beats))
            pos += c.beats
    return events


def _in_key_interval(root: int, options: tuple[int, ...], scale: set[int]) -> int | None:
    return next((i for i in options if (root + i) % 12 in scale), None)


def chord_pitch_classes(rn: str, key: str, mode: str, voicing: str) -> list[int]:
    """The chord's pitch classes, most important first (root, third, fifth, ...)."""
    tones = chord_tones(rn, key, mode)
    intervals = list(tones.intervals)
    scale = set(scale_pitch_classes(key, mode))
    if voicing == "triads":
        intervals = intervals[:3]
    else:
        if len(intervals) == 3:  # add the key's own seventh, major or minor
            seventh = _in_key_interval(tones.root, (10, 11), scale)
            if seventh is not None:
                intervals.append(seventh)
        if voicing == "extended" and len(intervals) == 4:
            ninth = _in_key_interval(tones.root, (14,), scale)
            if ninth is not None:
                intervals.append(ninth)
        intervals = intervals[:5]
    pcs: list[int] = []
    for i in intervals:
        pc = (tones.root + i) % 12
        if pc not in pcs:
            pcs.append(pc)
    return pcs


def _candidates(pcs: list[int]):
    options = [[p for p in range(LOW, HIGH + 1) if p % 12 == pc] for pc in pcs]
    for combo in itertools.product(*options):
        notes = sorted(combo)
        if notes[-1] - notes[0] <= MAX_SPAN:
            yield notes


def _cost(notes: list[int], previous: list[int] | None) -> float:
    centre = abs(sum(notes) / len(notes) - CENTER)
    mud = 3 if notes[0] < 55 and notes[1] - notes[0] < 5 else 0  # close and low = muddy
    if previous is None:
        return centre + 0.2 * (notes[-1] - notes[0]) + mud
    moved = sum(min(abs(n - p) for p in previous) for n in notes)
    return moved + 0.3 * centre + mud


def voice(pcs: list[int], previous: list[int] | None) -> list[int]:
    """The voicing of `pcs` that moves least from `previous` (MIDI notes, low to high)."""
    return min(_candidates(pcs), key=lambda notes: _cost(notes, previous))


def _bar(rhythm: str, swing: float, voicing: list[int]):
    """(start, length, pitches, accent) for one 4-beat bar of `rhythm`."""

    def late(eighth: int) -> float:  # the odd eighths are the off-beats: they swing
        return swing if eighth % 2 else 0.0

    match rhythm:
        case "pulse_quarters":
            return [(float(b), 0.9, voicing, 6 if b == 0 else 0) for b in range(4)]
        case "pulse_eighths":
            return [(i * 0.5 + late(i), 0.42, voicing, 6 if i == 0 else -10 if i % 2 else 0)
                    for i in range(8)]  # fmt: skip
        case "stabs_offbeat":
            return [(b + 0.5 + swing, 0.35, voicing, 0) for b in range(4)]
        case "syncopated_stabs":
            return [(s * 0.25 + swing_offset(s, swing), 0.3, voicing, 6 if s == 0 else 0)
                    for s in SYNCOPATED_STEPS]  # fmt: skip
        case "charleston":
            return [(0.0, 1.4, voicing, 6), (1.5 + swing, 2.4, voicing, -4)]
        case "broken":
            lows, top = voicing[:-1] or voicing, voicing[-1]
            order = [lows[0], top, lows[1 % len(lows)], top,
                     lows[2 % len(lows)], top, lows[1 % len(lows)], top]  # fmt: skip
            # Each note rings to the end of the bar, like a held sustain pedal.
            return [(i * 0.5 + late(i), 4 - i * 0.5, [p], 6 if i == 0 else -8 if p == top else 0)
                    for i, p in enumerate(order)]  # fmt: skip
        case "arp_up":
            return [(i * 0.5 + late(i), 0.5, [voicing[i % len(voicing)]], 0) for i in range(8)]
    raise ValueError(f"unknown chord rhythm '{rhythm}'")


def _hits(rhythm: str, beats: float, swing: float, voicing: list[int]):
    """(start, length, pitches, accent) for one chord lasting `beats`: the rhythm's bar,
    repeated, and cut off where the chord ends."""
    if rhythm == "sustain":
        return [(0.0, beats, voicing, 6)]
    hits = []
    bar = 0.0
    while bar < beats:
        for start, length, pitches, accent in _bar(rhythm, swing, voicing):
            at = bar + start
            if at < beats:
                hits.append((at, min(length, beats - at), pitches, accent))
        bar += 4
    return hits


def chord_notes(
    events: list[ChordEvent],
    key: str,
    mode: str,
    voicing_style: str,
    rhythm: str,
    swing: float,
    energy: float,
    rng: random.Random,
    previous: list[int] | None = None,
) -> tuple[list[Note], list[int] | None]:
    """Play the chord events. Returns the notes and the last voicing used, so the
    next section can continue the voice leading."""
    notes: list[Note] = []
    base = BASE_VELOCITY[rhythm] * (0.8 + 0.3 * energy)
    for event in events:
        pcs = chord_pitch_classes(event.rn, key, mode, voicing_style)
        previous = voice(pcs, previous)
        for start, length, pitches, accent in _hits(rhythm, event.beats, swing, previous):
            for pitch in pitches:
                velocity = round(base) + accent + rng.randint(-HUMANIZE, HUMANIZE)
                notes.append(
                    Note(
                        pitch=pitch,
                        start=round(event.start + start, 4),
                        length=length,
                        velocity=max(1, min(127, velocity)),
                    )
                )
    return notes, previous
