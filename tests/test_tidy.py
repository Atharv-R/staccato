"""Code fixes the plan's bookkeeping before it is checked."""

import copy
import json

from test_brain import RAINY

from staccato.brain.tidy import fit_bars_to_chords, split_repeated_sections, tidy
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
