"""The reviser, driven by a scripted fake model."""

import json
from pathlib import Path

import pytest
from test_brain import ScriptedModel

from staccato.brain.revise import request_message, revise
from staccato.cli import _revised_path, main
from staccato.config import Settings
from staccato.log import read_runs
from staccato.schema import load_plan

RAINY = Path(__file__).parent.parent / "examples/plans/good/lofi_d_minor_rainy_window.json"
PLAN = load_plan(RAINY)


def reply(target, *ops, message="done"):
    return json.dumps({"target": target, "ops": list(ops), "message": message})


ENERGY = {"op": "replace", "path": "/sections/2/energy", "value": 0.8}
BPM_90 = {"op": "replace", "path": "/bpm", "value": 90}


@pytest.fixture
def settings(tmp_path):
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl", max_retries=2)


def test_the_request_shows_sections_by_index():
    text = request_message(PLAN, "bigger outro")
    assert "/sections/2 is 'outro'" in text and text.endswith("Change: bigger outro")


def test_a_good_revision_passes_first_time(settings):
    result = revise(PLAN, "bigger outro", settings, ScriptedModel(reply("/sections/2", ENERGY)))
    assert result.passed and result.plan.sections[2].energy == 0.8
    [run] = read_runs(settings.runs_log)
    assert run.kind == "revise" and run.target == "/sections/2"
    assert run.changed == ["/sections/2/energy"]


def test_ops_outside_the_target_go_back_to_the_model(settings):
    model = ScriptedModel(reply("/sections/2", ENERGY, BPM_90), reply("/sections/2", ENERGY))
    result = revise(PLAN, "bigger outro", settings, model)
    assert result.passed and result.record.retries == 1
    feedback = model.sent[1][-1]["content"]
    assert "op 2 (replace /bpm) is outside the target /sections/2" in feedback


def test_explicit_asks_are_checked(settings):
    model = ScriptedModel(
        reply("/bpm", {"op": "replace", "path": "/bpm", "value": 95}), reply("/bpm", BPM_90)
    )
    result = revise(PLAN, "make it 90 BPM", settings, model)
    assert "the change asks for 90 BPM; the plan has 95" in model.sent[1][-1]["content"]
    assert result.plan.bpm == 90 and result.plan.request.bpm == 90  # the newest words win


def test_new_rule_breaks_count_but_old_ones_do_not(settings):
    # Making the outro end on V breaks nothing for lo-fi (it leads back), but a B natural
    # chord breaks in_key: that is new, so it goes back to the model.
    bad = {"op": "replace", "path": "/sections/2/chords/0/rn", "value": "ii7"}
    model = ScriptedModel(reply("/sections/2", bad), reply("/sections/2", ENERGY))
    result = revise(PLAN, "change the outro", settings, model)
    assert "in_key" in model.sent[1][-1]["content"] and result.passed


def test_gives_up_and_leaves_the_plan_alone(settings):
    model = ScriptedModel("{}", "{}", "{}")
    result = revise(PLAN, "bigger outro", settings, model)
    assert not result.passed and result.plan is None
    assert len(result.record.issues_by_try) == 3


def test_revised_file_names(tmp_path):
    assert _revised_path(Path("a/song.json"), tmp_path).name == "song-r1.json"
    assert _revised_path(Path("song-r1.json"), tmp_path).name == "song-r2.json"
    (tmp_path / "song-r2.json").write_text("{}")
    assert _revised_path(Path("song-r1.json"), tmp_path).name == "song-r3.json"


def test_revise_command(tmp_path, monkeypatch, capsys):
    from staccato.brain import planner

    config = tmp_path / "config.yaml"
    config.write_text(f"out_dir: {tmp_path / 'out'}\nruns_log: {tmp_path / 'runs.jsonl'}\n")
    monkeypatch.setattr(planner, "model_for", lambda s: ScriptedModel(reply("/sections/2", ENERGY,
                        message="the outro hits harder")))  # fmt: skip
    with pytest.raises(SystemExit) as done:
        main(["--config", str(config), "revise", str(RAINY), "bigger outro"])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "✓ the outro hits harder" in out and "changed: /sections/2/energy" in out
    assert (tmp_path / "out" / "plans" / "lofi_d_minor_rainy_window-r1.json").exists()


def test_bars_in_a_change_are_not_the_song_length(settings):
    # "make the outro 8 bars" is about the outro; the song is not asked to be 8 bars.
    longer = {"op": "replace", "path": "/sections/2/bars", "value": 8}
    result = revise(PLAN, "make the outro 8 bars", settings,
                    ScriptedModel(reply("/sections/2", longer)))  # fmt: skip
    assert result.passed and result.record.retries == 0


def test_a_tune_the_reviser_writes_gets_the_planners_fixes():
    from staccato.brain.revise import fit_tune_ops
    from staccato.schema import load_plan
    from staccato.schema.models import PatchOp

    good = Path(__file__).parent.parent / "examples" / "plans" / "good"
    plan = load_plan(good / "pop_c_major_bright_lights.json")  # verse: 8 bars
    verse = next(i for i, s in enumerate(plan.sections) if s.name == "verse")
    ops = [
        PatchOp(op="replace", path=f"/sections/{verse}/tune", value="8:1 3:1 | 5:2 4:1 | 1:4"),
        PatchOp(op="replace", path="/bpm", value=100),
    ]
    fixed = fit_tune_ops(plan, ops)
    assert fixed[0].value == "1':1 3:3 | 5:2 4:2"  # typo, short bars held, cut to fit 8 bars
    assert fixed[1] == ops[1]
