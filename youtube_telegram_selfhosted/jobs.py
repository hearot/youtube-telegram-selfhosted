"""Download what users choose, and send it to them.

Each job has a message, which says what is going on. Jobs are only known in memory: a
restart of the bot stops them.
"""

import asyncio
import dataclasses
import logging
import re
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TypeVar

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    LinkPreviewOptions,
    Message,
)
from telegram.error import BadRequest, RetryAfter, TelegramError

from youtube_telegram_selfhosted.config import Config
from youtube_telegram_selfhosted.downloader import TEMPORARY_PREFIX, Downloader
from youtube_telegram_selfhosted.links import PLAYLIST_ID, VIDEO_ID
from youtube_telegram_selfhosted.media import (
    AUDIO,
    LIST,
    MEBIBYTE,
    OFFICIAL_FILE_SIZE,
    TIMEOUT,
    VIDEO,
    DownloadError,
    Media,
    Request,
)
from youtube_telegram_selfhosted.texts import LANGUAGES

MAX_DOWNLOADS = 2  # at the same time, for all the chats
MAX_JOBS = 10  # for each chat
MAX_FAILURES = 10  # in a row: YouTube is probably refusing to serve the bot
MAX_LISTED_FAILURES = 20  # They have to fit in a message.
PAUSE = 5  # in seconds, between the items of a playlist, as yt-dlp recommends
FILE_TIMEOUT = 480  # in seconds, to download a small file and send it
UPLOAD_TIMEOUT = 300  # in seconds, for each step of the upload of a small file
# In seconds for each mebibyte, for the larger ones: a server of one's own answers
# after having sent the whole file to Telegram.
SLOWEST_UPLOAD = 4
MAX_WAIT = 120  # in seconds: Telegram may ask to slow down

# The actions of the buttons. Their data cannot be longer than 64 bytes.
GET = "get"
STOP = "stop"
ONE = "one"
PLAYLIST = "list"

Key = tuple[int, int]
T = TypeVar("T")

logger = logging.getLogger("youtube-telegram-selfhosted")


def get_key(message: Message) -> Key:
    """Identify a message."""
    return message.chat_id, message.message_id


@dataclass(frozen=True)
class Choice:
    """What a button downloads. As a string, it is the data of the button.

    Since nothing else is needed, buttons work after a restart of the bot, too.
    """

    mode: str  # audio or video
    is_playlist: bool
    id: str

    def __str__(self) -> str:
        kind = PLAYLIST if self.is_playlist else ONE
        return f"{GET}:{self.mode}:{kind}:{self.id}"

    @classmethod
    def parse(cls, data: str) -> "Choice | None":
        """Make a choice, or return None if the data is not valid."""
        match data.split(":"):
            case [action, mode, kind, id_] if action == GET and mode in (AUDIO, VIDEO):
                if kind == ONE and VIDEO_ID.fullmatch(id_):
                    return cls(mode, False, id_)
                if kind == PLAYLIST and PLAYLIST_ID.fullmatch(id_):
                    return cls(mode, True, id_)

        return None


async def patiently(send: Callable[[], Awaitable[T]]) -> T:
    """Make a request to Telegram, then make it again if it asks to slow down."""
    try:
        return await send()
    except RetryAfter as error:
        delay = error.retry_after
        if isinstance(delay, timedelta):
            delay = delay.total_seconds()
        if delay > MAX_WAIT:
            raise
        await asyncio.sleep(delay)
        return await send()


def get_upload_timeout(size: int) -> int:
    """How long each step of the upload of a file may take, in seconds."""
    extra = max(size - OFFICIAL_FILE_SIZE, 0) // MEBIBYTE
    return UPLOAD_TIMEOUT + SLOWEST_UPLOAD * extra


async def send_file(message: Message, path: Path, media: Media, silent: bool) -> None:
    """Send a file to the chat of a message."""
    words = re.sub(r"[^\w .,()&'-]", " ", media.title or "").split()
    name = " ".join(words)[:80].strip(" .") or "media"
    timeout = get_upload_timeout(media.size)

    async def send(method: Callable[..., Awaitable[Message]], **kwargs) -> None:
        async def upload() -> None:
            with path.open("rb") as file:
                await method(
                    # The file is read little by little, not to fill the memory.
                    InputFile(file, f"{name}{media.extension}", read_file_handle=False),
                    disable_notification=silent,
                    do_quote=False,
                    read_timeout=timeout,
                    write_timeout=timeout,
                    **kwargs,
                )

        await patiently(upload)

    try:
        if media.extension in (".mp4", ".mov"):
            await send(
                message.reply_video,
                caption=media.title,
                duration=media.duration,
                width=media.width,
                height=media.height,
                supports_streaming=True,
            )
            return
        if media.extension in (".mp3", ".m4a"):
            await send(
                message.reply_audio,
                title=media.title,
                performer=media.performer,
                duration=media.duration,
            )
            return
    except BadRequest:  # Telegram cannot play the file.
        pass

    await send(message.reply_document, caption=media.title)


class Jobs:
    """The downloads that are going on."""

    def __init__(
        self,
        config: Config,
        downloader: Downloader,
        max_file_size: int = OFFICIAL_FILE_SIZE,
    ) -> None:
        self.config = config
        self.max_file_size = max_file_size  # It depends on the server of Telegram.
        self.downloader = downloader
        size = max_file_size // MEBIBYTE
        texts = LANGUAGES[config.language]
        self.texts = dataclasses.replace(
            texts,
            failed=texts.failed.format(size=size),
            summary_failed=texts.summary_failed.format(size=size),
        )
        self.tasks: dict[Key, asyncio.Task[None]] = {}
        self.slots = asyncio.Semaphore(MAX_DOWNLOADS)
        self.stop_keyboard = InlineKeyboardMarkup.from_button(
            InlineKeyboardButton(self.texts.stop_button, callback_data=STOP)
        )

    def start(self, message: Message, choice: Choice) -> str | None:
        """Start a download, which a message is going to be about, or say why not."""
        key = get_key(message)

        if key in self.tasks:
            return self.texts.already_started
        if sum(chat_id == message.chat_id for chat_id, _ in self.tasks) >= MAX_JOBS:
            return self.texts.too_many_downloads

        self.tasks[key] = asyncio.create_task(self._run(message, choice))
        self.tasks[key].add_done_callback(lambda _: self.tasks.pop(key))
        return None

    def stop(self, key: Key) -> bool:
        """Stop the download of a message, or return False if there is none."""
        task = self.tasks.get(key)

        # Stopping it twice would prevent it from saying that it was stopped.
        return bool(task and (task.cancelling() or task.cancel()))

    def stop_all(self, chat_id: int) -> int:
        """Stop the downloads of a chat, then return how many they are."""
        return sum(self.stop(key) for key in list(self.tasks) if key[0] == chat_id)

    async def close(self) -> None:
        """Stop all the downloads."""
        tasks = list(self.tasks.values())

        for key in list(self.tasks):
            self.stop(key)
        if tasks:
            await asyncio.wait(tasks, timeout=10)

    async def _run(self, message: Message, choice: Choice) -> None:
        sent: list[str] = []

        try:
            if choice.is_playlist:
                outcome = await self._send_playlist(message, choice, sent)
            else:
                await self._show(message, self.texts.downloading)
                is_sent = await self._send(message, choice.mode, choice.id, False)
                outcome = None if is_sent else self.texts.failed
            await self._finish(message, outcome)
        except asyncio.CancelledError:
            await self._finish(message, self.texts.stopped.format(sent=len(sent)))
            raise

    async def _send_playlist(
        self, message: Message, choice: Choice, sent: list[str]
    ) -> str:
        """Send the items of a playlist, then say how it went."""
        texts, limit = self.texts, self.config.max_playlist_items

        await self._show(message, texts.reading_playlist)
        found = await self._list(choice.id, limit + 1)
        ids = list(dict.fromkeys(found[:limit]))

        if not ids:
            return texts.unreadable_playlist

        failed: list[str] = []
        failures = 0  # in a row

        for number, id_ in enumerate(ids, 1):
            if number > 1:
                await asyncio.sleep(PAUSE)

            await self._show(
                message, texts.downloading_item.format(number=number, total=len(ids))
            )
            if await self._send(message, choice.mode, id_, True):
                sent.append(id_)
                failures = 0
                continue

            failed.append(id_)
            failures += 1
            if failures == MAX_FAILURES:
                break

        lines = [texts.summary.format(sent=len(sent), total=len(ids))]
        if len(found) > limit:
            lines.append(texts.summary_cut.format(items=limit))
        if failures == MAX_FAILURES:
            lines.append(texts.summary_blocked.format(max=MAX_FAILURES))
        if failed:
            lines.append(texts.summary_failed)
            lines += [f"https://youtu.be/{id_}" for id_ in failed[:MAX_LISTED_FAILURES]]
        if (more := len(failed) - MAX_LISTED_FAILURES) > 0:
            lines.append(texts.summary_more.format(count=more))

        return "\n".join(lines)

    async def _list(self, playlist_id: str, limit: int) -> list[str]:
        """Find the videos of a playlist. If there are none, it cannot be read."""
        try:
            async with self.slots, asyncio.timeout(FILE_TIMEOUT):
                return await self.downloader.list_videos(
                    Request(LIST, playlist_id, limit)
                )
        except Exception as error:  # noqa: BLE001
            _log("A playlist cannot be read", error)
            return []

    async def _send(self, message: Message, mode: str, id_: str, silent: bool) -> bool:
        """Download a file and send it, then return whether it was sent."""
        height = self.config.max_video_height if mode == VIDEO else 0
        request = Request(mode, id_, height, self.max_file_size)
        timeout = (
            FILE_TIMEOUT
            + request.timeout
            - TIMEOUT
            + get_upload_timeout(self.max_file_size)
            - UPLOAD_TIMEOUT
        )

        try:
            async with self.slots, asyncio.timeout(timeout):
                with tempfile.TemporaryDirectory(prefix=TEMPORARY_PREFIX) as folder:
                    path, media = await self.downloader.download(request, Path(folder))
                    await send_file(message, path, media, silent)
        except Exception as error:  # noqa: BLE001 (the rest of a playlist goes on)
            _log("A file was not sent", error)
            return False

        return True

    async def _show(self, message: Message, text: str) -> None:
        """Say what is going on."""
        try:
            await message.edit_text(text, reply_markup=self.stop_keyboard)
        except TelegramError:  # The message is going to be edited again anyway.
            pass

    async def _finish(self, message: Message, text: str | None) -> None:
        """Remove the message of a job, then say how it went, if there is need to.

        The files that were sent are below that message, hence the new one.
        """
        try:
            await message.delete()
        except TelegramError:
            try:
                await message.edit_text(self.texts.ended)
            except TelegramError:
                pass

        if not text:
            return

        try:
            await patiently(
                lambda: message.reply_text(
                    text,
                    do_quote=False,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            )
        except TelegramError:
            pass


def _log(what: str, error: Exception) -> None:
    # What the other errors say might contain a title.
    is_safe = isinstance(error, DownloadError | TelegramError)
    logger.warning("%s: %s", what, error if is_safe else type(error).__name__)
