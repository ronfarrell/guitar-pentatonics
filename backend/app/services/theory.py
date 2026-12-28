"""Music-theory post-processing for the DSP pipeline.

Refines the global key estimate using the detected chord timeline. Essentia's
KeyExtractor works on raw chroma and frequently confuses relative keys
(e.g. C major vs A minor, which share every scale note). The chord timeline
disambiguates: the true tonic tends to appear as a chord, open/close the song,
and (for minor keys) be paired with a dominant.
"""

import logging
import re

logger = logging.getLogger(__name__)

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

_FLAT_ALIASES = {
    "Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#",
    "Cb": "B", "Fb": "E",
}

_CHORD_RE = re.compile(r"^([A-G][#b]?)(.*)$")

# Keys conventionally written with flats, as pitch classes.
_FLAT_MAJOR_KEYS = {1, 3, 5, 8, 10}  # Db Eb F Ab Bb
_FLAT_MINOR_KEYS = {0, 2, 3, 5, 7, 10}  # Cm Dm Ebm Fm Gm Bbm
_FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# Diatonic (root interval, is_minor) triads per key quality. parse_chord only
# reports major and minor, so diminished degrees are omitted. The minor
# set includes the harmonic-minor major V, which is ubiquitous in practice.
_MAJOR_DIATONIC = {(0, False), (2, True), (4, True), (5, False), (7, False), (9, True)}
_MINOR_DIATONIC = {(0, True), (3, False), (5, True), (7, True), (7, False), (8, False), (10, False)}


# Shorter chords than this can't count as a song's opening or closing chord.
_MIN_ANCHOR_SECONDS = 1.0


def note_index(name: str) -> int | None:
    name = _FLAT_ALIASES.get(name, name)
    return NOTE_NAMES.index(name) if name in NOTE_NAMES else None


def parse_chord(label: str) -> tuple[int, bool] | None:
    """
    Parse a chord label like 'C#m7' into (root index, is_minor).

    None for chords that are neither major nor minor (diminished, augmented,
    suspended) and for "no chord": they say little about the key.
    """
    m = _CHORD_RE.match(label or "")
    if not m:
        return None
    root = note_index(m.group(1))
    if root is None:
        return None
    quality = m.group(2)
    if quality.startswith(("dim", "aug", "sus")) or quality == "m7b5":
        return None
    return root, quality.startswith("m") and not quality.startswith("maj")


def _uses_flats(root: int, is_minor: bool) -> bool:
    return root in (_FLAT_MINOR_KEYS if is_minor else _FLAT_MAJOR_KEYS)


def key_name(root: int, is_minor: bool) -> str:
    names = _FLAT_NAMES if _uses_flats(root, is_minor) else NOTE_NAMES
    return f"{names[root]} {'minor' if is_minor else 'major'}"


def respell(chord: str, key: str) -> str:
    """Spell a chord the way it's written in `key`: Bb, not A#, in F major."""
    tonic, _, scale = key.partition(" ")
    m = _CHORD_RE.match(chord)
    root = note_index(m.group(1)) if m else None
    tonic_index = note_index(tonic)
    if root is None or tonic_index is None:
        return chord
    names = _FLAT_NAMES if _uses_flats(tonic_index, scale == "minor") else NOTE_NAMES
    return names[root] + m.group(2)


def refine_key(key: str, scale: str, timeline) -> str:
    """
    Pick the most plausible key given the chord timeline, using Essentia's
    estimate as a prior. Returns a "<root> <major|minor>" string.

    Each of the 24 candidate keys is scored on:
      - how much of the song's (duration-weighted) chords are diatonic to it
      - how prominent its tonic chord is
      - whether the song starts/ends on its tonic
      - (minor keys) whether a dominant V chord appears
      - agreement with Essentia's raw estimate
    """
    prior_root = note_index(key)
    prior_minor = scale.strip().lower() == "minor"
    fallback = key_name(prior_root, prior_minor) if prior_root is not None else f"{key} {scale}"

    weights: dict[tuple[int, bool], float] = {}
    parsed_seq: list[tuple[int, bool]] = []
    total = 0.0

    for seg in timeline or []:
        parsed = parse_chord(seg.chord)
        if parsed is None:
            continue
        duration = max(seg.end - seg.start, 0.0)
        weights[parsed] = weights.get(parsed, 0.0) + duration
        total += duration
        # A stray chord lasting a beat isn't what the song "starts on".
        if duration < _MIN_ANCHOR_SECONDS:
            continue
        if not parsed_seq or parsed_seq[-1] != parsed:
            parsed_seq.append(parsed)

    if total <= 0:
        return fallback

    best_score = float("-inf")
    best = (prior_root if prior_root is not None else 0, prior_minor)

    for tonic in range(12):
        for is_minor in (False, True):
            diatonic = _MINOR_DIATONIC if is_minor else _MAJOR_DIATONIC

            diatonic_weight = sum(
                w for (root, minor), w in weights.items()
                if ((root - tonic) % 12, minor) in diatonic
            )
            tonic_weight = weights.get((tonic, is_minor), 0.0)

            score = diatonic_weight / total
            score += 1.5 * (tonic_weight / total)
            if parsed_seq and parsed_seq[0] == (tonic, is_minor):
                score += 0.05
            if parsed_seq and parsed_seq[-1] == (tonic, is_minor):
                score += 0.05
            if is_minor and (((tonic + 7) % 12, False) in weights or ((tonic + 7) % 12, True) in weights):
                score += 0.05
            if prior_root is not None and (tonic, is_minor) == (prior_root, prior_minor):
                score += 0.2

            if score > best_score:
                best_score = score
                best = (tonic, is_minor)

    refined = key_name(*best)
    if refined != fallback:
        logger.info(f"[THEORY] Refined key: {fallback} -> {refined} (score={best_score:.2f})")
    return refined
