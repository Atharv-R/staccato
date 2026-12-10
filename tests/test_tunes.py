"""Tunes: a section's melody written note by note, parsed, fixed, played and checked."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.brain.prompt import example_for, system_prompt
from staccato.brain.tidy import fit_tunes
from staccato.genres import load_genre
from staccato.realize import realize
from staccato.realize.arrangement import arrange
from staccato.schema import SongPlan, load_plan
from staccato.schema.tune import TuneError, TuneNote, format_note, parse_note, parse_tune
from staccato.theory import midi_name
from staccato.verify import verify

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"


def plan(name: str) -> SongPlan:
    return load_plan(PLANS / f"{name}.json")


# --- the notation ---------------------------------------------------------------------


def test_notes_read_degree_octave_accidental_and_beats():
    assert parse_note("5:1") == TuneNote(5, 0, 0, 1.0)
    assert parse_note("1':2") == TuneNote(1, 0, 1, 2.0)
    assert parse_note("5,:0.5") == TuneNote(5, 0, -1, 0.5)
    assert parse_note("b7:0.25") == TuneNote(7, -1, 0, 0.25)
    assert parse_note("#4'':1") == TuneNote(4, 1, 2, 1.0)
    assert parse_note("r:1.5") == TuneNote(None, 0, 0, 1.5)
    assert parse_note("3’:1") == TuneNote(3, 0, 1, 1.0)  # a curly quote is fine


@pytest.mark.parametrize(
    "text, problem",
    [
        ("8:1 r:3", "'8:1' is not a note"),
        ("5 3 1", "'5' is not a note"),
        ("5:0.3 r:3.7", "quarter beats"),
        ("5:1 5:1", "bar 1 adds up to 2 beats, not 4"),
        ("5:4 | | 1:4", "bar 2 is empty"),
        ("1''':4", "at most 2 octave marks"),
        ("", "empty"),
    ],
)
def test_bad_tunes_say_what_is_wrong(text, problem):
    with pytest.raises(TuneError, match=problem):
        parse_tune(text)


def test_a_trailing_bar_line_is_fine_and_notes_format_back():
    bars = parse_tune("r:0.5 4:0.5 6:1.5 4:0.5 1':1 | b7,:4 |")
    assert len(bars) == 2
    assert " ".join(format_note(n) for n in bars[0]) == "r:0.5 4:0.5 6:1.5 4:0.5 1':1"
    assert format_note(bars[1][0]) == "b7,:4"


def test_a_tune_must_fit_its_section():
    data = plan("pop_c_major_bright_lights").model_dump()
    verse = next(s for s in data["sections"] if s["name"] == "verse")  # 8 bars
    verse["tune"] = "1:4 | 2:4 | 3:4"
    with pytest.raises(ValidationError, match="its tune is 3 bars, which does not fit 8 bars"):
        SongPlan.model_validate(data)
    verse["tune"] = "1:4 | 9:4"
    with pytest.raises(ValidationError, match="section 'verse': tune: '9:4' is not a note"):
        SongPlan.model_validate(data)


def test_a_tune_needs_a_melody_part():
    data = plan("house_a_minor_after_hours").model_dump()  # no melody
    data["sections"][1]["tune"] = "1:4"
    with pytest.raises(ValidationError, match="has a tune, but the song has no melody"):
        SongPlan.model_validate(data)


# --- code fixes the arithmetic ----------------------------------------------------------


def test_short_bars_get_a_rest_and_long_ones_are_trimmed():
    data = {"sections": [{"name": "verse", "bars": 8, "tune": "5:1 3:1 | 1:3 2:2 | 5:4 | 1:4"}]}
    fixes = fit_tunes(data)
    assert data["sections"][0]["tune"] == "5:1 3:1 r:2 | 1:3 2:1 | 5:4 | 1:4"
    assert fixes == [
        "section 'verse': tune bar 1 added up to 2 beats; padded it with a rest",
        "section 'verse': tune bar 2 added up to 5 beats; trimmed its end",
    ]


def test_a_tune_too_long_for_its_section_is_cut():
    data = {"sections": [{"name": "verse", "bars": 8, "tune": " | ".join(["1:4"] * 6)}]}
    [fix] = fit_tunes(data)
    assert data["sections"][0]["tune"] == "1:4 | 1:4 | 1:4 | 1:4"
    assert "was 6 bars, which does not fit 8 bars; kept the first 4" in fix


def test_tunes_that_are_not_arithmetic_mistakes_are_left_for_the_schema():
    data = {"sections": [{"name": "verse", "bars": 8, "tune": "9:4"}]}
    assert fit_tunes(data) == [] and data["sections"][0]["tune"] == "9:4"


# --- playing and checking ---------------------------------------------------------------


def test_a_tune_plays_as_written_and_repeats():
    song = plan("pop_c_major_bright_lights")  # verse: 8 bars, a 4-bar tune
    verse = next(c for c in realize(song).track("melody").clips if c.name.endswith("verse"))
    first = [(midi_name(n.pitch), n.start) for n in verse.notes[:4]]
    assert first == [("E4", 0), ("E4", 1), ("D4", 1.5), ("C4", 2)]  # 3:1 3:0.5 2:0.5 1:1
    assert [n.start for n in verse.notes].count(16) == 1  # played again from bar 5


def test_sections_with_tunes_are_arranged_as_tunes():
    song = plan("pop_c_major_bright_lights")
    melodies = {a.section: a.melody for a in arrange(song, load_genre("pop"))}
    assert melodies["verse"] == melodies["chorus"] == "tune"


def test_leaps_in_a_tune_are_caught_with_the_bar():
    data = plan("pop_c_major_bright_lights").model_dump()
    verse = next(s for s in data["sections"] if s["name"] == "verse")
    verse["tune"] = "1:4 | 7:4 | 5:4 | 1:4"  # C4 up to B4: a seventh
    leaps = [i for i in verify(SongPlan.model_validate(data)).errors if i.rule == "melody_leap"]
    assert leaps and leaps[0].where == "sections.verse.tune, bar 2"
    assert "11 semitones from C4 to B4" in leaps[0].message


def test_the_leap_back_to_the_start_counts_when_a_tune_repeats():
    data = plan("pop_c_major_bright_lights").model_dump()
    verse = next(s for s in data["sections"] if s["name"] == "verse")
    verse["tune"] = "1:4 | 3:4 | 5:4 | 7:4"  # B4 back down to C4 as it repeats
    leaps = [i for i in verify(SongPlan.model_validate(data)).errors if i.rule == "melody_leap"]
    assert leaps and "(as the tune repeats)" in leaps[0].message


def test_the_examples_with_tunes_pass_every_rule():
    for name in ("lofi_a_minor_late_study", "pop_c_major_bright_lights", "house_f_major_sunrise"):
        assert verify(plan(name)).passed, name


def test_the_model_is_shown_tunes():
    assert all(
        any(s.tune for s in load_plan(example_for(g)).sections) for g in ("lofi", "pop", "house")
    )
    assert "### Tunes" in system_prompt("pop")
