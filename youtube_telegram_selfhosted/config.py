"""Read the settings from the command line and the environment."""

import argparse
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import youtube_telegram_selfhosted
from youtube_telegram_selfhosted.media import (
    AUDIO,
    MAX_FILE_SIZE,
    MAX_HEIGHT,
    MAX_PLAYLIST_ITEMS,
    MEBIBYTE,
    MIN_HEIGHT,
    OFFICIAL_FILE_SIZE,
    VIDEO,
)
from youtube_telegram_selfhosted.texts import LANGUAGES

# The choices of the settings, the default ones first.
LANGUAGE_CHOICES = [*LANGUAGES]
MODES = {"both": (AUDIO, VIDEO), "audio": (AUDIO,), "video": (VIDEO,)}

DEFAULT_PLAYLIST_ITEMS = 150
DEFAULT_HEIGHT = 720
DEFAULT_FILE_SIZE = 500  # in mebibytes, with a server of one's own
MAX_BOT_NAME_LENGTH = 64

TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
USER_ID = re.compile(r"-?[0-9]{1,16}")
NUMBER = re.compile(r"[0-9]{1,6}")
API_URL = re.compile(r"https?://[^\s/?#@]+")

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"", "0", "false", "no", "off"}


@dataclass(frozen=True)
class Config:
    """The settings of the bot."""

    token: str = field(repr=False)
    allowed_users: frozenset[int] = field(repr=False)  # or groups, if negative
    language: str = LANGUAGE_CHOICES[0]
    modes: tuple[str, ...] = MODES["both"]
    max_playlist_items: int = DEFAULT_PLAYLIST_ITEMS
    max_video_height: int = DEFAULT_HEIGHT
    downloader_socket: str | None = None  # None means that the bot itself downloads.
    reply_to_strangers: bool = False
    allow_groups: bool = False
    read_group_messages: bool = False
    bot_name: str | None = None  # None means that it is left as it is.
    bot_photo: str | None = None  # The same.
    setup_bot: bool = False
    api_url: str | None = None  # None means the official server of Telegram.
    max_file_size: int = OFFICIAL_FILE_SIZE  # in bytes
    api_fallback: bool = True


def parse_config(argv: Sequence[str] | None = None) -> Config:
    """Get the settings, or exit if they are missing or wrong.

    The errors never show the token and the IDs, since they end up in logs.
    """
    parser = argparse.ArgumentParser(
        prog="youtube-telegram-selfhosted",
        description=youtube_telegram_selfhosted.__doc__,
        epilog="The settings that are not given as options are taken from the "
        "environment variables (BOT_TOKEN, ALLOWED_USERS, TELEGRAM_API_URL and so on), or "
        "read from the files BOT_TOKEN_FILE and ALLOWED_USERS_FILE point to.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-t", "--token", help="the Telegram bot token")
    group.add_argument(
        "-f", "--token-file", help="a file containing the Telegram bot token"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-u",
        "--allowed-users",
        nargs="+",
        metavar="ID",
        help="the Telegram IDs of the users and groups that may use the bot",
    )
    group.add_argument(
        "-U", "--allowed-users-file", help="a file containing the IDs of the users"
    )
    parser.add_argument(
        "-l",
        "--language",
        choices=LANGUAGE_CHOICES,
        help=f"the language of the bot (default: {LANGUAGE_CHOICES[0]})",
    )
    parser.add_argument(
        "--modes",
        choices=[*MODES],
        help="whether the bot sends music (audio), videos (video) or lets users choose "
        "(default: both)",
    )
    parser.add_argument(
        "--max-playlist-items",
        metavar="NUMBER",
        help="how many items of a playlist are sent "
        f"(default: {DEFAULT_PLAYLIST_ITEMS}, at most {MAX_PLAYLIST_ITEMS})",
    )
    parser.add_argument(
        "--max-video-height",
        metavar="PIXELS",
        help=f"the best resolution of the videos (default: {DEFAULT_HEIGHT})",
    )
    parser.add_argument(
        "--downloader-socket",
        metavar="FILE",
        help="the Unix socket of youtube-telegram-selfhosted-downloader "
        "(by default, the bot downloads by itself)",
    )
    parser.add_argument(
        "--api-url",
        metavar="URL",
        help="the URL of a Telegram Bot API server of your own, which allows large "
        "files (by default, the official one is used)",
    )
    parser.add_argument(
        "--max-file-size",
        metavar="MEBIBYTES",
        help="with --api-url, the size of the largest file that is sent "
        f"(default: {DEFAULT_FILE_SIZE}, at most {MAX_FILE_SIZE // MEBIBYTE})",
    )
    parser.add_argument(
        "--api-fallback",
        action=argparse.BooleanOptionalAction,
        help="with --api-url, use the official server if that one does not answer "
        "when the bot starts (by default, it does)",
    )
    parser.add_argument(
        "--reply-to-strangers",
        action=argparse.BooleanOptionalAction,
        help="tell the users that are not allowed their ID when they send /start "
        "(by default, they get no answer)",
    )
    parser.add_argument(
        "--allow-groups",
        action=argparse.BooleanOptionalAction,
        help="let the bot work in groups (by default, it does not)",
    )
    parser.add_argument(
        "--read-group-messages",
        action=argparse.BooleanOptionalAction,
        help="with --setup-bot, let the bot see all the messages in groups",
    )
    parser.add_argument(
        "--bot-name",
        help="with --setup-bot, the name of the bot (by default, it is not changed)",
    )
    parser.add_argument(
        "--bot-photo",
        metavar="FILE",
        help="with --setup-bot, a JPEG image for the bot (by default, its photo is "
        "not changed)",
    )
    parser.add_argument(
        "--setup-bot",
        action="store_true",
        help="update the name, the photo, the group settings and the commands of the "
        "bot on Telegram, then exit",
    )
    args = parser.parse_args(argv)

    try:
        token = _parse_token(_get_setting("BOT_TOKEN", args.token, args.token_file))
        allowed_users = _parse_users(
            _get_setting(
                "ALLOWED_USERS",
                None if args.allowed_users is None else " ".join(args.allowed_users),
                args.allowed_users_file,
            )
        )
        language = _get_choice("BOT_LANGUAGE", args.language, LANGUAGE_CHOICES)
        modes = MODES[_get_choice("BOT_MODES", args.modes, [*MODES])]
        max_playlist_items = _get_number(
            "MAX_PLAYLIST_ITEMS",
            args.max_playlist_items,
            DEFAULT_PLAYLIST_ITEMS,
            range(1, MAX_PLAYLIST_ITEMS + 1),
        )
        max_video_height = _get_number(
            "MAX_VIDEO_HEIGHT",
            args.max_video_height,
            DEFAULT_HEIGHT,
            range(MIN_HEIGHT, MAX_HEIGHT + 1),
        )
        downloader_socket = _get_optional("DOWNLOADER_SOCKET", args.downloader_socket)
        reply_to_strangers = _get_flag("REPLY_TO_STRANGERS", args.reply_to_strangers)
        allow_groups = _get_flag("ALLOW_GROUPS", args.allow_groups)
        read_group_messages = _get_flag("READ_GROUP_MESSAGES", args.read_group_messages)
        bot_name = _get_optional("BOT_NAME", args.bot_name)
        bot_photo = _get_optional("BOT_PHOTO", args.bot_photo)
        api_url = _get_optional("TELEGRAM_API_URL", args.api_url)
        megabytes = _get_number(
            "MAX_FILE_SIZE",
            args.max_file_size,
            DEFAULT_FILE_SIZE,
            range(1, MAX_FILE_SIZE // MEBIBYTE + 1),
        )
        api_fallback = _get_flag("TELEGRAM_API_FALLBACK", args.api_fallback, True)

        if api_url and not API_URL.fullmatch(api_url := api_url.rstrip("/")):
            raise _ConfigError(
                "TELEGRAM_API_URL is not valid: use something like http://127.0.0.1:8081"
            )

        if bot_name and len(bot_name) > MAX_BOT_NAME_LENGTH:
            raise _ConfigError(
                f"the name of the bot is longer than {MAX_BOT_NAME_LENGTH} characters"
            )
    except _ConfigError as error:
        parser.error(str(error))

    return Config(
        token,
        allowed_users,
        language,
        modes,
        max_playlist_items,
        max_video_height,
        downloader_socket,
        reply_to_strangers,
        allow_groups,
        read_group_messages,
        bot_name,
        bot_photo,
        args.setup_bot,
        api_url,
        # Only a server of one's own takes larger files.
        megabytes * MEBIBYTE if api_url else OFFICIAL_FILE_SIZE,
        api_fallback,
    )


class _ConfigError(Exception):
    """A setting is missing or wrong."""


def _get_setting(variable: str, value: str | None, file: str | None) -> str:
    """Get a setting from an option or from an environment variable, by priority."""
    if value is None and file is None:
        value = os.environ.get(variable) or None
        file = os.environ.get(f"{variable}_FILE") or None

    if value is None and file is not None:
        try:
            value = Path(file).read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as error:  # or it is not a text file
            reason = getattr(error, "strerror", None) or "it is not valid"
            raise _ConfigError(f"cannot read {variable}_FILE: {reason}") from None

    return (value or "").strip()


def _parse_token(text: str) -> str:
    if not text:
        raise _ConfigError("no bot token given: use --token, --token-file or BOT_TOKEN")
    if not TOKEN.fullmatch(text):
        raise _ConfigError("the bot token is not valid: copy it from @BotFather")

    return text


def _parse_users(text: str) -> frozenset[int]:
    text = re.sub(r"#.*", "", text)  # Comments end with the line.
    ids = [id_ for id_ in re.split(r"[,\s]+", text) if id_]

    if not ids:
        raise _ConfigError(
            "no user is allowed: use --allowed-users, --allowed-users-file "
            "or ALLOWED_USERS"
        )
    if not all(USER_ID.fullmatch(id_) and int(id_) != 0 for id_ in ids):
        raise _ConfigError(
            "the allowed users are not valid: use their numeric IDs, or the ones of "
            "groups, which are negative, separated by commas or spaces"
        )

    return frozenset(map(int, ids))


def _get_optional(variable: str, option: str | None) -> str | None:
    """Get a setting that may be empty, or "false", so as not to be used."""
    value = os.environ.get(variable, "") if option is None else option
    value = value.strip()

    return None if value.lower() in ("", "false") else value


def _get_flag(variable: str, option: bool | None, default: bool = False) -> bool:
    """Get a flag from an option or from an environment variable, by priority."""
    if option is not None:
        return option

    value = os.environ.get(variable, "").strip().lower()

    if value not in TRUE_VALUES | FALSE_VALUES:
        raise _ConfigError(f"{variable} is not valid: use true or false")

    if not value:
        return default

    return value in TRUE_VALUES


def _get_choice(variable: str, option: str | None, choices: list[str]) -> str:
    """Get a setting among some choices, the first of which is the default one."""
    value = option or os.environ.get(variable, "").strip().lower() or choices[0]

    if value not in choices:
        raise _ConfigError(f"{variable} must be one of: {', '.join(choices)}")

    return value


def _get_number(variable: str, option: str | None, default: int, valid: range) -> int:
    """Get a setting that is a number."""
    value = option or os.environ.get(variable, "").strip() or str(default)

    if not NUMBER.fullmatch(value) or int(value) not in valid:
        raise _ConfigError(
            f"{variable} must be a number between {valid[0]} and {valid[-1]}"
        )

    return int(value)
