"""The chat agent, with a scripted model and stand-ins for the planner and reviser."""

import json
from pathlib import Path

import pytest
from test_brain import ScriptedModel

from staccato.agent import Agent, Chat
from staccato.agent.chat import describe, song_line
from staccato.config import Settings
from staccato.library import Library, Unchanged, slug
from staccato.log import read_runs
from staccato.schema import load_plan
from staccato.studio import backend

GOOD = Path(__file__).parent.parent / "examples" / "plans" / "good"
HOUSE = load_plan(GOOD / "house_a_minor_after_hours.json")  # no melody
POP = load_plan(GOOD / "pop_c_major_bright_lights.json")


def step(action: str, message: str = "On it.", **fields) -> str:
    return json.dumps({"action": action, "message": message, **fields})


def fake_render(midi: Path, wav: Path, soundfont) -> str:
    wav.write_bytes(b"RIFF")
    return "fluidsynth"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "render_wav", fake_render)
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl")


@pytest.fixture
def library(settings, tmp_path):
    return Library(settings.out_dir / "web", tmp_path / "site")


class Tools:
    """Stand-ins for make_song and change_song: they save songs, and remember the asks.
    A change in `refuse` fails, as one that never passes the checks would."""

    def __init__(self, refuse: tuple[str, ...] = (), already: tuple[str, ...] = ()):
        self.made: list[str] = []
        self.changed: list[tuple[str, str]] = []
        self.refuse = refuse
        self.already = already  # changes the song already does

    def make(self, text, settings, library, say):
        self.made.append(text)
        plan = HOUSE.model_copy(update={"request": HOUSE.request.model_copy(update={"text": text})})
        return library.save(library.new_id(slug(plan.title)), plan, {}, settings)

    def change(self, song_id, text, settings, library, say):
        if text in self.refuse:
            raise RuntimeError("no change passed every check; the song is unchanged")
        if text in self.already:
            raise Unchanged("the model found nothing to change; the song may already be so")
        self.changed.append((song_id, text))
        plan, _ = library.find(song_id)
        new = plan.model_copy(update={"bpm": plan.bpm + 10})
        info = {"revision": {"text": text, "of": song_id, "message": f"Did: {text}"}}
        return library.save(library.new_id(f"{song_id}-r1"), new, info, settings)


def agent_with(settings, library, *replies, tools=None):
    tools = tools or Tools()
    model = ScriptedModel(*replies)
    agent = Agent(settings, library, model=model, make=tools.make, change=tools.change)
    return agent, model, tools


# --- what the agent reads and says ------------------------------------------------------


def test_describe_gives_the_model_the_whole_song_compactly():
    text = describe(POP)
    assert text.startswith('"Bright Lights": pop in C major, 118 BPM, 56 bars (about 1:54)')
    assert (
        "melody: square lead" in text and "- chorus: 8 bars, energy 0.9, chords I V vi IV" in text
    )


def test_a_new_song_is_described_in_plain_words_and_offers_a_melody():
    line = song_line(HOUSE)
    assert line.startswith("Here's “After Hours”: house in A minor at 122 BPM")
    assert "add a melody" in line
    assert "add a melody" not in song_line(POP)  # it has one


def test_the_lead_in_is_one_short_sentence_and_markdown_is_dropped():
    from staccato.agent.chat import lead_in, plain

    long = "Got it! Here is your song:\n\n**Tempo:** 70 BPM, in C minor, with rain."
    assert lead_in(long) == "Got it!"
    assert len(lead_in("word " * 60)) <= 140
    assert plain("**Lo-fi** is chill.\n## Why") == "Lo-fi is chill.\nWhy"


@pytest.mark.parametrize(
    "text, parts",
    [
        ("make it a little faster and add a soft melody on top",
         ["make it a little faster", "add a soft melody on top"]),
        ("slow it down, add a melody and then mute the drums in the intro",
         ["slow it down", "add a melody", "mute the drums in the intro"]),
        ("make the drums and bass louder", ["make the drums and bass louder"]),
        ("louder drums and add a shaker", ["louder drums", "add a shaker"]),
        ("a melody that goes up and down", ["a melody that goes up and down"]),
        ("change the melody to a saw lead. Keep everything else the same",
         ["change the melody to a saw lead. Keep everything else the same"]),
        ("add strings; remove the hats", ["add strings", "remove the hats"]),
        ("no drums in the intro please, just piano. also change electric piano to grand piano.",
         ["no drums in the intro please, just piano", "change electric piano to grand piano"]),
        ("Can you make it faster? Also, could you change the chords to strings?",
         ["Can you make it faster", "change the chords to strings"]),
        ("I need a major key instead, and please change those chords to nylon guitar",
         ["I need a major key instead", "change those chords to nylon guitar"]),
    ],
)  # fmt: skip
def test_two_changes_in_one_are_split(text, parts):
    from staccato.agent.chat import split_changes

    assert split_changes(text) == parts


def test_the_agent_splits_a_change_the_model_passed_whole(settings, library):
    agent, _, tools = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["make it faster and add a melody"]),
    )
    chat = Chat()
    agent.turn(chat, "house")
    agent.turn(chat, "make it faster and add a melody")
    assert [t for _, t in tools.changed] == ["make it faster", "add a melody"]


# --- one turn at a time -----------------------------------------------------------------


def test_the_first_description_makes_a_song(settings, library):
    agent, model, tools = agent_with(
        settings, library, step("make", "Making a late-night house track.", request="dark house")
    )
    chat, said = Chat(), []
    reply = agent.turn(chat, "a dark house track for driving at night", say=said.append)
    assert tools.made == ["dark house"]
    assert reply.action == "make" and reply.song == chat.song and chat.song
    assert reply.text.startswith("Here's “After Hours”")
    assert said[0] == "Making a late-night house track."
    assert "None yet." in model.sent[0][0]["content"]  # no song before the first
    [run] = read_runs(settings.runs_log)
    assert run.kind == "chat" and run.target == "make" and run.passed


def test_a_message_with_two_changes_makes_both_in_order(settings, library):
    agent, model, tools = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["make it faster", "add a melody"]),
    )
    chat = Chat()
    agent.turn(chat, "house please")
    first = chat.song
    reply = agent.turn(chat, "make it faster and add a melody")
    assert [t for _, t in tools.changed] == ["make it faster", "add a melody"]
    assert tools.changed[1][0] != first  # the second change builds on the first
    assert len(chat.songs) == 3 and reply.song == chat.song
    assert reply.text == "Did: make it faster. Did: add a melody."
    assert '"After Hours"' in model.sent[1][0]["content"]  # the model saw the song


def test_a_change_that_fails_says_so_and_keeps_what_worked(settings, library):
    tools = Tools(refuse=("add a choir",))
    agent, _, _ = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["make it faster", "add a choir"]),
        tools=tools,
    )
    chat = Chat()
    agent.turn(chat, "house please")
    reply = agent.turn(chat, "faster, and add a choir")
    assert len(chat.songs) == 2  # the faster version stands
    assert reply.text.startswith("Did: make it faster. I couldn't “add a choir”")


def test_asking_for_what_the_song_already_does_says_how_it_is_now(settings, library):
    tools = Tools(already=("put the chords on electric piano",))
    agent, _, _ = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["put the chords on electric piano"]),
        tools=tools,
    )
    chat = Chat()
    agent.turn(chat, "house please")
    reply = agent.turn(chat, "put the chords on electric piano")
    assert len(chat.songs) == 1 and reply.failed == ["put the chords on electric piano"]
    assert reply.text.startswith("Nothing changed for “put the chords on electric piano”")
    assert "Right now it's house in A minor" in reply.text and "chords" in reply.text
    assert "couldn't" not in reply.text


def test_undo_takes_back_everything_one_message_changed(settings, library):
    agent, _, _ = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["faster", "add a melody"]),
        step("undo"),
    )
    chat = Chat()
    agent.turn(chat, "house")
    first = chat.song
    agent.turn(chat, "faster and add a melody")
    assert len(chat.songs) == 3
    agent.turn(chat, "go back")
    assert chat.songs == [first]


def test_undo_after_starting_over_returns_to_the_old_song(settings, library):
    agent, _, _ = agent_with(
        settings, library, step("make", request="house"), step("make", request="pop"), step("undo")
    )
    chat = Chat()
    agent.turn(chat, "house")
    first = chat.song
    agent.turn(chat, "start over with pop")
    agent.turn(chat, "no, go back")
    assert chat.song == first


def test_undo_goes_back_a_version_and_not_past_the_first(settings, library):
    agent, _, _ = agent_with(
        settings,
        library,
        step("make", request="house"),
        step("change", changes=["faster"]),
        step("undo"),
        step("undo"),
    )
    chat = Chat()
    agent.turn(chat, "house")
    first = chat.song
    agent.turn(chat, "faster")
    assert agent.turn(chat, "go back").text.startswith("Back to the version before")
    assert chat.song == first
    assert "nothing to go back to" in agent.turn(chat, "undo").text


def test_ask_offers_options_and_answer_changes_nothing(settings, library):
    agent, _, tools = agent_with(
        settings,
        library,
        step("ask", "What kind of vibe?", options=["chill lo-fi", "upbeat pop", "dance house"]),
        step("make", request="chill lo-fi"),
        step("answer", "It sounds dark because it is in a minor key."),
    )
    chat = Chat()
    reply = agent.turn(chat, "make me something")
    assert reply.action == "ask" and reply.options == ["chill lo-fi", "upbeat pop", "dance house"]
    assert chat.song is None
    agent.turn(chat, "chill lo-fi")
    song = chat.song
    reply = agent.turn(chat, "why does it sound dark?")
    assert reply.action == "answer" and chat.song == song and len(tools.made) == 1


# --- rules the model cannot break -------------------------------------------------------


def test_nothing_to_change_before_a_song_exists(settings, library):
    agent, _, tools = agent_with(settings, library, step("change", changes=["faster"]))
    chat = Chat()
    reply = agent.turn(chat, "a fast pop song")
    assert reply.action == "make" and tools.made == ["a fast pop song"] and not tools.changed


def test_a_new_genre_is_a_new_song_that_keeps_the_rest(settings, library):
    agent, _, tools = agent_with(
        settings,
        library,
        step("make", request="sad house"),
        step("change", changes=["make it lo-fi"]),
        step("change", changes=["make the house drums busier"]),  # its own genre: a change
    )
    chat = Chat()
    agent.turn(chat, "a sad house track with piano")
    reply = agent.turn(chat, "hmm, make it lo-fi instead, slower")
    assert reply.action == "make"  # also when the old genre is named: "too house, make it lo-fi"
    assert (
        tools.made[1] == "a lo-fi song: a sad track with piano. hmm, make it lo-fi instead, slower"
    )
    agent.turn(chat, "make the house drums busier")
    assert tools.changed and tools.changed[-1][1] == "make the house drums busier"


def test_it_never_asks_twice_in_a_row(settings, library):
    agent, _, tools = agent_with(
        settings, library, step("ask", "Genre?"), step("ask", "Tempo?", options=["slow"])
    )
    chat = Chat()
    agent.turn(chat, "a song")
    reply = agent.turn(chat, "whatever you like")
    assert reply.action == "make" and tools.made == ["a song. whatever you like"]


def test_a_reply_it_cannot_read_falls_back_to_the_message(settings, library):
    agent, _, tools = agent_with(
        settings, library, "not json", "{}", step("make", request="house"), "nope", "nope"
    )
    chat = Chat()
    agent.turn(chat, "lofi beat")  # no song yet: make it
    assert tools.made == ["lofi beat"]
    agent.turn(chat, "house")
    agent.turn(chat, "slower please")  # a song: change it
    assert tools.changed[-1][1] == "slower please"
    assert read_runs(settings.runs_log)[0].issues_by_try[0][0]["stage"] == "schema"


def test_a_message_about_another_song_switches_to_it(settings, library):
    agent, _, tools = agent_with(settings, library, step("change", changes=["faster"]))
    plan = POP
    shown = library.save("bright-lights", plan, {}, settings)["id"]
    chat = Chat()
    agent.turn(chat, "faster", song=shown)
    assert tools.changed == [("bright-lights", "faster")]
    with pytest.raises(KeyError):
        agent.turn(chat, "slower", song="no-such-song")


def test_the_model_sees_recent_history_only(settings, library):
    replies = [step("answer", f"answer {i}") for i in range(10)]
    agent, model, _ = agent_with(settings, library, *replies)
    chat = Chat()
    for i in range(10):
        agent.turn(chat, f"question {i}")
    last = model.sent[-1]
    assert len(last) == 1 + 12  # the system prompt, then the last 12 messages
    assert last[-1] == {"role": "user", "content": "question 9"}


def test_naming_the_old_genre_too_still_starts_a_new_song(settings, library):
    agent, _, tools = agent_with(
        settings, library, step("make", request="house"), step("change", changes=["make it lo-fi"])
    )
    chat = Chat()
    agent.turn(chat, "a house track")
    reply = agent.turn(chat, "still too house. make it lo-fi")
    assert reply.action == "make" and tools.made[1].startswith("a lo-fi song:")


@pytest.mark.parametrize(
    "last_try, error",
    [
        (["the patch changes nothing"], "Unchanged"),
        (["the patch changes nothing", "plan: sections defined but never played: outro"],
         "RuntimeError"),
        (["op 1 (replace /bpm) is outside the target /parts"], "RuntimeError"),
    ],
)  # fmt: skip
def test_a_change_that_changes_nothing_is_told_apart(settings, library, monkeypatch, last_try,
                                                    error):  # fmt: skip
    from staccato.brain import revise as reviser
    from staccato.library import change_song
    from staccato.log import RunRecord

    song = library.save(library.new_id("house"), HOUSE, {}, settings)["id"]
    issues = [[{"stage": "revise", "message": m} for m in last_try]]
    record = RunRecord(kind="revise", prompt="x", model="m", issues_by_try=issues)
    fake = reviser.RevisionResult(HOUSE, None, None, None, record)
    monkeypatch.setattr(reviser, "revise", lambda *a, **k: fake)
    with pytest.raises(RuntimeError) as e:
        change_song(song, "x", settings, library, lambda *a, **k: None)
    assert type(e.value).__name__ == error
