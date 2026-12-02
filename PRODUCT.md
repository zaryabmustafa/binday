# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Web app built with Flet 1.x (Python, Flutter-rendered Material 3, served by Flet's web server with no CDN), shipped as one Docker image that runs next to Mattermost (`ghcr.io/zaryabmustafa/binday`, `compose.binday.yml`). The CLI (`app.py`) and the web UI (`gui.py`) share one core and run in the same container. Design mockups are authored as HTML and must be buildable with Flet/Flutter Material 3 controls.

## Users

Administrators of self-hosted Mattermost Team Edition servers, who run cleanup occasionally (e.g. when the disk fills up), in a browser through an SSH tunnel to the server. They are comfortable with SSH, Docker and PostgreSQL but are about to remove files for good on a production chat server, usually with no undo besides a backup.

## Product Purpose

Reclaims disk space on a self-hosted Mattermost server by permanently removing files Team Edition keeps forever, sorted into seven bins: files in archived channels, in DMs of deactivated users and of deleted messages, orphaned files, abandoned uploads, untracked files and deleted emoji images. Files only: it never deletes a message, channel, user or edit history, so conversations keep their text and lose only their attachments. Success: the admin sees exactly what will be removed and how much space it frees, removes only what they chose, and gets an honest report of what happened.

## Positioning

Mattermost's built-in data retention is Enterprise-only, and Team Edition has no supported way to purge this data. This tool fills that gap with a database-driven, dry-run-first workflow: scan reads only, the admin reviews and ticks items, apply removes exactly the reviewed plan and re-checks each item first.

## Operating Context

- Runs as a container on the Mattermost server, as Mattermost's user (2000:2000), with only two things: Mattermost's data directory mounted at `/mattermost/data` and PostgreSQL on the compose network. Published on 127.0.0.1 only and gated by `BINDAY_PASSWORD`; started when needed (compose profile), not left running.
- Flow: Connect → Scan (dry run) → Review → Confirm → Results.
- Settings are the container's environment variables; Connect shows them read-only. One app state is shared by every browser tab: the newest tab drives it, and work continues on the server if the tab closes.
- For channels, DMs and deleted messages, each attachment's FileInfo row is marked deleted (Mattermost then stops showing it, after its file cache expires) before the files are removed. The channel stays archived and can still be unarchived.

## Capabilities and Constraints

- Removed files are gone for good. Default is always dry run; removing requires reviewing the breakdown and typing DELETE to confirm.
- Items that changed since the scan are skipped, not deleted.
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
