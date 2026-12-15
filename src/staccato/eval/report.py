"""Write eval/RESULTS.md from every results file: one row per model, plus the baseline."""

from collections import Counter
from pathlib import Path

from staccato.eval.cases import Case
from staccato.eval.chats import ChatSummary, Scenario, chat_summaries
from staccato.eval.listen import Listener, sign_test
from staccato.eval.revisions import (
    RevisionCase,
    RevisionSummary,
    score_revisions,
)
from staccato.eval.runner import label_for
from staccato.eval.score import Summary, score_all
from staccato.log import read_runs

KINDS = {
    "words": "asks in words",
    "described": "genre described",
    "breaks": "rule to break",
    "unusual": "unusual ask",
}


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _num(x: float | None, fmt: str = "{:.1f}") -> str:
    return "–" if x is None else fmt.format(x)


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def run_name(model: str, path: Path) -> str:
    """The model, and the run's label if it has one: ollama_qwen3.5_9b-no_code_fixes.jsonl
    is "ollama/qwen3.5:9b (no code fixes)"."""
    stem, base = path.stem, label_for(model)
    if stem.startswith(base) and stem != base:
        return f"{model} ({stem.removeprefix(base).strip('-_').replace('_', ' ')})"
    return model


def summaries(cases: list[Case], results_dir: Path, seed: int = 7) -> list[Summary]:
    out = []
    for path in sorted(Path(results_dir).glob("*.jsonl")):
        records = read_runs(path)
        if records:
            name = run_name(records[0].model, path)
            out.append(Summary(name, score_all(cases, records, seed), len(cases)))
    # the baseline last, as the line to beat
    return sorted(out, key=lambda s: (s.name.startswith("baseline/"), s.name))


def revision_summaries(cases: list[RevisionCase], folder: Path) -> list[RevisionSummary]:
    out = []
    for path in sorted(Path(folder).glob("*.jsonl")):
        records = read_runs(path)
        if records:
            out.append(
                RevisionSummary(
                    run_name(records[0].model, path), score_revisions(cases, records), len(cases)
                )
            )
    return out


def render_revisions(cases: list[RevisionCase], sums: list[RevisionSummary]) -> list[str]:
    lines = [
        "## Revisions",
        "",
        f"{len(cases)} plain-English changes to the example plans, in `eval/revisions.jsonl`. "
        "A change succeeds when it passes every check, touches nothing outside the paths "
        "the case allows, and does what the case checks for (a value set, a part muted, a "
        'number up or down; subjective asks like "brighter" are checked on scope alone).',
        "",
    ]
    lines += _table(
        ["", "Changes run", "**Success**", "Passes checks", "Stays in scope",
         "Does what was asked", "Target named right", "Mean tries", "Median s", "p90 s"],
        [
            [
                f"`{s.name}`",
                f"{len(s.scores)}/{s.total_cases}",
                f"**{_pct(s.rate(lambda x: x.success))}**",
                _pct(s.rate(lambda x: x.passed)),
                _pct(s.rate(lambda x: x.precise)),
                _pct(s.rate(lambda x: x.done)),
                _pct(s.rate(lambda x: x.target_right)),
                _num(s.mean_tries),
                _num(s.latency(0.5), "{:.0f}"),
                _num(s.latency(0.9), "{:.0f}"),
            ]
            for s in sums
        ],
    )  # fmt: skip
    for s in sums:
        missed = [x for x in s.scores if not x.success]
        lines += ["", f"### Revision misses, `{s.name}`: {len(missed)} of {len(s.scores)}", ""]
        lines += [f"- {x.case.id}, “{x.case.text}”: {'; '.join(x.misses)}" for x in missed]
    return lines + [""]


DEVELOPMENT = (
    "The agent was improved while watching these {n} conversations, so this is a "
    "development score: people it has never met would likely do somewhat worse."
)
HELD_OUT = (
    "These {n} people were written before the agent's latest changes were tried, and each "
    "conversation was run once: nothing in the agent was changed after seeing them. This "
    "is the score to quote."
)
SPENT = (
    "These {n} people were held out and run once, then their failures were read and the "
    "agent was changed to fix them, so they are spent: a later round measures those "
    "changes on people the agent has never met."
)


def render_chats(
    scenarios: list[Scenario],
    sums: list[ChatSummary],
    title: str = "Conversations",
    source: str = "eval/conversations.jsonl",
    note: str = DEVELOPMENT,
) -> list[str]:
    vague = sum(s.vague for s in scenarios)
    lines = [
        f"## {title}",
        "",
        f"{len(scenarios)} people in `{source}` ({vague} with a vague opening), "
        "each with a song in mind that code can check (genre, mode, key, tempo, melody, "
        "instruments, the intro, length). A model plays the person: it says the opening, "
        "then, each turn, asks for what is still wrong in its own words, or answers the "
        "agent's question. A conversation **gets there** when everything is right, within "
        "8 turns. A question is needless when the opening already said enough; a "
        "regression is something right going wrong in a later turn. "
        + note.format(n=len(scenarios)),
        "",
    ]
    lines += _table(
        ["", "Conversations", "**Got there**", "Turns, when it did", "Right at the end",
         "Questions (needless)", "Failed changes", "Regressions", "Median s per turn"],
        [
            [
                f"`{s.label}`",
                f"{len(s.runs)}/{len(scenarios)}",
                f"**{_pct(s.success)}**",
                _num(s.turns),
                _pct(s.right_at_end),
                f"{s.questions} ({s.needless_questions})",
                str(s.failures),
                str(s.regressions),
                _num(s.turn_seconds, "{:.0f}"),
            ]
            for s in sums
        ],
    )  # fmt: skip
    for s in sums:
        lines += ["", f"### Each conversation, `{s.label}`", ""]
        for r in s.runs:
            end = r.turns[-1] if r.turns else None
            if r.success:
                how = f"got there in {len(r.turns)} turn(s)"
            elif r.error:
                how = f"stopped: {r.error}"
            else:
                wrong = ", ".join(end.wrong) if end else "–"
                how = f"still wrong after {len(r.turns)} turns: {wrong}"
            lines.append(f"- {r.id}, “{s.scenarios[r.id].opening}”: {how}")
    return lines + [""]


def render(cases: list[Case], sums: list[Summary]) -> str:
    kinds = Counter(c.kind for c in cases if c.level == "hard")
    genres = sorted({c.genre for c in cases})
    easy = sum(1 for c in cases if c.level == "easy")
    hard_parts = ", ".join(f"{n} {KINDS[k]}" for k, n in kinds.items())
    lines = [
        "# Eval results",
        "",
        "Generated by `uv run staccato eval report` from the runs in `eval/results/`; "
        "do not edit by hand.",
        "",
        f"{len(cases)} prompts in `eval/prompts.jsonl`: {easy} easy (genre, key and tempo "
        f"stated plainly) and {len(cases) - easy} hard ({hard_parts}).",
        "",
        "## Headline",
        "",
    ]
    lines += _table(
        [
            "",
            "Prompts run",
            "**Success**",
            "Passes every rule",
            "First try (no retries)",
            "Without repair",
            "Fixed by code",
            "Request honoured",
            "Rule breaks done",
            "Mean tries",
            "Median s",
            "p90 s",
            "Tokens per song",
            "Cost per song",
            "Variety",
        ],
        [
            [
                f"`{s.name}`",
                f"{s.ran}/{s.total_cases}",
                f"**{_pct(s.success)}**",
                _pct(s.passed),
                _pct(s.first_try),
                _pct(s.without_repair),
                _pct(s.fixed_by_code),
                _pct(s.honoured),
                _pct(s.breaks),
                _num(s.mean_tries),
                _num(s.latency(0.5), "{:.0f}"),
                _num(s.latency(0.9), "{:.0f}"),
                _num(s.tokens, "{:,.0f}"),
                _num(s.cost, "${:.4f}"),
                _num(s.variety, "{:.2f}"),
            ]
            for s in sums
        ],
    )

    lines += ["", "## Success by genre and by kind of prompt", ""]
    columns = [(g, lambda c, g=g: c.genre == g) for g in genres]
    columns += [("easy", lambda c: c.level == "easy")]
    columns += [(KINDS[k], lambda c, k=k: c.kind == k) for k in KINDS if kinds[k]]
    rows = []
    for s in sums:
        row = [f"`{s.name}`"]
        for _, belongs in columns:
            group = [x for x in s.scores if belongs(x.case)]
            row.append(_pct(s.rate(lambda x: x.success, group)) if group else "–")
        rows.append(row)
    lines += _table([""] + [name for name, _ in columns], rows)

    lines += [
        "",
        "## What the first try gets wrong",
        "",
        "Prompts whose first try broke each rule. `json` and `schema` mean the reply was not",
        "a well-formed plan; the rest are the verifiers' rules.",
        "",
    ]
    problems = sorted({p for s in sums for p in s.rule_counts}, key=lambda p: (p != "json", p))
    if problems:
        lines += _table(
            ["", *(f"`{s.name}`" for s in sums)],
            [[p, *(str(s.rule_counts.get(p, 0)) for s in sums)] for p in problems],
        )
    else:
        lines += ["Nothing: every first try passed."]

    lines += ["", "## Misses", ""]
    for s in sums:
        missed = [x for x in s.scores if not x.success]
        lines += [f"### `{s.name}`: {len(missed)} of {s.ran}", ""]
        lines += [f"- {x.case.id}, “{x.case.text}”: {'; '.join(x.misses)}" for x in missed]
        lines += [""]

    lines += [
        "## How it is measured",
        "",
        "- **Success**: the plan passes every rule *and* has the genre, key, mode, tempo and "
        "length the prompt asked for (key by pitch, length within 10% or 4 bars), *and* "
        "breaks, and declares, every rule the prompt asked to break. Expectations are written "
        "by hand in `eval/prompts.jsonl`, not read by the planner's own request reader.",
        "- **First try**: the first try gets the same input whether or not retries are on, so "
        "this column is the no-retry ablation. *Without repair* adds the retries; *Passes "
        "every rule* adds the verifiers' automatic fixes.",
        "- **Fixed by code**: runs where code fixed the plan's bookkeeping before checking it "
        "(a section defined twice; chords that do not fit their bars). The plan still had to "
        "pass every rule afterwards.",
        "- **Rule breaks done**: of the prompts that ask to break a rule, the share whose plan "
        "really breaks it and declares it (the verifier accepts it as deliberate).",
        "- **Variety**: distinct chord progressions per passing plan. 1.00 means no two songs "
        "share their chords.",
        "- **Time**: request to checked plan, one prompt at a time; local models on local "
        "hardware.",
        "- **Baseline**: `baseline/template` uses no LLM. It reads the explicit asks with the "
        "same request reader, picks a hand-written example plan for the genre and mode, and "
        "fills in key, tempo and length.",
        "",
    ]
    return "\n".join(lines)


def render_listeners(listeners: list[Listener]) -> list[str]:
    """The blind listening test: the model's note-by-note tunes against the code's
    developed motif, outside listeners and the author kept apart."""
    lines = [
        "## Blind listening test",
        "",
        "Each song plays twice with the same drums, bass and chords. Only the melody differs: "
        "one is the tune the model wrote note by note, the other is the code's developed "
        "motif. Listeners don't know which is which, and each gets their own song order and "
        "A/B sides (`uv run staccato eval listen`, and online with the gallery). The p value "
        "is a two-sided sign test over every pick that wasn't a tie. It treats each pick as "
        "independent, which overstates the certainty when a few people judge many songs.",
        "",
    ]
    for set_ in dict.fromkeys(x.set for x in listeners):
        group = [x for x in listeners if x.set == set_]
        rows = []
        for label, people in (
            ("Outside listeners", [x for x in group if not x.author]),
            ("The author", [x for x in group if x.author]),
        ):
            if not people:
                continue
            model = sum(x.model for x in people)
            code = sum(x.code for x in people)
            same = sum(x.same for x in people)
            rows.append([label, str(len(people)), f"**{model}**", str(code), str(same),
                         f"{sign_test(model, code):.3f}"])  # fmt: skip
        lines += [f"Song set `{set_}`:", ""] if len(listeners) != len(group) else []
        lines += _table(
            ["", "Listeners", "Model's melody preferred", "Code's melody preferred",
             "About the same", "p"],
            rows,
        )  # fmt: skip
        lines.append("")
    return lines


def write_report(
    cases: list[Case],
    results_dir: Path,
    out: Path,
    seed: int = 7,
    revision_cases: list[RevisionCase] | None = None,
    scenarios: list[Scenario] | None = None,
    held_out: dict[int, list[Scenario]] | None = None,
    listeners: list[Listener] | None = None,
) -> list[Summary]:
    """`held_out` maps each round of held-out people to them; the newest round is the
    score to quote, and the ones before it are spent."""
    sums = summaries(cases, results_dir, seed)
    text = render(cases, sums)
    extra: list[str] = []
    if revision_cases:
        revisions = revision_summaries(revision_cases, Path(results_dir) / "revisions")
        if revisions:
            extra += render_revisions(revision_cases, revisions)
    if scenarios:
        chats = chat_summaries(scenarios, Path(results_dir) / "chats")
        if chats:
            extra += render_chats(scenarios, chats)
    newest = max(held_out or {0: []})
    for n, people in sorted((held_out or {}).items(), reverse=True):  # newest first
        chats = chat_summaries(people, Path(results_dir) / "chats_heldout" / f"round{n}")
        if chats:
            extra += render_chats(
                people, chats, f"Conversations, held out (round {n})",
                f"eval/heldout/round{n}.jsonl", HELD_OUT if n == newest else SPENT,
            )  # fmt: skip
    if listeners:
        extra += render_listeners(listeners)
    if extra:
        # These go before the method notes, after the planner's misses.
        head, _, tail = text.partition("## How it is measured")
        text = head + "\n".join(extra) + "\n" + ("## How it is measured" + tail)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return sums
