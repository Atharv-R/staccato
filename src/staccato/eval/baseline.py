"""The baseline: songs from templates, with no LLM at all.

It reads the explicit asks with the same request reader the planner uses, guesses the
rest from a few keywords, picks the hand-written example plan for that genre and mode,
and fills in the key, tempo and length. Chords are Roman numerals, so changing the key
transposes the template for free.

If the LLM cannot beat this, the LLM is not earning its place. The baseline should pass
the theory rules (its templates were written to), so the comparison that matters is
what it cannot do: read asks written in words, recognise a described genre, break a
rule on purpose, or write something different each time.
"""

import json
import time
from pathlib import Path

from staccato.brain.prompt import EXAMPLES
from staccato.brain.request import explicit_asks
from staccato.eval.cases import Case
from staccato.log import RunRecord, append_run
from staccato.schema import SongPlan, load_plan
from staccato.verify import verify
from staccato.verify.hard import length_tolerance

NAME = "baseline/template"
GENRE_WORDS = {
    "lofi": ("study", "chill", "jazzy", "rainy", "vinyl", "relax", "beats"),
    "house": ("club", "dj", "four-on-the-floor", "dance", "kick"),
}
MINOR_WORDS = ("sad", "dark", "melanchol", "moody", "lonely", "heartbreak", "tense", "mysterious")


def guess_genre(text: str) -> str:
    words = text.lower()
    for genre, hints in GENRE_WORDS.items():
        if any(h in words for h in hints):
            return genre
    return "pop"


def template_for(genre: str, mode: str | None) -> Path:
    examples = sorted(p for p in EXAMPLES.glob("*.json") if load_plan(p).genre == genre)
    matching = [p for p in examples if load_plan(p).mode == mode]
    return (matching or examples)[0]


def fit_length(data: dict, target: int) -> None:
    """Keep the first and last sections and repeat the middle ones, to get close to `target`
    bars. Too short for an intro and outro? Then only middle sections play."""
    bars = {s["name"]: s["bars"] for s in data["sections"]}
    form = data["form"]
    head, body, tail = (form[:1], form[1:-1], form[-1:]) if len(form) > 2 else ([], form, [])
    filler = min(body, key=bars.__getitem__)  # the shortest middle section fills gaps
    if sum(bars[n] for n in head + tail) + bars[filler] > target + length_tolerance(target):
        head, tail = [], []
    room = target - sum(bars[n] for n in head + tail)
    middle: list[str] = []
    while bars[body[len(middle) % len(body)]] <= room - sum(bars[n] for n in middle):
        middle.append(body[len(middle) % len(body)])
    while abs(room - sum(bars[n] for n in middle) - bars[filler]) < abs(
        room - sum(bars[n] for n in middle)
    ):
        middle.append(filler)
    data["form"] = head + (middle or [filler]) + tail
    played = set(data["form"])
    data["sections"] = [s for s in data["sections"] if s["name"] in played]
    data["deviations"] = [d for d in data.get("deviations", []) if d["section"] in played]


def template_plan(text: str) -> SongPlan:
    asks = explicit_asks(text)
    genre = asks.get("genre") or guess_genre(text)
    mode = asks.get("mode")
    if mode is None and any(w in text.lower() for w in MINOR_WORDS):
        mode = "minor"
    path = template_for(genre, mode)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(
        title=f"{data['title']} (template)",
        genre=genre,
        key=asks.get("key", data["key"]),
        bpm=asks.get("bpm", data["bpm"]),
        request={"text": text, **asks},
    )
    if "length_bars" in asks:
        fit_length(data, asks["length_bars"])
    return SongPlan.model_validate(data)


def run_baseline(cases: list[Case], results: Path, seed: int = 7) -> None:
    """Write one run per case to `results`, replacing what was there: it takes seconds."""
    results.unlink(missing_ok=True)
    for case in cases:
        start = time.perf_counter()
        plan = template_plan(case.text)
        report = verify(plan, seed=seed)
        issues = [
            {"stage": "verify", "rule": i.rule, "tier": i.tier, "where": i.where}
            for i in report.errors
        ]
        record = RunRecord(
            prompt=case.text,
            model=NAME,
            plan=plan.model_dump(mode="json"),
            issues_by_try=[issues],
            passed=report.passed,
            latency_s=round(time.perf_counter() - start, 3),
        )
        append_run(record, results)
