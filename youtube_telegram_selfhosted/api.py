"""Choose the server of Telegram to use: the official one, or one of one's own.

Telegram publishes the program of its Bot API server. A bot that uses one of them may send
files up to 2000 MB, while the official one stops at 50 MB. Before moving there, a bot has
to log out of the official server, which then refuses it for ten minutes.
"""

import asyncio
import logging
from dataclasses import dataclass

import httpx
from telegram import Bot
from telegram.error import NetworkError, TelegramError

from youtube_telegram_selfhosted.config import Config
from youtube_telegram_selfhosted.media import OFFICIAL_FILE_SIZE

OFFICIAL_URL = "https://api.telegram.org"
WAIT = 60  # in seconds, for a server of one's own to answer, before doing without it
PAUSE = 3  # in seconds, between two attempts to reach it
REFUSAL_PAUSE = 30  # in seconds, when the official server refuses the bot
TIMEOUT = 10  # in seconds, for each request

logger = logging.getLogger("youtube-telegram-selfhosted")


@dataclass(frozen=True)
class Api:
    """A server of Telegram, and what it allows."""

    url: str
    max_file_size: int  # in bytes
    is_official: bool = True

    @property
    def base_url(self) -> str:
        return f"{self.url}/bot"

    @property
    def base_file_url(self) -> str:
        return f"{self.url}/file/bot"

    def make_bot(self, token: str) -> Bot:
        """Make a bot that talks to this server."""
        return Bot(token, base_url=self.base_url, base_file_url=self.base_file_url)


OFFICIAL = Api(OFFICIAL_URL, OFFICIAL_FILE_SIZE)


async def is_reachable(url: str) -> bool:
    """Tell whether a server answers, without giving it the token."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            await client.get(url)
    except httpx.HTTPError:
        return False

    return True


async def log_out(token: str) -> None:
    """Log out of the official server, which is needed to use another one."""
    try:
        async with OFFICIAL.make_bot(token) as bot:
            await bot.log_out()
    except TelegramError:  # It is refused if the bot has already logged out.
        return

    logger.info("Logged out of the official server of Telegram.")


async def is_accepted(token: str, api: Api = OFFICIAL) -> bool:
    """Tell whether a server accepts the bot, or cannot be asked now."""
    try:
        async with api.make_bot(token):  # It asks the server who the bot is.
            return True
    except NetworkError:  # The bot waits for the network later, as usual.
        return True
    except TelegramError:
        return False


async def choose_api(
    config: Config,
    *,
    is_reachable=is_reachable,
    log_out=log_out,
    is_accepted=is_accepted,
    sleep=asyncio.sleep,
) -> Api:
    """Find the server to use, waiting for it if there is need to."""
    if not config.api_url:
        return OFFICIAL

    own = Api(config.api_url, config.max_file_size, is_official=False)
    has_logged_out = (
        False  # Doing it twice makes the official server refuse the bot longer.
    )
    waited = 0

    while True:
        if await is_reachable(own.url):
            if not has_logged_out:
                await log_out(config.token)
                has_logged_out = True

            if await is_accepted(config.token, own):
                megabytes = own.max_file_size // 1024**2
                logger.info("Using the server of Telegram at %s.", own.url)
                logger.info("Files may be as large as %d MiB.", megabytes)
                return own

            # The server starts with any credentials: wrong ones show when a bot logs in.
            logger.warning(
                "The server of Telegram at %s refuses the bot: check TELEGRAM_API_ID, "
                "TELEGRAM_API_HASH and the token.",
                own.url,
            )

            if not config.api_fallback:
                await sleep(REFUSAL_PAUSE)
                continue

            waited = WAIT

        if waited < WAIT:
            await sleep(PAUSE)
            waited += PAUSE
            continue

        if not config.api_fallback:
            logger.warning("The server of Telegram at %s does not answer.", own.url)
            waited = 0
            continue

        if await is_accepted(config.token):
            logger.warning(
                "The server of Telegram at %s does not answer: using the official one, "
                "with its limits, until the bot is restarted.",
                own.url,
            )
            return OFFICIAL

        # It does so for ten minutes after the bot logged out of it.
        logger.warning(
            "Neither the server of Telegram at %s nor the official one accept the bot "
            "now: trying again.",
            own.url,
        )
        await sleep(REFUSAL_PAUSE)
        waited = 0
