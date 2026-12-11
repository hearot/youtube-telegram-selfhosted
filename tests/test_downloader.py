"""Download with a fake yt-dlp, both directly and through a socket."""

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

from youtube_telegram_selfhosted import downloader as downloader_module
from youtube_telegram_selfhosted import media
from youtube_telegram_selfhosted.downloader import (
    LocalDownloader,
    RemoteDownloader,
    serve,
    serve_socket,
)
from youtube_telegram_selfhosted.media import DownloadError, Request, make_media

pytestmark = pytest.mark.skipif(os.name != "posix", reason="a script has to be run")

VIDEO = "abcdEFGH-_0"
LIST = "PL0123456789abcdefghij"
AUDIO_REQUEST = Request("audio", VIDEO)
VIDEO_REQUEST = Request("video", VIDEO, 720)
LIST_REQUEST = Request("list", LIST, 151)
SIZE = 47 * 1024**2

WRITE_FILE = """
Path("out/media.mp3").write_bytes(b"x" * 200_000)
print('{"title": "Song", "artist": "Band", "duration": 61.5}')
"""


@pytest.fixture
def yt_dlp(tmp_path, monkeypatch):
    """Set what yt-dlp does, and get what it was asked for."""
    script = tmp_path / "yt-dlp"
    log = tmp_path / "log"

    def set_up(code):
        script.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys, time\n"
            "from pathlib import Path\n"
            "call = [sys.argv[1:], sys.stdin.read(), dict(os.environ), os.getcwd()]\n"
            f"Path({str(log)!r}).write_text(json.dumps(call))\n"
            f"{code}\n"
        )
        script.chmod(0o755)

    monkeypatch.setattr(media, "_get_path", lambda: f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("BOT_TOKEN", "1:SECRET")
    set_up.read = lambda: json.loads(log.read_text())
    set_up.log = log
    return set_up


@contextlib.asynccontextmanager
async def use(kind, tmp_path):
    """Get a downloader."""
    if kind == "local":
        yield LocalDownloader()
        return

    path = str(tmp_path / "socket")
    server = asyncio.create_task(serve_socket(path))
    downloader = RemoteDownloader(path)
    while await downloader.check():
        await asyncio.sleep(0.01)

    try:
        yield downloader
    finally:
        server.cancel()
        await asyncio.gather(server, return_exceptions=True)


@pytest.fixture(params=["local", "remote"])
def download(request, tmp_path):
    """Download through either of the downloaders."""

    def download(request_):
        async def start():
            async with use(request.param, tmp_path) as downloader:
                if request_.mode == "list":
                    return await downloader.list_videos(request_)
                folder = Path(tempfile.mkdtemp(dir=tmp_path))
                path, result = await downloader.download(request_, folder)
                assert path.parent == folder or path.parent == folder / "out"
                return path.read_bytes(), result

        return asyncio.run(start())

    return download


def test_file(download, yt_dlp):
    yt_dlp(WRITE_FILE)
    content, result = download(AUDIO_REQUEST)
    assert content == b"x" * 200_000
    assert (result.extension, result.size) == (".mp3", 200_000)
    assert (result.title, result.performer) == ("Song", "Band")
    assert (result.duration, result.width) == (61, None)

    argv, stdin, env, folder = yt_dlp.read()
    assert stdin == f"https://www.youtube.com/watch?v={VIDEO}\n"
    assert VIDEO not in " ".join(argv)
    assert "--ignore-config" in argv
    assert "SECRET" not in str(env)
    assert env["HOME"] == folder
    assert not os.path.exists(folder) or "test_file" in folder


def test_options(download, yt_dlp):
    yt_dlp(WRITE_FILE)
    download(Request("video", VIDEO, 480))
    argv = yt_dlp.read()[0]
    assert any(arg.endswith("res:480") for arg in argv)
    assert f"--max-filesize={SIZE}" in argv
    # A fifth of the file is for the sound.
    assert any(f"[filesize<{SIZE - SIZE // 5}]+" in arg for arg in argv)


def test_large_files(download, yt_dlp, monkeypatch):
    size = 300 * 1024**2
    yt_dlp('Path("out/media.mp4").write_bytes(b"x" * 60_000_000)')
    request = Request("video", VIDEO, 720, size)
    assert request.timeout == media.TIMEOUT + 2 * (300 - 47)
    content, result = download(request)
    assert result.size == len(content) == 60_000_000
    argv = yt_dlp.read()[0]
    assert f"--max-filesize={size}" in argv
    # The sound of a long video does not need a fifth of a large file.
    assert any(
        f"[filesize<{size - size // 5}]+ba[ext=m4a][filesize<{size // 5}]" in arg
        for arg in argv
    )

    # The same file is refused if the limit is the one of the official server.
    with pytest.raises(DownloadError):
        download(Request("video", VIDEO, 720))


def test_leftovers(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    (tmp_path / "youtube-telegram-x" / "out").mkdir(parents=True)
    (tmp_path / "youtube-telegram-x" / "out" / "media.mp4").write_bytes(b"x")
    (tmp_path / "other").mkdir()
    (tmp_path / "youtube-telegram-file").write_bytes(b"x")
    downloader_module.remove_leftovers()
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "other",
        "youtube-telegram-file",
    ]


def test_playlist(download, yt_dlp):
    yt_dlp(f"print('{VIDEO}\\nnot a valid ID\\n{VIDEO}')")
    assert download(LIST_REQUEST) == [VIDEO, VIDEO]
    argv, stdin, *_ = yt_dlp.read()
    assert stdin == f"https://www.youtube.com/playlist?list={LIST}\n"
    assert "--playlist-items=1:151" in argv


@pytest.mark.parametrize(
    "code",
    [
        "",
        "sys.exit(1)",
        'Path("out/media.part").write_bytes(b"x")',
        'Path("out/media.mp3").write_bytes(b"")',
        'Path("out/media.mp3").write_bytes(b"x" * (1024**2 + 1))',
        'Path("out/media.mp3").symlink_to("/etc/passwd")',
        'Path("out/media.mp3").mkdir()',
        'print(f"ERROR: {sys.argv}", file=sys.stderr); sys.exit(1)',
    ],
)
def test_failure(download, yt_dlp, monkeypatch, code):
    yt_dlp(code)
    with pytest.raises(DownloadError):
        download(Request("audio", VIDEO, 0, 1024**2))


@pytest.mark.parametrize("info", ["", "[]", "not JSON", "null", '{"title": 1}'])
def test_wrong_info(download, yt_dlp, info):
    yt_dlp(f'Path("out/media.mp3").write_bytes(b"x")\nprint({info!r})')
    content, result = download(AUDIO_REQUEST)
    assert content == b"x"
    assert result.title is None


def test_reason(yt_dlp, tmp_path):
    yt_dlp(
        'print("WARNING: x\\nERROR: [youtube] '
        f'{VIDEO}: Sign \\x1b[0min", file=sys.stderr); sys.exit(1)'
    )
    with pytest.raises(DownloadError) as error:
        asyncio.run(LocalDownloader().download(AUDIO_REQUEST, tmp_path))
    assert str(error.value) == "yt-dlp failed: ERROR: [youtube] <id>: Sign  [0min"


def test_missing_program(monkeypatch, tmp_path):
    monkeypatch.setattr(media, "_get_path", lambda: str(tmp_path))
    with pytest.raises(DownloadError, match="yt-dlp is not installed"):
        asyncio.run(LocalDownloader().download(AUDIO_REQUEST, tmp_path))
    assert "yt-dlp, ffmpeg, deno" in asyncio.run(LocalDownloader().check())


def is_running(pid):
    try:
        with open(f"/proc/{pid}/stat") as file:
            return file.read().split()[2] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.skipif(not os.path.exists("/proc/self/stat"), reason="it needs /proc")
@pytest.mark.parametrize("kind", ["local", "remote"])
@pytest.mark.parametrize("how", ["stopped", "too slow"])
def test_stopping(yt_dlp, tmp_path, monkeypatch, kind, how):
    pids = tmp_path / "pids"
    yt_dlp(
        "import subprocess\n"
        "child = subprocess.Popen(['sleep', '60'])\n"
        f"Path({str(pids)!r}).write_text(f'{{os.getpid()}} {{child.pid}}')\n"
        "time.sleep(60)"
    )
    if how == "too slow":
        monkeypatch.setattr(media, "TIMEOUT", 1)

    async def start():
        async with use(kind, tmp_path) as downloader:
            task = asyncio.create_task(downloader.download(AUDIO_REQUEST, tmp_path))
            while not pids.exists() or len(pids.read_text().split()) < 2:
                await asyncio.sleep(0.01)
            running = [int(pid) for pid in pids.read_text().split()]
            assert all(map(is_running, running))

            if how == "stopped":
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            deadline = time.monotonic() + 5
            while any(map(is_running, running)) and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert not any(map(is_running, running))
            error = None if task.cancelled() else task.exception()
            assert (
                (error is None)
                if how == "stopped"
                else (isinstance(error, DownloadError))
            )

    asyncio.run(start())


@pytest.mark.parametrize(
    "line",
    [
        b"",
        b"\n",
        b"\xff\xfe\n",
        b"audio\n",
        f"audio ../../../etc 0 {SIZE}\n".encode(),
        f"audio {VIDEO}\n".encode(),
        f"audio {VIDEO} 0\n".encode(),
        f"audio {VIDEO} 0 1\n".encode(),
        f"audio {VIDEO} 0 x\n".encode(),
        f"audio {VIDEO} 0 {2001 * 1024**2}\n".encode(),
        f"audio {VIDEO} x {SIZE}\n".encode(),
        f"file {VIDEO} 0 {SIZE}\n".encode(),
        f"video {VIDEO} 99999 {SIZE}\n".encode(),
        f"list {LIST} 99999 {SIZE}\n".encode(),
        f"audio {VIDEO} 0 {SIZE} --exec=x\n".encode(),
        b"x" * 100_000,
    ],
)
def test_wrong_requests(yt_dlp, tmp_path, line):
    yt_dlp(WRITE_FILE)

    async def start():
        path = str(tmp_path / "socket")
        async with await asyncio.start_unix_server(serve, path):
            reader, writer = await asyncio.open_unix_connection(path)
            with contextlib.suppress(ConnectionError):
                writer.write(line)
                writer.write_eof()
                assert await reader.read() == b""
            writer.close()

    asyncio.run(start())
    assert not yt_dlp.log.exists()


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"x\n",
        b"[]\n",
        b"{}\n",
        b'{"extension": ".mp3"}\n',
        b'{"extension": "/../x.mp3", "size": 1}\nx',
        b'{"extension": ".sh", "size": 1}\nx',
        b'{"extension": ".mp3", "size": 2}\nx',
        b'{"extension": ".mp3", "size": 99999999}\nx',
        b'{"extension": ".mp3", "size": true}\nx',
        b"x" * 100_000,
    ],
)
def test_hostile_downloader(tmp_path, answer):
    async def start():
        async def handle(reader, writer):
            await reader.readline()
            writer.write(answer)
            writer.close()

        path = str(tmp_path / "socket")
        async with await asyncio.start_unix_server(handle, path):
            downloader = RemoteDownloader(path)
            with pytest.raises(DownloadError):
                await downloader.download(AUDIO_REQUEST, tmp_path)
            if answer not in (b"{}\n",) and not answer.startswith(b'{"'):
                with pytest.raises(DownloadError):
                    await downloader.list_videos(LIST_REQUEST)
            else:
                assert await downloader.list_videos(LIST_REQUEST) == []

    asyncio.run(start())


def test_unreachable_downloader(tmp_path):
    downloader = RemoteDownloader(str(tmp_path / "socket"))
    assert "cannot be reached" in asyncio.run(downloader.check())
    with pytest.raises(DownloadError, match="cannot be reached"):
        asyncio.run(downloader.download(AUDIO_REQUEST, tmp_path))


def test_check(yt_dlp, tmp_path, caplog):
    caplog.set_level("INFO", logger="youtube-telegram-selfhosted")

    async def start():
        async with use("remote", tmp_path) as downloader:
            assert await downloader.check() is None
            assert os.stat(tmp_path / "socket").st_mode & 0o777 == 0o600
        # The socket of the last time does not matter.
        async with use("remote", tmp_path) as downloader:
            assert await downloader.check() is None

    asyncio.run(start())
    assert "failed" not in caplog.text


def test_stdin_is_not_a_socket(monkeypatch):
    monkeypatch.setattr("sys.argv", ["downloader"])
    with pytest.raises(SystemExit) as error:
        read, write = os.pipe()
        monkeypatch.setattr(downloader_module.os, "dup", lambda _: read)
        downloader_module.main()
    os.close(write)
    assert "socket" in str(error.value)


def test_media_is_checked():
    info = {"extension": ".mp4", "size": 1}
    result = make_media(
        {
            **info,
            "title": "  a\n\x00b  ",
            "track": "\u202e",
            "artist": ["x"],
            "uploader": "y" * 999,
            "duration": float("nan"),
            "width": True,
            "height": -1,
        }
    )
    assert result.title == "a b"
    assert result.performer == "y" * 200
    assert (result.duration, result.width, result.height) == (None, None, None)

    for wrong in (None, [], {}, {**info, "size": 1.5}, {**info, "extension": []}):
        with pytest.raises(DownloadError):
            make_media(wrong)
