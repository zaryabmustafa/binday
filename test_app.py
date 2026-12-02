"""Self-check for app.py's core: run `python test_app.py`. No server needed (fakes stand in)."""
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
    def __init__(self, eligible, fail_mmctl_for=()):
        self.eligible, self.fail_mmctl_for = eligible, set(fail_mmctl_for)
        self.disk = {}                       # path -> size
        self.removed, self.mmctl_calls, self.sql = [], [], []
        self.errors = []
        self.s = app.Settings(data_dir="/data")
        self.fs = self
        self.cur = self
        self._rows = []
        self.rowcount = 0

    # files
    def stat(self, path):
        if path not in self.disk:
            raise IOError(path)
        class St: st_size, st_mtime = self.disk[path], 0
        return St()

    def remove(self, path):
        del self.disk[path]
        self.removed.append(path)

    # session helpers used by apply()
    def error(self, msg):
        self.errors.append(msg)

    def mmctl(self, *args, **kw):
        self.mmctl_calls.append(args)
        if args[:2] == ("post", "delete"):  # like mmctl: deletes every id it can, then reports any failure
            self.eligible -= {a for a in args[2:] if a not in self.fail_mmctl_for}
        if any(a in self.fail_mmctl_for for a in args):
            raise RuntimeError("mmctl failed")
        return ""

    def q(self, t): return t
    def col(self, t, c): return c

    # cursor
    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        self._last = params
        self._rows = [("post-of-" + params[0],)] if sql.startswith("SELECT Id FROM posts") else []
        hit = bool(params) and isinstance(params[0], str) and params[0] in self.eligible
        self.rowcount = 1 if sql.startswith("DELETE") and hit else 0

    def fetchone(self):
        if self.sql and self.sql[-1][0].startswith("SELECT count(*)"):
            return (0,)  # nothing new matches a tidy since the scan
        return (1,) if self._last and isinstance(self._last[0], str) and self._last[0] in self.eligible else None

    def fetchall(self):
        return self._rows


def test_apply_deletes_only_eligible_plan_items():
    items = [
        {"kind": "channel", "id": "ch1", "label": "c", "paths": ["a/1"]},
        {"kind": "dm", "id": "dm1", "user_id": "u1", "label": "d", "paths": ["b/1", "b/2"]},
        {"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]},
        {"kind": "channel", "id": "gone", "label": "x", "paths": ["z/1"]},  # changed since scan
    ]
    sess = FakeSession(eligible={"ch1", "dm1", "fi1"})
    sess.disk = {"/data/a/1": 100, "/data/b/1": 100, "/data/b/2": 100, "/data/c/1": 100, "/data/z/1": 100}
    seen = []
    res = app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append((it["id"], st, freed)))
    assert res == {"deleted": 3, "skipped": 1, "bytes": 400}, res
    assert seen == [("ch1", "deleted", 100), ("dm1", "deleted", 200), ("fi1", "deleted", 100), ("gone", "skipped", 0)]
    assert sess.disk == {"/data/z/1": 100}                                  # only the skipped item's file is left
    assert ("channel", "delete", "ch1", "--confirm") in sess.mmctl_calls      # channels: mmctl channel delete
    assert ("post", "delete", "post-of-dm1", "--permanent", "--confirm") in sess.mmctl_calls  # DMs: posts, not channel
    assert not any(c[:2] == ("channel", "delete") and c[2] == "dm1" for c in sess.mmctl_calls)
    assert any(s.startswith("DELETE FROM fileinfo") and p == ("fi1",) for s, p in sess.sql)
    assert not sess.errors


def test_failed_mmctl_leaves_files_alone():
    """If Mattermost's own delete fails, none of the item's files may be removed."""
    sess = FakeSession(eligible={"ch1"}, fail_mmctl_for={"ch1"})
    sess.disk = {"/data/a/1": 100}
    seen = []
    res = app.apply(sess, [{"kind": "channel", "id": "ch1", "label": "c", "paths": ["a/1"]}],
                    on_item=lambda it, st, freed, errs: seen.append((st, freed, len(errs))))
    assert res["bytes"] == 0 and seen == [("failed", 0, 1)], (res, seen)
    assert sess.disk == {"/data/a/1": 100} and not sess.removed


def test_new_bins_apply():
    """Deleted posts go through mmctl; uploads drop their row; untracked/emoji only lose files; tidies only run SQL."""
    items = [
        {"kind": "deleted", "id": "p1", "label": "in Town", "paths": ["d/1"]},
        {"kind": "upload", "id": "u1", "label": "big.bin", "paths": ["u/1"]},
        {"kind": "untracked", "id": "x/1", "label": "stray", "paths": ["x/1"]},
        {"kind": "emoji", "id": "e1", "label": ":gone:", "paths": ["emoji/e1/image_deleted"]},
        {"kind": "jobs", "id": "jobs", "label": "5 rows", "paths": [], "bytes": 0, "rows": 5, "at": 10 ** 13},
    ]
    sess = FakeSession(eligible={"p1", "u1", "e1"})
    sess.t = {k: k for k in ("posts", "fileinfo", "uploadsessions", "emoji", "jobs")}
    sess.disk = {"/data/d/1": 10, "/data/u/1": 20, "/data/x/1": 30, "/data/emoji/e1/image_deleted": 40}
    real, app._path_known = app._path_known, lambda s, path: False  # nothing points at x/1
    seen = []
    try:
        res = app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append((it["id"], st)))
    finally:
        app._path_known = real
    assert [s for _, s in seen] == ["deleted"] * 5, seen
    assert ("post", "delete", "p1", "--permanent", "--confirm") in sess.mmctl_calls
    assert sess.disk == {}, sess.disk
    assert any(s.startswith("DELETE FROM uploadsessions") and p == ("u1",) for s, p in sess.sql)
    assert any(s.startswith("DELETE FROM jobs") for s, _ in sess.sql)
    assert res["bytes"] == 100 and not sess.errors
    assert any(s.startswith("DELETE FROM posts WHERE OriginalId") and p == ("p1",) for s, p in sess.sql)  # its edit history


def test_deleted_posts_go_in_one_batch():
    """A run of deleted messages is one mmctl call, in plan order; a failed batch retries each alone."""
    items = [{"kind": "deleted", "id": f"p{i}", "label": "m", "paths": []} for i in range(3)]
    sess = FakeSession(eligible={"p0", "p1", "p2"})
    app.apply(sess, items)
    assert [c for c in sess.mmctl_calls if c[:2] == ("post", "delete")] == [("post", "delete", "p0", "p1", "p2", "--permanent", "--confirm")]
    sess = FakeSession(eligible={"p0", "p1", "p2"}, fail_mmctl_for={"p1"})
    seen = []
    app.apply(sess, items, on_item=lambda it, st, freed, errs: seen.append((it["id"], st)))
    assert seen == [("p0", "deleted"), ("p1", "failed"), ("p2", "deleted")], seen
    retried = [c for c in sess.mmctl_calls if c[:2] == ("post", "delete")][1:]
    assert retried == [("post", "delete", "p1", "--permanent", "--confirm")], retried  # only the one still there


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


def test_vacuum_only_touched_tables():
    assert app.vacuum_tables([{"kind": "orphan"}, {"kind": "untracked"}]) == ["fileinfo"]
    assert app.vacuum_tables([{"kind": "jobs"}, {"kind": "deleted"}]) == ["fileinfo", "jobs", "posts"]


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
    """A path another live FileInfo row uses stays: Binday's own delete skips it, and a deleted message whose
    files are shared isn't handed to Mattermost (whose permanent delete would remove them)."""
    sess = SharedFake(shared={"o/1"}, eligible={"fi1", "p1"})
    sess.disk = {"/data/o/1": 10, "/data/o/2": 20, "/data/d/1": 30}
    seen = []
    app.apply(sess, [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["o/1", "o/2"]}],
              on_item=lambda it, st, freed, errs: seen.append((st, freed)))
    assert seen == [("deleted", 20)] and "/data/o/1" in sess.disk and "/data/o/2" not in sess.disk, (seen, sess.disk)
    sess.shared = {"d/1"}
    seen = []
    app.apply(sess, [{"kind": "deleted", "id": "p1", "label": "m", "paths": ["d/1"]}],
              on_item=lambda it, st, freed, errs: seen.append((st, errs)))
    assert seen[0][0] == "failed" and app.SHARED_FILES in seen[0][1][0], seen
    assert not [c for c in sess.mmctl_calls if c[:2] == ("post", "delete")] and "/data/d/1" in sess.disk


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
    sess.still = True
    real = app.still_eligible
    app.still_eligible = lambda s, it: True
    try:
        res = app.apply(sess, [{"kind": "orphan", "id": "fi1", "label": "o", "paths": ["c/1"]}])
    finally:
        app.still_eligible = real
    assert res["skipped"] == 1 and sess.disk == {"/data/c/1": 100}, (res, sess.disk)


def test_channel_cleans_its_leftover_file_rows():
    sess = FakeSession(eligible={"ch1"})
    sess.disk = {"/data/a/1": 100}
    app.apply(sess, [{"kind": "channel", "id": "ch1", "label": "c", "paths": ["a/1"]}])
    assert any(s.startswith("DELETE FROM fileinfo") and "= ANY(%s)" in s and p == (["a/1"],) for s, p in sess.sql), sess.sql


def test_dm_bin_skips_bots():
    sess = FakeSession(eligible=set())
    sess.t = {k: k for k in ("users", "channels", "bots")}
    app.deactivated_user_dms(sess)
    users_sql = next(s for s, _ in sess.sql if "FROM users" in s)
    assert "FROM bots" in users_sql, users_sql


def test_vacuum_never_waits_on_a_busy_table():
    sess = FakeSession(eligible=set())
    sess.t = {"fileinfo": "fileinfo"}
    app.vacuum(sess, ["fileinfo"])
    stmts = [s for s, _ in sess.sql]
    assert stmts[0].startswith("SET lock_timeout") and stmts[-1] == "RESET lock_timeout", stmts


def test_tidy_never_counts_as_disk():
    """Database tidies free no disk until VACUUM: their bytes are 0, the estimate lives in db_bytes."""
    class Cur(FakeSession):
        def execute(self, sql, params=()):
            self._one = (1200, 120) if "pg_class" in sql else (12,)
        def fetchone(self):
            return self._one
    sess = Cur(eligible=set())
    sess.t = {"jobs": "Jobs"}
    it = app.tidy_item(sess, "jobs")
    assert it["bytes"] == 0 and it["rows"] == 12 and it["db_bytes"] == 120, it


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
