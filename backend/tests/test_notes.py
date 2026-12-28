import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.services import notes as tab
from app.services.notes import (
    FRET_COUNT, NOTES_VERSION, SAMPLE_RATE, TUNING, Note, cached_tab, lay_bars, place_on_neck,
    transcribe,
)


def string(pitch: np.ndarray) -> np.ndarray:
    """One pick stroke on a string whose MIDI pitch per sample is given."""
    t = np.arange(len(pitch)) / SAMPLE_RATE
    hz = 440 * 2 ** ((pitch - 69) / 12)
    phase = 2 * np.pi * np.cumsum(hz) / SAMPLE_RATE
    tone = sum(np.sin(h * phase) * np.exp(-t * (1 + h / 3)) / h for h in range(1, 13))
    burst = int(0.012 * SAMPLE_RATE)
    tone[:burst] += np.random.default_rng(0).normal(0, 0.25, burst) * np.linspace(1, 0, burst)
    tone[-300:] *= np.linspace(1, 0, 300)
    return 0.3 * tone


def held(midi: float, seconds: float) -> np.ndarray:
    return np.full(int(seconds * SAMPLE_RATE), float(midi))


def play(*parts: np.ndarray) -> list[dict]:
    silence = np.zeros(SAMPLE_RATE // 2)
    return transcribe(np.concatenate([silence, *parts, silence]))


# The model comes from the network the first time; no point failing offline
def model_missing() -> bool:
    try:
        tab._model()
    except (OSError, ImportError):
        return True
    return False


@unittest.skipIf(model_missing(), "the note model isn't available")
class Transcribe(unittest.TestCase):
    def test_a_lick_with_a_repeated_note(self):
        lick = [57, 60, 62, 62, 64, 67, 69, 67]
        notes = play(*(string(held(m, 0.4)) for m in lick))
        self.assertEqual([n["midi"] for n in notes], lick)
        for i, note in enumerate(notes):
            self.assertAlmostEqual(note["start"], 0.5 + i * 0.4, delta=0.06)
            self.assertEqual(TUNING[note["string"]] + note["fret"], note["midi"])
            self.assertNotIn("link", note)

    def test_a_chord(self):
        chord = [49, 56, 61, 64]
        notes = play(sum(string(held(m, 1)) for m in chord))
        self.assertEqual(sorted(n["midi"] for n in notes), chord)
        self.assertEqual(len({n["start"] for n in notes}), 1)
        self.assertEqual(len({n["string"] for n in notes}), 4)

    def test_a_recording_tuned_between_the_keys(self):
        lick = [57, 60, 62, 64, 67]
        self.assertEqual([n["midi"] for n in play(*(string(held(m + 0.4, 0.4)) for m in lick))], lick)

    def test_hammer_on_and_pull_off(self):
        for a, b, name in ((64, 66, "hammer"), (66, 64, "pull")):
            first, second = play(string(np.concatenate([held(a, 0.3), held(b, 0.5)])))
            self.assertEqual((second["link"], second["from"]["midi"]), (name, a))
            self.assertEqual(first["string"], second["string"])

    def test_slide(self):
        steps = np.repeat([65.0, 66.0, 67.0], int(0.03 * SAMPLE_RATE))
        first, second = play(string(np.concatenate([held(64, 0.3), steps, held(68, 0.5)])))
        self.assertEqual(second["link"], "slide")
        self.assertEqual(first["string"], second["string"])

    def test_bend_and_release_is_one_note(self):
        ramp = np.linspace(67, 69, int(0.15 * SAMPLE_RATE))
        up = np.concatenate([held(67, 0.3), ramp, held(69, 0.5)])
        note, = play(string(up))
        self.assertEqual([s for _, s in note["bend"]], [0, 0, 2])
        note, = play(string(np.concatenate([up, ramp[::-1], held(67, 0.5)])))
        self.assertEqual([s for _, s in note["bend"]], [0, 0, 2, 2, 0])
        self.assertEqual(note["midi"], 67)

    def test_vibrato(self):
        t = np.arange(int(1.2 * SAMPLE_RATE)) / SAMPLE_RATE
        wobble = 0.3 * np.sin(2 * np.pi * 5.5 * t) * np.clip(5 * t - 1, 0, 1)
        note, = play(string(67 + wobble))
        self.assertTrue(note.get("vibrato"))
        note, = play(string(held(67, 1.2)))
        self.assertNotIn("vibrato", note)

    def test_silence(self):
        self.assertEqual(transcribe(np.zeros(SAMPLE_RATE * 2)), [])
        self.assertEqual(transcribe(np.zeros(10)), [])


class PlaceOnNeck(unittest.TestCase):
    def place(self, *chords):
        return place_on_neck([
            Note(i * 0.2, i * 0.2 + 0.2, m) for i, chord in enumerate(chords) for m in chord
        ])

    def test_a_high_run_stays_in_one_position(self):
        frets = [n.fret for n in self.place(*([m] for m in (69, 72, 74, 76, 79, 81, 79, 76)))]
        self.assertLessEqual(max(frets) - min(frets), 4)

    def test_every_note_is_playable(self):
        for midi in range(28, 100):
            note, = self.place([midi])
            self.assertIn(note.fret, range(FRET_COUNT + 1))
            self.assertEqual((TUNING[note.string] + note.fret - midi) % 12, 0)

    def test_chords_fit_one_hand(self):
        for chord in ([40, 47, 52, 56, 59, 64], [49, 56, 61, 64], [45, 52, 57, 61, 64], [66, 70, 73]):
            notes = self.place(chord)
            self.assertEqual(sorted(n.midi for n in notes), chord)
            self.assertEqual(len({n.string for n in notes}), len(chord))
            frets = [n.fret for n in notes if n.fret]
            self.assertLessEqual(max(frets) - min(frets), 4)

    def test_the_impossible_loses_a_note(self):
        self.assertEqual(len(self.place([40, 41, 42])), 1)


class Bars(unittest.TestCase):
    def test_bars_start_on_the_chord_changes(self):
        beats = np.arange(64) * 0.5
        beat = np.arange(64) % 4
        bars, quarter = lay_bars(beats, 1.0 * (beat % 2 == 1), 1.0 * (beat % 2 == 0), 1.0 * (beat == 2))
        self.assertEqual(bars[:3], [1, 3, 5])
        self.assertEqual(len(quarter), 64)

    def test_a_slow_song_heard_at_double_speed(self):
        beats = np.arange(64) * 0.45
        half = np.arange(64) % 8
        bars, quarter = lay_bars(beats, 1.0 * (half % 4 == 2), 1.0 * (half % 4 == 0), 1.0 * (half == 0))
        self.assertAlmostEqual(bars[1] - bars[0], 3.6)
        self.assertAlmostEqual(quarter[1] - quarter[0], 0.9)

    def test_no_beat(self):
        self.assertEqual(lay_bars(np.array([]), *[np.array([])] * 3), ([], []))


class Cache(unittest.TestCase):
    def test_a_different_source_stem_means_starting_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            stems = Path(tmp) / "stems"
            stems.mkdir()
            audio = str(Path(tmp) / "audio.wav")
            guitar = {"guitar": str(stems / "guitar.flac")}
            self.assertIsNone(cached_tab(audio, guitar))
            stored = {"notes": [], "bars": [1.0], "beats": [1.0]}
            (stems / "notes.json").write_text(
                json.dumps({"version": NOTES_VERSION, "source": "guitar.flac", **stored})
            )
            self.assertEqual(cached_tab(audio, guitar), stored)
            self.assertIsNone(cached_tab(audio, {**guitar, "guitar_lead": str(stems / "guitar_lead.flac")}))


if __name__ == "__main__":
    unittest.main()
