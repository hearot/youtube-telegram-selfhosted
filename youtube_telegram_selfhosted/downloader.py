"""Download on behalf of the bot, possibly in a process that does not know its token.

What comes from YouTube is handled by large programs (yt-dlp, FFmpeg and Deno), so it is
safer to keep the token away from them. If the bot is given a Unix socket, it asks for
each file there: this module is also the program on the other side of the socket, which
starts when it is run.

For each connection, the bot writes a line, the request. The answer is a line of JSON: the
IDs of a playlist, or what is known about a file, followed by the file itself. If the
download fails, the answer is empty. The bot stops a download by closing the connection.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

from youtube_telegram_selfhosted.links import VIDEO_ID
from youtube_telegram_selfhosted.media import (
    LIST,
    DownloadError,
    Media,
    Request,
    download,
    find_program,
    list_videos,
    make_media,
)

CHUNK_SIZE = 64 * 1024
TEMPORARY_PREFIX = "youtube-telegram-"  # of the folders of the downloads

logger = logging.getLogger("youtube-telegram-selfhosted")


def remove_leftovers() -> None:
    """Remove the files of the downloads that were going on at the last stop.

    Large files are kept on a disk, which is not emptied by a restart.
    """
    for folder in Path(tempfile.gettempdir()).glob(f"{TEMPORARY_PREFIX}*"):
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


def get_ids(ids: object) -> list[str]:
    """Take the valid IDs out of untrusted data."""
    if not isinstance(ids, list):
        return []

    return [id_ for id_ in ids if isinstance(id_, str) and VIDEO_ID.fullmatch(id_)]


class LocalDownloader:
    """Download directly."""

    async def check(self) -> str | None:
        """Say what is wrong, if anything."""
        missing = [
            name for name in ("yt-dlp", "ffmpeg", "deno") if not find_program(name)
        ]
        return (
            f"these programs are not installed: {', '.join(missing)}"
            if missing
            else None
        )

    async def list_videos(self, request: Request) -> list[str]:
        """Find the IDs of the videos of a playlist."""
        with tempfile.TemporaryDirectory(prefix=TEMPORARY_PREFIX) as folder:
            return get_ids(await list_videos(request, Path(folder)))

    async def download(self, request: Request, folder: Path) -> tuple[Path, Media]:
        """Download a file to a folder, then return it and what is known about it."""
        path, info = await download(request, folder)
        return path, make_media(info, request.max_size)


class RemoteDownloader:
    """Ask the process on the other side of a Unix socket to download."""

    def __init__(self, path: str) -> None:
        self.path = path

    async def check(self) -> str | None:
        """Say what is wrong, if anything."""
        try:
            async with self._connect():
                return None
        except DownloadError as error:
            return str(error)

    async def list_videos(self, request: Request) -> list[str]:
        """Find the IDs of the videos of a playlist."""
        async with self._ask(request) as (_, answer):
            return get_ids(answer.get("ids"))

    async def download(self, request: Request, folder: Path) -> tuple[Path, Media]:
        """Download a file to a folder, then return it and what is known about it."""
        async with self._ask(request) as (reader, answer):
            media = make_media(answer, request.max_size)
            path = folder / f"media{media.extension}"
            left = media.size

            with path.open("xb") as file:
                while left:
                    chunk = await reader.read(min(left, CHUNK_SIZE))
                    if not chunk:
                        raise DownloadError("the file is incomplete")
                    file.write(chunk)
                    left -= len(chunk)

            return path, media

    @contextlib.asynccontextmanager
    async def _connect(
        self,
    ) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
        try:
            reader, writer = await asyncio.open_unix_connection(self.path)
        except (OSError, AttributeError, NotImplementedError):
            raise DownloadError("the downloader cannot be reached") from None

        try:
            yield reader, writer
        except ConnectionError:
            raise DownloadError("the downloader closed the connection") from None
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    @contextlib.asynccontextmanager
    async def _ask(
        self, request: Request
    ) -> AsyncIterator[tuple[asyncio.StreamReader, dict]]:
        async with self._connect() as (reader, writer):
            writer.write(f"{request}\n".encode())
            await writer.drain()

            try:
                answer = json.loads(await reader.readline())
            except ValueError:
                answer = None
            if not isinstance(answer, dict):
                raise DownloadError("the downloader gave no answer: see its logs")

            yield reader, answer


Downloader = LocalDownloader | RemoteDownloader


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Answer a connection."""
    with contextlib.suppress(ValueError, OSError):
        if line := await reader.readline():  # Otherwise, it was just a check.
            await _serve(Request.parse(line), reader, writer)

    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


async def _serve(
    request: Request, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    work = asyncio.create_task(_answer(request, writer))
    # The bot has nothing else to say: if there is something, it closed the connection.
    gone = asyncio.create_task(reader.read(1))

    try:
        await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
        was_stopped = not work.done()
    finally:
        work.cancel()
        gone.cancel()
        error, _ = await asyncio.gather(work, gone, return_exceptions=True)

    if isinstance(error, DownloadError):
        logger.warning("A download failed: %s", error)
    elif isinstance(error, Exception) and not was_stopped:
        logger.warning("A download failed: %s", type(error).__name__)


async def _answer(request: Request, writer: asyncio.StreamWriter) -> None:
    with tempfile.TemporaryDirectory(prefix=TEMPORARY_PREFIX) as folder:
        if request.mode == LIST:
            ids = get_ids(await list_videos(request, Path(folder)))
            writer.write(json.dumps({"ids": ids}).encode() + b"\n")
            await writer.drain()
            return

        path, info = await download(request, Path(folder))
        writer.write(json.dumps(info).encode() + b"\n")

        with path.open("rb") as file:
            while chunk := file.read(CHUNK_SIZE):
                writer.write(chunk)
                await writer.drain()


async def serve_stdin() -> None:
    """Answer the connection given by systemd as the standard input."""
    reader, writer = await asyncio.open_unix_connection(
        sock=socket.socket(fileno=os.dup(0))
    )
    await serve(reader, writer)


async def serve_socket(path: str) -> None:
    """Answer all the connections to a Unix socket."""
    Path(path).unlink(missing_ok=True)  # It may be left from the last time.
    remove_leftovers()
    server = await asyncio.start_unix_server(serve, path)
    os.chmod(path, 0o600)
    logger.info("Waiting for requests.")

    async with server:
        await server.serve_forever()


def main() -> None:
    """Start the program on the other side of the socket."""
    parser = argparse.ArgumentParser(
        prog="youtube-telegram-selfhosted-downloader",
        description="Download from YouTube on behalf of youtube-telegram-selfhosted.",
    )
    parser.add_argument(
        "socket",
        nargs="?",
        help="the path of the Unix socket to create (by default, the standard input is "
        "a connection to answer, as given by systemd)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )

    try:
        asyncio.run(serve_socket(args.socket) if args.socket else serve_stdin())
    except KeyboardInterrupt:
        pass
    except OSError as error:
        sys.exit(f"The socket cannot be used: {error.strerror}")


if __name__ == "__main__":
    main()
