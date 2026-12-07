"""Theory core tests. Where music21 has an answer, it is the reference."""

import itertools
import re
from pathlib import Path

import pytest
from music21 import harmony, scale

from staccato.schema import load_plan
from staccato.schema.models import ROMAN_PATTERN
from staccato.theory import (
    chord_tones,
    degree_midi,
    degree_pc,
    midi_name,
    note_name,
    outside_key,
    parse_roman,
    pitch_class,
    prefers_flats,
    scale_pitch_classes,
    spell_chord,
)
from staccato.theory.core import ROMAN_RE

TONICS = ["C", "C#", "Db", "D", "Eb", "E", "F", "F#", "Gb", "G", "Ab", "A", "Bb", "B"]
GOOD_PLANS = sorted((Path(__file__).parent.parent / "examples/plans/good").glob("*.json"))


def m21(name: str) -> str:
    """music21 writes flats as '-': Bb -> B-."""
    return name[0] + name[1:].replace("b", "-")


def m21_pcs(pitches) -> list[int]:
    return [p.pitchClass for p in pitches]


# --- notes -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, pc", [("C", 0), ("C#", 1), ("Db", 1), ("E", 4), ("E#", 5), ("Bb", 10), ("Cb", 11)]
)
def test_pitch_class(name, pc):
    assert pitch_class(name) == pc


@pytest.mark.parametrize("bad", ["H", "", "c", "C-", "Bx"])
def test_bad_note_names_rejected(bad):
    with pytest.raises(ValueError):
        pitch_class(bad)


def test_names_and_midi():
    assert note_name(10) == "A#" and note_name(10, flats=True) == "Bb"
    assert midi_name(60) == "C4"
    assert midi_name(70, flats=True) == "Bb4"
    assert prefers_flats("D", "minor") and not prefers_flats("E", "major")


# --- scales and degrees, checked against music21 ------------------------------


@pytest.mark.parametrize("tonic", TONICS)
@pytest.mark.parametrize("mode", ["major", "minor"])
def test_scale_matches_music21(tonic, mode):
    ref = (scale.MajorScale if mode == "major" else scale.MinorScale)(m21(tonic))
    expected = m21_pcs(ref.getPitches()[:7])
    assert list(scale_pitch_classes(tonic, mode)) == expected


@pytest.mark.parametrize("tonic", TONICS)
@pytest.mark.parametrize("mode", ["major", "minor"])
def test_degrees_match_music21(tonic, mode):
    ref = (scale.MajorScale if mode == "major" else scale.MinorScale)(m21(tonic))
    for degree in range(1, 8):
        assert degree_pc(tonic, mode, degree) == ref.pitchFromDegree(degree).pitchClass


def test_degree_midi_counts_up_from_the_tonic():
    assert degree_midi("D", "minor", 1) == 62  # D4
    assert degree_midi("D", "minor", 5) == 69  # A4
    assert degree_midi("D", "minor", 1, octave=1) == 74  # D5
    assert degree_midi("E", "major", 7) == 75  # D#5, above E4
    assert degree_midi("D", "minor", 7, accidental=1) == 73  # C#5, raised 7th


# --- Roman numeral chords, checked against music21 chord symbols ---------------


@pytest.mark.parametrize(
    "rn, tonic, mode, symbol",
    [
        ("i7", "D", "minor", "Dm7"),
        ("VImaj7", "D", "minor", "B-maj7"),
        ("IIImaj7", "D", "minor", "Fmaj7"),
        ("VII", "D", "minor", "C"),
        ("V7", "D", "minor", "A7"),
        ("iv7", "D", "minor", "Gm7"),
        ("iiø7", "A", "minor", "Bm7b5"),
        ("v7", "A", "minor", "Em7"),
        ("i9", "A", "minor", "Am9"),
        ("iv9", "A", "minor", "Dm9"),
        ("IVmaj7", "Eb", "major", "A-maj7"),
        ("iii7", "Eb", "major", "Gm7"),
        ("V7", "Eb", "major", "B-7"),
        ("IV7", "E", "major", "A7"),
        ("bVII", "C", "major", "B-"),
        ("bII", "D", "minor", "E-"),
        ("viio7", "C", "major", "Bdim7"),
        ("I+", "C", "major", "Caug"),
        ("Isus4", "C", "major", "Csus4"),
        ("Isus2", "C", "major", "Csus2"),
        ("I6", "C", "major", "C6"),
        ("Iadd9", "C", "major", "Cadd9"),
        ("V11", "C", "major", "G11"),
        ("V13", "C", "major", "G13"),
    ],
)
def test_chords_match_music21(rn, tonic, mode, symbol):
    expected = m21_pcs(harmony.ChordSymbol(symbol).pitches)
    assert list(chord_tones(rn, tonic, mode).pitch_classes) == expected


@pytest.mark.parametrize(
    "rn, tonic, mode, symbol",
    [
        ("V7", "D", "minor", "A7"),
        ("VImaj7", "D", "minor", "B-maj7"),
        ("bII", "D", "minor", "E-"),
        ("iiø7", "A", "minor", "Bm7b5"),
        ("viio7", "C", "major", "Bdim7"),
        ("I+", "C", "major", "Caug"),
        ("Isus4", "C", "major", "Csus4"),
        ("I6", "C", "major", "C6"),
        ("V13", "C", "major", "G13"),
        ("V7", "F#", "major", "C#7"),
        ("IV", "Gb", "major", "C-"),
        ("i9", "A", "minor", "Am9"),
    ],
)
def test_chord_spelling_matches_music21(rn, tonic, mode, symbol):
    expected = [p.name.replace("-", "b") for p in harmony.ChordSymbol(symbol).pitches]
    assert spell_chord(rn, tonic, mode) == expected


def test_chords_music21_cannot_name():
    assert chord_tones("Imaj9", "C", "major").name() == "C-E-G-B-D"
    assert chord_tones("imaj7", "C", "minor").name(flats=True) == "C-Eb-G-B"


def test_first_sound_loop_is_i_VI_III_VII_in_d_minor():
    from staccato.first_sound import CHORDS

    for rn, (_, pitches) in zip(["i", "VI", "III", "VII"], CHORDS, strict=True):
        assert {p % 12 for p in pitches} == set(chord_tones(rn, "D", "minor").pitch_classes)


def test_outside_key():
    assert outside_key(chord_tones("IV7", "E", "major").pitch_classes, "E", "major") == [7]
    assert outside_key(chord_tones("V7", "D", "minor").pitch_classes, "D", "minor") == [1]
    assert outside_key(chord_tones("i7", "D", "minor").pitch_classes, "D", "minor") == []


# --- agreement with the schema -------------------------------------------------


def test_schema_and_theory_accept_the_same_numerals():
    schema_re = re.compile(ROMAN_PATTERN)
    numerals = ["I", "II", "III", "IV", "V", "VI", "VII", "i", "ii", "iii", "iv", "v", "vi", "vii"]
    for parts in itertools.product(
        ["", "b", "#", "x"],
        numerals + ["VIII", "iiii"],
        ["", "o", "ø", "+"],
        ["", "7", "maj7", "maj9", "9", "11", "13", "6", "add9", "sus2", "sus4", "m7"],
    ):
        rn = "".join(parts)
        assert bool(schema_re.match(rn)) == bool(ROMAN_RE.match(rn)), rn


@pytest.mark.parametrize("path", GOOD_PLANS, ids=lambda p: p.name)
def test_every_example_chord_has_notes(path):
    plan = load_plan(path)
    for section in plan.sections:
        for chord in section.chords:
            tones = chord_tones(chord.rn, plan.key, plan.mode)
            assert len(tones.pitch_classes) >= 3


def test_parse_roman_fields():
    r = parse_roman("bVIImaj7")
    assert (r.accidental, r.degree, r.upper, r.quality, r.ext) == (-1, 7, True, "", "maj7")
