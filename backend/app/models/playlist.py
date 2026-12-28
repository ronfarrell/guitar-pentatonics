from pydantic import BaseModel, Field


class PlaylistCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


class PlaylistRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


class PlaylistSongAdd(BaseModel):
    song_id: int


class PlaylistReorder(BaseModel):
    song_ids: list[int]


class Playlist(BaseModel):
    id: int
    name: str
    created_at: str | None = None
    # Ordered; entries whose song has been deleted are omitted.
    song_ids: list[int] = []


class PlaylistList(BaseModel):
    playlists: list[Playlist]


class TidySong(BaseModel):
    id: int
    title: str


class TidiedPlaylist(BaseModel):
    id: int
    name: str
    # Made by the tidy-up, rather than already there
    created: bool
    songs: list[TidySong]


class TidyRun(BaseModel):
    id: int
    playlists: list[TidiedPlaylist]


class TidyUndo(BaseModel):
    run_id: int
