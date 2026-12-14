"""Apply JSON Patch operations (RFC 6902: add, remove, replace) to a song plan.

Producer notes carry their fix as a patch, so a suggestion can be applied exactly,
and a revision touches only what it names. The patched plan is validated again: a
patch can never produce a malformed plan.
"""

import copy
import re
from typing import Any

from staccato.schema.models import PatchOp, SongPlan


def _tokens(path: str) -> list[str]:
    # JSON Pointer: "/sections/1/chords/0/rn", with ~1 for "/" and ~0 for "~".
    return [t.replace("~1", "/").replace("~0", "~") for t in path.split("/")[1:]]


def _step(container: Any, token: str, path: str) -> Any:
    if isinstance(container, list):
        if not token.isdigit() or int(token) >= len(container):
            raise ValueError(f"patch path {path}: no item {token} in a list of {len(container)}")
        return container[int(token)]
    if isinstance(container, dict):
        if token not in container:
            raise ValueError(f"patch path {path}: no field '{token}'")
        return container[token]
    raise ValueError(f"patch path {path}: cannot go inside a {type(container).__name__}")


def apply_ops(data: dict, ops: list[PatchOp]) -> dict:
    """Return a patched copy of `data` (a plan as plain JSON). The input is unchanged."""
    data = copy.deepcopy(data)
    for op in ops:
        *parents, last = _tokens(op.path)
        target = data
        for token in parents:
            target = _step(target, token, op.path)
        if isinstance(target, list):
            if op.op == "add":
                if last != "-" and not last.isdigit():
                    end = op.path.rsplit("/", 1)[0] + "/-"
                    raise ValueError(
                        f"patch path {op.path}: '{last}' is not a position in a list; use a "
                        f"number, or - to add at the end (for example {end})"
                    )
                index = len(target) if last == "-" else int(last)
                if not 0 <= index <= len(target):
                    raise ValueError(f"patch path {op.path}: cannot insert at {index}")
                target.insert(index, op.value)
            else:
                _step(target, last, op.path)  # must exist
                if op.op == "remove":
                    del target[int(last)]
                else:
                    target[int(last)] = op.value
        elif isinstance(target, dict):
            if op.op == "add":
                target[last] = op.value
            else:
                _step(target, last, op.path)
                if op.op == "remove":
                    del target[last]
                else:
                    target[last] = op.value
        else:
            raise ValueError(f"patch path {op.path}: cannot go inside a {type(target).__name__}")
    return data


def apply_patch(plan: SongPlan, ops: list[PatchOp]) -> SongPlan:
    """Patch a plan and validate the result. Raises ValueError or ValidationError."""
    return SongPlan.model_validate(apply_ops(plan.model_dump(mode="json"), ops))


# --- scope: a revision touches only what it names ----------------------------------------

# Declaring a deliberate rule break is not a change to the music, so it is allowed
# alongside any target (the section it points at must be inside the target).
ALWAYS_ALLOWED = ("/deviations",)
# The melody lives in two places: the part, and each section's tune (and its octave,
# mute and motif-or-hook choice). A revision of /parts/melody may touch all of them, so
# "add a melody" or "drop the melody" is one change.
MELODY = "/parts/melody"
MELODY_IN_SECTIONS = re.compile(
    r"^/sections/\d+/(tune|mute|overrides/melody|overrides/melody_octave)(/|$)"
)


def inside(path: str, target: str) -> bool:
    """Is `path` the target itself or something within it? /sections/2/chords is inside
    /sections/2; /sections/20 is not."""
    return target == "/" or path == target or path.startswith(target.rstrip("/") + "/")


def resolve(data: Any, pointer: str) -> Any:
    """The value a JSON Pointer points at. Raises ValueError if there is none."""
    value = data
    for token in _tokens(pointer):
        value = _step(value, token, pointer)
    return value


def scope_problems(data: dict, ops: list[PatchOp], target: str) -> list[str]:
    """Why these ops are not a revision of `target`, one line each (empty: they are)."""
    if target.rstrip("/") == "":
        return [
            "the target is the whole plan; name the one part the change is about, such as "
            "/sections/2 (a section), /parts/drums (a part) or /bpm"
        ]
    try:
        resolve(data, target)
    except ValueError as e:
        return [f"target {target} is not in the plan ({e})"]
    problems = []
    for n, op in enumerate(ops, 1):
        if inside(op.path, target) or any(inside(op.path, a) for a in ALWAYS_ALLOWED):
            continue
        if target.rstrip("/") == MELODY and MELODY_IN_SECTIONS.match(op.path):
            continue
        problems.append(f"op {n} ({op.op} {op.path}) is outside the target {target}")
    return problems


def changed_paths(old: Any, new: Any, path: str = "") -> list[str]:
    """JSON Pointers to everything that differs between two plans (as plain JSON). A list
    whose length changed is reported as one path, not item by item."""
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in list(old) + [k for k in new if k not in old]:
            token = str(key).replace("~", "~0").replace("/", "~1")
            if key not in old or key not in new:
                out.append(f"{path}/{token}")
            else:
                out += changed_paths(old[key], new[key], f"{path}/{token}")
        return out
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        out = []
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            out += changed_paths(a, b, f"{path}/{i}")
        return out
    return [path or "/"]


def form_cleanup(old: dict, new: dict) -> dict:
    """A section lives in two places: its definition in `sections` and its plays in
    `form`. A revision targets one of them, so "cut the outro" can only do half. Code does
    the other half, for sections the revision took away: one that no longer plays is
    dropped, and plays of one no longer defined leave the form. `old` and `new` are plans
    as plain JSON (`new` already patched)."""
    sections, form = new.get("sections"), new.get("form")
    if not isinstance(sections, list) or not isinstance(form, list):
        return new
    old_names = {s.get("name") for s in old.get("sections", []) if isinstance(s, dict)}
    names = {s.get("name") for s in sections if isinstance(s, dict)}
    gone = old_names - names
    form = [n for n in form if n not in gone]
    unplayed = {n for n in old.get("form", []) if n not in form}
    sections = [s for s in sections if not (isinstance(s, dict) and s.get("name") in unplayed)]
    return {**new, "form": form, "sections": sections}


def melody_cleanup(plan: SongPlan, ops: list[PatchOp]) -> list[PatchOp]:
    """The ops, plus what removing the melody part implies: each section's tune, melody
    mute, and melody overrides go too, so the plan stays valid. Ops already doing it are
    kept as they are."""
    removes = any(
        op.path.rstrip("/") == MELODY and (op.op == "remove" or op.value is None) for op in ops
    )
    if not removes or plan.parts.melody is None:
        return ops
    touched = {op.path.rstrip("/") for op in ops}
    extra = []
    for i, s in enumerate(plan.sections):
        here = f"/sections/{i}"
        if s.tune and f"{here}/tune" not in touched:
            extra.append(PatchOp(op="remove", path=f"{here}/tune"))
        if "melody" in s.mute and f"{here}/mute" not in touched:
            kept = [m for m in s.mute if m != "melody"]
            extra.append(PatchOp(op="replace", path=f"{here}/mute", value=kept))
        if s.overrides.melody and f"{here}/overrides/melody" not in touched:
            extra.append(PatchOp(op="replace", path=f"{here}/overrides/melody", value=None))
        if s.overrides.melody_octave and f"{here}/overrides/melody_octave" not in touched:
            extra.append(PatchOp(op="replace", path=f"{here}/overrides/melody_octave", value=0))
    return ops + extra
