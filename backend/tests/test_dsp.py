import unittest

import numpy as np

from app.services.chord_model import FRAME_SECONDS, LABELS, NO_CHORD
from app.services.dsp import decode, to_timeline


def evidence(*runs: tuple[str, int], strength: float = 4.0) -> np.ndarray:
    """Log-probabilities favouring each chord for the given number of frames."""
    rows = []
    for chord, frames in runs:
        row = np.full(len(LABELS), -strength)
        row[LABELS.index(chord)] = 0.0
        rows += [row] * frames
    return np.array(rows)


NO_BEATS = np.array([])


class Decode(unittest.TestCase):
    def names(self, path):
        return [LABELS[path[0]]] + [LABELS[b] for a, b in zip(path, path[1:]) if a != b]

    def test_follows_clear_changes(self):
        path = decode(evidence(("C", 20), ("G", 20)), NO_BEATS)
        self.assertEqual(self.names(path), ["C", "G"])

    def test_ignores_flicker(self):
        path = decode(evidence(("C", 20), ("G", 1), ("C", 20)), NO_BEATS)
        self.assertEqual(self.names(path), ["C"])

    def test_change_moves_to_nearby_beat(self):
        log_probs = evidence(("C", 20), ("G", 20), strength=1.0)
        path = decode(log_probs, np.array([22 * FRAME_SECONDS]))
        self.assertEqual(int(np.flatnonzero(np.diff(path))[0]) + 1, 22)


class Timeline(unittest.TestCase):
    def test_covers_song_without_gaps(self):
        path = decode(evidence(("C", 20), (NO_CHORD, 20), ("G", 20)), NO_BEATS)
        timeline = to_timeline(path, NO_BEATS, 60 * FRAME_SECONDS)
        self.assertEqual([c.chord for c in timeline], ["C", NO_CHORD, "G"])
        self.assertEqual(timeline[0].start, 0)
        self.assertAlmostEqual(timeline[-1].end, 60 * FRAME_SECONDS, places=2)
        for a, b in zip(timeline, timeline[1:]):
            self.assertEqual(a.end, b.start)

    def test_boundary_lands_on_exact_beat(self):
        beat = 20 * FRAME_SECONDS + 0.03
        path = decode(evidence(("C", 20), ("G", 20)), np.array([beat]))
        self.assertAlmostEqual(to_timeline(path, np.array([beat]), 4.0)[1].start, beat, places=2)


if __name__ == "__main__":
    unittest.main()
