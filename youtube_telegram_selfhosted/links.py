"""Recognise YouTube links.

A link is never downloaded as it is: only the IDs of the video and of the playlist are
taken from it, to build a new one.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
SHORT_HOST = "youtu.be"

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# Only the public ones: personal playlists (WL, LL) need an account and mixes (RD...)
# never end. The ID has to fit in a button, whose data cannot be longer than 64 bytes.
PLAYLIST_ID = re.compile(r"(?:PL|UU|FL|EC|PU|OLAK5uy_|RDCLAK5uy_)[A-Za-z0-9_-]{10,36}")
NOT_VIDEOS = {"videoseries", "live_stream"}  # In /embed/, as long as a video ID.


@dataclass(frozen=True)
class Target:
    """What a link points to: a video, the playlist it was opened from, or both."""

    video_id: str | None
    playlist_id: str | None


def parse(url: str) -> Target | None:
    """Find what a link points to, or return None if it cannot be downloaded."""
    if "://" not in url:
        url = f"https://{url}"  # Telegram makes a link out of "youtu.be/..." as well.

    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
        query = parse_qs(parts.query)
    except ValueError:
        return None

    if (
        parts.scheme not in ("http", "https")
        or (host != SHORT_HOST and host not in YOUTUBE_HOSTS)
        or port not in (None, 80, 443)
        or "@" in parts.netloc
    ):
        return None

    video_id = _find_video_id(host, parts.path, query)
    playlist_id = query.get("list", [""])[0]

    if not VIDEO_ID.fullmatch(video_id) or video_id in NOT_VIDEOS:
        video_id = None
    if not PLAYLIST_ID.fullmatch(playlist_id):
        playlist_id = None

    return Target(video_id, playlist_id) if video_id or playlist_id else None


def _find_video_id(host: str, path: str, query: dict[str, list[str]]) -> str:
    """Get the ID of the video, which may be empty or invalid."""
    path = path.strip("/")

    if host == SHORT_HOST:
        return path

    match path.split("/"):
        case ["watch"]:
            return query.get("v", [""])[0]
        case ["shorts" | "live" | "embed", video_id]:
            return video_id

    return ""
