"""Unit tests for the song plan models: each test checks one rule of the contract."""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.schema import Chord, SongPlan
from staccato.schema.instruments import DRUM_SOUNDS, GM_DRUM_KITS, GM_PROGRAMS

BASE = Path(__file__).parent.parent / "examples" / "plans" / "good"


@pytest.fixture
def plan() -> dict:
    """A valid plan as a plain dict, ready to be broken one field at a time."""
    return json.loads((BASE / "lofi_d_minor_rainy_window.json").read_text())


def _errors(data: dict) -> str:
    with pytest.raises(ValidationError) as e:
        SongPlan.model_validate(data)
    return str(e.value)


def test_valid_plan_loads_and_counts_bars(plan):
    song = SongPlan.model_validate(plan)
    assert song.total_bars == 4 + 8 + 8 + 4
    assert song.parts.active() == ["drums", "bass", "chords", "melody"]


@pytest.mark.parametrize("rn", ["i", "IV", "V7", "VImaj7", "iiø7", "bVII", "viio", "i9", "Isus4"])
def test_roman_numerals_accepted(rn):
    assert Chord(rn=rn, beats=4).rn == rn


@pytest.mark.parametrize("rn", ["VIII", "Dm", "v/v", "IVmaj", "", "ii-7"])
def test_roman_numerals_rejected(rn):
    with pytest.raises(ValidationError):
        Chord(rn=rn, beats=4)


def test_chords_may_loop_a_whole_number_of_times(plan):
    # Section 'a' is 8 bars (32 beats) with 16 beats of chords: plays twice. Valid.
    SongPlan.model_validate(plan)
    plan["sections"][1]["bars"] = 6  # 24 beats: 16 does not divide it
    assert "does not fit 6 bars" in _errors(plan)
    # ...and the message names the ways out, so a model need not do the arithmetic.
    assert "add up to 24, 12 or 6, or set bars to 4 or 8" in _errors(plan)


def test_chords_longer_than_section_rejected(plan):
    plan["sections"][0]["bars"] = 2  # 8 beats, but the chords last 16
    assert "does not fit 2 bars" in _errors(plan)


def test_unknown_field_is_an_error(plan):
    plan["tempo"] = 80  # the field is called bpm
    assert "tempo" in _errors(plan)


def test_section_names_must_be_unique(plan):
    plan["sections"].append(copy.deepcopy(plan["sections"][0]))
    assert "repeated: intro" in _errors(plan)


def test_unused_section_is_an_error(plan):
    extra = copy.deepcopy(plan["sections"][0])
    extra["name"] = "bridge"
    plan["sections"].append(extra)
    assert "never played: bridge" in _errors(plan)


def test_all_problems_reported_together(plan):
    plan["form"].append("chorus")
    plan["deviations"][0]["chord"] = 7
    message = _errors(plan)
    assert "not defined: chorus" in message
    assert "chord 7 of section 'a'" in message


def test_muting_a_missing_part_is_an_error(plan):
    del plan["parts"]["melody"]  # the intro still mutes the melody
    assert "mutes melody, which the song lacks" in _errors(plan)


def test_instrument_must_come_from_the_menu(plan):
    plan["parts"]["chords"]["instrument"] = "kazoo"
    assert "kazoo" in _errors(plan)


def test_mix_values_have_limits(plan):
    plan["parts"]["bass"]["mix"] = {"volume": 1.5}
    assert "volume" in _errors(plan)


def test_motif_cannot_be_all_rests(plan):
    plan["parts"]["melody"]["motif"] = [{"degree": None, "beats": 1}, {"degree": None, "beats": 1}]
    assert "all rests" in _errors(plan)


def test_a_song_needs_a_part(plan):
    plan["parts"] = {}
    for s in plan["sections"]:
        s.pop("mute", None)
        s.pop("overrides", None)
    assert "at least one part" in _errors(plan)


def test_instrument_menus_use_valid_midi_numbers():
    for menu in (GM_PROGRAMS, GM_DRUM_KITS, DRUM_SOUNDS):
        assert all(0 <= n <= 127 for n in menu.values())
    assert len(set(GM_PROGRAMS.values())) == len(GM_PROGRAMS)  # no duplicates
