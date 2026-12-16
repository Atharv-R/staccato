"""The eval: the prompt set, scoring, the runner (with a scripted model) and the baseline."""

import json
from pathlib import Path

import pytest
from test_brain import ScriptedModel, plan_text

from staccato.brain.request import explicit_asks
from staccato.cli import main
from staccato.config import Settings
from staccato.eval.baseline import template_plan
from staccato.eval.cases import Case, load_cases, select
from staccato.eval.report import write_report
from staccato.eval.runner import label_for, run_cases
from staccato.eval.score import Summary, score, score_all
from staccato.log import RunRecord, read_runs

PROMPTS = Path(__file__).parent.parent / "eval" / "prompts.jsonl"
CASES = load_cases(PROMPTS)
RAINY = "lo-fi beat in D minor, 80 BPM, sad but hopeful"  # the rainy_window example's request


def case(text=RAINY, **expect) -> Case:
    expect = expect or {"genre": "lofi", "key": "D", "mode": "minor", "bpm": 80}
    return Case(id="lofi-99", level="easy", text=text, expect=expect)


# --- the prompt set ---------------------------------------------------------------------


def test_the_set_is_balanced():
    assert len(CASES) == 99
    for genre in ("lofi", "pop", "house"):
        assert len(select(CASES, genre=genre)) == 33
    assert all(c.kind for c in CASES if c.level == "hard")
    assert all(c.expect.breaks for c in CASES if c.kind == "breaks")


@pytest.mark.parametrize("c", CASES, ids=lambda c: c.id)
def test_the_request_reader_never_contradicts_the_expectations(c):
    # Whatever the reader finds must be right; on easy prompts it must find everything.
    asks = explicit_asks(c.text)
    want = c.expect.fields()
    assert {f: v for f, v in asks.items() if f in want} == {f: want[f] for f in asks if f in want}
    assert set(asks) <= set(want), f"the reader found asks the prompt does not make: {asks}"
    if c.level == "easy":
        assert asks == want


def test_repeated_prompts_are_refused(tmp_path):
    line = PROMPTS.read_text().splitlines()[0]
    (tmp_path / "p.jsonl").write_text(line + "\n" + line + "\n")
    with pytest.raises(ValueError, match="unique id"):
        load_cases(tmp_path / "p.jsonl")


# --- scoring --------------------------------------------------------------------------------


def record(plan: str | None = None, passed=True, issues=None, **fields) -> RunRecord:
    return RunRecord(
        prompt=RAINY,
        model="fake/scripted",
        plan=json.loads(plan or plan_text()),
        issues_by_try=issues if issues is not None else [[]],
        passed=passed,
        **fields,
    )


def test_a_plan_that_gives_what_was_asked_succeeds():
    s = score(case(), record())
    assert s.success and s.first_try and s.misses == []


def test_passing_the_rules_is_not_enough():
    # The rainy plan is D minor at 80; this prompt (as written down) wanted Eb at 90.
    s = score(case(key="Eb", bpm=90, length_bars=128), record())
    assert s.passed and not s.success
    assert s.misses == ["wrong key", "wrong bpm", "wrong length_bars"]
    assert score(case(key="D#"), record()).honoured["key"] is False  # D# is not D...
    assert score(case(key="D"), record()).honoured["key"]  # ...and the same key passes


def test_a_rule_break_must_really_happen():
    # rainy_window declares one deliberate break of in_key (a major V in D minor) and
    # breaks nothing else.
    assert score(case(breaks=["in_key"]), record()).breaks == {"in_key": True}
    assert score(case(breaks=["cadence"]), record()).breaks == {"cadence": False}


def test_first_try_problems_come_from_the_log():
    issues = [[{"stage": "schema", "message": "x"}, {"stage": "verify", "rule": "in_key"}], []]
    s = score(case(), record(issues=issues))
    assert not s.first_try and s.passed and s.tries == 2
    assert s.first_try_problems == {"schema", "in_key"}


WRONG_BPM = {"stage": "verify", "rule": "request_honoured"}


def test_a_failed_run_reports_what_is_still_wrong():
    s = score(case(), record(plan_text(bpm=95), passed=False, issues=[[WRONG_BPM]]))
    assert not s.success and "request_honoured" in s.final_problems
    s = score(case(), RunRecord(prompt=RAINY, model="m", issues_by_try=[[{"stage": "json"}]]))
    assert s.plan is None and s.final_problems == {"json"}


def test_the_summary_counts():
    scores = [
        score(case(), record()),
        score(case(), record(issues=[[{"stage": "verify", "rule": "cadence"}], []], repaired=True)),
        score(case(), record(plan_text(bpm=95), passed=False, issues=[[WRONG_BPM]])),
    ]
    s = Summary("m", scores, 4)
    assert s.ran == 3 and s.passed == 2 / 3 and s.first_try == 1 / 3
    assert s.without_repair == 1 / 3 and s.success == 2 / 3
    assert s.rule_counts == {"cadence": 1, "request_honoured": 1}
    assert s.fixed_by_code == 0
    assert s.variety == 0.5  # two passing plans, one progression
    assert s.breaks is None  # nothing asked to break a rule


# --- the runner -----------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path):
    return Settings(runs_log=tmp_path / "unused.jsonl", max_retries=1)


def test_label_for():
    assert label_for("ollama/qwen3.5:9b") == "ollama_qwen3.5_9b"
    assert label_for("groq/openai/gpt-oss-120b") == "groq_openai_gpt_oss_120b"


def test_the_runner_resumes_where_it_stopped(settings, tmp_path):
    results = tmp_path / "m.jsonl"
    first, second = case(), case(text="lo-fi beat in D minor, 80 BPM, rainy window")
    assert run_cases([first], settings, results, ScriptedModel(plan_text()), say=lambda _: None)
    lines = []
    ran = run_cases([first, second], settings, results, ScriptedModel(plan_text()), lines.append)
    assert ran == 1 and "1 of 2 prompts already done" in lines[0]
    assert [r.prompt for r in read_runs(results)] == [first.text, second.text]


def test_the_runner_stops_when_the_model_is_down(settings, tmp_path):
    down = ScriptedModel(*[RuntimeError("could not reach the model")] * 3)
    cases = [case(text=f"lo-fi in D minor, 80 BPM, take {n}") for n in range(5)]
    with pytest.raises(RuntimeError, match="3 model errors in a row"):
        run_cases(cases, settings, tmp_path / "m.jsonl", down, say=lambda _: None)
    # The errors are logged but do not count as done: a rerun tries those prompts again.
    assert score_all(cases, read_runs(tmp_path / "m.jsonl")) == []


# --- the baseline ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, genre, key, mode, bars",
    [
        ("a 16-bar house loop in A minor, 124 BPM", "house", "A", "minor", 16),
        ("house track in D minor, 124 BPM, 64 bars", "house", "D", "minor", 64),
        ("chill beats to study to", "lofi", "A", "minor", None),
        ("a sad song", "pop", "E", "minor", None),
    ],
)
def test_the_baseline_fills_a_template(text, genre, key, mode, bars):
    plan = template_plan(text)
    assert (plan.genre, plan.key, plan.mode) == (genre, key, mode)
    if bars:
        assert plan.total_bars == bars


# --- the command ----------------------------------------------------------------------------


def test_eval_commands_write_the_report(tmp_path, monkeypatch, capsys):
    from staccato.brain import planner

    prompts = tmp_path / "prompts.jsonl"
    prompts.write_text(case().model_dump_json() + "\n")
    paths = ["--prompts", str(prompts), "--results", str(tmp_path / "r")]
    out = ["--out", str(tmp_path / "RESULTS.md")]
    monkeypatch.setattr(planner, "model_for", lambda settings: ScriptedModel(plan_text()))
    for command in (["run", "--model", "ollama/x"], ["baseline"]):
        with pytest.raises(SystemExit) as done:
            main(["--config", str(tmp_path / "none.yaml"), "eval", *command, *paths, *out])
        assert done.value.code == 0
    printed = capsys.readouterr().out
    assert "fake/scripted: 1/1 run, success 100%" in printed
    report = (tmp_path / "RESULTS.md").read_text()
    assert "`baseline/template`" in report and "`fake/scripted`" in report
    assert report.index("`fake/scripted`") < report.index("`baseline/template`")


def test_report_with_no_runs(tmp_path):
    sums = write_report(CASES, tmp_path / "empty", tmp_path / "RESULTS.md")
    assert sums == [] and "# Eval results" in (tmp_path / "RESULTS.md").read_text()


def test_a_run_with_no_tries_is_not_done():
    # Logs written before Ctrl-C was handled hold such records; they must be rerun.
    empty = RunRecord(prompt=RAINY, model="m")
    assert score_all([case()], [empty]) == []


def test_a_labelled_run_is_its_own_row(tmp_path):
    results = tmp_path / "r"
    results.mkdir()
    rec = record()
    (results / "fake_scripted.jsonl").write_text(rec.model_dump_json() + "\n")
    (results / "fake_scripted-no_code_fixes.jsonl").write_text(rec.model_dump_json() + "\n")
    sums = write_report([case()], results, tmp_path / "RESULTS.md")
    assert [s.name for s in sums] == ["fake/scripted", "fake/scripted (no code fixes)"]


def test_reruns_get_a_run_to_run_section_not_headline_rows(tmp_path):
    results = tmp_path / "r"
    results.mkdir()
    good, bad = record(latency_s=10.0), record(passed=False, latency_s=20.0)
    (results / "fake_scripted-x.jsonl").write_text(good.model_dump_json() + "\n")
    (results / "fake_scripted-x_r2.jsonl").write_text(good.model_dump_json() + "\n")
    (results / "fake_scripted-x_r3.jsonl").write_text(bad.model_dump_json() + "\n")
    sums = write_report([case()], results, tmp_path / "RESULTS.md")
    assert [s.name for s in sums] == ["fake/scripted (x)"]  # the first run only
    text = (tmp_path / "RESULTS.md").read_text()
    assert "## Run to run" in text
    assert "| `fake/scripted (x)` | 3 | 100%, 100%, 0% | **66.7%** |" in text
    assert "Passed in some runs and failed in others: lofi-99." in text


def test_one_finished_run_is_not_enough_for_an_interval(tmp_path):
    results = tmp_path / "r"
    results.mkdir()
    (results / "fake_scripted-x.jsonl").write_text(record().model_dump_json() + "\n")
    (results / "fake_scripted-x_r2.jsonl").write_text("")
    write_report([case()], results, tmp_path / "RESULTS.md")
    assert (
        "1 finished run (1 still running); two are needed." in (tmp_path / "RESULTS.md").read_text()
    )
