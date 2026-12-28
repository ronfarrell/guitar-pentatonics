"""Small pretrained models, downloaded once and kept with the app's data."""
import hashlib
import logging
import os
import urllib.request
from pathlib import Path

from app.services.separation import MODELS_DIR

logger = logging.getLogger(__name__)


def fetch(name: str, url: str, sha256: str) -> Path:
    """Path to a model file, downloading it the first time. Refuses a file that isn't the expected one."""
    path = MODELS_DIR / name
    if not path.exists():
        logger.info(f"[MODELS] Downloading {name}")
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError(f"The downloaded {name} is corrupt")
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(f".{os.getpid()}.tmp")
        partial.write_bytes(data)
        partial.replace(path)
    return path
