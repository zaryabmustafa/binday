# Command line

`app.py` is the same engine as the web app, for scripts and cron jobs. It runs inside the Binday container, so it reads the same settings (`BINDAY_DATABASE_URL`, `BINDAY_DATA_DIR`) and needs no options to connect. It does a **dry run by default**: nothing changes until you add `--execute`.

## Dry run

With the compose files you use for Mattermost (see the [README](../README.md#install)):

```bash
docker compose -f docker-compose.yml -f compose.binday.yml run --rm binday python /app/app.py   --purge-archived-channels --purge-deactivated-users --purge-deleted-posts --purge-db-orphans
```

It prints a report of every item whose files it would remove, with file counts and sizes, and the space in use now.

## Remove

Add `--execute` once the report looks right. Messages, channels and users always stay; only files go.

```bash
docker compose ... run --rm binday python /app/app.py --purge-archived-channels --purge-deactivated-users --purge-db-orphans --execute
```

The exit code is 1 if anything failed; details are in `/binday/cli.log` inside the container (mount a volume at `/binday` to keep it).

## Options

| Option | What it does |
|---|---|
| `--pg-dsn DSN` | PostgreSQL connection string or `postgres://` URL. Default: `BINDAY_DATABASE_URL`. |
| `--data-dir PATH` | Mattermost's data directory as mounted in the container. Default: `BINDAY_DATA_DIR`, else `/mattermost/data`. |
| `--purge-archived-channels` | Remove every file posted in archived channels. The channels and their messages stay. |
| `--purge-deactivated-users` | Remove every file in DMs with deactivated users (not disabled bots), from both sides. The messages stay. |
| `--purge-deleted-posts` | Remove the files of messages people deleted (Mattermost only hides them). The hidden messages stay. |
| `--purge-db-orphans` | Delete files whose message no longer exists, or that an edit removed and no version of the message still uses, and their `FileInfo` rows. |
| `--purge-abandoned-uploads` | Delete uploads that never finished, started over a week ago and not written to since, and their `UploadSessions` rows. |
| `--purge-untracked-files` | Delete files in the dated attachment folders that no database row points to (untouched for a day). Refuses if most files look untracked. |
| `--purge-deleted-emoji` | Delete the images Mattermost keeps (`image_deleted`) after a custom emoji is deleted. |
| `--execute` | Actually remove. Without it, nothing changes. |
| `--limit N` | Stop the scan after N items (for trying it on a small batch). Deleted messages inside a channel or DM in the plan go with it and don't count. |

At least one `--purge-*` option is required.
