"""The planner, driven by a scripted fake model: no real LLM is ever called here."""

import json
from pathlib import Path

import pytest

from staccato.brain import planner
from staccato.brain.llm import Completion, OpenAICompatible, read_env_file
from staccato.brain.planner import make_plan
from staccato.brain.prompt import system_prompt
from staccato.brain.request import explicit_asks, wants_melody
from staccato.brain.tidy import drop_melody
from staccato.cli import main
from staccato.config import Settings
from staccato.log import read_runs

GOOD = Path(__file__).parent.parent / "examples" / "plans" / "good"
RAINY = json.loads((GOOD / "lofi_d_minor_rainy_window.json").read_text())
REQUEST = "lo-fi beat in D minor, 80 BPM, sad but hopeful, with a melody"
BEAT = "lo-fi beat in D minor, 80 BPM, sad but hopeful"


class ScriptedModel:
    """Replies with the given texts in order, and remembers what it was sent."""

    name = "fake/scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent: list[list[dict]] = []

    def complete(self, messages, schema):
        self.sent.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return Completion(reply, tokens_in=100, tokens_out=50)


def plan_text(**changes) -> str:
    data = json.loads(json.dumps(RAINY))
    data.update(changes)
    return json.dumps(data)


@pytest.fixture
def settings(tmp_path):
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl", max_retries=3)


# --- reading the request ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, asks",
    [
        (REQUEST, {"genre": "lofi", "key": "D", "mode": "minor", "bpm": 80}),
        ("chill house in E flat major", {"genre": "house", "key": "Eb", "mode": "major"}),
        (
            "pop song in F# minor, 32 bars",
            {"genre": "pop", "key": "F#", "mode": "minor", "length_bars": 32},
        ),  # fmt: skip
        ("pop with a house beat", {}),  # two genres: the model decides
        ("a minor change to a sad song", {}),  # lowercase "a" is a word, not a key
        ("techno at 300 bpm", {}),  # outside 40-200: not a tempo we can play
    ],
)
def test_explicit_asks(text, asks):
    assert explicit_asks(text) == asks


@pytest.mark.parametrize(
    "text, melody",
    [
        (REQUEST, True),
        (BEAT, False),
        ("house with a synth lead", True),
        ("a pop song with a huge singalong chorus", True),
        ("something hummable, in G major", True),
        ("a catchy hook over a four on the floor beat", True),
        ("house in E minor, dark and pulsing", False),  # "pulsing" is not "sing"
        ("a deep house tune", False),  # a tune here is a track
        ("lofi, Bb major, 72 bpm, rhodes chords, no melody", False),
        ("a loop in E minor. No melody please, I'll play the lead.", False),
        ("a house beat without a lead", False),
        ("I don't want a flute melody, just drums and chords", False),
        ("a pop beat I can sing over", False),  # they sing: the song is the backing
        ("no drums in the intro, and a sax melody", True),  # "no" is about the drums
        ("a melody, but no hook in the chorus", True),
    ],
)
def test_a_melody_is_only_written_when_asked_for(text, melody):
    assert wants_melody(text) is melody


# --- the prompt ---------------------------------------------------------------------------


def test_system_prompt_has_the_menus_and_a_matching_example():
    prompt = system_prompt("house")
    assert "octave_pump" in prompt and "boom_bap" in prompt  # every genre's menu
    assert '"genre": "house"' in prompt  # the example is a house plan
    assert "Three plans to write" not in prompt  # the guide's homework is left out


def test_a_beat_prompt_shows_no_melody():
    prompt = system_prompt("lofi", melody=False)
    assert "### Tunes" not in prompt and "### Melody motif" not in prompt
    assert '"motif"' not in prompt and '"tune"' not in prompt  # the example has none
    assert "### Tunes" in system_prompt("lofi")


# --- the loop ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, named",
    [
        ("house in G minor at 122 BPM, organ chords, drums out of the intro",
         {"chords": "organ", "intro_without": ["drums"]}),
        ("a ballad with piano chords and a melody on flute",
         {"chords": "grand_piano", "melody": "flute"}),
        ("a happy pop song with a trumpet melody", {"melody": "trumpet"}),
        ("a synth lead over electric piano chords",
         {"chords": "electric_piano", "melody": "saw_lead"}),
        ("synth chords, and an intro without the bass", {"chords": "poly_pad",
         "intro_without": ["bass"]}),
        ("a beat with piano", {}),  # piano for which part? the model decides
        ("chill vibes, lead me home", {}),
    ],
)  # fmt: skip
def test_sounds_named_for_a_part(text, named):
    from staccato.brain.request import named_sounds

    assert named_sounds(text) == named


def test_named_sounds_are_set_on_the_first_song(settings):
    text = BEAT + ", organ chords, no drums in the intro"
    result = make_plan(text, settings, ScriptedModel(plan_text()))
    assert result.passed and result.plan.parts.chords.instrument == "organ"
    intro = next(s for s in result.plan.sections if s.name == result.plan.form[0])
    assert "drums" in intro.mute
    fixes = " ".join(result.record.code_fixes)
    assert "set the chords to organ" in fixes and "left drums out of the intro" in fixes


def test_passes_first_time(settings):
    model = ScriptedModel(plan_text())
    result = make_plan(REQUEST, settings, model)
    assert result.passed and result.record.retries == 0
    assert result.plan.request.text == REQUEST
    [run] = read_runs(settings.runs_log)
    assert run.passed and run.model == "fake/scripted" and run.tokens_in == 100
    assert run.issues_by_try == [[]] and "try_1" in run.step_latency_s


def test_a_beat_has_its_melody_taken_out(settings):
    result = make_plan(BEAT, settings, ScriptedModel(plan_text()))
    assert result.passed and result.plan.parts.melody is None
    assert not result.plan.request.melody
    assert all(s.tune is None and "melody" not in s.mute for s in result.plan.sections)
    assert result.record.code_fixes[0].startswith("try 1: removed the melody")


def test_a_melody_that_was_asked_for_must_be_written(settings):
    beat = json.loads(plan_text())
    drop_melody(beat)
    result = make_plan(REQUEST, settings, ScriptedModel(json.dumps(beat), plan_text()))
    assert result.passed and result.record.retries == 1
    [problem] = result.record.issues_by_try[0]
    assert problem["rule"] == "request_honoured" and problem["where"] == "parts.melody"


def test_retries_with_the_exact_problems(settings):
    model = ScriptedModel("not json at all", plan_text(form=["intro", "a", "bridge"]), plan_text())
    result = make_plan(REQUEST, settings, model)
    assert result.passed and result.record.retries == 2
    stages = [[i["stage"] for i in issues] for issues in result.record.issues_by_try]
    assert stages == [["json"], ["schema", "schema"], []]
    second_feedback = model.sent[2][-1]["content"]  # what the model was told after try 2
    assert "form uses sections that are not defined: bridge" in second_feedback
    assert second_feedback.startswith("The plan has 2 problem(s)")


def test_code_fixes_the_bookkeeping_and_tells_the_model(settings):
    # Both mistakes the eval found most often: a section defined twice, and chords
    # that do not fit their bars. Code fixes them; the plan passes on the first try.
    messy = json.loads(plan_text())
    messy["sections"].append(json.loads(json.dumps(messy["sections"][1])))
    messy["sections"][0]["bars"] += 1
    model = ScriptedModel(json.dumps(messy))
    result = make_plan(REQUEST, settings, model)
    assert result.passed and result.record.retries == 0
    assert len(result.record.code_fixes) == 2
    assert all(f.startswith("try 1: ") for f in result.record.code_fixes)


def test_the_retry_shows_the_tidied_plan(settings):
    messy = json.loads(plan_text(bpm=95))
    messy["sections"].append(json.loads(json.dumps(messy["sections"][1])))
    model = ScriptedModel(json.dumps(messy), plan_text())
    make_plan(REQUEST, settings, model)
    history, feedback = model.sent[1][-2]["content"], model.sent[1][-1]["content"]
    assert json.loads(history)["sections"] == json.loads(plan_text())["sections"]
    assert feedback.startswith("Already fixed for you")


def test_the_model_cannot_move_the_goalposts(settings):
    # The model claims the request asked for 95 BPM, to match its plan. It did not.
    sneaky = json.loads(plan_text(bpm=95))
    sneaky["request"]["bpm"] = 95
    model = ScriptedModel(json.dumps(sneaky), plan_text())
    result = make_plan(REQUEST, settings, model)
    first = result.record.issues_by_try[0]
    assert [i["rule"] for i in first] == ["request_honoured"]
    assert result.passed and result.plan.bpm == 80


def test_repair_applies_the_fixes_when_retries_run_out(settings):
    settings.max_retries = 1
    model = ScriptedModel(plan_text(bpm=95), plan_text(bpm=95))
    result = make_plan(REQUEST, settings, model)
    assert result.passed and result.record.repaired and result.plan.bpm == 80


def test_gives_up_after_the_last_try(settings):
    settings.max_retries = 1
    model = ScriptedModel("{}", "{}")
    result = make_plan(REQUEST, settings, model)
    assert not result.passed and result.plan is None
    assert len(result.record.issues_by_try) == 2
    assert not read_runs(settings.runs_log)[0].passed


def test_an_unreachable_model_is_logged_and_raised(settings):
    model = ScriptedModel(RuntimeError("could not reach the model"))
    with pytest.raises(RuntimeError, match="could not reach"):
        make_plan(REQUEST, settings, model)
    assert read_runs(settings.runs_log)[0].error == "could not reach the model"


# --- the model client -------------------------------------------------------------------------


def test_model_names_need_a_known_provider():
    with pytest.raises(ValueError, match="provider/model"):
        OpenAICompatible("qwen3.5:9b")


def test_hosted_providers_need_a_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        OpenAICompatible("groq/some-model", env_file=tmp_path / ".env")
    (tmp_path / ".env").write_text("# keys\nGROQ_API_KEY='abc123'\n")
    assert read_env_file(tmp_path / ".env") == {"GROQ_API_KEY": "abc123"}
    assert OpenAICompatible("groq/some-model", env_file=tmp_path / ".env").api_key == "abc123"


def test_request_body_asks_for_the_schema():
    body = OpenAICompatible("ollama/qwen3.5:9b").body([{"role": "user", "content": "x"}], {})
    assert body["model"] == "qwen3.5:9b" and body["reasoning_effort"] == "none"
    assert body["response_format"]["type"] == "json_schema"


def test_nvidia_nim_gets_the_schema_and_reasoning_switched_off(tmp_path):
    (tmp_path / ".env").write_text("NVIDIA_API_KEY=nvapi-test\n")
    schema = {"type": "object"}
    model = OpenAICompatible("nvidia/nvidia/nemotron-nano-9b-v2", env_file=tmp_path / ".env")
    assert model.base_url == "https://integrate.api.nvidia.com/v1"
    body = model.body([{"role": "user", "content": "x"}], schema)
    assert body["model"] == "nvidia/nemotron-nano-9b-v2"
    assert body["response_format"]["json_schema"]["schema"] == schema
    assert "reasoning_effort" not in body
    assert body["messages"][0] == {"role": "system", "content": "/no_think"}
    chat = [{"role": "system", "content": "You plan songs."}, {"role": "user", "content": "x"}]
    assert model.body(chat, schema)["messages"][0]["content"] == "You plan songs.\n/no_think"
    assert chat[0]["content"] == "You plan songs."  # the caller's list is left alone
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    omni = OpenAICompatible(
        "nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", env_file=tmp_path / ".env"
    )
    body = omni.body([{"role": "user", "content": "x"}], schema)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["messages"][0]["role"] == "user"  # no /no_think line for Nemotron 3
    omni.reasoning_effort = "medium"
    body = omni.body([{"role": "user", "content": "x"}], schema)
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["reasoning_budget"] == 8192 and "reasoning_effort" not in body


def test_unreachable_ollama_says_how_to_start_it():
    model = OpenAICompatible("ollama/qwen3.5:9b", timeout_s=2)
    model.base_url = "http://127.0.0.1:9/v1"  # nothing listens here
    with pytest.raises(RuntimeError, match="brew services start ollama"):
        model.complete([{"role": "user", "content": "x"}], {})


# --- staccato make --------------------------------------------------------------------------


def test_make_command_writes_the_plan_and_the_song(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text(f"out_dir: {tmp_path / 'out'}\nruns_log: {tmp_path / 'runs.jsonl'}\n")
    monkeypatch.setattr(planner, "model_for", lambda settings: ScriptedModel(plan_text()))
    with pytest.raises(SystemExit) as done:
        main(["--config", str(config), "make", REQUEST])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "try 1: passed every rule" in out and "✓ plan passed every rule" in out
    assert (tmp_path / "out" / "plans" / "rainy_window.json").exists()
    assert (tmp_path / "out" / "rainy_window.mid").exists()
    assert len(read_runs(tmp_path / "runs.jsonl")) == 1  # the make run, not a second play run


def test_ctrl_c_is_logged_as_stopped_not_finished(settings):
    model = ScriptedModel(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        make_plan(REQUEST, settings, model)
    assert read_runs(settings.runs_log)[0].error == "stopped: KeyboardInterrupt"
