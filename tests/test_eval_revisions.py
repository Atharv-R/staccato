"""The revision eval: cases, scoring, the runner (with a scripted model) and the report."""

from pathlib import Path

import pytest
from test_brain import ScriptedModel
from test_revise import reply

from staccato.config import Settings
from staccato.eval.cases import load_cases
from staccato.eval.report import write_report
from staccato.eval.revisions import (
    RevisionCase,
    load_revision_cases,
    run_revisions,
    score_revisions,
    unmet,
)
from staccato.log import read_runs
from staccato.schema.patch import resolve

ROOT = Path(__file__).parent.parent
CASES = load_revision_cases(ROOT / "eval" / "revisions.jsonl")


def test_the_set():
    assert len(CASES) == 21
    assert {c.genre for c in CASES} == {"lofi", "pop", "house"}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_every_scope_points_into_its_plan(case):
    data = case.base().model_dump(mode="json")
    for path in case.within:
        resolve(data, path)  # raises if the case names a path the plan lacks


OUTRO = RevisionCase(
    id="lofi-r99",
    plan="lofi_d_minor_rainy_window.json",
    text="make the outro louder and longer",
    within=["/sections/2"],
    increases=["/sections/2/bars"],
)
LONGER = {"op": "replace", "path": "/sections/2/bars", "value": 8}
ENERGY = {"op": "replace", "path": "/sections/2/energy", "value": 0.8}


@pytest.fixture
def settings(tmp_path):
    return Settings(runs_log=tmp_path / "unused.jsonl", max_retries=1)


def test_a_precise_revision_that_does_the_job_succeeds(settings, tmp_path):
    results = tmp_path / "r.jsonl"
    run_revisions([OUTRO], settings, results, ScriptedModel(reply("/sections/2", LONGER)),
                  say=lambda _: None)  # fmt: skip
    [s] = score_revisions([OUTRO], read_runs(results))
    assert s.success and s.target_right and s.misses == []


def test_a_revision_that_misses_the_ask_is_not_a_success(settings, tmp_path):
    results = tmp_path / "r.jsonl"
    run_revisions([OUTRO], settings, results, ScriptedModel(reply("/sections/2", ENERGY)),
                  say=lambda _: None)  # fmt: skip
    [s] = score_revisions([OUTRO], read_runs(results))
    assert s.precise and not s.done and s.misses == ["not done: /sections/2/bars did not go up"]


def test_a_wide_target_is_out_of_scope(settings, tmp_path):
    # The model aims at all sections; the case allows only the outro.
    results = tmp_path / "r.jsonl"
    wide = [LONGER, {"op": "replace", "path": "/sections/0/energy", "value": 0.5}]
    run_revisions([OUTRO], settings, results, ScriptedModel(reply("/sections", *wide)),
                  say=lambda _: None)  # fmt: skip
    [s] = score_revisions([OUTRO], read_runs(results))
    assert s.passed and not s.precise and not s.target_right
    assert s.outside == ["/sections/0/energy"]


def test_unmet_checks():
    case = RevisionCase(id="pop-r99", plan="pop_c_major_bright_lights.json", text="x",
                        within=["/sections/3"], includes={"/sections/3/mute": "drums"},
                        values={"/bpm": 90}, changes=["/key"])  # fmt: skip
    base = case.base()
    assert unmet(case, base, base) == [
        "/bpm is 118, not 90",
        "/sections/3/mute lacks 'drums'",
        "/key did not change",
    ]


def test_the_runner_resumes(settings, tmp_path):
    results = tmp_path / "r.jsonl"
    run_revisions([OUTRO], settings, results, ScriptedModel(reply("/sections/2", LONGER)),
                  say=lambda _: None)  # fmt: skip
    assert run_revisions([OUTRO], settings, results, ScriptedModel(), say=lambda _: None) == 0


def test_the_report_has_a_revisions_section(settings, tmp_path):
    results = tmp_path / "results"
    run_revisions([OUTRO], settings, results / "revisions" / "fake.jsonl",
                  ScriptedModel(reply("/sections/2", LONGER)), say=lambda _: None)  # fmt: skip
    cases = load_cases(ROOT / "eval" / "prompts.jsonl")
    write_report(cases, results, tmp_path / "RESULTS.md", revision_cases=[OUTRO])
    text = (tmp_path / "RESULTS.md").read_text()
    assert "## Revisions" in text and "| `fake/scripted` | 1/1 | **100%** |" in text
    assert text.index("## Revisions") < text.index("## How it is measured")


def test_a_labelled_revision_run_shows_its_label(settings, tmp_path):
    results = tmp_path / "results"
    for name in ("fake_scripted", "fake_scripted-later"):
        run_revisions([OUTRO], settings, results / "revisions" / f"{name}.jsonl",
                      ScriptedModel(reply("/sections/2", LONGER)), say=lambda _: None)  # fmt: skip
    cases = load_cases(ROOT / "eval" / "prompts.jsonl")
    write_report(cases, results, tmp_path / "RESULTS.md", revision_cases=[OUTRO])
    text = (tmp_path / "RESULTS.md").read_text()
    assert "| `fake/scripted` |" in text and "| `fake/scripted (later)` |" in text
