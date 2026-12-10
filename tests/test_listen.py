"""The blind listening test: model-written tunes against the code's melody."""

import base64
import html
import json
import re
from pathlib import Path

from test_gallery import fake_m4a, fake_render

from staccato import gallery
from staccato.config import Settings
from staccato.eval.listen import build_listening_test, plans_with_tunes, without_tunes
from staccato.log import RunRecord, append_run
from staccato.schema import load_plan
from staccato.studio import backend

PLANS = Path(__file__).parent.parent / "examples" / "plans" / "good"
TUNED = load_plan(PLANS / "pop_c_major_bright_lights.json")
PLAIN = load_plan(PLANS / "lofi_d_minor_rainy_window.json")  # no tunes


def test_without_tunes_leaves_the_rest_alone():
    plain = without_tunes(TUNED)
    assert not any(s.tune for s in plain.sections)
    assert any(s.tune for s in TUNED.sections)  # the original is untouched
    assert plain.parts == TUNED.parts and plain.form == TUNED.form


def test_only_passing_plans_with_tunes_are_used(tmp_path):
    run = tmp_path / "run.jsonl"
    for plan, passed in ((TUNED, True), (PLAIN, True), (TUNED, False)):
        record = RunRecord(prompt=plan.request.text + str(passed), model="m", passed=passed)
        record.plan = plan.model_dump(mode="json")
        append_run(record, run)
    assert [p.title for p in plans_with_tunes(run)] == [TUNED.title]


def test_the_page_has_both_versions_and_a_hidden_key(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "render_wav", fake_render)
    monkeypatch.setattr(gallery, "to_m4a", fake_m4a)
    page = build_listening_test([TUNED, TUNED], Settings(), tmp_path, say=lambda _: None)
    text = page.read_text(encoding="utf-8")
    pairs = json.loads(html.unescape(re.search(r'data-pairs="([^"]*)"', text).group(1)))
    assert [p["n"] for p in pairs] == [1, 2]
    for p in pairs:
        assert (tmp_path / p["A"]).exists() and (tmp_path / p["B"]).exists()
    key = json.loads(base64.b64decode(re.search(r'const KEY = "([^"]+)"', text).group(1)))
    assert all(sorted(order) == ["motif", "tune"] for order in key.values())
    assert "tune" not in text.split("<script>")[0].split("data-pairs")[1]  # not in plain sight
