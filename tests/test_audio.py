"""Rendering: FluidSynth when available, the basic synth otherwise."""

import subprocess

import pytest

from staccato.session import audio


@pytest.fixture
def fake_fluidsynth(monkeypatch, tmp_path):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(audio.shutil, "which", lambda _: "/opt/homebrew/bin/fluidsynth")
    monkeypatch.setattr(audio.subprocess, "run", run)
    soundfont = tmp_path / "gm.sf2"
    soundfont.write_bytes(b"")
    return calls, soundfont


def test_options_come_before_the_files(fake_fluidsynth, tmp_path):
    calls, soundfont = fake_fluidsynth
    midi, wav = tmp_path / "s.mid", tmp_path / "s.wav"
    assert audio.render_wav(midi, wav, soundfont) == "fluidsynth"
    (cmd,) = calls
    # FluidSynth 2.4+ rejects options placed after the SoundFont and MIDI file.
    assert cmd == ["fluidsynth", "-ni", "-F", str(wav), "-r", "44100", str(soundfont), str(midi)]


def test_fluidsynth_error_is_readable(monkeypatch, fake_fluidsynth, tmp_path):
    _, soundfont = fake_fluidsynth
    failed = subprocess.CompletedProcess([], 255, "", "fluidsynth: error: something broke\n")
    monkeypatch.setattr(audio.subprocess, "run", lambda cmd, **kw: failed)
    with pytest.raises(RuntimeError, match="FluidSynth failed: fluidsynth: error: something"):
        audio.render_wav(tmp_path / "s.mid", tmp_path / "s.wav", soundfont)


def test_missing_soundfont_falls_back_and_says_why(tmp_path):
    from staccato.first_sound import build_clip

    midi = tmp_path / "s.mid"
    build_clip().write(str(midi))
    used = audio.render_wav(midi, tmp_path / "s.wav", tmp_path / "missing.sf2")
    assert used.startswith("basic sine synth") and "no SoundFont at" in used
