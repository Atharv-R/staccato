"""Fix the plan's bookkeeping in code, before it is checked.

The eval showed a small model getting two pieces of arithmetic wrong again and again,
even when told exactly how to fix them. Neither is a musical decision, so code fixes
them and the model keeps its music:

- a section defined twice: identical copies are merged; different copies get their own
  names (verse, verse_2) and `form` plays them in the order they were written
- chords that do not fit their section: the section gets the nearest number of bars
  the chords fit
- a tune whose bars do not add up to 4 beats: a short bar is padded with a rest, a
  long one trimmed from its end; a tune that does not fit its section is cut to the
  longest length that does
- a song longer or shorter than the person asked for: `form` drops repeated middle
  sections, or repeats middle sections before the ending, until the length is close
  enough. The intro and the ending stay where the model put them.

Every fix is reported, and logged with the run. The reply is still raw model output
here, not a validated plan, so anything unexpected is left alone for the schema to
report.
"""

from collections import Counter

from staccato.schema.tune import BEATS_PER_BAR as TUNE_BAR
from staccato.schema.tune import TuneError, TuneNote, format_note, parse_note, split_bars
from staccato.verify.hard import length_tolerance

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


def _fit_bar(notes: list[TuneNote]) -> list[TuneNote]:
    """The bar padded with a rest, or trimmed from its end, to exactly 4 beats."""
    total = sum(n.beats for n in notes)
    if total < TUNE_BAR:
        return [*notes, TuneNote(None, 0, 0, TUNE_BAR - total)]
    fitted, used = [], 0.0
    for n in notes:
        room = TUNE_BAR - used
        if room <= 0:
            break
        fitted.append(n if n.beats <= room else TuneNote(n.degree, n.accidental, n.octave, room))
        used += min(n.beats, room)
    return fitted


def fit_tunes(data: dict) -> list[str]:
    fixes: list[str] = []
    for s in data.get("sections") or []:
        if not isinstance(s, dict) or not isinstance(s.get("tune"), str):
            continue
        try:
            bars = [[parse_note(t) for t in tokens] for tokens in split_bars(s["tune"])]
        except TuneError:
            continue  # not the arithmetic: the schema reports it
        if not bars or not all(bars):
            continue
        name = s.get("name")
        for i, notes in enumerate(bars):
            total = sum(n.beats for n in notes)
            if abs(total - TUNE_BAR) > 1e-9:
                bars[i] = _fit_bar(notes)
                how = "padded it with a rest" if total < TUNE_BAR else "trimmed its end"
                fixes.append(
                    f"section '{name}': tune bar {i + 1} added up to {total:g} beats; {how}"
                )
        section_bars = s.get("bars")
        if isinstance(section_bars, int) and section_bars > 0:
            fits = [b for b in range(1, len(bars) + 1) if section_bars % b == 0]
            keep = max(fits) if fits else len(bars)
            if keep < len(bars):
                fixes.append(
                    f"section '{name}': its tune was {len(bars)} bars, which does not fit "
                    f"{section_bars} bars; kept the first {keep}"
                )
                bars = bars[:keep]
        s["tune"] = " | ".join(" ".join(format_note(n) for n in notes) for notes in bars)
    return fixes


def _song_bars(data: dict) -> dict[str, int] | None:
    """Each section's bars, if every section and every name in `form` is usable."""
    sections, form = data.get("sections"), data.get("form")
    if not isinstance(sections, list) or not isinstance(form, list) or not form:
        return None
    bars = {}
    for s in sections:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str):
            return None
        if not isinstance(s.get("bars"), int) or isinstance(s["bars"], bool) or s["bars"] < 1:
            return None
        bars[s["name"]] = s["bars"]
    return bars if len(bars) == len(sections) and all(n in bars for n in form) else None


def fit_form_to_length(data: dict) -> list[str]:
    request = data.get("request")
    target = request.get("length_bars") if isinstance(request, dict) else None
    bars = _song_bars(data)
    if not isinstance(target, int) or isinstance(target, bool) or bars is None:
        return []
    form = data["form"]
    before = sum(bars[n] for n in form)
    tolerance = length_tolerance(target)

    def total(f: list[str]) -> int:
        return sum(bars[n] for n in f)

    # The first and last sections stay put; only the middle changes. Each step makes the
    # one change that gets closest: drop a middle section, repeat one before the ending,
    # or swap one for a section of another length (when sections are 16 bars, 48 may only
    # be reachable by a swap). Ties prefer the gentlest change: dropping a repeat or
    # repeating what the song plays most, then a swap, then dropping a section entirely.
    lo, hi = (1, len(form) - 1) if len(form) > 2 else (0, len(form))
    while abs(total(form) - target) > tolerance:
        middle = form[lo:hi] or form
        names = list(dict.fromkeys(middle))
        moves = []  # (new form, change to hi, rank, tie-break)
        for i in range(lo, hi):
            repeated = form.count(form[i]) > 1
            moves.append((form[:i] + form[i + 1 :], -1, 0 if repeated else 2, -i))
            for name in names:
                if bars[name] != bars[form[i]]:
                    swapped = form[:i] + [name] + form[i + 1 :]
                    moves.append((swapped, 0, 1 if repeated else 2, -middle.count(name)))
        for name in names:
            moves.append((form[:hi] + [name] + form[hi:], 1, 0, -middle.count(name)))
        best = min(moves, key=lambda m: (abs(total(m[0]) - target), m[2], m[3]), default=None)
        if best is None or abs(total(best[0]) - target) >= abs(total(form) - target):
            break
        form, hi = best[0], hi + best[1]
    if form == data["form"]:
        return []
    data["form"] = form
    played = set(form)
    dropped = [s["name"] for s in data["sections"] if s["name"] not in played]
    if dropped:  # a section that no longer plays is removed, with anything pointing at it
        data["sections"] = [s for s in data["sections"] if s["name"] in played]
        if isinstance(data.get("deviations"), list):
            data["deviations"] = [
                d
                for d in data["deviations"]
                if not isinstance(d, dict) or d.get("section") in played
            ]
    return [
        f"the song played {before} bars but the request asks for about {target}: "
        f"form is now {', '.join(form)} ({total(form)} bars)"
    ]


def tidy(data: dict) -> list[str]:
    """Fix the bookkeeping in place. Returns what was fixed, one line each."""
    return (
        split_repeated_sections(data)
        + fit_bars_to_chords(data)
        + fit_tunes(data)
        + fit_form_to_length(data)
    )
