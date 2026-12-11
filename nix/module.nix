self:
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.youtube-telegram-selfhosted;

  name = "youtube-telegram-selfhosted";
  downloader = "${name}-downloader";
  socket = "/run/${downloader}.sock";
  # It cannot be the name of a service, which is the one of its dynamic user.
  group = "youtube-telegram-downloader";

  # In mebibytes. Only a server of one's own takes files larger than 47 MiB.
  maxFileSize = if cfg.apiUrl == null then 47 else cfg.maxFileSize;

  # What both the services are allowed to do.
  sandbox = {
    DynamicUser = true;
    CapabilityBoundingSet = "";
    LockPersonality = true;
    NoNewPrivileges = true;
    PrivateDevices = true;
    PrivateUsers = true;
    ProtectClock = true;
    ProtectControlGroups = true;
    ProtectHome = true;
    ProtectHostname = true;
    ProtectKernelLogs = true;
    ProtectKernelModules = true;
    ProtectKernelTunables = true;
    ProtectProc = "invisible";
    ProtectSystem = "strict";
    RestrictNamespaces = true;
    RestrictRealtime = true;
    SystemCallArchitectures = "native";
    SystemCallFilter = [
      "@system-service"
      "~@privileged"
      "@pkey" # Deno needs it.
    ];
    SystemCallErrorNumber = "EPERM";
    UMask = "0077";
  };
in
{
  options.services.youtube-telegram-selfhosted = {
    enable = lib.mkEnableOption "youtube-telegram-selfhosted, a Telegram bot that downloads from YouTube";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalMD "the `default` package of this flake";
      description = "The youtube-telegram-selfhosted package to use.";
    };

    tokenFile = lib.mkOption {
      type = lib.types.externalPath;
      example = "/run/secrets/youtube-telegram-selfhosted-token";
      description = ''
        File containing the Telegram bot token. It is read by systemd, so that
        it may be readable by root only, and must not be in the Nix store.
      '';
    };

    allowedUsersFile = lib.mkOption {
      type = lib.types.externalPath;
      example = "/run/secrets/youtube-telegram-selfhosted-users";
      description = ''
        File containing the numeric Telegram IDs of the users that may use the
        bot, separated by commas, spaces or new lines. Comments start with `#`.
        It is read by systemd, like the one of the token.
      '';
    };

    language = lib.mkOption {
      type = lib.types.enum [
        "it"
        "en"
      ];
      default = "it";
      description = "Language of the bot.";
    };

    modes = lib.mkOption {
      type = lib.types.enum [
        "both"
        "audio"
        "video"
      ];
      default = "both";
      description = ''
        Whether the bot sends music (`audio`), videos (`video`) or lets users
        choose (`both`).
      '';
    };

    maxPlaylistItems = lib.mkOption {
      type = lib.types.ints.between 1 500;
      default = 150;
      description = "How many items of a playlist are sent.";
    };

    maxVideoHeight = lib.mkOption {
      type = lib.types.ints.between 144 2160;
      default = 720;
      description = ''
        Best resolution of the videos. The ones that would not fit in a file
        are sent in a lower resolution.
      '';
    };

    apiUrl = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "http://127.0.0.1:8081";
      description = ''
        URL of a [Telegram Bot API server](https://github.com/tdlib/telegram-bot-api)
        of your own, started with `--local`, which lets the bot send large
        files. By default, the bot uses the official server, where files cannot
        be larger than 47 MiB.
      '';
    };

    maxFileSize = lib.mkOption {
      type = lib.types.ints.between 1 2000;
      default = 500;
      description = ''
        With `apiUrl`, size in MiB of the largest file that is sent. Files are
        kept in `/tmp` while they are downloaded and sent: two downloads at a
        time may need eight times as much space.
      '';
    };

    apiFallback = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        With `apiUrl`, whether to use the official server, with its limit, if
        that one does not answer when the bot starts.
      '';
    };

    replyToStrangers = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Whether to tell the users that are not allowed their Telegram ID when
        they send `/start`. Otherwise, they get no answer at all.
      '';
    };

    allowGroups = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Whether the bot works in groups: the ones in the file of the allowed users
        may use it as a whole, while in the other ones only the allowed users may.
        To let the bot be added to groups, run it with `--setup-bot`, too.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    # The users of the services are made on the fly: only this group lets the bot
    # connect to the downloader.
    users.groups.${group} = { };

    systemd.services.${name} = {
      description = "Telegram bot that downloads from YouTube";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      requires = [ "${downloader}.socket" ];
      after = [
        "network-online.target"
        "${downloader}.socket"
      ];

      # A rejected token or a wrong list of users does not fix itself: give up.
      startLimitBurst = 5;
      startLimitIntervalSec = 300;

      environment = {
        BOT_TOKEN_FILE = "%d/token";
        ALLOWED_USERS_FILE = "%d/users";
        BOT_LANGUAGE = cfg.language;
        BOT_MODES = cfg.modes;
        MAX_PLAYLIST_ITEMS = toString cfg.maxPlaylistItems;
        MAX_VIDEO_HEIGHT = toString cfg.maxVideoHeight;
        DOWNLOADER_SOCKET = socket;
        REPLY_TO_STRANGERS = lib.boolToString cfg.replyToStrangers;
        ALLOW_GROUPS = lib.boolToString cfg.allowGroups;
        MAX_FILE_SIZE = toString cfg.maxFileSize;
        TELEGRAM_API_FALLBACK = lib.boolToString cfg.apiFallback;
      }
      // lib.optionalAttrs (cfg.apiUrl != null) { TELEGRAM_API_URL = cfg.apiUrl; };

      serviceConfig = sandbox // {
        ExecStart = lib.getExe cfg.package;
        LoadCredential = [
          "token:${cfg.tokenFile}"
          "users:${cfg.allowedUsersFile}"
        ];
        SupplementaryGroups = [ group ];
        Restart = "on-failure";
        RestartSec = 10;

        MemoryDenyWriteExecute = true;
        ProcSubset = "pid";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
      };
    };

    # systemd starts a downloader for each file, with a user of its own.
    systemd.sockets.${downloader} = {
      description = "Socket of the downloader of ${name}";
      partOf = [ "${name}.service" ];
      socketConfig = {
        ListenStream = socket;
        SocketGroup = group;
        SocketMode = "0660";
        Accept = true;
        MaxConnections = 8;
        RemoveOnStop = true;
      };
    };

    systemd.services."${downloader}@" = {
      description = "Download from YouTube for ${name}";
      partOf = [ "${name}.service" ];

      # It handles untrusted data and does not know the token of the bot.
      serviceConfig = sandbox // {
        ExecStart = lib.getExe' cfg.package downloader;
        StandardInput = "socket";
        StandardOutput = "socket";
        StandardError = "journal";
        # Large files are given two seconds for each mebibyte, as the bot does.
        RuntimeMaxSec = 500 + 2 * (lib.max maxFileSize 47 - 47);
        MemoryMax = "1G";
        TasksMax = 128;
        LimitFSIZE = "${toString (maxFileSize + 64)}M";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
      };
    };
  };
}
