"""Apply JSON Patch operations (RFC 6902: add, remove, replace) to a song plan.

Producer notes carry their fix as a patch, so a suggestion can be applied exactly,
and a revision touches only what it names. The patched plan is validated again: a
patch can never produce a malformed plan.
"""

import copy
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
