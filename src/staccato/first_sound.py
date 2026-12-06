"""Test loop: write a 4-bar lo-fi loop in D minor and render it so you can hear it.

Chords i-VI-III-VII (Dm, Bb, F, C), one bar each, at 80 BPM, with a bass line
and a swung beat. Everything is hard-coded on purpose: later the song plan
and the realizer will produce these notes, and this file shows what they
have to produce.
"""

import shutil
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pretty_midi

from staccato.config import Settings
from staccato.log import RunRecord, append_run, timed

BPM = 80
BEATS_PER_BAR = 4
SWING = 0.12  # how late the off-beat eighth notes land, in beats

# Chord tones as MIDI pitches (middle C = 60). Each voicing keeps notes in common
# with the previous chord, so the hand barely moves: that is voice leading.
CHORDS = [
    ("Dm", [62, 65, 69]),  # D4 F4 A4
    ("Bb", [62, 65, 70]),  # D4 F4 Bb4 (Bb major, D and F stay put)
    ("F", [60, 65, 69]),  # C4 F4 A4
    ("C", [60, 64, 67]),  # C4 E4 G4
]
BASS_ROOTS = [38, 34, 41, 36]  # D2 Bb1 F2 C2

# General Midi: program numbers pick instruments; drums use fixed pitches instead.
ELECTRIC_PIANO = 4
FINGER_BASS = 33
KICK, SNARE, CLOSED_HAT = 36, 38, 42


def beats_to_seconds(beats: float, bpm: float = BPM) -> float:
    """pretty_midi works in seconds; Staccato thinks in beats."""
    return beats * 60.0 / bpm


def _note(inst: pretty_midi.Instrument, pitch: int, start: float, length: float, vel: int):
    inst.notes.append(
        pretty_midi.Note(
            velocity=vel,
            pitch=pitch,
            start=beats_to_seconds(start),
            end=beats_to_seconds(start + length),
        )
    )


def build_clip() -> pretty_midi.PrettyMIDI:
    """Return the 4-bar loop as an in-memory MIDI file with three tracks."""
    pm = pretty_midi.PrettyMIDI(initial_tempo=BPM)
    keys = pretty_midi.Instrument(program=ELECTRIC_PIANO, name="keys")
    bass = pretty_midi.Instrument(program=FINGER_BASS, name="bass")
    drums = pretty_midi.Instrument(program=0, is_drum=True, name="drums")

    for bar, ((_, chord), root) in enumerate(zip(CHORDS, BASS_ROOTS, strict=True)):
        t = bar * BEATS_PER_BAR
        for pitch in chord:  # chord held for the whole bar
            _note(keys, pitch, t, BEATS_PER_BAR, 70)
        _note(bass, root, t, 1.5, 95)  # bass: long root, then a pickup
        _note(bass, root, t + 2.5, 1.0, 85)

        for beat in (0, 2.5):  # boom-bap kick: beat 1 and the "and" of 3
            _note(drums, KICK, t + beat, 0.25, 110)
        for beat in (1, 3):  # snare on 2 and 4
            _note(drums, SNARE, t + beat, 0.25, 100)
        for eighth in range(8):  # swung hi-hats
            pos = eighth / 2 + (SWING if eighth % 2 else 0)
            _note(drums, CLOSED_HAT, t + pos, 0.2, 60 if eighth % 2 else 80)

    pm.instruments.extend([keys, bass, drums])
    return pm


def render_wav(midi_path: Path, wav_path: Path, soundfont: Path | None) -> str:
    """Turn a .mid file into audio. Returns which renderer was used."""
    if soundfont and soundfont.exists() and shutil.which("fluidsynth"):
        cmd = ["fluidsynth", "-ni", str(soundfont), str(midi_path), "-F", str(wav_path)]
        subprocess.run([*cmd, "-r", "44100"], check=True, capture_output=True)
        return "fluidsynth"

    # Fallback: pretty_midi's built-in synth. Sine tones only; drums are silent.
    fs = 44100
    audio = pretty_midi.PrettyMIDI(str(midi_path)).synthesize(fs=fs)
    audio = audio / max(1e-9, float(np.abs(audio).max())) * 0.8
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)  # 16-bit
        w.setframerate(fs)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    return "basic sine synth"


def run(settings: Settings) -> tuple[Path, Path]:
    record = RunRecord(prompt="first-sound: 4-bar D minor loop", model="none")
    start = time.perf_counter()
    out = settings.out_dir
    out.mkdir(parents=True, exist_ok=True)
    midi_path, wav_path = out / "first_sound.mid", out / "first_sound.wav"

    with timed(record, "build"):
        build_clip().write(str(midi_path))
    with timed(record, "render"):
        renderer = render_wav(midi_path, wav_path, settings.soundfont)

    record.latency_s = round(time.perf_counter() - start, 4)
    record.passed = True
    append_run(record, settings.runs_log)

    print(f"MIDI:  {midi_path}")
    print(f"Audio: {wav_path}  (rendered with {renderer})")
    print(f"Logged run {record.run_id} to {settings.runs_log} in {record.latency_s:.2f}s")
    return midi_path, wav_path
