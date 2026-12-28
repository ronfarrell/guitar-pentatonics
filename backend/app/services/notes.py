"""Beta: guitar tab from a recording.

Basic Pitch, a small neural network from Spotify (Apache-2.0,
https://github.com/spotify/basic-pitch), turns the guitar stem into notes,
chords included. On top of that, this module works out:

  * techniques: how a note was reached (hammer-on, pull-off, slide), string
    bends and vibrato. Only clear cases are marked; the rest stay plain notes.
  * positions: the recording says nothing about which string was used, so
    these are the shapes that keep the hand moving least.
  * bar lines, from the beat, the snare and the chord changes. Assumes 4/4.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import urllib.request
from dataclasses import dataclass, field
from itertools import product
from pathlib import Path

import librosa
import numpy as np
import scipy.signal

from app.services.separation import MODELS_DIR, stems_dir_for

logger = logging.getLogger(__name__)

NOTES_VERSION = 2
_CACHE_FILE = "notes.json"

# Open strings as MIDI notes, high E first like the fretboard in the UI
TUNING = (64, 59, 55, 50, 45, 40)
FRET_COUNT = 22

SAMPLE_RATE = 44100

MODEL_URL = (
    "https://raw.githubusercontent.com/spotify/basic-pitch/v0.4.0/"
    "basic_pitch/saved_models/icassp_2022/nmp.onnx"
)
MODEL_SHA256 = "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec"

_CHORD_SPREAD = 0.05  # notes this close together are one strum


@dataclass(eq=False)
class Note:
    start: float
    end: float
    midi: int
    strength: float = 1.0
    string: int = 0
    fret: int = 0
    # How it was reached from `origin` without picking: hammer, pull or slide
    link: str | None = None
    origin: Note | None = None
    # [time, semitones above the fretted note], for a bent string
    bend: list[tuple[float, float]] = field(default_factory=list)
    vibrato: bool = False


# ---------------------------------------------------------------- the model

_MODEL_RATE = 22050
_MODEL_HOP = 256
_WINDOW = 43844
_WINDOW_FRAMES = 172
_OVERLAP_FRAMES = 30  # windows share this many frames; the outer ones are cut
_WINDOW_HOP = _WINDOW - _OVERLAP_FRAMES * _MODEL_HOP
_LOWEST = 21  # MIDI note of the model's first pitch

_ONSET = 0.55
_SUSTAIN = 0.3
_MIN_FRAMES = 6
_GAP_FRAMES = 11  # a note may dip under _SUSTAIN for this long

_session = None
_session_lock = threading.Lock()


def _model():
    global _session
    with _session_lock:
        if _session is None:
            import onnxruntime  # here so the app still starts without it

            path = MODELS_DIR / "basic_pitch_0.4.0.onnx"
            if not path.exists():
                logger.info("[NOTES] Downloading the note model")
                with urllib.request.urlopen(MODEL_URL, timeout=60) as response:
                    data = response.read()
                if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
                    raise ValueError("The downloaded note model is corrupt")
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                partial = path.with_suffix(f".{os.getpid()}.tmp")
                partial.write_bytes(data)
                partial.replace(path)
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = min(4, os.cpu_count() or 1)
            _session = onnxruntime.InferenceSession(
                str(path), options, providers=["CPUExecutionProvider"])
    return _session


def _activations(audio: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Frame times, and per frame and pitch: is it sounding, did it just start."""
    lead = _OVERLAP_FRAMES * _MODEL_HOP // 2
    padded = np.concatenate([np.zeros(lead, np.float32), audio.astype(np.float32)])
    count = int(np.ceil(len(padded) / _WINDOW_HOP))
    padded = np.pad(padded, (0, count * _WINDOW_HOP + _WINDOW - len(padded)))
    windows = np.stack([padded[i * _WINDOW_HOP:i * _WINDOW_HOP + _WINDOW] for i in range(count)])

    names = ["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"]
    runs = [
        _model().run(names, {"serving_default_input_2:0": windows[i:i + 16, :, None]})
        for i in range(0, count, 16)
    ]
    edge = _OVERLAP_FRAMES // 2
    sounding, onsets = (
        np.concatenate([run[k] for run in runs])[:, edge:-edge].reshape(-1, 88) for k in range(2)
    )
    inside = np.arange(edge, _WINDOW_FRAMES - edge)
    times = ((np.arange(count)[:, None] * _WINDOW_HOP - lead + inside * _MODEL_HOP) / _MODEL_RATE).ravel()
    keep = times < len(audio) / _MODEL_RATE
    return times[keep], sounding[keep], onsets[keep]


def detect_notes(audio: np.ndarray) -> list[Note]:
    """Notes in mono 44.1 kHz audio, strummed ones sharing a start time."""
    # Many records aren't tuned to exactly A440: shift them onto the grid
    tuning = float(librosa.estimate_tuning(y=audio, sr=SAMPLE_RATE, n_fft=4096))
    if abs(tuning) < 0.15:
        tuning = 0.0
    rate = round(_MODEL_RATE * 2 ** (tuning / 12))
    times, sounding, onsets = _activations(
        librosa.resample(audio, orig_sr=SAMPLE_RATE, target_sr=rate))
    times = times * _MODEL_RATE / rate

    # A sudden rise in a pitch counts as a start too, as in Basic Pitch itself
    padded = np.pad(sounding, ((2, 0), (0, 0)))
    rise = np.minimum(sounding - padded[1:-1], sounding - padded[:-2]).clip(0)
    rise[:2] = 0
    onsets = np.maximum(onsets, rise * onsets.max(initial=0) / max(1e-9, rise.max(initial=0)))

    sounding = sounding.copy()
    notes = []
    # Two frames can tie for the peak, most often on the loudest note
    ahead = np.pad(onsets, ((1, 1), (0, 0)))
    peaks = np.column_stack(np.nonzero((onsets > ahead[:-2]) & (onsets >= ahead[2:])))
    # Latest first, so a note ends where the next of its pitch begins
    for frame, pitch in peaks[np.argsort(-peaks[:, 0], kind="stable")]:
        midi = int(pitch) + _LOWEST
        strength = float(onsets[frame, pitch])
        if strength < _ONSET or not TUNING[-1] - 5 <= midi <= TUNING[0] + FRET_COUNT:
            continue
        end, quiet = frame + 1, 0
        while end < len(times) - 1 and quiet < _GAP_FRAMES:
            quiet = quiet + 1 if sounding[end, pitch] < _SUSTAIN else 0
            end += 1
        end -= quiet
        if end - frame <= _MIN_FRAMES:
            continue
        # Its neighbours lit up because of it
        sounding[frame:end, max(0, pitch - 1):pitch + 2] = 0
        notes.append(Note(float(times[frame]), float(times[end]), midi, strength))

    notes.sort(key=lambda n: (n.start, -n.midi))
    group_start = -1.0
    seen: set[int] = set()
    out = []
    for note in notes:
        if note.start - group_start > _CHORD_SPREAD:
            group_start, seen = note.start, set()
        if note.midi not in seen:
            seen.add(note.midi)
            note.start = group_start
            out.append(note)
    return out


def group(notes: list[Note]) -> list[list[Note]]:
    """Notes struck together, in order."""
    groups: list[list[Note]] = []
    for note in notes:
        if groups and groups[-1][0].start == note.start:
            groups[-1].append(note)
        else:
            groups.append([note])
    return groups


# --------------------------------------------------------------- techniques

_HOP = 256
_FRAME = 2048
_FFT = 8192

_PICK_DB = 2.0       # a pick stroke brightens the sound by more than this
_GLIDE = 0.03        # seconds spent between two pitches to count as gliding
_LONGEST_GLIDE = 0.35
_LONGEST_LEGATO = 1.2  # a string held longer has little left to hammer or pull
_VIBRATO_MIN = 0.35  # seconds
_VIBRATO_DEPTH = 0.12  # semitones either way


class _Listener:
    """Close-up looks at a recording around one moment."""

    def __init__(self, audio: np.ndarray):
        self._audio = np.pad(audio, _FRAME)
        spectrum = np.abs(librosa.stft(audio, n_fft=512, hop_length=_HOP)) ** 2
        hz = librosa.fft_frequencies(sr=SAMPLE_RATE, n_fft=512)
        self._treble = 10 * np.log10(spectrum[(hz > 2500) & (hz < 9000)].sum(axis=0) + 1e-7)

    def attack(self, time: float) -> float:
        """How much the treble jumps here, in dB. Picking a string does that."""
        frame = int(time * SAMPLE_RATE / _HOP)
        before = self._treble[max(0, frame - 18):max(1, frame - 5)]
        around = self._treble[max(0, frame - 5):frame + 10]
        return float(around.max(initial=-70) - np.median(before))

    def pitch(self, start: float, end: float, low: float, high: float) -> tuple[np.ndarray, np.ndarray]:
        """Times, and the strongest pitch between two limits at each."""
        centres = np.arange(max(0, int(start * SAMPLE_RATE)), int(end * SAMPLE_RATE), _HOP)
        centres = centres[centres < len(self._audio) - 2 * _FRAME]
        if not len(centres):
            return np.array([]), np.array([])
        offset = _FRAME - _FRAME // 2
        frames = np.stack([self._audio[c + offset:c + offset + _FRAME] for c in centres])
        spectrum = np.sqrt(np.abs(np.fft.rfft(frames * np.hanning(_FRAME), _FFT)))
        grid = np.arange(low, high + 0.025, 0.05)
        hz = librosa.midi_to_hz(grid)
        # The upper harmonics separate close pitches that the lowest one can't
        salience = sum(
            0.85 ** h * spectrum[:, np.round(hz * h * _FFT / SAMPLE_RATE).astype(int)]
            for h in range(1, 7)
        )
        return centres / SAMPLE_RATE, grid[salience.argmax(axis=1)]

    def glide(self, time: float, a: int, b: int) -> tuple[float, float] | None:
        """When the pitch left `a` and reached `b`, if it slid between them."""
        low, high = min(a, b), max(a, b)
        times, pitch = self.pitch(time - 0.16, time + 0.24, low - 0.5, high + 0.5)
        at_a, at_b = np.abs(pitch - a) <= 0.25, np.abs(pitch - b) <= 0.25
        arrive = next((i for i in range(len(pitch) - 2) if at_b[i:i + 3].all() and at_a[:i].any()), None)
        if arrive is None:
            return None
        leave = next((i for i in range(arrive - 1, 1, -1) if at_a[i - 2:i + 1].all()), None)
        if leave is None:
            return None
        between = pitch[leave + 1:arrive]
        inside = ((between > low + 0.25) & (between < high - 0.25)).sum() * _HOP / SAMPLE_RATE
        if inside < _GLIDE or times[arrive] - times[leave] > _LONGEST_GLIDE:
            return None
        return float(times[leave]), float(times[arrive])

    def vibrato(self, note: Note) -> bool:
        # The attack is unsteady, and a dying note is mostly other sounds
        start, end = note.start + 0.08, min(note.end, note.start + 2.0)
        if end - start < _VIBRATO_MIN - 0.08:
            return False
        _, pitch = self.pitch(start, end, note.midi - 0.8, note.midi + 0.8)
        if len(pitch) < 32:
            return False
        pitch = scipy.signal.detrend(scipy.signal.medfilt(pitch, 5))
        size = max(1024, len(pitch))
        power = np.abs(np.fft.rfft(pitch * np.hanning(len(pitch)), size)) ** 2
        hz = np.fft.rfftfreq(size, _HOP / SAMPLE_RATE)
        wobble = (hz > 3.8) & (hz < 8.5)
        depth = np.sqrt(2) * pitch.std()
        return bool(
            _VIBRATO_DEPTH < depth < 0.6
            and power[wobble].sum() > 0.65 * power[hz > 1].sum()
        )


def _reached_from(notes: list[Note], groups: list[list[Note]], index: int) -> dict[Note, Note] | None:
    """Pair each note of a group with one that stopped as it started, or None
    unless that accounts for the whole group, moving in one direction."""
    current = groups[index]
    start = current[0].start
    before = [
        n for g in groups[max(0, index - 6):index] for n in g
        if 0.06 < start - n.start < _LONGEST_LEGATO and abs(n.end - start) <= 0.1
    ]
    pairs: dict[Note, Note] = {}
    for note in current:
        near = [n for n in before if n not in pairs.values() and 1 <= abs(n.midi - note.midi) <= 4]
        if not near:
            return None
        pairs[note] = min(near, key=lambda n: (abs(n.midi - note.midi), -n.start))
    up = {note.midi > origin.midi for note, origin in pairs.items()}
    return pairs if len(up) == 1 else None


def find_techniques(notes: list[Note], audio: np.ndarray) -> list[Note]:
    """Mark links, bends and vibrato. A bend absorbs the notes it passes to."""
    listener = _Listener(audio)
    groups = group(notes)
    absorbed: dict[Note, Note] = {}  # end point of a bend -> the bent note

    for index, current in enumerate(groups):
        start = current[0].start
        pairs = _reached_from(notes, groups, index)
        if not pairs or listener.attack(start) > _PICK_DB:
            continue
        glides = {n: listener.glide(start, o.midi, n.midi) for n, o in pairs.items()}
        if len(current) == 1:
            (note, origin), = pairs.items()
            glide = glides[note]
            step = note.midi - origin.midi
            bent = absorbed.get(origin)
            if glide and bent and note.midi == bent.midi:
                bent.bend += [(glide[0], bent.bend[-1][1]), (glide[1], 0.0)]
                bent.end = note.end
                absorbed[note] = bent
                continue
            whole = note.midi - bent.midi if bent else 0
            if glide and bent and bent.bend[-1][1] < whole <= 3 and start - bent.bend[-1][0] < 0.2:
                # Still on its way up: the model heard a stop in between
                bent.bend[-1] = (glide[1], float(whole))
                bent.end = note.end
                absorbed[note] = bent
                continue
            # A short glide up by one or two frets on a string thin enough to
            # push is taken as a bend: it could also have been a quick slide.
            if glide and not bent and origin.link != "slide" and 1 <= step <= 2 and origin.midi >= 57:
                origin.bend = [(origin.start, 0.0), (glide[0], 0.0), (glide[1], float(step))]
                origin.end = note.end
                absorbed[note] = origin
                continue
        if all(glides.values()):
            how = "slide"
        elif not any(glides.values()):
            how = "hammer" if current[0].midi > pairs[current[0]].midi else "pull"
        else:
            continue
        for note, origin in pairs.items():
            note.link, note.origin = how, absorbed.get(origin, origin)

    kept = [n for n in notes if n not in absorbed]
    for note in kept:
        if not note.bend:
            note.vibrato = listener.vibrato(note)
    return kept


# ---------------------------------------------------------------- positions

def _on_neck(midi: int) -> int:
    # Dropped or down-tuned songs dip below the low E: show the octave above
    while midi < TUNING[-1]:
        midi += 12
    while midi > TUNING[0] + FRET_COUNT:
        midi -= 12
    return midi


@dataclass
class _Shape:
    places: tuple[tuple[int, int], ...]  # (string, fret) per note
    hand: int  # fret under the first finger
    string: float  # average, for measuring jumps across the strings
    cost: float


def _shapes(chord: list[Note]) -> list[_Shape]:
    """Playable ways to hold these notes, cheapest first."""
    options = [
        [(s, _on_neck(n.midi) - o) for s, o in enumerate(TUNING) if 0 <= _on_neck(n.midi) - o <= FRET_COUNT]
        for n in chord
    ]
    shapes = []
    for places in product(*options):
        strings = [s for s, _ in places]
        if len(set(strings)) < len(strings):
            continue
        frets = [f for _, f in places if f]
        low, high = min(frets, default=1), max(frets, default=1)
        if high - low > 4:
            continue
        opens = len(places) - len(frets)
        skipped = max(strings) - min(strings) + 1 - len(strings)
        # Open strings suit the bottom of the neck; one finger per fret
        hands = range(max(1, high - 3), low + 1) if frets else range(1, 6)
        for hand in hands if high - low <= 3 else [low]:
            cost = 0.03 * hand + 0.15 * (high - low) + 0.2 * skipped + opens * (0.3 + 0.15 * hand)
            shapes.append(_Shape(places, hand, float(np.mean(strings)), cost))
    shapes.sort(key=lambda s: s.cost)
    return shapes[:40]


def place_on_neck(notes: list[Note]) -> list[Note]:
    """Give every note a string and fret, choosing shapes along the whole song
    for the least hand movement. Returns the notes that can be played."""
    groups, options = [], []
    for chord in group(notes):
        chord = sorted(chord, key=lambda n: -n.strength)[:len(TUNING)]
        while not (shapes := _shapes(chord)):
            chord.pop()  # no hand could hold it all: drop the least certain
        groups.append(chord)
        options.append(shapes)
    if not groups:
        return []

    where = {note: (g, i) for g, chord in enumerate(groups) for i, note in enumerate(chord)}
    cost = np.array([s.cost for s in options[0]])
    back = []
    for g in range(1, len(groups)):
        before, after = options[g - 1], options[g]
        shift = np.abs(np.subtract.outer([s.hand for s in after], [s.hand for s in before]))
        across = np.abs(np.subtract.outer([s.string for s in after], [s.string for s in before]))
        # A pause is the time to move; mid-run it's hard work
        gap = groups[g][0].start - groups[g - 1][0].start
        ease = 1 / (1 + 2 * max(0.0, gap - 0.15))
        total = cost[None, :] + ease * (0.6 * (shift > 0) + 0.5 * shift) + 0.25 * across
        for i, note in enumerate(groups[g]):
            # Hammer-ons, pull-offs and slides stay on their string
            if note.origin and where.get(note.origin, (None,))[0] == g - 1:
                j = where[note.origin][1]
                total = total + 4.0 * np.not_equal.outer(
                    [s.places[i][0] for s in after], [s.places[j][0] for s in before])
        back.append(total.argmin(axis=1))
        cost = total.min(axis=1) + np.array([s.cost for s in after])

    pick = int(cost.argmin())
    for g in range(len(groups) - 1, -1, -1):
        for note, (string, fret) in zip(groups[g], options[g][pick].places):
            note.string, note.fret = string, fret
        if g:
            pick = int(back[g - 1][pick])

    placed = sorted((n for chord in groups for n in chord), key=lambda n: (n.start, n.string))
    ringing: dict[int, Note] = {}
    for note in placed:
        # A string plays one note at a time
        if (last := ringing.get(note.string)) and last.end > note.start:
            last.end = note.start
            last.bend = [p for p in last.bend if p[0] < note.start]
        if note.origin and (last is not note.origin or note.fret == note.origin.fret):
            note.link = note.origin = None
        ringing[note.string] = note
    return placed


def transcribe(audio: np.ndarray) -> list[dict]:
    """Mono 44.1 kHz audio to tab notes; see GuitarNote in the frontend."""
    audio = np.ascontiguousarray(audio, dtype=np.float32)
    if len(audio) < SAMPLE_RATE // 2 or np.abs(audio).max() < 1e-3:
        return []
    out = []
    for n in place_on_neck(find_techniques(detect_notes(audio), audio)):
        entry = {"start": round(n.start, 3), "end": round(n.end, 3), "midi": n.midi,
                 "string": n.string, "fret": n.fret}
        if n.link and n.origin:
            entry["link"] = n.link
            entry["from"] = {"start": round(n.origin.start, 3), "midi": n.origin.midi, "fret": n.origin.fret}
        if n.bend and max(s for _, s in n.bend) > 0:
            entry["bend"] = [[round(t, 3), s] for t, s in n.bend]
        if n.vibrato:
            entry["vibrato"] = True
        out.append(entry)
    return out


# --------------------------------------------------------------------- bars

_MIN_BEAT_CONFIDENCE = 1.0  # RhythmExtractor's authors call less unreliable


def lay_bars(beats: np.ndarray, snare: np.ndarray, kick: np.ndarray, changes: np.ndarray,
             ) -> tuple[list[float], list[float]]:
    """
    Pick the beats that start a bar. Returns (bar starts, beats).

    Slow songs often come back at double tempo. The snare gives it away: it
    falls on every second beat of a bar, so if only every fourth one is loud,
    each detected beat is really half a beat.

    Args:
        beats: detected beat times.
        snare, kick, changes: how strongly each beat carries a snare hit, a
            kick drum and a chord change.
    """
    def fold(strength: np.ndarray, size: int) -> np.ndarray:
        whole = strength[:len(strength) // size * size].reshape(-1, size)
        return whole.mean(axis=0) / max(1e-9, whole.mean())

    if len(beats) < 16:
        return [], []
    tempo = 60 / np.median(np.diff(beats))
    hits = fold(snare, 4)
    loudest = int(hits.argmax())
    halved = tempo > 110 and hits[loudest] > 1.5 * hits[(loudest + 2) % 4]
    size = 8 if halved else 4
    score = fold(changes, size) + 0.5 * fold(kick, size) - 0.5 * fold(snare, size)
    if halved:
        # The snare is on 2 and 4, which leaves two places for the 1
        allowed = [(loudest + 2) % 8, (loudest + 6) % 8]
        first = max(allowed, key=lambda p: score[p])
    else:
        first = int(score.argmax())
    step = 2 if halved else 1
    return beats[first::size].tolist(), beats[first % step::step].tolist()


def find_bars(audio_path: str, stems: dict[str, str], chord_starts: list[float]) -> tuple[list[float], list[float]]:
    """Bar and beat times of a song, or nothing if it has no steady beat."""
    import essentia.standard as es

    song = es.MonoLoader(filename=audio_path, sampleRate=SAMPLE_RATE)()
    _, beats, confidence, _, _ = es.RhythmExtractor2013(method="multifeature")(song)
    if confidence < _MIN_BEAT_CONFIDENCE or len(beats) < 16:
        return [], []

    drums, rate = librosa.load(stems["drums"], sr=22050, mono=True)
    spectrum = np.abs(librosa.stft(drums, n_fft=1024, hop_length=256))
    hz = librosa.fft_frequencies(sr=rate, n_fft=1024)

    def on_beats(low: float, high: float) -> np.ndarray:
        level = np.log1p(20 * spectrum[(hz > low) & (hz < high)])
        rise = np.diff(level, axis=1, prepend=0).clip(0).sum(axis=0)
        frames = (beats * rate / 256).astype(int)
        return np.array([rise[max(0, f - 4):f + 6].max(initial=0) for f in frames])

    changes = np.zeros(len(beats))
    for start in chord_starts:
        nearest = int(np.abs(beats - start).argmin())
        if abs(beats[nearest] - start) < 0.15:
            changes[nearest] += 1
    bars, quarter = lay_bars(beats, on_beats(1500, 8000), on_beats(30, 120), changes)
    return [round(t, 3) for t in bars], [round(t, 3) for t in quarter]


# -------------------------------------------------------------------- cache

def _source(stems: dict[str, str]) -> Path:
    """The lead part when the song has been split that far, else all guitar."""
    return Path(stems.get("guitar_lead") or stems["guitar"])


def cached_tab(audio_path: str, stems: dict[str, str]) -> dict | None:
    """The stored tab, if it came from the stem that would be used now."""
    try:
        data = json.loads((stems_dir_for(audio_path) / _CACHE_FILE).read_text())
        if data["version"] == NOTES_VERSION and data["source"] == _source(stems).name:
            return {key: data[key] for key in ("notes", "bars", "beats")}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def make_tab(audio_path: str, stems: dict[str, str], chord_starts: list[float]) -> None:
    """Transcribe the guitar stem and store the result next to it, where
    replacing the stems also discards it."""
    source = _source(stems)
    audio, _ = librosa.load(source, sr=SAMPLE_RATE, mono=True)
    notes = transcribe(audio)
    bars, beats = find_bars(audio_path, stems, chord_starts)
    target = stems_dir_for(audio_path) / _CACHE_FILE
    partial = target.with_suffix(".tmp")
    partial.write_text(json.dumps({
        "version": NOTES_VERSION, "source": source.name,
        "notes": notes, "bars": bars, "beats": beats,
    }))
    partial.replace(target)
    logger.info(f"[NOTES] {len(notes)} notes, {len(bars)} bars from {source.name}")
