"""The chat agent: a conversation that makes a song, then shapes it, one message at a time.

Each turn the model reads the conversation and the current song, and decides one step,
as JSON constrained to `Step`:

    make     a new song, from everything the person has described that still applies
    change   one or more changes to the current song, each one thing, in their words
    undo     back to the version before the last change
    ask      one short question, with a few answers to click, when there is too little
             to go on
    answer   a reply in plain words: what something is, why the song sounds as it does

Code then carries the step out with the tools that already exist: the planner makes a
song, the reviser makes each change, and every result passes the theory checks before
the person hears it. Code also keeps the agent on the rails, whatever the model says:
there is nothing to change or undo before a song exists, and it never asks two
questions in a row.

A small local model cannot be trusted to call tools in a loop, so the agent picks one
step and code runs it: a constrained choice is the tool call. The reply after a song is
made or changed is written by code from what actually happened, so it never claims a
change that failed.
"""

import re
import time
import uuid
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from staccato import trace
from staccato.brain import planner
from staccato.brain.llm import ChatModel
from staccato.brain.request import GENRES as GENRE_WORDS
from staccato.config import Settings
from staccato.library import Library, Say, Unchanged, change_song, make_song
from staccato.log import RunRecord, append_run, cost_usd
from staccato.schema import SongPlan
from staccato.schema.models import Strict

Action = Literal["make", "change", "undo", "ask", "answer"]
HISTORY = 12  # messages of the conversation the model sees each turn
# Words a change starts with. "make it faster and add a melody" is two changes, because
# what follows "and" starts with one; "drums and bass louder" is one. "Keep" is not
# here: "a saw lead. Keep the rest" is one change with a condition, not two.
VERBS = (
    "make|add|remove|drop|take|change|turn|slow|speed|put|give|use|swap|raise|lower|mute|"
    "unmute|cut|bring|move|double|shorten|lengthen|try|switch|replace|set|"
    "transpose|simplify|brighten|darken|thin|fill|extend|repeat|end|start|open|close"
)
# A polite lead-in may come between the joint and the verb: "…? Also, could you change…",
# ", and please make…".
POLITE = r"(?:(?:also|and|then),?\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please,?\s+)?"
SPLIT = re.compile(
    rf"\s*(?:,\s*and\s+{POLITE}|\s+and\s+(?:then\s+)?{POLITE}|;\s*{POLITE}|"
    rf",\s*(?:then\s+)?|[.!?]\s+{POLITE})(?=(?:{VERBS})\b)",
    re.IGNORECASE,
)
GENRES = {"lofi": "lo-fi", "pop": "pop", "house": "house"}


class Step(Strict):
    """What the agent does with the person's message."""

    action: Action = Field(
        description="make: a new song; change: change the current song; undo: back to the "
        "version before; ask: one short question; answer: reply in words, change nothing"
    )
    request: str = Field(
        "",
        description="make only: the whole song, from everything the person has said that "
        "still applies (genre, mood, key, tempo, length, instruments, melody), in their words",
    )
    changes: list[str] = Field(
        [],
        description="change only: each change the person asked for, one thing each, in "
        'their words: "make it faster and add a melody" is ["make it faster", "add a melody"]',
    )
    message: str = Field(
        description="ask: the question; answer: the reply; make, change, undo: one short "
        "friendly line saying what you are about to do"
    )
    options: list[str] = Field(
        [], max_length=4, description="ask only: 2 to 4 short answers the person can click"
    )


class Message(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    action: Action | None = None  # assistant: the step it took
    song: str | None = None  # assistant: the song this message made or changed
    before: str | None = None  # assistant: the song before it, which undo goes back to
    options: list[str] = []
    failed: list[str] = []  # assistant: what it tried to make or change and could not


class Chat(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    messages: list[Message] = []
    songs: list[str] = []  # every version this chat worked on, in order; undo walks back

    @property
    def song(self) -> str | None:
        return self.songs[-1] if self.songs else None

    def user_texts(self) -> list[str]:
        return [m.text for m in self.messages if m.role == "user"]


ROLE = """\
You are Staccato, a friendly music producer in a chat. The person describes the song
in their head, and you make it, then change it however they ask, until it is theirs.
They may know nothing about music production: talk plainly, and if you use a music
word, say what it means in a few words.

Each message, pick one action:
- make: a new song. Use it for the first description of a song, and when they ask for a
  new one or to start over. `request` must hold everything they have said that still
  applies (genre, mood, key, tempo, length, instruments, a melody), because the
  composer sees only that text.
- change: they want something different in the current song. Split their message into
  separate changes, one thing each, in their words. A different genre is not a change:
  "make it lo-fi", "more like pop", "not lo-fi, something to dance to" is a make, with
  a request that names the new genre and keeps everything else they have asked for.
- undo: they want the version before back ("undo", "go back", "I liked it before").
- ask: only when you cannot make a reasonable first song: no genre, no mood, nothing to
  go on. Ask one short question with 2 to 4 options to click. Never ask twice in a row:
  if they are still vague, make something and say they can change anything.
- answer: questions about the song or about music ("why does it sound sad?", "what is a
  bridge?"). Answer in 2 or 3 sentences from the song below, and suggest a change they
  could ask for.

How to write `message`:
- make, change, undo: one short line, under 15 words ("Making a slow, rainy lo-fi beat.").
  Do not describe the song: the composer decides the details, and you see them after.
- ask: just the question; put the answers to click in `options`, not in the question.
- Plain text only: no markdown, no lists, no bold.

What Staccato can make: lo-fi, pop and house, in any key, 40 to 200 BPM. For another
genre, say so and offer the closest of the three (an answer, with no song made).
A song is a beat (drums, bass and chords) unless they ask for a melody; then put the
word "melody" in the request. Anything in a song can change: tempo, key, the chords of
a section, how full each section plays, the drum and bass patterns, the instruments,
the mix, a melody added or taken out, sections made longer, shorter or moved."""


def describe(plan: SongPlan) -> str:
    """The song, in the compact form the agent reads each turn."""
    seconds = round(plan.total_bars * 4 * 60 / plan.bpm)
    parts = []
    for role in ("drums", "bass", "chords", "melody"):
        part = getattr(plan.parts, role)
        if part is None:
            parts.append(f"{role}: none")
            continue
        how = getattr(part, "pattern", None) or getattr(part, "rhythm", None)
        sound = getattr(part, "instrument", None) or getattr(part, "kit", None)
        parts.append(f"{role}: {', '.join(str(x).replace('_', ' ') for x in (sound, how) if x)}")
    lines = [
        f'"{plan.title}": {GENRES[plan.genre]} in {plan.key} {plan.mode}, {plan.bpm} BPM, '
        f"{plan.total_bars} bars (about {seconds // 60}:{seconds % 60:02d})",
        "Plays as: " + ", ".join(plan.form),
        "Parts: " + "; ".join(parts),
        "Sections:",
    ]
    for s in plan.sections:
        chords = " ".join(c.rn for c in s.chords)
        quiet = f", without {', '.join(s.mute)}" if s.mute else ""
        lines.append(f"- {s.name}: {s.bars} bars, energy {s.energy:g}, chords {chords}{quiet}")
    return "\n".join(lines)


def about(plan: SongPlan) -> str:
    """The song in plain words: genre, key, tempo, length, sections and sounds."""
    seconds = round(plan.total_bars * 4 * 60 / plan.bpm)
    names = []
    for name in plan.form:
        if name not in names:
            names.append(name)
    sounds = []
    for role in ("drums", "bass", "chords"):
        part = getattr(plan.parts, role)
        if part is not None:
            instrument = getattr(part, "instrument", None)
            if role == "chords" and instrument:
                sounds.append(f"{instrument.replace('_', ' ')} chords")
            else:
                sounds.append(role)
    melody = plan.parts.melody
    if melody is not None:
        sounds.append(f"a {melody.instrument.replace('_', ' ')} melody")
    line = (
        f"{GENRES[plan.genre]} in {plan.key} {plan.mode} at {plan.bpm} BPM, about "
        f"{seconds // 60}:{seconds % 60:02d} long ({', '.join(names)}), with {_listed(sounds)}"
    )
    first = next(s for s in plan.sections if s.name == plan.form[0])
    if first.mute:
        line += f"; the {first.name} plays without the {_listed(list(first.mute))}"
    return line


def song_line(plan: SongPlan) -> str:
    """What a new song is, for the person: plain words, no plan fields."""
    line = f"Here's “{plan.title}”: {about(plan)}."
    if plan.parts.melody is None:
        line += " There's no melody yet: say “add a melody” if you'd like one."
    return line + " Tell me anything you'd change."


def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


class Agent:
    """Runs a chat. `make` and `change` are the library's, unless a test swaps them."""

    def __init__(
        self,
        settings: Settings,
        library: Library,
        model: ChatModel | None = None,
        make: Callable[..., dict] = make_song,
        change: Callable[..., dict] = change_song,
    ):
        self.settings = settings
        self.library = library
        self.model = model or planner.model_for(settings)
        self.make, self.change = make, change

    def turn(self, chat: Chat, text: str, say: Say = print, song: str | None = None) -> Message:
        """Answer one message. `song` is the song the person is looking at, if it is not
        the chat's current one: the message is about that song."""
        if song and song != chat.song:
            self.library.find(song)  # KeyError if there is no such song
            chat.songs.append(song)
        chat.messages.append(Message(role="user", text=text))
        record = RunRecord(kind="chat", prompt=text, model=self.model.name)
        start = time.perf_counter()
        try:
            step = self.guard(chat, self.decide(chat, record))
            record.target = step.action
            before = chat.song
            reply = self.act(chat, step, say)
            if reply.action in ("make", "change") and chat.song != before:
                reply.before = before
            record.passed = True
        except Exception as e:
            record.error = str(e) or type(e).__name__
            raise
        finally:
            record.cost_usd = cost_usd(
                record.tokens_in, record.tokens_out, self.settings.prices_per_million
            )
            record.latency_s = round(time.perf_counter() - start, 3)
            append_run(record, self.settings.runs_log)
        chat.messages.append(reply)
        return reply

    # --- deciding ---------------------------------------------------------------------

    def context(self, chat: Chat) -> list[dict]:
        if chat.song:
            plan, _ = self.library.find(chat.song)
            song = f"# The current song\n\n{describe(plan)}"
        else:
            song = "# The current song\n\nNone yet."
        history = [{"role": m.role, "content": m.text} for m in chat.messages[-HISTORY:] if m.text]
        return [{"role": "system", "content": f"{ROLE}\n\n{song}"}, *history]

    def decide(self, chat: Chat, record: RunRecord) -> Step:
        """The model's step, or a safe default if it cannot give a valid one in two tries."""
        messages = self.context(chat)
        schema = Step.model_json_schema()
        for _ in range(2):
            with trace.purpose("agent: decide the step"):
                reply = self.model.complete(messages, schema)
            record.tokens_in += reply.tokens_in
            record.tokens_out += reply.tokens_out
            try:
                return Step.model_validate_json(reply.text)
            except ValidationError as e:
                record.issues_by_try.append([{"stage": "schema", "message": str(e)[:300]}])
                messages = [
                    *messages,
                    {"role": "assistant", "content": reply.text},
                    {"role": "user", "content": f"That was not a valid step: {e}. Reply again."},
                ]
        text = chat.messages[-1].text
        if chat.song:
            return Step(action="change", changes=[text], message="")
        return Step(action="make", request=text, message="")

    def guard(self, chat: Chat, step: Step) -> Step:
        """Rules the model cannot break."""
        described = ". ".join(chat.user_texts())
        if step.action in ("change", "undo") and not chat.song:
            return Step(action="make", request=step.request or described, message=step.message)
        if step.action == "ask" and self._just_asked(chat):
            return Step(action="make", request=step.request or described, message="")
        if step.action == "make" and not step.request.strip():
            return step.model_copy(update={"request": described})
        if step.action == "change" and (genre := self._new_genre(chat, step)):
            return Step(action="make", request=_remake(chat, genre), message=step.message)
        if step.action == "change":
            changes = [c for c in step.changes if c.strip()] or [chat.messages[-1].text]
            split = [part for c in changes for part in split_changes(c)]
            return step.model_copy(update={"changes": split})
        return step

    def _new_genre(self, chat: Chat, step: Step) -> str | None:
        """The genre a change asks for, if it names one other than the song's: a genre
        has its own drum and bass patterns, so that is a new song, not a change."""
        text = " ".join([*step.changes, chat.messages[-1].text])
        named = {g for g, words in GENRE_WORDS.items() if words.search(text)}
        others = named - {self.library.find(chat.song)[0].genre}
        return others.pop() if len(others) == 1 else None  # "too pop, make it lo-fi"

    @staticmethod
    def _just_asked(chat: Chat) -> bool:
        said = [m for m in chat.messages if m.role == "assistant"]
        return bool(said) and said[-1].action == "ask"

    # --- acting -----------------------------------------------------------------------

    def act(self, chat: Chat, step: Step, say: Say) -> Message:
        if step.action == "ask":
            return Message(
                role="assistant", text=plain(step.message), action="ask", options=step.options[:4]
            )
        if step.action == "answer":
            return Message(role="assistant", text=plain(step.message), action="answer")
        if step.action != "undo" and (lead := lead_in(step.message)):
            say(lead)
        if step.action == "undo":
            return self._undo(chat)
        if step.action == "make":
            return self._make(chat, step.request, say)
        return self._change(chat, step.changes, say)

    def _make(self, chat: Chat, request: str, say: Say) -> Message:
        try:
            info = self.make(request, self.settings, self.library, say)
        except RuntimeError as e:
            return Message(
                role="assistant",
                action="make",
                failed=[request],
                text=f"I couldn't make that one: {e}. Try describing it another way, or "
                "name a genre (lo-fi, pop or house) and a mood.",
            )
        chat.songs.append(info["id"])
        plan, _ = self.library.find(info["id"])
        return Message(role="assistant", text=song_line(plan), action="make", song=info["id"])

    def _change(self, chat: Chat, changes: list[str], say: Say) -> Message:
        done = []
        for change in changes:
            try:
                info = self.change(chat.song, change, self.settings, self.library, say)
            except Unchanged:
                plan, _ = self.library.find(chat.song)
                text = _done_text(done) + (
                    f"Nothing changed for “{change}”: as far as I can tell, the song already "
                    f"does that. Right now it's {about(plan)}. Tell me what sounds different "
                    "from what you want, and I'll change that."
                )
                return Message(
                    role="assistant",
                    text=text.strip(),
                    action="change",
                    song=chat.song,
                    failed=[change],
                )
            except RuntimeError:
                text = _done_text(done)
                text += (
                    f"I couldn't “{change}” without breaking the song, so that part is as it "
                    "was. Try saying it another way, or a smaller step."
                )
                return Message(
                    role="assistant",
                    text=text.strip(),
                    action="change",
                    song=chat.song,
                    failed=[change],
                )
            chat.songs.append(info["id"])
            done.append(info["revision"]["message"])
        return Message(
            role="assistant", text=_done_text(done).strip(), action="change", song=chat.song
        )

    def _undo(self, chat: Chat) -> Message:
        """Back to the song as it was before the last message that changed it: all of
        that message's changes go, however many there were."""
        last = next(
            (
                m
                for m in reversed(chat.messages)
                if m.action in ("make", "change") and m.song == chat.song and m.before
            ),
            None,
        )
        if last is None or last.before not in chat.songs:
            return Message(
                role="assistant",
                action="undo",
                song=chat.song,
                text="This is the first version, so there's nothing to go back to.",
            )
        while chat.song != last.before:
            chat.songs.pop()
        plan, _ = self.library.find(chat.song)
        return Message(
            role="assistant",
            action="undo",
            song=chat.song,
            text=f"Back to the version before: “{plan.title}”, {plan.bpm} BPM.",
        )


def _remake(chat: Chat, genre: str) -> str:
    """The request for the song again in another genre: everything the person has said,
    without the other genres' names, so the planner reads the new one clearly."""
    words = [w for g, w in GENRE_WORDS.items() if g != genre]
    said = ". ".join(chat.user_texts())
    for w in words:
        said = w.sub("", said)
    return f"a {GENRES[genre]} song: {' '.join(said.split())}"


def split_changes(text: str) -> list[str]:
    """A change asking for two things, as two changes: the reviser makes one at a time,
    and a model often passes "faster and add a melody" whole."""
    parts = [p.strip(" ,;.?!") for p in SPLIT.split(text) if p.strip(" ,;.?!")]
    return parts if len(parts) > 1 else [text]


def plain(text: str) -> str:
    """The model's text without markdown emphasis, which the chat shows as it is."""
    return re.sub(r"\*\*|__|^#+\s*", "", text, flags=re.MULTILINE).strip()


def lead_in(text: str, limit: int = 140) -> str:
    """The first sentence of what the model says before making or changing a song: a
    longer one tends to promise details the composer has not decided."""
    first = re.split(r"(?<=[.!?])\s|\n", plain(text), maxsplit=1)[0].strip()
    return first if len(first) <= limit else first[: limit - 1].rsplit(" ", 1)[0] + "…"


def _done_text(done: list[str]) -> str:
    if not done:
        return ""
    return " ".join(m if m.endswith(".") else m + "." for m in done) + " "
