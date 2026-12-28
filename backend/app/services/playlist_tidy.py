"""Files loose songs into playlists, and can take it back.

A run only ever adds: it puts songs that are in no playlist into one, making
new playlists where needed. Songs already filed stay put, and nothing is
deleted. Each run is recorded, so undoing it removes exactly what it added.
"""
from __future__ import annotations

import asyncio
import json
import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from app.services import song_genre
from app.services.organizer import Plan, Song, make_plan
from app.services.progress import ProgressTracker
from app.services.storage import _get_db_connection, init_db

logger = logging.getLogger(__name__)

_LISTENERS = max(1, min(4, (os.cpu_count() or 2) // 2))


@contextmanager
def _database(write: bool = False):
    """A cursor; with `write`, all of its changes happen or none do."""
    init_db()
    conn = _get_db_connection()
    try:
        cursor = conn.cursor()
        if write:
            cursor.execute("BEGIN IMMEDIATE")
        yield cursor
        if write:
            conn.commit()
    except BaseException:
        if write and conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def _playlists(cursor, user_id: int) -> dict[int, str]:
    cursor.execute("SELECT id, name FROM playlists WHERE user_id = ? ORDER BY position, id", (user_id,))
    return dict(cursor.fetchall())


def _filed(cursor, user_id: int) -> dict[str, int]:
    """url_hash -> playlist, for every song the user has filed."""
    cursor.execute(
        """
        SELECT ps.url_hash, ps.playlist_id FROM playlist_songs ps
        JOIN playlists p ON p.id = ps.playlist_id AND p.user_id = ?
        """,
        (user_id,),
    )
    return dict(cursor.fetchall())


def _library(cursor, user_id: int) -> list[tuple[int, str, str | None, str | None]]:
    cursor.execute(
        """
        SELECT a.id, a.url_hash, a.video_title, a.audio_path FROM analyses a
        JOIN user_songs us ON us.url_hash = a.url_hash AND us.user_id = ?
        ORDER BY us.added_at, a.id
        """,
        (user_id,),
    )
    return cursor.fetchall()


# ---------------------------------------------------------------- deciding

def _metadata(audio_path: str | None) -> dict:
    if not audio_path:
        return {}
    try:
        found = json.loads((Path(audio_path).parent / "metadata.json").read_text())
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _hear_styles(songs: list[Song], paths: dict[str, str], on_song: Callable[[int, int], None]) -> list[str]:
    """Fill in the style of every recording. Returns what the styles are called.

    Only the first run has to listen; the answers are kept next to the audio.
    """
    try:
        names = song_genre.style_names()
        unheard = {}
        for song in songs:
            path = paths.get(song.url_hash)
            if path and Path(path).exists():
                song.styles = song_genre.cached_styles(path)
                if song.styles is None:
                    unheard[path] = song
        if unheard:
            song_genre.prepare()
            # Separate processes, because decoding audio would hold up the API
            with ProcessPoolExecutor(_LISTENERS, multiprocessing.get_context("spawn")) as pool:
                jobs = {pool.submit(song_genre.listen, path): song for path, song in unheard.items()}
                for done, job in enumerate(as_completed(jobs), start=1):
                    jobs[job].styles = job.result()
                    on_song(done, len(jobs))
        return names
    except Exception as e:
        # The artist and the words are still plenty to go on
        logger.warning(f"[TIDY] Carrying on without listening: {e}", exc_info=True)
        for song in songs:
            song.styles = None
        return []


def _decide(user_id: int, progress: ProgressTracker) -> Plan:
    with _database() as cursor:
        playlists = _playlists(cursor, user_id)
        filed = _filed(cursor, user_id)
        rows = _library(cursor, user_id)
    paths = {url_hash: path for _, url_hash, _, path in rows if path}
    songs = []
    for song_id, url_hash, title, path in rows:
        metadata = _metadata(path)
        songs.append(Song(song_id, url_hash, title or metadata.get("title") or "", metadata,
                          playlist=filed.get(url_hash)))
    if all(s.playlist is not None for s in songs):
        return Plan()

    progress.update("analyzing", 5, "Listening to your songs...")
    styles = _hear_styles(songs, paths, lambda done, total: progress.update(
        "analyzing", 5 + 75 * done // total, f"Listening to song {done} of {total}..."))
    progress.update("analyzing", 85, "Sorting your songs...")
    return make_plan(songs, playlists, styles)


# ------------------------------------------------------- applying, undoing

def apply_plan(user_id: int, plan: Plan) -> int | None:
    """Carry out a plan. Returns the run's id, or None if it changed nothing.

    Time has passed since the plan was made, so anything the user has filed,
    renamed or deleted in the meantime is respected.
    """
    with _database(write=True) as cursor:
        playlists = _playlists(cursor, user_id)
        filed = _filed(cursor, user_id)
        loose = {url_hash for _, url_hash, _, _ in _library(cursor, user_id)} - filed.keys()

        targets = [(playlist, [h for h, p in plan.placed.items() if p == playlist])
                   for playlist in playlists]
        moves, created = [], []
        for name, hashes in plan.created:
            hashes = [h for h in hashes if h in loose]
            if hashes:
                cursor.execute(
                    """
                    INSERT INTO playlists (name, user_id, position)
                    SELECT ?, ?, COALESCE(MAX(position), -1) + 1 FROM playlists WHERE user_id = ?
                    """,
                    (name, user_id, user_id),
                )
                created.append({"id": cursor.lastrowid, "name": name})
                targets.append((cursor.lastrowid, hashes))

        for playlist, hashes in targets:
            cursor.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM playlist_songs WHERE playlist_id = ?",
                (playlist,),
            )
            position = cursor.fetchone()[0]
            for url_hash in hashes:
                if url_hash not in loose:
                    continue
                cursor.execute(
                    "INSERT INTO playlist_songs (playlist_id, url_hash, position) VALUES (?, ?, ?)",
                    (playlist, url_hash, position),
                )
                position += 1
                moves.append([url_hash, playlist])

        if not moves:
            return None
        cursor.execute(
            "INSERT INTO playlist_tidy_runs (user_id, changes) VALUES (?, ?)",
            (user_id, json.dumps({"moves": moves, "created": created})),
        )
        run_id = cursor.lastrowid
    logger.info(f"[TIDY] Run {run_id}: filed {len(moves)} songs, made {len(created)} playlists")
    return run_id


def _latest_run(cursor, user_id: int) -> tuple[int, dict] | None:
    """The newest run with something left to undo, and what is left of it."""
    playlists = _playlists(cursor, user_id)
    filed = _filed(cursor, user_id)
    cursor.execute(
        "SELECT id, changes FROM playlist_tidy_runs WHERE user_id = ? ORDER BY id DESC", (user_id,))
    for run_id, raw in cursor.fetchall():
        changes = json.loads(raw)
        moves = [(h, p) for h, p in changes["moves"] if filed.get(h) == p]
        if moves:
            return run_id, {"moves": moves, "playlists": playlists, "created": changes["created"]}
    return None


def last_run(user_id: int) -> dict | None:
    """What the latest tidy-up did, leaving out anything moved since."""
    with _database() as cursor:
        run = _latest_run(cursor, user_id)
        if run is None:
            return None
        run_id, changes = run
        songs = {h: (song_id, title, path) for song_id, h, title, path in _library(cursor, user_id)}
    new = {c["id"] for c in changes["created"]}
    groups: dict[int, dict] = {}
    for url_hash, playlist in changes["moves"]:
        if url_hash not in songs:
            continue
        group = groups.setdefault(playlist, {
            "id": playlist, "name": changes["playlists"][playlist],
            "created": playlist in new, "songs": [],
        })
        song_id, title, path = songs[url_hash]
        group["songs"].append({"id": song_id, "title": title or _metadata(path).get("title") or "Untitled"})
    return {"id": run_id, "playlists": list(groups.values())} if groups else None


def undo_run(user_id: int, run_id: int) -> bool:
    """Put the songs of the latest run back where they were: in no playlist.

    Songs the user has since moved stay where the user put them, and so does a
    new playlist that they have renamed or added to.
    """
    with _database(write=True) as cursor:
        run = _latest_run(cursor, user_id)
        if run is None or run[0] != run_id:
            return False
        changes = run[1]
        cursor.executemany(
            "DELETE FROM playlist_songs WHERE url_hash = ? AND playlist_id = ?", changes["moves"])
        for made in changes["created"]:
            cursor.execute(
                """
                DELETE FROM playlists WHERE id = ? AND user_id = ? AND name = ?
                  AND NOT EXISTS (SELECT 1 FROM playlist_songs WHERE playlist_id = playlists.id)
                """,
                (made["id"], user_id, made["name"]),
            )
        cursor.execute("DELETE FROM playlist_tidy_runs WHERE id = ?", (run_id,))
    logger.info(f"[TIDY] Undid run {run_id}")
    return True


# --------------------------------------------------------------------- job

async def tidy(user_id: int, job_id: str) -> None:
    progress = ProgressTracker(job_id)
    try:
        plan = await asyncio.to_thread(_decide, user_id, progress)
        run_id = await asyncio.to_thread(apply_plan, user_id, plan)
        # The message carries the run's id, or nothing if there was no change
        progress.complete(str(run_id or ""))
    except Exception as e:
        logger.error(f"[TIDY] Job {job_id} failed: {e}", exc_info=True)
        progress.error("Couldn't tidy your playlists. Nothing was changed.")
