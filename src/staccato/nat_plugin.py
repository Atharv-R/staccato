"""Staccato's chat agent as an NVIDIA NeMo Agent Toolkit workflow, for its profiler.

Installed with the optional `nvidia` extra (uv sync --extra nvidia), this module is found
through the `nat.plugins` entry point in pyproject.toml and registers one function,
`staccato_agent`: it answers a message the way `staccato web` does (the agent decides
the step, the planner writes and checks the song, the notes and audio are written).

Staccato's own code knows nothing about the toolkit. It marks its slow steps with
staccato.trace; the watcher here turns each mark into the toolkit's intermediate steps:
model calls become LLM_START / LLM_END with their token counts, and the steps done by
code (checking a plan, realizing it, rendering the audio) become TOOL_START / TOOL_END.
`nat eval` then profiles them; bench/nat/profile.yml is the config.
"""

import json
from pathlib import Path

from nat.builder.intermediate_step_manager import IntermediateStepManager
from nat.data_models.intermediate_step import (
    IntermediateStepPayload,
    IntermediateStepType,
    StreamEventData,
    TraceMetadata,
    UsageInfo,
)
from nat.data_models.token_usage import TokenUsageBaseModel
from nat.plugin_api import Builder, Context, FunctionBaseConfig, FunctionInfo, register_function

from staccato import trace
from staccato.config import load_settings

STEP = {
    "llm": (IntermediateStepType.LLM_START, IntermediateStepType.LLM_END),
    "tool": (IntermediateStepType.TOOL_START, IntermediateStepType.TOOL_END),
}


def _text(value) -> str:
    """What the profiler shows as a step's input or output: the last message of a model
    call, or the value as text."""
    if isinstance(value, list) and value and isinstance(value[-1], dict):
        value = value[-1].get("content", "")
    if value is None or isinstance(value, str):
        return value or ""
    return json.dumps(value, default=str)[:2000]


class ToolkitWatcher:
    """Pushes each Staccato span to the toolkit's intermediate step manager."""

    def __init__(self, steps: IntermediateStepManager):
        self.steps = steps

    def start(self, span: trace.Span) -> None:
        self.steps.push_intermediate_step(
            IntermediateStepPayload(
                UUID=span.id,
                event_type=STEP[span.kind][0],
                name=span.name,
                metadata=TraceMetadata(provided_metadata={"role": span.role}),
                data=StreamEventData(input=_text(span.input)),
            )
        )

    def end(self, span: trace.Span) -> None:
        usage = None
        if span.kind == "llm":
            usage = UsageInfo(
                token_usage=TokenUsageBaseModel(
                    prompt_tokens=span.tokens_in,
                    completion_tokens=span.tokens_out,
                    total_tokens=span.tokens_in + span.tokens_out,
                ),
                num_llm_calls=1,
            )
        self.steps.push_intermediate_step(
            IntermediateStepPayload(
                UUID=span.id,
                event_type=STEP[span.kind][1],
                name=span.name,
                span_event_timestamp=span.started,
                metadata=TraceMetadata(provided_metadata={"role": span.role, "error": span.error}),
                data=StreamEventData(input=_text(span.input), output=_text(span.output)),
                usage_info=usage,
            )
        )


class StaccatoAgentConfig(FunctionBaseConfig, name="staccato_agent"):
    """`model` and `reasoning` override config.yaml's; songs are written under `songs_dir`."""

    config_file: str = "config.yaml"
    model: str | None = None
    reasoning: str | None = None
    songs_dir: str = ".tmp/nat/staccato/songs"


@register_function(config_type=StaccatoAgentConfig)
async def staccato_agent(config: StaccatoAgentConfig, builder: Builder):
    from staccato.agent import Agent, Chat
    from staccato.library import Library

    settings = load_settings(Path(config.config_file))
    update = {"runs_log": Path(config.songs_dir).parent / "runs.jsonl"}
    if config.model:
        update["model"] = config.model
    if config.reasoning:
        update["reasoning_effort"] = config.reasoning
    settings = settings.model_copy(update=update)
    library = Library(Path(config.songs_dir), Path("site"))
    agent = Agent(settings, library)

    async def _respond(message: str) -> str:
        # Each message starts a new chat, as the first message in `staccato web` does.
        steps = Context.get().intermediate_step_manager
        with trace.watching(ToolkitWatcher(steps)):
            reply = agent.turn(Chat(), message, say=lambda _line: None)
        return reply.text

    yield FunctionInfo.from_fn(
        _respond,
        description="Staccato's chat agent: describe a song and it makes one, as MIDI and audio.",
    )
