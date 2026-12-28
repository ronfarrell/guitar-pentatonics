"""What style of music a recording sounds like.

Discogs-EffNet from the Music Technology Group at UPF, a small neural network
that rates a recording against the 400 music styles used by Discogs. Its
weights are licensed CC BY-NC-SA 4.0: fine for personal use, not for a
commercial product. https://essentia.upf.edu/models.html
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

from app.services.model_files import fetch

logger = logging.getLogger(__name__)

_BASE = "https://essentia.upf.edu/models"
_MODEL = (
    "discogs-effnet-bsdynamic-1.onnx",
    f"{_BASE}/feature-extractors/discogs-effnet/discogs-effnet-bsdynamic-1.onnx",
    "a280825b334797cf677939db8cd5762c0392aedd0ca6415dbc1cd083f045e43c",
)
_NAMES = (
    "genre_discogs400.json",
    f"{_BASE}/classification-heads/genre_discogs400/genre_discogs400-discogs-effnet-1.json",
    "2d367319d9b782ffa10f69abf0e805b3ac4e10899025e5bdbaceda3919b243e0",
)
_CACHE_FILE = "genres.json"
_CACHE_VERSION = 1
_RATE = 16000
_SECONDS = 90  # from the middle of the song: plenty to tell the style
_PATCH = 128

_session = None


def prepare() -> None:
    """Download what listening needs, so parallel listeners don't each do it."""
    fetch(*_MODEL)
    fetch(*_NAMES)


def style_names() -> list[str]:
    """Like "Rock---Blues Rock": a family, then a style."""
    return json.loads(fetch(*_NAMES).read_text())["classes"]


def cached_styles(audio_path: str) -> np.ndarray | None:
    try:
        saved = json.loads((Path(audio_path).parent / _CACHE_FILE).read_text())
        if saved["version"] == _CACHE_VERSION:
            return np.array(saved["styles"], dtype=np.float32)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def listen(audio_path: str) -> np.ndarray | None:
    """How strongly a song matches each style, 0 to 1; None if it can't be read."""
    try:
        styles = _listen(audio_path)
    except Exception as e:
        logger.warning(f"[GENRE] Couldn't listen to {audio_path}: {e}")
        return None
    if styles is not None:
        path = Path(audio_path).parent / _CACHE_FILE
        try:
            path.write_text(json.dumps(
                {"version": _CACHE_VERSION, "styles": [round(float(s), 4) for s in styles]}))
        except OSError as e:
            logger.warning(f"[GENRE] Couldn't save {path}: {e}")
    return styles


def _listen(audio_path: str) -> np.ndarray | None:
    global _session
    import essentia
    import onnxruntime

    essentia.log.infoActive = False
    import essentia.standard as es

    if _session is None:
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        _session = onnxruntime.InferenceSession(
            str(fetch(*_MODEL)), options, providers=["CPUExecutionProvider"])

    audio = es.MonoLoader(filename=audio_path, sampleRate=_RATE, resampleQuality=4)()
    middle, half = len(audio) // 2, _RATE * _SECONDS // 2
    audio = audio[max(0, middle - half):middle + half]
    bands = es.TensorflowInputMusiCNN()
    mel = np.array(
        [bands(f) for f in es.FrameGenerator(audio, frameSize=512, hopSize=256, startFromZero=True)],
        dtype=np.float32,
    )
    if len(mel) < _PATCH:
        return None
    patches = np.stack([mel[i:i + _PATCH] for i in range(0, len(mel) - _PATCH + 1, _PATCH)])
    return _session.run(["activations"], {"melspectrogram": patches})[0].mean(axis=0)
