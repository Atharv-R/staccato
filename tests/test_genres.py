import pytest
from pydantic import ValidationError

from staccato.genres import DrumPattern, available_genres, load_genre


def test_three_genres_available():
    assert available_genres() == ["house", "lofi", "pop"]


@pytest.mark.parametrize("name", ["lofi", "pop", "house"])
def test_profile_loads_and_is_consistent(name):
    profile = load_genre(name)
    assert profile.name == name
    low, high = profile.bpm_range
    assert low < high
    assert profile.drum_patterns, "every genre needs at least one drum pattern"
    for pattern in profile.drum_patterns.values():
        assert pattern.bars >= 1


def test_lofi_swings_and_house_is_straight():
    assert load_genre("lofi").swing_for("boom_bap") > 0
    assert load_genre("house").swing_for("four_floor") == 0
    assert load_genre("lofi").swing_for("lazy") == 0.1  # pattern overrides the genre


def test_unknown_genre_lists_the_options():
    with pytest.raises(ValueError, match="available: house, lofi, pop"):
        load_genre("polka")


@pytest.mark.parametrize(
    "steps, problem",
    [
        ({"kick": "x...x...x...x.."}, "16 steps per bar"),
        ({"kick": "x...o...x...x..."}, "only x, X, g and ."),
        ({"cowbell": "x...x...x...x..."}, "unknown drum 'cowbell'"),
        ({"kick": "x" * 16, "snare": "x" * 32}, "same number of steps"),
    ],
)
def test_bad_drum_grids_rejected(steps, problem):
    with pytest.raises(ValidationError, match=problem):
        DrumPattern(steps=steps)
