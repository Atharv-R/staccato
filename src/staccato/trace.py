"""Marks around the slow steps of making a song, for anything that wants to watch them.

A model call is an `llm` span (with its tokens); a step done by code, such as checking a
plan against the rules or rendering the audio, is a `tool` span. The NeMo Agent Toolkit
plugin (staccato.nat_plugin) watches them and turns them into profiler events. With
nobody watching, a span costs next to nothing, so the rest of Staccato never needs to
know whether it is being profiled.

Watchers are kept per context (a contextvars.ContextVar), so two songs made at the same
time in one process each report only to their own watcher.
"""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Kind = Literal["llm", "tool"]


@dataclass
class Span:
    kind: Kind
    name: str  # the model for an llm span, the step for a tool span
    input: Any = None
    role: str | None = None  # what a model call was for: "agent", "plan try 2", ...
    output: Any = None
    tokens_in: int = 0
    tokens_out: int = 0
    error: str | None = None
    started: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


class Watcher(Protocol):
    def start(self, span: Span) -> None: ...
    def end(self, span: Span) -> None: ...


_watchers: ContextVar[tuple[Watcher, ...]] = ContextVar("staccato_trace_watchers", default=())
_purpose: ContextVar[str | None] = ContextVar("staccato_trace_purpose", default=None)


@contextmanager
def purpose(text: str) -> Iterator[None]:
    """Say what the spans inside are for ("plan try 2"), without passing it down."""
    token = _purpose.set(text)
    try:
        yield
    finally:
        _purpose.reset(token)


@contextmanager
def watching(watcher: Watcher) -> Iterator[None]:
    """Report every span inside this block to `watcher`."""
    token = _watchers.set((*_watchers.get(), watcher))
    try:
        yield
    finally:
        _watchers.reset(token)


@contextmanager
def span(kind: Kind, name: str, input: Any = None, role: str | None = None) -> Iterator[Span]:
    """Mark one step. Set `output` (and, for a model call, the tokens) on the span before
    the block ends; an exception is recorded on it and raised again."""
    s = Span(kind, name, input, role or _purpose.get())
    watchers = _watchers.get()
    for w in watchers:
        w.start(s)
    try:
        yield s
    except BaseException as e:
        s.error = str(e) or type(e).__name__
        raise
    finally:
        for w in watchers:
            w.end(s)
