"""Handle the messages sent to the bot and the taps on its buttons."""

import asyncio
import logging
import sys

from telegram import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageEntity,
    Update,
)
from telegram.constants import ChatType
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from youtube_telegram_selfhosted.api import choose_api
from youtube_telegram_selfhosted.config import Config, parse_config
from youtube_telegram_selfhosted.downloader import (
    LocalDownloader,
    RemoteDownloader,
    remove_leftovers,
)
from youtube_telegram_selfhosted.jobs import STOP, Choice, Jobs, get_key
from youtube_telegram_selfhosted.links import Target, parse
from youtube_telegram_selfhosted.media import AUDIO, VIDEO
from youtube_telegram_selfhosted.setup_bot import set_up
from youtube_telegram_selfhosted.texts import LANGUAGES

MAX_LINKS = 10  # for each message

URL_ENTITIES = [MessageEntity.URL, MessageEntity.TEXT_LINK]

logger = logging.getLogger("youtube-telegram-selfhosted")


class RedactingFormatter(logging.Formatter):
    """Hide the bot token, which may be in URLs and in the messages of exceptions."""

    def __init__(self, fmt: str, token: str) -> None:
        super().__init__(fmt)
        self.token = token

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self.token, "<token>")


def find_links(message: Message) -> list[Target]:
    """Find the distinct links in a message."""
    entities = {}
    if message.text:
        entities = message.parse_entities(URL_ENTITIES)
    elif message.caption:
        entities = message.parse_caption_entities(URL_ENTITIES)

    targets = [parse(entity.url or text) for entity, text in entities.items()]

    # Dictionaries keep the order.
    return list(dict.fromkeys(target for target in targets if target))


async def answer(query: CallbackQuery, text: str | None = None) -> None:
    """Acknowledge a tap on a button, showing a text if there is any."""
    try:
        await query.answer(text and text[:200], show_alert=bool(text))
    except BadRequest:  # It was tapped too long ago.
        pass


class Bot:
    """Answer the allowed users."""

    def __init__(self, config: Config, jobs: Jobs) -> None:
        self.config = config
        self.jobs = jobs
        self.texts = LANGUAGES[config.language]

    def add_handlers(self, application: Application) -> None:
        """Register the handlers of the bot.

        Unless it is set to reply to strangers, the bot looks unused to them.
        """
        ids = self.config.allowed_users
        private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
        allowed = filters.User(user_id=ids)
        served = private & allowed

        if self.config.allow_groups:
            # Either the whole group is allowed or the single user is.
            group = filters.ChatType.GROUPS & filters.UpdateType.MESSAGE
            served |= group & (filters.Chat(chat_id=ids) | allowed)

        if self.config.reply_to_strangers:
            application.add_handler(
                CommandHandler("start", self.greet_stranger, private & ~allowed)
            )

        application.add_handlers(
            [
                CommandHandler(["start", "help"], self.help, served),
                CommandHandler("stop", self.stop, served),
                MessageHandler(
                    served & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
                    self.message,
                ),
                CallbackQueryHandler(self.button),
            ]
        )

    async def post_init(self, application: Application) -> None:
        """Check whether everything works."""
        if not self.config.allow_groups and any(
            id_ < 0 for id_ in self.config.allowed_users
        ):
            logger.warning("The allowed groups are ignored: set ALLOW_GROUPS, too.")

        if problem := await self.jobs.downloader.check():
            logger.warning("Downloads do not work, at least for now: %s", problem)

        logger.info("Running as @%s.", application.bot.username)

    async def post_stop(self, _: Application) -> None:
        """Stop the downloads."""
        await self.jobs.close()

    async def greet_stranger(
        self, update: Update, _: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Tell people their ID, so that the owner of the bot can allow them."""
        await update.message.reply_html(
            self.texts.stranger.format(id=update.effective_user.id)
        )

    async def help(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Explain how to use the bot."""
        await update.message.reply_text(
            self.texts.help.format(items=self.config.max_playlist_items)
        )

    async def stop(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Stop all the downloads of a chat."""
        # If there are any, each of them is going to say that it was stopped.
        if not self.jobs.stop_all(update.message.chat_id):
            await update.message.reply_text(self.texts.nothing_to_stop)

    async def message(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Ask what to download from each of the links in a message."""
        message = update.message
        targets = find_links(message)

        for target in targets[:MAX_LINKS]:
            await self._ask(message, target)

        if len(targets) > MAX_LINKS:
            await message.reply_text(self.texts.too_many_links.format(max=MAX_LINKS))
        elif not targets and message.chat.type == ChatType.PRIVATE:
            await message.reply_text(self.texts.hint)

    async def button(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Do what a button says."""
        query = update.callback_query
        message = query.message

        # The data of a button can be forged.
        if not self._is_allowed(query.from_user.id, message and message.chat):
            return

        # It may be too old, or deleted.
        if not isinstance(message, Message) or not message.text:
            await answer(query, self.texts.expired)
        elif query.data == STOP:
            await self._stop(query, message)
        elif (choice := Choice.parse(query.data or "")) and (
            choice.mode in self.config.modes
        ):
            await answer(query, self.jobs.start(message, choice))
        else:
            await answer(query, self.texts.expired)

    def _is_allowed(self, user_id: int, chat: Chat | None) -> bool:
        if chat and chat.type != ChatType.PRIVATE:
            if not self.config.allow_groups:
                return False
            if chat.id in self.config.allowed_users:
                return True

        return user_id in self.config.allowed_users

    async def _ask(self, message: Message, target: Target) -> None:
        """Ask what to download, unless there is no choice."""
        texts = self.texts
        rows = [
            [Choice(mode, is_playlist, id_) for mode in self.config.modes]
            for is_playlist, id_ in (
                (False, target.video_id),
                (True, target.playlist_id),
            )
            if id_
        ]

        if len(rows) == len(rows[0]) == 1:
            status = await message.reply_text(texts.queued, do_quote=True)
            if problem := self.jobs.start(status, rows[0][0]):
                await status.edit_text(problem)
            return

        labels = {
            (AUDIO, False): texts.audio_button,
            (VIDEO, False): texts.video_button,
            (AUDIO, True): texts.playlist_audio_button,
            (VIDEO, True): texts.playlist_video_button,
        }
        question = texts.playlist_question if target.playlist_id else texts.question

        await message.reply_text(
            question.format(items=self.config.max_playlist_items),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            labels[choice.mode, choice.is_playlist],
                            callback_data=str(choice),
                        )
                        for choice in row
                    ]
                    for row in rows
                ]
            ),
            do_quote=True,
        )

    async def _stop(self, query: CallbackQuery, message: Message) -> None:
        if self.jobs.stop(get_key(message)):
            await answer(query)
            return

        # The download was lost, since the bot was restarted abruptly.
        await answer(query, self.texts.nothing_to_stop)
        try:
            await message.edit_text(self.texts.nothing_to_stop)
        except TelegramError:
            pass


async def run_setup(config: Config) -> bool:
    """Set up the bot on Telegram, then return whether everything went well."""
    api = await choose_api(config)

    async with api.make_bot(config.token) as bot:
        return await set_up(bot, config)


def main() -> None:
    """Start the bot."""
    config = parse_config()

    handler = logging.StreamHandler()
    handler.setFormatter(
        RedactingFormatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s", config.token
        )
    )
    logging.basicConfig(handlers=[handler], level=logging.INFO)
    # httpx logs each request.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if config.setup_bot:
        try:
            is_successful = asyncio.run(run_setup(config))
        except InvalidToken:
            sys.exit("The bot token was rejected by Telegram.")
        except TelegramError as error:
            logger.error("Telegram cannot be used: %s", error)
            is_successful = False
        sys.exit(0 if is_successful else 1)

    remove_leftovers()
    downloader = (
        RemoteDownloader(config.downloader_socket)
        if config.downloader_socket
        else LocalDownloader()
    )
    api = asyncio.run(choose_api(config))
    bot = Bot(config, Jobs(config, downloader, api.max_file_size))
    application = (
        Application.builder()
        .token(config.token)
        .base_url(api.base_url)
        .base_file_url(api.base_file_url)
        .concurrent_updates(True)
        .post_init(bot.post_init)
        .post_stop(bot.post_stop)
        .build()
    )
    bot.add_handlers(application)

    try:
        application.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            bootstrap_retries=-1,  # Wait for the network to be available.
        )
    except InvalidToken:
        # Its traceback, which contains the token, would be printed otherwise.
        sys.exit("The bot token was rejected by Telegram.")
