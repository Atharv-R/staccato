"""Songs made on this computer: each one saved with its plan, MIDI, audio and piano roll
in out/web/<id>/, and every change saved as a new song, so earlier versions stay.

The web app and the chat agent both make and change songs through here.
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from staccato.brain import planner
from staccato.brain import revise as reviser
from staccato.config import Settings
from staccato.gallery import made, rebuilt_clips, write_song
from staccato.schema import SongPlan

SONG_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
Say = Callable[[str], None]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "song"


class Library:
    """Songs made in the browser (out/web/<id>/), and the gallery's songs (site/)."""

    def __init__(self, folder: Path, site: Path):
        self.folder = folder
        self.site = site
        self.folder.mkdir(parents=True, exist_ok=True)

    def songs(self) -> list[dict[str, Any]]:
        found = [
            json.loads(info.read_text(encoding="utf-8")) for info in self.folder.glob("*/info.json")
        ]
        return sorted(found, key=lambda s: s.get("made_at", ""), reverse=True)

    def gallery(self) -> list[dict[str, Any]]:
        index = self.site / "gallery.json"
        if not index.exists():
            return []
        return json.loads(index.read_text(encoding="utf-8"))["songs"]

    def find(self, song_id: str) -> tuple[SongPlan, dict[str, Any]]:
        if not SONG_ID.match(song_id):
            raise KeyError(song_id)
        for info in [*self.songs(), *self.gallery()]:
            if info["id"] == song_id:
                path = self._plan_path(info)
                return SongPlan.model_validate_json(path.read_text(encoding="utf-8")), info
        raise KeyError(song_id)

    def _plan_path(self, info: dict[str, Any]) -> Path:
        if info.get("local"):
            return self.folder / info["id"] / "plan.json"
        return self.site / info["files"]["plan"]

    def new_id(self, stem: str) -> str:
        taken = {s["id"] for s in [*self.songs(), *self.gallery()]}
        song_id, n = stem, 2
        while song_id in taken:
            song_id, n = f"{stem}-{n}", n + 1
        return song_id

    def save(self, song_id: str, plan: SongPlan, info: dict, settings: Settings) -> dict:
        info = {**info, "local": True, "made_at": datetime.now(UTC).isoformat()}
        folder = self.folder / song_id
        song = write_song(song_id, plan, info, folder, f"local/{song_id}", settings, local=True)
        (folder / "info.json").write_text(json.dumps(song, indent=1), encoding="utf-8")
        return song


def progress(say: Say, passed: str) -> Callable[[int, list[str]], None]:
    def report(n: int, problems: list[str]) -> None:
        if not problems:
            say(f"Try {n}: {passed}.")
            return
        say(f"Try {n}: {len(problems)} problem(s); sending them back to the model.")
        for p in problems[:3]:
            say(f"  {p[:200]}")

    return report


def make_song(text: str, settings: Settings, library: Library, say: Say) -> dict:
    say(f"Planning with {settings.model} (up to {settings.max_retries + 1} tries)…")
    result = planner.make_plan(text, settings, progress=progress(say, "passed every rule"))
    if result.plan is None:
        raise RuntimeError("no usable plan: every try failed the schema")
    if not result.passed:
        problems = "; ".join(result.report.lines()[:3]) if result.report else ""
        raise RuntimeError(f"the plan still breaks a rule after every try. {problems}")
    say("Writing the notes and the audio…")
    song_id = library.new_id(slug(result.plan.title))
    return library.save(song_id, result.plan, {"made": made(result.record)}, settings)


NOTHING = "the patch changes nothing"  # studio.revise_plan's words


class Unchanged(RuntimeError):
    """The model's last try changed nothing: most often the song already does what was
    asked ("put the chords on electric piano" when they are)."""


def change_song(song_id: str, text: str, settings: Settings, library: Library, say: Say) -> dict:
    plan, _ = library.find(song_id)
    say(f"Asking {settings.model} for a change to “{plan.title}”…")
    result = reviser.revise(plan, text, settings, progress=progress(say, "passed every check"))
    if not result.passed:
        last = result.record.issues_by_try[-1] if result.record.issues_by_try else []
        if [i.get("message") for i in last] == [NOTHING]:
            raise Unchanged("the model found nothing to change; the song may already be so")
        raise RuntimeError("no change passed every check; the song is unchanged")
    say(f"The model: {result.revision.message}")
    say("Rebuilding the clips that changed…")
    record = result.record
    info = {
        "made": made(record),
        "revision": {
            "text": text,
            "of": song_id,
            "target": record.target,
            "changed": [p for p in record.changed if not p.startswith("/request")],
            "rebuilt": rebuilt_clips(plan, result.plan, settings.seed),
            "message": result.revision.message,
        },
    }
    stem = re.sub(r"-r\d+$", "", song_id)
    return library.save(library.new_id(f"{stem}-r1"), result.plan, info, settings)
