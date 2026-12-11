"""Check which links are recognised."""

import pytest

from youtube_telegram_selfhosted.links import Target, parse

VIDEO = "abcdEFGH-_0"
LIST = "PL0123456789abcdefghijABCDEFGHIJ-_"


@pytest.mark.parametrize(
    ("url", "video_id", "playlist_id"),
    [
        (f"https://www.youtube.com/watch?v={VIDEO}", VIDEO, None),
        (f"https://youtube.com/watch?v={VIDEO}&t=1s", VIDEO, None),
        (f"http://m.youtube.com/watch?app=desktop&v={VIDEO}", VIDEO, None),
        (f"HTTPS://MUSIC.YOUTUBE.COM/watch?v={VIDEO}&si=x", VIDEO, None),
        (f"https://youtu.be/{VIDEO}?si=x", VIDEO, None),
        (f"youtu.be/{VIDEO}", VIDEO, None),
        (f"https://www.youtube.com/shorts/{VIDEO}", VIDEO, None),
        (f"https://www.youtube.com/live/{VIDEO}/", VIDEO, None),
        (f"https://www.youtube-nocookie.com/embed/{VIDEO}", VIDEO, None),
        (f"https://www.youtube.com/playlist?list={LIST}", None, LIST),
        (f"https://music.youtube.com/playlist?list=OLAK5uy_{'x' * 33}", None, ...),
        (f"https://music.youtube.com/playlist?list=RDCLAK5uy_{'x' * 33}", None, ...),
        (f"https://www.youtube.com/watch?v={VIDEO}&list={LIST}", VIDEO, LIST),
        (f"https://youtu.be/{VIDEO}?list={LIST}", VIDEO, LIST),
        (f"https://www.youtube.com/embed/videoseries?list={LIST}", None, LIST),
        # Mixes and personal playlists are left out.
        (f"https://www.youtube.com/watch?v={VIDEO}&list=RD{VIDEO}", VIDEO, None),
        (f"https://www.youtube.com/watch?v={VIDEO}&list=WL", VIDEO, None),
    ],
)
def test_links(url, video_id, playlist_id):
    if playlist_id is ...:
        playlist_id = url.split("list=")[1]
    assert parse(url) == Target(video_id, playlist_id)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://",
        "https://www.youtube.com/",
        "https://www.youtube.com/@channel",
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={VIDEO}x",
        f"https://www.youtube.com/watch?v={VIDEO}%0A",
        "https://www.youtube.com/playlist?list=LL",
        "https://www.youtube.com/playlist?list=RDabcdefghijkl",
        f"https://www.youtube.com/playlist?list={LIST}%20--exec",
        f"https://www.youtube.com/embed/live_stream?channel={VIDEO}",
        f"ftp://www.youtube.com/watch?v={VIDEO}",
        f"https://youtube.com.example.org/watch?v={VIDEO}",
        f"https://example.org/watch?v={VIDEO}",
        f"https://www.youtube.com@example.org/watch?v={VIDEO}",
        f"https://me@www.youtube.com/watch?v={VIDEO}",
        f"https://www.youtube.com:8080/watch?v={VIDEO}",
        f"https://www.youtube.com:x/watch?v={VIDEO}",
        f"https://[www.youtube.com/watch?v={VIDEO}",
        f"file:///watch?v={VIDEO}",
    ],
)
def test_wrong_links(url):
    assert parse(url) is None
