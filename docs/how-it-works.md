# How Binday works

Binday is a container that runs next to Mattermost on the same server, and you use it from your browser. It reaches nothing outside that server.

| It uses | For |
|---|---|
| **The data directory**, mounted into the container | Measuring files and removing them. Binday runs as Mattermost's user, so it can delete exactly what Mattermost can |
| **PostgreSQL**, on the compose network | Finding what to clean up |
| **`mmctl`**, shipped in the image | Mattermost's own commands for deleting channels and posts, sent over Mattermost's local-mode socket (shared through a volume), so no login or API permission is needed |

## What it cleans up

| Bin | What is removed | What stays |
|---|---|---|
| **Archived channels** | The channel, its messages and every file posted in it (`mmctl channel delete`) | Active channels, even empty ones |
| **Deactivated users' DMs** | Every message and file in direct messages with deactivated users, from both sides (`mmctl post delete --permanent`). Disabled bots don't count | The user accounts, DMs between active users, and the empty conversation itself, because Mattermost doesn't allow deleting DM channels |
| **Deleted messages** | Messages people deleted, which Mattermost only hides, their files and their earlier versions (`mmctl post delete --permanent`, 100 at a time) | Every message still in a conversation |
| **Orphaned files** | Files whose message no longer exists, or that an edit removed and no version of the message still uses, and their `FileInfo` rows | Avatars, plugins, and uploads not yet attached to a message (drafts) |
| **Abandoned uploads** | Uploads that never finished, started over a week ago and not written to since (Mattermost lets a paused upload resume), and their `UploadSessions` rows | Uploads in progress, recently resumed, or whose file became an attachment |
| **Untracked files** (off by default) | Files in the dated attachment folders (`YYYYMMDD/`) that no database row points to, untouched for a day. The scan refuses if most files look untracked | Everything outside those folders: avatars, team icons, branding, emoji, plugins, exports, imports |
| **Deleted emoji images** | The `image_deleted` file Mattermost keeps when a custom emoji is deleted | Every emoji still in use |
| **Edit history** (off by default) | Earlier versions of edited messages. Users lose "Show edit history" and restore | The current text of every message |
| **Old job records** | Finished `Jobs` rows older than 30 days | Running, pending and recent jobs |
| **Link preview cache** | `LinkMetadata` rows for messages older than 30 days. Mattermost fetches a preview again when one is viewed | Previews on recent messages |

Binday finds items from the database. The one disk check, for untracked files, only looks inside the dated attachment folders, so Mattermost's own folders are never in scope. The last three bins only delete database rows: that space comes back after `VACUUM FULL`.

Every bin was checked against Mattermost 12.1's source and on a real test server (`testenv/`). Some things Mattermost keeps that you might expect gone:

- Deleting a message keeps the row and every file. Restoring an older version of an edited message brings back attachments the edit removed, so those count as orphans only once no version lists them.
- `mmctl channel delete` removes the posts but keeps their `FileInfo` rows and files. Binday removes both afterwards.
- Permanently deleting a thread's first message drops its replies' rows but not their files, so Binday deletes replies first.

## The four steps

1. **Connect.** Runs as soon as you open Binday: the data directory (found, and Binday may delete in it), the database (reachable, holds Mattermost's tables) and `mmctl` (reaches Mattermost, and may delete channels and posts). Each section shows its settings and has its own **Check** button. Settings come from the container's environment variables; the screen names each one.
2. **Scan (dry run).** Lists every item and measures its files on disk. Read-only.
3. **Review.** Shows the space to reclaim split by bin, largest first. Untick anything you want to keep.
4. **Collect.** You confirm by typing `DELETE`, then items are removed in plan order. Results list every skipped or failed item with the cause and what to do next.

## Safety rules

- **Dry run first, always.** Scanning never changes anything.
- **You confirm what you saw.** The dialog lists each bin with its count and size (and the VACUUM it will run, if ticked), and nothing happens until you type `DELETE`.
- **Each item is checked again right before it's deleted.** If a channel was unarchived, a user reactivated or a message restored after the scan, that item is skipped. A database tidy is skipped if more rows match than you approved.
- **Permissions are checked up front.** Binday tries `mmctl --local` once and uses local mode whenever it works (no login, no API permission checks). Otherwise emptying DMs and deleting deleted messages needs Mattermost 10.2+ and `EnableAPIPostDeletion`, and archived channels need `EnableAPIChannelDeletion`. Connect warns, the confirm dialog won't delete those bins without them, and the CLI's `--execute` stops before deleting anything.
- **Shared files and the data directory are protected.** Before removing any file Binday checks that no other live file record still points at it, and refuses any path that would leave the data directory.
- **Audit stubs stay.** Messages scrubbed by content flagging or burn-on-read keep a deleted stub on purpose; the deleted-messages bin leaves them.
- **A finished upload is never an abandoned one.** An upload session whose file became an attachment is left alone, even if its session row lingered.
- **Mattermost deletes first.** For channels, DMs and deleted messages, Binday asks Mattermost to delete, and only then removes leftover files. A refused channel or message touches nothing. A DM is emptied 100 messages at a time, so a refusal part-way leaves the rest for the next run.
- **Shared files are never handed to Mattermost.** Mattermost's own post delete doesn't check whether another message uses the same files, so a deleted message or DM whose files another live record uses is left alone and reported.
- **Ages come from the database clock**, not the container's, so a wrong clock can't shrink the one-day and one-week guards.
- **One tab at a time.** Every browser tab shows the same Binday. The newest tab drives it and the others say so, so two people can't run deletions at once. A scan or deletion keeps running on the server if the tab closes.
- **A password, and only on this server.** Binday won't open without `BINDAY_PASSWORD`, and `compose.binday.yml` publishes it on `127.0.0.1` only, so you reach it through an SSH tunnel.
- **VACUUM FULL won't stall the server.** If a table is busy for 10 seconds it's skipped, instead of queueing every Mattermost query behind it. It still needs free disk space about the size of each table it rewrites.
- **Failures don't stop the run, and they're never hidden.** Every problem is listed with its plan number and written to the log.

`VACUUM FULL` is optional. Deleting rows frees space inside PostgreSQL, but the database file only shrinks after a vacuum, which rewrites only the tables the run deleted from (of `FileInfo`, `Posts`, `UploadSessions`, `Jobs`, `LinkMetadata`) and locks each while it runs.

## Where things live

| What | Where |
|---|---|
| Settings | The Binday container's environment variables (`compose.binday.yml` or `compose.standalone.yml`); see the [README](../README.md#settings) |
| Log of every run | `/binday/binday.log` in the container (web app), `/binday/cli.log` (command line). **Open log** on the Results screen shows the last 400 lines. Mount a volume at `/binday` to keep them |

Binday talks only to your Mattermost and its database. The page loads nothing from outside the container: no CDN, no telemetry, no update check. Every response carries a Content-Security-Policy that lets the browser load and connect to Binday only, and forbids framing.
