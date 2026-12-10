"""Bass: chord roots, in a pattern, in a low register that moves smoothly.

Each chord's root is placed in the octave closest to the previous bass note, with a
gentle pull toward the middle of the range, so the line steps instead of leaping.

Patterns, per 4-beat bar (shorter chords play the start of the pattern):
    root_whole     root held for the bar
    root_fifth     root on beat 1, the chord's fifth on beat 3
    root_eighths   root on every eighth note
    root_offbeat   root on the "and" of every beat (house)
    octave_pump    low root on the beat, the octave above on the "and"
    walking        root, third, fifth, then a scale step leading into the next chord

Any pattern can step into the next chord instead of jumping to it: on a chord's last
beat, the last note becomes a scale step next to the coming root (a held note gives way
to an eighth-note pickup). How often depends on the genre: often in lo-fi, rarely in
house, where the bass sits on its roots.
"""

import random

from staccato.realize.chords import ChordEvent
from staccato.session.model import Note
from staccato.theory import chord_tones, scale_pitch_classes

LOW, HIGH, CENTER = 28, 55, 40  # E1 to G3, centred on E2
BASE_VELOCITY = 92
HUMANIZE = 4


def place_root(pc: int, previous: int | None) -> int:
    """The MIDI note for pitch class `pc` closest to the previous bass note."""
    target = CENTER if previous is None else previous
    options = [p for p in range(LOW, HIGH + 1) if p % 12 == pc]
    return min(options, key=lambda p: (abs(p - target) + 0.3 * abs(p - CENTER), p))


def _step_into(target: int, from_note: int, scale: set[int]) -> int:
    """A scale note next to `target`, approached from the side we are coming from."""
    direction = -1 if target > from_note else 1
    for distance in (1, 2):
        note = target + direction * distance
        if note % 12 in scale:
            return note
    return target + direction * 2


def _bar_hits(pattern: str, root: int, third: int, fifth: int, approach: int | None):
    """(start, length, pitch, is_offbeat) for one 4-beat bar."""
    match pattern:
        case "root_whole":
            return [(0.0, 3.9, root, False)]
        case "root_fifth":
            return [(0.0, 1.9, root, False), (2.0, 1.9, fifth, False)]
        case "root_eighths":
            return [(i * 0.5, 0.45, root, bool(i % 2)) for i in range(8)]
        case "root_offbeat":
            return [(b + 0.5, 0.4, root, True) for b in range(4)]
        case "octave_pump":
            return [(i * 0.5, 0.4, root + 12 * (i % 2), bool(i % 2)) for i in range(8)]
        case "walking":
            last = approach if approach is not None else fifth
            return [(0.0, 0.9, root, False), (1.0, 0.9, third, False),
                    (2.0, 0.9, fifth, False), (3.0, 0.9, last, False)]  # fmt: skip
    raise ValueError(f"unknown bass pattern '{pattern}'")


def _step_into_next(hits, beats: float, next_root: int, scale: set[int], swing: float):
    """End the chord on a scale step next to the coming root. A last note on the final
    beat changes pitch; a note held over it gives way to an eighth-note pickup."""
    at, length, pitch, start = hits[-1]
    if beats - at <= 1.0:  # the last note starts on the final beat: it leads in
        hits[-1] = (at, length, _step_into(next_root, pitch, scale), start)
        return hits
    pickup = beats - 0.5 + swing
    if pickup <= at:
        return hits
    hits[-1] = (at, pickup - at - 0.05, pitch, start)
    return [*hits, (pickup, beats - pickup, _step_into(next_root, pitch, scale), 0.5)]


def bass_notes(
    events: list[ChordEvent],
    key: str,
    mode: str,
    pattern: str,
    swing: float,
    energy: float,
    rng: random.Random,
    previous: int | None = None,
    approach_chance: float = 0.0,
) -> tuple[list[Note], int | None]:
    """Play the bass under the chord events. Returns the notes and the last root
    played, so the next section continues smoothly. Each chord change is stepped into
    with probability `approach_chance`."""
    scale = set(scale_pitch_classes(key, mode))
    base = BASE_VELOCITY * (0.8 + 0.3 * energy)
    notes: list[Note] = []

    for i, event in enumerate(events):
        tones = chord_tones(event.rn, key, mode)
        root = place_root(tones.root, previous)
        third = root + tones.intervals[1]
        fifth = root + tones.intervals[2]
        following = events[(i + 1) % len(events)]  # the progression loops
        next_root = place_root(chord_tones(following.rn, key, mode).root, root)

        changes = next_root % 12 != root % 12
        step_in = changes and pattern != "walking" and rng.random() < approach_chance
        bar_start = 0.0
        while bar_start < event.beats:
            last_bar = bar_start + 4 >= event.beats
            approach = _step_into(next_root, fifth, scale) if last_bar else None
            hits = []
            for start, length, pitch, offbeat in _bar_hits(pattern, root, third, fifth, approach):
                at = bar_start + start + (swing if offbeat else 0.0)
                if at >= event.beats:
                    break  # a short chord plays only the start of the pattern
                hits.append((at, min(length, event.beats - at), pitch, start))
            if last_bar and step_in and hits:
                hits = _step_into_next(hits, event.beats, next_root, scale, swing)
            for at, length, pitch, start in hits:
                accent = 8 if start == 0 else 0
                velocity = round(base) + accent + rng.randint(-HUMANIZE, HUMANIZE)
                notes.append(
                    Note(
                        pitch=pitch,
                        start=round(event.start + at, 4),
                        length=round(length, 4),
                        velocity=max(1, min(127, velocity)),
                    )
                )
            bar_start += 4
        previous = root
    return notes, previous
