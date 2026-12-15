"""The gallery builder: what the web page is given about each song."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from staccato import gallery
from staccato.config import Settings
from staccato.log import RunRecord
from staccato.realize import realize
from staccato.schema import SongPlan
from staccato.studio import backend

ROOT = Path(__file__).parent.parent
RAINY = ROOT / "examples/plans/good/lofi_d_minor_rainy_window.json"


@pytest.fixture
def plan():
    return SongPlan.model_validate_json(RAINY.read_text(encoding="utf-8"))


def test_the_roll_has_every_note_in_song_beats(plan):
    session = realize(plan, seed=7)
    rolled = gallery.roll(session)
    assert rolled["bpm"] == session.bpm
    assert [t["name"] for t in rolled["tracks"]] == [t.name for t in session.tracks]
    for track, rolled_track in zip(session.tracks, rolled["tracks"], strict=True):
        assert len(rolled_track["notes"]) == sum(len(c.notes) for c in track.clips)
        # A note's start is counted from the start of the song, not of its clip.
        last = track.clips[-1]
        if last.notes:
            start, length, pitch, velocity = rolled_track["notes"][-1]
            assert start == pytest.approx(last.start + last.notes[-1].start, abs=1e-3)
            assert pitch == last.notes[-1].pitch


def test_describe_spells_the_chords_and_reports_the_checks(plan):
    info = gallery.describe(plan, seed=7)
    assert info["title"] == plan.title
    assert info["key"] == f"{plan.key} {plan.mode}"
    assert info["bars"] == plan.total_bars
    assert info["passes"] is True
    assert [a["section"] for a in info["arrangement"]] == plan.form
    assert info["arrangement"][-1]["fill"] == "none"
    first = info["sections"][0]["chords"][0]
    assert first["rn"] == plan.sections[0].chords[0].rn
    assert all(name.strip() for name in first["notes"].split("-"))
    assert set(info["parts"]) == set(plan.parts.active())
    json.dumps(info)  # the page reads it as JSON


def test_made_by_hand():
    assert gallery.made(None) == {"by": "hand"}


def test_made_lists_what_each_try_broke():
    record = RunRecord(
        prompt="a song",
        model="ollama/qwen3.5:9b",
        issues_by_try=[
            [
                {"rule": "in_key", "message": "C# is not in C major"},
                {"rule": "in_key", "message": "G# is not in C major"},
                {"stage": "schema", "message": "bars is missing"},
            ],
            [],
        ],
        code_fixes=["try 1: renamed the second 'chorus' to 'chorus_2'"],
        latency_s=41.6,
        tokens_in=5000,
        tokens_out=1200,
        passed=True,
    )
    info = gallery.made(record)
    assert info["tries"] == [
        {"broke": ["in_key", "schema"], "notes": []},
        {"broke": [], "notes": []},
    ]
    assert info["code_fixes"] == ["renamed the second 'chorus' to 'chorus_2'"]
    assert info["seconds"] == 42
    assert info["tokens"] == 6200


def test_made_keeps_a_revisions_problems_as_notes():
    record = RunRecord(
        kind="revise",
        prompt="brighter chorus",
        model="ollama/qwen3.5:9b",
        issues_by_try=[[{"stage": "revise", "message": "x" * 300}], []],
        passed=True,
    )
    first = gallery.made(record)["tries"][0]
    assert first["broke"] == []
    assert first["notes"] == ["x" * 160]


def fake_render(midi: Path, wav: Path, soundfont) -> str:
    wav.write_bytes(b"RIFF")
    return "fluidsynth"


def fake_m4a(wav: Path) -> Path:
    return wav.rename(wav.with_name("audio.m4a"))


@pytest.fixture
def no_audio(monkeypatch):
    """Rendering and compressing take FluidSynth and macOS; the tests skip both."""
    monkeypatch.setattr(backend, "render_wav", fake_render)
    monkeypatch.setattr(gallery, "to_m4a", fake_m4a)


def test_write_song_needs_fluidsynth(plan, tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "render_wav", lambda midi, wav, sf: "basic")
    with pytest.raises(RuntimeError, match="FluidSynth"):
        gallery.write_song("rainy", plan, {}, tmp_path / "rainy", "songs/rainy", Settings())


def test_build_writes_the_page_and_each_song(tmp_path, monkeypatch, no_audio):
    monkeypatch.chdir(ROOT)  # the builder reads eval/ from the repository root
    source = tmp_path / "web"
    source.mkdir()
    for name in gallery.PAGE_FILES:
        shutil.copy(ROOT / "web" / name, source / name)
    config = yaml.safe_load((ROOT / "web/gallery.yaml").read_text(encoding="utf-8"))
    config["songs"] = config["songs"][:1]
    config["revisions"] = config["revisions"][:1]
    config.pop("listen_runs", None)  # the listening test has its own test
    (source / "gallery.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")

    site = gallery.build(Settings(), source=source, site=tmp_path / "site", say=lambda _: None)

    for name in gallery.PAGE_FILES:
        assert (site / name).exists()
    songs = json.loads((site / "gallery.json").read_text(encoding="utf-8"))["songs"]
    song_id, revision_id = config["songs"][0], config["revisions"][0]
    assert [s["id"] for s in songs] == [song_id, f"{revision_id}-before", f"{revision_id}-after"]
    for song in songs:
        for path in song["files"].values():
            assert (site / path).exists(), path
    before, after = songs[1], songs[2]
    assert before["made"] == {"by": "hand"}
    assert before["revised_as"] == after["id"]
    assert after["revision"]["of"] == before["id"]
    assert not any(p.startswith("/request") for p in after["revision"]["changed"])
    assert songs[0]["made"]["tries"]


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return done.stdout.decode().strip()


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_publish_replaces_the_gh_pages_branch_and_leaves_the_rest(tmp_path, monkeypatch):
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "test@example.com")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("site/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "start")
    site = repo / "site"
    (site / "songs/a").mkdir(parents=True)
    (site / "gallery.json").write_text("{}")
    (site / "songs/a/roll.json").write_text("[]")
    monkeypatch.chdir(repo)

    gallery.publish(Path("site"))
    (site / "songs/a/roll.json").write_text("[1]")
    commit = gallery.publish(Path("site"))

    assert git(repo, "rev-parse", "gh-pages") == commit
    assert git(repo, "ls-tree", "-r", "--name-only", "gh-pages").split() == [
        "gallery.json",
        "songs/a/roll.json",
    ]
    assert git(repo, "show", "gh-pages:songs/a/roll.json") == "[1]"
    assert git(repo, "rev-list", "--count", "gh-pages") == "1"  # replaced, not stacked
    assert git(repo, "branch", "--show-current") == "main"
    assert git(repo, "status", "--porcelain") == ""


def test_publish_needs_a_built_site(tmp_path):
    with pytest.raises(RuntimeError, match="build the gallery first"):
        gallery.publish(tmp_path)


def test_the_page_is_the_staccato_player():
    page = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "<title>Staccato" in page and '<script src="app.js">' in page
    for hook in ('id="player"', 'id="list"', 'class="chat-log"', 'class="listen-link"'):
        assert hook in page, hook  # app.js needs each of these
