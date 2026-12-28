from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse, FileResponse
from fastapi import HTTPException
from pathlib import Path
from app.models.analysis import AnalysisRequest, AnalysisResult, StemsRequest
from app.services.analysis import friendly_error, process_youtube_video
from app.services.notes import cached_tab, make_tab
from app.services.progress import get_progress, cleanup_progress, ProgressTracker
from app.services.separation import (
    separate_instrumental,
    existing_instrumental,
    separate_stems,
    separate_guitar_roles,
    existing_stems,
    stems_outdated,
    BETA_GUITAR_STEMS,
)
from app.services.storage import get_cached_analysis, set_instrumental_path, add_to_library
from app.api.deps import current_user
from app.services.background import spawn
import logging
import uuid
import asyncio
import json
import mimetypes

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/demo")
def demo_analysis():
    """Demo endpoint for testing (no actual analysis)"""
    return {
        "key": "A Minor",
        "chords": [
            {"start": 1, "end": 4, "chord": "Am"},
            {"start": 4, "end": 8, "chord": "F"},
            {"start": 8, "end": 12, "chord": "C"},
        ],
    }


@router.post("/start")
async def start_analysis(request: AnalysisRequest, user: dict = Depends(current_user)) -> dict:
    """
    Start analysis and return a job ID for progress tracking
    
    Returns:
        {"job_id": "uuid", "status": "processing"}
    """
    job_id = str(uuid.uuid4())
    logger.info(f"Started analysis job {job_id} for: {request.youtube_url}")
    add_to_library(user["id"], request.youtube_url)
    
    # Start the analysis in background
    spawn(process_youtube_video(request, job_id), f"analysis:{job_id}")
    
    return {"job_id": job_id, "status": "processing"}


@router.get("/progress/{job_id}")
def get_analysis_progress(job_id: str) -> dict:
    """
    Get current progress for a job
    
    Returns:
        {
            "status": "downloading|analyzing|saving|completed|error",
            "percentage": 0-100,
            "message": "Human readable message",
            "started_at": "ISO timestamp",
            "completed_at": "ISO timestamp or null"
        }
    """
    progress = get_progress(job_id)
    if not progress:
        return {"status": "not_found", "message": "Job not found"}
    return progress


@router.get("/stream/{job_id}")
async def stream_analysis_progress(job_id: str):
    """
    Stream progress updates as Server-Sent Events
    
    Frontend usage:
        const eventSource = new EventSource('/analysis/stream/job_id');
        eventSource.onmessage = (event) => {
            const progress = JSON.parse(event.data);
            console.log(progress.percentage, progress.message);
        };
    """
    async def progress_generator():
        import time
        last_keepalive = time.monotonic()
        missing = 0
        try:
            while True:
                progress = get_progress(job_id)
                if progress:
                    yield f"data: {json.dumps(progress)}\n\n"
                    if progress["status"] in ["completed", "error"]:
                        # Later, not now: another tab may be following the same
                        # job, or this one may reconnect to read the outcome.
                        asyncio.get_running_loop().call_later(60, cleanup_progress, job_id)
                        break
                else:
                    # A brand-new job may not have registered yet; one still
                    # missing after a few seconds is gone (server restart).
                    missing += 1
                    if missing > 6:
                        gone = {"status": "error", "percentage": -1, "message": "This job is no longer running"}
                        yield f"data: {json.dumps(gone)}\n\n"
                        break
                now = time.monotonic()
                if now - last_keepalive >= 15:
                    yield ": keepalive\n\n"
                    last_keepalive = now
                await asyncio.sleep(0.5)
        except (asyncio.CancelledError, GeneratorExit):
            pass  # Client disconnected — don't clean up, job is still running
    
    return StreamingResponse(
        progress_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )


@router.post("")
async def analyze_youtube(request: AnalysisRequest, user: dict = Depends(current_user)) -> AnalysisResult:
    """
    Analyze a YouTube video for musical key and chords (blocking call)
    
    For long videos, consider using /start + /stream for progress updates
    """
    logger.info(f"Analysis request received for: {request.youtube_url}")
    add_to_library(user["id"], request.youtube_url)
    
    try:
        result = await process_youtube_video(request)
        logger.info(f"Analysis completed successfully")
        return result
    except Exception as e:
        logger.error(f"Analysis error: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=friendly_error(e))


@router.post("/instrumental/start")
async def start_instrumental(request: AnalysisRequest, _user: dict = Depends(current_user)) -> dict:
    """
    Start vocal separation for an already-analyzed song.

    Returns {"status": "completed", "instrumental_path": ...} if a backing
    track already exists, otherwise {"job_id": ..., "status": "processing"}
    for tracking via the existing /progress and /stream endpoints.
    """
    cached = get_cached_analysis(request.youtube_url)
    if not cached or not cached.audio_path:
        raise HTTPException(status_code=404, detail="Song has not been analyzed yet")

    # Already separated (DB record, or file left over from a reanalyze)
    instrumental = cached.instrumental_path or existing_instrumental(cached.audio_path)
    if instrumental and Path(instrumental).exists():
        if instrumental != cached.instrumental_path:
            set_instrumental_path(request.youtube_url, instrumental)
        return {"status": "completed", "instrumental_path": instrumental}

    job_id = str(uuid.uuid4())
    logger.info(f"Started separation job {job_id} for: {request.youtube_url}")

    async def run_separation():
        progress = ProgressTracker(job_id)
        try:
            path = await separate_instrumental(cached.audio_path, progress)
            set_instrumental_path(request.youtube_url, path)
        except Exception as e:
            logger.error(f"Separation job {job_id} failed: {e}", exc_info=True)

    spawn(run_separation(), f"separation:{job_id}")
    return {"job_id": job_id, "status": "processing"}


@router.post("/stems/start")
async def start_stems(request: StemsRequest, _user: dict = Depends(current_user)) -> dict:
    """
    Start a full 6-stem split (vocals/drums/bass/guitar/piano/other) for an
    already-analyzed song. With `refresh`, stems from an older pipeline are
    redone.

    Returns {"status": "completed", "stems": {...}} if stems already exist,
    otherwise {"job_id": ..., "status": "processing"} for tracking via the
    existing /progress and /stream endpoints.
    """
    cached = get_cached_analysis(request.youtube_url)
    if not cached or not cached.audio_path:
        raise HTTPException(status_code=404, detail="Song has not been analyzed yet")

    stems = existing_stems(cached.audio_path)
    if stems and not (request.refresh and stems_outdated(cached.audio_path)):
        return {"status": "completed", "stems": stems}

    job_id = str(uuid.uuid4())
    logger.info(f"Started stem split job {job_id} for: {request.youtube_url}")

    async def run_split():
        progress = ProgressTracker(job_id)
        try:
            await separate_stems(cached.audio_path, progress, refresh=request.refresh)
        except Exception as e:
            logger.error(f"Stem split job {job_id} failed: {e}", exc_info=True)

    spawn(run_split(), f"split:{job_id}")
    return {"job_id": job_id, "status": "processing"}


@router.post("/guitar-split/start")
async def start_guitar_split(request: AnalysisRequest, _user: dict = Depends(current_user)) -> dict:
    """
    Beta: split the guitar stem into rhythm/lead parts for an already-analyzed
    song. Ensures the 6-stem split exists first (running it if needed).

    Returns {"status": "completed", "stems": {...}} if the split already
    exists, otherwise {"job_id": ..., "status": "processing"} for tracking via
    the existing /progress and /stream endpoints.
    """
    cached = get_cached_analysis(request.youtube_url)
    if not cached or not cached.audio_path:
        raise HTTPException(status_code=404, detail="Song has not been analyzed yet")

    stems = existing_stems(cached.audio_path)
    if stems and all(name in stems for name in BETA_GUITAR_STEMS):
        return {"status": "completed", "stems": stems}

    job_id = str(uuid.uuid4())
    logger.info(f"Started guitar-split job {job_id} for: {request.youtube_url}")

    async def run_guitar_split():
        progress = ProgressTracker(job_id)
        try:
            await separate_guitar_roles(cached.audio_path, progress)
        except Exception as e:
            logger.error(f"Guitar-split job {job_id} failed: {e}", exc_info=True)

    spawn(run_guitar_split(), f"guitar-split:{job_id}")
    return {"job_id": job_id, "status": "processing"}


@router.post("/notes/start")
async def start_notes(request: AnalysisRequest, _user: dict = Depends(current_user)) -> dict:
    """
    Beta: write guitar tab for an already-analyzed song, splitting it into stems first if that hasn't been done.

    Returns {"status": "completed", "notes": [...], "bars": [...],
    "beats": [...]} if it has been done before,
    otherwise {"job_id": ..., "status": "processing"} for tracking via the
    existing /progress and /stream endpoints.
    """
    cached = get_cached_analysis(request.youtube_url)
    if not cached or not cached.audio_path:
        raise HTTPException(status_code=404, detail="Song has not been analyzed yet")
    audio_path = cached.audio_path

    stems = existing_stems(audio_path)
    if stems and (tab := cached_tab(audio_path, stems)):
        return {"status": "completed", **tab}

    job_id = str(uuid.uuid4())
    logger.info(f"Started notes job {job_id} for: {request.youtube_url}")

    async def run_notes():
        progress = ProgressTracker(job_id)
        try:
            found = existing_stems(audio_path) or await separate_stems(
                audio_path, progress, finalize=False, band=(5, 85),
            )
            progress.update("analyzing", 90, "Finding the notes...")
            await asyncio.to_thread(make_tab, audio_path, found, [c.start for c in cached.chords])
            progress.complete("Notes ready")
        except Exception as e:
            logger.error(f"Notes job {job_id} failed: {e}", exc_info=True)
            progress.error("Couldn't work out the notes for this song")

    spawn(run_notes(), f"notes:{job_id}")
    return {"job_id": job_id, "status": "processing"}


@router.get("/audio/{file_path:path}")
async def serve_audio(file_path: str):
    """
    Serve audio files (e.g. generated instrumentals) from local cache

    Usage: GET /analysis/audio/backend/data/audio/{hash}/instrumental.mp3
    """
    try:
        full_path = Path(file_path)

        # Security check: ensure path is within data directory
        data_dir = Path(__file__).parent.parent.parent / "data"
        if not full_path.resolve().is_relative_to(data_dir.resolve()):
            raise HTTPException(status_code=403, detail="Access denied")

        if not full_path.exists():
            raise HTTPException(status_code=404, detail="Audio not found")

        logger.info(f"Serving audio: {full_path}")

        return FileResponse(
            full_path,
            media_type=mimetypes.guess_type(full_path.name)[0] or "audio/mpeg",
            headers={"Content-Disposition": "inline"}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving audio: {str(e)}")
        raise HTTPException(status_code=500, detail="Error serving audio")


@router.get("/video/{file_path:path}")
async def serve_video(file_path: str):
    """
    Serve video files from local cache
    
    Usage: GET /analysis/video/backend/data/videos/{hash}/video.mp4
    """
    try:
        # Convert file_path to Path object
        full_path = Path(file_path)
        
        # Security check: ensure path is within data directory
        data_dir = Path(__file__).parent.parent.parent / "data"
        if not full_path.resolve().is_relative_to(data_dir.resolve()):
            raise HTTPException(status_code=403, detail="Access denied")
        
        # Check if file exists
        if not full_path.exists():
            raise HTTPException(status_code=404, detail="Video not found")
        
        logger.info(f"Serving video: {full_path}")
        
        # Serve with appropriate media type
        return FileResponse(
            full_path,
            media_type="video/mp4",
            headers={"Content-Disposition": "inline"}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving video: {str(e)}")
        raise HTTPException(status_code=500, detail="Error serving video")