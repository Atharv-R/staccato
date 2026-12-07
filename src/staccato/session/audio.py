"""Render a MIDI file to a WAV file you can listen to."""

import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pretty_midi

SAMPLE_RATE = 44100


def render_wav(midi_path: Path, wav_path: Path, soundfont: Path | None) -> str:
    """Turn a .mid file into audio. Returns which renderer was used.

    With FluidSynth and a SoundFont configured, every instrument and the drums sound
    real. Otherwise pretty_midi's basic synth plays sine tones and skips the drums;
    open the .mid in GarageBand to hear everything.
    """
    why_not = ""
    if soundfont and not soundfont.exists():
        why_not = f"; no SoundFont at {soundfont}"
    elif soundfont and not shutil.which("fluidsynth"):
        why_not = "; fluidsynth is not installed"
    elif soundfont:
        # Options must come before the SoundFont and MIDI file (FluidSynth 2.4+ is strict).
        cmd = ["fluidsynth", "-ni", "-F", str(wav_path), "-r", str(SAMPLE_RATE)]
        result = subprocess.run(
            [*cmd, str(soundfont), str(midi_path)], capture_output=True, text=True
        )
        if result.returncode != 0:
            errors = [ln for ln in result.stderr.splitlines() if "error" in ln.lower()]
            raise RuntimeError("FluidSynth failed: " + ("; ".join(errors) or result.stderr))
        return "fluidsynth"

    pm = pretty_midi.PrettyMIDI(str(midi_path))
    if any(i.notes for i in pm.instruments if not i.is_drum):
        audio = np.nan_to_num(pm.synthesize(fs=SAMPLE_RATE))
    else:  # only drums: the basic synth cannot play them, so write silence
        audio = np.zeros(int(pm.get_end_time() * SAMPLE_RATE) + 1)
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak > 0:
        audio = audio / peak * 0.8
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)  # 16-bit
        w.setframerate(SAMPLE_RATE)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    sound = "drums silent" if peak else "silent: drums only"
    return f"basic sine synth, {sound}{why_not}"
