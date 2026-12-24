#!/usr/bin/env python3
"""
Binday for Mattermost: command line and shared core

Binday only ever removes files. It never deletes a message, a channel or a user: conversations
keep all their text and lose only their attachments.

Core (used by both this CLI and gui.py):
  Session  - Postgres and the data directory (a volume mounted into the Binday container).
  scan()   - dry run: returns a plan, a list of items with file paths and sizes.
  apply()  - removes exactly the files in a plan, re-checking each item first.

Item kinds:
  channel - files posted in an archived channel     \\  mark their FileInfo rows deleted (Mattermost then
  dm      - files in a DM with a deactivated user    > stops showing the attachment), then remove the files.
  deleted - files of a message a user deleted       /  The messages themselves stay.
  orphan  - FileInfo row whose post is gone, or an attachment removed by an edit that no
            version of the message still uses -> delete files, then the FileInfo row
  upload  - resumable upload untouched for a week -> delete the partial file and its UploadSessions row
  untracked - file in an attachment folder that no FileInfo or upload row points at -> delete it
  emoji   - image Mattermost kept (renamed image_deleted) when a custom emoji was deleted -> delete it
"""

import argparse
import logging
import posixpath
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional, Sequence, Set

import psycopg2
import psycopg2.extensions

logger = logging.getLogger("binday")
LOG_DIR = Path(os.environ.get("BINDAY_HOME") or Path.home() / ".binday")  # logs (the image sets /binday)

KINDS = ("channel", "dm", "deleted", "orphan", "upload", "untracked", "emoji")
KIND_LABELS = {"channel": "Archived channel", "dm": "Deactivated user DM", "deleted": "Deleted message",
               "orphan": "Orphaned file", "upload": "Abandoned upload", "untracked": "Untracked file",
               "emoji": "Deleted emoji image"}
PRUNE = {"channel", "dm", "deleted"}  # attachments of messages that stay: hide the FileInfo rows, remove the files
DAY_MS = 86_400_000
STALE_MS = DAY_MS        # untracked files younger than this may still be in flight
UPLOAD_STALE_MS = 7 * DAY_MS  # upload sessions never expire, so a paused upload may resume days later
OPTIONAL_TABLES = ("uploadsessions", "emoji", "bots", "teams")


def _now_ms(sess=None) -> int:
    """Now in ms by the database server's clock (the one that wrote CreateAt/DeleteAt), so a workstation
    with a wrong clock can't shrink the age guards. Falls back to this machine's clock without a database."""
    cur = getattr(sess, "cur", None)
    if cur is not None:
        try:
            cur.execute("SELECT (extract(epoch from clock_timestamp()) * 1000)::bigint")
            row = cur.fetchone()
            if row and isinstance(row[0], int):
                return row[0]
        except Exception:
            pass
    return int(time.time() * 1000)


def format_bytes(size: float) -> str:
    n = 0
    labels = ["B", "KB", "MB", "GB", "TB"]
    while size >= 1024 and n < len(labels) - 1:
        size /= 1024
        n += 1
    return f"{size:.2f} {labels[n]}"


# --------------------------------------------------------------------------- Session

@dataclass
class Settings:
    data_dir: str = "/mattermost/data"   # Mattermost's data directory, mounted into this container
    pg: str = ""                  # libpq DSN or postgres:// URL (the same one Mattermost uses works)

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(data_dir=e("BINDAY_DATA_DIR") or "/mattermost/data", pg=e("BINDAY_DATABASE_URL") or "")

    def db_label(self) -> str:
        """user@host:port/dbname, never the password."""
        try:
            d = psycopg2.extensions.parse_dsn(self.pg)
        except Exception:
            return "invalid BINDAY_DATABASE_URL"
        return f"{d.get('user', '?')}@{d.get('host', 'localhost')}:{d.get('port', 5432)}/{d.get('dbname', '?')}"


class LocalFS:
    """The data directory as Binday sees it: a volume mounted into this container."""
    stat = staticmethod(os.stat)
    remove = staticmethod(os.remove)

    @staticmethod
    def removable(path):
        return os.access(os.path.dirname(path), os.W_OK | os.X_OK)

    @staticmethod
    def listdir_attr(path):
        out = []
        for e in os.scandir(path):
            st = e.stat(follow_symlinks=False)  # a symlink is neither a file nor a folder to the walk
            out.append(SimpleNamespace(filename=e.name, st_mode=st.st_mode, st_mtime=st.st_mtime, st_size=st.st_size))
        return out


class Session:
    def __init__(self, settings: Settings, db: bool = True):
        """Files are local to the container; only the database connects."""
        self.s = settings
        self.errors: List[str] = []
        self.fs = LocalFS
        self.conn = self.cur = None
        self._cols: Dict[str, List[str]] = {}
        if db:
            try:
                self._connect_db()
            except Exception:
                self.close()
                raise

    def _connect_db(self):
        pg = psycopg2.extensions.parse_dsn(self.s.pg)
        pg.setdefault("connect_timeout", 15)
        self.conn = psycopg2.connect(**pg)
        self.conn.autocommit = True  # every statement commits at once
        self.cur = self.conn.cursor()
        self.schema, self.t = detect_mm_tables(self.cur)

    # -- helpers
    def error(self, msg: str) -> None:
        self.errors.append(msg)
        logger.error(msg)

    def q(self, table: str) -> str:
        """Quoted schema.table for a logical table name (fileinfo/posts/channels/users)."""
        return f'"{self.schema}"."{self.t[table]}"'

    def col(self, table: str, name: str) -> str:
        """Real (quoted) column name, matched case-insensitively."""
        real = self.t[table]
        if real not in self._cols:
            self.cur.execute("SELECT column_name FROM information_schema.columns "
                             "WHERE table_schema=%s AND table_name=%s", (self.schema, real))
            self._cols[real] = [r[0] for r in self.cur.fetchall()]
        for c in self._cols[real]:
            if c.lower() == name.lower():
                return f'"{c}"'
        raise RuntimeError(f"Column {name} not found in {real}")

    def close(self):
        for obj in (self.cur, self.conn):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass


def detect_mm_tables(cur):
    wanted = {"fileinfo", "posts", "channels", "users"}
    cur.execute("SELECT table_schema, table_name FROM information_schema.tables "
                "WHERE table_type='BASE TABLE' AND lower(table_name) IN %s", (tuple(wanted) + OPTIONAL_TABLES,))
    by_schema: Dict[str, Dict[str, str]] = {}
    for schema, name in cur.fetchall():
        by_schema.setdefault(schema, {})[name.lower()] = name
    candidates = [sch for sch, t in by_schema.items() if wanted.issubset(t)]
    if not candidates:
        raise RuntimeError("Could not find Mattermost tables (FileInfo, Posts, Channels, Users).")
    cur.execute("SELECT current_schema()")
    current = (cur.fetchone() or [None])[0]
    schema = current if current in candidates else ("public" if "public" in candidates else sorted(candidates)[0])
    return schema, by_schema[schema]


# --------------------------------------------------------------------------- connection tests
# Each returns check rows (ok, title, detail): ok is True, False (failed) or None (works, with a warning).

def _short(e: Exception) -> str:
    msg = str(e).strip() or type(e).__name__
    if "FATAL:" in msg:  # PostgreSQL puts the reason after FATAL:, behind a long "connection to ... failed" prefix
        return msg.split("FATAL:", 1)[1].strip().splitlines()[0]
    return msg.splitlines()[0].strip()


def _uid() -> str:
    return f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "this user"


def test_files(s: Settings) -> List[tuple]:
    """The data directory is mounted, and Binday may delete in it (same owner as Mattermost's files)."""
    d = s.data_dir
    try:
        if not os.path.isdir(d):
            return [(False, "Data directory not found", f"Nothing mounted at {d}. Mount Mattermost's data volume there, "
                                                        "or set BINDAY_DATA_DIR")]
        rows = [(True, "Data directory found", f"{d} · {format_bytes(storage_usage(Session(s, db=False)))} in use")]
        if os.access(d, os.W_OK):
            rows.append((True, "Files can be deleted", f"Binday runs as {_uid()}, like Mattermost"))
        else:
            st = os.stat(d)
            rows.append((False, "Files can't be deleted", f"Binday runs as {_uid()} but the files belong to "
                                                          f"{st.st_uid}:{st.st_gid}. Set user: \"{st.st_uid}:{st.st_gid}\" for Binday"))
        return rows
    except Exception as e:
        return [(False, "Data directory check failed", _short(e))]


def test_database(s: Settings) -> List[tuple]:
    """PostgreSQL connection and that it holds Mattermost's tables."""
    if not s.pg:
        return [(False, "No database configured", "Set BINDAY_DATABASE_URL, e.g. Mattermost's own MM_SQLSETTINGS_DATASOURCE")]
    try:
        sess = Session(s)
    except Exception as e:
        return [(False, "Couldn't reach the database", _short(e))]
    try:
        sess.cur.execute(f"SELECT count(*) FROM {sess.q('users')}")
        users = sess.cur.fetchone()[0]
        return [(True, "Database reachable", f"{s.db_label()} · schema {sess.schema}"),
                (True, "Mattermost tables found", f"{users:,} users")]
    except Exception as e:
        return [(False, "Database check failed", _short(e))]
    finally:
        sess.close()


def storage_usage(sess: Session) -> int:
    try:
        out = subprocess.run(["du", "-sb", sess.s.data_dir], capture_output=True, text=True, check=True).stdout
        return int(out.split()[0])
    except Exception:
        return 0


# --------------------------------------------------------------------------- DB queries

def archived_channels(sess: Session) -> List[Dict]:
    """Archived public and private channels, with their team's name."""
    c = "channels"
    team, join = "''", ""
    if "teams" in sess.t:
        tm = "teams"
        team = f"coalesce(t.{sess.col(tm, 'Name')}, '')"
        join = f" LEFT JOIN {sess.q(tm)} t ON t.{sess.col(tm, 'Id')} = c.{sess.col(c, 'TeamId')}"
    sess.cur.execute(f"SELECT c.{sess.col(c, 'Id')}, coalesce(nullif(c.{sess.col(c, 'DisplayName')}, ''), c.{sess.col(c, 'Name')}), "
                     f"{team} FROM {sess.q(c)} c{join} WHERE c.{sess.col(c, 'DeleteAt')} > 0 AND c.{sess.col(c, 'Type')} IN ('O', 'P') "
                     f"ORDER BY 3, 2")
    return [{"id": r[0], "name": r[1], "team": r[2]} for r in sess.cur.fetchall()]


def channel_files(sess: Session, channel_id: str) -> List[tuple]:
    """[(FileInfo id, [paths])] for every file posted in this channel, deleted messages included."""
    f, p = "fileinfo", "posts"
    sess.cur.execute(
        f"SELECT fi.{sess.col(f, 'Id')}, fi.{sess.col(f, 'Path')}, fi.{sess.col(f, 'ThumbnailPath')}, fi.{sess.col(f, 'PreviewPath')} "
        f"FROM {sess.q(f)} fi JOIN {sess.q(p)} p ON p.{sess.col(p, 'Id')} = fi.{sess.col(f, 'PostId')} "
        f"WHERE p.{sess.col(p, 'ChannelId')} = %s", (channel_id,))
    return [(r[0], [x for x in r[1:] if x]) for r in sess.cur.fetchall()]


def deactivated_user_dms(sess: Session) -> List[Dict]:
    u, c = "users", "channels"
    # Disabled bots are deactivated users too (Mattermost disables a deactivated owner's bots), but their DMs
    # are integration history people still use, and the bot comes back when re-enabled: never in this bin.
    not_bot = (f" AND NOT EXISTS (SELECT 1 FROM {sess.q('bots')} b WHERE b.{sess.col('bots', 'UserId')} = us.{sess.col(u, 'Id')})"
               if "bots" in sess.t else "")
    sess.cur.execute(f"SELECT us.{sess.col(u, 'Id')}, us.{sess.col(u, 'Username')} FROM {sess.q(u)} us "
                     f"WHERE us.{sess.col(u, 'DeleteAt')} > 0{not_bot}")
    dms: Dict[str, Dict] = {}
    for user_id, username in sess.cur.fetchall():
        # DM channel names are "<userA>__<userB>"
        sess.cur.execute(f"SELECT {sess.col(c, 'Id')}, {sess.col(c, 'Name')} FROM {sess.q(c)} "
                         f"WHERE {sess.col(c, 'Type')} = 'D' AND {sess.col(c, 'Name')} LIKE %s", (f"%{user_id}%",))
        for ch_id, name in sess.cur.fetchall():
            if ch_id not in dms:
                other_id = next((x for x in name.split("__") if x != user_id), user_id)
                dms[ch_id] = {"id": ch_id, "user_id": user_id, "username": username, "other_id": other_id}
    for dm in dms.values():  # name the other person too: "DM with bob" alone is ambiguous
        sess.cur.execute(f"SELECT {sess.col(u, 'Username')} FROM {sess.q(u)} WHERE {sess.col(u, 'Id')} = %s", (dm["other_id"],))
        row = sess.cur.fetchone()
        dm["other"] = row[0] if row else "unknown user"
    return list(dms.values())


def _orphan_sql(sess: Session) -> str:
    f, p = "fileinfo", "posts"
    pid, pq, pcol = sess.col(f, "PostId"), sess.q(p), lambda c: sess.col(p, c)
    fid = f"fi.{sess.col(f, 'Id')}"
    # Empty/NULL PostId = uploaded but not yet attached to a post (e.g. a draft); not an orphan.
    # An attachment removed by an edit is only marked deleted, and restoring an older version of the
    # message brings it back, so it counts only once no version (live or history) lists it any more.
    return (f"fi.{pid} IS NOT NULL AND fi.{pid} <> '' AND ("
            f"NOT EXISTS (SELECT 1 FROM {pq} p WHERE p.{pcol('Id')} = fi.{pid}) OR ("
            f"fi.{sess.col(f, 'DeleteAt')} > 0 "
            f"AND EXISTS (SELECT 1 FROM {pq} p WHERE p.{pcol('Id')} = fi.{pid} AND p.{pcol('DeleteAt')} = 0 "
            f"AND position({fid} in p.{pcol('FileIds')}) = 0) "
            f"AND NOT EXISTS (SELECT 1 FROM {pq} h WHERE h.{pcol('OriginalId')} = fi.{pid} "
            f"AND position({fid} in h.{pcol('FileIds')}) > 0)))")


def db_orphans(sess: Session) -> List[Dict]:
    f = "fileinfo"
    sess.cur.execute(
        f"SELECT fi.{sess.col(f, 'Id')}, fi.{sess.col(f, 'Name')}, fi.{sess.col(f, 'Path')}, "
        f"fi.{sess.col(f, 'ThumbnailPath')}, fi.{sess.col(f, 'PreviewPath')} "
        f"FROM {sess.q(f)} fi WHERE {_orphan_sql(sess)}")
    return [{"id": r[0], "name": r[1], "paths": [x for x in r[2:] if x]} for r in sess.cur.fetchall()]


def _deleted_post_sql(sess: Session) -> str:
    p = "posts"
    # Content flagging and burn-on-read keep a scrubbed, deleted stub on purpose (audit trail): leave those.
    return (f"p.{sess.col(p, 'DeleteAt')} > 0 AND coalesce(p.{sess.col(p, 'OriginalId')}, '') = '' "
            f"AND p.{sess.col(p, 'Message')} NOT LIKE '*Content deleted as part of%%'")


def deleted_posts(sess: Session) -> List[Dict]:
    """Messages users deleted that had files (Mattermost keeps the row and every file). Not edit-history rows."""
    p, f, c = "posts", "fileinfo", "channels"
    sess.cur.execute(
        f"SELECT p.{sess.col(p, 'Id')}, p.{sess.col(p, 'ChannelId')}, coalesce(ch.{sess.col(c, 'DisplayName')}, ''), "
        f"fi.{sess.col(f, 'Id')}, fi.{sess.col(f, 'Path')}, fi.{sess.col(f, 'ThumbnailPath')}, fi.{sess.col(f, 'PreviewPath')} "
        f"FROM {sess.q(p)} p JOIN {sess.q(f)} fi ON fi.{sess.col(f, 'PostId')} = p.{sess.col(p, 'Id')} "
        f"LEFT JOIN {sess.q(c)} ch ON ch.{sess.col(c, 'Id')} = p.{sess.col(p, 'ChannelId')} "
        f"WHERE {_deleted_post_sql(sess)} ORDER BY p.{sess.col(p, 'CreateAt')}", ())
    posts: Dict[str, Dict] = {}
    for post_id, channel_id, channel, file_id, *paths in sess.cur.fetchall():
        it = posts.setdefault(post_id, {"id": post_id, "channel_id": channel_id, "channel": channel or "Direct message", "files": []})
        it["files"].append((file_id, [x for x in paths if x]))
    return list(posts.values())


def _abandoned_sql(sess: Session) -> str:
    """An attachment upload session, untouched for a week, whose file never became an attachment.
    (When an upload finishes Mattermost saves the FileInfo, then deletes the session; if that delete
    fails the session stays behind, pointing at a live file.)"""
    u, f = "uploadsessions", "fileinfo"
    return (f"us.{sess.col(u, 'Type')} = 'attachment' AND us.{sess.col(u, 'CreateAt')} < %s "
            f"AND NOT EXISTS (SELECT 1 FROM {sess.q(f)} fi WHERE fi.{sess.col(f, 'Path')} = us.{sess.col(u, 'Path')})")


def abandoned_uploads(sess: Session) -> List[Dict]:
    """Resumable attachment uploads never finished; Mattermost never removes these."""
    if "uploadsessions" not in sess.t:
        return []
    u = "uploadsessions"
    now = _now_ms(sess)  # before the SELECT: it runs its own query on the shared cursor
    sess.cur.execute(f"SELECT {sess.col(u, 'Id')}, {sess.col(u, 'Filename')}, {sess.col(u, 'Path')} FROM {sess.q(u)} us "
                     f"WHERE {_abandoned_sql(sess)}", (now - UPLOAD_STALE_MS,))
    rows, out, cutoff = sess.cur.fetchall(), [], (now - UPLOAD_STALE_MS) / 1000
    for upload_id, name, path in rows:
        if path and _upload_idle(sess, path, cutoff):
            # incomplete parts may be written as <path>.tmp (model.IncompleteUploadSuffix): use whichever exists
            on_disk = list(existing_sizes(sess, [path, path + ".tmp"]))
            if on_disk:  # nothing on disk frees nothing, and may mean the wrong data directory: leave the row
                out.append({"id": upload_id, "name": name, "paths": on_disk})
    return out


def _upload_idle(sess: Session, path: str, cutoff_s: float) -> bool:
    """UploadSessions has no update time, only CreateAt: a resumed upload is only idle if its partial
    file hasn't been written to since the cutoff either."""
    for candidate in (path, path + ".tmp"):
        try:
            if (sess.fs.stat(_remote(sess, candidate)).st_mtime or 0) >= cutoff_s:
                return False
        except IOError:
            pass
    return True


def _path_known(sess: Session, path: str) -> bool:
    f = "fileinfo"
    sess.cur.execute(f"SELECT 1 FROM {sess.q(f)} WHERE {sess.col(f, 'Path')} = %s OR {sess.col(f, 'ThumbnailPath')} = %s "
                     f"OR {sess.col(f, 'PreviewPath')} = %s LIMIT 1", (path, path, path))
    if sess.cur.fetchone():
        return True
    if "uploadsessions" in sess.t:
        u = "uploadsessions"
        bare = path[:-4] if path.endswith(".tmp") else path
        sess.cur.execute(f"SELECT 1 FROM {sess.q(u)} WHERE {sess.col(u, 'Path')} = %s LIMIT 1", (bare,))
        return sess.cur.fetchone() is not None
    return False


def _known_paths(sess: Session) -> Set[str]:
    f = "fileinfo"
    sess.cur.execute(f"SELECT {sess.col(f, 'Path')}, {sess.col(f, 'ThumbnailPath')}, {sess.col(f, 'PreviewPath')} FROM {sess.q(f)}")
    known = {x for row in sess.cur.fetchall() for x in row if x}
    if "uploadsessions" in sess.t:
        u = "uploadsessions"
        sess.cur.execute(f"SELECT {sess.col(u, 'Path')} FROM {sess.q(u)}")
        for (path,) in sess.cur.fetchall():
            if path:
                known |= {path, path + ".tmp"}
    return known


def untracked_files(sess: Session, progress: Callable[[str], None]) -> List[Dict]:
    """Files in the dated attachment folders (YYYYMMDD/...) that no FileInfo or UploadSessions row
    points at, untouched for a day. Other top-level folders (users, teams, brand, emoji, plugins,
    bookmark, export, import) belong to Mattermost and are never looked at."""
    import stat as st
    known, cutoff, out = _known_paths(sess), (_now_ms(sess) - STALE_MS) / 1000, []
    root = sess.s.data_dir.rstrip("/")
    seen = [0, 0]  # files walked, files a database row points at

    def walk(rel):
        for a in sess.fs.listdir_attr(f"{root}/{rel}"):
            child = f"{rel}/{a.filename}"
            if st.S_ISDIR(a.st_mode):
                walk(child)
            elif st.S_ISREG(a.st_mode):
                seen[0] += 1
                if child in known:
                    seen[1] += 1
                elif (a.st_mtime or 0) < cutoff:
                    out.append({"id": child, "name": a.filename, "paths": [child], "size": a.st_size})

    for a in sorted(sess.fs.listdir_attr(root), key=lambda a: a.filename):
        if st.S_ISDIR(a.st_mode) and len(a.filename) == 8 and a.filename.isdigit():
            progress(f"Checking {a.filename}/ for untracked files...")
            walk(a.filename)
    check_untracked_sane(*seen, len(out))
    return out


def check_untracked_sane(walked: int, matched: int, untracked: int) -> None:
    """Refuse when most attachment files look untracked: that means the database paths and the
    data directory don't line up (wrong folder, different layout), not that the files are junk."""
    # ponytail: fixed 50% / 20-file threshold; make it a setting if a real server trips it legitimately
    if walked >= 20 and untracked > walked // 2:
        raise RuntimeError(f"{untracked:,} of {walked:,} attachment files look untracked ({matched:,} match the database). "
                           "The data directory may not be the one Mattermost uses; untracked files were not collected.")


def check_orphans_sane(sess: Session, orphans: int) -> None:
    """Refuse when most attached files look orphaned: that means the Posts table isn't all there
    (a database still being restored, the wrong schema), not that the files are junk."""
    # ponytail: same fixed 50% / 20-file threshold as check_untracked_sane
    f = "fileinfo"
    sess.cur.execute(f"SELECT count(*) FROM {sess.q(f)} WHERE {sess.col(f, 'PostId')} <> ''")
    attached = sess.cur.fetchone()[0]
    if attached >= 20 and orphans > attached // 2:
        raise RuntimeError(f"{orphans:,} of {attached:,} attached files have no message. The database may be incomplete "
                           "(still being restored?); orphaned files were not collected.")


def deleted_emoji_images(sess: Session) -> List[Dict]:
    if "emoji" not in sess.t:
        return []
    e = "emoji"
    sess.cur.execute(f"SELECT {sess.col(e, 'Id')}, {sess.col(e, 'Name')} FROM {sess.q(e)} WHERE {sess.col(e, 'DeleteAt')} > 0")
    return [{"id": r[0], "name": r[1], "paths": [f"emoji/{r[0]}/image_deleted"]} for r in sess.cur.fetchall()]


def still_eligible(sess: Session, item: Dict) -> bool:
    """Re-check an item right before deleting it, so apply() never acts on stale scan data."""
    c, u, f = "channels", "users", "fileinfo"
    kind = item["kind"]
    if kind == "channel":
        sess.cur.execute(f"SELECT {sess.col(c, 'DeleteAt')} FROM {sess.q(c)} WHERE {sess.col(c, 'Id')} = %s",
                         (item["id"],))
        row = sess.cur.fetchone()
        return bool(row and row[0] and int(row[0]) > 0)
    if kind == "dm":
        sess.cur.execute(
            f"SELECT 1 FROM {sess.q(c)} ch, {sess.q(u)} us WHERE ch.{sess.col(c, 'Id')} = %s "
            f"AND us.{sess.col(u, 'Id')} = %s AND us.{sess.col(u, 'DeleteAt')} > 0", (item["id"], item["user_id"]))
        return sess.cur.fetchone() is not None
    if kind == "deleted":
        sess.cur.execute(f"SELECT 1 FROM {sess.q('posts')} p WHERE p.{sess.col('posts', 'Id')} = %s AND {_deleted_post_sql(sess)}",
                         (item["id"],))
        return sess.cur.fetchone() is not None
    if kind == "upload":
        u = "uploadsessions"
        now = _now_ms(sess)
        sess.cur.execute(f"SELECT 1 FROM {sess.q(u)} us WHERE us.{sess.col(u, 'Id')} = %s AND {_abandoned_sql(sess)}",
                         (item["id"], now - UPLOAD_STALE_MS))
        return sess.cur.fetchone() is not None and all(_upload_idle(sess, p.removesuffix(".tmp"), (now - UPLOAD_STALE_MS) / 1000)
                                                       for p in item["paths"])
    if kind == "untracked":
        if _path_known(sess, item["id"]):
            return False
        try:
            return (sess.fs.stat(_remote(sess, item["id"])).st_mtime or 0) < (_now_ms(sess) - STALE_MS) / 1000
        except IOError:
            return False
    if kind == "emoji":
        e = "emoji"
        sess.cur.execute(f"SELECT 1 FROM {sess.q(e)} WHERE {sess.col(e, 'Id')} = %s AND {sess.col(e, 'DeleteAt')} > 0", (item["id"],))
        return sess.cur.fetchone() is not None
    sess.cur.execute(f"SELECT 1 FROM {sess.q(f)} fi WHERE fi.{sess.col(f, 'Id')} = %s AND {_orphan_sql(sess)}",
                     (item["id"],))
    return sess.cur.fetchone() is not None


# --------------------------------------------------------------------------- files

def _remote(sess: Session, rel: str) -> str:
    """Absolute path of a data-directory-relative path. Refuses (IOError, so callers treat it as missing)
    anything that would leave the data directory, such as '../' in a path from the database."""
    clean = posixpath.normpath(rel.lstrip("/"))
    if clean in ("", ".") or clean == ".." or clean.startswith("../"):
        raise IOError(f"Refusing a path outside the data directory: {rel!r}")
    return sess.s.data_dir.rstrip("/") + "/" + clean


def measure_files(sess: Session, paths: List[str]):
    """-> (bytes on disk, number of paths missing on disk)"""
    sizes = existing_sizes(sess, paths)
    return sum(sizes.values()), len(paths) - len(sizes)


def existing_sizes(sess: Session, paths: List[str]) -> Dict[str, int]:
    """{path: bytes} for the paths that currently exist on disk."""
    out = {}
    for rel in paths:
        try:
            out[rel] = sess.fs.stat(_remote(sess, rel)).st_size
        except IOError:
            pass
    return out


def _paths_in_use(sess: Session, paths: List[str], own_ids: Sequence[str] = ()) -> Set[str]:
    """Which of these paths a FileInfo row that isn't an orphan still points at. Mattermost's CopyFileInfos
    (used by plugins) gives a copy a new id but the same files, so a path can belong to more than one row.
    own_ids leaves out the rows of the item being pruned."""
    if not paths or getattr(sess, "cur", None) is None or "fileinfo" not in getattr(sess, "t", {}):
        return set()
    f = "fileinfo"
    cols = [sess.col(f, c) for c in ("Path", "ThumbnailPath", "PreviewPath")]
    sess.cur.execute(f"SELECT {', '.join('fi.' + c for c in cols)} FROM {sess.q(f)} fi "
                     f"WHERE ({' OR '.join(f'fi.{c} = ANY(%s)' for c in cols)}) AND NOT ({_orphan_sql(sess)}) "
                     f"AND NOT (fi.{sess.col(f, 'Id')} = ANY(%s))",
                     (list(paths),) * 3 + (list(own_ids),))
    return {p for row in sess.cur.fetchall() for p in row if p in paths}


def _multi_paths(sess: Session) -> Set[str]:
    """Paths more than one FileInfo row points at: the only ones another record can share. One pass over the table."""
    f = "fileinfo"
    union = " UNION ALL ".join(f"SELECT {sess.col(f, c)} AS p FROM {sess.q(f)}" for c in ("Path", "ThumbnailPath", "PreviewPath"))
    sess.cur.execute(f"SELECT p FROM ({union}) x WHERE coalesce(p, '') <> '' GROUP BY p HAVING count(*) > 1")
    return {r[0] for r in sess.cur.fetchall()}


SHARED_FILES = "Kept: another message still uses its files"
NO_ACCESS = "Permission denied, Binday can't write to the folder"


def _locked(sess: Session, paths: Sequence[str]) -> List[str]:
    """Which of these paths Binday may not remove (deleting needs write access to the file's folder)."""
    return [p for p in paths if not sess.fs.removable(_remote(sess, p))]


def _remove(sess: Session, paths: Sequence[str]) -> int:
    """Remove files; returns bytes freed. Missing files are ignored, other failures recorded."""
    freed = 0
    for rel in paths:
        try:
            full = _remote(sess, rel)
            size = sess.fs.stat(full).st_size
        except IOError:
            continue
        try:
            sess.fs.remove(full)
            freed += size
        except Exception as e:
            sess.error(f"Failed to remove {full}: {e}")
    return freed


def delete_files(sess: Session, paths: List[str]) -> int:
    """_remove(), leaving in place any file another live FileInfo row still uses."""
    in_use = _paths_in_use(sess, paths)
    for rel in sorted(in_use):
        logger.warning(f"Kept {rel}: another file record still uses it")
    return _remove(sess, [p for p in paths if p not in in_use])


def prune(sess: Session, it: Dict) -> int:
    """Remove the attachments of a channel, DM or deleted message, keeping every message.
    Each FileInfo row is marked deleted first (Mattermost then stops showing it: no broken card),
    then its files go. If a file can't be removed its row is shown again: an attachment only
    disappears when its file does. A file another record still uses keeps its row and its file."""
    f = "fileinfo"
    own = [fid for fid, _ in it["files"]]
    files, _ = _on_disk(sess, it["files"])
    in_use = _paths_in_use(sess, [p for _, ps in files for p in ps], own)
    free = [(fid, ps) for fid, ps in files if not in_use.intersection(ps)]
    if not free:
        raise RuntimeError(SHARED_FILES)
    if len(free) < len(files):
        logger.warning(f"Kept {len(files) - len(free)} file(s) of {it['label']}: another record still uses them")
    todo = [(fid, ps) for fid, ps in free if not _locked(sess, ps)]
    if len(todo) < len(free):
        sess.error(f"{it['label']}: {len(free) - len(todo)} attachment(s) kept: {NO_ACCESS}")
    freed = 0
    for b in range(0, len(todo), 100):  # small steps: a crash or a lost database leaves at most 100 rows hidden early
        step = todo[b:b + 100]
        sess.cur.execute(f"UPDATE {sess.q(f)} SET {sess.col(f, 'DeleteAt')} = (extract(epoch from clock_timestamp()) * 1000)::bigint "
                         f"WHERE {sess.col(f, 'Id')} = ANY(%s) AND {sess.col(f, 'DeleteAt')} = 0 RETURNING {sess.col(f, 'Id')}",
                         ([fid for fid, _ in step],))
        hidden = {r[0] for r in sess.cur.fetchall()}  # not the rows that were already hidden: those stay so
        try:
            freed += _remove(sess, [p for _, ps in step for p in ps])
        finally:
            kept = [fid for fid, ps in step if fid in hidden and existing_sizes(sess, ps[:1])]
            if kept:
                sess.cur.execute(f"UPDATE {sess.q(f)} SET {sess.col(f, 'DeleteAt')} = 0 WHERE {sess.col(f, 'Id')} = ANY(%s)", (kept,))
    return freed


# --------------------------------------------------------------------------- scan / apply

def _on_disk(sess: Session, files: List[tuple]):
    """-> (the files with at least one path on disk, keeping only those paths; their bytes)."""
    sizes = existing_sizes(sess, [p for _, ps in files for p in ps])
    kept = [(fid, [p for p in ps if p in sizes]) for fid, ps in files]
    return [(fid, ps) for fid, ps in kept if ps], sum(sizes.values())


def scan(sess: Session, kinds: Set[str], progress: Callable[[str], None] = lambda msg: None,
         limit: int = 0, on_item: Optional[Callable[[Dict], None]] = None) -> List[Dict]:
    """Dry run. Returns plan items: {kind, id, label, group, paths, bytes, missing, [files], [user_id]}.
    on_item(item) is called as each item is measured. Raise from progress/on_item to stop early."""
    items: List[Dict] = []
    covered: Set[str] = set()  # channel ids whose files are already in the plan

    def full() -> bool:  # --limit counts what will run: deleted messages riding with their channel don't count
        return bool(limit) and sum(1 for it in items if not it.get("inside")) >= limit

    def add(kind, item_id, label, group, paths, size=None, **extra):
        size, missing = (size, 0) if size is not None else measure_files(sess, paths)
        items.append({"kind": kind, "id": item_id, "label": label, "group": group, "paths": paths,
                      "bytes": size, "missing": missing, **extra})
        if on_item and not extra.get("inside"):
            on_item(items[-1])

    def add_files(kind, item_id, label, group, files, **extra):
        """A prune item, only for files still on disk that no other record uses (pruned or shared ones never come back)."""
        maybe = [p for _, ps in files for p in ps if p in multi]  # FileInfo.Path has no index: query only when it can matter
        in_use = _paths_in_use(sess, maybe, [fid for fid, _ in files]) if maybe else set()
        files, size = _on_disk(sess, [(fid, ps) for fid, ps in files if not in_use.intersection(ps)])
        if files:
            add(kind, item_id, label, group, [p for _, ps in files for p in ps], size=size, files=files, **extra)
        return bool(files)

    multi = _multi_paths(sess) if kinds & PRUNE else set()
    if "channel" in kinds:
        progress("Finding archived channels...")
        for ch in archived_channels(sess):
            if full(): break
            progress(f"Archived channel {ch['team']}: {ch['name']}")
            if add_files("channel", ch["id"], ch["name"], ch["team"], channel_files(sess, ch["id"])):
                covered.add(ch["id"])

    if "dm" in kinds and not full():
        progress("Finding DMs of deactivated users...")
        for dm in deactivated_user_dms(sess):
            if full(): break
            label = f"DM {dm['username']} & {dm['other']}" if dm["other"] != dm["username"] else f"DM {dm['username']} (self)"
            progress(label)
            if add_files("dm", dm["id"], label, "Direct messages", channel_files(sess, dm["id"]), user_id=dm["user_id"]):
                covered.add(dm["id"])

    if "deleted" in kinds and not full():
        progress("Finding files of deleted messages...")
        for d in deleted_posts(sess):
            if full(): break
            # Inside a channel or DM in the plan: its files go with it, unless that row is kept (see collectable())
            add_files("deleted", d["id"], f"in {d['channel']}", "Deleted messages", d["files"], channel_id=d["channel_id"],
                      **({"inside": d["channel_id"]} if d["channel_id"] in covered else {}))

    if "orphan" in kinds and not full():
        progress("Finding orphaned files...")
        found = db_orphans(sess)
        try:
            check_orphans_sane(sess, len(found))
        except RuntimeError as e:  # refused: report it, keep the rest of the scan
            sess.error(str(e))
            found = []
        for o in found:
            if full(): break
            sizes = existing_sizes(sess, o["paths"])
            if sizes:  # nothing on disk frees nothing, and may mean the wrong data directory: leave the row
                add("orphan", o["id"], o["name"] or o["id"], "Orphaned files", list(sizes), size=sum(sizes.values()))

    if "upload" in kinds and not full():
        progress("Finding abandoned uploads...")
        for u in abandoned_uploads(sess):
            if full(): break
            add("upload", u["id"], u["name"] or u["id"], "Abandoned uploads", u["paths"])

    if "untracked" in kinds and not full():
        progress("Finding untracked files...")
        try:
            found = untracked_files(sess, progress)
        except RuntimeError as e:  # the sanity check refused: report it, keep the rest of the scan
            sess.error(str(e))
            found = []
        for u in found:
            if full(): break
            add("untracked", u["id"], u["name"], "Untracked files", u["paths"], size=u["size"])

    if "emoji" in kinds and not full():
        progress("Finding deleted emoji images...")
        for e in deleted_emoji_images(sess):
            if full(): break
            size, missing = measure_files(sess, e["paths"])
            if size:  # only deletions that left an image behind
                add("emoji", e["id"], f":{e['name']}:", "Deleted emoji", e["paths"], size=size)

    progress(f"Scan complete: {len(items)} items.")
    return items


def collectable(items: List[Dict], kept_ids: Set[str] = frozenset()) -> List[Dict]:
    """The plan apply() should run: deleted messages inside a channel or DM in the plan go with it,
    unless that channel/DM is kept (kept_ids), in which case they're collected on their own."""
    return [it for it in items if not it.get("inside") or it["inside"] in kept_ids]


def apply(sess: Session, items: List[Dict],
          progress: Callable[[int, int, str], None] = lambda i, n, label: None,
          on_item: Optional[Callable[[Dict, str, int, List[str]], None]] = None) -> Dict:
    """Remove exactly these plan items' files, in order. Items that changed since the scan are skipped.
    on_item(item, status, bytes_freed, new_errors) reports each item; status is
    'deleted', 'skipped' or 'failed' (failed = any error while handling it, even if some files went)."""
    deleted, skipped, freed = 0, 0, 0
    n = len(items)
    for i, it in enumerate(items):
        progress(i, n, it["label"])
        errs_before, item_freed, status = len(sess.errors), 0, "deleted"
        try:
            if not still_eligible(sess, it):
                status = "skipped"
                logger.warning(f"Skipped {it['kind']} {it['id']}: changed since scan")
            elif not existing_sizes(sess, it["paths"]):
                status = "skipped"  # its records stay too: without the files there's nothing to free
                logger.warning(f"Skipped {it['kind']} {it['id']}: its files are no longer in the data directory")
            elif it["kind"] in PRUNE:
                item_freed = prune(sess, it)
            elif _locked(sess, it["paths"]):
                raise RuntimeError(NO_ACCESS)  # before any row goes
            elif it["kind"] == "orphan":
                f = "fileinfo"
                sess.cur.execute(f"DELETE FROM {sess.q(f)} fi WHERE fi.{sess.col(f, 'Id')} = %s "
                                 f"AND {_orphan_sql(sess)}", (it["id"],))
                if sess.cur.rowcount == 1:  # still an orphan at the moment of deletion
                    item_freed = delete_files(sess, it["paths"])
                else:
                    status = "skipped"
            elif it["kind"] == "upload":
                item_freed = delete_files(sess, it["paths"])
                if not existing_sizes(sess, it["paths"]):  # the row is the only trace of a file that's still there
                    u = "uploadsessions"
                    sess.cur.execute(f"DELETE FROM {sess.q(u)} WHERE {sess.col(u, 'Id')} = %s", (it["id"],))
            else:  # untracked, emoji
                item_freed = delete_files(sess, it["paths"])
        except Exception as e:
            sess.error(f"Failed to purge {it['kind']} {it['label']} ({it['id']}): {e}")
        new_errors = sess.errors[errs_before:]
        if status != "skipped" and new_errors:
            status = "failed"
        freed += item_freed
        deleted += status == "deleted"
        skipped += status == "skipped"
        if status != "skipped":
            logger.info(f"{'Removed' if status == 'deleted' else 'Failed, partly removed' if item_freed else 'Failed, nothing removed'}: "
                        f"{KIND_LABELS[it['kind']]}: {it['label']} ({it['id']}), {len(it['paths'])} files planned, {format_bytes(item_freed)} freed")
        if on_item:
            on_item(it, status, item_freed, new_errors)
    progress(n, n, "")
    return {"deleted": deleted, "skipped": skipped, "bytes": freed}


# --------------------------------------------------------------------------- CLI

def print_summary_table(items: List[Dict], mode: str, reclaimed: int, total_storage: int):
    print("\n" + "=" * 80)
    print(f" BINDAY REPORT ({mode})")
    print("=" * 80)
    print(f"{'ITEM':<50} | {'FILES':<8} | {'SIZE':<10}")
    print("-" * 80)
    for it in items:
        display = f"{it['group']}: {it['label']}" if it["kind"] == "channel" else f"{KIND_LABELS[it['kind']]}: {it['label']}"
        if len(display) > 48: display = display[:45] + "..."
        print(f"{display:<50} | {len(it['paths']):<8} | {format_bytes(it['bytes']):<10}")
    print("-" * 80)
    print(f"{'RECLAIMED SPACE' if mode == 'EXECUTE' else 'RECLAIMABLE SPACE':<50} | {'':<8} | {format_bytes(reclaimed):<10}")
    print("-" * 80)
    print(f"{'CURRENT TOTAL STORAGE USAGE':<50} | {'':<8} | {format_bytes(total_storage):<10}")
    print("=" * 80 + "\n")


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        handlers=[logging.FileHandler(LOG_DIR / "cli.log", mode="w"), logging.StreamHandler(sys.stdout)])
    ap = argparse.ArgumentParser(description="Removes files Mattermost keeps. Never deletes a message.")
    env = Settings.from_env()
    ap.add_argument("--data-dir", default=env.data_dir, help="Mattermost's data directory as mounted here (env BINDAY_DATA_DIR)")
    ap.add_argument("--pg-dsn", default=env.pg, help="libpq DSN or postgres:// URL (env BINDAY_DATABASE_URL)")
    bins = ap.add_argument_group("bins")  # dest = the plan kind each flag selects
    bins.add_argument("--purge-archived-channels", dest="channel", action="store_true", help="files posted in archived channels")
    bins.add_argument("--purge-deactivated-users", dest="dm", action="store_true", help="files in DMs with deactivated users")
    bins.add_argument("--purge-db-orphans", dest="orphan", action="store_true", help="files whose message is gone")
    bins.add_argument("--purge-deleted-posts", dest="deleted", action="store_true", help="files of messages users deleted")
    bins.add_argument("--purge-abandoned-uploads", dest="upload", action="store_true", help="unfinished uploads started over a week ago, idle since")
    bins.add_argument("--purge-untracked-files", dest="untracked", action="store_true", help="attachment files no database row points at")
    bins.add_argument("--purge-deleted-emoji", dest="emoji", action="store_true", help="images left by deleted custom emoji")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    kinds = {k for k in KINDS if getattr(args, k)}
    if not kinds:
        ap.error("nothing to do: pass at least one --purge-* flag")

    mode = "EXECUTE" if args.execute else "DRY-RUN"
    print(f"Starting... Mode: {mode}")
    if not args.pg_dsn:
        ap.error("no database: pass --pg-dsn or set BINDAY_DATABASE_URL")
    problem = next((r for r in test_files(Settings(data_dir=args.data_dir)) if r[0] is False), None) if args.execute else None
    if problem:
        ap.error(f"{problem[1]}: {problem[2]}. Nothing was changed.")
    sess = Session(Settings(data_dir=args.data_dir, pg=args.pg_dsn))
    try:
        items = collectable(scan(sess, kinds, progress=lambda m: print(".", end="", flush=True), limit=args.limit))
        reclaimed = sum(it["bytes"] for it in items)
        if args.execute:
            reclaimed = apply(sess, items)["bytes"]
        print("\nCalculating total storage usage...")
        total = storage_usage(sess)
    finally:
        sess.close()
    print_summary_table(items, mode, reclaimed, total)
    if sess.errors:
        print(f"{len(sess.errors)} error(s) occurred - see {LOG_DIR / 'cli.log'}")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
