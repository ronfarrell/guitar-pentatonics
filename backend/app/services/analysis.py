"""Main analysis orchestration service"""
import logging
import re
from pathlib import Path

from app.models.analysis import AnalysisRequest, AnalysisResult
from app.services.download import download_youtube_audio, download_youtube_video
from app.services.dsp import ANALYSIS_VERSION, analyze_audio
from app.services.progress import ProgressTracker
from app.services.separation import existing_instrumental, existing_stems, stems_outdated
from app.services.storage import get_cached_analysis, outdated_songs, save_analysis, update_chords

logger = logging.getLogger(__name__)


def friendly_error(error: Exception) -> str:
    """The one line of a failure worth showing: yt-dlp errors arrive as whole logs."""
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    line = next((line for line in reversed(lines) if "ERROR:" in line), lines[-1] if lines else "")
    line = line.split("ERROR:")[-1]
    line = re.sub(r"^\s*\[[^\]]*\]\s*(\S+:\s)?", "", line)  # "[youtube] dQw4w9WgXcQ: "
    line = re.split(r"\s\(caused by|: HTTPS?Connection|\. (?:Please report|Use --|See )", line)[0]
    return line.strip()[:200] or "Something went wrong"


async def process_youtube_video(
    request: AnalysisRequest,
    job_id: str | None = None,
    force: bool = False,
) -> AnalysisResult:
    """
    Complete analysis pipeline with caching and progress tracking:
    1. Return the stored result if there is one (unless `force`)
    2. Download audio and video (cached by URL)
    3. Detect key, tempo and chords
    4. Store and return the result

    With `force`, the stored result is only replaced once the new one exists,
    so a failed reanalysis never costs the user the song.
    """
    progress = ProgressTracker(job_id) if job_id else None
    url = request.youtube_url

    try:
        cached = None if force else get_cached_analysis(url)
        if cached:
            if progress:
                progress.complete("Found cached analysis")
            return cached

        logger.info(f"Processing video: {url}")
        audio_path, metadata = await download_youtube_audio(url, progress)
        video_path = await download_youtube_video(url, progress)

        if progress:
            progress.update("analyzing", 65, "Detecting key and chords...")
        analysis = await analyze_audio(audio_path)

        if progress:
            progress.update("saving", 95, "Saving...")
        result = AnalysisResult(
            **analysis,
            audio_path=audio_path,
            video_path=video_path,
            # Made before a reanalysis, these are still valid: they live in
            # the audio cache dir, which reanalysis keeps.
            instrumental_path=existing_instrumental(audio_path),
            stems=existing_stems(audio_path),
            stems_outdated=stems_outdated(audio_path),
            video_title=metadata.get("title"),
        )
        save_analysis(url, result, ANALYSIS_VERSION)
        if progress:
            progress.complete("Analysis complete")
        return result

    except Exception as e:
        logger.error(f"Analysis error: {e}")
        if progress:
            progress.error(friendly_error(e))
        raise


async def refresh_library(user_id: int, job_id: str) -> None:
    """Redo the chords of every song an older detector analyzed.

    Works from the audio already on disk and saves song by song, so stopping
    halfway keeps what's done and a second run picks up the rest.
    """
    progress = ProgressTracker(job_id)
    songs = outdated_songs(user_id, ANALYSIS_VERSION)
    failed = 0
    for i, (song_id, audio_path, title) in enumerate(songs):
        progress.update("analyzing", int(100 * i / len(songs)), f"{i + 1}/{len(songs)}: {title}")
        try:
            if not Path(audio_path).exists():
                raise FileNotFoundError(audio_path)
            update_chords(song_id, await analyze_audio(audio_path), ANALYSIS_VERSION)
        except Exception as e:
            failed += 1
            logger.error(f"[REFRESH] Song {song_id} failed: {e}")
    done = len(songs) - failed
    progress.complete(f"Refreshed {done} songs" + (f", {failed} failed" if failed else ""))
