"""Hard rules: a plan must fit its genre and give the person what they asked for."""

from staccato.genres.check import check_against_genre
from staccato.schema import ProducerNote, SongPlan
from staccato.schema.models import PatchOp
from staccato.theory import pitch_class
from staccato.verify.report import Issue


def genre_fit(plan: SongPlan) -> list[Issue]:
    """The genre check: patterns the genre defines (errors), usual tempo (warning)."""
    return [
        Issue(
            rule="genre_fit",
            tier="hard",
            status=g.level,
            where=g.where,
            message=g.message,
        )
        for g in check_against_genre(plan)
    ]


def _replace(path: str, value, message: str) -> ProducerNote:
    return ProducerNote(message=message, patch=[PatchOp(op="replace", path=path, value=value)])


def length_tolerance(bars: int) -> int:
    """How far a song may be from a requested length: 10%, at least 4 bars."""
    return max(4, round(bars * 0.1))


def request_honoured(plan: SongPlan) -> list[Issue]:
    """Everything the request pinned down (genre, key, mode, tempo, length, a melody) is
    in the plan."""
    req = plan.request
    issues: list[Issue] = []

    def problem(where: str, message: str, fix: ProducerNote | None = None) -> None:
        issues.append(
            Issue(rule="request_honoured", tier="hard", where=where, message=message, fix=fix)
        )

    if req.genre and req.genre != plan.genre:
        problem("genre", f"the request asks for {req.genre}, the plan is {plan.genre}")

    # The same note spelled differently (D# and Eb) is the same key.
    if req.key and pitch_class(req.key) != pitch_class(plan.key):
        problem(
            "key",
            f"the request asks for {req.key}, the plan is in {plan.key}",
            # Chords are Roman numerals, so changing the key transposes the whole song.
            _replace("/key", req.key, f"set the key to {req.key}"),
        )

    if req.mode and req.mode != plan.mode:
        problem(
            "mode",
            f"the request asks for {req.mode}, the plan is {plan.mode}; "
            "the chords need rewriting for the new mode",
        )

    if req.bpm is not None and req.bpm != plan.bpm:
        problem(
            "bpm",
            f"the request asks for {req.bpm} BPM, the plan uses {plan.bpm}",
            _replace("/bpm", req.bpm, f"set the tempo to {req.bpm} BPM"),
        )

    if req.melody and plan.parts.melody is None:
        problem(
            "parts.melody",
            "the request asks for a melody; write parts.melody and a tune for each section "
            "where it plays",
        )

    if req.length_bars is not None:
        off = plan.total_bars - req.length_bars
        if abs(off) > length_tolerance(req.length_bars):
            longer = "longer" if off > 0 else "shorter"
            problem(
                "form",
                f"the request asks for about {req.length_bars} bars; the form plays "
                f"{plan.total_bars}, {abs(off)} {longer}",
            )
    return issues
