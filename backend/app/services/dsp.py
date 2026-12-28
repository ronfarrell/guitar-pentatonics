"""Audio -> key, tempo and chord timeline."""

import asyncio
import logging

import essentia
import essentia.standard as es
import numpy as np

from app.models.analysis import Chord
from app.services.chord_model import FRAME_SECONDS, LABELS, NO_CHORD, SAMPLE_RATE, chord_log_probs
from app.services.theory import refine_key, respell

logger = logging.getLogger(__name__)
essentia.log.infoActive = False
essentia.log.warningActive = False

# Bump when chord detection improves: songs analyzed by an older version are
# then offered a refresh in the library.
ANALYSIS_VERSION = 2

_ESSENTIA_RATE = 44100

# Cost (in log-probability) of changing chord. Chords nearly always change on
# a beat, so leaving one between beats takes much stronger evidence.
_CHANGE_ON_BEAT = 3.0
_CHANGE_OFF_BEAT = 8.0
# Used throughout when the beat tracker isn't sure of itself (its confidence
# runs 0-5.3, and its authors call anything under 1 unreliable).
_CHANGE_NO_BEATS = 4.0
_MIN_BEAT_CONFIDENCE = 1.0


# Nudge (in log-probability) away from "no chord", which the model overuses in
# sparse passages where a player still wants to see something.
_NO_CHORD_PENALTY = 1.0


def decode(log_probs: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """Most likely chord per frame (Viterbi), with changes drawn to the beat."""
    log_probs = log_probs.copy()
    log_probs[:, LABELS.index(NO_CHORD)] -= _NO_CHORD_PENALTY
    frames, states = log_probs.shape
    if len(beats):
        change_cost = np.full(frames, _CHANGE_OFF_BEAT)
        on_beat = np.round(np.asarray(beats) / FRAME_SECONDS).astype(int)
        change_cost[on_beat[(on_beat >= 0) & (on_beat < frames)]] = _CHANGE_ON_BEAT
    else:
        change_cost = np.full(frames, _CHANGE_NO_BEATS)

    score = log_probs[0].copy()
    came_from = np.zeros((frames, states), dtype=np.int16)
    stay = np.arange(states)
    for t in range(1, frames):
        best = int(score.argmax())
        switched = score[best] - change_cost[t]
        staying = score >= switched
        came_from[t] = np.where(staying, stay, best)
        score = np.where(staying, score, switched) + log_probs[t]

    path = np.zeros(frames, dtype=int)
    path[-1] = score.argmax()
    for t in range(frames - 1, 0, -1):
        path[t - 1] = came_from[t][path[t]]
    return path


def to_timeline(path: np.ndarray, beats: np.ndarray, duration: float) -> list[Chord]:
    """Collapse per-frame chords to segments, snapping boundaries to exact beats."""
    if len(path) == 0:
        return []
    changes = np.flatnonzero(np.diff(path)) + 1
    times = changes * FRAME_SECONDS
    if len(beats) and len(times):
        nearest = np.asarray(beats)[np.abs(np.subtract.outer(times, beats)).argmin(axis=1)]
        times = np.where(np.abs(nearest - times) <= FRAME_SECONDS, nearest, times)

    edges = [0.0, *(float(t) for t in times), float(duration)]
    labels = [LABELS[path[i]] for i in (0, *changes)]
    return [
        Chord(start=round(start, 3), end=round(end, 3), chord=label)
        for start, end, label in zip(edges, edges[1:], labels)
        if end > start
    ]


def _analyze(audio_path: str) -> dict:
    import librosa

    audio = es.MonoLoader(filename=audio_path, sampleRate=_ESSENTIA_RATE)()
    duration = len(audio) / _ESSENTIA_RATE

    bpm, beats, confidence, _, _ = es.RhythmExtractor2013(method="multifeature")(audio)
    steady = confidence >= _MIN_BEAT_CONFIDENCE
    if not steady:
        logger.info(f"[DSP] Beat tracking unreliable ({confidence:.1f}), ignoring beats")
        beats = np.array([])

    log_probs = chord_log_probs(
        librosa.resample(audio, orig_sr=_ESSENTIA_RATE, target_sr=SAMPLE_RATE)
    )
    timeline = to_timeline(decode(log_probs, beats), beats, duration)

    # The raw key estimate often confuses relative keys (C major / A minor);
    # the chords settle which one it is.
    root, scale, _ = es.KeyExtractor(profileType="bgate")(audio)
    key = refine_key(root, scale, timeline)
    for segment in timeline:
        if segment.chord != NO_CHORD:
            segment.chord = respell(segment.chord, key)

    return {"key": key, "chords": timeline, "bpm": round(float(bpm), 1) if steady else None}


async def analyze_audio(audio_path: str) -> dict:
    """Detect the key, tempo and chords of an audio file."""
    logger.info(f"[DSP] Starting analysis: {audio_path}")
    # In a thread: this is seconds of solid CPU work, and on the event loop it
    # would freeze every other request, progress streams and TV mode included.
    result = await asyncio.to_thread(_analyze, audio_path)
    logger.info(f"[DSP] Done. Key={result['key']} BPM={result['bpm']} Chords={len(result['chords'])}")
    return result
