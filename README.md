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
  <img src="https://img.shields.io/badge/Mattermost-Team%20Edition%20%2B%20Enterprise-1C58D9?style=flat&labelColor=1E325C" alt="Works with Mattermost Team Edition and Enterprise">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/zaryabmustafa/binday?style=flat&labelColor=1E325C&color=1C58D9" alt="MIT license"></a>
</p>

<p align="center">
  <b><a href="#get-started">Get started</a></b> ·
  <a href="docs/how-it-works.md">How it works</a> ·
  <a href="#is-it-safe">Safety</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="docs/cli.md">Command line</a>
</p>

**Binday** is a free, open-source web app that frees disk space on a **self-hosted Mattermost** server. It runs as a container next to Mattermost. It finds the data Mattermost leaves behind and deletes only what you choose:
- **Archived channels** and every file posted in them.
- **Direct messages with deactivated users.**
- **Orphaned files** whose message no longer exists.

Mattermost's data retention is an Enterprise feature, so on **Team Edition** this data just piles up. Binday shows you exactly what's taking the space before anything is deleted.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/review-dark.png">
    <img src="assets/readme/review-light.png" alt="Binday's Review screen: 6.09 GB selected to reclaim, split into channels, DMs, deleted messages, orphaned files, uploads, emoji and database rows, with one channel kept" width="100%">
  </picture>
</p>
<p align="center"><sub>Review: everything Binday found, sorted by size, split into bins. Untick anything you want to keep. Sample data.</sub></p>

## Is Binday for you?

**Yes, if** you run Mattermost yourself in Docker, you can add a container next to it, and its disk keeps filling up with old channels, departed users' conversations and stray uploads.

**Probably not, if** you're on Mattermost Cloud, or on Enterprise with a data retention policy that already removes what you want gone.

## How a cleanup works

1. **Connect.** Binday checks the data directory, PostgreSQL and `mmctl` as soon as you open it. Nothing is deleted or changed in Mattermost.
2. **Scan.** A dry run looks in ten bins (archived channels, deactivated users' DMs, deleted messages, orphaned files, abandoned uploads, untracked files, deleted emoji images, and three database tidies) and measures everything on disk.
3. **Review.** See the space to reclaim split by bin, largest first. Untick anything you want to keep.
4. **Collect.** Type `DELETE` to confirm. Binday removes the items in order and shows what was collected, skipped and why.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/results-dark.png">
    <img src="assets/readme/results-light.png" alt="Binday's Results screen: 6.01 GB collected, data directory from 48.60 GB to 42.59 GB, one skipped and one failed item with what to do" width="100%">
  </picture>
</p>
<p align="center"><sub>Results: what was collected, the data directory before and after, and every problem with its cause and next step. Sample data.</sub></p>

## Get started

### You need

- A Mattermost server running in **Docker** (any edition, x86-64), with **PostgreSQL**. The steps below use the [official Mattermost Docker setup](https://github.com/mattermost/docker); any other compose file works the same way.
- A recent database and data directory **backup**. Deletions are permanent.

### Install

1. Download [`compose.binday.yml`](compose.binday.yml) next to Mattermost's `docker-compose.yml`, and add a password for Binday to the same folder's `.env`:

   ```sh
   echo "BINDAY_PASSWORD=$(openssl rand -base64 18)" >> .env
   ```

2. Start Binday with the compose files you normally use, plus this one:

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.without-nginx.yml -f compose.binday.yml --profile binday up -d
   ```

   This also turns on Mattermost's `mmctl` local mode and shares its socket with Binday, so Mattermost restarts once. Local mode needs no login or API permissions.

3. Binday listens on `127.0.0.1:8550` on the server only. From your computer, open an SSH tunnel and browse to <http://localhost:8550>:

   ```sh
   ssh -L 8550:127.0.0.1:8550 you@your-server
   ```

4. Enter the password from `.env`. Binday checks its setup and tells you what's missing.

When you're done, stop it: `docker compose ... --profile binday stop binday`. It can delete data, so don't leave it running.

### Other Docker setups

If Mattermost isn't started from the official compose files (Unraid, Portainer, your own compose file or `docker run`), use [`compose.standalone.yml`](compose.standalone.yml), which runs Binday on its own.

1. Give Mattermost's container local mode and a shared socket folder. Create the folder first, writable by Mattermost:

   ```sh
   mkdir -p /srv/binday/socket && chmod 1777 /srv/binday/socket
   ```

   Then, in Mattermost's container settings (on Unraid: Docker tab, edit the container), add the variable `MM_SERVICESETTINGS_ENABLELOCALMODE=true` and map the container path `/var/tmp` to that folder. Mattermost restarts once.

2. Put `compose.standalone.yml` in a folder with this `.env` next to it:

   ```sh
   BINDAY_PASSWORD=choose-a-long-password
   BINDAY_DATABASE_URL=postgres://mmuser:DBPASSWORD@postgres:5432/mattermost?sslmode=disable
   MM_DATA_DIR=/path/to/mattermost/data
   MM_SOCKET_DIR=/srv/binday/socket
   MM_NETWORK=the-network-mattermost-is-on
   ```

   Copy the database URL from Mattermost's `MM_SQLSETTINGS_DATASOURCE`, and find its data folder and network with:

   ```sh
   docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}{{range $k, $v := .NetworkSettings.Networks}}network {{$k}}{{end}}' mattermost
   ```

   If that network is Docker's default `bridge`, container names don't resolve on it: remove both `networks:` sections from the compose file and use the server's IP as the database host (Postgres must publish its port).

3. Start it, then open it through an SSH tunnel as in the steps above:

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
| `MMCTL_LOCAL_SOCKET_PATH` | Mattermost's local-mode socket (default `/var/tmp/mattermost_local.socket`). |
| `BINDAY_MM_URL`, `BINDAY_MM_TOKEN` | Only without local mode: Mattermost's URL and a system admin's access token. Then archived channels also need `ServiceSettings.EnableAPIChannelDeletion = true`, and DMs and deleted messages `ServiceSettings.EnableAPIPostDeletion = true`. |

Binday runs as Mattermost's user (`2000:2000`), so it can delete Mattermost's files and use its socket. The data directory and socket must belong to that user, as they do with Mattermost's official image; Connect says so if they don't.

Want to look around first? Run it from source with `python gui.py --demo` and open <http://localhost:8550>. It uses made-up data and connects to nothing.

## Is it safe?

Binday deletes data for good, so it's built to make mistakes hard:

- **Dry run first.** Scanning only reads.
- **You see exactly what goes.** The confirm dialog lists every bin with its size, and nothing happens until you type `DELETE`.
- **Each item is checked again right before deletion.** If a channel was unarchived, a user reactivated or a message restored after the scan, that item is skipped. A database tidy is skipped if more rows match than you approved.
- **Mattermost deletes first.** Channels, DMs and deleted messages go through Mattermost's own `mmctl` commands. Binday removes leftover files only after that succeeds. A refused channel or message touches nothing; a DM is emptied 100 messages at a time, so a refusal part-way leaves the rest for the next run.
- **Shared files stay.** A file that another live file record still uses (plugins can copy a record and keep its files) is never removed. Paths that would leave the data directory are refused.
- **Nothing is hidden.** Every skipped or failed item is listed with its cause and the next step, and every run is logged.
- **Uploads in drafts are safe.** Files not yet attached to a message are never treated as orphans, uploads untouched for less than a week and stray files younger than a day are left alone, and the untracked-files bin is off until you tick it. It refuses to run if most attachment files look untracked, which means the data directory doesn't match the database.
- **Mattermost's own folders are never touched.** Avatars, team icons, branding, emoji in use, plugins, exports and imports stay. The untracked-files check only looks in the dated attachment folders.

[All the rules →](docs/how-it-works.md#safety-rules)

## FAQ

**How do I free up disk space on Mattermost Team Edition?**
Team Edition has no data retention, so archived channels, deactivated users' messages, deleted messages and their files, and orphaned files are kept forever. Binday finds them, shows how much space each one uses, and deletes the ones you pick.

**Does archiving a channel in Mattermost free disk space?**
No. An archived channel keeps all its messages and files. Binday permanently deletes archived channels with `mmctl channel delete`, then removes their files from disk.

**How do I delete the messages of a deactivated Mattermost user?**
Binday permanently deletes every message and file in DMs with deactivated users, including the other person's side of the conversation. Mattermost doesn't allow deleting DM channels themselves, so the empty conversation remains. Disabled bots don't count: their DMs are integration history and stay.

**Does deleting a message in Mattermost delete its files?**
No. Mattermost only hides a deleted message: the row and every attached file stay on disk, and nothing on Team Edition ever removes them. Binday's **Deleted messages** bin permanently deletes them with `mmctl post delete --permanent`, which also removes their files.

**What are orphaned files in Mattermost?**
File records and uploads whose message no longer exists, for example after posts were removed from the database. They take disk space but nobody can see them. Binday deletes the files and their `FileInfo` rows.

**Why doesn't my disk space drop after deleting?**
The data directory shrinks right away. The PostgreSQL database file only shrinks after `VACUUM FULL`, which Binday can run for you. It only rewrites the tables that run deleted from, and locks each while it runs, so use a maintenance window.

**Does Binday need Docker?**
Binday itself runs in Docker. Mattermost should too: Binday needs its data directory, its database and its local-mode socket mounted into the container, which a compose file makes easy. A Mattermost installed without Docker works if you mount the same three things yourself.

**Why one browser tab at a time?**
Binday keeps one cleanup per server. Opening it in a second tab moves it there, and the first tab offers to take it back, so two people can't delete at once. A scan or deletion keeps running on the server if you close the tab; open Binday again to follow it.

**Is there a command line version?**
Yes: `docker compose ... run --rm binday python /app/app.py --help` runs the same engine from a terminal, dry run by default. See [docs/cli.md](docs/cli.md).

**Does it send my data anywhere?**
No. Binday talks only to your Mattermost and its database, and the page loads nothing from outside the container: its Content-Security-Policy makes the browser refuse anything else (Flet's web client asks a public CDN for an animation runtime Binday doesn't use; that request is blocked). It has no telemetry and no update check.

## Limitations

- Mattermost must use PostgreSQL, and the image is x86-64 only (it ships Mattermost's own `mmctl`).
- DM channels can't be deleted in Mattermost, so emptied conversations stay in the sidebar list.
- Every bin except archived channels and DMs is reviewed as one all-or-nothing row, not item by item.
- Binday's web page has its own password but no user accounts. Keep it on `127.0.0.1` behind an SSH tunnel, or put it behind your own HTTPS proxy.

## Contributing

Bug reports and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

- [How it works](docs/how-it-works.md): what each bin removes, the safety rules, and where files live.
- [Command line](docs/cli.md): every option.
- [Building and contributing](docs/development.md): run from source, test, build the image, release.
- [Test server](testenv/README.md): a real Mattermost in Docker, seeded with data to clean up.

## License

MIT; see [LICENSE](LICENSE). The font is Public Sans (SIL Open Font License, [assets/fonts/OFL.txt](assets/fonts/OFL.txt)).

Binday is an independent project, not made, endorsed or supported by Mattermost, Inc. Mattermost is a trademark of Mattermost, Inc., and is used here only to say what Binday works with.
