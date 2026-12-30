"""The reviser: a change in plain English ("brighter chorus") becomes a small JSON Patch
to the plan, aimed at one target, checked like a new plan.

    write  the model names a target (/sections/2) and the ops that change it
    check  code refuses ops outside the target, applies the patch (the plan must stay
           valid), checks explicit asks ("90 BPM") and runs every rule again
    retry  problems go back to the model, as with the planner

Only problems the revision introduced count: a rule the original plan already broke
is not the reviser's fault. Every revision is logged with its target and the paths it
changed, which is what the revision eval scores.
"""

import re
import time
from dataclasses import dataclass

from pydantic import Field, ValidationError

from staccato import trace
from staccato.brain import planner
from staccato.brain.llm import ChatModel
from staccato.brain.prompt import _genre_menu, _guide, report_problems, schema_problems
from staccato.brain.request import explicit_asks
from staccato.brain.tidy import fit_tune
from staccato.config import Settings
from staccato.log import RunRecord, append_run, cost_usd, timed
from staccato.schema import SongPlan
from staccato.schema.models import PatchOp, Strict
from staccato.schema.patch import changed_paths
from staccato.studio.studio import revise_plan
from staccato.theory import pitch_class
from staccato.verify import Report, verify
from staccato.verify.hard import length_tolerance


class Revision(Strict):
    """What the model replies with."""

    target: str = Field(
        pattern=r"^/.*",
        description="The one part of the plan this changes, as a JSON Pointer, e.g. "
        "/sections/2 or /parts/drums",
    )
    ops: list[PatchOp] = Field(min_length=1, description="JSON Patch ops, all inside target")
    message: str = Field(min_length=1, description="One sentence for the person: what changed")


ROLE = """\
You are Staccato's reviser. You get a song plan (JSON) and one change the person wants.
Reply with a revision: the one `target` the change is about (a JSON Pointer into the
plan), the JSON Patch `ops` that make the change, and a one-sentence `message`.

Rules:
- Change only what the request asks for. Every op path must be inside the target. The
  exceptions: add to /deviations to declare a style rule you break on purpose; and with
  the target /parts/melody, also write each section's tune, mute and melody overrides.
- Paths count list items from 0: /sections/2 is the third entry in `sections`. A section
  is defined once and plays every time `form` names it, so changing it changes every
  time it plays.
- Keep the plan valid: a section's chord beats must still add up to its bars x 4, or
  divide it exactly. Pattern names must come from the genre's menu.
- Prefer the smallest change that does what was asked.

Where things live:
- one section: /sections/N/chords, /sections/N/bars, /sections/N/energy (0-1, how hard
  everything plays), /sections/N/mute (parts that sit out), /sections/N/tune (its
  melody, note by note: degree:beats, bars split by |, each bar 4 beats),
  /sections/N/overrides/drum_pattern, /bass_pattern, /chord_rhythm,
  /sections/N/overrides/fill (the drum fill at its end: none, light, snare, toms, build),
  /sections/N/overrides/melody_octave (-1, 0, 1),
  /sections/N/overrides/melody ("motif" or "hook": which tune plays there)
- one part, everywhere: /parts/drums, /parts/bass, /parts/chords, /parts/melody
  (pattern, instrument, voicing, rhythm, motif, hook (the chorus tune), develop,
  pitch_range, mix)
- the whole song: /bpm, /key, /mode, /form (the order sections play in)
- a melody: a song may have none (just the beat). To add one, target /parts/melody:
  replace /parts/melody (instrument, motif) and add a /sections/N/tune for each section
  where it plays. To drop it, remove /parts/melody; its tunes go with it.

Typical asks: no drums (or chords, bass, melody) in a section = add that part to
/sections/N/mute, leaving its chords as they are; bring it back = take it out of the
mute list; happier or sadder overall = /mode (major or minor): the chords follow by
themselves, so replace /mode alone; brighter = melody up an octave, higher energy,
brighter chords or instrument; bigger = more energy (0.8 or more plays full), a fuller
drum pattern, unmute parts, a fill or build before it; darker or sadder = minor chords,
lower melody; simpler or sparser = mute parts, lower energy (0.4 or less plays sparse);
faster or slower = /bpm; longer or shorter = /sections/N/bars or /form."""


def system_prompt(plan: SongPlan) -> str:
    return (
        f"{ROLE}\n\n# How a plan works\n\n{_guide()}\n\n# Genre menu\n\n{_genre_menu(plan.genre)}"
    )


def request_message(plan: SongPlan, text: str) -> str:
    index = "\n".join(f"/sections/{i} is '{s.name}'" for i, s in enumerate(plan.sections))
    body = plan.model_dump_json(indent=1, exclude_defaults=True)
    return f"The plan:\n{body}\n\nSections by index:\n{index}\n\nChange: {text}"


def feedback_message(problems: list[str]) -> str:
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1))
    return (
        f"The revision has {len(problems)} problem(s):\n{numbered}\n\nReply with the whole "
        "corrected revision (target, ops, message), still a change to the original plan."
    )


def ask_problems(plan: SongPlan, asks: dict) -> list[str]:
    """Explicit asks in the change ("make it 90 BPM") that the revised plan misses."""
    problems = []
    if "bpm" in asks and plan.bpm != asks["bpm"]:
        problems.append(f"the change asks for {asks['bpm']} BPM; the plan has {plan.bpm}")
    if "key" in asks and pitch_class(plan.key) != pitch_class(asks["key"]):
        problems.append(f"the change asks for the key of {asks['key']}; the plan is in {plan.key}")
    if "mode" in asks and plan.mode != asks["mode"]:
        problems.append(f"the change asks for {asks['mode']}; the plan is {plan.mode}")
    if "length_bars" in asks:
        off = plan.total_bars - asks["length_bars"]
        if abs(off) > length_tolerance(asks["length_bars"]):
            problems.append(
                f"the change asks for about {asks['length_bars']} bars; the form plays "
                f"{plan.total_bars}"
            )
    return problems


@dataclass
class Attempt:
    revision: Revision | None
    plan: SongPlan | None
    report: Report | None
    problems: list[str]


TUNE_PATH = re.compile(r"^/sections/(\d+)/tune$")
SECTION_PATH = re.compile(r"^/sections/(\d+)$")


def fit_tune_ops(plan: SongPlan, ops: list[PatchOp]) -> list[PatchOp]:
    """The ops, with each tune they write fixed as the planner's are (typos, note names,
    bars that do not add up), measured against the section it goes in."""
    fixed = []
    for op in ops:
        tune = TUNE_PATH.match(op.path)
        section = SECTION_PATH.match(op.path)
        if tune and isinstance(op.value, str) and int(tune[1]) < len(plan.sections):
            s = plan.sections[int(tune[1])]
            data = {"name": s.name, "bars": s.bars, "tune": op.value}
            fit_tune(data, plan.key, plan.mode)
            op = op.model_copy(update={"value": data["tune"]})
        elif section and isinstance(op.value, dict) and isinstance(op.value.get("tune"), str):
            value = dict(op.value)
            fit_tune(value, plan.key, plan.mode)
            op = op.model_copy(update={"value": value})
        fixed.append(op)
    return fixed


def check_reply(text: str, plan: SongPlan, base: Report, asks: dict, seed: int) -> Attempt:
    try:
        revision = Revision.model_validate_json(text)
    except ValidationError as e:
        return Attempt(None, None, None, schema_problems(e))
    revision = revision.model_copy(update={"ops": fit_tune_ops(plan, revision.ops)})
    try:
        new = revise_plan(plan, revision.ops, revision.target)
    except ValidationError as e:
        return Attempt(revision, None, None, schema_problems(e))
    except ValueError as e:
        return Attempt(revision, None, None, [str(e)])
    report = verify(new, seed=seed)
    before = {(i.rule, i.where) for i in base.errors}
    report.issues = [
        i for i in report.issues if i.status != "error" or (i.rule, i.where) not in before
    ]
    return Attempt(revision, new, report, ask_problems(new, asks) + report_problems(report))


@dataclass
class RevisionResult:
    before: SongPlan
    plan: SongPlan | None  # the revised plan, if a revision passed
    revision: Revision | None
    report: Report | None
    record: RunRecord

    @property
    def passed(self) -> bool:
        return self.record.passed


def revise(
    plan: SongPlan,
    text: str,
    settings: Settings,
    model: ChatModel | None = None,
    progress=None,
) -> RevisionResult:
    """Revise `plan` as `text` asks. `progress(try_number, problems)` after each try."""
    model = model or planner.model_for(settings)
    record = RunRecord(kind="revise", prompt=text, model=model.name)
    start = time.perf_counter()
    base = verify(plan, seed=settings.seed)
    # "16 bars" in a change usually means a section ("make the chorus 16 bars"), not the
    # song, so only tempo, key and mode are checked as explicit asks here.
    asks = {k: v for k, v in explicit_asks(text).items() if k in ("bpm", "key", "mode")}
    messages = [
        {"role": "system", "content": system_prompt(plan)},
        {"role": "user", "content": request_message(plan, text)},
    ]
    schema = Revision.model_json_schema()
    good: Attempt | None = None
    try:
        for n in range(1, settings.max_retries + 2):
            with timed(record, f"try_{n}"), trace.purpose(f"change try {n}"):
                reply = model.complete(messages, schema)
                with trace.span("tool", "apply and check the change", reply.text) as s:
                    attempt = check_reply(reply.text, plan, base, asks, settings.seed)
                    s.output = attempt.problems
            record.tokens_in += reply.tokens_in
            record.tokens_out += reply.tokens_out
            record.issues_by_try.append(
                [{"stage": "revise", "message": p} for p in attempt.problems]
            )
            record.retries = n - 1
            if progress:
                progress(n, attempt.problems)
            if not attempt.problems:
                good = attempt
                break
            messages += [
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": feedback_message(attempt.problems)},
            ]
        if good is not None:
            record.passed = True
            record.target = good.revision.target
            record.plan = good.plan.model_dump(mode="json")
            record.changed = changed_paths(plan.model_dump(mode="json"), record.plan)
    except RuntimeError as e:
        record.error = str(e)
        raise
    except BaseException as e:
        record.error = f"stopped: {type(e).__name__}"
        raise
    finally:
        record.cost_usd = cost_usd(record.tokens_in, record.tokens_out, settings.prices_per_million)
        record.latency_s = round(time.perf_counter() - start, 3)
        append_run(record, settings.runs_log)
    return RevisionResult(
        plan,
        good.plan if good else None,
        good.revision if good else None,
        good.report if good else None,
        record,
    )
