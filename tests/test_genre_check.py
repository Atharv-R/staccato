"""Unit tests for checking a plan against its genre profile."""

import json
from pathlib import Path

import pytest

from staccato.genres.check import check_against_genre
from staccato.schema import SongPlan

GOOD = Path(__file__).parent.parent / "examples" / "plans" / "good"


@pytest.fixture
def plan() -> dict:
    return json.loads((GOOD / "lofi_d_minor_rainy_window.json").read_text())


def _issues(data: dict) -> list[str]:
    return [f"{i.level}: {i}" for i in check_against_genre(SongPlan.model_validate(data))]


def test_fitting_plan_has_no_issues(plan):
    assert _issues(plan) == []


def test_drum_pattern_from_another_genre_is_an_error(plan):
    plan["parts"]["drums"]["pattern"] = "four_floor"
    (issue,) = _issues(plan)
    assert issue.startswith("error: parts.drums.pattern")
    assert "choose from: boom_bap, boom_bap_straight, lazy" in issue


def test_section_override_is_checked_too(plan):
    plan["sections"][0]["overrides"]["drum_pattern"] = "half_time"
    (issue,) = _issues(plan)
    assert "sections.intro.overrides.drum_pattern" in issue


def test_bass_and_chord_rhythm_are_checked(plan):
    plan["parts"]["bass"]["pattern"] = "octave_pump"
    plan["parts"]["chords"]["rhythm"] = "stabs_offbeat"
    issues = _issues(plan)
    assert any("parts.bass.pattern" in i for i in issues)
    assert any("parts.chords.rhythm" in i for i in issues)


def test_unusual_tempo_is_a_warning(plan):
    plan["bpm"] = 140
    plan["request"]["bpm"] = None
    (issue,) = _issues(plan)
    assert issue.startswith("warning: bpm")
    assert "65-95" in issue


def test_requested_tempo_is_never_a_warning(plan):
    plan["bpm"] = 140
    plan["request"]["bpm"] = 140  # the person asked for it: the request wins
    assert _issues(plan) == []
