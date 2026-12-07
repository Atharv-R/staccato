"""The session: a song as tracks, clips and notes. What every backend receives.

It is DAW-neutral on purpose. Time is in beats, never seconds or MIDI ticks; tracks
carry a role and an instrument name from the menu, never a DAW preset. The MIDI file
writer, and later the Ableton or REAPER backends, each translate it their own way.
"""

from pydantic import BaseModel, ConfigDict, Field

from staccato.schema.models import Mix, PartRole


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Note(_Model):
    pitch: int = Field(ge=0, le=127)
    start: float = Field(ge=0, description="Beats from the start of the clip")
    length: float = Field(gt=0, description="Beats")
    velocity: int = Field(ge=1, le=127)


class Clip(_Model):
    name: str
    start: float = Field(ge=0, description="Beats from the start of the song")
    length: float = Field(gt=0, description="Beats")
    notes: list[Note] = []


class Track(_Model):
    name: str
    role: PartRole
    instrument: str = Field(description="An instrument or drum kit name from the menu")
    is_drum: bool = False
    mix: Mix = Mix()
    clips: list[Clip] = []

    @property
    def note_count(self) -> int:
        return sum(len(c.notes) for c in self.clips)


class Marker(_Model):
    name: str
    start: float = Field(ge=0, description="Beats from the start of the song")


class Session(_Model):
    title: str
    bpm: float = Field(gt=0)
    time_sig: str = "4/4"
    length: float = Field(gt=0, description="Song length in beats")
    tracks: list[Track] = []
    markers: list[Marker] = Field([], description="Where each section starts")

    def track(self, role: str) -> Track:
        return next(t for t in self.tracks if t.role == role)

    @property
    def seconds(self) -> float:
        return self.length * 60 / self.bpm
