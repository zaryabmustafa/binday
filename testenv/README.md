# Local test server (WSL + Docker)

A real Mattermost Team Edition 12.1 server, with Binday's own image running next to it the way `compose.binday.yml` sets it up, to test against, without touching anything real. Everything runs in Docker inside WSL; nothing needs sudo.

| Service | Where | Notes |
|---|---|---|
| Mattermost | http://127.0.0.1:8065 | container named `mattermost`, mmctl in local mode, channel deletion on |
| Binday | http://localhost:8551 | built from the repo by `setup.sh`; password is `BINDAY_PASSWORD` in `testenv/.env`. Shares Mattermost's data at `/mattermost/data` and its local-mode socket in `/var/tmp`, runs as `2000:2000` |
| PostgreSQL | not published | Binday reaches it on the compose network as host `postgres`; password in `testenv/.env` |

Test secrets (`.env`, `.seed.json` with the seeded users' passwords) are generated on first run and gitignored.

## Use it

From the repo root, in PowerShell or Git Bash:

```bash
wsl -e sh testenv/setup.sh --reset
```
```bash
.venv/Scripts/python testenv/seed.py
```
```bash
.venv/Scripts/python testenv/verify.py --pre
```

Then purge with the web app at http://localhost:8551 or the CLI, and check:

```bash
.venv/Scripts/python testenv/verify.py --post
```

Add `--kept payroll-2023` to `--post` if you unticked that channel in Review.

After changing Binday's code, rebuild its container: `wsl -e sh -c "cd testenv && docker compose up -d --build binday"`.

CLI, inside the container (no connection options: it reads the same environment as the web app):

```bash
wsl -e docker exec mm-purge-test-binday-1 python /app/app.py --purge-archived-channels --purge-deactivated-users --purge-db-orphans --purge-deleted-posts --purge-abandoned-uploads --purge-untracked-files --purge-deleted-emoji --tidy-edit-history --tidy-jobs --tidy-link-previews
```

Add `--execute` (and `--vacuum`) to delete; `verify.py --post` then expects every bin collected.

## What the seed creates

- **Purge targets:** archived channels `old-project` (eng, files), `payroll-2023` (eng, files) and `empty-archive` (ops, no files); DMs with deactivated users bob and carol (3 conversations); 4 orphaned files (their posts were deleted straight from the database). A deleted message that was edited first (row, files and edit history), a thread with a reply file in the carol DM, an upload session abandoned 8 days ago, an untracked file in `20200101/` dated 2020, a deleted custom emoji's `image_deleted`, an old finished job and an old link preview.
- **Must survive:** active channel `keep-me`, the DM with active user dave, `draft-upload.png` (an upload never attached to a post), both files of a post whose edit dropped one (restoring the older version brings it back), an upload started just now, a fresh untracked file, an old job still `in_progress`, and a recent link preview.

## Notes

- WSL shuts its VM down when no WSL process is running, which stops the containers. They restart with Docker (`restart: unless-stopped`); keep a WSL terminal open while testing.
- `setup.sh --reset` deletes all test data (containers and volumes) and starts fresh.
- To stop everything: `wsl -e sh -c "cd testenv && docker compose down"` (add `-v` to delete the data).
