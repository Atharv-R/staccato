"""The harmony under the melody, shared by the realizer and the melody_harmony rule.

The realizer moves a strong melody note that clashes with its chord (an avoid note:
a half step above a chord note) down onto that chord note, unless the plan declares
the clash on purpose. The verifier uses the same definitions to check the notes, so
the two can never disagree.
"""

from dataclasses import dataclass

from staccato.realize.chords import chord_events, chord_pitch_classes
from staccato.schema import Section, SongPlan
from staccato.session.model import Note

BEATS_PER_BAR = 4


@dataclass(frozen=True)
class HarmonySpan:
    start: float  # beats from the start of the section
    end: float
    chord: int  # 1-based position in the section's chords, as deviations count
    rn: str
    pitch_classes: frozenset[int]
    clash_allowed: bool  # declared as a deviation, or waived by the request


def is_strong(note: Note) -> bool:
    """A note the ear holds against the chord: on the first beat of a bar, or on any
    beat and lasting about a beat or more. Passing notes between beats are free."""
    on_beat = float(note.start).is_integer()
    return note.start % BEATS_PER_BAR == 0 or (on_beat and note.length >= 0.9)


def clash_allowed(plan: SongPlan, section: str, chord: int) -> bool:
    if "melody_harmony" in plan.request.waived_rules:
        return True
    return any(
        d.rule == "melody_harmony"
        and d.section == section
        and (d.chord is None or d.chord == chord)
        and d.part in (None, "melody")
        for d in plan.deviations
    )


def harmony_sounds(plan: SongPlan, section: Section) -> bool:
    """Whether chords or bass play here. With neither, the melody has nothing to clash with."""
    return any(
        getattr(plan.parts, role) is not None and role not in section.mute
        for role in ("chords", "bass")
    )


def harmony_spans(plan: SongPlan, section: Section) -> list[HarmonySpan]:
    """The chords under the section, with the notes each one sounds."""
    if not harmony_sounds(plan, section):
        return []
    voicing = plan.parts.chords.voicing if plan.parts.chords else "triads"
    spans = []
    for i, event in enumerate(chord_events(section.chords, section.bars * BEATS_PER_BAR)):
        chord = i % len(section.chords) + 1
        spans.append(
            HarmonySpan(
                event.start,
                event.start + event.beats,
                chord,
                event.rn,
                frozenset(chord_pitch_classes(event.rn, plan.key, plan.mode, voicing)),
                clash_allowed(plan, section.name, chord),
            )
        )
    return spans


def span_at(spans: list[HarmonySpan], beat: float) -> HarmonySpan | None:
    return next((s for s in spans if s.start <= beat < s.end), None)
