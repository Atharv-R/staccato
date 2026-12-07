import wave

import pretty_midi
import pytest

from staccato.config import Settings
from staccato.first_sound import BEATS_PER_BAR, BPM, build_clip, render_wav, run

D_NATURAL_MINOR = {2, 4, 5, 7, 9, 10, 0}  # pitch classes D E F G A Bb C


def _track(pm: pretty_midi.PrettyMIDI, name: str) -> pretty_midi.Instrument:
    return next(i for i in pm.instruments if i.name == name)


def test_tempo_and_length():
    pm = build_clip()
    _, tempos = pm.get_tempo_changes()
    assert tempos[0] == pytest.approx(BPM)
    four_bars = 4 * BEATS_PER_BAR * 60 / BPM  # 12 seconds at 80 BPM
    assert pm.get_end_time() == pytest.approx(four_bars)


def test_first_bar_is_d_minor():
    keys = _track(build_clip(), "keys")
    first_chord = {n.pitch for n in keys.notes if n.start == 0}
    assert first_chord == {62, 65, 69}  # D4 F4 A4


def test_pitched_notes_stay_in_d_minor():
    pm = build_clip()
    for name in ("keys", "bass"):
        assert {n.pitch % 12 for n in _track(pm, name).notes} <= D_NATURAL_MINOR


def test_drums_are_on_the_drum_channel():
    assert _track(build_clip(), "drums").is_drum


def test_midi_file_round_trip(tmp_path):
    path = tmp_path / "loop.mid"
    original = build_clip()
    original.write(str(path))
    loaded = pretty_midi.PrettyMIDI(str(path))
    counts = {i.name: len(i.notes) for i in original.instruments}
    assert {i.name: len(i.notes) for i in loaded.instruments} == counts


def test_basic_synth_render(tmp_path):
    mid = tmp_path / "loop.mid"
    build_clip().write(str(mid))
    wav_path = tmp_path / "loop.wav"
    assert render_wav(mid, wav_path, soundfont=None).startswith("basic sine synth")
    with wave.open(str(wav_path)) as w:
        assert w.getnframes() / w.getframerate() > 10  # about 12 s of audio


def test_run_writes_files_and_logs(tmp_path):
    settings = Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl")
    midi_path, wav_path = run(settings)
    assert midi_path.exists() and wav_path.exists()
    assert settings.runs_log.read_text().count("\n") == 1
