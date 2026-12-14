"""What the planner tells the model: built from the project's own files, so it never
drifts from what the code accepts.

- the plan-writing guide (docs/writing-a-plan.md), which people read too
- each genre's menu: tempo range, ending, pattern names, typical progressions
- one example plan, in the requested genre when the request names one

The JSON Schema itself is not pasted in: it travels with the request, and the
provider constrains the reply to it.
"""

from pathlib import Path

from pydantic import ValidationError

from staccato.genres import available_genres, load_genre
from staccato.schema import load_plan
from staccato.verify import Report

ROOT = Path(__file__).parents[3]
GUIDE = ROOT / "docs" / "writing-a-plan.md"
EXAMPLES = ROOT / "examples" / "plans" / "good"
DEFAULT_EXAMPLE = "lofi_d_minor_rainy_window.json"

ROLE = """\
You are Staccato's planner, a music producer who writes song plans. A song plan is
JSON: key, tempo, sections with chords as Roman numerals, the form, and a part for
drums, bass, chords and melody. Code turns the plan into MIDI and checks it against
music theory rules, so the plan must be exact.

Before you answer, check every section: its chords' beats must add up to bars x 4,
or divide it exactly (the progression then repeats). Define each section once, and
repeat it by listing its name again in `form` (intro, verse, chorus, verse, chorus):
never make copies such as verse_2. Play every section you define, and define every
section you play. Pattern names must come from the genre's menu.
In a tune, write scale degrees (1-7), never note names, and count every bar as you
write it: its beats must add up to exactly 4 (1.5 + 0.5 + 1 + 1 = 4).
If you break a style rule on purpose (a chord outside the key, an open ending), add a
deviation saying where and why. Fill in `request` with what the person asked for.

Reply with the JSON plan only."""


def _guide() -> str:
    text = GUIDE.read_text(encoding="utf-8")
    return text.split("## Three plans to write")[0].strip()  # the rest is homework


def _genre_menu(name: str) -> str:
    g = load_genre(name)
    progressions = "; ".join(" ".join(p) for p in g.typical_progressions)
    return "\n".join(
        [
            f"### {name}: {g.description}",
            f"- tempo: {g.bpm_range[0]}-{g.bpm_range[1]} BPM; ending: {g.ending}",
            f"- drum patterns: {', '.join(g.drum_patterns)}",
            f"- bass patterns: {', '.join(g.bass_patterns)}",
            f"- chord rhythms: {', '.join(g.chord_rhythms)}",
            f"- arrangement: {g.arrangement.summary()}",
            f"- typical sections: {', '.join(g.typical_sections)}",
            f"- typical progressions: {progressions}",
        ]
    )


def _has_tunes(path: Path) -> bool:
    return any(s.tune for s in load_plan(path).sections)


def example_for(genre: str | None) -> Path:
    """The example plan shown to the model: one of the genre's, preferring one whose
    melody is written out as tunes, so the model sees how."""
    if genre:
        matches = [p for p in EXAMPLES.glob("*.json") if load_plan(p).genre == genre]
        if matches:
            return min(matches, key=lambda p: (not _has_tunes(p), p.name))
    return EXAMPLES / DEFAULT_EXAMPLE


def system_prompt(genre: str | None = None) -> str:
    menus = "\n\n".join(_genre_menu(g) for g in available_genres())
    example = example_for(genre).read_text(encoding="utf-8")
    return (
        f"{ROLE}\n\n# How to write a plan\n\n{_guide()}\n\n"
        f"# Genre menus\n\n{menus}\n\n# An example plan\n\n{example}"
    )


def request_message(text: str) -> str:
    return f"Request: {text}"


def schema_problems(error: ValidationError) -> list[str]:
    """Pydantic's errors, one line each, without its boilerplate."""
    lines = []
    for err in error.errors():
        where = ".".join(str(part) for part in err["loc"]) or "plan"
        for line in err["msg"].removeprefix("Value error, ").splitlines():
            lines.append(f"{where}: {line}")
    return lines


def report_problems(report: Report) -> list[str]:
    lines = []
    for issue in report.errors:
        line = f"{issue.rule} at {issue.where}: {issue.message}"
        if issue.fix:
            line += f" Fix: {issue.fix.message}."
        lines.append(line)
    return lines


def feedback_message(problems: list[str], fixed: list[str] | None = None) -> str:
    numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1))
    done = ""
    if fixed:
        lines = "\n".join(f"- {f}" for f in fixed)
        done = f"Already fixed for you, in the plan above (keep these):\n{lines}\n\n"
    return (
        f"{done}The plan has {len(problems)} problem(s):\n{numbered}\n\n"
        "Fix every one, keep what was fine, and reply with the whole corrected plan as JSON."
    )
