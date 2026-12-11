"""Download from YouTube using yt-dlp, which runs in a process of its own."""

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
from dataclasses import dataclass
from pathlib import Path

from youtube_telegram_selfhosted.links import PLAYLIST_ID, VIDEO_ID

MEBIBYTE = 1024**2
# In bytes: through the official server, bots cannot send files larger than 50 MB.
OFFICIAL_FILE_SIZE = 47 * MEBIBYTE
# The same, through a server of one's own. It is the most that can be set.
MAX_FILE_SIZE = 2000 * MEBIBYTE
MAX_AUDIO_SIZE = 192 * MEBIBYTE  # of the sound of a video
MAX_PLAYLIST_ITEMS = 500  # The most that can be set.
MIN_HEIGHT, MAX_HEIGHT = 144, 2160  # The same, for the videos.
TIMEOUT = 180  # in seconds, for each run of yt-dlp that gets a small file
SLOWEST_DOWNLOAD = 2  # in seconds for each mebibyte, for the larger ones

AUDIO = "audio"
VIDEO = "video"
LIST = "list"  # It only finds the videos of a playlist.

AUDIO_EXTENSIONS = {".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}
EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS

YT_DLP = [
    "yt-dlp",
    "--ignore-config",
    "--no-cache-dir",
    "--no-warnings",
    "--socket-timeout=20",
    "--retries=1",
    "--batch-file=-",
]
INFO = "title,track,artist,uploader,duration,width,height"

# What yt-dlp gets of the environment, which contains the token of the bot.
KEPT_VARIABLES = (
    "LANG",
    "LD_LIBRARY_PATH",
    "SSL_CERT_FILE",
    "NIX_SSL_CERT_FILE",
    "SYSTEMROOT",
    "PATHEXT",
)


class DownloadError(Exception):
    """Something cannot be downloaded. Its message may be logged."""


@dataclass(frozen=True)
class Request:
    """Something to download. If it exists, then it is safe to pass it to yt-dlp."""

    mode: str
    id: str
    limit: int = 0  # the height of a video or the items of a playlist
    max_size: int = OFFICIAL_FILE_SIZE  # of the file, in bytes

    def __post_init__(self) -> None:
        match self.mode:
            case "audio":
                is_valid = VIDEO_ID.fullmatch(self.id)
            case "video":
                is_valid = (
                    VIDEO_ID.fullmatch(self.id)
                    and MIN_HEIGHT <= self.limit <= MAX_HEIGHT
                )
            case "list":
                is_valid = (
                    PLAYLIST_ID.fullmatch(self.id)
                    # One more tells whether the playlist goes on.
                    and 1 <= self.limit <= MAX_PLAYLIST_ITEMS + 1
                )
            case _:
                is_valid = False

        if not is_valid or not MEBIBYTE <= self.max_size <= MAX_FILE_SIZE:
            raise ValueError("the request is not valid")

    def __str__(self) -> str:
        return f"{self.mode} {self.id} {self.limit} {self.max_size}"

    @classmethod
    def parse(cls, line: bytes) -> "Request":
        mode, id_, limit, max_size = line.decode("ascii").split()
        return cls(mode, id_, int(limit), int(max_size))

    @property
    def url(self) -> str:
        if self.mode == LIST:
            return f"https://www.youtube.com/playlist?list={self.id}"

        return f"https://www.youtube.com/watch?v={self.id}"

    @property
    def timeout(self) -> int:
        """How long yt-dlp may take, in seconds."""
        extra = max(self.max_size - OFFICIAL_FILE_SIZE, 0) // MEBIBYTE
        return TIMEOUT + SLOWEST_DOWNLOAD * extra


@dataclass(frozen=True)
class Media:
    """What is known about a file."""

    extension: str
    size: int
    title: str | None = None
    performer: str | None = None
    duration: int | None = None
    width: int | None = None
    height: int | None = None


def make_media(info: object, max_size: int = OFFICIAL_FILE_SIZE) -> Media:
    """Check the information about a file, which is made of untrusted data."""
    if not isinstance(info, dict):
        raise DownloadError("the information about the file is missing")

    extension, size = info.get("extension"), info.get("size")

    if (
        not isinstance(extension, str)
        or extension not in EXTENSIONS
        or type(size) is not int
        or not 0 < size <= max_size
    ):
        raise DownloadError("the type or the size of the file is not valid")

    def get_text(*keys: str) -> str | None:
        for key in keys:
            if isinstance(value := info.get(key), str):
                value = "".join(c if c.isprintable() else " " for c in value)
                if value := " ".join(value.split())[:200]:
                    return value
        return None

    def get_number(key: str) -> int | None:
        value = info.get(key)
        if type(value) in (int, float) and 1 <= value < 2**31:
            return int(value)
        return None

    return Media(
        extension,
        size,
        get_text("track", "title"),
        get_text("artist", "uploader"),
        get_number("duration"),
        get_number("width"),
        get_number("height"),
    )


async def list_videos(request: Request, folder: Path) -> list[str]:
    """Find the IDs of the videos of a playlist."""
    return await _run(
        [
            *YT_DLP,
            "--flat-playlist",
            f"--playlist-items=1:{request.limit}",
            "--print=%(id)s",
        ],
        request,
        folder,
    )


async def download(request: Request, folder: Path) -> tuple[Path, dict]:
    """Download a file to a folder, then return it and what is known about it."""
    output = folder / "out"
    output.mkdir()
    args = [
        *YT_DLP,
        "--no-playlist",
        "--playlist-items=1",
        f"--max-filesize={request.max_size}",
        "--match-filter=!is_live",
        "--fragment-retries=1",
        "--output=out/media.%(ext)s",
        f"--print=after_move:%(.{{{INFO}}})j",
    ]

    if request.mode == AUDIO:
        args += [
            "--format=bestaudio/best",
            "--extract-audio",
            "--audio-format=mp3",
            "--embed-metadata",
        ]
    else:
        # A fifth of the file is for the sound, which does not need more than that.
        audio = min(request.max_size // 5, MAX_AUDIO_SIZE)
        video = request.max_size - audio
        args += [
            # H.264 can be played by every phone. The resolution is the one of the
            # shortest side, since there are vertical videos.
            f"--format-sort=vcodec:h264,res:{request.limit}",
            # The two tracks have to fit in a file. Formats whose size is not known (the
            # ones that match because of the question marks) are the last resort.
            (
                f"--format=bv*[ext=mp4][filesize<{video}]+ba[ext=m4a][filesize<{audio}]"
                f"/b[ext=mp4][filesize<?{request.max_size}]"
                f"/bv*[ext=mp4][filesize<?{video}]+ba[ext=m4a][filesize<?{audio}]/b"
            ),
            "--merge-output-format=mp4",
        ]

    lines = await _run(args, request, folder)

    for path in sorted(output.iterdir()):
        if (
            path.is_file()
            and not path.is_symlink()
            and path.suffix.lower() in EXTENSIONS
            and 0 < (size := path.stat().st_size) <= request.max_size
        ):
            try:
                info = json.loads(lines[-1])
            except (IndexError, ValueError):
                info = {}
            if not isinstance(info, dict):
                info = {}
            return path, {**info, "extension": path.suffix.lower(), "size": size}

    raise DownloadError("there is no file, or it is too large")


def find_program(name: str) -> str | None:
    """Find a program, or return None if it is not installed."""
    return shutil.which(name, path=_get_path())


def _get_path() -> str:
    # In a virtual environment that is not activated, yt-dlp is next to Python.
    folders = [os.path.dirname(sys.executable), os.environ.get("PATH", os.defpath)]
    return os.pathsep.join(folders)


async def _run(args: list[str], request: Request, folder: Path) -> list[str]:
    """Run yt-dlp, then return the lines it prints."""
    program = find_program(args[0])

    if not program:
        raise DownloadError(f"{args[0]} is not installed")

    env = {name: os.environ[name] for name in KEPT_VARIABLES if name in os.environ}
    env.update(PATH=_get_path(), HOME=str(folder), TMPDIR=str(folder), PYTHONUTF8="1")

    process = await asyncio.create_subprocess_exec(
        program,
        *args[1:],
        cwd=folder,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,  # It allows to stop FFmpeg and Deno, too.
    )

    try:
        # The link is not given as an argument, which other users would see.
        output, errors = await asyncio.wait_for(
            process.communicate(f"{request.url}\n".encode()), request.timeout
        )
    except TimeoutError:
        raise DownloadError("yt-dlp took too long") from None
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                if hasattr(os, "killpg"):
                    os.killpg(process.pid, signal.SIGKILL)
                else:  # on Windows
                    process.kill()
            await process.wait()

    if process.returncode:
        raise DownloadError(_explain(errors, request))

    return output.decode("utf-8", "replace").splitlines()


def _explain(errors: bytes, request: Request) -> str:
    """Make a line for the logs, without the link, out of what yt-dlp says."""
    text = errors.decode("utf-8", "replace").replace(request.id, "<id>")
    lines = [line for line in text.splitlines() if line.startswith("ERROR")]
    reason = "".join(c if c.isprintable() else " " for c in "".join(lines[-1:]))

    return f"yt-dlp failed: {reason[:300] or 'it gave no reason'}"
