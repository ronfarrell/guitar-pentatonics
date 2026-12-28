"""Vocal removal and stem separation: file layout, caching and job handling.

The separation itself happens in app.services.stem_worker, run as a subprocess.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from app.services.progress import ProgressTracker

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).parent.parent.parent
DATA_DIR = BACKEND_DIR / "data"
# Keep downloaded Demucs model weights inside the data dir so they persist
# in the Docker volume across container rebuilds.
MODELS_DIR = DATA_DIR / "models"

SEPARATION_TIMEOUT = 3600  # seconds; CPU separation of a long song is slow

INSTRUMENTAL_STEM = "instrumental"
STEM_NAMES = ["vocals", "drums", "bass", "guitar", "piano", "other"]
STEMS_DIRNAME = "stems"

# Beta: the guitar stem re-split into rhythm/lead by app.services.guitar_split.
# These are optional add-ons — a song may have the 6 core stems without them.
BETA_GUITAR_STEMS = ["guitar_rhythm", "guitar_lead"]

# Bump when separation improves: older stems are then offered a re-split.
# Version 1 (single model, MP3 files) predates the marker file.
STEMS_VERSION = 2
_VERSION_FILE = "version.json"

# One separation at a time: two would fight over GPU memory, and both lose.
_separation_lock = asyncio.Lock()


def _find_audio(directory: Path, name: str) -> Path | None:
    """`name` as FLAC, or as the MP3 that versions before 2 produced."""
    for suffix in (".flac", ".mp3"):
        path = directory / f"{name}{suffix}"
        if path.exists():
            return path
    return None


def existing_instrumental(audio_path: str | None) -> str | None:
    """Return the cached instrumental path if one was already generated."""
    if not audio_path:
        return None
    path = _find_audio(Path(audio_path).parent, INSTRUMENTAL_STEM)
    return str(path) if path else None


def stems_dir_for(audio_path: str) -> Path:
    """Cached stems live in a subdirectory next to the source audio file."""
    return Path(audio_path).parent / STEMS_DIRNAME


def existing_stems(audio_path: str | None) -> dict[str, str] | None:
    """
    Return {stem_name: path} if a complete core stem set was already
    generated. If the beta rhythm/lead guitar split was also produced, those
    optional stems are included in the returned dict.
    """
    if not audio_path:
        return None
    stems_dir = stems_dir_for(audio_path)
    found = {name: _find_audio(stems_dir, name) for name in STEM_NAMES + BETA_GUITAR_STEMS}
    if not all(found[name] for name in STEM_NAMES):
        return None
    return {name: str(path) for name, path in found.items() if path}


def stems_outdated(audio_path: str | None) -> bool:
    """True if the song has stems made by an older version of the pipeline."""
    if not audio_path or not existing_stems(audio_path):
        return False
    try:
        version = json.loads((stems_dir_for(audio_path) / _VERSION_FILE).read_text())["version"]
    except (OSError, ValueError, KeyError):
        return True
    return version < STEMS_VERSION


def _run_worker(cmd: list[str], env: dict, on_percent) -> tuple[int, str]:
    """Run the worker to completion. Returns (returncode, tail of its stderr)."""
    with tempfile.TemporaryFile("w+", errors="replace") as stderr:
        proc = subprocess.Popen(
            cmd, cwd=BACKEND_DIR, env=env, text=True,
            stdout=subprocess.PIPE, stderr=stderr,
        )
        # Killing it ends its output, which ends the loop below. A thread
        # can't be cancelled from asyncio, so the timeout has to live here.
        timer = threading.Timer(SEPARATION_TIMEOUT, proc.kill)
        timer.start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if match := re.fullmatch(r"(\d{1,3})%\s*", line):
                    on_percent(min(100, int(match.group(1))))
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
        stderr.seek(0)
        return proc.returncode, stderr.read()[-2000:]


async def _separate(
    mode: str,
    audio_path: str,
    out_dir: Path,
    progress: ProgressTracker | None,
    band: tuple[int, int],
    label: str,
) -> None:
    """Run the stem worker, mapping its 0-100% into `band`."""
    if not Path(audio_path).exists():
        raise ValueError("The song's audio file is missing. Reanalyze it to download it again.")

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    # Demucs ≥4.1 fetches weights via huggingface-hub; older paths use torch hub
    env.setdefault("HF_HOME", str(MODELS_DIR / "huggingface"))
    env.setdefault("TORCH_HOME", str(MODELS_DIR))

    def on_percent(pct: int) -> None:
        if progress:
            scaled = band[0] + int(pct * (band[1] - band[0]) / 100)
            progress.update("separating", scaled, f"{label}... {pct}%")

    if progress:
        progress.update("separating", band[0], f"{label} (first run downloads the model)...")
    cmd = [sys.executable, "-m", "app.services.stem_worker", mode, str(audio_path), str(out_dir)]
    logger.info(f"[SEPARATE] {mode}: {audio_path}")
    returncode, stderr = await asyncio.to_thread(_run_worker, cmd, env, on_percent)
    if returncode != 0:
        logger.error(f"[SEPARATE] {mode} failed ({returncode}): {stderr}")
        raise ValueError(f"{label} failed")


async def separate_instrumental(audio_path: str, progress: ProgressTracker | None = None) -> str:
    """
    Produce a vocals-free version of the song next to the source audio, once.

    Returns its path. On failure the tracker is marked as errored.
    """
    try:
        if progress:
            progress.update("separating", 2, "Waiting for another separation to finish..."
                            if _separation_lock.locked() else "Starting...")
        async with _separation_lock:
            # Checked inside the lock: a duplicate request may just have made it.
            cached = existing_instrumental(audio_path)
            if not cached:
                folder = Path(audio_path).parent
                tmp = Path(tempfile.mkdtemp(prefix="separate-", dir=folder))
                try:
                    await _separate("vocals", audio_path, tmp, progress, (5, 98), "Removing vocals")
                    target = folder / f"{INSTRUMENTAL_STEM}.flac"
                    os.replace(tmp / target.name, target)
                    cached = str(target)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
    except Exception as e:
        if progress:
            progress.error(str(e))
        raise
    if progress:
        progress.complete("Backing track ready")
    return cached


async def separate_stems(
    audio_path: str,
    progress: ProgressTracker | None = None,
    *,
    refresh: bool = False,
    finalize: bool = True,
    band: tuple[int, int] = (5, 98),
) -> dict[str, str]:
    """
    Split the song into six stems (vocals, drums, bass, guitar, piano, other),
    cached next to the audio.

    Args:
        refresh: replace stems left by an older version of the pipeline. The
            old ones stay in place until the new set is complete.
        finalize: when False, never mark the tracker completed —
            used when separation is one step of a larger tracked job.

    Returns:
        {stem_name: path} for all stems.
    """
    try:
        if progress:
            progress.update("separating", 2, "Waiting for another separation to finish..."
                            if _separation_lock.locked() else "Starting...")
        async with _separation_lock:
            cached = existing_stems(audio_path)
            if not cached or (refresh and stems_outdated(audio_path)):
                target = stems_dir_for(audio_path)
                tmp = Path(tempfile.mkdtemp(prefix="separate-", dir=target.parent))
                try:
                    await _separate("stems", audio_path, tmp, progress, band, "Splitting stems")
                    (tmp / _VERSION_FILE).write_text(json.dumps({"version": STEMS_VERSION}))
                    if cached and "guitar_lead" in cached:
                        # Carry the rhythm/lead split over to the new guitar stem.
                        from app.services.guitar_split import split_guitar_roles
                        await asyncio.to_thread(
                            split_guitar_roles, str(tmp / "guitar.flac"),
                            *(str(tmp / f"{name}.flac") for name in BETA_GUITAR_STEMS),
                        )
                    if target.exists():
                        shutil.rmtree(target)
                    tmp.chmod(0o755)
                    os.replace(tmp, target)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                cached = existing_stems(audio_path)
                if not cached:
                    raise ValueError("Splitting stems produced no output")
    except Exception as e:
        if progress:
            progress.error(str(e))
        raise
    if progress and finalize:
        progress.complete("Stems ready")
    return cached


async def separate_guitar_roles(
    audio_path: str,
    progress: ProgressTracker | None = None,
) -> dict[str, str]:
    """
    Beta: split the guitar stem into rhythm and lead parts.

    Ensures the 6-stem split exists first (running it if needed), then re-mixes
    the guitar stem into guitar_rhythm/guitar_lead via a heuristic (panning,
    with a mono register fallback — see app.services.guitar_split). Results are
    cached alongside the other stems.

    Returns the full stems dict including the two beta stems.
    """
    from app.services.guitar_split import split_guitar_roles

    # The role split runs on the guitar stem, so make sure the core stems
    # exist first. separate_stems is cached, so this is cheap on a re-run.
    stems = existing_stems(audio_path)
    if not stems:
        if progress:
            progress.update("separating", 5, "Splitting stems first...")
        stems = await separate_stems(
            audio_path, progress, finalize=False, band=(5, 70),
        )

    stems_dir = stems_dir_for(audio_path)
    rhythm_path = stems_dir / f"{BETA_GUITAR_STEMS[0]}.flac"
    lead_path = stems_dir / f"{BETA_GUITAR_STEMS[1]}.flac"

    if all(name in stems for name in BETA_GUITAR_STEMS):
        logger.info(f"[GUITAR-SPLIT] Cache hit: {stems_dir}")
        if progress:
            progress.complete("Using cached guitar split")
        return stems

    guitar_stem = stems.get("guitar")
    if not guitar_stem or not Path(guitar_stem).exists():
        if progress:
            progress.error("No guitar stem to split")
        raise ValueError("Guitar stem not available for role split")

    if progress:
        progress.update("separating", 75, "Splitting guitar into rhythm & lead...")

    try:
        method = await asyncio.wait_for(
            asyncio.to_thread(
                split_guitar_roles, guitar_stem, str(rhythm_path), str(lead_path)
            ),
            timeout=SEPARATION_TIMEOUT,
        )
    except asyncio.TimeoutError:
        rhythm_path.unlink(missing_ok=True)
        lead_path.unlink(missing_ok=True)
        logger.error("[GUITAR-SPLIT] Timed out")
        if progress:
            progress.error("Guitar split timed out")
        raise ValueError("Guitar split timed out")
    except Exception as e:
        rhythm_path.unlink(missing_ok=True)
        lead_path.unlink(missing_ok=True)
        logger.error(f"[GUITAR-SPLIT] Failed: {e}", exc_info=True)
        if progress:
            progress.error("Guitar split failed")
        raise ValueError(f"Guitar split failed: {e}")

    logger.info(f"[GUITAR-SPLIT] Done via {method} method")
    if progress:
        progress.complete("Guitar split ready")
    return {**stems, "guitar_rhythm": str(rhythm_path), "guitar_lead": str(lead_path)}
