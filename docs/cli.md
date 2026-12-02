# Command line

`app.py` is the same engine as the web app, for scripts and cron jobs. It runs inside the Binday container, so it reads the same settings (`BINDAY_DATABASE_URL`, `BINDAY_DATA_DIR`, the local-mode socket) and needs no options to connect. It does a **dry run by default**: nothing changes until you add `--execute`.

## Dry run

With the compose files you use for Mattermost (see the [README](../README.md#install)):

```bash
docker compose -f docker-compose.yml -f compose.binday.yml run --rm binday python /app/app.py   --purge-archived-channels --purge-deactivated-users --purge-deleted-posts --purge-db-orphans
```

It prints a report of every item it would remove, with file counts and sizes, and the space in use now.

## Delete

Add `--execute` once the report looks right. Add `--vacuum` to shrink the database file afterwards. It rewrites only the tables the run deleted from and locks each while it runs, so use a maintenance window.

`--purge-deactivated-users` and `--purge-deleted-posts` need `ServiceSettings.EnableAPIPostDeletion = true` unless `mmctl` runs in local mode; `--execute` stops before deleting anything if it's off.

```bash
docker compose ... run --rm binday python /app/app.py --purge-archived-channels --purge-deactivated-users --purge-db-orphans --vacuum --execute
```

The exit code is 1 if anything failed; details are in `/binday/cli.log` inside the container (mount a volume at `/binday` to keep it).

## Options

| Option | What it does |
|---|---|
| `--pg-dsn DSN` | PostgreSQL connection string or `postgres://` URL. Default: `BINDAY_DATABASE_URL`. |
| `--data-dir PATH` | Mattermost's data directory as mounted in the container. Default: `BINDAY_DATA_DIR`, else `/mattermost/data`. |
| `--mm-server URL`, `--mm-token TOKEN` | Log `mmctl` in, only if local mode isn't available. Default: `BINDAY_MM_URL`, `BINDAY_MM_TOKEN`. |
| `--purge-archived-channels` | Delete archived channels and their files. Needs `ServiceSettings.EnableAPIChannelDeletion = true` unless `mmctl` local mode works. |
| `--purge-deactivated-users` | Empty DMs with deactivated users (not disabled bots): every message and file goes, from both sides; the empty conversation stays. |
| `--purge-deleted-posts` | Permanently delete messages people deleted (Mattermost only hides them) and their files. |
| `--purge-db-orphans` | Delete files whose message no longer exists, or that an edit removed and no version of the message still uses, and their `FileInfo` rows. |
| `--purge-abandoned-uploads` | Delete uploads that never finished, started over a week ago and not written to since, and their `UploadSessions` rows. |
| `--purge-untracked-files` | Delete files in the dated attachment folders that no database row points to (untouched for a day). Refuses if most files look untracked. |
| `--purge-deleted-emoji` | Delete the images Mattermost keeps (`image_deleted`) after a custom emoji is deleted. |
| `--tidy-edit-history` | Delete earlier versions of edited messages. Users lose "Show edit history" and restore for them. |
| `--tidy-jobs` | Delete finished job records older than 30 days (the same query as Mattermost's own, off-by-default, cleanup). |
| `--tidy-link-previews` | Delete the link-preview cache for messages older than 30 days; Mattermost fetches a preview again when one is viewed. |
| `--vacuum` | Run `VACUUM FULL` (only with `--execute`): with `--purge-*`/`--tidy-*` options, on the tables those bins delete from; on its own, on every table Binday cleans. A table busy for 10 seconds is skipped rather than waited for. |
| `--execute` | Actually delete. Without it, nothing changes. |
| `--limit N` | Stop the scan after N items (for trying it on a small batch). Deleted messages inside a channel or DM in the plan go with it and don't count. |

At least one `--purge-*`/`--tidy-*` option or `--vacuum` is required. If a required setting is off (see above), `--execute` stops before deleting anything at all.

