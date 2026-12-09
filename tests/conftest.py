"""Shared test setup."""

import pytest

from staccato.brain import planner


@pytest.fixture(autouse=True)
def no_real_models(monkeypatch):
    """Tests never call a real model: one that forgets to pass a fake fails at once,
    instead of quietly reaching for Ollama (which CI does not have). A test that wants
    a fake replaces planner.model_for itself."""

    def refuse(settings):
        raise AssertionError("a test reached for a real model; pass a ScriptedModel")

    monkeypatch.setattr(planner, "model_for", refuse)
