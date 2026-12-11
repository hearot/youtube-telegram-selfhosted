<div align="center">

<img src="./assets/logo.svg" alt="" width="128" height="128">

<h1>youtube-telegram-selfhosted</h1>

**A Telegram bot that downloads videos, music and playlists from YouTube.**

[![CI](https://img.shields.io/github/actions/workflow/status/hearot/youtube-telegram-selfhosted/ci.yml?branch=master&style=flat-square&label=CI)](https://github.com/hearot/youtube-telegram-selfhosted/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-3aa99f?style=flat-square)](./LICENSE)

[Usage](#-usage) · [Self-hosting](#-self-hosting) · [Configuration](#%EF%B8%8F-configuration) · [Development](#%EF%B8%8F-development)

</div>

Send a link from YouTube or YouTube Music to the bot, choose between music and video, and get the file in the chat. Only the people you choose can use it.

| You send | You get |
| --- | --- |
| A video | A question: 🎵 an MP3, or 🎬 an MP4? |
| A playlist | The same question, for the whole playlist |
| A video opened from a playlist | The question for the video, and the one for the playlist |

## ✨ Usage

- **Download**: send up to 10 links in a message, then tap on what you want.
- **Stop**: tap **⏹ Stop** while a download is going on, or send `/stop` to stop all the ones of the chat.

Some limits apply:

- **Files are at most 47 MiB**, since bots cannot send more than 50 MB, unless you run a [server of Telegram](#large-files) along with the bot: then, they are at most 500 MiB, or as much as you set. Videos are sent in the best resolution that fits, while the ones that do not fit in any are not sent.
- **Playlists are cut** after 150 items, which can be [changed](#%EF%B8%8F-configuration). Mixes and personal playlists, such as your liked videos, cannot be downloaded.
- **Two files at a time** are downloaded: the other ones wait for their turn.

The bot keeps no history and no files. If you restart it, the downloads stop.

## 🚀 Self-hosting

First of all, you need a bot:

1. Create it by sending `/newbot` to [@BotFather](https://t.me/BotFather) and following the instructions to get a **token**.
2. Find the **Telegram IDs** of the people that may use it. If you do not know yours, your own bot can tell you: run it with `ALLOWED_USERS` set to `1` and `REPLY_TO_STRANGERS` set to `true`, then send `/start` to it. Once you have set your ID, set `REPLY_TO_STRANGERS` back to `false` and restart the bot.

Then run it in one of the following ways. The bot uses long polling, so it needs no domain and no open ports.

Run **one instance per token**: Telegram rejects concurrent polling.

> [!IMPORTANT]
> YouTube often asks the addresses of data centers to sign in, so that downloads may fail on a rented server: run the bot at home.

### Docker Compose

```sh
git clone https://github.com/hearot/youtube-telegram-selfhosted.git
cd youtube-telegram-selfhosted
cp .env.example .env  # Then, set BOT_TOKEN and ALLOWED_USERS in .env
docker compose up -d
```

There are three containers: `telegram-bot-api`, which only works if you want [large files](#large-files), `bot`, which talks to Telegram, and `downloader`, which runs [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org) and [Deno](https://deno.com) on what comes from YouTube and does not know the token of the bot. They talk through a socket.

Read the logs using `docker compose logs -f`. To update the bot:

```sh
git pull
docker compose build --pull
docker compose up -d
```

### NixOS

The module runs the bot as a sandboxed systemd service. Each file is downloaded by another service, which has a user of its own and does not know the token of the bot.

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    youtube-telegram-selfhosted.url = "github:hearot/youtube-telegram-selfhosted";
  };

  outputs = { nixpkgs, youtube-telegram-selfhosted, ... }: {
    nixosConfigurations.my-host = nixpkgs.lib.nixosSystem {
      modules = [
        ./configuration.nix
        youtube-telegram-selfhosted.nixosModules.default
        {
          services.youtube-telegram-selfhosted = {
            enable = true;
            tokenFile = "/var/lib/secrets/youtube-telegram-selfhosted-token";
            allowedUsersFile = "/var/lib/secrets/youtube-telegram-selfhosted-users";
          };
        }
      ];
    };
  };
}
```

The token file contains nothing but the token, and the other one contains the Telegram IDs. Both may be readable by root only. Keep them strings: a file in the Nix store would be readable by everyone. Secrets managed by [sops-nix](https://github.com/Mic92/sops-nix) or [agenix](https://github.com/ryantm/agenix) work, too.

### Python

Python 3.11 or later and [FFmpeg](https://ffmpeg.org) are required.

```sh
git clone https://github.com/hearot/youtube-telegram-selfhosted.git
cd youtube-telegram-selfhosted
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m youtube_telegram_selfhosted --token "your token" --allowed-users "your ID"
```

This way, the bot downloads by itself: yt-dlp is not given the token, but nothing else keeps it away from what your user can read.

### Large files

Bots talk to the Bot API server of Telegram, which does not take files larger than 50 MB. Telegram publishes [its program](https://github.com/tdlib/telegram-bot-api), though, and a bot that uses a server of its own may send files up to 2000 MB.

With Docker Compose, the server is already there: it is the image of [telegram-bot-api-selfhosted](https://github.com/hearot/telegram-bot-api-selfhosted), pinned by its digest. It only needs to be told who you are:

1. Sign in to [my.telegram.org](https://my.telegram.org), open **API development tools** and create an application: its name does not matter. You get an **api_id** and an **api_hash**.
2. Set them as `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` in `.env`.
3. Run `docker compose up -d`.

If they are not set, the server stays idle and the bot uses the official one, with its limit.

> [!WARNING]
> The api_id and the api_hash belong to your Telegram account: keep them as secret as the token. Only the container of the server is given them.

What changes with a server of your own:

- **Files are at most 500 MiB**, or what you set as `MAX_FILE_SIZE`, up to 2000. Videos are sent in a better resolution, when it fits.
- **Files are kept on the disk** while they are downloaded and sent, in the volumes of Docker. Two downloads at a time may need eight times the size of the largest file: 4 GB, by default.
- **Uploads take time**: at 20 Mbit/s, 500 MiB take more than three minutes.
- **The bot leaves the official server** by itself when it starts. From then on, and for ten minutes, the official server refuses it.

If the server does not answer within a minute when the bot starts, or refuses the bot (as it does with a wrong `TELEGRAM_API_ID` or `TELEGRAM_API_HASH`: it starts all the same), the bot uses the official one, with its limit, until it is restarted. Set `TELEGRAM_API_FALLBACK` to `false` to have it wait instead. To go back to the official server for good, empty the two values and run `docker compose up -d`: the bot may have to wait up to ten minutes, which it does by itself.

The server does not depend on the bot: other bots on the same machine may use it, by joining the Docker network `telegram-bot-api` and talking to `http://telegram-bot-api:8081` instead of `https://api.telegram.org`. To run it on its own, without this bot, use [its repository](https://github.com/hearot/telegram-bot-api-selfhosted). No port is published: whoever reaches the server only needs the token of a bot to use it.

Without Docker, run `telegram-bot-api --local` on your own, then set `TELEGRAM_API_URL` (on NixOS, `apiUrl`) to its address, such as `http://127.0.0.1:8081`.

To update the server, change the tag and the digest of the image in `docker-compose.yml` to those of a newer release of [its repository](https://github.com/hearot/telegram-bot-api-selfhosted), then run `docker compose up -d`.

### When downloads stop working

YouTube changes often, and only a recent yt-dlp can keep up. If downloads fail, [update the pinned one](#%EF%B8%8F-development), then the bot.

## ⚙️ Configuration

| Option | Environment variable | Value |
| --- | --- | --- |
| `-t`, `--token` | `BOT_TOKEN` | The token of the bot |
| `-f`, `--token-file` | `BOT_TOKEN_FILE` | A file containing the token |
| `-u`, `--allowed-users` | `ALLOWED_USERS` | The Telegram IDs of the users, and of the groups, that may use the bot, separated by commas or spaces |
| `-U`, `--allowed-users-file` | `ALLOWED_USERS_FILE` | A file containing the IDs, where comments start with `#` |
| `-l`, `--language` | `BOT_LANGUAGE` | The language of the bot: `it` or `en` (by default, `it`) |
| `--modes` | `BOT_MODES` | What the bot sends: `audio`, `video`, or `both` to let users choose (by default, `both`). With one only, downloads of single videos start without asking |
| `--max-playlist-items` | `MAX_PLAYLIST_ITEMS` | How many items of a playlist are sent: from 1 to 500 (by default, 150) |
| `--max-video-height` | `MAX_VIDEO_HEIGHT` | The best resolution of the videos, such as `480` or `1080`: from 144 to 2160 (by default, 720) |
| `--api-url` | `TELEGRAM_API_URL` | The URL of a Telegram Bot API server of your own, for [large files](#large-files). By default, the official one is used. Docker Compose sets it on its own, if `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` are set |
| `--max-file-size` | `MAX_FILE_SIZE` | With a server of your own, the size in MiB of the largest file that is sent: from 1 to 2000 (by default, 500). With the official one, it is always 47 |
| `--api-fallback` | `TELEGRAM_API_FALLBACK` | With a server of your own, whether to use the official one if that one does not answer when the bot starts: `true` or `false` (by default, `true`) |
| `--downloader-socket` | `DOWNLOADER_SOCKET` | The Unix socket of the downloader. By default, the bot downloads by itself. Docker Compose and NixOS set it on their own |
| `--reply-to-strangers` | `REPLY_TO_STRANGERS` | Whether users that are not allowed are told their ID, in private, when they send `/start`: `true` or `false` (by default, `false`: they get no answer, as if the bot were unused) |
| `--allow-groups` | `ALLOW_GROUPS` | Whether the bot works in [groups](#groups): `true` or `false` (by default, `false`) |
| `--read-group-messages` | `READ_GROUP_MESSAGES` | Whether the bot sees all the messages in groups: `true` or `false` (by default, `false`) |
| `--bot-name` | `BOT_NAME` | The name of the bot. If it is empty or `false`, as by default, the name is not changed |
| `--bot-photo` | `BOT_PHOTO` | The path of a JPEG image for the bot, such as `youtube_telegram_selfhosted/logo.jpg`. If it is empty or `false`, as by default, the photo is not changed |
| `--setup-bot` | | Set up the bot on Telegram, then exit: see [below](#setting-up-the-bot-on-telegram) |

Command-line options take precedence over environment variables, and values take precedence over files. Other users of the same machine can see command-line options, so prefer the variables or a file on a shared server.

### Setting up the bot on Telegram

There is no need to use @BotFather to customize the bot:

```sh
docker compose run --rm bot --setup-bot           # With Docker Compose
python -m youtube_telegram_selfhosted --setup-bot # With Python
```

This updates the name of the bot and its photo, if they are set, whether it can be added to groups and the list of commands, then it exits. Telegram remembers them, so run it again only after changing the configuration or updating the bot. It can be run while the bot is running.

Only the allowed users and groups see the list of commands, and only if they have already started the bot, or added it.

### Groups

By default, the bot does not work in groups. To change it, set `ALLOW_GROUPS` to `true`, set up the bot as above and restart it. Then:

- If the ID of a group is in `ALLOWED_USERS`, **everyone in the group** may use the bot there.
- In the other groups, only the users in `ALLOWED_USERS` may.

The ID of a group is negative. If the link to one of its messages is `https://t.me/c/1234567890/5`, its ID is `-1001234567890`.

By default, Telegram only shows bots the commands and the replies to their messages, not the links sent to the group. To let the bot see them, either make it an administrator of the group, or set `READ_GROUP_MESSAGES` to `true`, set up the bot again, then remove it from the group and add it back.

## 🛠️ Development

With Nix, `nix develop` opens a shell with all the tools, and `nix flake check` builds the bot, runs its tests and tries the NixOS module in a virtual machine. Otherwise, after the Python setup above:

```sh
pip install --group dev  # Requires pip 25.1 or later
pytest
ruff check .
ruff format .
```

The tests use neither Telegram nor YouTube. The ones of the downloader do not run on Windows.

Dependencies, including yt-dlp and Deno, are declared in `pyproject.toml` and pinned, along with their hashes, in `requirements.txt`. To update them, use [uv](https://docs.astral.sh/uv/):

```sh
uv pip compile --universal --generate-hashes --python-version 3.11 --upgrade pyproject.toml -o requirements.txt
```

The Nix package takes the dependencies from nixpkgs: update them using `nix flake update`.

## 📄 License

Released under the [MIT License](./LICENSE). This project is not affiliated with YouTube or Telegram: their names are trademarks of their owners, and are here only to say what the bot works with.

---

<sub>For personal archiving only. Comply with YouTube's Terms of Service and applicable copyright laws.</sub>
