"""`staccato web`: the gallery page, plus making and changing songs from the browser.

It runs on this computer only (127.0.0.1) and serves the page straight from web/, the
gallery's songs from site/ (if built), and songs made here from out/web/<id>/. Making a
song takes a minute on a local model, so each make or change runs as a job in a thread,
and the page follows its progress as a stream of server-sent events. One job runs at a
time, as a local model can only answer one request at a time anyway.

    GET  /api/health                  which model is in use
    GET  /api/songs                   songs made here, newest first
    POST /api/songs                   {"text": ...} make a song; returns its job
    POST /api/songs/{id}/revisions    {"text": ...} change a song; returns its job
    GET  /api/jobs/{id}               the job's progress, as server-sent events

FastAPI documents the API at /docs.
"""

import asyncio
import json
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from staccato.brain import planner
from staccato.brain import revise as reviser
from staccato.config import Settings
from staccato.gallery import PAGE_FILES, made, rebuilt_clips, write_song
from staccato.schema import SongPlan

SONG_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


class Ask(BaseModel):
    text: str = Field(min_length=3, max_length=500, description="the request, in plain English")


class Started(BaseModel):
    job: str = Field(description="follow it at /api/jobs/{job}")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "song"


# --- songs made here ------------------------------------------------------------------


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


# --- jobs -----------------------------------------------------------------------------


@dataclass
class Job:
    id: str
    what: str
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False

    def say(self, text: str) -> None:
        self.events.append({"say": text})


class Busy(Exception):
    pass


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.all: dict[str, Job] = {}
        self.running: Job | None = None

    def start(self, what: str, work: Callable[[Job], dict]) -> Job:
        with self.lock:
            if self.running and not self.running.done:
                raise Busy(self.running.what)
            job = Job(uuid.uuid4().hex[:10], what)
            self.all[job.id] = job
            self.running = job
        threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        return job

    @staticmethod
    def _run(job: Job, work: Callable[[Job], dict]) -> None:
        try:
            job.events.append({"done": work(job)})
        except Exception as e:  # anything that stops the job goes back to the page
            job.events.append({"failed": str(e) or type(e).__name__})
        finally:
            job.done = True


def progress(job: Job, passed: str) -> Callable[[int, list[str]], None]:
    def report(n: int, problems: list[str]) -> None:
        if not problems:
            job.say(f"Try {n}: {passed}.")
            return
        job.say(f"Try {n}: {len(problems)} problem(s); sending them back to the model.")
        for p in problems[:3]:
            job.say(f"  {p[:200]}")

    return report


def make_song(text: str, settings: Settings, library: Library, job: Job) -> dict:
    job.say(f"Planning with {settings.model} (up to {settings.max_retries + 1} tries)…")
    result = planner.make_plan(text, settings, progress=progress(job, "passed every rule"))
    if result.plan is None:
        raise RuntimeError("no usable plan: every try failed the schema")
    if not result.passed:
        problems = "; ".join(result.report.lines()[:3]) if result.report else ""
        raise RuntimeError(f"the plan still breaks a rule after every try. {problems}")
    job.say("Writing the notes and the audio…")
    song_id = library.new_id(slug(result.plan.title))
    return library.save(song_id, result.plan, {"made": made(result.record)}, settings)


def change_song(song_id: str, text: str, settings: Settings, library: Library, job: Job) -> dict:
    plan, _ = library.find(song_id)
    job.say(f"Asking {settings.model} for a change to “{plan.title}”…")
    result = reviser.revise(plan, text, settings, progress=progress(job, "passed every check"))
    if not result.passed:
        raise RuntimeError("no change passed every check; the song is unchanged")
    job.say(f"The model: {result.revision.message}")
    job.say("Rebuilding the clips that changed…")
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


# --- the app --------------------------------------------------------------------------


def create_app(
    settings: Settings, source: Path = Path("web"), site: Path = Path("site")
) -> FastAPI:
    app = FastAPI(
        title="Staccato",
        summary="Make and change theory-checked songs from plain English, on this computer.",
    )
    library = Library(settings.out_dir / "web", site)
    jobs = Jobs()

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # Another site open in the browser must not start jobs on this computer.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlparse(origin).netloc != request.url.netloc:
            return JSONResponse({"detail": "requests from other sites are refused"}, 403)
        return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"model": settings.model}

    @app.get("/api/songs")
    def songs() -> dict[str, list[dict[str, Any]]]:
        return {"songs": library.songs()}

    def start(what: str, work: Callable[[Job], dict]) -> Started:
        try:
            return Started(job=jobs.start(what, work).id)
        except Busy as e:
            raise HTTPException(409, f"busy with {e}; try again when it finishes") from e

    @app.post("/api/songs", status_code=202)
    def make(ask: Ask) -> Started:
        return start(
            f"making “{ask.text}”", lambda job: make_song(ask.text, settings, library, job)
        )

    @app.post("/api/songs/{song_id}/revisions", status_code=202)
    def change(song_id: str, ask: Ask) -> Started:
        try:
            library.find(song_id)
        except KeyError as e:
            raise HTTPException(404, f"no song '{song_id}'") from e
        return start(
            f"changing {song_id}",
            lambda job: change_song(song_id, ask.text, settings, library, job),
        )

    @app.get("/api/jobs/{job_id}")
    async def follow(job_id: str) -> StreamingResponse:
        job = jobs.all.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job '{job_id}'")

        async def events():
            sent = 0
            while True:
                while sent < len(job.events):
                    yield f"data: {json.dumps(job.events[sent])}\n\n"
                    sent += 1
                if job.done and sent == len(job.events):
                    return
                await asyncio.sleep(0.2)

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(source / "index.html")

    @app.get("/{name}", include_in_schema=False)
    def page_file(name: str):
        if name in PAGE_FILES:
            return FileResponse(source / name)
        if name == "gallery.json":
            return {"songs": library.gallery()}
        raise HTTPException(404)

    app.mount("/songs", StaticFiles(directory=site / "songs", check_dir=False))
    app.mount("/local", StaticFiles(directory=library.folder))
    return app
