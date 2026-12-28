"""Decides which playlist each loose song belongs in.

It learns from the playlists that already exist, using three clues:

  * the artist. A song goes where that artist's other songs are, and a
    playlist that holds a single artist takes nobody else.
  * the words: title, artist, channel and tags, compared by a small
    multilingual text model (multilingual-e5-small, MIT), and the language.
  * the sound: the styles heard in the recording (see song_genre).

An artist with a few loose songs and no home yet gets a playlist of their own.
Other songs that fit nowhere are grouped into new playlists by genre, and one
with no company is left alone. This module only decides; it never changes anything.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

from app.services.model_files import fetch

_REPO = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78"
_MODEL = (
    "multilingual-e5-small-q8.onnx",
    f"{_REPO}/onnx/model_quantized.onnx",
    "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
)
_TOKENIZER = (
    "multilingual-e5-small-tokenizer.json",
    f"{_REPO}/tokenizer.json",
    "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
)
_MAX_TOKENS = 160
_PAD = 1

# How much each clue counts. Similarities are in standard deviations across
# the library, so these compare like with like.
_NAME_WEIGHT = 0.3
_LANGUAGE_WEIGHT = 2.0
_SOUND_WEIGHT = 1.0
_HEARD_WEIGHT = 1.0  # for a playlist named after a style the song has
_NEIGHBOURS = 3
# How far below a playlist's own songs a newcomer may score and still fit
_SLACK = 1.0

_ARTIST_PLAYLIST = 3  # loose songs by one artist that earn their own playlist
_GENRE_PLAYLIST = 2


@dataclass
class Song:
    id: int
    url_hash: str
    title: str
    metadata: dict = field(default_factory=dict)
    styles: np.ndarray | None = None
    playlist: int | None = None


@dataclass
class Plan:
    """url_hash -> existing playlist id, and new playlists as (name, url_hashes)."""
    placed: dict[str, int] = field(default_factory=dict)
    created: list[tuple[str, list[str]]] = field(default_factory=list)


# --------------------------------------------------------------- the words

_session = None
_tokenizer = None
_lock = threading.Lock()


def embed(texts: list[str]) -> np.ndarray:
    """Unit vectors that point the same way for texts about similar things."""
    global _session, _tokenizer
    with _lock:
        if _session is None:
            import onnxruntime
            from tokenizers import Tokenizer

            _tokenizer = Tokenizer.from_file(str(fetch(*_TOKENIZER))).compile()
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 4
            _session = onnxruntime.InferenceSession(
                str(fetch(*_MODEL)), options, providers=["CPUExecutionProvider"])
    vectors = []
    for i in range(0, len(texts), 16):
        rows = [e.ids for e in _tokenizer.encode_batch([f"query: {t}" for t in texts[i:i + 16]])]
        rows = [r if len(r) <= _MAX_TOKENS else [*r[:_MAX_TOKENS - 1], r[-1]] for r in rows]
        width = max(map(len, rows))
        ids = np.array([r + [_PAD] * (width - len(r)) for r in rows], dtype=np.int64)
        mask = np.array([[1] * len(r) + [0] * (width - len(r)) for r in rows], dtype=np.int64)
        hidden = _session.run(None, {
            "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
        })[0]
        mean = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        vectors.append(mean / np.linalg.norm(mean, axis=1, keepdims=True))
    return np.concatenate(vectors)


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip().lower()


def _describe(song: Song) -> str:
    m = song.metadata
    parts = [", ".join(m.get("artists") or []), song.title, m.get("channel"),
             ", ".join((m.get("tags") or [])[:8])]
    return " ".join(p for p in parts if p)


def language_of(song: Song, style_names: list[str]) -> str:
    m = song.metadata
    text = " ".join(map(_norm, [song.title, m.get("channel"), *(m.get("tags") or []), m.get("description")]))
    # Lyric channels write Japanese in romaji, but nearly always name the song too
    if len(re.findall("[\u3040-\u30ff]", text)) >= 3:
        return "ja"
    if len(re.findall("[\uac00-\ud7af]", text)) >= 3:
        return "ko"
    if song.styles is not None and song.styles.any():
        loudest = [style_names[i] for i in np.argsort(song.styles)[::-1][:3] if song.styles[i] > 0.1]
        if any("---J-" in s for s in loudest):
            return "ja"
        if any("---K-" in s for s in loudest):
            return "ko"
    return "other"


# -------------------------------------------------------------- the artist

# Channels that put out many people's music
_UPLOADER = re.compile(
    r"first take|animation|アニプレックス|\b(records|recordings|lyrics?|music|tv|vevo|radio|sessions)\b")


def _split_channel(channel: str | None) -> set[str]:
    name = re.sub(r"\s+-\s+topic$", "", _norm(channel))
    parts = [re.sub(r"\bofficial\b|\bchannel\b|公式|チャンネル|vevo$", "", p).strip(" -")
             for p in name.split(" / ")]
    return {p for p in parts if len(p) > 1}


def _lead(title: str) -> str | None:
    """The artist as written in front of the song's name, by the usual conventions."""
    title = re.split(r"\b(?:feat|ft)\b", _norm(title))[0]
    match = (re.match(r"【([^】]+)】", title) or re.match(r"([^「『]+)[「『]", title)
             or re.match(r"(.+?)\s+[-–—]\s*\S", title))
    if not match:
        return None
    name = re.split(r"\s*[,&×]\s*", match[1])[0]
    name = re.sub(r"\s*(mv|music video)$", "", name).strip(' "')
    return name if len(name) > 1 else None


def _related(name: str, others: set[str]) -> bool:
    return any(name in o or o in name for o in others)


def artist_groups(songs: list[Song]) -> list[set[str]]:
    """Each song's artist, as every name that artist goes by in this library.

    Songs by the same artist get the same set. Names that turn up together
    (Yorushika, ヨルシカ) are taken to be the same artist.
    """
    credited = [{_norm(a) for a in s.metadata.get("artists") or [] if a} for s in songs]
    channels = [_split_channel(s.metadata.get("channel")) for s in songs]
    leads = [_lead(s.title) for s in songs]

    # A channel is only an artist if its songs aren't headed by other artists
    others = defaultdict(set)
    known = set().union(*credited, *channels) if songs else set()
    for channel, lead in zip(channels, leads):
        if lead and not _related(lead, channel):
            others[frozenset(channel)].add(lead)
    def is_artist(channel: set[str]) -> bool:
        strangers = others[frozenset(channel)]
        return (len(strangers) < 2 and not strangers & (known - channel)
                and not any(_UPLOADER.search(c) for c in channel))

    parent: dict[str, str] = {}

    def root(name: str) -> str:
        parent.setdefault(name, name)
        while parent[name] != name:
            name = parent[name]
        return name

    keys = []
    for song, credit, channel, lead in zip(songs, credited, channels, leads):
        own = is_artist(channel)
        # Several credited artists are a collaboration, not one name for another
        names = [next(iter(credit))] if len(credit) == 1 else sorted(credit)[:1]
        if song.metadata.get("artists") and len(credit) > 1:
            names = [_norm(song.metadata["artists"][0])]
        if own and (len(credit) <= 1):
            names += sorted(channel)
        if lead and not credit and (not own or _related(lead, channel) or lead in known or not channel):
            names.append(lead)
        names = names or [f"\0{song.url_hash}"]  # nobody we can name
        for other in names[1:]:
            parent[root(other)] = root(names[0])
        keys.append(names[0])

    names_of = defaultdict(set)
    for name in list(parent):
        names_of[root(name)].add(name)
    for key in keys:
        names_of[root(key)].add(key)
    return [names_of[root(key)] for key in keys]


# ----------------------------------------------------------------- scoring

def _standardise(matrix: np.ndarray) -> np.ndarray:
    pairs = matrix[~np.eye(len(matrix), dtype=bool)]
    pairs = pairs[~np.isnan(pairs)]
    if not len(pairs):
        return np.zeros_like(matrix)
    return np.nan_to_num((matrix - pairs.mean()) / max(float(pairs.std()), 1e-3))


def _sound_similarity(songs: list[Song]) -> np.ndarray:
    result = np.full((len(songs), len(songs)), np.nan)
    heard = [i for i, s in enumerate(songs) if s.styles is not None]
    if heard:
        # Square roots, so a few loud styles don't drown out the rest
        roots = np.sqrt(np.stack([songs[i].styles for i in heard]))
        roots /= np.maximum(np.linalg.norm(roots, axis=1, keepdims=True), 1e-9)
        result[np.ix_(heard, heard)] = roots @ roots.T
    return result


def _heard(songs: list[Song], playlist: str, style_names: list[str]) -> np.ndarray:
    """0 to 1: how clearly each song has the style a playlist is named after."""
    named = [i for i, s in enumerate(style_names) if _norm(playlist) in _norm(s).split("---")]
    return np.array([
        min(1.0, float(s.styles[named].sum()) / 0.3) if named and s.styles is not None else 0.0
        for s in songs
    ])


class Matcher:
    """Knows a library, and says how well its songs suit its playlists."""

    def __init__(self, songs: list[Song], playlists: dict[int, str], style_names: list[str]):
        self.songs = songs
        self.names = playlists
        self.members = defaultdict(list)
        for i, song in enumerate(songs):
            if song.playlist in playlists:
                self.members[song.playlist].append(i)
        self.artists = artist_groups(songs)
        self.languages = [language_of(s, style_names) for s in songs]

        vectors = embed([_describe(s) for s in songs])
        self.similarity = (
            _standardise(vectors @ vectors.T)
            + _SOUND_WEIGHT * _standardise(_sound_similarity(songs))
        )
        self.name_fit = {}
        if playlists:
            ids = list(playlists)
            fit = vectors @ embed([f"{playlists[p]} music" for p in ids]).T
            fit = (fit - fit.mean(axis=0)) / max(float(fit.std()), 1e-3)
            self.name_fit = {
                p: _NAME_WEIGHT * fit[:, k] + _HEARD_WEIGHT * _heard(songs, playlists[p], style_names)
                for k, p in enumerate(ids)
            }

    def named_after(self, playlist: int, artist: set[str]) -> bool:
        return _norm(self.names[playlist]) in artist

    def is_artist_playlist(self, playlist: int, without: int | None = None) -> bool:
        members = [i for i in self.members[playlist] if i != without]
        if not members:
            return False
        artist, songs = Counter(frozenset(self.artists[i]) for i in members).most_common(1)[0]
        share = songs / len(members)
        return (share >= 0.8 and self.named_after(playlist, set(artist))) or (share == 1 and songs >= 3)

    def home_of_artist(self, song: int) -> int | None:
        """Where this artist's other songs are, or the playlist named after them."""
        artist = self.artists[song]
        homes = Counter(
            p for p, members in self.members.items() for i in members
            if i != song and self.artists[i] is artist
        )
        if homes:
            return homes.most_common(1)[0][0]
        return next((p for p in self.names if self.named_after(p, artist)), None)

    def score(self, song: int, playlist: int, strangers: bool = False) -> float:
        """How well a song suits a playlist, judging by the others in it.

        With `strangers`, songs by the same artist don't count.
        """
        members = [i for i in self.members[playlist] if i != song
                   and not (strangers and self.artists[i] is self.artists[song])]
        if not members:
            return -np.inf
        closest = np.sort(self.similarity[song, members])[::-1][:_NEIGHBOURS]
        same = np.mean([self.languages[i] == self.languages[song] for i in members])
        return float(closest.mean() + self.name_fit[playlist][song]
                     + _LANGUAGE_WEIGHT * (2 * same - 1))

    def bar(self, playlist: int) -> float:
        """The score a newcomer needs: about what the playlist's own songs get.

        A newcomer has no songs by the same artist there to resemble, or it
        would have been placed already, so theirs don't count either.
        """
        own = [self.score(i, playlist, strangers=True) for i in self.members[playlist]]
        own = [s for s in own if np.isfinite(s)]
        return float(np.median(own)) - _SLACK if own else np.inf

    def best(self, songs: list[int], without: int | None = None) -> tuple[int | None, float]:
        """The mixed playlist that suits these songs most, and by how much it clears the bar."""
        options = {
            p: float(np.mean([self.score(i, p) for i in songs]))
            for p in self.names if self.members[p] and not self.is_artist_playlist(p, without)
        }
        if not options:
            return None, -np.inf
        playlist = max(options, key=options.get)
        return playlist, options[playlist] - self.bar(playlist)


# --------------------------------------------------------- naming new ones

_FAMILY_NAMES = {
    "Funk / Soul": "Soul & Funk", "Stage & Screen": "Soundtracks", "Hip Hop": "Hip-Hop",
    "Children's": "Kids", "Brass & Military": "Brass", "Non-Music": "Spoken",
}
_COUNTRY = re.compile(r"country|bluegrass|honky|hillbilly", re.I)


def genre_name(song: Song, language: str, style_names: list[str]) -> str | None:
    """The kind of playlist somebody would file this under."""
    if language == "ja":
        return "J-Pop"
    if language == "ko":
        return "K-Pop"
    if song.styles is None:
        return None
    totals = Counter()
    for style, strength in zip(style_names, song.styles):
        family, _, name = style.partition("---")
        if _COUNTRY.search(name):
            family = "Country"
        elif family.startswith("Folk"):
            family = "Folk"
        totals[_FAMILY_NAMES.get(family, family)] += float(strength)
    return totals.most_common(1)[0][0]


def _display_name(songs: list[Song]) -> str:
    """The artist's name as it is usually written, preferring one anyone can type."""
    spelled = Counter()
    for s in songs:
        for artist in (s.metadata.get("artists") or [])[:1]:
            spelled[artist.strip()] += 1
        channel = re.sub(r"\s+-\s+Topic$", "", s.metadata.get("channel") or "")
        for part in channel.split(" / "):
            part = re.sub(r"\s*(Official|Channel|公式|チャンネル)\b", "", part).strip()
            # Channels also name members and labels; the artist is in the title
            if part and _norm(part) in _norm(s.title):
                spelled[part] += 1
    if not spelled:
        channel = (songs[0].metadata.get("channel") or "").strip()
        return channel or (_lead(songs[0].title) or "New playlist").title()
    return max(spelled, key=lambda n: (n.isascii(), spelled[n], -len(n)))


# -------------------------------------------------------------- the plan

def make_plan(songs: list[Song], playlists: dict[int, str], style_names: list[str]) -> Plan:
    """Where to put every song that isn't in a playlist yet."""
    plan = Plan()
    loose = [i for i, s in enumerate(songs) if s.playlist not in playlists]
    if not loose:
        return plan
    matcher = Matcher(songs, playlists, style_names)

    by_artist = defaultdict(list)
    for i in loose:
        by_artist[frozenset(matcher.artists[i])].append(i)

    unplaced = []
    for group in by_artist.values():
        home = matcher.home_of_artist(group[0])
        if home is None and len(group) < _ARTIST_PLAYLIST:
            playlist, margin = matcher.best(group)
            home = playlist if margin >= 0 else None
        if home is None:
            unplaced.append(group)
        else:
            plan.placed.update({songs[i].url_hash: home for i in group})

    by_name = defaultdict(list)
    for group in unplaced:
        members = [songs[i] for i in group]
        if len(group) >= _ARTIST_PLAYLIST:
            by_name[_display_name(members)].extend(group)
            continue
        for i in group:
            name = genre_name(songs[i], matcher.languages[i], style_names)
            if name:
                by_name[name].append(i)

    # Never a second playlist with a name that's taken; those songs were
    # already judged not to belong in the first
    taken = {_norm(n).replace("-", "") for n in playlists.values()}
    for name, group in sorted(by_name.items(), key=lambda kv: -len(kv[1])):
        if len(group) >= _GENRE_PLAYLIST and _norm(name).replace("-", "") not in taken:
            plan.created.append((name, [songs[i].url_hash for i in sorted(group)]))
    return plan
