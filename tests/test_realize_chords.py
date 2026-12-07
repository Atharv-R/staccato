import random
from itertools import pairwise
from pathlib import Path

import pytest

from staccato.realize import realize
from staccato.realize.chords import (
    HIGH,
    LOW,
    ChordEvent,
    chord_events,
    chord_notes,
    chord_pitch_classes,
    voice,
)
from staccato.schema import Chord, load_plan

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
GOOD = sorted(PLANS.glob("*.json"))


def _play(rhythm: str, rn="i7", beats=4.0, swing=0.0):
    events = [ChordEvent(rn, 0.0, beats)]
    notes, _ = chord_notes(events, "D", "minor", "sevenths", rhythm, swing, 0.5, random.Random(1))
    return notes


# --- which notes ----------------------------------------------------------------


def test_triads_keep_three_notes():
    assert chord_pitch_classes("i7", "D", "minor", "triads") == [2, 5, 9]  # D F A


def test_sevenths_add_the_keys_own_seventh():
    # VII in D minor is C-E-G; the seventh in the key is Bb (not B).
    assert chord_pitch_classes("VII", "D", "minor", "sevenths") == [0, 4, 7, 10]
    # A chord that already has a seventh is left alone.
    assert chord_pitch_classes("VImaj7", "D", "minor", "sevenths") == [10, 2, 5, 9]


def test_extended_adds_a_ninth_only_when_it_fits_the_key():
    assert chord_pitch_classes("i", "A", "minor", "extended") == [9, 0, 4, 7, 11]  # Am9
    # iii in C major is E minor; its ninth would be F#, outside C major: skipped.
    assert chord_pitch_classes("iii", "C", "major", "extended") == [4, 7, 11, 2]


# --- where: voice leading -------------------------------------------------------


def test_voicings_stay_in_range_and_compact():
    previous = None
    for rn in ["i7", "VImaj7", "IIImaj7", "V7", "iv7", "VII"]:
        previous = voice(chord_pitch_classes(rn, "D", "minor", "sevenths"), previous)
        assert LOW <= previous[0] and previous[-1] <= HIGH
        assert previous[-1] - previous[0] <= 16


def _movement(chain: list[list[int]]) -> int:
    """Total semitones the notes travel from each chord to the next."""
    return sum(sum(min(abs(n - p) for p in a) for n in b) for a, b in pairwise(chain))


def test_voice_leading_moves_far_less_than_root_position():
    progression = ["i7", "VImaj7", "IIImaj7", "V7"] * 2
    led, previous = [], None
    for rn in progression:
        previous = voice(chord_pitch_classes(rn, "D", "minor", "sevenths"), previous)
        led.append(previous)
    root_position = []
    for rn in progression:  # naive: every chord stacked up from its root, around C3-C4
        pcs = chord_pitch_classes(rn, "D", "minor", "sevenths")
        bottom = 48 + pcs[0] if pcs[0] >= 2 else 60 + pcs[0]
        root_position.append(sorted(bottom + (pc - pcs[0]) % 12 for pc in pcs))
    assert _movement(led) * 3 < _movement(root_position)  # 17 vs 72 semitones


def test_shared_notes_stay_put():
    dm7 = voice(chord_pitch_classes("i7", "D", "minor", "sevenths"), None)
    bbmaj7 = voice(chord_pitch_classes("VImaj7", "D", "minor", "sevenths"), dm7)
    # Dm7 and Bbmaj7 share D, F and A: those should not move.
    shared = {n for n in dm7 if n % 12 in {2, 5, 9}}
    assert shared <= set(bbmaj7)


# --- when: rhythms ------------------------------------------------------------


def test_sustain_holds_one_chord():
    notes = _play("sustain")
    assert {n.start for n in notes} == {0} and {n.length for n in notes} == {4}


def test_pulse_quarters_hits_every_beat():
    assert sorted({n.start for n in _play("pulse_quarters")}) == [0, 1, 2, 3]


def test_stabs_land_on_the_offbeats_with_swing():
    assert sorted({n.start for n in _play("stabs_offbeat", swing=0.08)}) == [
        0.58,
        1.58,
        2.58,
        3.58,
    ]


def test_arp_climbs_through_the_chord():
    notes = _play("arp_up")
    assert len(notes) == 8  # eighth notes over 4 beats
    first_four = [n.pitch for n in sorted(notes, key=lambda n: n.start)[:4]]
    assert first_four == sorted(first_four)


def test_progression_loops_to_fill_the_section():
    chords = [Chord(rn="i7", beats=4), Chord(rn="VImaj7", beats=4)]
    events = chord_events(chords, 16)
    assert [(e.rn, e.start) for e in events] == [
        ("i7", 0),
        ("VImaj7", 4),
        ("i7", 8),
        ("VImaj7", 12),
    ]


# --- whole songs ----------------------------------------------------------------


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_every_chord_note_belongs_to_the_chord_playing(path):
    plan = load_plan(path)
    if plan.parts.chords is None:
        pytest.skip("no chords part")
    session = realize(plan)
    for clip in session.track("chords").clips:
        section = plan.section(clip.name.split("_", 1)[1])
        events = chord_events(section.chords, section.bars * 4)
        for note in clip.notes:
            event = next(e for e in reversed(events) if e.start <= note.start)
            allowed = chord_pitch_classes(event.rn, plan.key, plan.mode, plan.parts.chords.voicing)
            assert note.pitch % 12 in allowed, (clip.name, note, event.rn)


def test_voice_leading_continues_across_sections():
    plan = load_plan(PLANS / "lofi_d_minor_rainy_window.json")
    clips = realize(plan).track("chords").clips
    end_of_intro = [
        n.pitch for n in clips[0].notes if n.start == max(x.start for x in clips[0].notes)
    ]
    start_of_a = [n.pitch for n in clips[1].notes if n.start == 0]
    moved = sum(min(abs(n - p) for p in end_of_intro) for n in start_of_a)
    assert moved <= 6  # VII -> i7 glides instead of jumping


def test_muted_chords_have_no_clip():
    plan = load_plan(PLANS / "house_a_minor_after_hours.json")  # the intro mutes chords
    names = [c.name for c in realize(plan).track("chords").clips]
    assert "01_intro" not in names and len(names) == 4
