<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/banner-dark.svg">
    <img src="assets/readme/banner-light.svg" alt="Binday for Mattermost: see what's taking space, choose what goes, and delete it safely" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/zaryabmustafa/binday/releases/latest"><img src="https://img.shields.io/github/v/release/zaryabmustafa/binday?style=flat&labelColor=1E325C&color=1C58D9&label=release" alt="Latest release"></a>
  <a href="https://github.com/zaryabmustafa/binday/actions/workflows/image.yml"><img src="https://img.shields.io/github/actions/workflow/status/zaryabmustafa/binday/image.yml?style=flat&labelColor=1E325C&label=image&logo=docker&logoColor=white" alt="Image build status"></a>
  <br>
  <img src="https://img.shields.io/badge/Docker-web%20app-1C58D9?style=flat&labelColor=1E325C" alt="A web app that runs in Docker">
  <img src="https://img.shields.io/badge/Mattermost-Team%20Edition-1C58D9?style=flat&labelColor=1E325C" alt="Made for Mattermost Team Edition">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/zaryabmustafa/binday?style=flat&labelColor=1E325C&color=1C58D9" alt="MIT license"></a>
</p>

<p align="center">
  <b><a href="#get-started">Get started</a></b> ·
  <a href="docs/how-it-works.md">How it works</a> ·
  <a href="#is-it-safe">Safety</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="docs/cli.md">Command line</a>
</p>

**Binday** is a free, open-source web app that frees disk space on a **self-hosted Mattermost** server. It runs as a container next to Mattermost. It finds the files Mattermost leaves behind and removes only the ones you choose:
- **Files posted in archived channels.**
- **Files in direct messages with deactivated users.**
- **Orphaned files** whose message no longer exists.

Binday only removes files. It never deletes a message, a channel or a user: conversations keep all their text and lose only their attachments.

Mattermost's data retention is an Enterprise feature, so on **Team Edition** these files just pile up. Binday shows you exactly what's taking the space before anything is removed.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/review-dark.png">
    <img src="assets/readme/review-light.png" alt="Binday's Review screen: 6.09 GB selected to reclaim, split into channels, DMs, deleted messages, orphaned files, uploads and emoji, with one channel kept" width="100%">
  </picture>
</p>
<p align="center"><sub>Review: everything Binday found, sorted by size, split into bins. Untick anything you want to keep. Sample data.</sub></p>

## Is Binday for you?

**Yes, if** you run Mattermost yourself in Docker, you can add a container next to it, and its disk keeps filling up with files from old channels, departed users' conversations and stray uploads.

**Probably not, if** you're on Mattermost Cloud, or on Enterprise with a data retention policy that already removes what you want gone.

## How a cleanup works

1. **Connect.** Binday checks the data directory and PostgreSQL as soon as you open it. Nothing is deleted or changed in Mattermost.
2. **Scan.** A dry run looks in seven bins (archived channels, deactivated users' DMs, deleted messages, orphaned files, abandoned uploads, untracked files, deleted emoji images) and measures every file on disk.
3. **Review.** See the space to reclaim split by bin, largest first. Untick anything you want to keep.
4. **Collect.** Type `DELETE` to confirm. Binday removes the files in order and shows what was collected, skipped and why.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/results-dark.png">
    <img src="assets/readme/results-light.png" alt="Binday's Results screen: 6.01 GB collected, data directory from 48.60 GB to 42.59 GB, one skipped and one failed item with what to do" width="100%">
  </picture>
</p>
<p align="center"><sub>Results: what was collected, the data directory before and after, and every problem with its cause and next step. Sample data.</sub></p>

## Get started

### You need

- A Mattermost **Team Edition** server running in **Docker**, with **PostgreSQL**. The steps below use the [official Mattermost Docker setup](https://github.com/mattermost/docker); any other compose file works the same way.
- A recent **backup** of the data directory (and of the database, since Binday updates file records). Removed files are gone for good.

### Install

1. Download [`compose.binday.yml`](compose.binday.yml) next to Mattermost's `docker-compose.yml`, and add a password for Binday to the same folder's `.env`:

   ```sh
   echo "BINDAY_PASSWORD=$(openssl rand -base64 18)" >> .env
   ```

2. Start Binday with the compose files you normally use, plus this one:

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.without-nginx.yml -f compose.binday.yml --profile binday up -d
   ```

3. Binday listens on `127.0.0.1:8550` on the server only. From your computer, open an SSH tunnel and browse to <http://localhost:8550>:

   ```sh
   ssh -L 8550:127.0.0.1:8550 you@your-server
   ```

4. Enter the password from `.env`. Binday checks its setup and tells you what's missing.

When you're done, stop it: `docker compose ... --profile binday stop binday`. It can delete data, so don't leave it running.

### Other Docker setups

If Mattermost isn't started from the official compose files (Unraid, Portainer, your own compose file or `docker run`), use [`compose.standalone.yml`](compose.standalone.yml), which runs Binday on its own.

1. Put `compose.standalone.yml` in a folder with this `.env` next to it:

   ```sh
   BINDAY_PASSWORD=choose-a-long-password
   BINDAY_DATABASE_URL=postgres://mmuser:DBPASSWORD@postgres:5432/mattermost?sslmode=disable
   MM_DATA_DIR=/path/to/mattermost/data
   MM_NETWORK=the-network-mattermost-is-on
   ```

   Copy the database URL from Mattermost's `MM_SQLSETTINGS_DATASOURCE`, and find its data folder and network with:

   ```sh
   docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}{{range $k, $v := .NetworkSettings.Networks}}network {{$k}}{{end}}' mattermost
   ```

   If that network is Docker's default `bridge`, container names don't resolve on it: remove both `networks:` sections from the compose file and use the server's IP as the database host (Postgres must publish its port).

2. Start it, then open it through an SSH tunnel as in the steps above:

   ```sh
   docker compose -f compose.standalone.yml up -d
   ```

   Stop it with `docker compose -f compose.standalone.yml stop` when you're done.

### Settings

Binday reads its settings from environment variables; `compose.binday.yml` and `compose.standalone.yml` set all of them.

| Variable | What it is |
|---|---|
| `BINDAY_PASSWORD` | Required. Binday won't open without it. |
| `BINDAY_DATABASE_URL` | Mattermost's database, as a `postgres://` URL or libpq DSN. |
| `BINDAY_DATA_DIR` | Where Mattermost's data directory is mounted (default `/mattermost/data`). |

Binday runs as Mattermost's user (`2000:2000`), so it can remove Mattermost's files. The data directory must belong to that user, as it does with Mattermost's official image; Connect says so if it doesn't.

Want to look around first? Run it from source with `python gui.py --demo` and open <http://localhost:8550>. It uses made-up data and connects to nothing.

## Is it safe?

Binday removes files for good, so it's built to make mistakes hard:

- **Messages are never deleted.** Archived channels stay archived (and can still be unarchived), DMs stay readable, and every message keeps its text. Only attachments go.
- **Dry run first.** Scanning only reads.
- **You see exactly what goes.** The confirm dialog lists every bin with its file count and size, and nothing happens until you type `DELETE`.
- **Each item is checked again right before removal.** If a channel was unarchived, a user reactivated or a message restored after the scan, that item is skipped.
- **No broken attachments.** For channels, DMs and deleted messages, Binday first marks each attachment's file record deleted, so Mattermost stops showing it on the message and in file search, and then removes the files.
- **Shared files stay.** A file that another live file record still uses (plugins can copy a record and keep its files) is never removed. Paths that would leave the data directory are refused.
- **Nothing is hidden.** Every skipped or failed item is listed with its cause and the next step, and the log records every item: removed, kept or failed. An attachment whose file can't be removed stays visible in Mattermost.
- **Uploads in drafts are safe.** Files not yet attached to a message are never treated as orphans, uploads untouched for less than a week and stray files younger than a day are left alone, and the untracked-files bin is off until you tick it. It refuses to run if most attachment files look untracked, which means the data directory doesn't match the database.
- **Mattermost's own folders are never touched.** Avatars, team icons, branding, emoji in use, plugins, exports and imports stay. The untracked-files check only looks in the dated attachment folders.

[All the rules →](docs/how-it-works.md#safety-rules)

## FAQ

**How do I free up disk space on Mattermost Team Edition?**
Team Edition has no data retention, so the files in archived channels, in deactivated users' DMs and of deleted messages, and orphaned files, are kept forever. Binday finds them, shows how much space each one uses, and removes the ones you pick. The messages stay.

**Does archiving a channel in Mattermost free disk space?**
No. An archived channel keeps all its messages and files. Binday removes the files posted in archived channels and keeps the channel: it stays archived, its messages stay readable, and you can still unarchive it (without its attachments).

**What happens to a deactivated Mattermost user's DMs?**
Binday removes every file in DMs with deactivated users, from both sides of the conversation. The messages stay readable. Disabled bots don't count: their DMs are integration history and stay.

**Does deleting a message in Mattermost delete its files?**
No. Mattermost only hides a deleted message: the row and every attached file stay on disk, and nothing on Team Edition ever removes them. Binday's **Deleted messages** bin removes those files. The hidden message itself stays.

**What are orphaned files in Mattermost?**
File records and uploads whose message no longer exists, for example after posts were removed from the database. They take disk space but nobody can see them. Binday deletes the files and their `FileInfo` rows.

**Why does an attachment still show after Binday removed it?**
Mattermost caches file details for a while. Until that cache expires (up to about 30 minutes) or Mattermost restarts, an old attachment card can still show, and opening it returns "not found". After that the attachment is gone from the message and from file search.

**Does Binday need Docker?**
Binday itself runs in Docker. Mattermost should too: Binday needs its data directory mounted into the container and its database reachable, which a compose file makes easy. A Mattermost installed without Docker works if you mount the data directory and point Binday at the database yourself.

**Why one browser tab at a time?**
Binday keeps one cleanup per server. Opening it in a second tab moves it there, and the first tab offers to take it back, so two people can't remove files at once. A scan or deletion keeps running on the server if you close the tab; open Binday again to follow it.

**Is there a command line version?**
Yes: `docker compose ... run --rm binday python /app/app.py --help` runs the same engine from a terminal, dry run by default. See [docs/cli.md](docs/cli.md).

**Does it send my data anywhere?**
No. Binday talks only to your Mattermost and its database, and the page loads nothing from outside the container: its Content-Security-Policy makes the browser refuse anything else (Flet's web client asks a public CDN for an animation runtime Binday doesn't use; that request is blocked). It has no telemetry and no update check.

## Limitations

- Made for and tested on Team Edition. Don't use it on an Enterprise server with content flagging, legal hold or data retention: it doesn't know about them, and could remove files of a message that is under review.
- Mattermost must use PostgreSQL. The image runs on x86-64 and ARM64 (arm64) servers.
- Binday frees disk space, not database space. It never deletes messages, channels, users or edit history.
- Removed files don't come back with an old version. If someone restores an earlier version of an edited message whose files Binday removed, the attachment shows again but opening it returns "not found".
- Every bin except archived channels and DMs is reviewed as one all-or-nothing row, not item by item.
- Binday's web page has its own password but no user accounts. Keep it on `127.0.0.1` behind an SSH tunnel, or put it behind your own HTTPS proxy.

## Contributing

Bug reports and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

- [How it works](docs/how-it-works.md): what each bin removes, the safety rules, and where files live.
- [Command line](docs/cli.md): every option.
- [Building and contributing](docs/development.md): run from source, test, build the image, release.
- [Test server](testenv/README.md): a real Mattermost in Docker, seeded with data to clean up.

## License

MIT; see [LICENSE](LICENSE). The fonts are Public Sans and Noto Emoji (SIL Open Font License, [assets/fonts/OFL.txt](assets/fonts/OFL.txt) and [assets/fonts/NotoEmoji-OFL.txt](assets/fonts/NotoEmoji-OFL.txt)).

Binday is an independent project, not made, endorsed or supported by Mattermost, Inc. Mattermost is a trademark of Mattermost, Inc., and is used here only to say what Binday works with.
