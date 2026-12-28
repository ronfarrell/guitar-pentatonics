import re
from urllib.parse import unquote

_HOST = re.compile(
    r"^(?:https?://)?(?:[\w-]+\.)*(youtu\.be|youtube(?:-nocookie)?\.com)(?=[/?&#]|$)",
    re.IGNORECASE,
)
_ID = r"([\w-]{11})(?![\w-])"
_IN_QUERY = re.compile(r"[?&]v=" + _ID)
_IN_PATH = re.compile(r"^/(?:(?:shorts|live|embed|v|e)/)" + _ID)
_IN_SHORT_LINK = re.compile(r"^/" + _ID)


def clean_youtube_url(url: str) -> str:
    """
    Reduce any link to a YouTube video to https://www.youtube.com/watch?v=ID.

    Songs are keyed by their exact URL, so playlist, radio, timestamp and
    share parameters would otherwise make copies of the same song. Links to
    other sites come back unchanged; a YouTube link with no video in it
    raises ValueError. Keep in step with frontend/src/services/youtubeUrl.ts.
    """
    raw = url.strip()
    # Pasting onto the end of an old link leaves two run together: the last
    # one is the one that was meant. Also unwraps consent-page redirects.
    link = re.split(r"(?=https?://)", unquote(raw), flags=re.IGNORECASE)[-1].strip()
    host = _HOST.match(link)
    if not host:
        return raw

    rest = link[host.end():]
    match = _IN_QUERY.search(rest) or _IN_PATH.match(rest)
    if not match and host.group(1).lower() == "youtu.be":
        match = _IN_SHORT_LINK.match(rest)
    if not match:
        raise ValueError(
            "That YouTube link doesn't point to a video. Open the song and copy its link."
        )
    return f"https://www.youtube.com/watch?v={match.group(1)}"
