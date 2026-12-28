import json
import sqlite3
import unittest
from unittest import mock

import numpy as np

from app.services import organizer, playlist_tidy, playlists, storage
from app.services.organizer import Plan, Song
from tests.test_storage import TempDatabase

STYLES = ["Rock---Blues Rock", "Folk, World, & Country---Country", "Pop---J-pop"]


def fake_embed(texts):
    """Words in common stand in for meaning."""
    vectors = np.zeros((len(texts), 512))
    for row, text in zip(vectors, texts):
        for word in organizer._norm(text).split():
            row[sum(map(ord, word)) % 512] += 1
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


def song(i, title, channel, playlist=None, style=None, **metadata):
    styles = None if style is None else np.eye(3, dtype=np.float32)[style]
    return Song(i, f"h{i}", title, {"channel": channel, **metadata}, styles, playlist)


class Planning(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(organizer, "embed", fake_embed)
        patch.start()
        self.addCleanup(patch.stop)

    def test_song_joins_its_artist(self):
        songs = [song(1, "Aimer - A", "Aimer", 1), song(2, "Khalid - B", "Khalid", 1),
                 song(3, "Khalid - C ft. Someone", "Khalid"), song(4, "Khalid - D (Lyrics)", "Sad Lyrics")]
        self.assertEqual(organizer.make_plan(songs, {1: "Mix"}, STYLES).placed, {"h3": 1, "h4": 1})

    def test_artist_playlist_takes_nobody_else(self):
        songs = [song(i, f"Ado - {i}", "Ado", 1, 2) for i in range(4)]
        songs.append(song(9, "Someone - Ado cover", "Someone", None, 2))
        self.assertEqual(organizer.make_plan(songs, {1: "Ado"}, STYLES).placed, {})

    def test_names_in_two_scripts_are_one_artist(self):
        groups = organizer.artist_groups([
            song(1, "Escape", "ヨルシカ / n-buna Official", artists=["Yorushika"]),
            song(2, "ヨルシカ - へび", "ヨルシカ / n-buna Official"),
            song(3, "Yorushika - Dance (Lyrics)", "Jett Pil"),
            song(4, "Night Routine feat. suis from ヨルシカ / キタニタツヤ", "キタニタツヤ"),
        ])
        self.assertIs(groups[0], groups[1])
        self.assertIs(groups[0], groups[2])
        self.assertIsNot(groups[0], groups[3])

    def test_shared_channel_is_not_an_artist(self):
        groups = organizer.artist_groups([
            song(1, "Aimer - A / THE FIRST TAKE", "THE FIRST TAKE"),
            song(2, "milet - B / THE FIRST TAKE", "THE FIRST TAKE"),
            song(3, "One Band - C", "Mixes"), song(4, "Other Band - D", "Mixes"),
        ])
        self.assertEqual(len({id(g) for g in groups}), 4)

    def test_makes_playlists_from_nothing(self):
        songs = [song(i, f"Ado - {i}", "Ado", None, 2) for i in range(4)]
        songs += [song(5, "A - x", "A", None, 0), song(6, "B - y", "B", None, 0), song(7, "C - z", "C", None, 1)]
        plan = organizer.make_plan(songs, {}, STYLES)
        self.assertEqual(dict(plan.created), {"Ado": ["h0", "h1", "h2", "h3"], "Rock": ["h5", "h6"]})
        self.assertEqual(plan.placed, {})

    def test_artist_with_a_few_songs_gets_a_playlist(self):
        songs = [song(i, f"Zach - {i}", "Zach", 1, 1) for i in range(2)]
        songs += [song(9, "Sam - x", "Sam", 1, 1), song(8, "Tyler - y", "Tyler", None, 1)]
        songs += [song(i, f"Dylan - {i}", "Dylan", None, 1) for i in range(3, 6)]
        plan = organizer.make_plan(songs, {1: "Country"}, STYLES)
        self.assertEqual(plan.created, [("Dylan", ["h3", "h4", "h5"])])
        self.assertEqual(plan.placed, {"h8": 1})

    def test_copes_with_songs_it_knows_nothing_about(self):
        for songs in ([], [Song(1, "a", "")], [Song(1, "a", ""), Song(2, "b", "", playlist=1)]):
            organizer.make_plan(songs, {1: "Mix"} if len(songs) > 1 else {}, [])


class Tidying(TempDatabase):
    def setUp(self):
        super().setUp()
        self.hashes = {}
        for name in "abcde":
            self.save(name, title=name)
            storage.add_to_library(1, name)
            self.hashes[name] = storage.get_url_hash(name)
        self.ids = {row[4]: row[0] for row in storage.list_library(1)}
        self.mine = playlists.create_playlist(1, "Mine")["id"]
        playlists.add_song(1, self.mine, self.ids["a"])

    def plan(self, placed="", **created):
        return Plan({self.hashes[n]: self.mine for n in placed},
                    [(name, [self.hashes[n] for n in names]) for name, names in created.items()])

    def everything(self):
        with sqlite3.connect(storage.DB_PATH) as db:
            return [db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
                    for t in ("analyses", "user_songs", "playlists", "playlist_songs")]

    def contents(self):
        titles = {i: t for t, i in self.ids.items()}
        return {p["name"]: "".join(titles[i] for i in p["song_ids"]) for p in playlists.list_playlists(1)}

    def test_files_songs_and_undo_restores_everything(self):
        before = self.everything()
        run = playlist_tidy.apply_plan(1, self.plan("b", Rock="cd"))
        self.assertEqual(self.contents(), {"Mine": "ab", "Rock": "cd"})
        self.assertEqual(self.everything()[:2], before[:2])  # no song touched
        summary = playlist_tidy.last_run(1)
        self.assertEqual([(p["name"], p["created"], len(p["songs"])) for p in summary["playlists"]],
                         [("Mine", False, 1), ("Rock", True, 2)])
        self.assertTrue(playlist_tidy.undo_run(1, run))
        self.assertEqual(self.everything(), before)
        self.assertIsNone(playlist_tidy.last_run(1))

    def test_songs_already_filed_stay(self):
        plan = self.plan(Rock="abc")
        other = playlists.create_playlist(1, "Other")["id"]
        playlists.add_song(1, other, self.ids["b"])  # filed while it was thinking
        playlist_tidy.apply_plan(1, plan)
        self.assertEqual(self.contents(), {"Mine": "a", "Other": "b", "Rock": "c"})

    def test_playlist_deleted_meanwhile(self):
        plan = self.plan("b")
        playlists.delete_playlist(1, self.mine)
        self.assertIsNone(playlist_tidy.apply_plan(1, plan))

    def test_undo_keeps_what_the_user_did_since(self):
        run = playlist_tidy.apply_plan(1, self.plan("b", Rock="cd", Jazz="e"))
        made = {p["name"]: p["id"] for p in playlists.list_playlists(1)}
        playlists.add_song(1, made["Rock"], self.ids["b"])
        playlists.rename_playlist(1, made["Jazz"], "Late night")
        playlist_tidy.undo_run(1, run)
        self.assertEqual(self.contents(), {"Mine": "a", "Rock": "b", "Late night": ""})

    def test_undo_goes_back_run_by_run(self):
        first = playlist_tidy.apply_plan(1, self.plan("b"))
        second = playlist_tidy.apply_plan(1, self.plan("c"))
        self.assertFalse(playlist_tidy.undo_run(1, first))
        self.assertTrue(playlist_tidy.undo_run(1, second))
        self.assertFalse(playlist_tidy.undo_run(1, second))
        self.assertTrue(playlist_tidy.undo_run(1, first))
        self.assertEqual(self.contents(), {"Mine": "a"})

    def test_other_users_are_out_of_reach(self):
        run = playlist_tidy.apply_plan(1, self.plan("b"))
        self.assertIsNone(playlist_tidy.last_run(2))
        self.assertFalse(playlist_tidy.undo_run(2, run))
        self.assertIsNone(playlist_tidy.apply_plan(2, self.plan("c", Rock="d")))
        self.assertEqual(playlists.list_playlists(2), [])

    def test_failure_changes_nothing(self):
        before = self.everything()
        with mock.patch.object(json, "dumps", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            playlist_tidy.apply_plan(1, self.plan("b", Rock="cd"))
        self.assertEqual(self.everything(), before)
