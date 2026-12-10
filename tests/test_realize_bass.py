import random
from itertools import pairwise
from pathlib import Path

import pytest

from staccato.realize import realize
from staccato.realize.bass import CENTER, HIGH, LOW, bass_notes, place_root
from staccato.realize.chords import ChordEvent, chord_events
from staccato.schema import load_plan
from staccato.theory import chord_tones, scale_pitch_classes

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
GOOD = sorted(PLANS.glob("*.json"))


def _play(pattern: str, progression=(("i", 4.0),), swing=0.0, key="D", mode="minor"):
    events, pos = [], 0.0
    for rn, beats in progression:
        events.append(ChordEvent(rn, pos, beats))
        pos += beats
    notes, _ = bass_notes(events, key, mode, pattern, swing, 0.5, random.Random(1))
    return notes


# --- where: register ------------------------------------------------------------


def test_first_root_sits_near_the_middle_of_the_range():
    assert place_root(2, None) == 38  # D2, closest D to E2
    assert LOW <= place_root(11, None) <= HIGH


def test_roots_follow_the_previous_note():
    assert place_root(7, 38) == 43  # D2 -> G2 (up a fourth), not G1 (down a fifth)
    assert place_root(0, 38) == 36  # D2 -> C2 (down a step), not C3


# --- when: patterns ---------------------------------------------------------------


def test_root_whole_holds_the_root():
    notes = _play("root_whole")
    assert [(n.start, n.pitch) for n in notes] == [(0, 38)]


def test_root_fifth_plays_the_fifth_on_beat_three():
    notes = _play("root_fifth")
    assert [(n.start, n.pitch) for n in notes] == [(0, 38), (2, 45)]  # D2, A2


def test_root_eighths_fills_every_eighth_with_swing():
    notes = _play("root_eighths", swing=0.1)
    assert [n.start for n in notes] == [0, 0.6, 1, 1.6, 2, 2.6, 3, 3.6]
    assert {n.pitch for n in notes} == {38}


def test_root_offbeat_skips_the_beat():
    assert [n.start for n in _play("root_offbeat")] == [0.5, 1.5, 2.5, 3.5]


def test_octave_pump_alternates_low_and_high():
    pitches = [n.pitch for n in _play("octave_pump")]
    assert pitches == [38, 50] * 4


def test_walking_steps_into_the_next_chord():
    # D minor: i (D) then iv (G). Beat 4 of the D bar should lead into G by a step.
    notes = _play("walking", progression=(("i", 4.0), ("iv", 4.0)))
    first_bar = [n.pitch for n in notes if n.start < 4]
    assert first_bar[:3] == [38, 41, 45]  # D F A
    g = next(n.pitch for n in notes if n.start == 4)
    assert abs(first_bar[3] - g) <= 2
    scale = set(scale_pitch_classes("D", "minor"))
    assert all(n.pitch % 12 in scale for n in notes)


def test_short_chord_plays_only_the_start_of_the_pattern():
    notes = _play("root_fifth", progression=(("i", 2.0), ("VI", 2.0)))
    assert [n.start for n in notes] == [0, 2]  # each chord gets just its root
    assert all(n.start + n.length <= 4 for n in notes)


def test_long_chord_repeats_the_pattern_every_bar():
    assert [n.start for n in _play("root_fifth", progression=(("i", 8.0),))] == [0, 2, 4, 6]


# --- whole songs -------------------------------------------------------------------


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_bass_plays_the_chord_playing(path):
    plan = load_plan(path)
    if plan.parts.bass is None:
        pytest.skip("no bass part")
    for clip in realize(plan).track("bass").clips:
        section = plan.section(clip.name.split("_", 1)[1])
        events = chord_events(section.chords, section.bars * 4)
        for note in clip.notes:
            event = next(e for e in reversed(events) if e.start <= note.start)
            tones = chord_tones(event.rn, plan.key, plan.mode)
            allowed = {tones.root, (tones.root + tones.intervals[2]) % 12}
            if note.start >= event.start + event.beats - 1:  # the last beat may step in
                allowed |= set(scale_pitch_classes(plan.key, plan.mode))
            assert note.pitch % 12 in allowed, (clip.name, note, event.rn)
            assert LOW <= note.pitch <= HIGH + 12  # octave_pump adds the octave above


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_every_chord_change_starts_on_the_root(path):
    plan = load_plan(path)
    if plan.parts.bass is None or plan.parts.bass.pattern == "root_offbeat":
        pytest.skip("no bass on the downbeat")
    for clip in realize(plan).track("bass").clips:
        section = plan.section(clip.name.split("_", 1)[1])
        for event in chord_events(section.chords, section.bars * 4):
            first = min((n for n in clip.notes if n.start >= event.start), key=lambda n: n.start)
            assert first.start == pytest.approx(event.start, abs=0.1)  # the feel: a hair late
            assert first.pitch % 12 == chord_tones(event.rn, plan.key, plan.mode).root


def test_bass_line_moves_smoothly():
    plan = load_plan(PLANS / "lofi_d_minor_rainy_window.json")
    roots = [
        n.pitch for c in realize(plan).track("bass").clips for n in c.notes if n.start % 4 == 0
    ]
    assert all(abs(b - a) <= 7 for a, b in pairwise(roots))  # never more than a fifth
    assert abs(sum(roots) / len(roots) - CENTER) < 6


def test_muted_bass_has_no_clip():
    plan = load_plan(PLANS / "lofi_a_minor_late_study.json")  # the intro mutes bass
    names = [c.name for c in realize(plan).track("bass").clips]
    assert names and not any(n.endswith("_intro") for n in names)


def test_same_seed_same_bass():
    plan = load_plan(PLANS / "house_a_minor_after_hours.json")
    assert realize(plan, seed=5).track("bass") == realize(plan, seed=5).track("bass")
