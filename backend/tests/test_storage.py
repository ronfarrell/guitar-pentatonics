import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.models.analysis import AnalysisRequest, AnalysisResult, Chord
from app.services import analysis, separation, storage

URL = "https://youtu.be/example"


class TempDatabase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.object(storage, "DB_PATH", self.folder / "test.db")
        patch.start()
        self.addCleanup(patch.stop)

    def save(self, url=URL, version=1, title="Song", **extra):
        result = AnalysisResult(key="C major", chords=[Chord(start=0, end=1, chord="C")],
                                video_title=title, **extra)
        storage.save_analysis(url, result, version)


class FriendlyError(unittest.TestCase):
    def test_strips_tool_noise(self):
        cases = {
            "yt-dlp failed: WARNING: x\nERROR: [youtube] abc123: Video unavailable\n": "Video unavailable",
            "ERROR: [generic] x: Unable to download webpage: HTTPSConnection(host='a') (caused by B)":
                "Unable to download webpage",
            "Download timed out": "Download timed out",
            "": "Something went wrong",
        }
        for raw, expected in cases.items():
            self.assertEqual(analysis.friendly_error(ValueError(raw)), expected)


class Library(TempDatabase):
    def test_lists_more_than_a_hundred_songs(self):
        for i in range(120):
            self.save(f"{URL}{i}")
            storage.add_to_library(1, f"{URL}{i}")
        self.assertEqual(len(storage.list_library(1)), 120)

    def test_resaving_keeps_id_and_title(self):
        self.save()
        storage.add_to_library(1, URL)
        before = storage.list_library(1)[0]
        self.save(version=2, title=None)
        after = storage.list_library(1)[0]
        self.assertEqual((before[0], before[4]), (after[0], after[4]))
        self.assertEqual(after[5], 2)

    def test_refresh_updates_only_outdated_songs(self):
        audio = self.folder / "audio.wav"
        audio.touch()
        self.save("old", version=1, audio_path=str(audio))
        self.save("new", version=analysis.ANALYSIS_VERSION, audio_path=str(audio))
        for url in ("old", "new"):
            storage.add_to_library(1, url)
        detected = {"key": "A minor", "chords": [Chord(start=0, end=1, chord="Am")], "bpm": 90.0}
        with mock.patch.object(analysis, "analyze_audio", mock.AsyncMock(return_value=detected)) as run:
            asyncio.run(analysis.refresh_library(1, "job"))
        run.assert_awaited_once()
        self.assertEqual(storage.get_cached_analysis("old").key, "A minor")
        self.assertEqual(storage.get_cached_analysis("new").key, "C major")
        self.assertEqual(storage.outdated_songs(1, analysis.ANALYSIS_VERSION), [])

    def test_failed_reanalysis_keeps_the_song(self):
        self.save()
        failing = mock.AsyncMock(side_effect=ValueError("noise\nERROR: Video unavailable"))
        with mock.patch.object(analysis, "download_youtube_audio", failing):
            with self.assertRaises(ValueError):
                asyncio.run(analysis.process_youtube_video(AnalysisRequest(youtube_url=URL), force=True))
        self.assertEqual(storage.get_cached_analysis(URL).key, "C major")


class Stems(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.audio = Path(folder.name) / "audio.wav"
        self.audio.touch()
        self.stems = Path(folder.name) / "stems"
        self.stems.mkdir()
        for name in separation.STEM_NAMES:
            (self.stems / f"{name}.mp3").touch()

    def refresh(self, worker):
        with mock.patch.object(separation, "_separate", worker):
            return asyncio.run(separation.separate_stems(str(self.audio), refresh=True))

    def test_refresh_replaces_old_stems(self):
        self.assertTrue(separation.stems_outdated(str(self.audio)))

        async def worker(mode, audio, out_dir, *_):
            for name in separation.STEM_NAMES:
                (out_dir / f"{name}.flac").touch()

        result = self.refresh(worker)
        self.assertTrue(all(path.endswith(".flac") for path in result.values()))
        self.assertFalse(separation.stems_outdated(str(self.audio)))
        self.assertEqual(list(self.stems.glob("*.mp3")), [])

    def test_failed_refresh_keeps_old_stems(self):
        with self.assertRaises(ValueError):
            self.refresh(mock.AsyncMock(side_effect=ValueError("out of memory")))
        self.assertEqual(len(separation.existing_stems(str(self.audio))), 6)
        self.assertEqual({p.name for p in self.audio.parent.iterdir()}, {"audio.wav", "stems"})


if __name__ == "__main__":
    unittest.main()
