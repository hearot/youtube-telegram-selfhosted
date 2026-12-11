"""Check which server of Telegram is chosen."""

import asyncio
import typing

import pytest
import telegram
from telegram.error import Forbidden, InvalidToken, NetworkError

from youtube_telegram_selfhosted import api as api_module
from youtube_telegram_selfhosted.api import OFFICIAL, choose_api
from youtube_telegram_selfhosted.config import Config

URL = "http://server:8081"
SIZE = 500 * 1024**2


class World:
    """The two servers, and what happens to them as time goes by."""

    def __init__(self, reachable_after=0.0, accepted_after=0.0, known_after=0.0):
        self.reachable_after = reachable_after  # in seconds
        self.accepted_after = accepted_after  # by the official server
        self.known_after = known_after  # by the other one
        self.time = 0.0
        self.events = []

    async def is_reachable(self, url):
        assert url == URL
        return self.time >= self.reachable_after

    async def log_out(self, token):
        assert token == "2:TOKEN"
        self.events.append("log out")

    async def is_accepted(self, token, api=OFFICIAL):
        if api is OFFICIAL:
            return self.time >= self.accepted_after

        assert api.url == URL
        return self.time >= self.known_after

    async def sleep(self, seconds):
        self.time += seconds

    def choose(self, **settings):
        config = Config("2:TOKEN", frozenset({1}), **settings)
        return asyncio.run(
            choose_api(
                config,
                is_reachable=self.is_reachable,
                log_out=self.log_out,
                is_accepted=self.is_accepted,
                sleep=self.sleep,
            )
        )


def test_official_server():
    world = World(reachable_after=float("inf"))
    api = world.choose()
    assert api is OFFICIAL
    assert api.base_url == "https://api.telegram.org/bot"
    assert api.base_file_url == "https://api.telegram.org/file/bot"
    assert api.max_file_size == 47 * 1024**2
    assert (world.time, world.events) == (0, [])


@pytest.mark.parametrize("delay", [0, 30])
def test_own_server(delay):
    world = World(reachable_after=delay)
    api = world.choose(api_url=URL, max_file_size=SIZE)
    assert (api.base_url, api.base_file_url) == (f"{URL}/bot", f"{URL}/file/bot")
    assert (api.max_file_size, api.is_official) == (SIZE, False)
    # The bot leaves the official server only once the other one is there.
    assert world.events == ["log out"]
    assert world.time == delay


def test_fallback():
    world = World(reachable_after=float("inf"))
    api = world.choose(api_url=URL, max_file_size=SIZE)
    assert api is OFFICIAL
    assert world.events == []
    assert world.time == 60


def test_fallback_right_after_logging_out():
    # The official server refuses the bot for ten minutes, then the other one is back.
    world = World(reachable_after=400, accepted_after=600)
    api = world.choose(api_url=URL, max_file_size=SIZE)
    assert not api.is_official
    assert 400 <= world.time < 500

    world = World(reachable_after=float("inf"), accepted_after=600)
    assert world.choose(api_url=URL, max_file_size=SIZE) is OFFICIAL
    assert 600 <= world.time < 700


def test_refusal():
    # A server with wrong credentials answers, but does not know the bot.
    world = World(known_after=float("inf"), accepted_after=600)
    assert world.choose(api_url=URL, max_file_size=SIZE) is OFFICIAL
    assert 600 <= world.time < 700
    assert world.events == ["log out"]

    world = World(known_after=100)
    api = world.choose(api_url=URL, max_file_size=SIZE, api_fallback=False)
    assert not api.is_official
    assert 100 <= world.time < 200
    assert world.events == ["log out"]


def test_no_fallback():
    world = World(reachable_after=1000)
    api = world.choose(api_url=URL, max_file_size=SIZE, api_fallback=False)
    assert not api.is_official
    assert world.time >= 1000


class FakeBot:
    """A bot whose requests have the outcome that was set."""

    error = None
    calls: typing.ClassVar = []

    def __init__(self, token, base_url, base_file_url):
        assert base_url == "https://api.telegram.org/bot"

    async def __aenter__(self):
        FakeBot.calls.append("getMe")
        if FakeBot.error:
            raise FakeBot.error
        return self

    async def __aexit__(self, *_):
        pass

    async def log_out(self):
        FakeBot.calls.append("logOut")


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr(api_module, "Bot", FakeBot)
    FakeBot.error, FakeBot.calls = None, []
    return FakeBot


def test_requests_to_the_official_server(bot):
    asyncio.run(api_module.log_out("2:TOKEN"))
    assert bot.calls == ["getMe", "logOut"]
    assert asyncio.run(api_module.is_accepted("2:TOKEN"))

    # It has already logged out.
    for bot.error in (InvalidToken("no"), Forbidden("no")):
        bot.calls.clear()
        asyncio.run(api_module.log_out("2:TOKEN"))
        assert bot.calls == ["getMe"]
        assert not asyncio.run(api_module.is_accepted("2:TOKEN"))

    bot.error = NetworkError("no")
    assert asyncio.run(api_module.is_accepted("2:TOKEN"))


def test_reachability():
    async def start():
        async def handle(reader, writer):
            await reader.readline()
            writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            # Any answer means that the server is there.
            assert await api_module.is_reachable(f"http://127.0.0.1:{port}")
        assert not await api_module.is_reachable(f"http://127.0.0.1:{port}")

    asyncio.run(start())


def test_bot_of_a_server():
    api = api_module.Api(URL, SIZE, is_official=False)
    bot = api.make_bot("2:TOKEN")
    assert isinstance(bot, telegram.Bot)
    assert bot.base_url == f"{URL}/bot2:TOKEN"
    assert bot.base_file_url == f"{URL}/file/bot2:TOKEN"
