"""Write a session as a standard multi-track MIDI file.

Mix settings become the General MIDI controller messages that FluidSynth, GarageBand
and DAWs understand: CC7 volume, CC10 pan and CC91 reverb send.
"""

from pathlib import Path

import pretty_midi

from staccato.schema.instruments import GM_DRUM_KITS, GM_PROGRAMS
from staccato.session.model import Session

CC_VOLUME, CC_PAN, CC_REVERB = 7, 10, 91


def to_pretty_midi(session: Session) -> pretty_midi.PrettyMIDI:
    seconds_per_beat = 60 / session.bpm
    pm = pretty_midi.PrettyMIDI(initial_tempo=session.bpm)

    for track in session.tracks:
        program = (GM_DRUM_KITS if track.is_drum else GM_PROGRAMS)[track.instrument]
        inst = pretty_midi.Instrument(program=program, is_drum=track.is_drum, name=track.name)
        mix = track.mix
        for number, value in (
            (CC_VOLUME, mix.volume * 127),
            (CC_PAN, 64 + mix.pan * 63),
            (CC_REVERB, mix.reverb * 127),
        ):
            inst.control_changes.append(pretty_midi.ControlChange(number, round(value), 0.0))

        for clip in track.clips:
            clip_end = clip.start + clip.length
            for note in clip.notes:
                start = clip.start + note.start
                end = min(start + note.length, clip_end)  # notes never spill past their clip
                inst.notes.append(
                    pretty_midi.Note(
                        velocity=note.velocity,
                        pitch=note.pitch,
                        start=start * seconds_per_beat,
                        end=end * seconds_per_beat,
                    )
                )
        if inst.notes:
            pm.instruments.append(inst)
    return pm


def write_midi(session: Session, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    to_pretty_midi(session).write(str(path))
    return path
