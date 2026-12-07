import json
import random
from pathlib import Path

import pytest

from staccato.realize import realize
from staccato.realize.harmony import HarmonySpan, harmony_spans, is_strong, span_at
from staccato.realize.melody import (
    DEVELOP,
    Step,
    base_octave,
    fit_to_chords,
    melody_notes,
    motif_steps,
    phrase_plan,
    slot_beats,
)
from staccato.schema import MotifNote, SongPlan, load_plan
from staccato.session.model import Note
from staccato.theory import avoid_note, degree_midi, scale_pitch_classes
from staccato.verify.notes import section_at

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
GOOD = sorted(PLANS.glob("*.json"))

# D minor: 5 4 3 1, the rainy-window motif.
MOTIF = [
    MotifNote(degree=5, beats=1),
    MotifNote(degree=4, beats=0.5),
    MotifNote(degree=3, beats=0.5),
    MotifNote(degree=1, beats=2),
]


def _indexes(steps):
    return [s.index for s in steps]


def _play(develop, section_beats=16.0, swing=0.0, motif=MOTIF, **kw):
    return melody_notes(
        motif, develop, "D", "minor", "mid", section_beats, swing, 0.5, random.Random(1), **kw
    )


# --- the motif -------------------------------------------------------------------


def test_motif_becomes_scale_steps():
    notes = [
        MotifNote(degree=1, beats=1),
        MotifNote(degree=None, beats=1),
        MotifNote(degree=7, octave=-1, beats=1),
    ]
    assert _indexes(motif_steps(notes)) == [0, None, -1]  # 7 below the tonic is index -1


# --- the develop steps -------------------------------------------------------------

STEPS = motif_steps(MOTIF)  # indexes 4 3 2 0


def test_repeat_changes_nothing():
    assert DEVELOP["repeat"](STEPS) == STEPS


def test_step_up_and_down_move_by_one_scale_step():
    assert _indexes(DEVELOP["step_up"](STEPS)) == [5, 4, 3, 1]
    assert _indexes(DEVELOP["step_down"](STEPS)) == [3, 2, 1, -1]


def test_invert_mirrors_the_contour_around_the_first_note():
    assert _indexes(DEVELOP["invert"](STEPS)) == [4, 5, 6, 8]  # falling becomes rising


def test_answer_reverses_the_notes_but_keeps_the_rhythm():
    answer = DEVELOP["answer"](STEPS)
    assert _indexes(answer) == [0, 2, 3, 4]
    assert [s.beats for s in answer] == [1, 0.5, 0.5, 2]


def test_vary_rhythm_keeps_the_notes_and_the_length():
    varied = DEVELOP["vary_rhythm"](STEPS)
    assert _indexes(varied) == _indexes(STEPS)
    assert [s.beats for s in varied] == [2, 0.5, 0.5, 1]
    assert sum(s.beats for s in varied) == sum(s.beats for s in STEPS)


def test_vary_rhythm_turns_even_notes_into_long_short_pairs():
    even = [Step(i, 0, 0.5) for i in range(4)]
    assert [s.beats for s in DEVELOP["vary_rhythm"](even)] == [0.75, 0.25, 0.75, 0.25]


def test_resolve_ends_on_the_nearest_tonic():
    rising = [Step(2, 0, 1), Step(4, 0, 1), Step(5, 0, 2)]  # 3 5 6 -> ends on the 8
    assert _indexes(DEVELOP["resolve"](rising)) == [2, 4, 7]
    falling = [Step(4, 0, 1), Step(2, 0, 1), Step(1, 0, 2)]  # 5 3 2 -> ends on the 1
    assert _indexes(DEVELOP["resolve"](falling)) == [4, 2, 0]


def test_every_step_stays_in_key():
    scale = set(scale_pitch_classes("D", "minor"))
    base = base_octave(STEPS, "D", "minor", "mid")
    for name, develop in DEVELOP.items():
        for s in develop(STEPS):
            pitch = degree_midi("D", "minor", s.index % 7 + 1, s.index // 7, 0, base)
            assert pitch % 12 in scale, name


# --- phrases and sections ------------------------------------------------------------


def test_phrase_cycles_the_steps_and_ends_at_home():
    develop = ["repeat", "step_up", "vary_rhythm", "resolve"]
    assert phrase_plan(develop, 4) == develop
    assert phrase_plan(develop, 6) == develop + ["repeat", "resolve"]
    assert phrase_plan([], 2) == ["repeat", "repeat"]


def test_each_statement_gets_whole_bars():
    assert slot_beats(STEPS) == 4
    assert slot_beats([Step(0, 0, 1), Step(2, 0, 2)]) == 4  # 3 beats + a breath
    assert slot_beats([Step(0, 0, 4), Step(2, 0, 2)]) == 8


def test_section_ends_on_the_tonic():
    notes = _play(["repeat", "step_up", "resolve"], section_beats=24)
    assert notes[-1].pitch % 12 == 2  # D


def test_long_motif_plays_what_fits():
    long = [MotifNote(degree=d, beats=2) for d in (1, 2, 3, 4, 5, 6)]  # 12 beats
    notes = _play(["repeat"], section_beats=8, motif=long)
    assert len(notes) == 4 and all(n.start + n.length <= 8 for n in notes)


def test_swing_pushes_offbeat_notes_late():
    starts = [n.start for n in _play(["repeat"], section_beats=4, swing=0.1)]
    assert starts == [0, 1, 1.6, 2]


# --- register -----------------------------------------------------------------------


def test_pitch_range_moves_the_melody():
    def average(pitch_range):
        notes = melody_notes(MOTIF, [], "D", "minor", pitch_range, 4, 0, 0.5, random.Random(1))
        return sum(n.pitch for n in notes) / len(notes)

    assert average("low") < average("mid") < average("high")


def test_section_override_moves_the_melody_an_octave():
    plain = _play(["repeat"], section_beats=4)
    up = _play(["repeat"], section_beats=4, octave_shift=1)
    assert [n.pitch + 12 for n in plain] == [n.pitch for n in up]


# --- whole songs ----------------------------------------------------------------------


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_melody_stays_in_key_and_in_range(path):
    plan = load_plan(path)
    if plan.parts.melody is None:
        pytest.skip("no melody part")
    chromatic = any(n.accidental for n in plan.parts.melody.motif)
    scale = set(scale_pitch_classes(plan.key, plan.mode))
    session = realize(plan)
    for clip in session.track("melody").clips:
        assert clip.notes
        spans = harmony_spans(plan, plan.section(section_at(session, clip.start)))
        for note in clip.notes:
            assert 40 <= note.pitch <= 96, (clip.name, note)
            # In key, or fitted to a chord that leaves the key (a declared V7 in minor).
            span = span_at(spans, note.start)
            under = span.pitch_classes if span else set()
            assert chromatic or note.pitch % 12 in scale | under, (clip.name, note)
            assert note.start + note.length <= clip.length


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_no_strong_melody_note_clashes_with_its_chord(path):
    plan = load_plan(path)
    if plan.parts.melody is None:
        pytest.skip("no melody part")
    session = realize(plan)
    for clip in session.track("melody").clips:
        spans = harmony_spans(plan, plan.section(section_at(session, clip.start)))
        for note in clip.notes:
            span = span_at(spans, note.start)
            if span and is_strong(note):
                assert not avoid_note(note.pitch, span.pitch_classes), (clip.name, note, span.rn)


def test_clashing_note_moves_down_onto_the_chord_note():
    # F held over C major (C-E-G) rubs against E: it becomes E.
    c_major = [HarmonySpan(0, 4, 1, "I", frozenset({0, 4, 7}), clash_allowed=False)]
    held_f = [Note(pitch=65, start=0, length=2, velocity=80)]
    assert fit_to_chords(held_f, c_major)[0].pitch == 64
    passing_f = [Note(pitch=65, start=0.5, length=0.5, velocity=80)]  # between beats
    assert fit_to_chords(passing_f, c_major)[0].pitch == 65
    nine = [Note(pitch=62, start=0, length=2, velocity=80)]  # D over C: a colour
    assert fit_to_chords(nine, c_major)[0].pitch == 62


def test_declared_clash_is_kept():
    data = json.loads((PLANS / "lofi_d_minor_rainy_window.json").read_text())
    plain = realize(SongPlan.model_validate(data)).track("melody").clips[0]
    data["deviations"].append(
        {"rule": "melody_harmony", "section": "a", "chord": 4, "part": "melody",
         "what": "D held over A7", "why": "a suspended, unresolved ache"}
    )  # fmt: skip
    kept = realize(SongPlan.model_validate(data)).track("melody").clips[0]
    moved = [(a.start, a.pitch, b.pitch) for a, b in zip(plain.notes, kept.notes, strict=True)
             if a.pitch != b.pitch]  # fmt: skip
    assert moved and all(new - old == 1 for _, old, new in moved)  # C# back to D


def test_muted_melody_has_no_clip():
    plan = load_plan(PLANS / "lofi_d_minor_rainy_window.json")  # the intro mutes melody
    names = [c.name for c in realize(plan).track("melody").clips]
    assert names == ["02_a", "03_a", "04_outro"]


def test_every_part_is_realized():
    plan = load_plan(PLANS / "pop_c_major_bright_lights.json")
    roles = {t.role for t in realize(plan).tracks}
    assert roles == {"drums", "bass", "chords", "melody"}


def test_melody_folds_back_into_the_playable_range():
    notes = melody_notes(
        MOTIF, [], "D", "minor", "high", 4, 0, 0.5, random.Random(1), octave_shift=1
    )
    assert max(n.pitch for n in notes) <= 96
