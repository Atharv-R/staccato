from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.schema import load_plan
from staccato.schema.models import PatchOp
from staccato.schema.patch import apply_ops, apply_patch

RAINY = Path(__file__).parent.parent / "examples/plans/good/lofi_d_minor_rainy_window.json"


def op(kind, path, value=None):
    return PatchOp(op=kind, path=path, value=value)


def test_replace_add_and_remove():
    data = {"a": [1, 2, 3], "b": {"c": 1}}
    out = apply_ops(
        data,
        [
            op("replace", "/a/0", 9),
            op("add", "/a/-", 4),
            op("add", "/a/1", 7),
            op("remove", "/b/c"),
            op("add", "/b/d", "x"),
        ],
    )
    assert out == {"a": [9, 7, 2, 3, 4], "b": {"d": "x"}}
    assert data == {"a": [1, 2, 3], "b": {"c": 1}}  # the input is untouched


def test_escaped_pointer():
    assert apply_ops({"a/b": 1}, [op("replace", "/a~1b", 2)]) == {"a/b": 2}


@pytest.mark.parametrize("path", ["/missing", "/sections/9/bars", "/sections/x", "/bpm/inside"])
def test_bad_paths_are_readable_errors(path):
    with pytest.raises(ValueError, match="patch path"):
        apply_patch(load_plan(RAINY), [op("replace", path, 1)])


def test_patched_plan_is_validated_again():
    plan = load_plan(RAINY)
    assert apply_patch(plan, [op("replace", "/bpm", 85)]).bpm == 85
    with pytest.raises(ValidationError):
        apply_patch(plan, [op("replace", "/bpm", 900)])
