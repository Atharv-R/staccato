"""Fix the plan's bookkeeping in code, before it is checked.

The eval showed a small model getting two pieces of arithmetic wrong again and again,
even when told exactly how to fix them. Neither is a musical decision, so code fixes
them and the model keeps its music:

- a section defined twice: identical copies are merged; different copies get their own
  names (verse, verse_2) and `form` plays them in the order they were written
- chords that do not fit their section: the section gets the nearest number of bars
  the chords fit. A length the person asked for is still checked by request_honoured.

Every fix is reported, and logged with the run. The reply is still raw model output
here, not a validated plan, so anything unexpected is left alone for the schema to
report.
"""

from collections import Counter

BEATS_PER_BAR = 4
MAX_BARS = 64


def _unique_name(base: str, taken: set[str]) -> str:
    n = 2
    while (name := f"{base[:21]}_{n}") in taken:
        n += 1
    return name


def split_repeated_sections(data: dict) -> list[str]:
    sections, form = data.get("sections"), data.get("form")
    if not isinstance(sections, list) or not isinstance(form, list):
        return []
    if not all(isinstance(s, dict) and isinstance(s.get("name"), str) for s in sections):
        return []
    counts = Counter(s["name"] for s in sections)
    fixes: list[str] = []
    for name in [n for n, c in counts.items() if c > 1]:
        copies = [s for s in sections if s["name"] == name]
        if all({**c, "name": None} == {**copies[0], "name": None} for c in copies):
            extras = {id(c) for c in copies[1:]}  # by identity: the copies are equal
            sections[:] = [s for s in sections if id(s) not in extras]
            fixes.append(f"merged {len(copies)} identical definitions of section '{name}'")
            continue
        taken = {s["name"] for s in sections}
        names = [name]
        for extra in copies[1:]:
            extra["name"] = _unique_name(name, taken)
            taken.add(extra["name"])
            names.append(extra["name"])
        # The k-th time `form` plays the name, it plays the k-th definition (the last one
        # once they run out).
        k = 0
        for i, played in enumerate(form):
            if played == name:
                form[i] = names[min(k, len(names) - 1)]
                k += 1
        fixes.append(
            f"section '{name}' was defined {len(copies)} times: named them {', '.join(names)}"
        )
    return fixes


def _fits(bars: int, chord_halves: int) -> bool:
    section_halves = bars * BEATS_PER_BAR * 2
    return chord_halves <= section_halves and section_halves % chord_halves == 0


def fit_bars_to_chords(data: dict) -> list[str]:
    fixes: list[str] = []
    for s in data.get("sections") or []:
        if not isinstance(s, dict) or not isinstance(s.get("bars"), int):
            continue
        chords = s.get("chords")
        if not isinstance(chords, list) or not chords:
            continue
        beats = [c.get("beats") for c in chords if isinstance(c, dict)]
        if len(beats) != len(chords) or not all(
            isinstance(b, int | float) and b > 0 for b in beats
        ):
            continue
        halves = round(sum(beats) * 2)
        if halves <= 0 or _fits(s["bars"], halves):
            continue
        options = [b for b in range(1, MAX_BARS + 1) if _fits(b, halves)]
        if not options:
            continue
        new = min(options, key=lambda b: (abs(b - s["bars"]), -b))  # ties: the longer one
        fixes.append(
            f"section '{s.get('name')}': its chords last {sum(beats):g} beats, which do not fit "
            f"{s['bars']} bars; set it to {new} bars"
        )
        s["bars"] = new
    return fixes


def tidy(data: dict) -> list[str]:
    """Fix the bookkeeping in place. Returns what was fixed, one line each."""
    return split_repeated_sections(data) + fit_bars_to_chords(data)
