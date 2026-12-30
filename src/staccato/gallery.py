"""`staccato gallery`: build the static web player and gallery in site/.

The page itself (HTML, CSS, JavaScript) lives in web/ and is copied as is. For each
song listed in web/gallery.yaml this writes, in site/songs/<id>/:

    audio.m4a    the song through FluidSynth, compressed for the web (macOS afconvert)
    song.mid     for any DAW
    plan.json    the song plan
    roll.json    every note in beats, by track, for the piano roll

and site/gallery.json, with what the page shows about each song: the prompt, how many
tries it took and what each try broke, what code fixed, the rule breaks it declared and
why, and its chords. Everything comes from the run logs, so the page and the eval
results always agree. If gallery.yaml names `listen_runs`, the blind listening test is
built in site/listen/ too.
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml

from staccato import trace
from staccato.config import Settings
from staccato.eval.cases import load_cases
from staccato.eval.revisions import load_revision_cases
from staccato.genres import load_genre
from staccato.log import RunRecord, read_runs
from staccato.realize import realize
from staccato.realize.arrangement import arrange
from staccato.schema import SongPlan
from staccato.session.model import Session
from staccato.studio.backend import MidiFileBackend
from staccato.studio.studio import rebuild_changed
from staccato.theory import spell_chord
from staccato.verify import verify

PAGE_FILES = ("index.html", "style.css", "app.js")


def roll(session: Session) -> dict[str, Any]:
    """The session, slimmed for the piano roll: notes as [start, length, pitch, velocity]
    with start in beats from the start of the song."""
    return {
        "bpm": session.bpm,
        "length": session.length,
        "markers": [m.model_dump() for m in session.markers],
        "tracks": [
            {
                "name": t.name,
                "instrument": t.instrument,
                "drums": t.is_drum,
                "clips": [
                    {"name": c.name, "start": c.start, "length": c.length} for c in t.clips
                ],  # fmt: skip
                "notes": [
                    [round(c.start + n.start, 3), round(n.length, 3), n.pitch, n.velocity]
                    for c in t.clips
                    for n in c.notes
                ],
            }
            for t in session.tracks
        ],
    }


def describe(plan: SongPlan, seed: int) -> dict[str, Any]:
    """What the page shows about a plan: its facts, sections and checks."""
    report = verify(plan, seed=seed)
    return {
        "title": plan.title,
        "genre": plan.genre,
        "key": f"{plan.key} {plan.mode}",
        "bpm": plan.bpm,
        "bars": plan.total_bars,
        "prompt": plan.request.text,
        "form": plan.form,
        "arrangement": [a.describe() for a in arrange(plan, load_genre(plan.genre), seed)],
        "sections": [
            {
                "name": s.name,
                "bars": s.bars,
                "energy": s.energy,
                "mute": s.mute,
                "chords": [
                    {
                        "rn": c.rn,
                        "notes": "-".join(spell_chord(c.rn, plan.key, plan.mode)),
                        "beats": c.beats,
                    }
                    for c in s.chords
                ],  # fmt: skip
            }
            for s in plan.sections
        ],
        "parts": {
            role: getattr(plan.parts, role).model_dump(
                include={"pattern", "kit", "instrument", "voicing", "rhythm", "pitch_range"}
            )
            for role in plan.parts.active()
        },
        "on_purpose": [
            {"rule": i.rule, "where": i.where, "why": i.reason} for i in report.accepted
        ],
        "warnings": [str(i) for i in report.warnings],
        "passes": report.passed,
    }


def made(record: RunRecord | None) -> dict[str, Any]:
    """How the song was made: the tries, what each broke, what code fixed."""
    if record is None:
        return {"by": "hand"}
    tries = []
    for issues in record.issues_by_try:
        # Plan runs name the rules each try broke; revision runs keep the problem itself.
        rules = sorted({i["rule"] for i in issues if i.get("rule")})
        stages = sorted(
            {i["stage"] for i in issues if not i.get("rule") and i.get("stage") != "revise"}
        )
        notes = [i["message"][:160] for i in issues if i.get("stage") == "revise"][:2]
        tries.append({"broke": rules + stages, "notes": notes})
    return {
        "by": record.model,
        "tries": tries,
        "seconds": round(record.latency_s),
        "tokens": record.tokens_in + record.tokens_out,
        "cost": round(record.cost_usd, 4),
        "code_fixes": [f.split(": ", 1)[-1] for f in record.code_fixes],
        "repaired": record.repaired,
    }


def to_m4a(wav: Path) -> Path:
    """Compress the .wav for the web with macOS's afconvert (AAC, 128 kbps)."""
    m4a = wav.with_name("audio.m4a")
    if not shutil.which("afconvert"):
        raise RuntimeError("afconvert (built into macOS) is needed to compress the audio")
    subprocess.run(
        ["afconvert", "-f", "m4af", "-d", "aac", "-b", "128000", str(wav), str(m4a)],
        check=True,
        capture_output=True,
    )
    wav.unlink()
    return m4a


def rebuilt_clips(before: SongPlan, after: SongPlan, seed: int) -> list[str]:
    """The clips ("track/clip") a change from `before` to `after` rebuilds."""
    return rebuild_changed(realize(before, seed=seed), before, after, seed).rebuilt


def write_song(
    song_id: str,
    plan: SongPlan,
    info: dict,
    folder: Path,
    url: str,
    settings: Settings,
    local: bool = False,
) -> dict[str, Any]:
    """Write one song's files to `folder`, served at `url`. The gallery needs FluidSynth
    and compresses the audio; a song made `local`ly keeps whatever audio it gets, as .wav."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    with trace.span("tool", "realize the plan as notes"):
        session = realize(plan, seed=settings.seed)
    backend = MidiFileBackend(folder / "song", settings.soundfont)
    backend.load(session)
    with trace.span("tool", "write the MIDI and render the audio"):
        written = backend.save()
    if local:
        audio = written["audio"].rename(folder / "audio.wav")
    elif backend.renderer != "fluidsynth":
        raise RuntimeError(
            "the gallery needs FluidSynth and the SoundFont in config.yaml; without them "
            "the audio is sine tones with no drums"
        )
    else:
        audio = to_m4a(written["audio"])
    written["session"].unlink()
    (folder / "roll.json").write_text(json.dumps(roll(session)), encoding="utf-8")
    (folder / "plan.json").write_text(
        plan.model_dump_json(indent=2, exclude_defaults=True) + "\n", encoding="utf-8"
    )
    minutes, seconds = divmod(round(session.seconds), 60)
    return {
        "id": song_id,
        **describe(plan, settings.seed),
        **info,
        "length": f"{minutes}:{seconds:02d}",
        "files": {
            "audio": f"{url}/{audio.name}",
            "midi": f"{url}/song.mid",
            "plan": f"{url}/plan.json",
            "roll": f"{url}/roll.json",
        },
    }


def build(settings: Settings, source: Path = Path("web"), site: Path = Path("site"),
          say=print) -> Path:  # fmt: skip
    config = yaml.safe_load((source / "gallery.yaml").read_text(encoding="utf-8"))
    site.mkdir(parents=True, exist_ok=True)
    for name in PAGE_FILES:
        shutil.copy(source / name, site / name)

    cases = {c.id: c for c in load_cases(Path("eval/prompts.jsonl"))}
    runs = {r.prompt: r for r in read_runs(Path(config["model_runs"])) if r.error is None}

    def song(song_id: str, plan: SongPlan, info: dict) -> dict[str, Any]:
        url = f"songs/{song_id}"
        return write_song(song_id, plan, info, site / url, url, settings)

    songs = []
    for case_id in config.get("songs", []):
        record = runs.get(cases[case_id].text)
        if record is None or not record.passed:
            raise ValueError(f"{case_id}: no passing run in {config['model_runs']}")
        plan = SongPlan.model_validate(record.plan)
        songs.append(song(case_id, plan, {"made": made(record)}))
        say(f"  {case_id}: {plan.title}")

    revision_cases = {c.id: c for c in load_revision_cases(Path("eval/revisions.jsonl"))}
    revision_runs = {r.prompt: r for r in read_runs(Path(config["revision_runs"]))}
    for case_id in config.get("revisions", []):
        case = revision_cases[case_id]
        record = revision_runs.get(case.text)
        if record is None or not record.passed:
            raise ValueError(f"{case_id}: no passing revision in {config['revision_runs']}")
        before, after = case.base(), SongPlan.model_validate(record.plan)
        rebuilt = rebuilt_clips(before, after, settings.seed)
        first = song(f"{case_id}-before", before, {"made": made(None)})
        second = song(
            f"{case_id}-after",
            after,
            {
                "made": made(record),
                "revision": {
                    "text": case.text,
                    "of": first["id"],
                    "target": record.target,
                    "changed": [p for p in record.changed if not p.startswith("/request")],
                    "rebuilt": rebuilt,
                },
            },
        )
        first["revised_as"] = second["id"]
        songs += [first, second]
        say(f"  {case_id}: “{case.text}” on {before.title}")

    index: dict[str, Any] = {"songs": songs}
    if config.get("listen_runs"):
        index["listen"] = build_listen(Path(config["listen_runs"]), settings, site, say)
    (site / "gallery.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    (site / ".nojekyll").write_text("", encoding="utf-8")  # GitHub Pages: serve as is
    return site


def build_listen(run: Path, settings: Settings, site: Path, say=print) -> str:
    """The blind listening test in site/listen/, from the songs in `run` with tunes."""
    from staccato.eval.listen import build_listening_test, plans_with_tunes

    plans = plans_with_tunes(run)
    if not plans:
        raise ValueError(f"listen_runs: no passing songs with tunes in {run}")
    say(f"  the listening test: {len(plans)} songs, each with two melodies")
    build_listening_test(plans, settings, site / "listen", say=lambda _: None)
    return "listen/"


def _git(*args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["git", *args], check=True, capture_output=True, text=True, env=env)
    return done.stdout.strip()


def publish(site: Path = Path("site"), branch: str = "gh-pages") -> str:
    """Commit the built site as the only commit on `branch`, for GitHub Pages.

    The branch holds the site and nothing else, and each publish replaces it (no parent),
    so old audio never piles up in the repository. Your own branch, files and index are
    not touched. Push it with `git push --force origin gh-pages`."""
    import os
    import tempfile

    if not (site / "gallery.json").exists():
        raise RuntimeError(f"{site}/ has no gallery.json: build the gallery first")
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        _git(f"--work-tree={site.resolve()}", "add", "--all", "--force", ".", env=env)
        tree = _git("write-tree", env=env)
    source = _git("rev-parse", "--short", "HEAD")
    if _git("status", "--porcelain", "--", "web", "src", "eval", "config.yaml"):
        source += ", with changes not yet committed"
    commit = _git("commit-tree", tree, "-m", f"Gallery built from {source}")
    _git("update-ref", f"refs/heads/{branch}", commit)
    return commit
