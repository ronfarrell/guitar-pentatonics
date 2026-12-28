from pydantic import BaseModel, field_validator
from typing import List

from app.services.youtube import clean_youtube_url


class Chord(BaseModel):
    start: float  # timestamp in seconds
    end: float
    chord: str


class AnalysisRequest(BaseModel):
    youtube_url: str

    @field_validator("youtube_url")
    @classmethod
    def _clean(cls, url: str) -> str:
        return clean_youtube_url(url)


class StemsRequest(AnalysisRequest):
    # Split again even though stems exist, to replace ones from an older pipeline
    refresh: bool = False


class AnalysisResult(BaseModel):
    key: str
    chords: List[Chord]
    bpm: float | None = None  # None when the song has no steady beat
    audio_path: str | None = None
    video_path: str | None = None
    instrumental_path: str | None = None
    # {stem_name: path} — derived from files on disk, not stored in the DB
    stems: dict[str, str] | None = None
    # True when the stems predate the current separation pipeline
    stems_outdated: bool = False
    video_title: str | None = None
