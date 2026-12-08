"""Code fixes the plan's bookkeeping before it is checked."""

import copy
import json

from test_brain import RAINY

from staccato.brain.tidy import (
    fit_bars_to_chords,
    fit_form_to_length,
    split_repeated_sections,
    tidy,
)
from staccato.schema import SongPlan


def section(name, bars=8, chords=(("i", 4), ("VI", 4))):
    return {"name": name, "bars": bars, "chords": [{"rn": r, "beats": b} for r, b in chords]}


def test_identical_copies_are_merged():
    data = {"sections": [section("verse"), section("verse")], "form": ["verse", "verse"]}
    fixes = split_repeated_sections(data)
    assert data["sections"] == [section("verse")] and data["form"] == ["verse", "verse"]
    assert fixes == ["merged 2 identical definitions of section 'verse'"]


def test_different_copies_get_their_own_names_in_order():
    data = {
        "sections": [section("verse"), section("chorus"), section("verse", bars=16)],
        "form": ["verse", "chorus", "verse", "chorus", "verse"],
    }
    fixes = split_repeated_sections(data)
    assert [s["name"] for s in data["sections"]] == ["verse", "chorus", "verse_2"]
    assert data["sections"][2]["bars"] == 16
    # The second time verse plays it is the second definition; after that, the last one.
    assert data["form"] == ["verse", "chorus", "verse_2", "chorus", "verse_2"]
    assert fixes == ["section 'verse' was defined 2 times: named them verse, verse_2"]


def test_new_names_never_clash():
    data = {
        "sections": [section("a"), section("a_2"), section("a", bars=16)],
        "form": ["a", "a_2", "a"],
    }
    split_repeated_sections(data)
    assert [s["name"] for s in data["sections"]] == ["a", "a_2", "a_3"]


def test_bars_move_to_the_nearest_fit():
    # 12 beats of chords in 8 bars (32 beats): 6 bars (2 loops) and 9 bars (3 loops) fit.
    # Both are 2 bars away from 8 or less; 9 is 1 away.
    data = {"sections": [section("outro", 8, (("IV", 4), ("V", 4), ("I", 4)))]}
    assert fit_bars_to_chords(data) == [
        "section 'outro': its chords last 12 beats, which do not fit 8 bars; set it to 9 bars"
    ]
    assert data["sections"][0]["bars"] == 9


def test_chords_longer_than_the_section_lengthen_it():
    data = {"sections": [section("intro", 2, (("i", 8), ("VI", 8)))]}
    fit_bars_to_chords(data)
    assert data["sections"][0]["bars"] == 4


def test_sections_that_fit_are_left_alone():
    data = {"sections": [section("a", 8), section("b", 3, (("i", 4), ("v", 8)))]}
    before = copy.deepcopy(data)
    assert fit_bars_to_chords(data) == [] and data == before


def test_malformed_replies_are_left_for_the_schema():
    for data in (
        {},
        {"sections": "verse", "form": []},
        {"sections": [{"bars": 8}], "form": ["x"]},
        {"sections": [{"name": "a", "bars": "eight", "chords": []}], "form": ["a"]},
        {"sections": [{"name": "a", "bars": 8, "chords": [{"rn": "i"}]}], "form": ["a"]},
    ):
        before = copy.deepcopy(data)
        assert tidy(data) == [] and data == before


def test_a_tidied_example_plan_still_validates():
    data = json.loads(json.dumps(RAINY))
    data["sections"].append(copy.deepcopy(data["sections"][1]))  # define 'a' twice
    data["sections"][0]["bars"] += 1  # and break the intro's bars
    assert len(tidy(data)) == 2
    SongPlan.model_validate(data)


def song(form, length, **bars):
    return {
        "request": {"text": "x", "length_bars": length},
        "sections": [section(name, n) for name, n in bars.items()],
        "form": form,
    }


POP = {"intro": 4, "verse": 8, "chorus": 8, "bridge": 8, "outro": 4}


def test_a_long_song_drops_repeats_from_the_middle():
    form = ["intro", "verse", "chorus", "verse", "chorus", "bridge", "chorus", "outro"]
    data = song(form, 32, **POP)
    [fix] = fit_form_to_length(data)
    # 56 bars -> 32: the later repeats go first; intro and outro stay; bridge survives.
    assert data["form"] == ["intro", "verse", "chorus", "bridge", "outro"]
    assert fix.endswith("(32 bars)")


def test_a_short_song_repeats_its_chorus_before_the_ending():
    data = song(["intro", "verse", "chorus", "chorus", "outro"], 40, **POP)
    fit_form_to_length(data)  # 32 bars -> 40: one more of what it plays most
    assert data["form"] == ["intro", "verse", "chorus", "chorus", "chorus", "outro"]


def test_a_section_that_no_longer_plays_is_removed_with_its_deviation():
    data = song(["intro", "a", "b", "outro"], 16, intro=4, a=8, b=16, outro=4)
    data["deviations"] = [{"rule": "in_key", "section": "b", "what": "x", "why": "y"}]
    fit_form_to_length(data)
    assert data["form"] == ["intro", "a", "outro"]
    assert [s["name"] for s in data["sections"]] == ["intro", "a", "outro"]
    assert data["deviations"] == []


def test_lengths_within_tolerance_and_unasked_lengths_are_left_alone():
    form = ["intro", "verse", "chorus", "outro"]
    assert fit_form_to_length(song(list(form), 26, **POP)) == []  # 24 bars is within 4
    data = song(list(form), 26, **POP)
    data["request"].pop("length_bars")
    assert fit_form_to_length(data) == []


def test_a_swap_reaches_a_length_no_single_drop_or_repeat_can():
    # Sections of 16 bars: 72 -> 48 needs a 16-bar section swapped for the 8-bar one.
    data = song(["intro", "a", "b", "a", "b"], 48, intro=8, a=16, b=16, c=8)
    data["form"].insert(1, "c")  # c plays once, early: 80 bars in all
    fit_form_to_length(data)
    total = sum({"intro": 8, "a": 16, "b": 16, "c": 8}[n] for n in data["form"])
    assert abs(total - 48) <= 5 and data["form"][0] == "intro" and data["form"][-1] == "b"
