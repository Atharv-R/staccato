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


# --- scope and diff -----------------------------------------------------------------------

from staccato.schema.patch import changed_paths, inside, resolve, scope_problems  # noqa: E402


def test_inside():
    assert inside("/sections/2/chords/0", "/sections/2")
    assert inside("/sections/2", "/sections/2")
    assert not inside("/sections/20", "/sections/2")
    assert not inside("/bpm", "/sections/2")


def test_scope_problems_name_each_op_outside_the_target():
    data = {"bpm": 80, "sections": [{"name": "a"}, {"name": "b"}], "deviations": []}
    ops = [
        PatchOp(op="replace", path="/sections/1/name", value="c"),
        PatchOp(op="replace", path="/bpm", value=90),
        PatchOp(op="add", path="/deviations/-", value={}),  # declaring is always allowed
    ]
    assert scope_problems(data, ops, "/sections/1") == [
        "op 2 (replace /bpm) is outside the target /sections/1"
    ]
    assert "not in the plan" in scope_problems(data, ops, "/sections/5")[0]
    assert "the whole plan" in scope_problems(data, ops, "/")[0]
    assert resolve(data, "/sections/1/name") == "b"


def test_changed_paths():
    old = {"bpm": 80, "sections": [{"bars": 4, "chords": ["i", "iv"]}], "form": ["a"]}
    new = {"bpm": 80, "sections": [{"bars": 8, "chords": ["i", "iv", "v"]}], "form": ["a"]}
    assert changed_paths(old, new) == ["/sections/0/bars", "/sections/0/chords"]
    assert changed_paths(old, old) == []
    assert changed_paths({"a": 1}, {"a": 1, "b/c": 2}) == ["/b~1c"]


def test_adding_to_a_list_by_name_explains_the_fix():
    plan = load_plan(RAINY)
    op = PatchOp(op="add", path="/sections/0/mute/drums", value="drums")
    with pytest.raises(ValueError, match="'drums' is not a position in a list.*/sections/0/mute/-"):
        apply_patch(plan, [op])
