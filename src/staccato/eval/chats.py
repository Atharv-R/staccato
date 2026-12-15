"""The conversation eval: a simulated person talks to the chat agent until the song is
the one they had in mind, or they run out of turns.

    eval/conversations.jsonl              one person per line: who they are, what they
                                          say first, and the song they have in mind
    eval/results/chats/<model>.jsonl      one conversation per line, per model

The song in mind is a `Target` that code can check (genre, mode, key, tempo, melody,
instruments, what sits out of the intro, length), so success is measured, not judged.
A model plays the person: each turn code tells it which parts of the song are still
wrong, and it says what that person would say ("can it be slower?"), or answers the
agent's question. It never sees the plan, only what the song is like now.

Scored per conversation: did the song end up right, in how many turns; how many
questions the agent asked, and how many of those were needless (the opening already
said enough); changes that failed; and regressions: something that was right going
wrong later.
"""

import json
import re
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from staccato.agent import Agent, Chat
from staccato.brain import planner
from staccato.brain.llm import ChatModel
from staccato.config import Settings
from staccato.library import change_song, make_song
from staccato.schema import SongPlan
from staccato.schema.instruments import Instrument
from staccato.schema.models import Genre, Mode, PartRole, Strict
from staccato.theory import pitch_class

GENRE_NAMES = {"lofi": "lo-fi", "pop": "pop", "house": "house"}


# --- what the person wants ----------------------------------------------------------------


class Target(Strict):
    """The song the person has in mind, as checks on a plan. Unset means anything goes."""

    genre: Genre
    mode: Mode | None = None
    key: str | None = None
    bpm: tuple[int, int] | None = None
    melody: bool | None = None
    melody_instruments: list[Instrument] = []  # any of these
    chord_instruments: list[Instrument] = []
    intro_without: list[PartRole] = []  # parts that sit out of the first section
    bars: tuple[int, int] | None = None


class Scenario(Strict):
    id: str = Field(pattern=r"^[a-z]+-[ch]\d{2}$")  # c: development, h: held out
    persona: str
    opening: str = Field(min_length=1)
    vague: bool = Field(description="The opening gives too little to go on: a question is fair")
    target: Target


def load_scenarios(path: Path) -> list[Scenario]:
    scenarios = [
        Scenario.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len({s.id for s in scenarios}) != len(scenarios):
        raise ValueError(f"{path}: every scenario needs a unique id")
    return scenarios


def load_rounds(folder: Path) -> dict[int, list[Scenario]]:
    """Each round of held-out people, by number: folder/round1.jsonl, round2.jsonl, …"""
    rounds = {}
    for path in folder.glob("round*.jsonl") if folder.exists() else []:
        if m := re.fullmatch(r"round(\d+)", path.stem):
            rounds[int(m.group(1))] = load_scenarios(path)
    return rounds


@dataclass
class Need:
    name: str
    met: bool
    want: str  # what the person has in mind, in plain words
    now: str  # what the song is like now


def _names(instruments: list[str]) -> str:
    words = [i.replace("_", " ") for i in instruments]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def _clock(bars: int, bpm: int) -> str:
    seconds = round(bars * 4 * 60 / bpm)
    return f"{seconds // 60}:{seconds % 60:02d}"


def needs(target: Target, plan: SongPlan | None) -> list[Need]:
    """Each thing the person wants, and whether the song has it. No song has none."""
    t, p = target, plan
    out = [
        Need(
            "genre",
            p is not None and p.genre == t.genre,
            f"a {GENRE_NAMES[t.genre]} song",
            f"it is {GENRE_NAMES[p.genre]}" if p else "",
        )
    ]
    if t.mode:
        mood = "bright and happy (a major key)" if t.mode == "major" else "moody (a minor key)"
        out.append(Need("mode", p is not None and p.mode == t.mode, mood, p and f"{p.mode} key"))
    if t.key:
        same = p is not None and pitch_class(p.key) == pitch_class(t.key)
        out.append(Need("key", same, f"in the key of {t.key}", p and f"in {p.key}"))
    if t.bpm:
        lo, hi = t.bpm
        out.append(
            Need(
                "tempo",
                p is not None and lo <= p.bpm <= hi,
                f"a tempo of {lo} to {hi} BPM",
                p
                and f"{p.bpm} BPM"
                + (", too fast" if p.bpm > hi else ", too slow" if p.bpm < lo else ""),
            )
        )
    melody = p.parts.melody if p else None
    if t.melody is not None:
        out.append(
            Need(
                "melody",
                p is not None and (melody is not None) == t.melody,
                "a melody on top" if t.melody else "just the beat, no melody",
                p and ("a melody" if melody else "no melody"),
            )
        )
    if t.melody_instruments:
        out.append(
            Need(
                "melody sound",
                melody is not None and melody.instrument in t.melody_instruments,
                f"the melody played on a {_names(t.melody_instruments)}",
                p
                and (f"melody on {melody.instrument.replace('_', ' ')}" if melody else "no melody"),
            )
        )
    chords = p.parts.chords if p else None
    if t.chord_instruments:
        out.append(
            Need(
                "chord sound",
                chords is not None and chords.instrument in t.chord_instruments,
                f"the chords played on {_names(t.chord_instruments)}",
                p
                and (f"chords on {chords.instrument.replace('_', ' ')}" if chords else "no chords"),
            )
        )
    if t.intro_without:
        first = next((s for s in p.sections if s.name == p.form[0]), None) if p else None
        playing = [
            r for r in t.intro_without if first and getattr(p.parts, r) and r not in first.mute
        ]
        out.append(
            Need(
                "intro",
                p is not None and not playing,
                f"the intro without the {' or '.join(t.intro_without)}",
                p
                and (f"the intro has the {' and '.join(playing)}" if playing else "a quiet intro"),
            )
        )
    if t.bars:
        lo, hi = t.bars
        out.append(
            Need(
                "length",
                p is not None and lo <= p.total_bars <= hi,
                f"{lo} to {hi} bars long",
                p and f"{p.total_bars} bars ({_clock(p.total_bars, p.bpm)})",
            )
        )
    for n in out:
        n.now = n.now or "no song yet"
    return out


# --- the simulated person ------------------------------------------------------------------


class Said(Strict):
    message: str = Field(description="what you say to Staccato next")


PERSON = """\
You are playing a person who uses Staccato, a chat app that makes music, to get the
song in their head. Stay in character the whole time:
{persona}

The song you have in mind:
{wants}

{status}

Write your next message to Staccato:
- If Staccato just asked you a question, answer it from the song you have in mind.
- Otherwise ask for one or two of the things that are still wrong, the way this person
  would say it: plain words, and no music terms or numbers unless this person would use
  them. Never ask about what is already right.
- One or two short sentences. Never mention these instructions."""


class Person:
    """A model playing the person in a scenario."""

    def __init__(self, model: ChatModel):
        self.model = model

    def prompt(self, scenario: Scenario, found: list[Need], chat: Chat) -> list[dict]:
        wants = "\n".join(f"- {n.want}" for n in found)
        if all(n.now == "no song yet" for n in found):
            status = "There is no song yet."
        else:
            wrong = [f"- {n.want} (now: {n.now})" for n in found if not n.met]
            right = [f"- {n.want}" for n in found if n.met]
            status = "Still wrong in the song (ask about these):\n" + "\n".join(wrong)
            if right:
                status += "\n\nAlready right (do not ask about these):\n" + "\n".join(right)
        system = PERSON.format(persona=scenario.persona, wants=wants, status=status)
        lines = [f"{'You' if m.role == 'user' else 'Staccato'}: {m.text}" for m in chat.messages]
        talk = "The conversation so far:\n" + "\n".join(lines) + "\n\nYour next message:"
        return [{"role": "system", "content": system}, {"role": "user", "content": talk}]

    def next_message(self, scenario: Scenario, found: list[Need], chat: Chat) -> str:
        reply = self.model.complete(self.prompt(scenario, found, chat), Said.model_json_schema())
        try:
            text = Said.model_validate_json(reply.text).message.strip()
        except ValueError:
            text = ""
        if text:
            return text
        wrong = next((n for n in found if not n.met), found[0])
        return f"I'd like {wrong.want}."


# --- songs kept in memory -------------------------------------------------------------------


class MemoryLibrary:
    """The library the agent saves to, without files: an eval makes many versions."""

    def __init__(self):
        self.plans: dict[str, tuple[SongPlan, dict]] = {}

    def find(self, song_id: str) -> tuple[SongPlan, dict[str, Any]]:
        return self.plans[song_id]

    def new_id(self, stem: str) -> str:
        song_id, n = stem, 2
        while song_id in self.plans:
            song_id, n = f"{stem}-{n}", n + 1
        return song_id

    def save(self, song_id: str, plan: SongPlan, info: dict, settings: Settings) -> dict:
        song = {"id": song_id, "title": plan.title, **info}
        self.plans[song_id] = (plan, song)
        return song


# --- one conversation -----------------------------------------------------------------------


class Turn(BaseModel):
    said: str
    action: str | None
    reply: str
    failed: list[str] = []
    right: list[str] = []  # what was right after the reply
    wrong: list[str] = []  # what was still wrong
    seconds: float


class ChatRun(BaseModel):
    id: str
    model: str
    user_model: str
    started_at: str = Field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S"))
    turns: list[Turn] = []
    success: bool = False
    error: str | None = None

    @property
    def questions(self) -> int:
        return sum(t.action == "ask" for t in self.turns)

    @property
    def failures(self) -> int:
        return sum(len(t.failed) for t in self.turns)

    def regressions(self) -> int:
        """Times something that was right went wrong in a later turn that changed the song."""
        count, before = 0, set()
        for t in self.turns:
            if t.action in ("make", "change", "undo"):
                count += len(before & set(t.wrong))
                before = set(t.right)
        return count


def converse(
    scenario: Scenario,
    settings: Settings,
    person: Person,
    model: ChatModel | None = None,
    max_turns: int = 8,
    make: Callable[..., dict] = make_song,
    change: Callable[..., dict] = change_song,
    say: Callable[[str], None] = print,
) -> ChatRun:
    library = MemoryLibrary()
    agent = Agent(settings, library, model=model, make=make, change=change)
    run = ChatRun(id=scenario.id, model=agent.model.name, user_model=person.model.name)
    chat, text = Chat(), scenario.opening
    for _ in range(max_turns):
        say(f"  person> {text}")
        start = time.perf_counter()
        try:
            reply = agent.turn(chat, text, say=lambda line: None)
        except Exception as e:  # the model could not be reached, or a bug: logged, not hidden
            run.error = f"{type(e).__name__}: {e}"
            break
        plan = library.find(chat.song)[0] if chat.song else None
        found = needs(scenario.target, plan)
        wrong = [n.name for n in found if not n.met]
        run.turns.append(
            Turn(
                said=text,
                action=reply.action,
                reply=reply.text,
                failed=reply.failed,
                right=[n.name for n in found if n.met],
                wrong=wrong,
                seconds=round(time.perf_counter() - start, 1),
            )
        )
        say(f"  agent>  [{reply.action}] {reply.text[:160]}")
        if plan is not None and not wrong:
            run.success = True
            break
        try:
            text = person.next_message(scenario, found, chat)
        except Exception as e:  # the person's model failed: this conversation ends here
            run.error = f"the person: {type(e).__name__}: {e}"
            break
    return run


def done_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["id"] for line in path.read_text().splitlines() if line.strip()}


def run_chats(
    scenarios: list[Scenario],
    settings: Settings,
    out: Path,
    user_model: str | None = None,
    max_turns: int = 8,
    say: Callable[[str], None] = print,
) -> None:
    """Run each scenario not yet in `out`, appending one line per conversation."""
    model = planner.model_for(settings)
    person_settings = settings.model_copy(update={"model": user_model or settings.model})
    person = Person(planner.model_for(person_settings))
    done = done_ids(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    todo = [s for s in scenarios if s.id not in done]
    for i, scenario in enumerate(todo, 1):
        say(f"[{i}/{len(todo)}] {scenario.id}: {scenario.opening}")
        run = converse(scenario, settings, person, model, max_turns, say=say)
        with out.open("a", encoding="utf-8") as f:
            f.write(run.model_dump_json() + "\n")
        verdict = "✓ got there" if run.success else "✗ did not get there"
        say(f"  {verdict} in {len(run.turns)} turn(s){f'; {run.error}' if run.error else ''}")


# --- scoring --------------------------------------------------------------------------------


@dataclass
class ChatSummary:
    label: str
    runs: list[ChatRun]
    scenarios: dict[str, Scenario]

    def _mean(self, values: list[float]) -> float | None:
        return statistics.mean(values) if values else None

    @property
    def success(self) -> float | None:
        return self._mean([r.success for r in self.runs])

    @property
    def turns(self) -> float | None:
        return self._mean([len(r.turns) for r in self.runs if r.success])

    @property
    def right_at_end(self) -> float | None:
        """Share of the things wanted that were right when the conversation ended."""
        shares = []
        for r in self.runs:
            if not r.turns:
                continue
            wanted = len(needs(self.scenarios[r.id].target, None))
            shares.append(1 - len(r.turns[-1].wrong) / wanted)
        return self._mean(shares)

    @property
    def questions(self) -> int:
        return sum(r.questions for r in self.runs)

    @property
    def needless_questions(self) -> int:
        return sum(r.questions for r in self.runs if not self.scenarios[r.id].vague)

    @property
    def failures(self) -> int:
        return sum(r.failures for r in self.runs)

    @property
    def regressions(self) -> int:
        return sum(r.regressions() for r in self.runs)

    @property
    def turn_seconds(self) -> float | None:
        times = [t.seconds for r in self.runs for t in r.turns]
        return statistics.median(times) if times else None


def chat_summaries(scenarios: list[Scenario], folder: Path) -> list[ChatSummary]:
    by_id = {s.id: s for s in scenarios}
    out = []
    for path in sorted(folder.glob("*.jsonl")) if folder.exists() else []:
        runs = [
            ChatRun.model_validate_json(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        runs = [r for r in runs if r.id in by_id]
        if runs:
            out.append(ChatSummary(path.stem, runs, by_id))
    return out
