import json
from pathlib import Path

import pytest
import yaml

from staccato.realize import realize
from staccato.schema import SongPlan, load_plan
from staccato.schema.patch import apply_patch
from staccato.verify import RULES, verify
from staccato.verify.notes import biggest_jump, chord_runs, melody_harmony, voice_leading
from staccato.verify.style import in_key_alternative, leap_too_far

EXAMPLES = Path(__file__).parent.parent / "examples" / "plans"
GOOD = sorted((EXAMPLES / "good").glob("*.json"))
EXPECTED = yaml.safe_load((EXAMPLES / "broken" / "expected.yaml").read_text())
CAUGHT_BY_VERIFIER = [n for n, e in EXPECTED.items() if e["caught_by"] == "verifier"]


def _plan(name: str, change=None) -> SongPlan:
    """A good example plan as JSON, changed by `change(data)`, then validated."""
    data = json.loads((EXAMPLES / "good" / name).read_text())
    if change:
        change(data)
    return SongPlan.model_validate(data)


RAINY = "lofi_d_minor_rainy_window.json"


# --- the examples ---------------------------------------------------------------------


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_good_plans_pass_with_no_warnings(path):
    report = verify(load_plan(path))
    assert not report.errors and not report.warnings, "\n".join(report.lines())


@pytest.mark.parametrize("name", CAUGHT_BY_VERIFIER)
def test_broken_plan_is_caught_by_its_rule(name):
    rule, tier = EXPECTED[name]["rule"], EXPECTED[name]["tier"]
    if rule not in RULES:
        pytest.skip(f"the {rule} rule is not built yet")
    report = verify(load_plan(EXAMPLES / "broken" / name))
    assert report.rules_broken() == {rule}  # caught by that rule, and only that rule
    assert {i.tier for i in report.errors} == {tier}


@pytest.mark.parametrize("name", CAUGHT_BY_VERIFIER)
def test_applying_the_suggested_fixes_makes_the_plan_pass(name):
    if EXPECTED[name]["rule"] not in RULES:
        pytest.skip("rule not built yet")
    plan = load_plan(EXAMPLES / "broken" / name)
    for issue in verify(plan).errors:
        assert issue.fix is not None, issue
        plan = apply_patch(plan, issue.fix.patch)
    assert verify(plan).passed


# --- request_honoured (hard) -----------------------------------------------------------


def test_tempo_must_match_the_request():
    plan = _plan(RAINY, lambda d: d.update(bpm=90))
    [issue] = verify(plan).errors
    assert (issue.rule, issue.tier, issue.where) == ("request_honoured", "hard", "bpm")
    assert "80 BPM" in issue.message


def test_key_spelled_differently_is_the_same_key():
    def respell(d):
        d["request"]["key"] = "Eb"
        d["key"] = "D#"

    assert verify(_plan("lofi_eb_major_sunday_coffee.json", respell)).passed


def test_wrong_key_and_mode_are_errors():
    def change(d):
        d["request"].update(key="E", mode="major")

    where = {i.where for i in verify(_plan(RAINY, change)).errors}
    assert where == {"key", "mode"}


def test_genre_must_match_the_request():
    def change(d):
        d["request"]["genre"] = "pop"

    assert {i.where for i in verify(_plan(RAINY, change)).errors} == {"genre"}


def test_length_is_honoured_within_ten_percent():
    def asks_for(bars):
        return lambda d: d["request"].update(length_bars=bars)

    assert verify(_plan(RAINY, asks_for(26))).passed  # 24 bars: close enough
    [issue] = verify(_plan(RAINY, asks_for(64))).errors
    assert issue.where == "form" and "40 shorter" in issue.message


def test_hard_rules_cannot_be_waived_or_declared():
    def change(d):
        d["bpm"] = 90
        d["deviations"].append(
            {"rule": "in_key", "section": "a", "chord": 1, "what": "x", "why": "y"}
        )

    assert "request_honoured" in verify(_plan(RAINY, change)).rules_broken()


# --- genre_fit (hard) ------------------------------------------------------------------


def test_genre_check_is_the_genre_fit_rule():
    report = verify(load_plan(EXAMPLES / "broken" / "wrong_genre_patterns.json"))
    assert report.rules_broken() == {"genre_fit"}
    assert any("122 BPM" in w.message for w in report.warnings)  # unusual tempo: a warning


# --- in_key (style) ---------------------------------------------------------------------


def _undeclared(d):
    d["deviations"] = []


def test_out_of_key_chord_is_an_error_unless_declared():
    [issue] = verify(_plan(RAINY, _undeclared)).errors
    assert (issue.rule, issue.section, issue.chord) == ("in_key", "a", 4)
    assert issue.message == "V7 (A-C#-E-G) uses C#, which is not in D natural minor"


def test_declared_deviation_is_accepted_with_its_reason():
    [issue] = verify(_plan(RAINY)).accepted
    assert issue.rule == "in_key" and "leading tone" in issue.reason


def test_request_can_waive_a_style_rule():
    def waive(d):
        d["deviations"] = []
        d["request"]["waived_rules"] = ["in_key"]

    report = verify(_plan(RAINY, waive))
    assert report.passed and report.accepted[0].reason == "the request asks to break this rule"


def test_deviation_for_a_whole_section_covers_every_chord_in_it():
    def whole_section(d):
        del d["deviations"][0]["chord"]

    assert verify(_plan(RAINY, whole_section)).passed


def test_deviation_that_covers_nothing_is_a_warning():
    def misplaced(d):
        d["deviations"][0]["chord"] = 1  # i7 is in key

    report = verify(_plan(RAINY, misplaced))
    assert [i.rule for i in report.errors] == ["in_key"]  # chord 4 is now undeclared
    assert "nothing there breaks it" in report.warnings[0].message


@pytest.mark.parametrize(
    "rn, key, mode, expected",
    [
        ("II", "A", "minor", "iio"),  # the key's own chord on degree 2 is diminished
        ("V7", "D", "minor", "v7"),
        ("V", "E", "minor", "v"),
        ("IV7", "E", "major", "IVmaj7"),  # keeps a seventh, the key's own
        ("bVII", "C", "major", "viio"),
        ("iv", "C", "major", "IV"),
    ],
)
def test_in_key_alternative(rn, key, mode, expected):
    assert in_key_alternative(rn, key, mode) == expected


# --- the report -------------------------------------------------------------------------


def test_report_lines_show_errors_with_their_fix_first():
    lines = verify(_plan(RAINY, lambda d: d.update(bpm=90, deviations=[]))).lines()
    assert lines[0].startswith("✗ request_honoured (hard) at bpm")
    assert lines[1] == "    fix: set the tempo to 80 BPM"
    assert lines[2].startswith("✗ in_key (style)")


# --- cadence (style) -------------------------------------------------------------------


def _ending(section: str, last: str):
    """Change the final chord of a section (the plan's last section)."""

    def change(d):
        next(s for s in d["sections"] if s["name"] == section)["chords"][-1]["rn"] = last

    return change


POP = "pop_c_major_bright_lights.json"  # outro IV V I
HOUSE = "house_a_minor_after_hours.json"  # starts on i7, ends on iv7
LOFI = RAINY  # starts on i7, outro ends on i7


def test_pop_must_resolve_to_the_tonic():
    [issue] = verify(_plan(POP, _ending("outro", "V"))).errors
    assert (issue.rule, issue.section, issue.chord) == ("cadence", "outro", 3)
    assert "resolve home" in issue.message
    assert issue.fix.patch[0].value == "I"


def test_any_tonic_ending_counts():
    assert verify(_plan(POP, _ending("outro", "Imaj7"))).passed


def test_house_may_end_on_a_chord_that_leads_back():
    assert verify(_plan(HOUSE)).passed  # iv7 -> i7: up a fourth to the start


def test_house_ending_that_does_not_lead_back():
    # III (C) to the opening i7 (A) is a third: neither home nor a turnaround.
    [issue] = verify(_plan(HOUSE, _ending("outro", "III"))).errors
    assert issue.rule == "cadence" and "leads back to its first chord, i7" in issue.message


@pytest.mark.parametrize(
    "last, ok",
    [("V7", True), ("VII", True), ("iv7", True), ("VImaj7", False), ("IIImaj7", False)],
)
def test_lofi_accepts_a_loop_or_a_resolution(last, ok):
    broken = verify(_plan(LOFI, _ending("outro", last))).rules_broken()
    assert ("cadence" not in broken) == ok  # V7 also breaks in_key here: that is separate


def test_cadence_fix_keeps_a_seventh_that_fits():
    [issue] = verify(_plan(LOFI, _ending("outro", "VImaj7"))).errors
    assert issue.fix.patch[0].value == "i7"  # imaj7 would leave the key


def test_declared_open_ending_is_accepted():
    def open_ending(d):
        _ending("outro", "V")(d)
        d["deviations"] = [
            {"rule": "cadence", "section": "outro", "chord": 3,
             "what": "ends on V", "why": "leaves it hanging, like a question"}
        ]  # fmt: skip

    report = verify(_plan(POP, open_ending))
    assert report.passed and report.accepted[0].rule == "cadence"


# --- voice_leading (style, reads the notes) ----------------------------------------------


def _shift(session, clip, start, end, by):
    """Edit a realized session, as a DAW edit would: move some chord notes."""
    for note in session.track("chords").clips[clip].notes:
        if start <= note.start < end:
            note.pitch += by
    return session


def test_biggest_jump_matches_each_note_to_the_nearest():
    assert biggest_jump((60, 64, 67), (60, 65, 69)) == 2  # C to F: small moves
    assert biggest_jump((60, 64, 67), (72, 76, 79)) == 12  # the same C, an octave up


def test_realized_plans_lead_smoothly():
    for path in GOOD:
        plan = load_plan(path)
        assert not voice_leading(plan, realize(plan)), path.name


def test_a_voicing_moved_an_octave_is_caught():
    plan = _plan(RAINY)
    session = _shift(realize(plan), clip=1, start=4, end=8, by=12)  # VImaj7 in 02_a
    report = verify(plan, session)
    assert report.rules_broken() == {"voice_leading"}
    first = report.errors[0]
    assert (first.section, first.chord, first.part) == ("a", 2, "chords")
    assert "leaps" in first.message and "bar 6" in first.where  # after a 4-bar intro


def test_each_chord_of_the_plan_is_reported_once():
    plan = _plan(RAINY)
    session = realize(plan)
    for clip in (1, 2):  # both times section 'a' plays
        _shift(session, clip, 4, 8, 12)
    chords = [(i.section, i.chord) for i in verify(plan, session).errors]
    assert chords == [("a", 2), ("a", 3)]  # into the moved chord, and out of it


def test_voice_leading_can_be_declared():
    def declared(d):
        d["deviations"].append(
            {"rule": "voice_leading", "section": "a", "part": "chords",
             "what": "jumps up an octave", "why": "a lift into the second half"}
        )  # fmt: skip

    plan = _plan(RAINY, declared)
    session = _shift(realize(plan), clip=1, start=4, end=8, by=12)
    assert verify(plan, session).passed


def test_runs_break_where_the_chords_stop():
    def mute_breakdown(d):
        next(s for s in d["sections"] if s["name"] == "breakdown")["mute"].append("chords")

    plan = _plan("house_a_minor_after_hours.json", mute_breakdown)
    session = realize(plan)
    assert [len(run) for run in chord_runs(plan, session)] == [8, 12]  # groove | groove, outro
    # After a gap, the chords can come back anywhere: no leap is reported.
    for clip in (1, 2):  # the second groove and the outro
        _shift(session, clip, 0, 64, 12)
    assert verify(plan, session).passed


def test_note_rules_are_skipped_when_the_plan_cannot_be_played():
    report = verify(load_plan(EXAMPLES / "broken" / "wrong_genre_patterns.json"))
    assert report.rules_broken() == {"genre_fit"}  # and no crash trying to realize it


# --- melody_leap (style, reads the motif) --------------------------------------------------


def _motif(*notes):
    """Replace the Bright Lights motif: each note is (degree, octave)."""

    def change(d):
        d["parts"]["melody"]["motif"] = [
            {"degree": deg, "octave": octv, "beats": 1} for deg, octv in notes
        ]

    return change


@pytest.mark.parametrize(
    "semitones, too_far",
    [(5, False), (7, False), (9, False), (10, True), (11, True), (12, False), (14, True)],
)
def test_which_leaps_are_too_far(semitones, too_far):
    assert leap_too_far(semitones) == too_far  # sevenths and beyond an octave


def test_octave_leap_is_fine():
    assert verify(_plan(POP, _motif((1, 0), (1, 1), (5, 0)))).passed  # C4 C5 G4


def test_seventh_is_caught_with_an_octave_fix():
    [issue] = verify(_plan(POP, _motif((1, 0), (7, 0), (5, 0)))).errors  # C4 up to B4
    assert issue.rule == "melody_leap" and "11 semitones from C4 to B4" in issue.message
    assert issue.fix.patch[0].path == "/parts/melody/motif/1/octave"
    assert issue.fix.patch[0].value == -1  # B3: a half step below C4


def test_leap_back_to_the_start_counts():
    # C4 E4 G4 B4, then the motif repeats: B4 down to C4 is a seventh.
    [issue] = verify(_plan(POP, _motif((1, 0), (3, 0), (5, 0), (7, 0)))).errors
    assert "from B4 to C4 (as the motif repeats)" in issue.message
    assert issue.fix.patch[0].path == "/parts/melody/motif/3/octave"  # move the B down
    assert issue.fix.patch[0].value == -1


def test_melody_leap_declared_in_any_section_is_accepted():
    def declared(d):
        _motif((1, 0), (7, 0), (5, 0))(d)
        d["deviations"] = [
            {"rule": "melody_leap", "section": "chorus", "part": "melody",
             "what": "leaps a seventh", "why": "a yearning reach"}
        ]  # fmt: skip

    assert verify(_plan(POP, declared)).passed


# --- melody_harmony (style, reads the notes) -------------------------------------------------


def _first_strong(session, clip=0):
    from staccato.realize.harmony import is_strong

    return next(n for n in session.track("melody").clips[clip].notes if is_strong(n))


def test_realized_melodies_never_clash():
    for path in GOOD:
        plan = load_plan(path)
        assert not melody_harmony(plan, realize(plan)), path.name


def test_an_edited_clashing_note_is_caught():
    plan = _plan(POP)  # verse starts on vi (A-C-E) under the melody's E4
    session = realize(plan)
    note = _first_strong(session)
    note.pitch = 65  # F4: a half step above E
    [issue] = verify(plan, session).errors
    assert (issue.rule, issue.section, issue.chord, issue.part) == (
        "melody_harmony", "verse", 1, "melody"
    )  # fmt: skip
    assert "holds F4 over vi (A-C-E)" in issue.message and "E4" in issue.message


def test_a_clash_the_plan_declares_is_kept_and_accepted():
    def declared(d):
        d["deviations"] = [
            {"rule": "melody_harmony", "section": "a", "chord": 4, "part": "melody",
             "what": "D held over A7", "why": "an unresolved ache"}
        ]  # fmt: skip

    report = verify(_plan(RAINY, declared))  # the realizer keeps D, the verifier accepts it
    assert {i.rule for i in report.accepted} == {"melody_harmony"}
    assert report.rules_broken() == {"in_key"}  # V7 is no longer declared for in_key
