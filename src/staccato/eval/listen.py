"""A blind listening test: does the model's written-out melody beat the code's?

Each song is rendered twice over the same chords, bass and drums: once with the tunes
the model wrote, once with them taken out, so the plan's short motif plays instead (the
code-built melody). The two go in random order as A and B. The listener picks the better
melody for each song, then reveals which was which.

The page (listen.html, next to this file) is one self-contained file, so it opens
straight from disk, and `staccato gallery` puts it online next to the gallery. Each
listener gets their own song order and A/B sides. The answer key is in the page, hidden
until every song has a pick. At the end the page shows a result line,

    staccato-listen <set> model=10 code=3 same=1 picks=tttcsttt...

which the listener sends back. Pasted into eval/listeners.txt (one per line, optionally
after a name and a colon; "author:" or "me:" marks the author's own), `eval report`
adds them up. `picks` has one letter per song, in build order: t for the model's tune,
c for the code's melody, s for about the same.
"""

import base64
import hashlib
import html
import json
import math
import random
import re
from dataclasses import dataclass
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
    page = (
        PAGE.replace("{{pairs}}", html.escape(json.dumps(pairs), quote=True))
        .replace("{{key}}", base64.b64encode(json.dumps(key).encode()).decode())
        .replace("{{set}}", set_id(plans))
        .replace("{{count}}", str(len(plans)))
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"


def set_id(plans: list[SongPlan]) -> str:
    """A short name for this set of songs, so results from different sets never mix."""
    prompts = json.dumps([p.request.text for p in plans])
    return hashlib.sha1(prompts.encode()).hexdigest()[:6]


# --- results -------------------------------------------------------------------------------

LINE = re.compile(
    r"staccato-listen\s+(?P<set>[0-9a-f]{6})\s+model=(?P<model>\d+)\s+code=(?P<code>\d+)"
    r"\s+same=(?P<same>\d+)(?:\s+picks=(?P<picks>[tcs]+))?"
)
AUTHOR = {"author", "me"}


@dataclass
class Listener:
    name: str  # what came before the line, if anything
    set: str
    model: int  # songs where the model's tune was preferred
    code: int
    same: int
    picks: str  # one letter per song, or "" when only the counts are known

    @property
    def author(self) -> bool:
        return self.name.lower() in AUTHOR


def read_listeners(path: Path) -> list[Listener]:
    """Every result line in the file. Lines without one (notes, blanks) are skipped."""
    if not path.exists():
        return []
    listeners = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#") or not (m := LINE.search(line)):
            continue
        name = line[: m.start()].strip().rstrip(":").strip()
        listeners.append(
            Listener(
                name, m["set"], int(m["model"]), int(m["code"]), int(m["same"]), m["picks"] or ""
            )  # fmt: skip
        )
    return listeners


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact sign test: how likely a split at least this uneven is, if neither
    melody were really better. Ties are left out before calling."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = max(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k, n + 1)) / 2**n
    return min(1.0, 2 * tail)


PAGE = (Path(__file__).parent / "listen.html").read_text(encoding="utf-8")
