from pathlib import Path

import pretty_midi
import pytest
from pydantic import ValidationError

from staccato.config import Settings
from staccato.studio import MidiFileBackend, Studio

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
RAINY = PLANS / "lofi_d_minor_rainy_window.json"
POP = PLANS / "pop_c_major_bright_lights.json"


class RecordingBackend:
    """A stand-in DAW that remembers every call the Studio makes."""

    name = "recording"

    def __init__(self):
        self.calls = []

    def load(self, session):
        self.calls.append(("load", len(session.tracks)))

    def update_clip(self, track, clip):
        self.calls.append(("update_clip", track, clip.name))

    def update_mix(self, track, mix):
        self.calls.append(("update_mix", track, mix.volume))

    def set_tempo(self, bpm):
        self.calls.append(("set_tempo", bpm))

    def save(self):
        return {}


@pytest.fixture
def studio(tmp_path):
    return Studio(Settings(out_dir=tmp_path, runs_log=tmp_path / "runs.jsonl"))


@pytest.fixture
def recording(tmp_path):
    backend = RecordingBackend()
    return Studio(Settings(out_dir=tmp_path), backend_for=lambda _: backend), backend


def _notes(studio, song, track, clip):
    return [n.model_dump() for n in studio.clip(song, track, clip).notes]


# --- opening -----------------------------------------------------------------------------


def test_open_plan_realizes_it(studio):
    song = studio.open_plan(RAINY)
    assert song.id == "lofi_d_minor_rainy_window"
    assert [t.name for t in song.session.tracks] == ["drums", "bass", "chords", "melody"]
    assert studio.verify(song.id).passed


def test_opening_twice_gives_a_new_id(studio):
    assert studio.open_plan(RAINY).id != studio.open_plan(RAINY).id


@pytest.mark.parametrize(
    "path, error",
    [("notes.txt", ValueError), ("missing.json", FileNotFoundError)],
)
def test_open_plan_rejects_what_is_not_a_plan(studio, path, error):
    with pytest.raises(error):
        studio.open_plan(path)


def test_lookups_name_what_exists(studio):
    song = studio.open_plan(RAINY).id
    with pytest.raises(ValueError, match="tracks: drums, bass, chords, melody"):
        studio.track(song, "guitar")
    with pytest.raises(ValueError, match="clips: 02_a, 03_a, 04_outro"):
        studio.clip(song, "melody", "01_intro")  # the intro mutes the melody


# --- editing ---------------------------------------------------------------------------------


def test_set_clip_notes_replaces_and_checks(studio):
    song = studio.open_plan(POP).id
    notes = _notes(studio, song, "melody", "02_verse")
    notes[0]["pitch"] = 65  # F4 over A minor's E: a clash
    report = studio.set_clip_notes(song, "melody", "02_verse", list(reversed(notes)))
    assert report.rules_broken() == {"melody_harmony"}
    edited = studio.clip(song, "melody", "02_verse").notes
    assert edited[0].pitch == 65 and edited == sorted(edited, key=lambda n: (n.start, n.pitch))


def test_a_note_outside_the_clip_is_refused_and_nothing_changes(studio):
    song = studio.open_plan(RAINY).id
    before = _notes(studio, song, "melody", "02_a")
    late = dict(before[0], start=40)  # the clip is 32 beats
    with pytest.raises(ValueError, match="after the end of 02_a"):
        studio.set_clip_notes(song, "melody", "02_a", [late])
    assert _notes(studio, song, "melody", "02_a") == before
    assert not studio.song(song).history


def test_set_mix_updates_plan_and_session(studio):
    song = studio.open_plan(RAINY).id
    mix = studio.set_mix(song, "drums", volume=0.5)
    assert mix.volume == 0.5 and mix.reverb == studio.song(song).plan.parts.drums.mix.reverb
    assert studio.song(song).plan.parts.drums.mix.volume == 0.5
    assert studio.track(song, "drums").mix.volume == 0.5
    with pytest.raises(ValidationError):
        studio.set_mix(song, "drums", pan=3)
    assert studio.track(song, "drums").mix.pan == mix.pan


def test_set_tempo_is_checked_against_the_request(studio):
    song = studio.open_plan(RAINY).id  # the request asked for 80 BPM
    report = studio.set_tempo(song, 90)
    assert report.rules_broken() == {"request_honoured"}
    assert report.errors[0].fix.patch[0].value == 80
    assert studio.song(song).plan.bpm == 90 and studio.song(song).session.bpm == 90
    with pytest.raises(ValidationError):
        studio.set_tempo(song, 300)
    assert studio.song(song).plan.bpm == 90


def test_undo_walks_back_each_edit(studio):
    song = studio.open_plan(RAINY).id
    original = studio.song(song).session.model_copy(deep=True)
    studio.set_tempo(song, 85)
    studio.set_mix(song, "bass", volume=0.3)
    assert studio.undo(song) == "mix of bass"
    assert studio.undo(song) == "tempo"
    assert studio.song(song).session == original and studio.song(song).plan.bpm == 80
    with pytest.raises(ValueError, match="nothing to undo"):
        studio.undo(song)


def test_the_backend_hears_every_edit(recording):
    studio, backend = recording
    song = studio.open_plan(RAINY).id
    studio.set_clip_notes(song, "melody", "02_a", _notes(studio, song, "melody", "02_a"))
    studio.set_mix(song, "chords", volume=0.6)
    studio.set_tempo(song, 80)
    studio.undo(song)
    assert backend.calls == [
        ("load", 4),
        ("update_clip", "melody", "02_a"),
        ("update_mix", "chords", 0.6),
        ("set_tempo", 80),
        ("load", 4),  # undo rebuilds the song
    ]


# --- the MIDI file backend -------------------------------------------------------------


def test_export_writes_the_edited_song(studio):
    song = studio.open_plan(RAINY).id
    studio.set_tempo(song, 84)
    studio.set_clip_notes(
        song, "melody", "02_a", [{"pitch": 74, "start": 0, "length": 2, "velocity": 90}]
    )
    written = studio.export(song)
    assert set(written) == {"midi", "session", "audio"} and all(
        p.exists() for p in written.values()
    )
    pm = pretty_midi.PrettyMIDI(str(written["midi"]))
    assert pm.get_tempo_changes()[1][0] == pytest.approx(84, abs=0.01)  # stored in microseconds
    vibraphone = 11
    melody = next(i for i in pm.instruments if i.program == vibraphone)
    assert 74 in {n.pitch for n in melody.notes}


def test_midi_backend_needs_a_session_first(tmp_path):
    with pytest.raises(RuntimeError, match="nothing loaded"):
        MidiFileBackend(tmp_path / "x").save()


# --- revising the plan -------------------------------------------------------------------

RAINY_PLAN = "examples/plans/good/lofi_d_minor_rainy_window.json"
OUTRO_CHORDS = [
    {"op": "replace", "path": "/sections/2/chords/0/rn", "value": "iiø7"},
]


def test_a_revision_rebuilds_only_the_clips_it_changes(studio):
    song = studio.open_plan(RAINY_PLAN)
    # A hand edit in the first verse must survive a revision of the outro.
    studio.set_clip_notes(song.id, "melody", "02_a", [{"pitch": 74, "start": 0, "length": 1,
                                                      "velocity": 90}])  # fmt: skip
    revised, report = studio.revise(song.id, OUTRO_CHORDS, "/sections/2")
    assert revised.changed == ["/sections/2/chords/0/rn"]
    # A new first chord in the outro: its chords and bass change. The drums do not, and
    # neither does the melody, which only moves notes that would clash with a chord.
    assert sorted(revised.rebuilt) == ["bass/04_outro", "chords/04_outro"]
    assert len(studio.clip(song.id, "melody", "02_a").notes) == 1  # the hand edit is kept
    assert report.passed


def test_a_revision_outside_its_target_is_refused_and_nothing_changes(studio):
    song = studio.open_plan(RAINY_PLAN)
    before = song.plan
    with pytest.raises(ValueError, match="outside the target /sections/2"):
        studio.revise(song.id, [*OUTRO_CHORDS, {"op": "replace", "path": "/bpm", "value": 90}],
                      "/sections/2")  # fmt: skip
    with pytest.raises(ValueError, match="changes nothing"):
        studio.revise(song.id, [{"op": "replace", "path": "/bpm", "value": 80}], "/bpm")
    assert studio.song(song.id).plan == before and not studio.song(song.id).history


def test_the_newest_words_win_and_undo_restores(studio):
    song = studio.open_plan(RAINY_PLAN)
    revised, report = studio.revise(song.id, [{"op": "replace", "path": "/bpm", "value": 90}],
                                    "/bpm")  # fmt: skip
    # The request asked for 80; asking for 90 now updates it, so request_honoured passes.
    assert revised.plan.request.bpm == 90 and report.passed
    assert revised.rebuilt == []  # tempo changes no notes
    assert studio.undo(song.id) == "revision of /bpm"
    assert studio.song(song.id).plan.bpm == 80


def test_dropping_a_melody_that_was_asked_for_updates_the_request():
    from staccato.schema import load_plan
    from staccato.schema.models import PatchOp
    from staccato.studio.studio import revise_plan
    from staccato.verify import verify

    good = Path(__file__).parent.parent / "examples" / "plans" / "good"
    plan = load_plan(good / "pop_c_major_bright_lights.json")
    plan = plan.model_copy(update={"request": plan.request.model_copy(update={"melody": True})})
    assert any(s.tune for s in plan.sections) and any("melody" in s.mute for s in plan.sections)
    # One op: the tunes, mutes and melody overrides go with it.
    new = revise_plan(plan, [PatchOp(op="remove", path="/parts/melody")], "/parts/melody")
    assert new.parts.melody is None and not new.request.melody
    assert all(s.tune is None and "melody" not in s.mute for s in new.sections)
    assert not [i for i in verify(new).errors if i.rule == "request_honoured"]


def test_adding_a_melody_may_write_tunes_in_the_sections():
    from staccato.schema import load_plan
    from staccato.schema.models import PatchOp
    from staccato.studio.studio import revise_plan

    good = Path(__file__).parent.parent / "examples" / "plans" / "good"
    plan = load_plan(good / "house_a_minor_after_hours.json")  # no melody
    melody = {"instrument": "square_lead", "motif": [{"degree": 1, "beats": 2}] * 2}
    ops = [PatchOp(op="replace", path="/parts/melody", value=melody)]
    ops += [PatchOp(op="add", path="/sections/1/tune", value="1:2 3:2 | 5:4")]
    new = revise_plan(plan, ops, "/parts/melody")
    assert new.parts.melody is not None and new.sections[1].tune == "1:2 3:2 | 5:4"


def test_switching_to_major_takes_the_chords_along():
    from staccato.schema import load_plan
    from staccato.schema.models import PatchOp
    from staccato.studio.studio import revise_plan
    from staccato.verify import verify

    good = Path(__file__).parent.parent / "examples" / "plans" / "good"
    plan = load_plan(good / "lofi_d_minor_rainy_window.json")
    happy = revise_plan(plan, [PatchOp(op="replace", path="/mode", value="major")], "/mode")
    intro = next(s for s in happy.sections if s.name == "intro")
    assert [c.rn for c in intro.chords] == [
        "Imaj7",
        "vi7",
        "iii7",
        "V",
    ]  # was i7 VImaj7 IIImaj7 VII
    assert happy.mode == "major" and verify(happy).passed
    back = revise_plan(happy, [PatchOp(op="replace", path="/mode", value="minor")], "/mode")
    assert verify(back).passed


def test_cutting_a_section_from_either_place_cuts_it_from_both():
    from staccato.schema import load_plan
    from staccato.schema.models import PatchOp
    from staccato.studio.studio import revise_plan
    from staccato.verify import verify

    plan = load_plan(Path(RAINY_PLAN))  # form: intro a a outro
    from_form = revise_plan(plan, [PatchOp(op="remove", path="/form/3")], "/form")
    outro = next(i for i, s in enumerate(plan.sections) if s.name == "outro")
    from_sections = revise_plan(
        plan, [PatchOp(op="remove", path=f"/sections/{outro}")], f"/sections/{outro}"
    )
    for new in (from_form, from_sections):
        assert new.form == ["intro", "a", "a"]
        assert [s.name for s in new.sections] == ["intro", "a"]
        assert verify(new).passed
    # one play of a section that plays twice is not a cut: the section stays
    once = revise_plan(plan, [PatchOp(op="remove", path="/form/2")], "/form")
    assert once.form == ["intro", "a", "outro"] and len(once.sections) == 3
