"""Self-check for app.py's core: run `python test_app.py`. No server needed (fakes stand in)."""
import logging
import os
import stat
import tempfile

import app


def test_format_bytes():
    assert app.format_bytes(0) == "0.00 B"
    assert app.format_bytes(1024) == "1.00 KB"
    assert app.format_bytes(3.9 * 1024 ** 3) == "3.90 GB"


def test_local_fs_lists_like_sftp():
    """The untracked-file walk sees files and folders with sizes; a symlink is neither, so it is never followed."""
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(os.path.join(d, "20240101"))
        with open(os.path.join(d, "20240101", "a.bin"), "wb") as f:
            f.write(b"12345")
        try:
            os.symlink(os.path.join(d, "20240101"), os.path.join(d, "link"))
        except OSError:
            pass  # no symlink rights (Windows without developer mode)
        by_name = {a.filename: a for a in app.LocalFS.listdir_attr(d)}
        assert stat.S_ISDIR(by_name["20240101"].st_mode)
        if "link" in by_name:
            assert not stat.S_ISDIR(by_name["link"].st_mode) and not stat.S_ISREG(by_name["link"].st_mode)
        (f,) = app.LocalFS.listdir_attr(os.path.join(d, "20240101"))
        assert f.filename == "a.bin" and f.st_size == 5 and stat.S_ISREG(f.st_mode)


class FakeSession:
    """Minimal Session: an in-memory disk and DB, records what apply() deletes."""
    def __init__(self, eligible):
        self.eligible = eligible
        self.disk = {}                       # path -> size
        self.removed, self.sql = [], []
        self.errors = []
        self.s = app.Settings(data_dir="/data")
        self.fs = self
        self.cur = self
        self._rows = []
        self.rowcount = 0
        self.stuck, self.locked = set(), set()  # paths whose remove() fails; paths Binday has no access to
        self.hidden = set()                     # FileInfo ids marked deleted

    # files
    def removable(self, path):
        return path not in self.locked

    def stat(self, path):
        if path not in self.disk:
            raise IOError(path)
        class St: st_size, st_mtime = self.disk[path], 0
        return St()

    def remove(self, path):
        if path in self.stuck:
            raise OSError("I/O error")
        del self.disk[path]
        self.removed.append(path)

    # session helpers used by apply()
    def error(self, msg):
        self.errors.append(msg)

    def q(self, t): return t
    def col(self, t, c): return c

    # cursor
    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        self._last = params
        self._rows = []
        hit = bool(params) and isinstance(params[0], str) and params[0] in self.eligible
        self.rowcount = 1 if sql.startswith("DELETE") and hit else 0
        if sql.startswith("UPDATE fileinfo SET DeleteAt = 0"):
            self.hidden -= set(params[0])
        elif sql.startswith("UPDATE fileinfo"):
            self._rows = [(i,) for i in params[0] if i not in self.hidden]
            self.hidden |= set(params[0])

    def fetchone(self):
        return (1,) if self._last and isinstance(self._last[0], str) and self._last[0] in self.eligible else None

    def fetchall(self):
        return self._rows


def f(item_id, *paths):
    """A prune item's files: one FileInfo row per path, named after the item."""
    return [(f"{item_id}-f{i}", [p]) for i, p in enumerate(paths)]


def never_deletes_messages(sess):
    bad = [s for s, _ in sess.sql if s.startswith(("DELETE FROM posts", "DELETE FROM channels", "DELETE FROM users"))]
    assert not bad, bad


def test_apply_removes_only_eligible_plan_items():
    items = [
        {"kind": "channel", "id": "ch1", "label": "c", "paths": ["a/1"], "files": f("ch1", "a/1")},
        {"kind": "dm", "id": "dm1", "user_id": "u1", "label": "d", "paths": ["b/1", "b/2"], "files": f("dm1", "b/1", "b/2")},
        {"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]},
        {"kind": "channel", "id": "gone", "label": "x", "paths": ["z/1"], "files": f("gone", "z/1")},  # changed since scan
    ]
    sess = FakeSession(eligible={"ch1", "dm1", "fi1"})
    sess.disk = {"/data/a/1": 100, "/data/b/1": 100, "/data/b/2": 100, "/data/c/1": 100, "/data/z/1": 100}
    seen = []
    res = app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append((it["id"], st, freed)))
    assert res == {"deleted": 3, "skipped": 1, "bytes": 400}, res
    assert seen == [("ch1", "deleted", 100), ("dm1", "deleted", 200), ("fi1", "deleted", 100), ("gone", "skipped", 0)]
    assert sess.disk == {"/data/z/1": 100}                                  # only the skipped item's file is left
    hidden = [p[0] for s, p in sess.sql if s.startswith("UPDATE fileinfo")]
    assert hidden == [["ch1-f0"], ["dm1-f0", "dm1-f1"]], hidden            # attachments hidden, not deleted
    assert any(s.startswith("DELETE FROM fileinfo") and p == ("fi1",) for s, p in sess.sql)
    never_deletes_messages(sess)
    assert not sess.errors


def test_prune_hides_rows_before_removing_files():
    """The FileInfo rows are marked deleted first: Mattermost never shows an attachment whose file is gone."""
    sess = FakeSession(eligible={"p1"})
    sess.disk = {"/data/d/1": 10}
    order = []
    real_remove, real_exec = sess.remove, sess.execute
    sess.remove = lambda path: (order.append("file"), real_remove(path))
    sess.execute = lambda sql, params=(): (order.append("hide") if sql.startswith("UPDATE fileinfo") else None, real_exec(sql, params))
    app.apply(sess, [{"kind": "deleted", "id": "p1", "label": "m", "paths": ["d/1"], "files": f("p1", "d/1")}])
    assert order == ["hide", "file"], order


def test_leftover_bins_apply():
    """Deleted messages keep their row; uploads drop their row; untracked/emoji only lose files."""
    items = [
        {"kind": "deleted", "id": "p1", "label": "in Town", "paths": ["d/1"], "files": f("p1", "d/1")},
        {"kind": "upload", "id": "u1", "label": "big.bin", "paths": ["u/1"]},
        {"kind": "untracked", "id": "x/1", "label": "stray", "paths": ["x/1"]},
        {"kind": "emoji", "id": "e1", "label": ":gone:", "paths": ["emoji/e1/image_deleted"]},
    ]
    sess = FakeSession(eligible={"p1", "u1", "e1"})
    sess.disk = {"/data/d/1": 10, "/data/u/1": 20, "/data/x/1": 30, "/data/emoji/e1/image_deleted": 40}
    real, app._path_known = app._path_known, lambda s, path: False  # nothing points at x/1
    seen = []
    try:
        res = app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append((it["id"], st)))
    finally:
        app._path_known = real
    assert [s for _, s in seen] == ["deleted"] * 4, seen
    assert sess.disk == {}, sess.disk
    assert any(s.startswith("DELETE FROM uploadsessions") and p == ("u1",) for s, p in sess.sql)
    assert res["bytes"] == 100 and not sess.errors
    never_deletes_messages(sess)


def test_scan_skips_what_is_already_gone():
    """Only files still on disk count; an item whose files are all gone isn't offered again."""
    sess = FakeSession(eligible=set())
    sess.disk = {"/data/a/1": 5, "/data/a/1_thumb": 1}
    files, size = app._on_disk(sess, [("f1", ["a/1", "a/1_thumb", "a/1_preview"]), ("f2", ["b/1"])])
    assert files == [("f1", ["a/1", "a/1_thumb"])] and size == 6, (files, size)
    assert app._on_disk(sess, [("f3", ["c/1"])]) == ([], 0)


def test_remote_refuses_paths_outside_data_dir():
    sess = FakeSession(eligible=set())
    assert app._remote(sess, "20200101/teams/a.png") == "/data/20200101/teams/a.png"
    for bad in ("../etc/passwd", "20200101/../../etc/passwd", "..", ""):
        try:
            app._remote(sess, bad)
        except IOError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    sess.disk = {"/etc/passwd": 1}
    assert app.delete_files(sess, ["../etc/passwd"]) == 0 and "/etc/passwd" in sess.disk


def test_untracked_sanity_check():
    app.check_untracked_sane(100, 95, 5)  # a few strays: fine
    try:
        app.check_untracked_sane(100, 3, 97)  # nearly nothing matches the database: wrong folder
    except RuntimeError:
        return
    raise AssertionError("expected the untracked scan to refuse")


def test_collectable_keeps_nested_unless_parent_kept():
    items = [{"kind": "channel", "id": "c1"}, {"kind": "deleted", "id": "p1", "inside": "c1"}, {"kind": "deleted", "id": "p2"}]
    assert [i["id"] for i in app.collectable(items)] == ["c1", "p2"]
    assert [i["id"] for i in app.collectable(items, {"c1"})] == ["c1", "p1", "p2"]


class SharedFake(FakeSession):
    """FileInfo lookups: `shared` paths are still used by another live row."""
    def __init__(self, shared=(), **kw):
        super().__init__(**kw)
        self.shared, self.t = set(shared), {k: k for k in ("fileinfo", "posts")}

    def execute(self, sql, params=()):
        super().execute(sql, params)
        if "= ANY(%s)" in sql and sql.startswith("SELECT"):
            self._rows = [(p, "", "") for p in params[0] if p in self.shared]


def test_shared_files_are_never_removed():
    """A path another live FileInfo row uses stays, and so does the attachment (its row isn't hidden)."""
    sess = SharedFake(shared={"o/1"}, eligible={"fi1", "ch1", "p1"})
    sess.disk = {"/data/o/1": 10, "/data/o/2": 20, "/data/a/1": 30, "/data/a/2": 40, "/data/d/1": 50}
    seen = []
    app.apply(sess, [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["o/1", "o/2"]}],
              on_item=lambda it, st, freed, errs: seen.append((st, freed)))
    assert seen == [("deleted", 20)] and "/data/o/1" in sess.disk and "/data/o/2" not in sess.disk, (seen, sess.disk)
    sess.shared, seen = {"a/1"}, []
    app.apply(sess, [{"kind": "channel", "id": "ch1", "label": "c", "paths": ["a/1", "a/2"], "files": f("ch1", "a/1", "a/2")}],
              on_item=lambda it, st, freed, errs: seen.append((st, freed)))
    assert seen == [("deleted", 40)] and "/data/a/1" in sess.disk and "/data/a/2" not in sess.disk, (seen, sess.disk)
    assert [p[0] for s, p in sess.sql if s.startswith("UPDATE fileinfo")] == [["ch1-f1"]]  # the shared one stays visible
    sess.shared, seen = {"d/1"}, []
    app.apply(sess, [{"kind": "deleted", "id": "p1", "label": "m", "paths": ["d/1"], "files": f("p1", "d/1")}],
              on_item=lambda it, st, freed, errs: seen.append((st, errs)))
    assert seen[0][0] == "failed" and app.SHARED_FILES in seen[0][1][0], seen
    assert "/data/d/1" in sess.disk


def test_orphan_row_goes_before_its_files():
    """The FileInfo DELETE re-checks orphan-ness; files are only removed when it deleted the row."""
    sess = FakeSession(eligible={"fi1"})
    sess.disk = {"/data/c/1": 100}
    order = []
    real_remove = sess.remove
    sess.remove = lambda path: (order.append("file"), real_remove(path))
    real_exec = sess.execute
    sess.execute = lambda sql, params=(): (order.append("row") if sql.startswith("DELETE FROM fileinfo") else None,
                                          real_exec(sql, params))
    app.apply(sess, [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]}])
    assert order == ["row", "file"], order
    sess = FakeSession(eligible=set())  # no longer an orphan by the time of the DELETE: files stay
    sess.disk = {"/data/c/1": 100}
    real = app.still_eligible
    app.still_eligible = lambda s, it: True
    try:
        res = app.apply(sess, [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]}])
    finally:
        app.still_eligible = real
    assert res["skipped"] == 1 and sess.disk == {"/data/c/1": 100}, (res, sess.disk)


def test_attachment_stays_visible_when_its_file_does():
    """A file that can't be removed keeps its attachment in Mattermost; a row that was already hidden stays hidden."""
    sess = FakeSession(eligible={"ch1"})
    sess.disk = {f"/data/a/{i}": 10 for i in range(4)}
    sess.stuck, sess.locked, sess.hidden = {"/data/a/1", "/data/a/3"}, {"/data/a/2"}, {"ch1-f3"}
    paths = [f"a/{i}" for i in range(4)]
    seen = []
    app.apply(sess, [{"kind": "channel", "id": "ch1", "label": "c", "paths": paths, "files": f("ch1", *paths)}],
              on_item=lambda it, st, freed, errs: seen.append((st, freed)))
    assert seen == [("failed", 10)] and "/data/a/0" not in sess.disk and len(sess.disk) == 3, (seen, sess.disk)
    assert sess.hidden == {"ch1-f0", "ch1-f3"}, sess.hidden


def test_no_row_goes_without_its_files():
    """Wrong data directory (nothing found) or no access: orphan and upload rows stay."""
    items = [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]}, {"kind": "upload", "id": "u1", "label": "u", "paths": ["u/1"]}]
    for disk, locked, stuck, want in (({}, set(), set(), ["skipped", "skipped"]),
                                      ({"/data/c/1": 1, "/data/u/1": 1}, {"/data/c/1", "/data/u/1"}, set(), ["failed", "failed"]),
                                      ({"/data/u/1": 1}, set(), {"/data/u/1"}, ["skipped", "failed"])):
        sess = FakeSession(eligible={"fi1", "u1"})
        sess.disk, sess.locked, sess.stuck = dict(disk), locked, stuck
        seen = []
        app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append(st))
        assert seen == want and sess.disk == disk, (seen, sess.disk)
        assert not [s for s, _ in sess.sql if s.startswith("DELETE")], sess.sql


def test_resumed_tmp_upload_is_not_idle():
    sess = FakeSession(eligible={"u1"})
    real, app._upload_idle = app._upload_idle, lambda s, path, cutoff: path != "u/1"  # u/1 was written to just now
    try:
        sess.t = {k: k for k in ("uploadsessions", "fileinfo")}
        assert not app.still_eligible(sess, {"kind": "upload", "id": "u1", "paths": ["u/1.tmp"]})
    finally:
        app._upload_idle = real


def test_orphans_sanity_check():
    """Most files without a message means an incomplete database: the scan refuses the bin and says so."""
    class Cur(FakeSession):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            if sql.startswith("SELECT fi.Id, fi.Name"):
                self._rows = [(f"fi{i}", "n", "c/1", "", "") for i in range(self.orphans)]

        def fetchone(self):
            return (40,)  # attached files
    for orphans, offered in ((40, 0), (21, 0), (20, 20)):
        sess = Cur(eligible=set())
        sess.orphans, sess.disk = orphans, {"/data/c/1": 1}
        items = app.scan(sess, {"orphan"})
        assert len(items) == offered and bool(sess.errors) == (not offered), (orphans, len(items), sess.errors)


def test_log_records_what_was_removed():
    lines = []
    h = logging.Handler()
    h.emit = lambda r: lines.append(r.getMessage())
    level = app.logger.level
    app.logger.addHandler(h)
    app.logger.setLevel(logging.INFO)
    try:
        sess = FakeSession(eligible={"ch1"})
        sess.disk = {"/data/a/1": 2048}
        app.apply(sess, [{"kind": "channel", "id": "ch1", "label": "old", "paths": ["a/1"], "files": f("ch1", "a/1")}])
    finally:
        app.logger.removeHandler(h)
        app.logger.setLevel(level)
    assert any(l.startswith("Removed: Archived channel: old (ch1)") and "2.00 KB" in l for l in lines), lines


def test_dm_bin_skips_bots():
    sess = FakeSession(eligible=set())
    sess.t = {k: k for k in ("users", "channels", "bots")}
    app.deactivated_user_dms(sess)
    users_sql = next(s for s, _ in sess.sql if "FROM users" in s)
    assert "FROM bots" in users_sql, users_sql


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
