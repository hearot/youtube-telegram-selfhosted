"""Feed updates to the bot and check which requests it makes to Telegram."""

import asyncio
import dataclasses
import json
import logging
import re

import pytest
import telegram
from telegram import Update
from telegram.error import InvalidToken
from telegram.ext import Application
from telegram.request import BaseRequest

from youtube_telegram_selfhosted import bot as bot_module
from youtube_telegram_selfhosted import jobs
from youtube_telegram_selfhosted.bot import Bot, RedactingFormatter
from youtube_telegram_selfhosted.config import Config
from youtube_telegram_selfhosted.jobs import Choice, Jobs
from youtube_telegram_selfhosted.media import DownloadError, Media
from youtube_telegram_selfhosted.setup_bot import set_up
from youtube_telegram_selfhosted.texts import LANGUAGES, Texts

VIDEO = "abcdEFGH-_0"
LIST = "PL0123456789abcdefghijABCDEFGHIJ-_"
LONGEST_LIST = "RDCLAK5uy_" + "x" * 36
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO}"
LIST_URL = f"https://www.youtube.com/playlist?list={LIST}"

USER = {"id": 1, "is_bot": False, "first_name": "User"}
STRANGER = {"id": 666, "is_bot": False, "first_name": "Stranger"}
GROUP_ID = -100123
GROUP = {"id": GROUP_ID, "type": "supergroup", "title": "Group"}
OTHER_GROUP = {"id": -100456, "type": "supergroup", "title": "Other"}
BOT = {"id": 2, "is_bot": True, "first_name": "Bot", "username": "example_bot"}

ENGLISH = LANGUAGES["en"]
TEXTS = dataclasses.replace(
    ENGLISH,
    failed=ENGLISH.failed.format(size=47),
    summary_failed=ENGLISH.summary_failed.format(size=47),
)
SIZE = 47 * 1024**2
QUESTION = {
    "message_id": 5,
    "date": 1,
    "chat": {"id": 1, "type": "private"},
    "from": BOT,
    "text": "What shall I download?",
}
STOP_KEYBOARD = [[{"text": "⏹ Stop", "callback_data": "stop"}]]


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(jobs, "PAUSE", 0)


class FakeTelegram(BaseRequest):
    """Record the requests instead of sending them to Telegram."""

    read_timeout = 1

    def __init__(self):
        self.calls = []
        self.files = []
        self.errors = {}  # the errors to give, by endpoint

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, *args, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]

        if endpoint == "getMe":
            return 200, json.dumps({"ok": True, "result": BOT}).encode()

        self.calls.append((endpoint, request_data.parameters))

        if request_data.multipart_data:
            for name, file, _ in request_data.multipart_data.values():
                content = file if isinstance(file, bytes) else file.read()
                self.files.append((name, content))

        if self.errors.get(endpoint):
            error = self.errors[endpoint].pop(0)
            return error["error_code"], json.dumps({"ok": False, **error}).encode()

        result = {"name": "Old"} if endpoint == "getMyName" else True
        if endpoint.startswith("send"):
            chat = {"id": request_data.parameters["chat_id"], "type": "private"}
            result = {"message_id": 50 + len(self.calls), "date": 0, "chat": chat}

        return 200, json.dumps({"ok": True, "result": result}).encode()


class FakeDownloader:
    """Record the requests and give the answers that were set."""

    def __init__(self):
        self.calls = []
        self.ids = []
        self.broken = set()
        self.extension = ".mp3"
        self.gate = None  # if set, an event to wait for

    async def check(self):
        return None

    async def list_videos(self, request):
        self.calls.append(str(request))
        return self.ids[: request.limit]

    async def download(self, request, folder):
        self.calls.append(str(request))
        if self.gate:
            await self.gate.wait()
        if request.id in self.broken:
            raise DownloadError("broken")
        path = folder / f"media{self.extension}"
        path.write_bytes(b"content of " + request.id.encode())
        return path, Media(
            self.extension, path.stat().st_size, "A/B: \u202esong…", "Band", 60, 4, 3
        )


class World:
    """The bot, Telegram, the downloader and what users do."""

    def __init__(self, max_file_size=SIZE, **settings):
        self.telegram = FakeTelegram()
        self.downloader = FakeDownloader()
        config = Config(
            "2:TOKEN", frozenset({1, GROUP_ID}), **{"language": "en", **settings}
        )
        self.jobs = Jobs(config, self.downloader, max_file_size)
        self.bot = Bot(config, self.jobs)
        self.application = (
            Application.builder()
            .token("2:TOKEN")
            .request(self.telegram)
            .get_updates_request(FakeTelegram())
            .build()
        )
        self.bot.add_handlers(self.application)

    def pop(self):
        """Get the requests made to Telegram."""
        calls = list(self.telegram.calls)
        self.telegram.calls.clear()
        return calls

    async def update(self, **update):
        await self.application.process_update(
            Update.de_json({"update_id": 1, **update}, self.application.bot)
        )
        return self.pop()

    async def send(self, text, **kwargs):
        return await self.update(message=make_message(text, **kwargs))

    async def tap(self, data, message=QUESTION, user=USER):
        query = {"id": "1", "from": user, "chat_instance": "x", "data": data}
        if message:
            query["message"] = message
        return await self.update(callback_query=query)

    async def wait(self):
        """Wait for the downloads to end, then get the requests they made."""
        tasks = list(self.jobs.tasks.values())
        if tasks:
            await asyncio.wait(tasks, timeout=10)
        await asyncio.sleep(0)
        assert not self.jobs.tasks
        return self.pop()

    async def get(self, data, **kwargs):
        """Tap on a button to download, then get the requests that follow."""
        return await self.tap(data, **kwargs) + await self.wait()


def make_message(text, chat_type="private", user=USER, chat=None, **kwargs):
    entities = [
        {
            "type": "bot_command" if match[0].startswith("/") else "url",
            "offset": len(text[: match.start()].encode("utf-16-le")) // 2,
            "length": len(match[0]),
        }
        for match in re.finditer(r"^/\w+|\S+\.\S+/[^\s,]*", text)
    ]
    return {
        "message_id": 1,
        "date": 1,
        "chat": chat or {"id": user["id"], "type": chat_type},
        "from": user,
        "text": text,
        "entities": entities,
        **kwargs,
    }


def run(scenario, **settings):
    async def start():
        world = World(**settings)
        async with world.application:
            return await scenario(world)

    return asyncio.run(start())


def get_endpoints(calls):
    return [endpoint for endpoint, _ in calls]


def get_texts(calls):
    return [parameters["text"] for _, parameters in calls if "text" in parameters]


def get_buttons(parameters):
    return [
        [button["callback_data"] for button in row]
        for row in parameters.get("reply_markup", {}).get("inline_keyboard", [])
    ]


def make_error(code, description, **parameters):
    return {"error_code": code, "description": description, "parameters": parameters}


# Messages


@pytest.mark.parametrize(
    ("url", "settings", "buttons"),
    [
        (
            VIDEO_URL,
            {},
            [[f"get:audio:one:{VIDEO}", f"get:video:one:{VIDEO}"]],
        ),
        (
            LIST_URL,
            {},
            [[f"get:audio:list:{LIST}", f"get:video:list:{LIST}"]],
        ),
        (
            f"{VIDEO_URL}&list={LIST}",
            {},
            [
                [f"get:audio:one:{VIDEO}", f"get:video:one:{VIDEO}"],
                [f"get:audio:list:{LIST}", f"get:video:list:{LIST}"],
            ],
        ),
        (
            f"{VIDEO_URL}&list={LIST}",
            {"modes": ("audio",)},
            [[f"get:audio:one:{VIDEO}"], [f"get:audio:list:{LIST}"]],
        ),
        (
            f"youtu.be/{VIDEO}",
            {},
            [[f"get:audio:one:{VIDEO}", f"get:video:one:{VIDEO}"]],
        ),
    ],
)
def test_question(url, settings, buttons):
    async def scenario(world):
        ((endpoint, parameters),) = await world.send(url)
        assert endpoint == "sendMessage"
        assert get_buttons(parameters) == buttons
        assert parameters["reply_parameters"]["message_id"] == 1
        assert not world.downloader.calls

    run(scenario, **settings)


def test_buttons_fit():
    for mode in ("audio", "video"):
        choice = Choice(mode, True, LONGEST_LIST)
        assert Choice.parse(str(choice)) == choice
        assert len(str(choice)) <= 64


@pytest.mark.parametrize("mode", ["audio", "video"])
def test_there_is_no_question_without_choice(mode):
    async def scenario(world):
        calls = await world.send(VIDEO_URL) + await world.wait()
        assert calls[0][0] == "sendMessage"
        assert calls[0][1]["text"] == TEXTS.queued
        assert calls[-2][0] == ("sendAudio")
        assert calls[-1][0] == "deleteMessage"
        assert calls[-1][1]["message_id"] == 51
        assert world.downloader.calls[0].startswith(f"{mode} {VIDEO}")

    run(scenario, modes=(mode,))


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("hello", TEXTS.hint),
        ("https://example.com/watch?v=" + VIDEO, TEXTS.hint),
        ("/start", TEXTS.help.format(items=7)),
        ("/help", TEXTS.help.format(items=7)),
        ("/stop", TEXTS.nothing_to_stop),
        ("/unknown", None),
    ],
)
def test_answers(text, answer):
    async def scenario(world):
        assert get_texts(await world.send(text)) == ([answer] if answer else [])

    run(scenario, max_playlist_items=7)


def test_many_links():
    async def scenario(world):
        urls = [f"https://youtu.be/{n:011}" for n in range(12)]
        texts = get_texts(await world.send("\n".join([*urls[:1], *urls])))
        assert texts == [TEXTS.question] * 10 + [TEXTS.too_many_links.format(max=10)]

    run(scenario)


def test_links_in_captions_and_texts():
    async def scenario(world):
        entity = {"type": "text_link", "offset": 0, "length": 4, "url": VIDEO_URL}
        message = make_message("link")
        for text, entities in (("text", "entities"), ("caption", "caption_entities")):
            message = {
                k: v for k, v in message.items() if k not in ("text", "entities")
            }
            calls = await world.update(
                message={**message, text: "link", entities: [entity]}
            )
            assert get_texts(calls) == [TEXTS.question]

    run(scenario)


# Downloads


@pytest.mark.parametrize(
    ("mode", "extension", "endpoint", "field"),
    [
        ("audio", ".mp3", "sendAudio", "audio"),
        ("video", ".mp4", "sendVideo", "video"),
        ("video", ".webm", "sendDocument", "document"),
    ],
)
def test_download(mode, extension, endpoint, field):
    async def scenario(world):
        world.downloader.extension = extension
        calls = await world.get(f"get:{mode}:one:{VIDEO}")
        assert get_endpoints(calls) == [
            "answerCallbackQuery",
            "editMessageText",
            endpoint,
            "deleteMessage",
        ]
        assert calls[1][1]["reply_markup"]["inline_keyboard"] == STOP_KEYBOARD
        parameters = calls[2][1]
        assert parameters["chat_id"] == 1
        assert not parameters.get("disable_notification")
        assert "reply_parameters" not in parameters
        if endpoint != "sendDocument":
            assert parameters["duration"] == 60
        # The name of the file has nothing strange in it.
        ((name, content),) = world.telegram.files
        assert name == f"A B song{extension}"
        assert content == b"content of " + VIDEO.encode()
        height = 360 if mode == "video" else 0
        assert world.downloader.calls == [f"{mode} {VIDEO} {height} {SIZE}"]

    run(scenario, max_video_height=360)


def test_file_that_telegram_cannot_play():
    async def scenario(world):
        world.telegram.errors["sendAudio"] = [make_error(400, "Bad Request: codec")]
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert get_endpoints(calls)[2:] == [
            "sendAudio",
            "sendDocument",
            "deleteMessage",
        ]
        assert len(world.telegram.files) == 2
        assert world.telegram.files[0] == world.telegram.files[1]

    run(scenario)


def test_flood():
    async def scenario(world):
        error = make_error(429, "Too Many Requests", retry_after=1)
        world.telegram.errors["sendAudio"] = [error]
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert get_endpoints(calls)[2:] == ["sendAudio", "sendAudio", "deleteMessage"]
        assert [content for _, content in world.telegram.files] == [
            b"content of " + VIDEO.encode()
        ] * 2

        error = make_error(429, "Too Many Requests", retry_after=9999)
        world.telegram.errors["sendAudio"] = [error]
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert get_texts(calls)[-1] == TEXTS.failed

    run(scenario)


def test_failed_download():
    async def scenario(world):
        world.downloader.broken = {VIDEO}
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert get_endpoints(calls)[2:] == ["deleteMessage", "sendMessage"]
        assert get_texts(calls)[-1] == TEXTS.failed

    run(scenario)


def test_unexpected_error():
    async def scenario(world):
        async def download(request, folder):
            raise RuntimeError("a title")

        world.downloader.download = download
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert get_texts(calls)[-1] == TEXTS.failed

    run(scenario)


def test_playlist():
    async def scenario(world):
        ids = [f"{n:011}" for n in range(5)]
        world.downloader.ids = [ids[0], *ids]
        world.downloader.broken = {ids[1]}
        calls = await world.get(f"get:audio:list:{LIST}")
        # There is one more item than the limit, and one is there twice.
        assert world.downloader.calls == [
            f"list {LIST} 5 {SIZE}",
            *(f"audio {id_} 0 {SIZE}" for id_ in ids[:3]),
        ]
        sent = [parameters for endpoint, parameters in calls if endpoint == "sendAudio"]
        assert len(sent) == 2
        assert all(parameters["disable_notification"] for parameters in sent)
        assert get_texts(calls) == [
            TEXTS.reading_playlist,
            *(TEXTS.downloading_item.format(number=n, total=3) for n in (1, 2, 3)),
            "\n".join(
                [
                    TEXTS.summary.format(sent=2, total=3),
                    TEXTS.summary_cut.format(items=4),
                    TEXTS.summary_failed,
                    f"https://youtu.be/{ids[1]}",
                ]
            ),
        ]

    run(scenario, max_playlist_items=4)


def test_playlist_that_cannot_be_read():
    async def scenario(world):
        calls = await world.get(f"get:audio:list:{LIST}")
        assert get_texts(calls)[-1] == TEXTS.unreadable_playlist

    run(scenario)


def test_playlist_that_fails():
    async def scenario(world):
        world.downloader.ids = [f"{n:011}" for n in range(40)]
        world.downloader.broken = set(world.downloader.ids[1:])
        calls = await world.get(f"get:audio:list:{LIST}")
        assert len(world.downloader.calls) == 1 + 1 + 10
        text = get_texts(calls)[-1]
        assert TEXTS.summary.format(sent=1, total=40) in text
        assert TEXTS.summary_blocked.format(max=10) in text
        assert text.count("https://youtu.be/") == 10

    run(scenario)


def test_long_summary():
    async def scenario(world):
        world.downloader.ids = ids = [f"{n:011}" for n in range(500)]
        world.downloader.broken = {id_ for n, id_ in enumerate(ids) if n % 10}
        calls = await world.get(f"get:audio:list:{LIST}")
        text = get_texts(calls)[-1]
        assert text.count("https://youtu.be/") == 20
        assert TEXTS.summary_more.format(count=430) in text
        assert len(text) < 4096

    run(scenario, max_playlist_items=500)


def test_large_files():
    async def scenario(world):
        world.downloader.broken = {VIDEO}
        calls = await world.get(f"get:video:one:{VIDEO}")
        assert world.downloader.calls == [f"video {VIDEO} 720 {500 * 1024**2}"]
        assert "500 MiB" in get_texts(calls)[-1]

    run(scenario, max_file_size=500 * 1024**2)


def test_timeouts():
    assert jobs.get_upload_timeout(SIZE) == jobs.UPLOAD_TIMEOUT
    assert jobs.get_upload_timeout(1) == jobs.UPLOAD_TIMEOUT
    assert jobs.get_upload_timeout(547 * 1024**2) == jobs.UPLOAD_TIMEOUT + 2000


# Stopping


@pytest.mark.parametrize("how", ["/stop", "stop"])
def test_stop(how):
    async def scenario(world):
        world.downloader.gate = asyncio.Event()
        await world.tap(f"get:audio:one:{VIDEO}")
        await asyncio.sleep(0.01)
        world.pop()
        calls = await (world.send(how) if how == "/stop" else world.tap(how))
        # Stopping it twice makes no difference.
        calls += await world.send("/stop")
        calls += await world.wait()
        assert get_texts(calls) == [TEXTS.stopped.format(sent=0)]
        assert "deleteMessage" in get_endpoints(calls)
        assert not world.telegram.files

    run(scenario)


def test_stop_playlist():
    async def scenario(world):
        world.downloader.ids = [f"{n:011}" for n in range(9)]
        calls = await world.tap(f"get:audio:list:{LIST}")
        while len(world.telegram.files) < 2:
            await asyncio.sleep(0)
        await world.send("/stop")
        calls = await world.wait()
        assert get_texts(calls)[-1] == TEXTS.stopped.format(sent=2)

    run(scenario)


def test_stop_after_restart():
    async def scenario(world):
        calls = await world.tap("stop")
        assert get_texts(calls) == [TEXTS.nothing_to_stop] * 2
        assert get_endpoints(calls) == ["answerCallbackQuery", "editMessageText"]

    run(scenario)


def test_shutdown():
    async def scenario(world):
        world.downloader.gate = asyncio.Event()
        await world.tap(f"get:audio:one:{VIDEO}")
        await asyncio.sleep(0.01)
        await world.bot.post_stop(world.application)
        assert get_texts(await world.wait())[-1] == TEXTS.stopped.format(sent=0)

    run(scenario)


def test_many_downloads():
    async def scenario(world):
        world.downloader.gate = asyncio.Event()
        data = f"get:audio:one:{VIDEO}"
        for n in range(10):
            await world.tap(data, message={**QUESTION, "message_id": n})
        await asyncio.sleep(0.01)
        # Only some of them are downloaded at the same time.
        assert len(world.downloader.calls) == jobs.MAX_DOWNLOADS
        world.pop()

        assert get_texts(
            await world.tap(data, message={**QUESTION, "message_id": 3})
        ) == [TEXTS.already_started]
        assert get_texts(
            await world.tap(data, message={**QUESTION, "message_id": 99})
        ) == [TEXTS.too_many_downloads]

        world.downloader.gate.set()
        await world.wait()
        assert len(world.telegram.files) == 10

    run(scenario)


# Who may use the bot


@pytest.mark.parametrize("text", ["/start", "/stop", VIDEO_URL, "hello"])
@pytest.mark.parametrize(
    "kwargs",
    [
        {"user": STRANGER},
        {"chat": GROUP},
        {"chat": OTHER_GROUP},
        {"chat": GROUP, "user": STRANGER},
    ],
)
def test_strangers_and_groups_get_no_answer(text, kwargs):
    async def scenario(world):
        assert await world.send(text, **kwargs) == []
        assert not world.jobs.tasks

    run(scenario)


@pytest.mark.parametrize("data", [f"get:audio:one:{VIDEO}", "stop", "x"])
@pytest.mark.parametrize(
    ("chat", "user", "allow_groups"),
    [
        (QUESTION["chat"], STRANGER, False),
        (None, STRANGER, True),
        (GROUP, USER, False),
        (GROUP, STRANGER, False),
        (OTHER_GROUP, STRANGER, True),
    ],
)
def test_taps_can_be_forged(data, chat, user, allow_groups):
    async def scenario(world):
        message = {**QUESTION, "chat": chat} if chat else None
        assert await world.tap(data, message=message, user=user) == []
        assert not world.jobs.tasks

    run(scenario, allow_groups=allow_groups)


@pytest.mark.parametrize(
    "data",
    [
        "",
        "x",
        "get",
        "get:audio:one:",
        "get:audio:one:../../etc/pw",
        f"get:audio:list:{VIDEO}",
        f"get:audio:one:{LIST}",
        f"get:list:one:{VIDEO}",
        f"get:audio:one:{VIDEO}:x",
        f"get:video:one:{VIDEO}",  # It is not enabled.
        "get:audio:list:RDabcdefghijklmn",
    ],
)
def test_wrong_data(data):
    async def scenario(world):
        ((endpoint, parameters),) = await world.tap(data)
        assert endpoint == "answerCallbackQuery"
        assert parameters["text"] == TEXTS.expired
        assert not world.jobs.tasks

    run(scenario, modes=("audio",))


def test_inaccessible_message():
    async def scenario(world):
        message = {"message_id": 5, "date": 0, "chat": QUESTION["chat"]}
        calls = await world.tap(f"get:audio:one:{VIDEO}", message=message)
        assert get_texts(calls) == [TEXTS.expired]

    run(scenario)


def test_old_tap():
    async def scenario(world):
        error = make_error(400, "Bad Request: query is too old")
        world.telegram.errors["answerCallbackQuery"] = [error]
        calls = await world.get(f"get:audio:one:{VIDEO}")
        assert "sendAudio" in get_endpoints(calls)

    run(scenario)


@pytest.mark.parametrize(
    ("chat", "user", "is_served"),
    [
        (GROUP, USER, True),
        (GROUP, STRANGER, True),
        (OTHER_GROUP, USER, True),
        (OTHER_GROUP, STRANGER, False),
    ],
)
def test_groups(chat, user, is_served):
    async def scenario(world):
        calls = await world.send(VIDEO_URL, chat=chat, user=user)
        assert bool(calls) is is_served
        # Other messages are not for the bot.
        assert await world.send("hello", chat=chat, user=user) == []
        message = {**QUESTION, "chat": chat}
        calls = await world.get(f"get:audio:one:{VIDEO}", message=message, user=user)
        assert ("sendAudio" in get_endpoints(calls)) is is_served

    run(scenario, allow_groups=True)


def test_replying_to_strangers():
    async def scenario(world):
        (text,) = get_texts(await world.send("/start", user=STRANGER))
        assert "<code>666</code>" in text
        assert await world.send(VIDEO_URL, user=STRANGER) == []
        assert await world.send("/start", user=STRANGER, chat=GROUP) == []
        (text,) = get_texts(await world.send("/start"))
        assert "666" not in text

    run(scenario, reply_to_strangers=True)


def test_edited_messages_are_ignored():
    async def scenario(world):
        message = {**make_message(VIDEO_URL), "edit_date": 2}
        assert await world.update(edited_message=message) == []

    run(scenario)


# Everything else


def test_languages():
    for texts in LANGUAGES.values():
        assert isinstance(texts, Texts)
        for name, english in vars(ENGLISH).items():
            fields = re.findall(r"\{\w*\}", getattr(texts, name))
            assert sorted(fields) == sorted(re.findall(r"\{\w*\}", english)), name

    async def scenario(world):
        assert get_texts(await world.send(VIDEO_URL)) == ["Cosa scarico?"]

    run(scenario, language="it")


def test_warnings(caplog):
    async def scenario(world):
        async def check():
            return "no reason"

        world.downloader.check = check
        await world.bot.post_init(world.application)

    run(scenario)
    assert "ALLOW_GROUPS" in caplog.text
    assert "no reason" in caplog.text


def test_links_are_not_logged(caplog):
    caplog.set_level(logging.DEBUG, logger="youtube-telegram-selfhosted")

    async def scenario(world):
        world.downloader.broken = {VIDEO}
        await world.send(VIDEO_URL)
        await world.get(f"get:audio:one:{VIDEO}")

    run(scenario)
    assert "broken" in caplog.text
    assert VIDEO not in caplog.text


def test_token_is_not_logged():
    formatter = RedactingFormatter("%(message)s", "1:SECRET")
    record = logging.makeLogRecord({"msg": "https://x/bot1:SECRET/getMe"})
    assert formatter.format(record) == "https://x/bot<token>/getMe"

    try:
        raise ValueError("1:SECRET")
    except ValueError as error:
        record.exc_info = (ValueError, error, error.__traceback__)
    assert "SECRET" not in formatter.format(record)


def test_rejected_token(monkeypatch):
    def run_polling(*args, **kwargs):
        raise InvalidToken("1:SECRET")

    monkeypatch.setattr(Application, "run_polling", run_polling)
    monkeypatch.setattr("sys.argv", ["bot", "-t", "1:SECRET", "-u", "7"])
    with pytest.raises(SystemExit) as error:
        bot_module.main()
    assert "SECRET" not in str(error.value)


def set_up_with(errors=None, **settings):
    request = FakeTelegram()
    request.errors = errors or {}

    async def start():
        config = Config(
            "2:TOKEN",
            frozenset({1, GROUP_ID}),
            setup_bot=True,
            **{"language": "en", **settings},
        )
        async with telegram.Bot(
            "2:TOKEN", request=request, get_updates_request=FakeTelegram()
        ) as bot:
            return await set_up(bot, config)

    return asyncio.run(start()), request.calls


def test_setup(tmp_path):
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"\xff\xd8\xff...")

    is_successful, calls = set_up_with(
        bot_name="New",
        bot_photo=str(photo),
        allow_groups=True,
        read_group_messages=True,
    )
    assert is_successful
    assert get_endpoints(calls) == [
        "setMySettings",
        "deleteMyCommands",
        "setMyCommands",
        "setMyCommands",
        "getMyName",
        "setMyName",
        "setMyProfilePhoto",
    ]
    assert calls[0][1] == {
        "can_join_groups": True,
        "can_read_all_group_messages": True,
    }
    assert [c["command"] for c in calls[2][1]["commands"]] == ["stop", "help"]


def test_setup_by_default():
    is_successful, calls = set_up_with()
    assert is_successful
    # The group is ignored.
    assert get_endpoints(calls) == [
        "setMySettings",
        "deleteMyCommands",
        "setMyCommands",
    ]
    assert not any(calls[0][1].values())


def test_setup_with_errors(tmp_path):
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"\x89PNG")
    errors = {"setMySettings": [make_error(400, "Bad Request: no")]}

    is_successful, calls = set_up_with(errors, bot_name="Old", bot_photo=str(photo))
    assert not is_successful
    # The name is the same, and the photo is not a JPEG.
    assert get_endpoints(calls)[-1] == "getMyName"
