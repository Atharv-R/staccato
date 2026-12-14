"""Style rules: music theory habits a plan may break on purpose, if it says why.

These checks only find where a rule is broken. Whether that is an error or an
accepted, declared choice is decided in `verify`, from the plan's deviations and the
request's waived rules.
"""

import re
from dataclasses import replace

from staccato.genres import load_genre
from staccato.schema import ProducerNote, SongPlan
from staccato.schema.models import ROMAN_PATTERN, PatchOp
from staccato.schema.tune import MAX_OCTAVES, format_note, parse_tune
from staccato.theory import (
    chord_tones,
    degree_midi,
    midi_name,
    outside_key,
    parse_roman,
    spell_chord,
)
from staccato.theory.core import scale_pitch_classes
from staccato.verify.report import Issue

NUMERALS = ["I", "II", "III", "IV", "V", "VI", "VII"]
# The triad the key itself builds on a degree: intervals of its third and fifth.
TRIAD_SPELLING = {
    (4, 7): (True, ""),
    (3, 7): (False, ""),
    (3, 6): (False, "o"),
    (4, 8): (True, "+"),
}


def scale_name(key: str, mode: str) -> str:
    return f"{key} {'natural minor' if mode == 'minor' else 'major'}"


def _in_key(rn: str, key: str, mode: str) -> bool:
    return not outside_key(chord_tones(rn, key, mode).pitch_classes, key, mode)


def in_key_alternative(rn: str, key: str, mode: str) -> str:
    """The chord the key itself builds on the same degree, keeping the extension when
    it fits. II in A minor -> iio; V7 in D minor -> v7."""
    r = parse_roman(rn)
    scale = scale_pitch_classes(key, mode)
    root = scale[r.degree - 1]
    third = (scale[(r.degree + 1) % 7] - root) % 12
    fifth = (scale[(r.degree + 3) % 7] - root) % 12
    upper, quality = TRIAD_SPELLING[(third, fifth)]
    numeral = NUMERALS[r.degree - 1] if upper else NUMERALS[r.degree - 1].lower()
    qualities = [quality, "ø"] if quality == "o" else [quality]
    for ext in dict.fromkeys([r.ext, "7", "maj7", ""]):  # keep the extension if possible
        for q in qualities:
            candidate = numeral + q + ext
            if re.match(ROMAN_PATTERN, candidate) and _in_key(candidate, key, mode):
                return candidate
    return numeral + quality  # the plain triad is always in key


def _notes(rn: str, key: str, mode: str) -> str:
    return "-".join(spell_chord(rn, key, mode))


def in_key(plan: SongPlan) -> list[Issue]:
    """Every chord uses only notes of the key's scale."""
    scale = set(scale_pitch_classes(plan.key, plan.mode))
    issues = []
    for si, section in enumerate(plan.sections):
        for ci, chord in enumerate(section.chords):
            tones = chord_tones(chord.rn, plan.key, plan.mode)
            spelled = spell_chord(chord.rn, plan.key, plan.mode)
            names = [
                n for n, pc in zip(spelled, tones.pitch_classes, strict=True) if pc not in scale
            ]
            if not names:
                continue
            verb = "is" if len(names) == 1 else "are"
            where = f"section '{section.name}', chord {ci + 1}"
            better = in_key_alternative(chord.rn, plan.key, plan.mode)
            fix = ProducerNote(
                message=(
                    f"use {better} ({_notes(better, plan.key, plan.mode)}) to stay in key, "
                    f"or keep {chord.rn} and declare it in deviations "
                    f"(rule in_key, {where}) with the reason"
                ),
                patch=[PatchOp(op="replace", path=f"/sections/{si}/chords/{ci}/rn", value=better)],
            )
            issues.append(
                Issue(
                    rule="in_key",
                    tier="style",
                    where=where,
                    message=(
                        f"{chord.rn} ({'-'.join(spelled)}) uses {', '.join(names)}, which "
                        f"{verb} not in {scale_name(plan.key, plan.mode)}"
                    ),
                    fix=fix,
                    section=section.name,
                    chord=ci + 1,
                )
            )
    return issues


# Root movements that lead back convincingly: a step either way, or a fourth or fifth.
LEADS_BACK = {1, 2, 5, 7, 10, 11}


def is_tonic(rn: str) -> bool:
    r = parse_roman(rn)
    return r.degree == 1 and r.accidental == 0


def leads_back(last: str, first: str, key: str, mode: str) -> bool:
    """Whether the last chord's root moves to the first chord's root by a step or a
    fourth/fifth, so the song can loop smoothly."""
    move = chord_tones(first, key, mode).root - chord_tones(last, key, mode).root
    return move % 12 in LEADS_BACK


def cadence(plan: SongPlan) -> list[Issue]:
    """The song ends the way its genre expects (the genre profile's `ending`):

    cadence      it resolves home: the last chord is the tonic (I or i, any extension)
    turnaround   the tonic, or a chord leading back to the first chord, so it can loop
    either       the same as turnaround: a loop or a resolution are both fine
    """
    ending = load_genre(plan.genre).ending
    last_section = plan.section(plan.form[-1])
    last = last_section.chords[-1].rn
    first = plan.section(plan.form[0]).chords[0].rn
    if is_tonic(last):
        return []
    if ending != "cadence" and leads_back(last, first, plan.key, plan.mode):
        return []

    si = plan.sections.index(last_section)
    ci = len(last_section.chords)
    where = f"section '{last_section.name}', chord {ci}"
    home = in_key_alternative("I" + parse_roman(last).ext, plan.key, plan.mode)
    if ending == "cadence":
        expected = f"a {plan.genre} song should resolve home to the tonic"
    else:
        expected = (
            f"a {plan.genre} song should end on the tonic, or on a chord that leads back "
            f"to its first chord, {first}, by a step or a fourth or fifth"
        )
    return [
        Issue(
            rule="cadence",
            tier="style",
            where=where,
            message=f"the song ends on {last} ({_notes(last, plan.key, plan.mode)}); {expected}",
            fix=ProducerNote(
                message=(
                    f"end on {home} ({_notes(home, plan.key, plan.mode)}), or keep {last} and "
                    f"declare it in deviations (rule cadence, {where}) with the reason"
                ),
                patch=[
                    PatchOp(op="replace", path=f"/sections/{si}/chords/{ci - 1}/rn", value=home)
                ],
            ),
            section=last_section.name,
            chord=ci,
        )
    ]


def leap_too_far(semitones: int) -> bool:
    """Sevenths and anything over an octave are hard to sing; up to a sixth, and the
    octave itself, are fine."""
    return semitones in (10, 11) or semitones > 12


def _motif_pitches(plan: SongPlan, tune, octaves: list[int]) -> list[tuple[int, int]]:
    """(index, MIDI pitch) of each sounding note of `tune` (the motif or the hook), with
    the given octaves."""
    out = []
    for i, n in enumerate(tune):
        if n.degree is not None:
            pitch = degree_midi(plan.key, plan.mode, n.degree, octaves[i], n.accidental)
            out.append((i, pitch))
    return out


def _leaps(
    plan: SongPlan, tune, octaves: list[int], wrap: bool = True
) -> list[tuple[int, int, int]]:
    """(from index, to index, semitones) for each leap that is too far, including the
    jump from the tune's last note back to its first, as it repeats (if `wrap`)."""
    notes = _motif_pitches(plan, tune, octaves)
    pairs = list(zip(notes, notes[1:], strict=False))
    if wrap and len(notes) > 2:
        pairs.append((notes[-1], notes[0]))
    return [(a, b, abs(q - p)) for (a, p), (b, q) in pairs if leap_too_far(abs(q - p))]


def _octave_fix(
    plan: SongPlan, tune, octaves: list[int], a: int, b: int, limit: int = 1, wrap: bool = True
) -> tuple[list[int], int] | None:
    """Notes to move by octaves so the leap from note a to note b goes away without
    making others: one of the two notes, or else a run of notes starting at b or ending
    at a (a phrase written in the wrong octave, like "1 7 6 5" for a line that steps
    down below the tonic). The shortest run wins; one octave is tried before two.
    Returns (indices, octaves to add to each)."""
    before = len(_leaps(plan, tune, octaves, wrap))
    pitch = dict(_motif_pitches(plan, tune, octaves))
    back = b < a  # last note back to the first: prefer moving the last
    forward = [range(b, k + 1) for k in range(b, a if back else len(tune))]
    backward = [range(j, a + 1) for j in range(a, b if back else -1, -1)]
    runs = sorted(backward + forward if back else forward + backward, key=len)
    for size in (1, 2):
        for run in runs:
            moved, other = (b, a) if b in run else (a, b)
            shift = size if pitch[other] > pitch[moved] else -size
            indices = [i for i in run if tune[i].degree is not None]
            trial = list(octaves)
            for i in indices:
                trial[i] += shift
            if any(abs(trial[i]) > limit for i in indices):
                continue
            after = _leaps(plan, tune, trial, wrap)
            if not any({x, y} == {a, b} for x, y, _ in after) and len(after) < before:
                return indices, shift
    return None


def melody_leap(plan: SongPlan) -> list[Issue]:
    """The motif, and the hook if the plan writes one, move in singable intervals.
    Every develop step keeps a tune's interval sizes (and a hook made from the motif
    uses only its steps), so the tune is where a leap comes from, and where to fix it."""
    melody = plan.parts.melody
    if melody is None:
        return []
    issues = []
    for field, tune in (("motif", melody.motif), ("hook", melody.hook or [])):
        octaves = [n.octave for n in tune]
        for a, b, semitones in _leaps(plan, tune, octaves):
            names = [midi_name(p) for i, p in _motif_pitches(plan, tune, octaves) if i in (a, b)]
            first, second = names if a < b else names[::-1]
            back = f" (as the {field} repeats)" if b < a else ""
            fix = None
            move = _octave_fix(plan, tune, octaves, a, b)
            if move:
                indices, shift = move
                lo, hi = indices[0], indices[-1]
                if len(indices) == 1:
                    note = f"move {field} note {lo + 1} to octave {octaves[lo] + shift}"
                else:
                    way = f"{abs(shift)} octave(s) {'up' if shift > 0 else 'down'}"
                    note = f"move {field} notes {lo + 1} to {hi + 1} {way}"
                fix = ProducerNote(
                    message=note,
                    patch=[
                        PatchOp(
                            op="replace",
                            path=f"/parts/melody/{field}/{i}/octave",
                            value=octaves[i] + shift,
                        )
                        for i in indices
                    ],
                )
            issues.append(
                Issue(
                    rule="melody_leap",
                    tier="style",
                    where=f"parts.melody.{field}, notes {a + 1} to {b + 1}",
                    message=(
                        f"the melody leaps {semitones} semitones from {first} to {second}"
                        f"{back}; sevenths and leaps over an octave are hard to sing"
                    ),
                    fix=fix,
                    part="melody",
                )
            )
    return issues + _tune_leaps(plan)


def _tune_leaps(plan: SongPlan) -> list[Issue]:
    """Leaps inside each section's tune, and from its end back to its start when it
    repeats. One issue per section: the first leap, with the exact note to change."""
    issues = []
    for si, section in enumerate(plan.sections):
        if not section.tune or "melody" in section.mute:
            continue
        bars = parse_tune(section.tune)
        where = [(bar, pos) for bar, notes in enumerate(bars, 1) for pos, _ in enumerate(notes, 1)]
        tune = [n for notes in bars for n in notes]
        octaves = [n.octave for n in tune]
        wrap = len(bars) < section.bars
        leaps = _leaps(plan, tune, octaves, wrap)
        if not leaps:
            continue
        a, b, semitones = leaps[0]
        pitch = dict(_motif_pitches(plan, tune, octaves))
        back = " (as the tune repeats)" if b < a else ""
        message = (
            f"the tune leaps {semitones} semitones from {midi_name(pitch[a])} to "
            f"{midi_name(pitch[b])}{back}; sevenths and leaps over an octave are hard to sing"
        )
        fix = None
        move = _octave_fix(plan, tune, octaves, a, b, limit=MAX_OCTAVES, wrap=wrap)
        if move:
            indices, shift = move
            notes = [
                replace(n, octave=n.octave + shift) if i in indices else n
                for i, n in enumerate(tune)
            ]
            fixed, i = [], 0
            for bar in bars:
                fixed.append(" ".join(format_note(n) for n in notes[i : i + len(bar)]))
                i += len(bar)
            way = ("an octave" if abs(shift) == 1 else "two octaves") + (
                " higher" if shift > 0 else " lower"
            )
            (bar, pos), (last_bar, last_pos) = where[indices[0]], where[indices[-1]]
            if len(indices) == 1:
                change = (
                    f"in bar {bar}, change note {pos} from {format_note(tune[indices[0]])} to "
                    f"{format_note(notes[indices[0]])} ({way})"
                )
            else:
                rewritten = "; ".join(
                    f"bar {k} becomes {fixed[k - 1]}" for k in range(bar, last_bar + 1)
                )
                change = (
                    f"play bar {bar} note {pos} to bar {last_bar} note {last_pos} {way}: "
                    f"{rewritten}"
                )
            fix = ProducerNote(
                message=change,
                patch=[PatchOp(op="replace", path=f"/sections/{si}/tune", value=" | ".join(fixed))],
            )
        else:
            message += ". Move one of the notes an octave (' or ,) or pick a nearer one"
        issues.append(
            Issue(
                rule="melody_leap",
                tier="style",
                where=f"sections.{section.name}.tune, bar {where[b][0]}",
                message=message,
                fix=fix,
                section=section.name,
                part="melody",
            )
        )
    return issues
