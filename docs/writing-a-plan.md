# Writing a song plan by hand

A song plan is a JSON file that describes a song: its key, tempo, sections, chords,
grooves and melody idea. The LLM planner writes these automatically; writing a few by
hand is the best way to learn the format and to give the tests realistic examples.

The full definition is in `src/staccato/schema/models.py`. Genre facts (tempo ranges,
drum patterns, bass patterns) are in `src/staccato/genres/*.yaml`.

## The workflow

1. Copy the existing example closest to your idea from `examples/plans/good/`.
2. Edit it.
3. Check it: `uv run staccato validate examples/plans/good/your_file.json`. This checks
   the plan's shape, then that its drum patterns, bass pattern and chord rhythm exist in
   its genre profile. A tempo outside the genre's range is a warning, not an error.
4. Fix anything it reports, then run `uv run pytest`. New files in `good/` are tested
   automatically.

## The fields, top to bottom

| Field | What it is | Example |
|---|---|---|
| `title` | A name for the song | `"Rainy Window"` |
| `request` | What was asked for. `text` is the request word for word; fill other fields only if the request says them | `{"text": "lo-fi beat in D minor, 80 BPM", "key": "D", "mode": "minor", "bpm": 80}` |
| `genre` | `lofi`, `pop` or `house` | `"lofi"` |
| `key`, `mode` | The home note and `major` or `minor` | `"D"`, `"minor"` |
| `bpm` | Tempo; stay inside the genre's `bpm_range` | `80` |
| `sections` | Each section written once (see below) | |
| `form` | The order sections play in; names can repeat | `["intro", "a", "a", "outro"]` |
| `parts` | `drums`, `bass`, `chords`, `melody`; leave one out to drop it. The planner writes a melody only when the request asks for one | |
| `deviations` | Rules you break on purpose, with the reason | |
| `producer_notes` | Suggestions, each with a patch (leave empty in hand-written plans) | `[]` |

### Sections

```json
{"name": "chorus", "bars": 8, "energy": 0.9,
 "chords": [{"rn": "I", "beats": 4}, {"rn": "V", "beats": 4},
            {"rn": "vi", "beats": 4}, {"rn": "IV", "beats": 4}],
 "mute": [],
 "overrides": {"drum_pattern": "four_floor", "melody_octave": 1}}
```

- `name`: lowercase letters, digits and underscores.
- `bars`: one bar is 4 beats.
- `chords`: Roman numerals with a length in beats. The chords must fill the section
  exactly, or repeat a whole number of times. Above, 16 beats of chords in an 8-bar
  (32-beat) section play twice.
- `energy`: how hard everything plays, and how full the arrangement is. At 0.4 or less a
  section plays sparse (lighter drums, held chords); at 0.8 or more it plays full (extra
  percussion, a busier bass). Each genre says exactly what changes. Drum fills between
  sections follow the energy too: a build before a big drop, a fill when it rises.
- `mute`: parts that sit out in this section, for example `["drums"]` in a breakdown.
- `overrides`: only what this section does differently from what its energy gives it:
  `drum_pattern`, `bass_pattern`, `chord_rhythm`, `fill` at its end (`none`, `light`,
  `snare`, `toms` or `build`), or the melody an octave up (`melody_octave: 1`) or down
  (`-1`).

### Roman numerals

Uppercase is a major chord, lowercase is minor. Add `7`, `maj7`, `9` and so on for
richer chords; `o` is diminished, `ø` half-diminished, and a `b` or `#` in front moves
the chord's root down or up a semitone.

| Degree | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| Major key | I | ii | iii | IV | V | vi | viio |
| Minor key | i | iio | III | iv | v | VI | VII |

These chords use only notes in the key. Common borrowed chords, which go outside it and
must be declared in `deviations`: `V` or `V7` in a minor key (the raised 7th that pulls
home), `bVII` or `iv` in a major key.

### Melody motif

A short idea in scale degrees, which the realizer repeats and varies across the song:

```json
"motif": [{"degree": 5, "beats": 1}, {"degree": 4, "beats": 0.5},
          {"degree": 3, "beats": 0.5}, {"degree": 1, "beats": 2}]
```

`degree` 1 to 7 is a note of the scale (`null` is a rest). `octave` (`-1`, `0`, `1`) and
`accidental` (`-1` flat, `1` sharp) are optional.

Each time the motif plays it gets whole bars (a 3-beat motif leaves a beat to breathe).
`develop` lists what each statement does, in order, and every section starts the list
again:

| Step | The statement |
|---|---|
| `repeat` | the motif as written |
| `step_up` / `step_down` | every note one scale step higher / lower |
| `vary_rhythm` | same notes, new rhythm (durations reversed, or long-short pairs) |
| `invert` | the contour upside down: what fell now rises |
| `answer` | the motif's notes in reverse order, as a reply |
| `resolve` | the motif ending on the tonic; if listed, a section's last statement always resolves |

`["repeat", "step_up", "repeat", "resolve"]` is a four-bar phrase that lands home.
`pitch_range` (`low`, `mid`, `high`) sets the octave: `mid` centres the motif near G4,
the others are an octave either side. A section's `melody_octave` moves it from there,
for example up an octave in the chorus.

Loud sections (energy 0.8 or more, usually the chorus or drop) play the `hook` instead
of the motif. Leave `hook` out and one is made from the motif: its first half, then
answered, a third higher. Write a `hook` (same shape as `motif`) for a chorus tune of
its own. A section's `overrides.melody` (`"motif"` or `"hook"`) picks the tune there.

### Tunes: the melody, note by note

Better still, write each section's melody out as a `tune`. A section with a tune plays
it instead of the motif:

```json
"tune": "3:1 3:0.5 2:0.5 1:1 r:1 | r:0.5 1:0.5 6,:0.5 1:0.5 4:1.5 3:0.5 | 3:1 5:1 3:1 2:1 | 2:2 r:2"
```

- Each note is `degree:beats`. Degrees 1 to 7 are in the melody's home octave; `'` after
  a degree is an octave up (`1'`), `,` an octave down (`5,`). `b` or `#` before it moves
  it a half step (`b7`). `r` is a rest. Beats go from 0.25 to 4.
- Write scale degrees, never note names: in D minor, D is `1` and C is `7`.
- Bars are split by `|` and each adds up to exactly 4 beats. Count each bar as you
  write it: `5:1.5 3:0.5 1:1 3:1` is 1.5 + 0.5 + 1 + 1 = 4. A bar that comes up short
  gets its last note held longer; one that runs over is cut.
- The tune repeats to fill its section: 2 or 4 bars is usual, and the section's bars
  must be a whole number of tune lengths (a 4-bar tune in an 8-bar section plays twice).
- Write one for every section where the melody plays; a section that mutes the melody
  needs none.

What makes a tune good:
- Land on the chord's own notes on beats 1 and 3, and step between them.
- Phrase it like speech: a question that stops away from home, then an answer that
  lands on 1. Leave rests to breathe, and hold the last note of a phrase.
- Repeat a rhythm so people can remember it, then vary it once.
- Give each section its own job: a verse lower and calmer, a chorus higher with a
  catchy repeated rhythm, a bridge different from both.
- Move mostly by step; keep leaps to a sixth or an octave.

### Instruments and mix

Instruments come from a fixed menu in `src/staccato/schema/instruments.py`, such as
`electric_piano`, `vibraphone`, `synth_bass`, `warm_pad`. Every part can also have a mix:

```json
"mix": {"volume": 0.8, "pan": -0.2, "reverb": 0.4}
```

`volume` and `reverb` go from 0 to 1; `pan` goes from -1 (left) to 1 (right).

### Deviations

If the plan breaks a style rule on purpose, say where and why:

```json
{"rule": "in_key", "section": "a", "chord": 4,
 "what": "V7 (A7) uses C#, which is not in D natural minor",
 "why": "the leading tone pulls back to i"}
```

`chord` counts from 1. An undeclared break is treated as a mistake. A `melody_leap`
deviation is about the motif, which plays everywhere, so any section where the melody
plays will do.

### What the verifiers check

`uv run staccato validate` runs every rule. Hard rules can never be broken; style rules
can, if declared as a deviation or waived in `request.waived_rules`.

| Rule | Tier | Checks |
|---|---|---|
| `genre_fit` | hard | the drum, bass and chord patterns exist in the genre; tempo in its usual range (warning) |
| `request_honoured` | hard | genre, key, mode, tempo and length match what the request pinned down |
| `in_key` | style | every chord uses only notes of the key's scale |
| `cadence` | style | the ending suits the genre: pop resolves to the tonic; house and lo-fi may instead end on a chord that leads back to the first (by a step, fourth or fifth) |
| `voice_leading` | style | in the realized notes, no chord voice leaps more than a fifth to the next chord (the realizer follows this; it catches later edits to the notes) |
| `melody_leap` | style | the motif (and a written hook) moves in singable steps: no sevenths, nothing over an octave (an octave is fine), including from its last note back to its first |
| `melody_harmony` | style | in the realized notes, no strong melody note (on the bar, or held on a beat) sits a half step above a note of its chord. The realizer moves such a note down onto the chord note; declare the clash to keep it |

## Three plans to write

Write one for each genre and save them in `examples/plans/good/` using the naming
pattern `genre_key_mode_title.json`:

1. **Lo-fi:** "lo-fi in F major, 72 BPM, cozy and sleepy"
2. **Pop:** "pop song in G major, 110 BPM, summer road trip"
3. **House:** "dark, driving house track in D minor, 126 BPM"

Fill in `request` from each sentence. Try at least one deviation and one section that
mutes a part.
