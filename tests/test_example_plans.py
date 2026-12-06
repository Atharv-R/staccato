"""The example plans: good ones must load, broken ones must fail where expected.

Plans you write go in examples/plans/good/ and are picked up here automatically.
"""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from staccato.genres.check import check_against_genre
from staccato.schema import SCHEMA_FILE, json_schema_text, load_plan

EXAMPLES = Path(__file__).parent.parent / "examples" / "plans"
GOOD = sorted((EXAMPLES / "good").glob("*.json"))
EXPECTED = yaml.safe_load((EXAMPLES / "broken" / "expected.yaml").read_text())


def test_there_are_good_examples_for_every_genre():
    genres = {load_plan(p).genre for p in GOOD}
    assert genres == {"lofi", "pop", "house"}


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_good_plan_is_valid(path):
    load_plan(path)


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_good_plan_fits_its_genre(path):
    issues = check_against_genre(load_plan(path))
    assert not issues, "\n".join(str(i) for i in issues)


def test_every_broken_plan_is_described():
    on_disk = {p.name for p in (EXAMPLES / "broken").glob("*.json")}
    assert on_disk == set(EXPECTED)


@pytest.mark.parametrize("name", [n for n, e in EXPECTED.items() if e["caught_by"] == "schema"])
def test_schema_catches_malformed_plan(name):
    with pytest.raises(ValidationError) as e:
        load_plan(EXAMPLES / "broken" / name)
    assert EXPECTED[name]["error_contains"] in str(e.value)


@pytest.mark.parametrize("name", [n for n, e in EXPECTED.items() if e["caught_by"] == "verifier"])
def test_musically_wrong_plan_is_still_well_formed(name):
    # The schema and the genre check must accept it: catching it is the verifiers' job.
    plan = load_plan(EXAMPLES / "broken" / name)
    assert not [i for i in check_against_genre(plan) if i.level == "error"]


@pytest.mark.parametrize(
    "name", [n for n, e in EXPECTED.items() if e["caught_by"] == "genre_check"]
)
def test_genre_check_catches_mismatched_plan(name):
    plan = load_plan(EXAMPLES / "broken" / name)  # well-formed...
    errors = [str(i) for i in check_against_genre(plan) if i.level == "error"]
    assert any(EXPECTED[name]["error_contains"] in e for e in errors)  # ...but wrong genre


def test_committed_json_schema_is_up_to_date():
    assert SCHEMA_FILE.read_text(encoding="utf-8") == json_schema_text(), (
        "schema/song_plan.schema.json is out of date: run `uv run staccato schema`"
    )
