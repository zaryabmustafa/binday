# How Binday works

Binday is a container that runs next to Mattermost on the same server, and you use it from your browser. It reaches nothing outside that server.

| It uses | For |
|---|---|
| **The data directory**, mounted into the container | Measuring files and removing them. Binday runs as Mattermost's user, so it can remove exactly what Mattermost can |
| **PostgreSQL**, on the compose network | Finding what to clean up, and marking removed attachments deleted |

Binday only removes files. It never deletes a message, a channel or a user.

## What it cleans up

| Bin | What is removed | What stays |
|---|---|---|
| **Archived channels** | Every file posted in the channel | The channel (still archived, and it can still be unarchived), every message, and all files in active channels |
| **Deactivated users' DMs** | Every file in direct messages with deactivated users, from both sides. Disabled bots don't count | Every message, the user accounts, and DMs between active users |
| **Deleted messages** | The files of messages people deleted, which Mattermost only hides | The hidden messages, and files of messages still in a conversation |
| **Orphaned files** | Files whose message no longer exists, or that an edit removed and no version of the message still uses, and their `FileInfo` rows | Avatars, plugins, and uploads not yet attached to a message (drafts) |
| **Abandoned uploads** | Uploads that never finished, started over a week ago and not written to since (Mattermost lets a paused upload resume), and their `UploadSessions` rows | Uploads in progress, recently resumed, or whose file became an attachment |
| **Untracked files** (off by default) | Files in the dated attachment folders (`YYYYMMDD/`) that no database row points to, untouched for a day. The scan refuses if most files look untracked | Everything outside those folders: avatars, team icons, branding, emoji, plugins, exports, imports |
| **Deleted emoji images** | The `image_deleted` file Mattermost keeps when a custom emoji is deleted | Every emoji still in use |

Binday finds items from the database. The one disk check, for untracked files, only looks inside the dated attachment folders, so Mattermost's own folders are never in scope.

For the first three bins, Binday marks each attachment's `FileInfo` row deleted (as Mattermost does when an edit drops an attachment), then removes its files. Mattermost then stops showing the attachment on the message and in file search. Mattermost caches file details for a while, so until that cache expires (up to about 30 minutes) or Mattermost restarts, an old attachment card can still show, and opening it returns "not found". An item whose files are already gone isn't offered again.

Every bin was checked against Mattermost 12.1's source and on a real test server (`testenv/`). Some things Mattermost keeps that you might expect gone:

- Deleting a message keeps the row and every file. Restoring an older version of an edited message brings back attachments the edit removed, so those count as orphans only once no version lists them.
- Archiving a channel or deactivating a user keeps every message and file.
- Abandoned resumable uploads and deleted emoji images are never cleaned up.

## The four steps

1. **Connect.** Runs as soon as you open Binday: the data directory (found, and Binday may remove files in it) and the database (reachable, holds Mattermost's tables). Each section shows its settings and has its own **Check** button. Settings come from the container's environment variables; the screen names each one.
2. **Scan (dry run).** Lists every item and measures its files on disk. Read-only.
3. **Review.** Shows the space to reclaim split by bin, largest first. Untick anything you want to keep.
4. **Collect.** You confirm by typing `DELETE`, then items are handled in plan order. Results list every skipped or failed item with the cause and what to do next.

## Safety rules

- **Dry run first, always.** Scanning never changes anything.
- **Messages are never deleted.** Only files go, plus the records of orphaned files and abandoned uploads.
- **You confirm what you saw.** The dialog lists each bin with its file count and size, and nothing happens until you type `DELETE`.
- **Each item is checked again right before its files are removed.** If a channel was unarchived, a user reactivated or a message restored after the scan, that item is skipped.
- **The record goes first.** An attachment's `FileInfo` row is marked deleted before its files are removed, so Mattermost never shows a card for a file that's gone (once its cache expires). An orphan's row is deleted only if it's still an orphan at that moment, and its files only after that.
- **Shared files and the data directory are protected.** Before removing any file Binday checks that no other live file record still points at it (plugins can copy a record and keep its files), and such a file keeps both its record and its file. Any path that would leave the data directory is refused.
- **Restoring an old version doesn't restore files.** If someone restores an earlier version of an edited message whose files were removed, Mattermost shows the attachment again, but opening it returns "not found".
- **Audit stubs stay.** Messages scrubbed by content flagging or burn-on-read keep a deleted stub on purpose; the deleted-messages bin leaves their files.
- **A finished upload is never an abandoned one.** An upload session whose file became an attachment is left alone, even if its session row lingered.
- **An attachment only disappears when its file does.** If a file can't be removed, its record is shown again. Orphan and upload records are only removed when their files are found in the data directory, so a wrong mount changes nothing.
- **It refuses when the numbers look wrong.** If most attached files look orphaned (a database still being restored) or most files look untracked (the wrong data directory), that bin is refused and the scan says why.
- **Ages come from the database clock**, not the container's, so a wrong clock can't shrink the one-day and one-week guards.
- **One tab at a time.** Every browser tab shows the same Binday. The newest tab drives it and the others say so, so two people can't run a cleanup at once. A scan or cleanup keeps running on the server if the tab closes.
- **A password, and only on this server.** Binday won't open without `BINDAY_PASSWORD`, and `compose.binday.yml` publishes it on `127.0.0.1` only, so you reach it through an SSH tunnel.
- **Failures don't stop the run, and they're never hidden.** Every problem is listed with its plan number and written to the log.

## Where things live

| What | Where |
|---|---|
| Settings | The Binday container's environment variables (`compose.binday.yml` or `compose.standalone.yml`); see the [README](../README.md#settings) |
| Log of every run | `/binday/binday.log` in the container (web app), `/binday/cli.log` (command line). **Open log** on the Results screen shows the last 400 lines. Mount a volume at `/binday` to keep them |

Binday talks only to your Mattermost database and its data directory. The page loads nothing from outside the container: no CDN, no telemetry, no update check. Every response carries a Content-Security-Policy that lets the browser load and connect to Binday only, and forbids framing.
