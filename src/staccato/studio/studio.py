"""The Studio: open songs, edit them, check every edit, undo, export.

It holds each open song as its plan (the intent) and its session (the notes). Edits
go through here so that three things always happen together:

1. the change is validated (a note must fit its clip, a tempo must be 40-200 BPM),
2. the backend hears about it (a live DAW updates as you edit),
3. the verifiers check the result, and the report comes back with the edit.

Tempo and mix live in both the plan and the session, and are kept in step. Notes live
only in the session. A revision of the plan rebuilds only the clips whose notes it
changes, so notes edited by hand elsewhere are kept.
"""

from dataclasses import dataclass, field
from pathlib import Path

from staccato.config import Settings
from staccato.realize import realize
from staccato.schema import Mix, SongPlan, load_plan
from staccato.schema.models import PatchOp
from staccato.schema.patch import (
    apply_ops,
    apply_patch,
    changed_paths,
    form_cleanup,
    melody_cleanup,
    scope_problems,
)
from staccato.session.model import Clip, Note, Session, Track
from staccato.studio.backend import Backend, MidiFileBackend
from staccato.verify import Report, verify
from staccato.verify.style import _in_key, in_key_alternative


@dataclass
class Revised:
    plan: SongPlan
    session: Session
    changed: list[str]  # JSON Pointers into the plan
    rebuilt: list[str]  # clips whose notes changed, as "track/clip"


def follow_request(old: SongPlan, new: SongPlan) -> SongPlan:
    """The person's newest words win: if a revision changes the tempo, key, mode or
    length the original request pinned, or drops the melody it asked for, the request
    now asks for the new value. Without
    this, "make it faster" would break the request_honoured rule."""
    req = new.request.model_copy()
    for name in ("bpm", "key", "mode", "genre"):
        if getattr(req, name) is not None and getattr(new, name) != getattr(old, name):
            setattr(req, name, getattr(new, name))
    if req.length_bars is not None and new.total_bars != old.total_bars:
        req.length_bars = new.total_bars
    req.melody = req.melody and new.parts.melody is not None  # "drop the melody"
    return new.model_copy(update={"request": req})


def rebuild_changed(current: Session, old: SongPlan, new: SongPlan, seed: int) -> Revised:
    """Realize the new plan, but keep each current clip whose notes the revision does not
    change (compared with the old plan realized fresh), so hand edits survive."""
    before, after = realize(old, seed=seed), realize(new, seed=seed)
    kept = {(t.name, c.name): c for t in current.tracks for c in t.clips}
    fresh = {(t.name, c.name): c for t in before.tracks for c in t.clips}
    rebuilt = []
    for track in after.tracks:
        for i, clip in enumerate(track.clips):
            key = (track.name, clip.name)
            if key in kept and fresh.get(key) == clip:
                track.clips[i] = kept[key].model_copy(deep=True)
            else:
                rebuilt.append(f"{track.name}/{clip.name}")
    changed = changed_paths(old.model_dump(mode="json"), new.model_dump(mode="json"))
    return Revised(new, after, changed, rebuilt)


def revise_plan(plan: SongPlan, ops: list[PatchOp], target: str) -> SongPlan:
    """Apply a revision: every op inside `target`, the result valid. Raises ValueError
    (or pydantic's ValidationError) with what is wrong."""
    old = plan.model_dump(mode="json")
    problems = scope_problems(old, ops, target)
    if problems:
        raise ValueError("; ".join(problems))
    new = SongPlan.model_validate(form_cleanup(old, apply_ops(old, melody_cleanup(plan, ops))))
    if new == plan:
        raise ValueError("the patch changes nothing")
    if not any(op.path.startswith("/sections") and "/chords" in op.path for op in ops):
        new = follow_mode(plan, new)
    return follow_request(plan, new)


def _same_degree(rn: str, key: str, mode: str) -> str:
    """The key's own chord on the degree, except that a diminished seventh-degree chord
    (minor's VII, moved to major) becomes V: it leads home the same way, and sounds it."""
    chord = in_key_alternative(rn, key, mode)
    if chord.startswith("vii") and ("o" in chord or "ø" in chord):
        return "V7" if "7" in rn else "V"
    return chord


def follow_mode(old: SongPlan, new: SongPlan) -> SongPlan:
    """When a revision switches the song between major and minor ("make it happier")
    and leaves the chords alone, each chord the new key does not hold becomes the one it
    builds on the same degree: i in minor is I in major. One path, /mode, can then make
    the change, and the progression keeps its shape. A melody's tunes are scale degrees,
    so they follow by themselves."""
    if new.mode == old.mode:
        return new
    sections = []
    for s in new.sections:
        chords = [
            c if _in_key(c.rn, new.key, new.mode)
            else c.model_copy(update={"rn": _same_degree(c.rn, new.key, new.mode)})
            for c in s.chords
        ]  # fmt: skip
        sections.append(s.model_copy(update={"chords": chords}))
    return SongPlan.model_validate(new.model_copy(update={"sections": sections}).model_dump())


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

    def revise(self, song_id: str, ops: list, target: str) -> tuple[Revised, Report]:
        """Change the plan with JSON Patch ops, all inside `target` (a JSON Pointer such
        as /sections/2 or /parts/drums), then rebuild only the clips that change."""
        song = self.song(song_id)
        parsed = [op if isinstance(op, PatchOp) else PatchOp.model_validate(op) for op in ops]
        new_plan = revise_plan(song.plan, parsed, target)
        revised = rebuild_changed(song.session, song.plan, new_plan, self.settings.seed)
        self._remember(song, f"revision of {target}")
        song.plan, song.session = revised.plan, revised.session
        song.backend.load(song.session)
        return revised, self.verify(song_id)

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
