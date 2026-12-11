"""What the bot says, in each of its languages."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Texts:
    """What the bot says in a language."""

    help: str
    stranger: str
    hint: str
    question: str
    playlist_question: str
    too_many_links: str
    expired: str
    already_started: str
    too_many_downloads: str
    audio_button: str
    video_button: str
    playlist_audio_button: str
    playlist_video_button: str
    stop_button: str
    queued: str
    reading_playlist: str
    downloading: str
    downloading_item: str
    unreadable_playlist: str
    failed: str
    ended: str
    stopped: str
    stopping: str
    nothing_to_stop: str
    summary: str
    summary_cut: str
    summary_blocked: str
    summary_failed: str
    summary_more: str
    stop_command: str
    help_command: str


ENGLISH = Texts(
    help="🎬 Send me the link of a video or of a playlist of YouTube or YouTube Music, "
    "either public or unlisted, then choose between music and video. Of a playlist, I "
    "download the first {items} items.\n\n/stop stops the downloads.",
    stranger="🔒 This bot is private. Your Telegram ID is <code>{id}</code>: send it to "
    "the owner of the bot to be allowed.",
    hint="🔗 Send me the link of a video or of a playlist of YouTube.",
    question="What shall I download?",
    playlist_question="What shall I download? Of a playlist, I send up to {items} items.",
    too_many_links="⚠️ Too many links: only the first {max} were taken.",
    expired="This message is gone or too old: send the link again.",
    already_started="It is already downloading.",
    too_many_downloads="Too many downloads: wait for one to end, or use /stop.",
    audio_button="🎵 Music",
    video_button="🎬 Video",
    playlist_audio_button="🎵 Playlist · Music",
    playlist_video_button="🎬 Playlist · Video",
    stop_button="⏹ Stop",
    queued="⏳ Queued…",
    reading_playlist="🔎 Reading the playlist…",
    downloading="⬇️ Downloading…",
    downloading_item="⬇️ Downloading {number} of {total}…",
    unreadable_playlist="⚠️ The playlist cannot be read. Make sure it is not private.",
    failed="⚠️ The file could not be downloaded or sent. It may require an account, be a "
    "live stream or be larger than {size} MiB.",
    ended="✅ Done.",
    stopped="⏹ Stopped. Files sent: {sent}.",
    stopping="Stopping…",
    nothing_to_stop="💤 There is nothing to stop.",
    summary="📃 Playlist: {sent} of {total} items sent.",
    summary_cut="The playlist is longer, but the limit is {items} items.",
    summary_blocked="Stopped after {max} failures in a row: try again later.",
    summary_failed="Not downloaded (they require an account, are live streams or are "
    "larger than {size} MiB):",
    summary_more="and {count} more.",
    stop_command="Stop the downloads",
    help_command="How to use this bot",
)

ITALIAN = Texts(
    help="🎬 Inviami il link di un video o di una playlist di YouTube o YouTube Music, "
    "pubblici o non in elenco, poi scegli se ricevere la musica o il video. Di una "
    "playlist scarico i primi {items} elementi.\n\n/stop interrompe gli scaricamenti.",
    stranger="🔒 Questo bot è privato. Il tuo ID di Telegram è <code>{id}</code>: mandalo "
    "a chi gestisce il bot per poterlo usare.",
    hint="🔗 Inviami il link di un video o di una playlist di YouTube.",
    question="Cosa scarico?",
    playlist_question="Cosa scarico? Di una playlist invio al massimo {items} elementi.",
    too_many_links="⚠️ Troppi link: ho preso solo i primi {max}.",
    expired="Questo messaggio non è più valido: invia di nuovo il link.",
    already_started="Lo sto già scaricando.",
    too_many_downloads="Troppi scaricamenti: aspetta che ne finisca uno o usa /stop.",
    audio_button="🎵 Musica",
    video_button="🎬 Video",
    playlist_audio_button="🎵 Playlist · Musica",
    playlist_video_button="🎬 Playlist · Video",
    stop_button="⏹ Interrompi",
    queued="⏳ In coda…",
    reading_playlist="🔎 Leggo la playlist…",
    downloading="⬇️ Scarico…",
    downloading_item="⬇️ Scarico {number} di {total}…",
    unreadable_playlist="⚠️ Non riesco a leggere la playlist. Controlla che non sia "
    "privata.",
    failed="⚠️ Non sono riuscito a scaricare o a inviare il file. Potrebbe richiedere "
    "l'accesso, essere una diretta o superare i {size} MiB.",
    ended="✅ Fatto.",
    stopped="⏹ Interrotto. File inviati: {sent}.",
    stopping="Interrompo…",
    nothing_to_stop="💤 Non sto scaricando niente.",
    summary="📃 Playlist: ho inviato {sent} elementi su {total}.",
    summary_cut="La playlist è più lunga, ma il limite è di {items} elementi.",
    summary_blocked="Mi sono fermato dopo {max} errori di fila: riprova più tardi.",
    summary_failed="Non scaricati (richiedono l'accesso, sono dirette o superano i {size} "
    "MiB):",
    summary_more="e altri {count}.",
    stop_command="Interrompi gli scaricamenti",
    help_command="Come si usa questo bot",
)

LANGUAGES = {"it": ITALIAN, "en": ENGLISH}  # The first one is the default one.
