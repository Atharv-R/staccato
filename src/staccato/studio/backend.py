"""Backends: where a session goes. Everything a DAW must do for Staccato, and no more.

The session (tracks, clips, notes in beats, mix) is DAW-neutral. A backend turns it
into something real. The Studio calls these methods as edits happen, so a live DAW can
apply each change as it comes, while a file backend just keeps a copy and writes it
out on `save`.

To add a DAW (REAPER through its Python API, Ableton through a remote script), write a
class with these methods. Nothing else in Staccato changes.
"""

from pathlib import Path
from typing import Protocol

from staccato.schema import Mix
from staccato.session.audio import render_wav
from staccato.session.midi_file import write_midi
from staccato.session.model import Clip, Session


class Backend(Protocol):
    name: str

    def load(self, session: Session) -> None:
        """Build the whole song: tempo, tracks, instruments, mix, clips."""

    def update_clip(self, track: str, clip: Clip) -> None:
        """Replace one clip's notes on a track."""

    def update_mix(self, track: str, mix: Mix) -> None:
        """Set a track's volume, pan and reverb."""

    def set_tempo(self, bpm: float) -> None: ...

    def save(self) -> dict[str, Path]:
        """Write out whatever the backend keeps. Returns what was written, by kind."""


class MidiFileBackend:
    """Writes a .mid file (and a .wav and the session JSON) for any DAW to open."""

    name = "midi"

    def __init__(self, out_stem: Path, soundfont: Path | None = None, audio: bool = True):
        self.out_stem = out_stem
        self.soundfont = soundfont
        self.audio = audio
        self.session: Session | None = None
        self.renderer = ""  # how the last .wav was made (FluidSynth or the basic synth)

    def _session(self) -> Session:
        if self.session is None:
            raise RuntimeError("nothing loaded: call load(session) first")
        return self.session

    def load(self, session: Session) -> None:
        self.session = session.model_copy(deep=True)

    def update_clip(self, track: str, clip: Clip) -> None:
        clips = next(t for t in self._session().tracks if t.name == track).clips
        index = next(i for i, c in enumerate(clips) if c.name == clip.name)
        clips[index] = clip.model_copy(deep=True)

    def update_mix(self, track: str, mix: Mix) -> None:
        next(t for t in self._session().tracks if t.name == track).mix = mix.model_copy()

    def set_tempo(self, bpm: float) -> None:
        self._session().bpm = bpm

    def save(self) -> dict[str, Path]:
        session = self._session()
        self.out_stem.parent.mkdir(parents=True, exist_ok=True)
        written = {"midi": write_midi(session, self.out_stem.with_suffix(".mid"))}
        session_path = self.out_stem.with_suffix(".session.json")
        session_path.write_text(session.model_dump_json(indent=1), encoding="utf-8")
        written["session"] = session_path
        if self.audio:
            wav = self.out_stem.with_suffix(".wav")
            self.renderer = render_wav(written["midi"], wav, self.soundfont)
            written["audio"] = wav
        return written
