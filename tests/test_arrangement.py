"""Arrangement: sections thin out and fill up with their energy, with fills between."""

import random
from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.genres import DrumPattern, GenreProfile, load_genre
from staccato.genres.check import check_against_genre
from staccato.realize import realize
from staccato.realize.arrangement import arrange, auto_fill, level_of
from staccato.realize.drums import BUILD_GAP, drum_notes, with_layer
from staccato.schema import Section, load_plan
from staccato.schema.instruments import DRUM_SOUNDS

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
SNARE, CRASH, OPEN_HAT, CLOSED_HAT = 38, 49, 46, 42


def plan(name):
    return load_plan(PLANS / f"{name}.json")


def section(name="a", energy=0.5, bars=8):
    return Section(name=name, bars=bars, energy=energy, chords=[{"rn": "I", "beats": 4}])


def notes(steps, bars=1, **kw):
    return drum_notes(DrumPattern(steps=steps), 0.0, bars, 0.5, random.Random(1), **kw)


# --- levels and fills ----------------------------------------------------------


def test_energy_sets_the_level():
    assert [level_of(e) for e in (0.0, 0.4, 0.41, 0.79, 0.8, 1.0)] == [
        "sparse",
        "sparse",
        "normal",
        "normal",
        "full",
        "full",
    ]


def test_auto_fills_follow_the_energy():
    pop, rng = load_genre("pop"), random.Random(1)
    assert auto_fill(section(), None, pop, rng) == "none"  # the end of the song
    assert auto_fill(section(energy=0.5), section("chorus", 0.9), pop, rng) == "build"
    assert auto_fill(section(energy=0.4), section("verse", 0.5), pop, rng) in ("toms", "snare")
    assert auto_fill(section(energy=0.5), section(energy=0.5), pop, rng) == "light"  # repeats
    lofi = load_genre("lofi")  # no builds in lo-fi: a rise gets its usual fill
    assert auto_fill(section(energy=0.5), section("b", 0.9), lofi, rng) in ("toms", "light")


def test_a_pop_song_is_arranged():
    song = plan("pop_c_major_bright_lights")  # intro .4, verse .5, chorus .9, ...
    for s in song.sections:  # leave the drums to the arrangement
        s.overrides.drum_pattern = None
    arranged = arrange(song, load_genre("pop"))
    first: dict = {}
    for name, a in zip(song.form, arranged, strict=True):
        first.setdefault(name, a)
    intro, verse, chorus = first["intro"], first["verse"], first["chorus"]
    assert (intro.level, intro.drum_pattern, intro.bass_pattern) == (
        "sparse",
        "half_time",
        "root_whole",
    )
    assert verse.level == "normal" and verse.drum_pattern == song.parts.drums.pattern
    assert chorus.level == "full" and "tambourine" in chorus.drum_layer
    assert chorus.bass_pattern == "root_eighths"
    assert verse.fill == "build" and chorus.crash  # the verse builds into the chorus
    assert arranged[-1].fill == "none"


def test_overrides_win():
    song = plan("pop_c_major_bright_lights")
    chorus = next(s for s in song.sections if s.name == "chorus")
    verse = next(s for s in song.sections if s.name == "verse")
    chorus.overrides.drum_pattern = "four_floor"
    chorus.overrides.chord_rhythm = "stabs_offbeat"
    verse.overrides.fill = "none"
    arranged = arrange(song, load_genre("pop"))
    played = arranged[song.form.index("chorus")]
    assert played.drum_pattern == "four_floor" and played.drum_layer == {}
    assert played.chord_rhythm == "stabs_offbeat"
    assert arranged[song.form.index("verse")].fill == "none"
    assert not played.crash  # no big fill before it, so no crash


def test_lofi_never_crashes_and_muted_drums_never_fill():
    song = plan("lofi_a_minor_late_study")
    assert not any(a.crash for a in arrange(song, load_genre("lofi")))
    song.sections[0].mute = ["drums"]
    assert arrange(song, load_genre("lofi"))[0].fill == "none"


def test_the_same_plan_arranges_the_same_way():
    song = plan("house_f_major_sunrise")
    assert arrange(song, load_genre("house"), 7) == arrange(song, load_genre("house"), 7)


# --- playing the drums -----------------------------------------------------------


def test_ghost_notes_are_soft():
    hit, ghost = notes({"snare": "x.......g......."})
    assert ghost.velocity < hit.velocity / 1.5


def test_a_layer_opens_the_hats():
    layered = with_layer(
        DrumPattern(steps={"closed_hat": "x.x.x.x.x.x.x.x."}),
        {"open_hat": "..x...x...x...x.", "tambourine": "....x.......x..."},
    )
    assert layered.steps["closed_hat"] == "x...x...x...x..."
    assert layered.steps["open_hat"] == "..x...x...x...x."
    assert layered.steps["tambourine"] == "....x.......x..."


def test_phrases_end_with_an_open_hat_but_not_the_last_bar():
    played = notes({"closed_hat": "x.x.x.x.x.x.x.x."}, bars=8, phrases=True)
    opens = [n.start for n in played if n.pitch == OPEN_HAT]
    assert opens == [15.5]  # bar 4, the "and" of 4; bar 8 is left for the fill


@pytest.mark.parametrize("fill", ["light", "snare", "toms"])
def test_fills_land_at_the_end(fill):
    played = notes({"kick": "X...X...X...X...", "closed_hat": "x.x.x.x.x.x.x.x."}, 2, fill=fill)
    first = 7.5 if fill == "light" else 6.0  # the last two sixteenths, or beats 3 and 4
    late = [n for n in played if n.start >= first]
    assert late and not any(n.pitch == CLOSED_HAT for n in late)  # the fill replaces the hats
    assert {n.pitch for n in late} - {DRUM_SOUNDS["kick"]}


def test_a_build_rolls_then_stops_before_the_drop():
    played = notes({"kick": "X...X...X...X..."}, bars=4, fill="build")
    rolls = [n for n in played if n.pitch == SNARE]
    assert rolls[0].start == 8  # two bars from the end
    gap = 12 + BUILD_GAP / 4
    assert not [n for n in played if n.start >= gap]
    velocities = [n.velocity for n in rolls]
    assert velocities[-1] > velocities[0] + 30  # it gets louder


def test_a_crash_on_the_first_beat():
    played = notes({"kick": "X..............."}, crash=True)
    assert [n.start for n in played if n.pitch == CRASH] == [0]


def test_a_realized_song_has_fills_and_crashes():
    session = realize(plan("pop_c_major_bright_lights"))
    drums = session.track("drums")
    chorus = next(c for c in drums.clips if c.name.endswith("chorus"))
    assert any(n.pitch == CRASH and n.start < 0.1 for n in chorus.notes)  # the feel: a hair late


# --- checks ------------------------------------------------------------------------


def test_a_genre_arrangement_must_use_its_own_menu():
    data = load_genre("pop").model_dump()
    data["arrangement"]["sparse"]["drums"] = "no_such_beat"
    with pytest.raises(ValidationError, match="no drum pattern 'no_such_beat'"):
        GenreProfile.model_validate(data)


def test_section_overrides_are_checked():
    song = plan("house_f_major_sunrise")
    song.sections[0].overrides.bass_pattern = "walking"  # not a house bass pattern
    assert any("not a house bass pattern" in i.message for i in check_against_genre(song))
    data = plan("lofi_d_minor_rainy_window").model_dump()
    data["parts"]["drums"] = None
    data["sections"][0]["overrides"]["fill"] = "toms"
    with pytest.raises(ValidationError, match="asks for a drum fill, but the song has no drums"):
        type(song).model_validate(data)
