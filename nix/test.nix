# Run the NixOS module in a virtual machine, with a fake yt-dlp and two fake servers of
# Telegram: the official one, and one of the bot's own.
self:
{ pkgs, lib, ... }:

let
  name = "youtube-telegram-selfhosted";

  # It gives up if the real one would not work in the sandbox, or if it can see the token.
  fakeYtDlp = pkgs.writeShellScriptBin "yt-dlp" ''
    set -eu
    trap 'echo "ERROR: line $LINENO" >&2' ERR
    read -r url
    test "$url" = "https://www.youtube.com/watch?v=abcdEFGH-_0"
    if cat /run/secrets/* /run/credentials/*/* 2>/dev/null; then exit 1; fi
    test "$(deno eval 'console.log(6 * 7)')" = 42
    ffmpeg -v error -f lavfi -i sine=d=1 out/media.mp3
    echo '{"title": "Song", "artist": "Band", "duration": 1}'
  '';

  fakeTelegram = pkgs.writers.writePython3 "fake-telegram" { doCheck = false; } ''
    import json
    import ssl
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    TOKEN = "123:TOKEN"
    updates = []


    def add(kind, user, **content):
        who = {"id": user, "is_bot": False, "first_name": "User"}
        updates.append({"update_id": len(updates) + 1, kind: {"from": who, **content}})


    def chat(id_):
        return {"id": id_, "type": "private"}


    URL = "https://youtu.be/abcdEFGH-_0"
    for id_, user in ((1, 666), (2, 7)):
        add("message", user, message_id=id_, date=1, chat=chat(user), text=URL,
            entities=[{"type": "url", "offset": 0, "length": len(URL)}])


    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            token, method = self.path.removeprefix("/bot").split("/")
            assert token == TOKEN
            result = True
            if method == "getMe":
                result = {"id": 123, "is_bot": True, "first_name": "Bot",
                          "username": "example_bot"}
            elif method == "getUpdates":
                offset = 0
                for part in body.decode().split("&"):
                    if part.startswith("offset="):
                        offset = int(part[7:])
                result = updates[max(offset - 1, 0):]
                if not result:
                    time.sleep(0.3)
            elif method == "logOut":
                with open("/tmp/calls", "a") as log:
                    print(method, self.server.server_port, file=log)
            elif method.startswith("send"):
                result = {"message_id": 50, "date": 1, "chat": chat(7), "text": "x"}
                with open("/tmp/calls", "a") as log:
                    print(method, 7 if b"chat_id=7" in body or b"\r\n\r\n7\r\n" in body
                          else "?", b"ID3" in body, self.server.server_port, file=log)
                if method == "sendMessage" and b"get%3Aaudio" in body:
                    add("callback_query", 7, id="1", chat_instance="x",
                        data="get:audio:one:abcdEFGH-_0", message=result)
            answer = json.dumps({"ok": True, "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)


    own = ThreadingHTTPServer(("127.0.0.1", 8081), Handler)
    threading.Thread(target=own.serve_forever, daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", 443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/etc/fake/cert.pem", "/etc/fake/key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
  '';

  certificate = pkgs.runCommand "certificate" { nativeBuildInputs = [ pkgs.openssl ]; } ''
    mkdir $out
    openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=api.telegram.org \
      -addext subjectAltName=DNS:api.telegram.org -keyout $out/key.pem -out $out/cert.pem
  '';
in
{
  name = "${name}-module";

  nodes.machine = {
    imports = [ self.nixosModules.default ];

    services.youtube-telegram-selfhosted = {
      enable = true;
      package = self.packages.${pkgs.stdenv.hostPlatform.system}.default.override {
        yt-dlp = fakeYtDlp;
      };
      tokenFile = "/run/secrets/token";
      allowedUsersFile = "/run/secrets/users";
      language = "en";
      apiUrl = "http://127.0.0.1:8081";
    };

    environment.etc."fake".source = certificate;
    networking.hosts."127.0.0.1" = [ "api.telegram.org" ];

    systemd.services = {
      ${name}.environment.SSL_CERT_FILE = "/etc/fake/cert.pem";
      fake-telegram = {
        wantedBy = [ "multi-user.target" ];
        before = [ "${name}.service" ];
        serviceConfig.ExecStart = fakeTelegram;
      };
      secrets = {
        wantedBy = [ "${name}.service" ];
        before = [ "${name}.service" ];
        serviceConfig.Type = "oneshot";
        script = ''
          install -d -m 700 /run/secrets
          echo 123:TOKEN > /run/secrets/token
          echo "7 # an allowed user" > /run/secrets/users
          chmod 400 /run/secrets/*
        '';
      };
    };
  };

  testScript = ''
    machine.wait_for_unit("${name}.service")
    machine.wait_until_succeeds("grep -q sendAudio /tmp/calls", timeout=90)
    machine.sleep(2)
    print(machine.succeed("journalctl -u '${name}*' --no-pager"))

    # Only the allowed user got an answer, and then the file.
    calls = machine.succeed("cat /tmp/calls").splitlines()
    # The bot left the official server, then used its own.
    t.assertEqual(
        calls, ["logOut 443", "sendMessage 7 False 8081", "sendAudio 7 True 8081"]
    )

    # The downloader is for the bot only, and it stops along with it.
    socket = "/run/${name}-downloader.sock"
    machine.succeed(f"test $(stat -c '%a:%G' {socket}) = 660:youtube-telegram-downloader")
    machine.systemctl("stop ${name}.service")
    machine.wait_until_fails(f"test -e {socket}", timeout=30)
    machine.fail("journalctl -u '${name}*' | grep -e TOKEN -e abcdEFGH")
  '';
}
