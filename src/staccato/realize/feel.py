"""Feel: where each part sits against the beat, the last touch on every clip.

A drum machine and a sequencer put every note exactly on the grid; players don't. The
genre's feel says how far each part leans back (a lazy lo-fi snare lands a little
late), how loose everything is (a small random lateness on every note), and how a
chord is played: all at once, or rolled from the lowest note up like a keys player's
hand. House stays tight; lo-fi leans back.

Notes only ever move later, never earlier, so a note is never pulled into the chord
before it. The melody is left on the grid: it is the part people hum, and the checks
that keep it in tune with the chords read its timing.
"""

import random

from staccato.genres.profile import Feel
from staccato.schema.instruments import DRUM_SOUNDS
from staccato.session.model import Note

DRUM_NAMES = {pitch: name for name, pitch in DRUM_SOUNDS.items()}
SHORTEST = 0.05  # beats: a note is never squeezed shorter than this


def apply_feel(
    notes: list[Note], role: str, feel: Feel, clip_length: float, rng: random.Random
) -> list[Note]:
    """`notes` played with the genre's `feel`, kept inside the clip."""
    if role == "melody" or not notes:
        return notes
    # Rolled chords: the n-th note up of each chord comes n x roll beats late.
    rank: dict[int, int] = {}
    if role == "chords" and feel.roll:
        by_start: dict[float, list[int]] = {}
        for i, n in enumerate(notes):
            by_start.setdefault(n.start, []).append(i)
        for indexes in by_start.values():
            for r, i in enumerate(sorted(indexes, key=lambda i: notes[i].pitch)):
                rank[i] = r

    played = []
    for i, n in enumerate(notes):
        name = DRUM_NAMES.get(n.pitch, "") if role == "drums" else role
        late = feel.late.get(name, 0.0) + rng.uniform(0, feel.jitter) + rank.get(i, 0) * feel.roll
        start = min(n.start + late, clip_length - SHORTEST)
        end = min(n.start + n.length, clip_length)  # notes keep their end, so a late note
        length = max(SHORTEST, end - start)  # is shorter, not longer, and stays in the clip
        played.append(n.model_copy(update={"start": round(start, 4), "length": round(length, 4)}))
    return sorted(played, key=lambda n: (n.start, n.pitch))
