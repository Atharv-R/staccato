"""The Studio: open songs, edit them, check every edit, undo, export.

It holds each open song as its plan (the intent) and its session (the notes). Edits
go through here so that three things always happen together:

1. the change is validated (a note must fit its clip, a tempo must be 40-200 BPM),
2. the backend hears about it (a live DAW updates as you edit),
3. the verifiers check the result, and the report comes back with the edit.

Tempo and mix live in both the plan and the session, and are kept in step. Notes live
only in the session: edited notes are kept until the plan is realized again.
"""

from dataclasses import dataclass, field
from pathlib import Path

from staccato.config import Settings
from staccato.realize import realize
from staccato.schema import Mix, SongPlan, load_plan
from staccato.schema.models import PatchOp
from staccato.schema.patch import apply_patch
from staccato.session.model import Clip, Note, Session, Track
from staccato.studio.backend import Backend, MidiFileBackend
from staccato.verify import Report, verify


@dataclass
class OpenSong:
    id: str
    source: Path
    plan: SongPlan
    session: Session
    backend: Backend
    history: list[tuple[str, SongPlan, Session]] = field(default_factory=list)


class Studio:
    def __init__(self, settings: Settings, backend_for=None):
        """`backend_for(song_id)` makes the backend for a newly opened song; by default
        a MIDI file backend writing to the configured output folder."""
        self.settings = settings
        self.songs: dict[str, OpenSong] = {}
        self._backend_for = backend_for or (
            lambda song_id: MidiFileBackend(settings.out_dir / song_id, settings.soundfont)
        )

    # --- opening and reading ------------------------------------------------------

    def open_plan(self, path: str | Path) -> OpenSong:
        """Load a plan, realize it and open it. Raises if the plan is malformed."""
        path = Path(path)
        if path.suffix != ".json":
            raise ValueError(f"{path} is not a song plan: plans are .json files")
        plan = load_plan(path)
        song_id, n = path.stem, 2
        while song_id in self.songs:
            song_id, n = f"{path.stem}-{n}", n + 1
        session = realize(plan, seed=self.settings.seed)
        backend = self._backend_for(song_id)
        backend.load(session)
        song = OpenSong(song_id, path, plan, session, backend)
        self.songs[song_id] = song
        return song

    def song(self, song_id: str) -> OpenSong:
        if song_id not in self.songs:
            open_ids = ", ".join(self.songs) or "none open"
            raise ValueError(f"no open song '{song_id}' (open: {open_ids})")
        return self.songs[song_id]

    def track(self, song_id: str, track: str) -> Track:
        tracks = self.song(song_id).session.tracks
        found = next((t for t in tracks if t.name == track), None)
        if found is None:
            raise ValueError(f"no track '{track}' (tracks: {', '.join(t.name for t in tracks)})")
        return found

    def clip(self, song_id: str, track: str, clip: str) -> Clip:
        clips = self.track(song_id, track).clips
        found = next((c for c in clips if c.name == clip), None)
        if found is None:
            raise ValueError(
                f"no clip '{clip}' on {track} (clips: {', '.join(c.name for c in clips)})"
            )
        return found

    def verify(self, song_id: str) -> Report:
        song = self.song(song_id)
        return verify(song.plan, song.session, seed=self.settings.seed)

    # --- editing --------------------------------------------------------------------

    def _remember(self, song: OpenSong, what: str) -> None:
        song.history.append((what, song.plan, song.session.model_copy(deep=True)))

    def set_clip_notes(self, song_id: str, track: str, clip: str, notes: list) -> Report:
        """Replace every note in a clip. Notes are Note objects or dicts with pitch,
        start (beats from the clip start), length and velocity."""
        song = self.song(song_id)
        target = self.clip(song_id, track, clip)
        parsed = [n if isinstance(n, Note) else Note.model_validate(n) for n in notes]
        outside = [n for n in parsed if n.start >= target.length]
        if outside:
            raise ValueError(
                f"{len(outside)} note(s) start at or after the end of {clip} "
                f"({target.length:g} beats long), e.g. at beat {outside[0].start:g}"
            )
        self._remember(song, f"notes of {track} {clip}")
        target.notes = sorted(parsed, key=lambda n: (n.start, n.pitch))
        song.backend.update_clip(track, target)
        return self.verify(song_id)

    def set_mix(
        self,
        song_id: str,
        track: str,
        volume: float | None = None,
        pan: float | None = None,
        reverb: float | None = None,
    ) -> Mix:
        """Change any of a track's volume (0-1), pan (-1 left to 1 right) or reverb (0-1)."""
        song = self.song(song_id)
        target = self.track(song_id, track)
        changes = {k: v for k, v in {"volume": volume, "pan": pan, "reverb": reverb}.items()
                   if v is not None}  # fmt: skip
        mix = Mix.model_validate(target.mix.model_dump() | changes)
        self._remember(song, f"mix of {track}")
        song.plan = apply_patch(
            song.plan,
            [PatchOp(op="replace", path=f"/parts/{target.role}/mix", value=mix.model_dump())],
        )
        target.mix = mix
        song.backend.update_mix(track, mix)
        return mix

    def set_tempo(self, song_id: str, bpm: int) -> Report:
        song = self.song(song_id)
        plan = apply_patch(song.plan, [PatchOp(op="replace", path="/bpm", value=bpm)])
        self._remember(song, "tempo")
        song.plan = plan
        song.session.bpm = bpm
        song.backend.set_tempo(bpm)
        return self.verify(song_id)

    def undo(self, song_id: str) -> str:
        """Undo the last edit. Returns what was undone."""
        song = self.song(song_id)
        if not song.history:
            raise ValueError(f"nothing to undo in '{song_id}'")
        what, song.plan, song.session = song.history.pop()
        song.backend.load(song.session)
        return what

    def export(self, song_id: str) -> dict[str, Path]:
        """Have the backend write the song out (for the MIDI backend: .mid, .wav, .json)."""
        return self.song(song_id).backend.save()
