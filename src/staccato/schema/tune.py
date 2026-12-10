"""Tunes: a section's melody, written note by note in a compact text notation.

    "3:1 5:1 6:2 | 5:3 r:1"

Bars are separated by `|` and each adds up to 4 beats. A note is a scale degree and
its length in beats, `degree:beats`:

    1 to 7     the scale degree, in the melody's home octave (the motif's)
    ' or ,     after the degree: an octave up or down ("1'" is the tonic above, "5," the
               fifth below); two marks move two octaves
    b or #     before the degree: a half step down or up ("b7:1" in major is the flat 7)
    r          a rest, "r:1"
    beats      0.25 (a sixteenth) up to 4, in quarter beats

A tune shorter than its section repeats, so a 4-bar tune fills an 8-bar section twice;
the section's bars must be a whole number of tune lengths. The notation is short on
purpose: a model writes it in a quarter of the tokens a JSON list would take.
"""

import re
from dataclasses import dataclass

BEATS_PER_BAR = 4
TOKEN = re.compile(r"^(?:(r)|([b#]?)([1-7])([',]*)):(\d+(?:\.\d+)?)$")
MAX_OCTAVES = 2


class TuneError(ValueError):
    pass


@dataclass(frozen=True)
class TuneNote:
    degree: int | None  # 1-7, or None for a rest
    accidental: int  # -1 flat, 0, 1 sharp
    octave: int  # from the home octave
    beats: float


def parse_note(token: str) -> TuneNote:
    match = TOKEN.match(token.replace("’", "'"))
    if not match:
        raise TuneError(
            f"'{token}' is not a note: write degree:beats, like 5:1, 1':2, b7:0.5 or r:1"
        )
    rest, accidental, degree, marks, beats_text = match.groups()
    marks, accidental = marks or "", accidental or ""
    beats = float(beats_text)
    if not 0 < beats <= BEATS_PER_BAR or (beats * 4) % 1:
        raise TuneError(f"'{token}': beats must be 0.25 to 4, in quarter beats")
    octave = marks.count("'") - marks.count(",")
    if abs(octave) > MAX_OCTAVES:
        raise TuneError(f"'{token}': at most {MAX_OCTAVES} octave marks")
    if rest:
        return TuneNote(None, 0, 0, beats)
    return TuneNote(int(degree), {"b": -1, "#": 1, "": 0}[accidental], octave, beats)


def split_bars(text: str) -> list[list[str]]:
    """The tune's bars, each a list of note tokens. A trailing `|` is fine."""
    bars = [bar.split() for bar in text.split("|")]
    while bars and not bars[-1]:
        bars.pop()
    return bars


def parse_tune(text: str) -> list[list[TuneNote]]:
    """The tune as bars of notes. Raises TuneError, saying exactly what is wrong."""
    bars = split_bars(text)
    if not bars:
        raise TuneError("the tune is empty")
    parsed = []
    for i, tokens in enumerate(bars, start=1):
        if not tokens:
            raise TuneError(f"bar {i} is empty: use r:4 for a bar of rest")
        notes = [parse_note(t) for t in tokens]
        total = sum(n.beats for n in notes)
        if abs(total - BEATS_PER_BAR) > 1e-9:
            raise TuneError(f"bar {i} adds up to {total:g} beats, not 4")
        parsed.append(notes)
    return parsed


def format_note(note: TuneNote) -> str:
    if note.degree is None:
        return f"r:{note.beats:g}"
    accidental = {-1: "b", 0: "", 1: "#"}[note.accidental]
    marks = "'" * note.octave if note.octave > 0 else "," * -note.octave
    return f"{accidental}{note.degree}{marks}:{note.beats:g}"
