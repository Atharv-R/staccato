"""Staccato's MCP server: the Studio as tools any MCP client can call.

Run it with `staccato serve` (stdio). An MCP client (Claude Desktop, Claude Code, an
IDE, or Staccato's own agent later) can then open a song plan, read and edit its
notes, mix and tempo, check it against every rule, undo, and export it. Every edit
returns the verifier report, so a client always knows whether the song still holds up.

Nothing here prints: on stdio, standard output belongs to the protocol.
"""

import functools
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from staccato.schema.models import PatchOp
from staccato.session.model import Note
from staccato.studio.studio import OpenSong, Studio
from staccato.theory import midi_name

BEATS_PER_BAR = 4

INSTRUCTIONS = """\
Staccato is a music producer's studio. A song starts as a song plan (JSON: key, tempo,
sections, chords as Roman numerals, parts) and is realized into tracks of MIDI notes.

Typical flow: list_plans, open_plan, get_song to see tracks and clips, get_clip to read
notes, then edit with set_clip_notes, set_mix or set_tempo. Every edit returns a verifier
report: errors break a rule (each names the rule and where), warnings are unusual but
allowed, accepted issues are rule-breaks the plan declares on purpose. undo reverts the
last edit. export writes the song (a .mid file any DAW opens, a .wav, and the session).

Time is in beats (4 per bar); a note's start is in beats from the start of its clip.
Pitches are MIDI numbers (60 = C4).
"""


def _song_summary(song: OpenSong) -> dict[str, Any]:
    plan, session = song.plan, song.session
    return {
        "song_id": song.id,
        "title": plan.title,
        "genre": plan.genre,
        "key": f"{plan.key} {plan.mode}",
        "bpm": plan.bpm,
        "bars": plan.total_bars,
        "sections": [
            {"name": m.name, "bar": int(m.start // BEATS_PER_BAR) + 1} for m in session.markers
        ],
        "tracks": [
            {
                "name": t.name,
                "instrument": t.instrument,
                "mix": t.mix.model_dump(),
                "clips": [
                    {
                        "name": c.name,
                        "bar": int(c.start // BEATS_PER_BAR) + 1,
                        "bars": c.length / BEATS_PER_BAR,
                        "notes": len(c.notes),
                    }
                    for c in t.clips
                ],
            }
            for t in session.tracks
        ],
    }


def _explained(fn):
    """Errors we expect (a missing file, an unknown clip, a note outside its clip, a
    plan that fails validation) go back to the client with their message. Anything
    else is a crash, and the SDK hides its details from the client."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, FileNotFoundError, RuntimeError) as e:
            raise ToolError(str(e)) from e

    return wrapper


def build_server(studio: Studio, plans_folder: Path = Path("examples/plans")) -> MCPServer:
    server = MCPServer(name="staccato", instructions=INSTRUCTIONS)

    def tool(fn):
        return server.tool(structured_output=True)(_explained(fn))

    @tool
    def list_plans() -> list[str]:
        """The song plan files available to open."""
        return sorted(str(p) for p in plans_folder.glob("**/*.json"))

    @tool
    def open_plan(path: str) -> dict[str, Any]:
        """Open a song plan: realize it into tracks and clips. Returns the song overview,
        including the song_id the other tools take."""
        return _song_summary(studio.open_plan(path))

    @tool
    def list_songs() -> list[dict[str, Any]]:
        """The songs open in this studio."""
        return [{"song_id": s.id, "title": s.plan.title} for s in studio.songs.values()]

    @tool
    def get_song(song_id: str) -> dict[str, Any]:
        """A song's overview: key, tempo, sections, and each track's mix and clips."""
        return _song_summary(studio.song(song_id))

    @tool
    def get_clip(song_id: str, track: str, clip: str) -> dict[str, Any]:
        """Every note in one clip. `names` gives each note's pitch as a name (C4, F#3)."""
        found = studio.clip(song_id, track, clip)
        return {
            "clip": found.name,
            "length_beats": found.length,
            "notes": [n.model_dump() for n in found.notes],
            "names": [midi_name(n.pitch) for n in found.notes],
        }

    @tool
    def set_clip_notes(song_id: str, track: str, clip: str, notes: list[Note]) -> dict[str, Any]:
        """Replace every note in a clip, then check the song. Each note has pitch (MIDI),
        start (beats from the clip start), length (beats) and velocity (1-127)."""
        return studio.set_clip_notes(song_id, track, clip, notes).summary()

    @tool
    def set_mix(
        song_id: str,
        track: str,
        volume: float | None = None,
        pan: float | None = None,
        reverb: float | None = None,
    ) -> dict[str, Any]:
        """Change a track's volume (0-1), pan (-1 left to 1 right) or reverb (0-1).
        Leave out what should not change."""
        return studio.set_mix(song_id, track, volume, pan, reverb).model_dump()

    @tool
    def set_tempo(song_id: str, bpm: int) -> dict[str, Any]:
        """Change the tempo (40-200 BPM), then check the song: the request may have
        asked for a tempo."""
        return studio.set_tempo(song_id, bpm).summary()

    @tool
    def get_plan(song_id: str) -> dict[str, Any]:
        """The song's plan as JSON: what revise_plan's paths point into. Sections are a
        list, so /sections/2 is the third section in `sections` (not in `form`)."""
        return studio.song(song_id).plan.model_dump(mode="json", exclude_defaults=True)

    @tool
    def revise_plan(song_id: str, target: str, ops: list[PatchOp]) -> dict[str, Any]:
        """Revise the song's plan with JSON Patch ops (add, remove, replace). `target` is
        the one part of the plan the revision changes, as a JSON Pointer such as
        /sections/2 (a section, every time it plays) or /parts/melody; every op must be
        inside it, except adding to /deviations to declare a deliberate rule break. Only
        the clips whose notes change are rebuilt; hand-edited clips elsewhere are kept.
        Returns what changed, the rebuilt clips and the verifier report."""
        revised, report = studio.revise(song_id, ops, target)
        return {"changed": revised.changed, "rebuilt": revised.rebuilt, **report.summary()}

    @tool
    def verify(song_id: str) -> dict[str, Any]:
        """Check the song against every rule. Errors name the rule, where, and a fix."""
        return studio.verify(song_id).summary()

    @tool
    def undo(song_id: str) -> dict[str, Any]:
        """Undo the last edit to a song."""
        return {"undone": studio.undo(song_id)}

    @tool
    def export(song_id: str) -> dict[str, Any]:
        """Write the song out: a .mid file any DAW opens, a .wav to listen to, and the
        session JSON. Returns the file paths."""
        return {kind: str(path) for kind, path in studio.export(song_id).items()}

    return server
