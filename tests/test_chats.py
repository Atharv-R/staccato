"""The conversation eval, with scripted models playing both the agent and the person."""

import json
from pathlib import Path

import pytest
from test_brain import ScriptedModel

from staccato.config import Settings
from staccato.eval.cases import load_cases
from staccato.eval.chats import (
    ChatRun,
    Person,
    Scenario,
    Target,
    Turn,
    converse,
    load_rounds,
    load_scenarios,
    needs,
)
from staccato.eval.report import write_report
from staccato.genres import load_genre
from staccato.schema import load_plan

ROOT = Path(__file__).parent.parent
SCENARIOS = load_scenarios(ROOT / "eval" / "conversations.jsonl")
ROUNDS = load_rounds(ROOT / "eval" / "heldout")
HELD_OUT = ROUNDS[max(ROUNDS)]  # the newest round
HOUSE = load_plan(ROOT / "examples" / "plans" / "good" / "house_a_minor_after_hours.json")


def step(action: str, **fields) -> str:
    return json.dumps({"action": action, "message": "On it.", **fields})


def said(text: str) -> str:
    return json.dumps({"message": text})


@pytest.fixture
def settings(tmp_path):
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl")


class Tools:
    """make gives the house example; change sets the tempo to 124."""

    def make(self, text, settings, library, say):
        return library.save(library.new_id("after-hours"), HOUSE, {}, settings)

    def change(self, song_id, text, settings, library, say):
        plan, _ = library.find(song_id)
        new = plan.model_copy(update={"bpm": 124})
        return library.save(
            library.new_id(f"{song_id}-r1"), new, {"revision": {"message": "Faster."}}, settings
        )


# --- the people ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "people", [SCENARIOS, *ROUNDS.values()], ids=["development", *(f"round{n}" for n in ROUNDS)]
)
def test_every_person_wants_a_song_staccato_can_make(people):
    assert len(people) == 12 and {s.target.genre for s in people} == {"lofi", "pop", "house"}
    for s in people:
        lo, hi = load_genre(s.target.genre).bpm_range
        if s.target.bpm:
            assert lo <= s.target.bpm[0] <= s.target.bpm[1] <= hi, s.id
        if s.target.melody is False:
            assert not s.target.melody_instruments, s.id


def test_every_held_out_person_is_new():
    held = [s for people in ROUNDS.values() for s in people]
    assert all("-h" in s.id for s in held) and all("-c" in s.id for s in SCENARIOS)
    assert len({s.id for s in held}) == len(held)
    openings = [s.opening for s in held] + [s.opening for s in SCENARIOS]
    assert len(set(openings)) == len(openings)


def test_needs_say_what_is_right_and_wrong():
    target = Target(genre="house", mode="minor", bpm=(123, 125), melody=True,
                    chord_instruments=["organ"], intro_without=["bass"])  # fmt: skip
    assert all(not n.met and n.now == "no song yet" for n in needs(target, None))
    found = {n.name: n for n in needs(target, HOUSE)}  # A minor, 122 BPM, organ, no melody
    assert found["genre"].met and found["mode"].met and found["chord sound"].met
    assert not found["tempo"].met and found["tempo"].now == "122 BPM, too slow"
    assert not found["melody"].met and found["melody"].want == "a melody on top"
    intro = next(s for s in HOUSE.sections if s.name == HOUSE.form[0])
    assert found["intro"].met == ("bass" in intro.mute)


def test_the_person_is_told_what_is_wrong_not_the_plan():
    person = Person(ScriptedModel())
    scenario = SCENARIOS[0]
    from staccato.agent import Chat, Message

    chat = Chat(messages=[Message(role="user", text=scenario.opening)])
    system, talk = person.prompt(scenario, needs(scenario.target, HOUSE), chat)
    assert scenario.persona in system["content"]
    assert "Still wrong in the song (ask about these):" in system["content"]
    assert "Already right (do not ask about these):\n- a lo-fi song" not in system["content"]
    assert '"parts"' not in system["content"]  # never the plan itself
    assert talk["content"].startswith("The conversation so far:\nYou: need something chill")


def test_a_person_who_says_nothing_asks_for_what_is_wrong():
    person = Person(ScriptedModel(said("")))
    found = needs(Target(genre="house", bpm=(123, 125)), HOUSE)
    from staccato.agent import Chat

    assert person.next_message(SCENARIOS[0], found, Chat()) == "I'd like a tempo of 123 to 125 BPM."


# --- a conversation --------------------------------------------------------------------------


def scenario(**target) -> Scenario:
    return Scenario(id="house-c99", persona="a tester", opening="dark house", vague=False,
                    target=Target(genre="house", **target))  # fmt: skip


def test_a_conversation_that_gets_there(settings):
    tools = Tools()
    agent = ScriptedModel(step("make", request="dark house"), step("change", changes=["faster"]))
    person = Person(ScriptedModel(said("a bit faster please")))
    run = converse(scenario(bpm=(123, 125)), settings, person, agent,
                   make=tools.make, change=tools.change, say=lambda _: None)  # fmt: skip
    assert run.success and [t.action for t in run.turns] == ["make", "change"]
    assert run.turns[0].wrong == ["tempo"] and run.turns[1].wrong == []
    assert run.turns[1].said == "a bit faster please"


def test_a_conversation_that_runs_out_of_turns(settings):
    tools = Tools()
    agent = ScriptedModel(step("make", request="x"), *[step("answer")] * 3)
    person = Person(ScriptedModel(*[said("add a melody")] * 3))
    run = converse(scenario(melody=True), settings, person, agent, max_turns=3,
                   make=tools.make, change=tools.change, say=lambda _: None)  # fmt: skip
    assert not run.success and len(run.turns) == 3 and run.turns[-1].wrong == ["melody"]


def test_a_failing_person_ends_only_that_conversation(settings):
    tools = Tools()
    agent = ScriptedModel(step("make", request="x"))
    person = Person(ScriptedModel(RuntimeError("took longer than 300s")))
    run = converse(scenario(bpm=(123, 125)), settings, person, agent,
                   make=tools.make, change=tools.change, say=lambda _: None)  # fmt: skip
    assert not run.success and len(run.turns) == 1 and "the person" in run.error


def test_an_unreachable_model_ends_the_conversation_with_the_error(settings):
    agent = ScriptedModel(RuntimeError("Ollama is not running"))
    run = converse(scenario(), settings, Person(ScriptedModel()), agent, say=lambda _: None)
    assert not run.success and "Ollama is not running" in run.error


def test_questions_failures_and_regressions_are_counted():
    run = ChatRun(id="x", model="m", user_model="u", turns=[
        Turn(said="a", action="ask", reply="?", seconds=1),
        Turn(said="b", action="make", reply="", right=["genre", "tempo"], wrong=["melody"],
             seconds=1),
        Turn(said="c", action="change", reply="", failed=["add a melody"], right=["genre"],
             wrong=["tempo", "melody"], seconds=1),
        Turn(said="d", action="answer", reply="", right=["genre"], wrong=["tempo", "melody"],
             seconds=1),
    ])  # fmt: skip
    assert run.questions == 1 and run.failures == 1 and run.regressions() == 1


# --- the report ------------------------------------------------------------------------------


def test_the_report_has_a_conversations_section(tmp_path):
    folder = tmp_path / "results" / "chats"
    folder.mkdir(parents=True)
    runs = [
        ChatRun(id=SCENARIOS[0].id, model="m", user_model="m", success=True,
                turns=[Turn(said="hi", action="make", reply="", right=["genre"], seconds=30)]),
        ChatRun(id=SCENARIOS[2].id, model="m", user_model="m",
                turns=[Turn(said="hi", action="ask", reply="", wrong=["genre"], seconds=5)]),
    ]  # fmt: skip
    (folder / "fake_model.jsonl").write_text("\n".join(r.model_dump_json() for r in runs) + "\n")
    out = tmp_path / "RESULTS.md"
    cases = load_cases(ROOT / "eval" / "prompts.jsonl")
    write_report(cases, tmp_path / "results", out, scenarios=SCENARIOS)
    text = out.read_text()
    assert "## Conversations" in text and "| `fake_model` | 2/12 | **50%** |" in text
    assert "- lofi-c03, “make me something”: still wrong after 1 turns: genre" in text


def test_each_round_gets_a_section_and_only_the_newest_is_quoted(tmp_path):
    first, second = ROUNDS[1], ROUNDS[1][:6]  # any two lists of people will do
    turn = Turn(said="hi", action="make", reply="", right=["genre"], seconds=30)
    for n, people in ((1, first), (2, second)):
        folder = tmp_path / "results" / "chats_heldout" / f"round{n}"
        folder.mkdir(parents=True)
        run = ChatRun(id=people[0].id, model="m", user_model="m", success=True, turns=[turn])
        (folder / "fake_model.jsonl").write_text(run.model_dump_json() + "\n")
    out = tmp_path / "RESULTS.md"
    cases = load_cases(ROOT / "eval" / "prompts.jsonl")
    write_report(cases, tmp_path / "results", out, held_out={1: first, 2: second})
    text = out.read_text()
    newest, spent = text.index("held out (round 2)"), text.index("held out (round 1)")
    assert newest < spent and "| `fake_model` | 1/6 | **100%** |" in text
    assert text.count("the score to quote") == 1 and "they are spent" in text[spent:]
    assert "## Conversations\n" not in text  # no development runs here
