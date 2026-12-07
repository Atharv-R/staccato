"""Music arithmetic: notes, scales, scale degrees and Roman numeral chords.

Everything here is a small pure function on numbers. Pitch classes are 0-11
(C=0, C#/Db=1, ... B=11); MIDI notes are 0-127 (middle C = C4 = 60).

How Roman numerals are read (chord-symbol style, as in pop and jazz):
- The numeral picks the root: a degree of the key's own scale. In D minor, VI is Bb.
  A leading b or # moves that root down or up a semitone: bVII in C major is Bb.
- Case picks the triad: uppercase major, lowercase minor. o is diminished,
  + augmented, and ø is half-diminished (it always includes a minor seventh).
- The extension is literal, like a chord symbol: 7 is a minor seventh above the
  root (V7 = dominant seventh, i7 = minor seventh), maj7 a major seventh.
  So IV7 in E major is A7, with a G natural that is outside the key.
"""

import re
from dataclasses import dataclass
from typing import Literal

Mode = Literal["major", "minor"]

LETTER_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")

# Semitones above the tonic for each scale degree 1-7.
SCALE_STEPS: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),  # natural minor
}

# Keys written with flats in their key signature (the rest use sharps or none).
FLAT_KEYS = {
    "major": {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb"},
    "minor": {"D", "G", "C", "F", "Bb", "Eb", "Ab"},
}

TRIADS = {
    "major": (0, 4, 7),
    "minor": (0, 3, 7),
    "diminished": (0, 3, 6),
    "augmented": (0, 4, 8),
}

ROMAN_RE = re.compile(
    r"^(?P<acc>[b#]?)"
    r"(?P<numeral>VII|VI|V|IV|III|II|I|vii|vi|v|iv|iii|ii|i)"
    r"(?P<quality>o|ø|\+)?"
    r"(?P<ext>maj7|maj9|7|9|11|13|6|add9|sus2|sus4)?$"
)
NUMERAL_DEGREE = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7}


# --- Notes -------------------------------------------------------------------


def pitch_class(name: str) -> int:
    """'C' -> 0, 'F#' -> 6, 'Bb' -> 10. Accepts several accidentals: 'Ebb' -> 2."""
    if not name or name[0] not in LETTER_PC or set(name[1:]) - {"#", "b"}:
        raise ValueError(f"'{name}' is not a note name (examples: C, F#, Bb)")
    return (LETTER_PC[name[0]] + name.count("#") - name[1:].count("b")) % 12


def prefers_flats(tonic: str, mode: Mode) -> bool:
    return tonic in FLAT_KEYS[mode]


def note_name(pc: int, flats: bool = False) -> str:
    """A pitch class as a name: 10 -> 'A#', or 'Bb' with flats=True."""
    return (FLAT_NAMES if flats else SHARP_NAMES)[pc % 12]


def midi_name(midi: int, flats: bool = False) -> str:
    """60 -> 'C4', 70 -> 'A#4' (or 'Bb4')."""
    return f"{note_name(midi, flats)}{midi // 12 - 1}"


# --- Scales and degrees ------------------------------------------------------


def scale_pitch_classes(tonic: str, mode: Mode) -> tuple[int, ...]:
    """The 7 pitch classes of the key, in degree order. D minor -> (2, 4, 5, 7, 9, 10, 0)."""
    root = pitch_class(tonic)
    return tuple((root + step) % 12 for step in SCALE_STEPS[mode])


def degree_pc(tonic: str, mode: Mode, degree: int, accidental: int = 0) -> int:
    """The pitch class of a scale degree (1-7). E major, degree 5 -> B (11)."""
    if not 1 <= degree <= 7:
        raise ValueError(f"scale degree must be 1-7, got {degree}")
    return (scale_pitch_classes(tonic, mode)[degree - 1] + accidental) % 12


def tonic_midi(tonic: str, octave: int = 4) -> int:
    """The MIDI note of the tonic in a given octave: D in octave 4 -> 62."""
    return 12 * (octave + 1) + pitch_class(tonic)


def degree_midi(
    tonic: str, mode: Mode, degree: int, octave: int = 0, accidental: int = 0, base: int = 4
) -> int:
    """A scale degree as a MIDI note, counted up from the tonic in octave `base`.

    D minor: degree 1 -> 62 (D4), degree 5 -> 69 (A4), degree 1 with octave=1 -> 74 (D5).
    """
    step = SCALE_STEPS[mode][degree - 1] if 1 <= degree <= 7 else None
    if step is None:
        raise ValueError(f"scale degree must be 1-7, got {degree}")
    return tonic_midi(tonic, base) + step + 12 * octave + accidental


# --- Roman numeral chords ----------------------------------------------------


@dataclass(frozen=True)
class RomanNumeral:
    accidental: int  # -1 flat, 0 none, 1 sharp
    degree: int  # 1-7
    upper: bool  # uppercase numeral
    quality: str  # "", "o", "ø" or "+"
    ext: str  # "", "7", "maj7", ...


def parse_roman(rn: str) -> RomanNumeral:
    m = ROMAN_RE.match(rn)
    if not m:
        raise ValueError(f"'{rn}' is not a Roman numeral (examples: i, IV, V7, VImaj7, bVII)")
    numeral = m["numeral"]
    return RomanNumeral(
        accidental={"b": -1, "#": 1, "": 0}[m["acc"]],
        degree=NUMERAL_DEGREE[numeral.lower()],
        upper=numeral.isupper(),
        quality=m["quality"] or "",
        ext=m["ext"] or "",
    )


@dataclass(frozen=True)
class ChordTones:
    root: int  # pitch class of the root
    intervals: tuple[int, ...]  # semitones above the root, root first

    @property
    def pitch_classes(self) -> tuple[int, ...]:
        return tuple((self.root + i) % 12 for i in self.intervals)

    def name(self, flats: bool = False) -> str:
        return "-".join(note_name(pc, flats) for pc in self.pitch_classes)


def _triad(r: RomanNumeral) -> tuple[int, ...]:
    if r.quality in ("o", "ø"):
        return TRIADS["diminished"]
    if r.quality == "+":
        return TRIADS["augmented"]
    return TRIADS["major"] if r.upper else TRIADS["minor"]


def chord_intervals(r: RomanNumeral) -> tuple[int, ...]:
    triad = _triad(r)
    seventh = 9 if r.quality == "o" and r.ext else 10  # o7 is fully diminished
    ext = r.ext or ("7" if r.quality == "ø" else "")  # ø always has a seventh
    match ext:
        case "":
            return triad
        case "sus2":
            return (0, 2, triad[2])
        case "sus4":
            return (0, 5, triad[2])
        case "6":
            return (*triad, 9)
        case "add9":
            return (*triad, 14)
        case "7":
            return (*triad, seventh)
        case "maj7":
            return (*triad, 11)
        case "maj9":
            return (*triad, 11, 14)
        case "9":
            return (*triad, seventh, 14)
        case "11":
            return (*triad, seventh, 14, 17)
        case "13":
            return (*triad, seventh, 14, 17, 21)
    raise ValueError(f"unknown chord extension '{ext}'")


def chord_tones(rn: str, tonic: str, mode: Mode) -> ChordTones:
    """The notes of a Roman numeral chord in a key.

    chord_tones("VImaj7", "D", "minor") -> Bb-D-F-A
    """
    r = parse_roman(rn)
    return ChordTones(degree_pc(tonic, mode, r.degree, r.accidental), chord_intervals(r))


# Letters above the root for each interval: thirds are 2 letters up, fifths 4, ...
INTERVAL_LETTERS = {
    0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 4, 7: 4, 8: 4, 9: 5, 10: 6, 11: 6,
    13: 1, 14: 1, 15: 1, 17: 3, 18: 3, 20: 5, 21: 5,
}  # fmt: skip
LETTERS = "CDEFGAB"


def spell_chord(rn: str, tonic: str, mode: Mode) -> list[str]:
    """The chord's notes with proper letter names, stacked in thirds from the root.

    V7 in D minor -> ['A', 'C#', 'E', 'G'] (not Db: a third above A is a C of some kind).
    """
    r = parse_roman(rn)
    tones = chord_tones(rn, tonic, mode)
    root_letter = LETTERS.index(tonic[0]) + r.degree - 1
    names = []
    for interval in tones.intervals:
        # In a diminished seventh chord, 9 semitones is a double-flat seventh, not a sixth.
        diminished_seventh = interval == 9 and 6 in tones.intervals[:3]
        offset = 6 if diminished_seventh else INTERVAL_LETTERS[interval]
        letter = LETTERS[(root_letter + offset) % 7]
        shift = ((tones.root + interval) % 12 - LETTER_PC[letter] + 6) % 12 - 6
        names.append(letter + ("#" * shift if shift > 0 else "b" * -shift))
    return names


def avoid_note(pc: int, chord_pcs) -> bool:
    """A note a half step above one of the chord's notes, and not itself in the chord.

    Held against the chord it rubs (F over C-E-G, D over A-C#-E-G). A half step below
    a chord note is usually a colour instead (B over A minor is its ninth).
    """
    pcs = {p % 12 for p in chord_pcs}
    return pc % 12 not in pcs and (pc - 1) % 12 in pcs


def outside_key(pitch_classes, tonic: str, mode: Mode) -> list[int]:
    """The pitch classes not in the key's scale, in the order given."""
    scale = set(scale_pitch_classes(tonic, mode))
    return [pc for pc in pitch_classes if pc % 12 not in scale]
