"""Style rules: music theory habits a plan may break on purpose, if it says why.

These checks only find where a rule is broken. Whether that is an error or an
accepted, declared choice is decided in `verify`, from the plan's deviations and the
request's waived rules.
"""

import re

from staccato.schema import ProducerNote, SongPlan
from staccato.schema.models import ROMAN_PATTERN, PatchOp
from staccato.theory import chord_tones, outside_key, parse_roman, spell_chord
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
