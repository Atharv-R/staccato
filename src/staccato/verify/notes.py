"""Rules that check the notes in the session, not just the plan.

The realizer is built to follow these rules, so a freshly realized plan passes them.
They matter because the session can change after realization: later, notes can be
edited by hand or through a DAW, and these checks keep those edits honest. They also
guard the realizer itself against regressions.
"""

from dataclasses import dataclass

from staccato.realize.chords import chord_events
from staccato.realize.harmony import harmony_spans, is_strong, span_at
from staccato.schema import SongPlan
from staccato.session.model import Session
from staccato.theory import avoid_note, midi_name, spell_chord
from staccato.verify.report import Issue

BEATS_PER_BAR = 4
MAX_VOICE_JUMP = 7  # semitones: a fifth. Further than this, a chord voice is heard to leap


@dataclass(frozen=True)
class Voicing:
    section: str
    chord: int  # 1-based position in the section's chords, as deviations count
    rn: str
    pitches: tuple[int, ...]  # low to high
    start: float  # beats from the start of the song


def section_at(session: Session, beat: float) -> str:
    """The name of the section playing at `beat`, from the session's markers."""
    return [m.name for m in session.markers if m.start <= beat][-1]


def chord_runs(plan: SongPlan, session: Session) -> list[list[Voicing]]:
    """The chord part as runs of voicings, one per chord played. A run breaks where the
    chords stop (a muted section), since voice leading only links chords heard in a row."""
    track = next((t for t in session.tracks if t.role == "chords"), None)
    if track is None:
        return []
    runs: list[list[Voicing]] = []
    end_of_last = None
    for clip in track.clips:
        section = plan.section(section_at(session, clip.start))
        if clip.start != end_of_last:
            runs.append([])
        events = chord_events(section.chords, section.bars * BEATS_PER_BAR)
        for i, event in enumerate(events):
            pitches = sorted(
                {n.pitch for n in clip.notes if event.start <= n.start < event.start + event.beats}
            )
            if pitches:
                runs[-1].append(
                    Voicing(
                        section.name,
                        i % len(section.chords) + 1,
                        event.rn,
                        tuple(pitches),
                        clip.start + event.start,
                    )
                )
        end_of_last = clip.start + clip.length
    return runs


def biggest_jump(before: tuple[int, ...], after: tuple[int, ...]) -> int:
    """How far the most-moved voice travels: each note of the new chord is matched to
    the nearest note of the old one."""
    return max(min(abs(n - p) for p in before) for n in after)


def voice_leading(plan: SongPlan, session: Session) -> list[Issue]:
    """From one chord to the next, no voice leaps more than a fifth."""
    issues: list[Issue] = []
    seen: set[tuple[str, int]] = set()  # report each chord of the plan once
    for run in chord_runs(plan, session):
        for before, after in zip(run, run[1:], strict=False):
            jump = biggest_jump(before.pitches, after.pitches)
            if jump <= MAX_VOICE_JUMP or (after.section, after.chord) in seen:
                continue
            seen.add((after.section, after.chord))
            bar = int(after.start // BEATS_PER_BAR) + 1
            old = " ".join(midi_name(p) for p in before.pitches)
            new = " ".join(midi_name(p) for p in after.pitches)
            issues.append(
                Issue(
                    rule="voice_leading",
                    tier="style",
                    where=f"section '{after.section}', chord {after.chord} (bar {bar})",
                    message=(
                        f"a voice leaps {jump} semitones from {before.rn} ({old}) to "
                        f"{after.rn} ({new}); keep each voice within a fifth of the last "
                        "chord, for example by moving the whole voicing up or down an octave"
                    ),
                    section=after.section,
                    chord=after.chord,
                    part="chords",
                )
            )
    return issues


def melody_harmony(plan: SongPlan, session: Session) -> list[Issue]:
    """No strong melody note (on the bar, or held on a beat) sits a half step above a
    note of the chord under it. The realizer fits the melody this way; this catches
    edits to the notes, and a clash declared on purpose is accepted."""
    track = next((t for t in session.tracks if t.role == "melody"), None)
    if track is None:
        return []
    issues: list[Issue] = []
    seen: set[tuple[str, int]] = set()
    for clip in track.clips:
        section = plan.section(section_at(session, clip.start))
        spans = harmony_spans(plan, section)
        for note in clip.notes:
            span = span_at(spans, note.start)
            if not span or not is_strong(note) or not avoid_note(note.pitch, span.pitch_classes):
                continue
            if (section.name, span.chord) in seen:
                continue
            seen.add((section.name, span.chord))
            below = midi_name(note.pitch - 1)
            bar = int((clip.start + note.start) // BEATS_PER_BAR) + 1
            chord = "-".join(spell_chord(span.rn, plan.key, plan.mode))
            issues.append(
                Issue(
                    rule="melody_harmony",
                    tier="style",
                    where=f"section '{section.name}', chord {span.chord} (bar {bar})",
                    message=(
                        f"the melody holds {midi_name(note.pitch)} over {span.rn} ({chord}), "
                        f"a half step above the chord's {below[:-1]}: it clashes. Move it to "
                        f"{below} or another chord note, or declare the clash"
                    ),
                    section=section.name,
                    chord=span.chord,
                    part="melody",
                )
            )
    return issues
