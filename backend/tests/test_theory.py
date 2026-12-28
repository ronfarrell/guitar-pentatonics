"""Run with: python -m unittest discover tests"""
import unittest

from app.models.analysis import Chord
from app.services.theory import parse_chord, refine_key, respell


def song(*chords: str, seconds: float = 2.0) -> list[Chord]:
    return [Chord(start=i * seconds, end=(i + 1) * seconds, chord=c) for i, c in enumerate(chords)]


class ParseChord(unittest.TestCase):
    def test_qualities(self):
        cases = {
            "C": (0, False), "Bb": (10, False), "C#m": (1, True), "Am7": (9, True),
            "Fmaj7": (5, False), "G7": (7, False), "E6": (4, False), "DmMaj7": (2, True),
            "Bdim": None, "Bm7b5": None, "Caug": None, "Dsus4": None, "N.C.": None, "": None,
        }
        for label, expected in cases.items():
            self.assertEqual(parse_chord(label), expected, label)


class Keys(unittest.TestCase):
    def test_chords_fix_relative_key(self):
        chords = song("C#m", "C#m", "A", "E") * 6
        self.assertEqual(refine_key("E", "major", chords), "C# minor")

    def test_keeps_plausible_estimate(self):
        self.assertEqual(refine_key("G", "major", song("G", "D", "C", "G")), "G major")

    def test_sevenths_count_as_their_triad(self):
        self.assertEqual(refine_key("C", "major", song("Cmaj7", "Fmaj7", "G7", "Cmaj7")), "C major")

    def test_flat_spelling(self):
        self.assertEqual(refine_key("D#", "major", []), "Eb major")
        self.assertEqual(respell("A#sus4", "F major"), "Bbsus4")
        self.assertEqual(respell("Bbm7", "F# major"), "A#m7")


if __name__ == "__main__":
    unittest.main()
