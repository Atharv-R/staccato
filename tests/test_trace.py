"""Trace marks around the slow steps, and the NeMo Agent Toolkit plugin that watches them."""

import pytest
from test_brain import REQUEST, ScriptedModel, plan_text

from staccato import trace
from staccato.brain.llm import Completion, OpenAICompatible
from staccato.brain.planner import make_plan
from staccato.config import Settings


class Recorder:
    def __init__(self):
        self.events: list[tuple[str, trace.Span]] = []

    def start(self, span):
        self.events.append(("start", span))

    def end(self, span):
        self.events.append(("end", span))

    def ended(self, kind=None):
        return [s for what, s in self.events if what == "end" and kind in (None, s.kind)]


@pytest.fixture
def settings(tmp_path):
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl", max_retries=3)


def test_nobody_watching_costs_nothing_and_changes_nothing():
    with trace.span("tool", "step") as s:
        s.output = 1
    assert s.output == 1 and s.error is None


def test_spans_report_start_and_end_with_their_purpose():
    seen = Recorder()
    with trace.watching(seen), trace.purpose("plan try 1"):
        with trace.span("tool", "check", input="x") as s:
            s.output = ["a problem"]
    assert [what for what, _ in seen.events] == ["start", "end"]
    assert s.role == "plan try 1" and s.output == ["a problem"]
    with trace.span("tool", "after"):
        pass
    assert len(seen.events) == 2  # the watcher only hears its own block


def test_an_error_is_recorded_and_raised():
    seen = Recorder()
    with pytest.raises(ValueError), trace.watching(seen), trace.span("tool", "boom"):
        raise ValueError("bad plan")
    assert seen.ended()[0].error == "bad plan"


def test_a_model_call_is_an_llm_span_with_its_tokens(monkeypatch):
    model = OpenAICompatible("ollama/qwen3.5:9b")
    monkeypatch.setattr(model, "_send", lambda request: Completion("{}", 120, 30))
    seen = Recorder()
    with trace.watching(seen):
        model.complete([{"role": "user", "content": "hi"}], {})
    [s] = seen.ended("llm")
    assert (s.name, s.tokens_in, s.tokens_out, s.output) == ("ollama/qwen3.5:9b", 120, 30, "{}")


def test_the_planner_marks_each_try_and_its_check(settings):
    seen = Recorder()
    with trace.watching(seen):
        make_plan(REQUEST, settings, ScriptedModel(plan_text(key="Q"), plan_text()))
    checks = seen.ended("tool")
    assert [s.name for s in checks] == ["tidy and check the plan"] * 2
    assert [s.role for s in checks] == ["plan try 1", "plan try 2"]
    assert checks[0].output and checks[1].output == []  # problems found, then none


def test_the_toolkit_plugin_turns_spans_into_profiler_steps():
    pytest.importorskip("nat")
    from nat.data_models.intermediate_step import IntermediateStepType as T

    from staccato.nat_plugin import ToolkitWatcher

    class Steps:
        def __init__(self):
            self.pushed = []

        def push_intermediate_step(self, payload):
            self.pushed.append(payload)

    steps = Steps()
    with trace.watching(ToolkitWatcher(steps)), trace.purpose("plan try 1"):
        with trace.span("llm", "nvidia/x", [{"role": "user", "content": "a song"}]) as s:
            s.output, s.tokens_in, s.tokens_out = "{}", 300, 40
        with trace.span("tool", "tidy and check the plan"):
            pass
    start, end, tool_start, tool_end = steps.pushed
    assert (start.event_type, end.event_type) == (T.LLM_START, T.LLM_END)
    assert (tool_start.event_type, tool_end.event_type) == (T.TOOL_START, T.TOOL_END)
    assert start.UUID == end.UUID and end.span_event_timestamp == s.started
    assert start.data.input == "a song" and end.data.output == "{}"
    usage = end.usage_info.token_usage
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (300, 40, 340)
    assert end.metadata.provided_metadata["role"] == "plan try 1"
    assert tool_end.usage_info is None


def test_the_toolkit_finds_the_staccato_workflow():
    pytest.importorskip("nat")
    from nat.cli.type_registry import GlobalTypeRegistry

    from staccato.nat_plugin import StaccatoAgentConfig

    assert StaccatoAgentConfig.static_type() == "staccato_agent"
    assert GlobalTypeRegistry.get().get_function(StaccatoAgentConfig).config_type is (
        StaccatoAgentConfig
    )
