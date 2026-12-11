"""Check how the settings are read."""

import pytest

from youtube_telegram_selfhosted.config import parse_config

VARIABLES = {
    "BOT_TOKEN",
    "BOT_TOKEN_FILE",
    "ALLOWED_USERS",
    "ALLOWED_USERS_FILE",
    "BOT_LANGUAGE",
    "BOT_MODES",
    "MAX_PLAYLIST_ITEMS",
    "MAX_VIDEO_HEIGHT",
    "DOWNLOADER_SOCKET",
    "REPLY_TO_STRANGERS",
    "ALLOW_GROUPS",
    "READ_GROUP_MESSAGES",
    "BOT_NAME",
    "BOT_PHOTO",
    "TELEGRAM_API_URL",
    "MAX_FILE_SIZE",
    "TELEGRAM_API_FALLBACK",
}
ENV = {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7"}


@pytest.fixture
def load(monkeypatch, tmp_path):
    (tmp_path / "token").write_text("1:FILE\n")
    (tmp_path / "users").write_text("﻿# Us\n11 # me\n22,33\n", encoding="utf-8")
    (tmp_path / "empty").write_text("# 11\n")
    (tmp_path / "binary").write_bytes(b"\xff\xfe\x00")

    def load(argv=(), **env):
        for name in VARIABLES:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value.format(dir=tmp_path))
        return parse_config([arg.format(dir=tmp_path) for arg in argv])

    return load


@pytest.mark.parametrize(
    ("argv", "env", "expected"),
    [
        (["-t", "1:CLI"], {"BOT_TOKEN": "1:ENV"}, "1:CLI"),
        (["-f", "{dir}/token"], {"BOT_TOKEN": "1:ENV"}, "1:FILE"),
        ([], {"BOT_TOKEN": "1:ENV", "BOT_TOKEN_FILE": "{dir}/token"}, "1:ENV"),
        ([], {"BOT_TOKEN": "", "BOT_TOKEN_FILE": "{dir}/token"}, "1:FILE"),
    ],
)
def test_token(load, argv, env, expected):
    config = load(argv, ALLOWED_USERS="7", **env)
    assert config.token == expected
    assert expected not in repr(config)


@pytest.mark.parametrize(
    ("argv", "env", "expected"),
    [
        ([], {"ALLOWED_USERS": "7"}, {7}),
        ([], {"ALLOWED_USERS": " 7,8 \n9"}, {7, 8, 9}),
        ([], {"ALLOWED_USERS": "7,\t8,,7,"}, {7, 8}),
        (["-u", "1"], {"ALLOWED_USERS": "7"}, {1}),
        (["-u", "1", "2,3"], {}, {1, 2, 3}),
        (["-u", "1", "-1007"], {}, {1, -1007}),
        ([], {"ALLOWED_USERS": "7,-1007"}, {7, -1007}),
        (["-U", "{dir}/users"], {"ALLOWED_USERS": "7"}, {11, 22, 33}),
        ([], {"ALLOWED_USERS_FILE": "{dir}/users"}, {11, 22, 33}),
    ],
)
def test_users(load, argv, env, expected):
    assert load(argv, BOT_TOKEN="1:ENV", **env).allowed_users == expected


def test_defaults(load):
    for env in ({}, dict.fromkeys(VARIABLES - {"BOT_TOKEN", "ALLOWED_USERS"}, "")):
        config = load(**ENV, **env)
        assert config.language == "it"
        assert config.modes == ("audio", "video")
        assert config.max_playlist_items == 150
        assert config.max_video_height == 720
        assert config.downloader_socket is None
        assert config.api_url is None
        assert config.max_file_size == 47 * 1024**2
        assert config.api_fallback


@pytest.mark.parametrize(
    ("argv", "env", "name", "expected"),
    [
        ([], {"BOT_LANGUAGE": "EN"}, "language", "en"),
        (["-l", "it"], {"BOT_LANGUAGE": "en"}, "language", "it"),
        ([], {"BOT_MODES": "audio"}, "modes", ("audio",)),
        (["--modes", "video"], {"BOT_MODES": "audio"}, "modes", ("video",)),
        ([], {"MAX_PLAYLIST_ITEMS": " 20 "}, "max_playlist_items", 20),
        (["--max-playlist-items", "500"], {}, "max_playlist_items", 500),
        ([], {"MAX_VIDEO_HEIGHT": "1080"}, "max_video_height", 1080),
        (["--max-video-height", "360"], {}, "max_video_height", 360),
        ([], {"DOWNLOADER_SOCKET": "/x"}, "downloader_socket", "/x"),
        (["--downloader-socket", "/y"], {}, "downloader_socket", "/y"),
        ([], {"TELEGRAM_API_URL": "http://tba:8081/"}, "api_url", "http://tba:8081"),
        (["--api-url", "https://x.example"], {}, "api_url", "https://x.example"),
        ([], {"TELEGRAM_API_URL": "false"}, "api_url", None),
        # Without a server of one's own, files cannot be larger.
        ([], {"MAX_FILE_SIZE": "900"}, "max_file_size", 47 * 1024**2),
        ([], {"TELEGRAM_API_URL": "http://x"}, "max_file_size", 500 * 1024**2),
        (
            ["--max-file-size", "2000"],
            {"TELEGRAM_API_URL": "http://x", "MAX_FILE_SIZE": "9"},
            "max_file_size",
            2000 * 1024**2,
        ),
        ([], {"TELEGRAM_API_FALLBACK": "false"}, "api_fallback", False),
        (["--api-fallback"], {"TELEGRAM_API_FALLBACK": "0"}, "api_fallback", True),
    ],
)
def test_settings(load, argv, env, name, expected):
    assert getattr(load(argv, **ENV, **env), name) == expected


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        ([], {}),
        ([], {"ALLOWED_USERS": "7"}),
        ([], {"BOT_TOKEN": "1:ENV"}),
        ([], {"BOT_TOKEN": "SECRET", "ALLOWED_USERS": "7"}),
        ([], {"BOT_TOKEN": "1:SECRET x", "ALLOWED_USERS": "7"}),
        (["-f", "{dir}/SECRET"], ENV),
        (["-f", "{dir}/binary"], ENV),
        (["-t", "1:SECRET", "-f", "{dir}/token"], ENV),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": " , "}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS_FILE": "{dir}/empty"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "SECRET"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "--7777"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "0"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7777;8"}),
        ([], {"BOT_TOKEN": "1:ENV", "ALLOWED_USERS": "7" * 5000}),
        (["-u", "7777", "x"], ENV),
        ([], {**ENV, "BOT_LANGUAGE": "SECRET"}),
        ([], {**ENV, "BOT_MODES": "SECRET"}),
        ([], {**ENV, "MAX_PLAYLIST_ITEMS": "0"}),
        ([], {**ENV, "MAX_PLAYLIST_ITEMS": "501"}),
        ([], {**ENV, "MAX_PLAYLIST_ITEMS": "٧"}),
        ([], {**ENV, "MAX_VIDEO_HEIGHT": "720p"}),
        ([], {**ENV, "MAX_VIDEO_HEIGHT": "-1"}),
        (["--max-video-height", "9999"], ENV),
        ([], {**ENV, "REPLY_TO_STRANGERS": "SECRET"}),
        ([], {**ENV, "ALLOW_GROUPS": "SECRET"}),
        ([], {**ENV, "BOT_NAME": "x" * 65}),
        ([], {**ENV, "TELEGRAM_API_URL": "tba:8081"}),
        ([], {**ENV, "TELEGRAM_API_URL": "http://tba:8081/bot"}),
        ([], {**ENV, "TELEGRAM_API_URL": "http://user:SECRET@tba"}),
        ([], {**ENV, "TELEGRAM_API_URL": "http://x", "MAX_FILE_SIZE": "2001"}),
        ([], {**ENV, "MAX_FILE_SIZE": "0"}),
        ([], {**ENV, "TELEGRAM_API_FALLBACK": "SECRET"}),
    ],
)
def test_errors(load, argv, env, capsys):
    with pytest.raises(SystemExit) as error:
        load(argv, **env)

    assert error.value.code == 2
    output = capsys.readouterr().err
    assert "youtube-telegram-selfhosted: error: " in output
    assert "SECRET" not in output
    assert "7777" not in output


@pytest.mark.parametrize(
    "flag", ["reply_to_strangers", "allow_groups", "read_group_messages"]
)
@pytest.mark.parametrize(
    ("option", "value", "expected"),
    [
        (None, None, False),
        (None, "", False),
        (None, "false", False),
        (None, "True", True),
        (None, "1", True),
        ("--", "false", True),
        ("--no-", "true", False),
    ],
)
def test_flags(load, flag, option, value, expected):
    argv = [option + flag.replace("_", "-")] if option else []
    env = {} if value is None else {flag.upper(): value}
    assert getattr(load(argv, **ENV, **env), flag) is expected


def test_profile(load):
    for value in ("", " ", "false", "False"):
        config = load(**ENV, BOT_NAME=value, BOT_PHOTO=value)
        assert (config.bot_name, config.bot_photo) == (None, None)

    assert not load(**ENV).setup_bot

    config = load(["--setup-bot"], **ENV, BOT_NAME="Me", BOT_PHOTO="x.jpg")
    assert (config.bot_name, config.bot_photo) == ("Me", "x.jpg")
    assert config.setup_bot

    config = load(["--bot-name", "You", "--bot-photo", "y"], **ENV, BOT_NAME="Me")
    assert (config.bot_name, config.bot_photo) == ("You", "y")
