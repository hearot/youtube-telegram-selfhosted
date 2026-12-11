{
  lib,
  deno,
  ffmpeg-headless,
  python3Packages,
  yt-dlp,
}:

let
  inherit (lib.importTOML ../pyproject.toml) project;
in
python3Packages.buildPythonApplication {
  pname = project.name;
  inherit (project) version;
  pyproject = true;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../LICENSE
      ../README.md
      ../pyproject.toml
      (lib.fileset.fileFilter (file: file.hasExt "py") ../tests)
      (lib.fileset.fileFilter (file: file.hasExt "py") ../youtube_telegram_selfhosted)
      ../youtube_telegram_selfhosted/logo.jpg
    ];
  };

  build-system = [ python3Packages.setuptools ];

  dependencies = [ python3Packages.python-telegram-bot ];

  # It is a program here, rather than a library.
  pythonRemoveDeps = [ "yt-dlp" ];

  makeWrapperArgs = [
    "--prefix"
    "PATH"
    ":"
    (lib.makeBinPath [
      yt-dlp
      ffmpeg-headless
      deno
    ])
  ];

  nativeCheckInputs = [ python3Packages.pytestCheckHook ];

  meta = {
    inherit (project) description;
    homepage = project.urls.Repository;
    license = lib.licenses.mit;
    mainProgram = "youtube-telegram-selfhosted";
  };
}
