"""Chord styles, the chorus hook, the bass stepping into chords, and the genre's feel."""

import random
from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.genres import load_genre
from staccato.genres.profile import Feel
from staccato.realize import realize
from staccato.realize.bass import bass_notes
from staccato.realize.chords import ChordEvent, _hits
from staccato.realize.feel import apply_feel
from staccato.realize.melody import Step, hook_from, motif_steps
from staccato.schema import SongPlan, load_plan
from staccato.session.model import Note
from staccato.theory import chord_tones, scale_pitch_classes
from staccato.verify import verify

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
VOICING = [57, 60, 64, 67]  # A3 C4 E4 G4: Am7


def plan(name: str) -> SongPlan:
    return load_plan(PLANS / f"{name}.json")


# --- chord styles ---------------------------------------------------------------------


def starts(rhythm: str, beats: float = 4.0) -> list[float]:
    return [h[0] for h in _hits(rhythm, beats, 0.0, VOICING)]


def test_chord_rhythms_land_where_they_should():
    assert starts("sustain") == [0]
    assert starts("charleston") == [0, 1.5]
    assert starts("syncopated_stabs") == [0, 0.75, 1.5, 2.5, 3]
    assert starts("pulse_eighths") == [i * 0.5 for i in range(8)]
    assert starts("charleston", 8.0) == [0, 1.5, 4, 5.5]  # a bar at a time
    assert starts("syncopated_stabs", 2.0) == [0, 0.75, 1.5]  # cut where the chord ends


def test_off_beats_are_softer_in_pulsing_eighths():
    accents = [h[3] for h in _hits("pulse_eighths", 4.0, 0.0, VOICING)]
    assert all(accents[i] < accents[i - 1] for i in range(1, 8, 2))


def test_broken_chords_play_one_note_at_a_time_and_ring_to_the_bar_end():
    hits = _hits("broken", 4.0, 0.0, VOICING)
    assert all(len(pitches) == 1 for _, _, pitches, _ in hits)
    assert hits[0][2] == [57] and hits[1][2] == [67]  # the low note, then the top
    assert all(start + length == pytest.approx(4.0) for start, length, _, _ in hits)


# --- the hook ---------------------------------------------------------------------------


def test_a_hook_is_the_motifs_first_half_answered_a_third_higher():
    motif = [Step(0, 0, 1), Step(2, 0, 1), Step(4, 0, 1), Step(3, 0, 1), Step(1, 0, 1)]
    hook = hook_from(motif)
    assert [s.index for s in hook] == [2, 4, 6, 6, 4, 2]  # 1 3 5 | 5 3 1, two steps up
    assert [s.beats for s in hook] == [1] * 6


def test_loud_sections_play_the_hook_higher():
    song = plan("pop_c_major_bright_lights")  # the chorus is at 0.9
    for s in song.sections:
        s.tune = None  # leave the melody to the motif and the hook
    melody = realize(song).track("melody")

    def average(name):
        notes = [n.pitch for c in melody.clips if c.name.endswith(name) for n in c.notes]
        return sum(notes) / len(notes)

    assert average("chorus") > average("verse")


def test_a_written_hook_is_played_and_checked():
    song = plan("pop_c_major_bright_lights").model_dump()
    song["parts"]["melody"]["hook"] = [
        {"degree": 1, "beats": 2},
        {"degree": 7, "beats": 2},  # up a seventh: hard to sing
    ]
    checked = verify(SongPlan.model_validate(song))
    leaps = [i for i in checked.errors if i.rule == "melody_leap"]
    assert leaps and leaps[0].where.startswith("parts.melody.hook")


def test_a_section_can_ask_for_the_motif():
    song = plan("pop_c_major_bright_lights")
    chorus = next(s for s in song.sections if s.name == "chorus")
    chorus.tune = None  # a written tune would win over both

    def chorus_pitches():
        clips = realize(song).track("melody").clips
        return [n.pitch for n in next(c for c in clips if c.name.endswith("chorus")).notes]

    hooked = chorus_pitches()
    chorus.overrides.melody = "motif"
    assert chorus_pitches() != hooked


def test_a_tune_needs_a_melody():
    data = plan("house_f_major_sunrise").model_dump()
    data["parts"]["melody"] = None
    data["sections"][0]["overrides"]["melody"] = "hook"
    with pytest.raises(ValidationError, match="picks a tune, but the song has no melody"):
        SongPlan.model_validate(data)


# --- the bass ---------------------------------------------------------------------------


def play_bass(chance: float):
    events = [ChordEvent("i", 0, 4), ChordEvent("iv", 4, 4)]  # D minor: D, then G
    notes, _ = bass_notes(
        events, "D", "minor", "root_whole", 0.0, 0.5, random.Random(1), approach_chance=chance
    )
    return notes


def test_the_bass_can_step_into_the_next_chord():
    plain, stepping = play_bass(0.0), play_bass(1.0)
    assert [n.start for n in plain] == [0, 4]
    pickup = next(n for n in stepping if 3 <= n.start < 4)
    assert pickup.start == 3.5
    g = next(n.pitch for n in stepping if n.start == 4)
    assert 1 <= abs(pickup.pitch - g) <= 2
    assert pickup.pitch % 12 in scale_pitch_classes("D", "minor")
    assert chord_tones("iv", "D", "minor").root == g % 12


# --- the feel ---------------------------------------------------------------------------


def note(pitch, start, length=1.0):
    return Note(pitch=pitch, start=start, length=length, velocity=80)


def test_a_lazy_snare_lands_late():
    feel = Feel(late={"snare": 0.03})
    kick, snare = apply_feel([note(38, 1), note(36, 0)], "drums", feel, 4, random.Random(1))
    assert kick.start == 0 and snare.start == pytest.approx(1.03)


def test_chords_roll_from_the_lowest_note_up():
    chord = [note(64, 0), note(57, 0), note(60, 0)]
    rolled = apply_feel(chord, "chords", Feel(roll=0.04), 4, random.Random(1))
    assert [(n.pitch, n.start) for n in rolled] == [(57, 0), (60, 0.04), (64, 0.08)]
    assert all(n.start + n.length == pytest.approx(1.0) for n in rolled)  # they end together


def test_the_feel_never_moves_notes_earlier_or_out_of_the_clip():
    notes = [note(60, i * 0.5, 0.5) for i in range(8)]
    felt = apply_feel(notes, "bass", Feel(late={"bass": 0.1}, jitter=0.05), 4, random.Random(3))
    assert all(f.start >= n.start for f, n in zip(felt, notes, strict=True))
    assert all(f.start + f.length <= 4 for f in felt)


def test_the_melody_stays_on_the_grid():
    notes = [note(72, 0), note(74, 1)]
    feel = Feel(late={"chords": 0.05}, jitter=0.05, roll=0.05)
    assert apply_feel(notes, "melody", feel, 4, random.Random(1)) == notes


def test_feel_names_must_be_drums_or_parts():
    with pytest.raises(ValidationError, match="'cowbell' is not a drum"):
        Feel(late={"cowbell": 0.02})
    assert load_genre("lofi").feel.late["snare"] > load_genre("house").feel.jitter


def test_motif_steps_still_read_the_plan():
    melody = plan("lofi_d_minor_rainy_window").parts.melody
    assert len(motif_steps(melody.motif)) == len(melody.motif)
