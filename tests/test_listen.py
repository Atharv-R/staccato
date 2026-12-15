"""The blind listening test: model-written tunes against the code's melody."""

import base64
import html
import json
import re
from pathlib import Path

from test_gallery import fake_m4a, fake_render

from staccato import gallery
from staccato.config import Settings
from staccato.eval.listen import (
    build_listening_test,
    plans_with_tunes,
    read_listeners,
    set_id,
    sign_test,
    without_tunes,
)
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
    assert "{{" not in text  # every placeholder filled
    assert f'const SET = "{set_id([TUNED, TUNED])}"' in text and "There are 2 songs" in text


def test_the_set_changes_with_the_songs():
    assert set_id([TUNED]) != set_id([TUNED, TUNED]) and len(set_id([TUNED])) == 6


def test_result_lines_are_read_wherever_they_sit(tmp_path):
    path = tmp_path / "listeners.txt"
    path.write_text(
        "# a note: staccato-listen abcdef model=9 code=9 same=9 is not a result\n"
        "author: staccato-listen 2877c7 model=13 code=1 same=0\n"
        "Sam: staccato-listen 2877c7 model=8 code=4 same=2 picks=ttttttttccccss\n"
        "staccato-listen 2877c7 model=7 code=7 same=0 picks=tctctctctctctc\n"
        "\n"
        "this line has no result\n"
    )
    me, sam, anon = read_listeners(path)
    assert me.author and (me.model, me.code, me.same, me.picks) == (13, 1, 0, "")
    assert sam.name == "Sam" and not sam.author and sam.picks == "ttttttttccccss"
    assert anon.name == "" and anon.model == 7
    assert read_listeners(tmp_path / "missing.txt") == []


def test_the_sign_test():
    assert round(sign_test(13, 1), 4) == 0.0018
    assert sign_test(7, 7) == 1.0 and sign_test(0, 0) == 1.0
    assert sign_test(1, 13) == sign_test(13, 1)


def test_the_report_keeps_the_author_apart(tmp_path):
    from staccato.eval.cases import load_cases
    from staccato.eval.listen import Listener
    from staccato.eval.report import write_report

    listeners = [
        Listener("author", "2877c7", 13, 1, 0, ""),
        Listener("Sam", "2877c7", 8, 4, 2, "ttttttttccccss"),
        Listener("", "2877c7", 9, 3, 2, "tttttttttcccss"),
    ]
    out = tmp_path / "RESULTS.md"
    root = Path(__file__).parent.parent
    write_report(load_cases(root / "eval/prompts.jsonl"), tmp_path, out, listeners=listeners)
    text = out.read_text()
    assert "## Blind listening test" in text
    assert "| Outside listeners | 2 | **17** | 7 | 4 | 0.064 |" in text
    assert "| The author | 1 | **13** | 1 | 0 | 0.002 |" in text


def test_the_gallery_builds_the_test_beside_the_songs(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "render_wav", fake_render)
    monkeypatch.setattr(gallery, "to_m4a", fake_m4a)
    run = tmp_path / "run.jsonl"
    record = RunRecord(prompt=TUNED.request.text, model="m", passed=True)
    record.plan = TUNED.model_dump(mode="json")
    append_run(record, run)
    url = gallery.build_listen(run, Settings(), tmp_path / "site", say=lambda _: None)
    assert url == "listen/" and (tmp_path / "site/listen/index.html").exists()
    assert (tmp_path / "site/listen/song01a/audio.m4a").exists()
