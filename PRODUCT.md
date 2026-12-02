# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Web app built with Flet 1.x (Python, Flutter-rendered Material 3, served by Flet's web server with no CDN), shipped as one Docker image that runs next to Mattermost (`ghcr.io/zaryabmustafa/binday`, `compose.binday.yml`). The CLI (`app.py`) and the web UI (`gui.py`) share one core and run in the same container. Design mockups are authored as HTML and must be buildable with Flet/Flutter Material 3 controls.

## Users

Administrators of self-hosted Mattermost Team Edition servers, who run cleanup occasionally (e.g. when the disk fills up), in a browser through an SSH tunnel to the server. They are comfortable with SSH, Docker and PostgreSQL but are about to do something irreversible on a production chat server, usually with no undo besides a backup.

## Product Purpose

Reclaims disk space on a self-hosted Mattermost server by permanently deleting what Team Edition keeps forever, sorted into ten bins: archived channels, DMs of deactivated users, deleted messages and their files, orphaned files, abandoned uploads, untracked files, deleted emoji images, and three database tidies (edit history, old job records, link preview cache). Then optionally `VACUUM FULL` on the tables it cleaned. Success: the admin sees exactly what will be removed and how much space it frees, deletes only what they chose, and gets an honest report of what happened.

## Positioning

Mattermost's built-in data retention is Enterprise-only, and Team Edition has no supported way to purge this data. This tool fills that gap with a database-driven, dry-run-first workflow: scan reads only, the admin reviews and ticks items, apply deletes exactly the reviewed plan and re-checks each item before deleting it.

## Operating Context

- Runs as a container on the Mattermost server, as Mattermost's user (2000:2000): Mattermost's data directory mounted, PostgreSQL on the compose network, and `mmctl` (shipped in the image) over Mattermost's local-mode socket shared through a volume. Published on 127.0.0.1 only and gated by `BINDAY_PASSWORD`; started when needed (compose profile), not left running.
- Flow: Connect → Scan (dry run) → Review → Confirm → Results.
- Settings are the container's environment variables; Connect shows them read-only. One app state is shared by every browser tab: the newest tab drives it, and work continues on the server if the tab closes.
- Local mode needs no API permissions; without it, archived channels need `ServiceSettings.EnableAPIChannelDeletion = true`. DMs are emptied by permanently deleting their posts (Mattermost can't delete DM channels).

## Capabilities and Constraints

- Deletions are permanent. Default is always dry run; deletion requires reviewing the breakdown and typing DELETE to confirm.
- Items that changed since the scan are skipped, not deleted.
- `VACUUM FULL` locks the FileInfo table; maintenance windows only.
- Errors never stop a run; they are collected and shown at the end and written to `/binday/binday.log` (shown by Open log).
- Orphaned files may number in the thousands; the review shows them as one group.

## Brand Commitments

Name: **Binday**, always written in full as "Binday for Mattermost" where people first meet it (title, README, release page); "Binday" alone inside the app. Mark: a calendar day (bin day) holding the three bin bars; see DESIGN.md "Brand". Voice: calm, plain and exact about consequences. Independent, unofficial open-source tool. The user chose Mattermost's blue (#1C58D9 actions, #1E325C navy rail) so the tool feels at home next to Mattermost; no Mattermost logo, wordmark or implied endorsement.

## Evidence on Hand

No real usage data, screenshots, testimonials or benchmarks exist. Mockups use synthetic, clearly illustrative data (team/channel names, sizes); never present it as real.

## Product Principles

1. Nothing destructive happens by accident: dry run by default, explicit review, confirmation that proves the admin read the numbers.
2. Show the real consequence: counts, sizes and locations before deleting; honest results after.
3. Never hide failure: every skipped or failed item is visible.
4. The admin stays in control of scope: they can untick anything.

## Accessibility & Inclusion

Must work in both light and dark OS themes and with keyboard navigation. Destructive state must never be conveyed by colour alone.
