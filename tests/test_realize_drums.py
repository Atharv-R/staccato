import random
from pathlib import Path

import pretty_midi
import pytest

from staccato.config import Settings
from staccato.genres import DrumPattern
from staccato.play import play
from staccato.realize import realize
from staccato.realize.drums import drum_notes, swing_offset
from staccato.schema import load_plan
from staccato.session.midi_file import to_pretty_midi

EXAMPLES = Path(__file__).parent.parent / "examples" / "plans"
PLANS = EXAMPLES / "good"
KICK, SNARE, HAT = 36, 38, 42


def _hits(pattern: dict, swing=0.0, bars=1, energy=0.5):
    notes = drum_notes(DrumPattern(steps=pattern), swing, bars, energy, random.Random(1))
    return notes


# --- the grid -----------------------------------------------------------------


def test_four_on_the_floor_lands_on_every_beat():
    notes = _hits({"kick": "x...x...x...x..."})
    assert [n.start for n in notes] == [0, 1, 2, 3]
    assert {n.pitch for n in notes} == {KICK}


def test_steps_are_sixteenth_notes():
    notes = _hits({"kick": "x.........x....."})  # step 10 = the "and" of beat 3
    assert [n.start for n in notes] == [0, 2.5]


def test_short_pattern_loops_over_the_section():
    notes = _hits({"snare": "....x.......x..."}, bars=4)
    assert [n.start for n in notes] == [1, 3, 5, 7, 9, 11, 13, 15]


def test_two_bar_pattern_alternates():
    notes = _hits({"kick": "x" + "." * 15 + "....x..........."}, bars=4)
    assert [n.start for n in notes] == [0, 5, 8, 13]


def test_swing_pushes_offbeats_late():
    assert swing_offset(0, 0.1) == 0  # on the beat: never moves
    assert swing_offset(2, 0.1) == 0.1  # the "and": full swing
    assert swing_offset(1, 0.1) == 0.05  # sixteenths in between: half
    notes = _hits({"closed_hat": "x.x.x.x.x.x.x.x."}, swing=0.08)
    assert [n.start for n in notes] == [0, 0.58, 1, 1.58, 2, 2.58, 3, 3.58]


def test_accents_and_energy_change_velocity():
    loud = _hits({"snare": "X...x..........."}, energy=0.5)
    assert loud[0].velocity > loud[1].velocity  # X is accented
    quiet = _hits({"snare": "x..............."}, energy=0.0)[0].velocity
    full = _hits({"snare": "x..............."}, energy=1.0)[0].velocity
    assert full > quiet


# --- arranging a whole plan ---------------------------------------------------


@pytest.fixture
def rainy():
    return load_plan(f"{PLANS}/lofi_d_minor_rainy_window.json")


def test_one_clip_per_section_occurrence(rainy):
    drums = realize(rainy).track("drums")
    assert [(c.name, c.start) for c in drums.clips] == [
        ("01_intro", 0),
        ("02_a", 16),
        ("03_a", 48),
        ("04_outro", 80),
    ]


def test_section_override_changes_the_pattern(rainy):
    intro, a = realize(rainy).track("drums").clips[:2]
    rim = 37
    assert any(n.pitch == rim for n in intro.notes)  # 'lazy' uses a rim click
    assert not any(n.pitch == rim for n in a.notes)  # 'boom_bap' does not


def test_muted_section_has_no_clip():
    plan = load_plan(f"{PLANS}/house_a_minor_after_hours.json")  # breakdown mutes drums
    names = [c.name for c in realize(plan).track("drums").clips]
    assert "03_breakdown" not in names
    assert len(names) == 4


def test_session_length_and_markers(rainy):
    session = realize(rainy)
    assert session.length == rainy.total_bars * 4
    assert [m.name for m in session.markers] == rainy.form


def test_same_seed_same_notes(rainy):
    assert realize(rainy, seed=3) == realize(rainy, seed=3)
    assert realize(rainy, seed=3) != realize(rainy, seed=4)  # velocities are humanized


def test_midi_file_has_drum_track_and_mix(rainy):
    pm = to_pretty_midi(realize(rainy))
    drums = next(i for i in pm.instruments if i.is_drum)
    assert drums.is_drum and drums.program == 8  # the 'room' kit
    assert {cc.number for cc in drums.control_changes} == {7, 10, 91}
    assert pm.get_tempo_changes()[1][0] == pytest.approx(80)


def test_play_writes_midi_audio_and_session(tmp_path):
    settings = Settings(out_dir=tmp_path, runs_log=tmp_path / "runs.jsonl")
    midi = play(f"{PLANS}/pop_e_major_hopecore.json", settings)
    assert midi.exists()
    assert midi.with_suffix(".wav").exists()
    assert midi.with_suffix(".session.json").exists()
    assert any(i.is_drum for i in pretty_midi.PrettyMIDI(str(midi)).instruments)


def test_play_refuses_a_plan_that_does_not_fit_its_genre(tmp_path):
    settings = Settings(out_dir=tmp_path, runs_log=tmp_path / "runs.jsonl")
    with pytest.raises(ValueError, match="does not fit its genre"):
        play(EXAMPLES / "broken" / "wrong_genre_patterns.json", settings)
    assert "four_floor" in (tmp_path / "runs.jsonl").read_text()  # the failure is logged


@pytest.mark.parametrize(
    "how, expected",
    [
        ("garageband", ["open", "-a", "GarageBand", "song.mid"]),
        ("audio", ["open", "-a", "QuickTime Player", "song.wav"]),
    ],
)
def test_open_result_command(monkeypatch, how, expected):
    import subprocess
    import sys

    from staccato import play as play_module

    calls = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        play_module.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    play_module.open_result(Path("song.mid"), how)
    assert calls == [expected]
