from staccato.config import Prices
from staccato.log import RunRecord, append_run, cost_usd, read_runs, timed


def test_append_and_read_back(tmp_path):
    path = tmp_path / "runs" / "runs.jsonl"
    append_run(RunRecord(prompt="a", model="m"), path)
    append_run(RunRecord(prompt="b", model="m", passed=True), path)
    runs = read_runs(path)
    assert [r.prompt for r in runs] == ["a", "b"]
    assert runs[1].passed
    assert runs[0].run_id != runs[1].run_id


def test_reading_a_missing_log_is_empty(tmp_path):
    assert read_runs(tmp_path / "none.jsonl") == []


def test_timed_records_each_step():
    rec = RunRecord(prompt="p", model="m")
    with timed(rec, "plan"):
        pass
    assert "plan" in rec.step_latency_s
    assert rec.step_latency_s["plan"] >= 0


def test_cost():
    prices = Prices(input=0.5, output=2.0)  # USD per million tokens
    assert cost_usd(1_000_000, 500_000, prices) == 1.5
