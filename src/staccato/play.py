"""`staccato play`: realize a song plan and write it out as MIDI, audio and JSON."""

import subprocess
import sys
import time
from pathlib import Path

from staccato.config import Settings
from staccato.log import RunRecord, append_run, timed
from staccato.realize import PART_REALIZERS, realize
from staccato.schema import load_plan
from staccato.session.audio import render_wav
from staccato.session.midi_file import write_midi
from staccato.verify import verify


def play(plan_path: str | Path, settings: Settings) -> Path:
    """Returns the path of the written .mid file.

    Raises if the plan is malformed or does not fit its genre, since neither can be
    played. Any other verifier problem is printed, and the song is played anyway so
    you can hear it.
    """
    plan_path = Path(plan_path)
    start = time.perf_counter()
    record = RunRecord(prompt=f"play {plan_path}", model="none")

    with timed(record, "load"):
        plan = load_plan(plan_path)
        record.plan = plan.model_dump(mode="json")
    with timed(record, "verify"):
        report = verify(plan, seed=settings.seed)
        record.issues_by_try = [[i.model_dump(mode="json") for i in report.issues]]
    errors = [i for i in report.errors if i.rule == "genre_fit"]
    if errors:
        record.error = "; ".join(str(e) for e in errors)
        append_run(record, settings.runs_log)
        raise ValueError(f"{plan_path} does not fit its genre:\n" + "\n".join(map(str, errors)))

    with timed(record, "realize"):
        session = realize(plan, seed=settings.seed)

    out = settings.out_dir / plan_path.stem
    with timed(record, "write"):
        midi_path = write_midi(session, out.with_suffix(".mid"))
        out.with_suffix(".session.json").write_text(session.model_dump_json(indent=1))
    with timed(record, "render"):
        renderer = render_wav(midi_path, out.with_suffix(".wav"), settings.soundfont)

    record.latency_s = round(time.perf_counter() - start, 4)
    record.passed = report.passed
    append_run(record, settings.runs_log)

    minutes, seconds = divmod(round(session.seconds), 60)
    print(f"'{session.title}': {plan.total_bars} bars at {plan.bpm} BPM, {minutes}:{seconds:02d}")
    for track in session.tracks:
        print(
            f"  {track.name:7} {track.instrument:15} "
            f"{len(track.clips):>2} clips {track.note_count:>5} notes"
        )
    waiting = [r for r in plan.parts.active() if r not in PART_REALIZERS]
    if waiting:
        print(f"  not realized yet: {', '.join(waiting)}")
    if report.errors:
        print(f"The plan has {len(report.errors)} problem(s); played anyway so you can hear:")
    for line in report.lines():
        print(f"  {line}")
    print(f"MIDI:    {midi_path}")
    print(f"Audio:   {out.with_suffix('.wav')}  ({renderer})")
    print(f"Session: {out.with_suffix('.session.json')}")
    print(f"Done in {record.latency_s:.2f}s, logged as run {record.run_id}")
    return midi_path


def open_result(midi_path: Path, how: str) -> None:
    """Open what `play` wrote: the .mid in GarageBand, or the .wav in QuickTime Player.

    Both apps are named explicitly: the default app for .wav files is often Apple Music,
    which imports the file into your library instead of just playing it.
    """
    if sys.platform != "darwin":
        print("--open only works on macOS; open the files above by hand")
        return
    if how == "garageband":
        cmd = ["open", "-a", "GarageBand", str(midi_path)]
    else:
        cmd = ["open", "-a", "QuickTime Player", str(midi_path.with_suffix(".wav"))]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Could not open it: {result.stderr.strip()}")
