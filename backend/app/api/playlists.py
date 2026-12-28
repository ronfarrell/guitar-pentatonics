import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import current_user
from app.models.playlist import (
    Playlist,
    PlaylistCreate,
    PlaylistList,
    PlaylistRename,
    PlaylistReorder,
    PlaylistSongAdd,
    TidyRun,
    TidyUndo,
)
from app.services import playlist_tidy
from app.services import playlists as service
from app.services.background import spawn

import logging

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("", response_model=PlaylistList)
def list_playlists(user: dict = Depends(current_user)):
    return PlaylistList(playlists=service.list_playlists(user["id"]))


@router.post("", response_model=Playlist, status_code=201)
def create_playlist(body: PlaylistCreate, user: dict = Depends(current_user)):
    return service.create_playlist(user["id"], body.name.strip())


# user id -> job id of their running tidy-up
_tidying: dict[int, str] = {}


@router.post("/tidy")
async def start_tidy(user: dict = Depends(current_user)) -> dict:
    """File the user's loose songs into playlists, in the background.

    Joins the tidy-up already running, if there is one.
    """
    user_id = user["id"]
    if user_id not in _tidying:
        job_id = str(uuid.uuid4())
        _tidying[user_id] = job_id
        task = spawn(playlist_tidy.tidy(user_id, job_id), f"tidy:{job_id}")
        task.add_done_callback(lambda _: _tidying.pop(user_id, None))
    return {"job_id": _tidying[user_id]}


@router.get("/tidy", response_model=TidyRun | None)
def last_tidy(user: dict = Depends(current_user)):
    """The latest tidy-up that can still be undone, if any."""
    return playlist_tidy.last_run(user["id"])


@router.post("/tidy/undo")
def undo_tidy(body: TidyUndo, user: dict = Depends(current_user)):
    if not playlist_tidy.undo_run(user["id"], body.run_id):
        raise HTTPException(status_code=409, detail="That tidy-up can't be undone any more")
    return {"status": "undone"}


@router.patch("/{playlist_id}", response_model=Playlist)
def rename_playlist(playlist_id: int, body: PlaylistRename, user: dict = Depends(current_user)):
    if not service.rename_playlist(user["id"], playlist_id, body.name.strip()):
        raise HTTPException(status_code=404, detail="Playlist not found")

    return service.get_playlist(user["id"], playlist_id)


@router.delete("/{playlist_id}")
def delete_playlist(playlist_id: int, user: dict = Depends(current_user)):
    if not service.delete_playlist(user["id"], playlist_id):
        raise HTTPException(status_code=404, detail="Playlist not found")

    return {"status": "deleted", "id": playlist_id}


@router.post("/{playlist_id}/songs", response_model=Playlist)
def add_song(playlist_id: int, body: PlaylistSongAdd, user: dict = Depends(current_user)):
    result = service.add_song(user["id"], playlist_id, body.song_id)

    if result == "no_playlist":
        raise HTTPException(status_code=404, detail="Playlist not found")
    if result == "no_song":
        raise HTTPException(status_code=404, detail="Song not found")

    return service.get_playlist(user["id"], playlist_id)


@router.delete("/{playlist_id}/songs/{song_id}", response_model=Playlist)
def remove_song(playlist_id: int, song_id: int, user: dict = Depends(current_user)):
    if service.remove_song(user["id"], playlist_id, song_id) == "no_song":
        raise HTTPException(status_code=404, detail="Song not found")

    playlist = service.get_playlist(user["id"], playlist_id)
    if playlist is None:
        raise HTTPException(status_code=404, detail="Playlist not found")

    return playlist


@router.delete("/songs/{song_id}")
def remove_song_everywhere(song_id: int, user: dict = Depends(current_user)):
    """Drop a song from every playlist — the 'back to All Songs' action."""
    if service.remove_song_everywhere(user["id"], song_id) == "no_song":
        raise HTTPException(status_code=404, detail="Song not found")

    return {"status": "removed", "song_id": song_id}


@router.put("/{playlist_id}/songs", response_model=Playlist)
def reorder_songs(playlist_id: int, body: PlaylistReorder, user: dict = Depends(current_user)):
    if service.reorder_songs(user["id"], playlist_id, body.song_ids) == "no_playlist":
        raise HTTPException(status_code=404, detail="Playlist not found")

    return service.get_playlist(user["id"], playlist_id)
