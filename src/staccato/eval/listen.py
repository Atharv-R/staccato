"""A blind listening test: does the model's written-out melody beat the code's?

Each song is rendered twice over the same chords, bass and drums: once with the tunes
the model wrote, once with them taken out, so the plan's short motif plays instead (the
code-built melody). The two go in random order as A and B. The listener picks the better
melody for each song, then reveals which was which.

The page (listen.html, next to this file) is one self-contained file, so it opens
straight from disk. The answer key is
in it, but hidden until Reveal; picks are kept in the browser until then.
"""

import base64
import html
import json
import random
from pathlib import Path

from staccato.config import Settings
from staccato.gallery import write_song
from staccato.log import read_runs
from staccato.schema import SongPlan


def without_tunes(plan: SongPlan) -> SongPlan:
    """The same plan, with the melody left to its motif."""
    copy = plan.model_copy(deep=True)
    for section in copy.sections:
        section.tune = None
    return copy


def plans_with_tunes(results: Path, limit: int | None = None) -> list[SongPlan]:
    """Passing plans from a run file that wrote at least one tune, latest run per prompt."""
    latest = {r.prompt: r for r in read_runs(results) if r.error is None}
    plans = []
    for record in latest.values():
        if record.passed and record.plan:
            plan = SongPlan.model_validate(record.plan)
            if any(s.tune for s in plan.sections):
                plans.append(plan)
    return plans[:limit] if limit else plans


def build_listening_test(
    plans: list[SongPlan], settings: Settings, out: Path, seed: int = 0, say=print
) -> Path:
    """Render every song both ways into `out`, and write out/index.html."""
    rng = random.Random(seed)
    pairs, key = [], {}
    for n, plan in enumerate(plans, start=1):
        order = ["tune", "motif"]
        rng.shuffle(order)
        versions = {"tune": plan, "motif": without_tunes(plan)}
        audio = {}
        for side, which in zip("AB", order, strict=True):
            song_id = f"song{n:02d}{side.lower()}"
            song = write_song(song_id, versions[which], {}, out / song_id, song_id, settings)
            audio[side] = song["files"]["audio"]
        pairs.append({"n": n, "genre": plan.genre, "prompt": plan.request.text, **audio})
        key[n] = order
        say(f"  {n}. {plan.request.text}")
    page = PAGE.replace("{{pairs}}", html.escape(json.dumps(pairs), quote=True)).replace(
        "{{key}}", base64.b64encode(json.dumps(key).encode()).decode()
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"


PAGE = (Path(__file__).parent / "listen.html").read_text(encoding="utf-8")
