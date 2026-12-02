#!/usr/bin/env python3
"""Binday for Mattermost: the web app (Flet), served from a container next to Mattermost.
See DESIGN.md and mockup/index.html.

  python gui.py            serve on BINDAY_HOST:BINDAY_PORT (default 127.0.0.1:8550)
  python gui.py --demo     synthetic server and data, nothing real is touched

Flow: Connect -> Scan (dry run) -> Review -> Confirm -> Collecting -> Results.
One app state is shared by every browser tab: the newest tab drives it, and a run keeps going
on the server if the tab closes. All deletion logic lives in app.py; this file is UI only.
"""

import hmac
from typing import List
import logging
import os
import sys
import threading
import time
from pathlib import Path

import flet as ft

import app as core

CONFIG_DIR = core.LOG_DIR
LOG_FILE = CONFIG_DIR / "binday.log"
LOG_SHOWN = LOG_FILE.as_posix().replace(Path.home().as_posix(), "~")  # never a home folder with a user name in it
FONT_FILE = "fonts/PublicSans.ttf"  # bundled in assets/ (SIL OFL, see assets/fonts/OFL.txt)
SOCKET_DEFAULT = "/var/tmp/mattermost_local.socket"  # mmctl's default for MMCTL_LOCAL_SOCKET_PATH

# ---------------------------------------------------------------- theme (DESIGN.md tokens)
# Custom tokens ride on spare ColorScheme roles so light/dark switch with the OS automatically.
LIGHT = dict(primary="#1C58D9", on_primary="#FFFFFF",
             secondary="#12807F", on_secondary="#FFFFFF",                 # bin: archived channels (teal)
             tertiary="#6B4A2E", on_tertiary="#FFFFFF",                   # bin: orphaned files (brown)
             tertiary_container="#E8B21A", on_tertiary_container="#2B2100",  # bin: DMs (yellow)
             error="#C8262E", on_error="#FFFFFF", error_container="#FBE9E9", on_error_container="#A61E25",
             surface="#FFFFFF", on_surface="#182033", on_surface_variant="#4B5568",
             outline="#D5DBE5", outline_variant="#E8ECF2",
             surface_container="#FFFFFF", surface_container_low="#F8F9FC", surface_container_lowest="#F4F6FA",
             inverse_surface="#1E325C", on_inverse_surface="#E8EEFA",     # rail navy / rail ink
             secondary_container="#2B4577", on_secondary_container="#B4C3E0",  # rail active / rail dim
             primary_fixed="#1E7B4F", secondary_fixed="#C8CFDA", tertiary_fixed="#5C6679",  # ok / kept / ink-3
             scrim="#0A101E")
DARK = dict(LIGHT, primary="#6F9BFF", on_primary="#06173D",
            secondary="#3FB8B5", on_secondary="#062221", tertiary="#B08560", on_tertiary="#1E1208",
            error="#EF5A5F", on_error="#2A0406", error_container="#3A1A1C", on_error_container="#FF9A9D",
            surface="#161C28", on_surface="#E8ECF4", on_surface_variant="#B0B9CB",
            outline="#2C3546", outline_variant="#222A39",
            surface_container="#161C28", surface_container_low="#1A2130", surface_container_lowest="#0F131C",
            inverse_surface="#131F3A", on_inverse_surface="#E3EAF8",
            secondary_container="#24396A", on_secondary_container="#A6B6D6",
            primary_fixed="#6BD49E", secondary_fixed="#384357", tertiary_fixed="#9AA4B8", scrim="#000000")

C = ft.Colors
INK, INK2, INK3 = C.ON_SURFACE, C.ON_SURFACE_VARIANT, C.TERTIARY_FIXED
LINE, LINE2, SURF, SURF2, GROUND = C.OUTLINE, C.OUTLINE_VARIANT, C.SURFACE, C.SURFACE_CONTAINER_LOW, C.SURFACE_CONTAINER_LOWEST
RAIL, RAIL_INK, RAIL_DIM, RAIL_ACTIVE = C.INVERSE_SURFACE, C.ON_INVERSE_SURFACE, C.ON_SECONDARY_CONTAINER, C.SECONDARY_CONTAINER
OK, KEPT, PRIMARY, RED = C.PRIMARY_FIXED, C.SECONDARY_FIXED, C.PRIMARY, C.ERROR
SIGNAL = "#5FD39A"   # rail-signal: the connected dot on the navy rail, the same in both themes
MIN_W, SHORT_H = 1000, 720  # below MIN_W the layout scrolls sideways; below SHORT_H tables get a fixed height

_LEFT, _ON_LEFT = C.TERTIARY, C.ON_TERTIARY  # brown: things left behind
_DB, _ON_DB = INK2, SURF                       # neutral: database rows, no files
KIND = {  # icon, chip bg, chip fg, short label, bin name, removes, stays
    "channel": (ft.Icons.INVENTORY_2_ROUNDED, C.SECONDARY, C.ON_SECONDARY, "Channel", "Archived channels",
                "The channel, its messages and every file posted in it", "Active channels, even empty ones"),
    "dm": (ft.Icons.PERSON_OFF_ROUNDED, C.TERTIARY_CONTAINER, C.ON_TERTIARY_CONTAINER, "DM", "Deactivated users' DMs",
           "Every message and file in DMs with deactivated users, both sides (the empty conversation stays)", "The user accounts, DMs between active users, and DMs with disabled bots"),
    "deleted": (ft.Icons.SPEAKER_NOTES_OFF_ROUNDED, _LEFT, _ON_LEFT, "Deleted", "Deleted messages",
                "Messages people deleted (Mattermost only hides them) and their files", "Every message still in a conversation"),
    "orphan": (ft.Icons.LINK_OFF_ROUNDED, _LEFT, _ON_LEFT, "Orphaned", "Orphaned files",
               "Files whose message is gone, or that an edit removed for good, and their records", "Avatars, plugins, uploads in drafts"),
    "upload": (ft.Icons.CLOUD_OFF_ROUNDED, _LEFT, _ON_LEFT, "Upload", "Abandoned uploads",
               "Uploads that never finished, started over a week ago and idle since", "Uploads in progress or recently resumed"),
    "untracked": (ft.Icons.FIND_IN_PAGE_ROUNDED, _LEFT, _ON_LEFT, "Untracked", "Untracked files",
                  "Files in attachment folders that no record points to, after a day", "Avatars, emoji, branding, plugins, exports"),
    "emoji": (ft.Icons.EMOJI_EMOTIONS_ROUNDED, _LEFT, _ON_LEFT, "Emoji", "Deleted emoji images",
              "Images Mattermost keeps after a custom emoji is deleted", "Every emoji still in use"),
    "history": (ft.Icons.HISTORY_ROUNDED, _DB, _ON_DB, "History", "Edit history",
                "Earlier versions of edited messages (no more Show edit history or restore)", "The current text of every message"),
    "jobs": (ft.Icons.WORK_HISTORY_ROUNDED, _DB, _ON_DB, "Jobs", "Old job records",
             "Records of finished background jobs, after 30 days", "Running and recent jobs"),
    "links": (ft.Icons.LINK_ROUNDED, _DB, _ON_DB, "Previews", "Link preview cache",
              "Cached previews on messages over 30 days old (fetched again when viewed)", "Previews on recent messages"),
}
SECTIONS = (("Conversations", ("channel", "dm", "deleted")), ("Leftover files", ("orphan", "upload", "untracked", "emoji")),
            ("Database tidy · frees space after VACUUM FULL", ("history", "jobs", "links")))
GROUPED = set(KIND) - {"channel", "dm"}  # one all-or-nothing row per bin in Review
PLURAL = {"channel": "archived channels", "dm": "DMs of deactivated users", "deleted": "deleted messages",
          "orphan": "orphaned files", "upload": "abandoned uploads", "untracked": "untracked files",
          "emoji": "deleted emoji images", "history": "edit history rows", "jobs": "old job records", "links": "cached link previews"}
ONE = {"channel": "archived channel", "dm": "DM of a deactivated user", "deleted": "deleted message",
       "orphan": "orphaned file", "upload": "abandoned upload", "untracked": "untracked file", "emoji": "deleted emoji image",
       "history": "edit history row", "jobs": "old job record", "links": "cached link preview"}


def counted(kind: str, n: int) -> str:
    return f"{n:,} {ONE[kind] if n == 1 else PLURAL[kind]}"


CHIP_LABEL = {"channel": "Channels", "dm": "DMs", "deleted": "Deleted", "orphan": "Orphans", "upload": "Uploads",
              "untracked": "Untracked", "emoji": "Emoji", "history": "History", "jobs": "Jobs", "links": "Previews"}
FILTERS = (("Channels", {"channel"}), ("DMs", {"dm"}), ("Leftovers", {"deleted", "orphan", "upload", "untracked", "emoji"}),
           ("Database", {"history", "jobs", "links"}))
LOCATION = {"dm": "DM channel", "orphan": "FileInfo", "deleted": "Posts", "upload": "Uploads",
            "untracked": "Attachments", "emoji": "emoji folder"}


assert set(KIND) == set(PLURAL) == set(ONE) == set(CHIP_LABEL) == set(core.KINDS) == set(core.KIND_TABLES), "a bin is missing a label"


def count_of(items) -> int:
    """How many things a group of items is: database rows for a tidy, else items."""
    return sum(i.get("rows", 1) for i in items)


def row_name(r) -> str:
    k = r[0]["kind"]
    return counted(k, count_of(r)) if k in GROUPED else r[0]["label"]


def db_legend(items, done=None) -> list:
    """One legend entry for all database-tidy rows: (swatch, pattern, label, count, size text)."""
    tidy = [i for i in items if i["kind"] in core.TIDY]
    if not tidy:
        return []
    rows = f"{count_of(tidy):,}" if done is None else (f"{done:,}" if done is not True else f"0 of {count_of(tidy):,}")
    return [(_DB, None, "Database rows", rows, f"≈ {gb(sum(i['db_bytes'] for i in tidy))} after VACUUM")]
STEPS = ("Connect", "Scan", "Review", "Collect")


# ---------------------------------------------------------------- small UI pieces

def spinner(size=16, color=None) -> ft.Container:
    return ft.Container(ft.ProgressRing(stroke_width=2 if size < 20 else 3, color=color), width=size, height=size)


def T(value, size=14, weight=None, color=None, **kw) -> ft.Text:
    return ft.Text(str(value), size=size, weight=weight, color=color, **kw)


def B(value, size=14, color=None) -> ft.Text:
    return T(value, size, ft.FontWeight.W_700, color)


def gb(n: float) -> str:
    return core.format_bytes(n)


def panel(content, padding=20, expand=False, width=None, height=None) -> ft.Container:
    return ft.Container(content=content, padding=padding, expand=expand, width=width, height=height,
                        bgcolor=SURF, border=ft.Border.all(1, LINE), border_radius=16,
                        clip_behavior=ft.ClipBehavior.ANTI_ALIAS)


def heading(title: str, sub: str) -> ft.Control:
    return ft.Column(spacing=6, controls=[
        ft.Semantics(content=T(title, 28, ft.FontWeight.W_800, INK), header=True, heading_level=1), T(sub, 15, color=INK2)])


GAP, HEAD_GAP, BAR_H = 16, 24, 58  # between blocks; title to body; footer bar height (same on every screen)


def title_row(title: str, sub: str, tools=()) -> ft.Control:
    return ft.Row([ft.Container(heading(title, sub), expand=True), *tools], spacing=10,
                  vertical_alignment=ft.CrossAxisAlignment.CENTER)


def note(icon, text) -> ft.Control:
    return ft.Row([ft.Icon(icon, size=18, color=INK2),
                   ft.Container(T(text, color=INK2, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), expand=True)],
                  spacing=8, expand=True)


def screen(head, body, left=(), right=(), scroll=False) -> ft.Control:
    """Every screen: title row, body blocks, then a footer bar (context on the left, actions on the right)."""
    content = ft.Column(list(body), spacing=GAP, expand=True, scroll=ft.ScrollMode.AUTO if scroll else None,
                        horizontal_alignment=ft.CrossAxisAlignment.STRETCH if scroll else None)
    bar = ft.Container(ft.Row([ft.Row(list(left), spacing=8, expand=True), *right], spacing=10,
                              vertical_alignment=ft.CrossAxisAlignment.CENTER),
                       height=BAR_H, padding=ft.Padding.only(top=14), border=ft.Border.only(top=ft.BorderSide(1, LINE)))
    return ft.Column([head, ft.Container(height=HEAD_GAP), content, ft.Container(height=GAP), bar], spacing=0, expand=True)


def section_title(icon, title: str) -> ft.Control:
    return ft.Row(spacing=10, controls=[ft.Icon(icon, color=PRIMARY, size=20), B(title, 15, INK)])


def chip(kind: str, size=26) -> ft.Container:
    icon, bg, fg = KIND[kind][:3]
    return ft.Container(ft.Icon(icon, color=fg, size=size * 0.65), width=size, height=size, bgcolor=bg,
                        border_radius=7 if size < 30 else 10, alignment=ft.Alignment(0, 0))


def bin_label(kind: str, text=None) -> ft.Control:
    return ft.Row(spacing=8, tight=True, controls=[chip(kind), T(text or KIND[kind][3], 13, color=INK)])


def swatch(color=None, pattern=None) -> ft.Container:
    return ft.Container(width=12, height=12, border_radius=3, bgcolor=color, gradient=pattern,
                        border=ft.Border.all(1, INK if pattern is XHATCH else INK2) if pattern else None)


def _stripes(color) -> ft.LinearGradient:
    return ft.LinearGradient(begin=ft.Alignment(-1, -1), end=ft.Alignment(-0.96, -0.85),
                             colors=[color, color, "#00000000", "#00000000"], stops=[0, 0.45, 0.45, 1],
                             tile_mode=ft.GradientTileMode.REPEATED)


HATCH = _stripes(KEPT)   # kept / skipped: not collected
XHATCH = _stripes(INK)   # failed: not collected (never red)


def btn(text, icon=None, on_click=None, kind="fill", disabled=False, small=False) -> ft.Control:
    pad = ft.Padding.symmetric(horizontal=12 if small else 18, vertical=7 if small else 10)
    shape = ft.RoundedRectangleBorder(radius=10 if small else 12)
    style = ft.ButtonStyle(padding=pad, shape=shape, text_style=ft.TextStyle(size=13 if small else 14, weight=ft.FontWeight.W_700, font_family="Public Sans"))
    if kind == "danger":
        # per-state colours: a fixed red would hide the disabled state
        style.bgcolor = {ft.ControlState.DISABLED: ft.Colors.with_opacity(0.12, INK), ft.ControlState.DEFAULT: RED}
        style.color = {ft.ControlState.DISABLED: ft.Colors.with_opacity(0.38, INK), ft.ControlState.DEFAULT: C.ON_ERROR}
        style.side = ring(INK)
        return ft.FilledButton(text, icon=icon, on_click=on_click, disabled=disabled, style=style)
    if kind == "outline":
        style.side, style.color = ring(PRIMARY, ft.BorderSide(1, LINE)), INK
        return ft.OutlinedButton(text, icon=icon, on_click=on_click, disabled=disabled, style=style)
    if kind == "text":
        style.side = ring(PRIMARY)
        return ft.TextButton(text, icon=icon, on_click=on_click, disabled=disabled, style=style)
    style.side = ring(INK)
    return ft.FilledButton(text, icon=icon, on_click=on_click, disabled=disabled, style=style)


def ring(color, rest=None) -> dict:
    """Button border per state: a 2px focus ring for keyboard users, `rest` otherwise."""
    return {ft.ControlState.FOCUSED: ft.BorderSide(2, color), ft.ControlState.DEFAULT: rest or ft.BorderSide(0, ft.Colors.TRANSPARENT)}


def pressable(content, on_click, radius, bgcolor=None, border=None, focus=PRIMARY, padding=None, width=None,
              disabled=False, tooltip=None) -> ft.Control:
    """A custom-drawn control that is a real button: reachable with Tab, a focus ring, a button to screen readers."""
    style = ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=radius), padding=padding or 0, bgcolor=bgcolor,
                           side=ring(focus, ft.BorderSide(1, border) if border else None), overlay_color=ft.Colors.with_opacity(0.08, INK))
    return ft.TextButton(content=content, on_click=on_click, style=style, width=width, disabled=disabled, tooltip=tooltip)


def outline(focused=False):
    return ft.OutlineInputBorder(side=ft.BorderSide(2 if focused else 1, PRIMARY if focused else LINE), border_radius=10)


def borders():
    return {ft.ControlState.DEFAULT: outline(), ft.ControlState.FOCUSED: outline(True)}


def field(label, value="", password=False, helper=None, hint=None, width=None, expand=False) -> ft.TextField:
    return ft.TextField(label=label, value=value, password=password, can_reveal_password=password, hint_text=hint,
                        helper=helper, width=width, expand=expand, border=borders(), text_size=14, dense=True,
                        content_padding=ft.Padding.symmetric(horizontal=14, vertical=14))


def filter_chip(text, selected, on_click, color=None) -> ft.Control:
    parts = ([swatch(color)] if color else []) + [T(text, 13, ft.FontWeight.W_600, SURF if selected else INK)]
    return ft.Semantics(content=pressable(ft.Row(parts, spacing=7, tight=True), on_click, 9, INK if selected else SURF,
                                  INK if selected else LINE, padding=ft.Padding.symmetric(horizontal=13, vertical=7)),
                        selected=selected)


def tag(text) -> ft.Container:
    return ft.Container(T(text, 11, ft.FontWeight.W_700, INK2), padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                        border_radius=6, bgcolor=SURF2, border=ft.Border.all(1, LINE))


def load_bar(segments) -> ft.Control:
    """segments: list of (weight, color, pattern, fill) ; fill = list of (weight, color, pattern) inside a track."""
    def block(w, color, pattern=None, inner=None):
        content = ft.Row([block(iw, ic, ip) for iw, ic, ip in inner if iw > 0], spacing=0) if inner else None
        return ft.Container(expand=max(1, round(w * 1000)), height=20, bgcolor=color, gradient=pattern, content=content)
    blocks = [block(*s) for s in segments if s[0] > 0]
    return ft.Container(ft.Row(blocks, spacing=3), border_radius=6, clip_behavior=ft.ClipBehavior.ANTI_ALIAS)


def legend(entries) -> ft.Control:
    """entries: (color, pattern, label, count, size_text)"""
    out = []
    for color, pattern, label, count, size_text in entries:
        out.append(ft.Row(spacing=8, tight=True, controls=[
            swatch(color, pattern), T(label, 13, color=INK), B(count, 13, INK),
            T(f"· {size_text}" if size_text else "", 13, color=INK2)]))
    return ft.Row(out, spacing=24, wrap=True)


def size_cell(nbytes, max_bytes, kept=False) -> ft.Control:
    w = max(3, round(100 * nbytes / max_bytes)) if max_bytes else 3
    return ft.Row(alignment=ft.MainAxisAlignment.END, spacing=10, controls=[
        ft.Container(width=w, height=8, border_radius=3, bgcolor=KEPT if kept else INK),
        T(gb(nbytes), color=INK2 if kept else INK)])


def footer(icon, text) -> ft.Container:
    return ft.Container(ft.Row([ft.Icon(icon, size=16, color=INK2), T(text, 12, color=INK2)], spacing=8),
                        padding=ft.Padding.symmetric(horizontal=14, vertical=9), bgcolor=SURF2,
                        border=ft.Border.only(top=ft.BorderSide(1, LINE)))


def table(columns, rows, checkbox=False, on_select_all=None) -> ft.DataTable:
    return ft.DataTable(
        columns=[ft.DataColumn(T(c.upper(), 12, ft.FontWeight.W_700, INK2), numeric=c in ("Files", "Size", "Freed"))
                 for c in columns],
        rows=rows, show_checkbox_column=checkbox, on_select_all=on_select_all, heading_row_color=SURF2,
        heading_row_height=40, data_row_min_height=42, data_row_max_height=42, column_spacing=20,
        horizontal_margin=14, divider_thickness=1, horizontal_lines=ft.BorderSide(1, LINE2), expand=True)


def what_to_do(status: str, errors) -> str:
    text = " ".join(errors).lower()
    if status == "skipped":
        return "Nothing. It changed after the scan, so it was left as it was."
    if "still uses its files" in text:
        return "Nothing. Kept on purpose: deleting it would remove files another message still shows."
    if "post delete" in text:
        return "Set EnableAPIPostDeletion = true (or run mmctl in local mode), then scan again."
    if "channel delete" in text:
        return "Check that channel deletion is enabled, then scan again."
    if "permission" in text:
        return "Fix file ownership in the data directory, then scan again."
    return "See the log for details, then scan again."


def mark(size=52) -> ft.Control:
    """The Binday mark. The tile is navy like the rail: a hairline on its edge keeps its shape there
    (tile = 13..243 of 256 px, corner radius 200/1024 of the full mark)."""
    k = size / 52
    return ft.Stack(width=size, height=size, controls=[
        ft.Image(src="brand/mark-256.png", width=size, height=size, tooltip="Binday for Mattermost",
                 semantics_label="Binday for Mattermost"),
        ft.Container(left=2.6 * k, top=2.6 * k, width=46.8 * k, height=46.8 * k, border_radius=10.2 * k,
                     border=ft.Border.all(1, ft.Colors.with_opacity(0.35, RAIL_INK)))])


def notice(page: ft.Page, icon, title: str, text: str, body=(), action=None) -> None:
    """A whole-page message on the ground: the password gate, a missing password, another tab in charge."""
    page.controls.clear()
    width = min(460, (page.width or 1280) - 48)
    page.add(ft.Container(expand=True, alignment=ft.Alignment(0, 0), padding=24, content=panel(width=width, padding=28, content=ft.Column(
        tight=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            ft.Row([mark(44), ft.Container(expand=True), ft.Icon(icon, size=22, color=INK2)]),
            ft.Container(height=22), T(title, 22, ft.FontWeight.W_800, INK), ft.Container(height=6), T(text, 15, color=INK2),
            *[ft.Container(c, margin=ft.Margin.only(top=20)) for c in body],
            *([ft.Container(ft.Row([action], alignment=ft.MainAxisAlignment.END), margin=ft.Margin.only(top=24))] if action else [])]))))
    page.update()


# ---------------------------------------------------------------- the app

class PurgeApp:
    def __init__(self, page: ft.Page, demo: bool = False):
        self.demo = demo
        self.page = None
        self.settings = core.Settings.from_env()
        self.sess = None
        self.step, self.max_step, self.locked = 0, 0, False
        self.server_name, self.server_state = "", ""
        self._last_paint = 0.0
        # connect: every section's latest check rows, {"files"|"database"|"mmctl": [(ok, title, detail)]}
        self.results, self.testing, self.connecting = {}, set(), False
        # scan
        self.kinds = set(KIND) - {"history", "untracked"}  # opt in: edit history changes what users see,
        self.nested = []                                    # and untracked files are judged from the disk alone
        self.scanning, self.stop_scan = False, False
        self.scan_msg, self.scan_started = "", 0.0
        self.found = []
        self.scan_done_kinds = set()
        self.items = []
        self.deletion_enabled, self.post_problem = None, None
        # review
        self.rows, self.selected = [], set()
        self.filter_kind, self.search = None, ""
        self.vacuum_after = False
        # collect / results
        self.route, self.route_status, self.current = [], {}, None
        self.collect_started, self.result = 0.0, None
        self.storage_before = self.storage_after = 0
        self.results_filter, self.vacuum_ran = "problems", False
        self.attach(page)
        self._on_connect()  # read-only: the setup is checked as soon as Binday opens

    # ----------------------------------------------------------------- plumbing
    def attach(self, page: ft.Page):
        """Show the app on this tab. The tab it was on before gets a note and a way to take it back."""
        old, self.page = self.page, page
        self.f_search = field(None, hint="Filter by name", width=180, value=self.search)
        self.f_search.prefix_icon = ft.Icons.SEARCH_ROUNDED
        self.f_search.content_padding = ft.Padding.symmetric(horizontal=12, vertical=8)
        self.f_search.on_change = self._on_search
        self.body = ft.Container(expand=True, padding=ft.Padding.only(left=40, right=40, top=32, bottom=20))
        self.rail = ft.Container(width=104, bgcolor=RAIL, padding=ft.Padding.only(top=18, bottom=16))
        self.frame = ft.Container(ft.Row([self.rail, self.body], spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH))
        page.controls.clear()
        page.add(ft.Row([self.frame], scroll=ft.ScrollMode.ALWAYS, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH))
        self.paint()
        if old is not None and old is not page:
            try:
                old.pop_dialog()  # a half-typed confirmation must not stay live on the old tab
            except Exception:
                pass
            notice(old, ft.Icons.TAB_ROUNDED, "Binday is open in another tab",
                   "One tab drives Binday at a time, so two people can't delete at once. "
                   "Anything running carries on there.",
                   action=btn("Use Binday here", ft.Icons.ARROW_FORWARD_ROUNDED, lambda e: self.attach(old)))

    def paint(self, force=True):
        """Rebuild the current screen. Progress callbacks pass force=False and are throttled.
        Never raises: a closed tab must not stop a scan or a deletion running on the server."""
        now = time.monotonic()
        if not force and now - self._last_paint < 0.4:
            return
        self._last_paint = now
        try:
            self.frame.width = max(self.page.width or 1280, MIN_W)
            self.rail.content = self._rail()
            self.body.content = [self._connect, self._scan, self._review, self._collect][self.step]()
            self.page.update()
        except Exception:
            logging.debug("Repaint skipped", exc_info=True)

    def _short(self) -> bool:
        return (self.page.height or 800) < SHORT_H

    def go(self, step):
        if self.locked or step > self.max_step:
            return
        self.step = step
        self.paint()

    def toast(self, msg):
        self.page.show_dialog(ft.SnackBar(T(msg, color=C.ON_INVERSE_SURFACE), bgcolor=RAIL, show_close_icon=True))

    def _rail(self) -> ft.Control:
        steps = []
        for i, name in enumerate(STEPS):
            on, done = i == self.step, i < self.step or (i < self.max_step and i != self.step)
            if self.step == 3 and i < 3:
                done = True
            if on and self.locked:
                num, name = spinner(22, C.WHITE), "Collecting"
            elif done and not on:
                num = ft.Icon(ft.Icons.CHECK_ROUNDED, size=26, color=RAIL_INK)
            else:
                num = T(i + 1, 26, ft.FontWeight.W_800, C.WHITE if on else RAIL_DIM)
            color = C.WHITE if on else (RAIL_INK if done else RAIL_DIM)
            face = ft.Column([ft.Container(num, height=30, alignment=ft.Alignment(0, 0)), T(name, 12, ft.FontWeight.W_600, color)],
                             spacing=3, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
            steps.append(ft.Semantics(content=pressable(
                ft.Container(face, padding=ft.Padding.symmetric(vertical=10)), (lambda e, s=i: self.go(s)), 14,
                RAIL_ACTIVE if on else None, focus=RAIL_INK, width=84,
                disabled=self.locked or i > self.max_step,
                tooltip=None if i <= self.max_step else "Finish the previous step first"), selected=on, label=f"Step {i + 1}: {name}"))
        status = []
        if self.server_name:
            status = [ft.Container(width=8, height=8, border_radius=4, bgcolor=SIGNAL if self.server_state == "connected" else RAIL_INK),
                      ft.Container(T(self.server_name, 12, ft.FontWeight.W_600, RAIL_INK, text_align=ft.TextAlign.CENTER,
                                     max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), width=88, tooltip=self.server_name),
                      T(self.server_state, 11, color=RAIL_DIM)]
        return ft.Column(horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=4, controls=[
            ft.Container(mark(), margin=ft.Margin.only(bottom=18)),
            *steps, ft.Container(expand=True),
            ft.Column(status, spacing=3, horizontal_alignment=ft.CrossAxisAlignment.CENTER, width=88)])

    # ----------------------------------------------------------------- 1. Connect
    SECTIONS = (("files", ft.Icons.FOLDER_OUTLINED, "Data directory"), ("database", ft.Icons.STORAGE_ROUNDED, "Database"),
                ("mmctl", ft.Icons.TERMINAL_ROUNDED, "mmctl"))
    TEST_NAMES = {k: name for k, _, name in SECTIONS}
    TESTS = {"files": "test_files", "database": "test_database", "mmctl": "test_mmctl"}

    def _setting_rows(self, key) -> list:
        """What this section is set to: (label, value)."""
        s = self.settings
        if key == "files":
            return [("Path", s.data_dir), ("Binday runs as", core._uid())]
        if key == "database":
            try:
                pw = "Set" if core.psycopg2.extensions.parse_dsn(s.pg).get("password") else "Not set"
            except Exception:
                pw = "–"
            return [("Connection", s.db_label() if s.pg else "Not set"), ("Password", pw)]
        return [("Local-mode socket", os.environ.get("MMCTL_LOCAL_SOCKET_PATH") or SOCKET_DEFAULT),
                ("Login instead", f"{s.mm_server} · token {'set' if s.mm_token else 'not set'}" if s.mm_server else
                 "Not set (only needed without local mode)")]

    def _section(self, key, icon, title, grow=True) -> ft.Control:
        rows = []
        for label, value in self._setting_rows(key):
            rows.append(ft.Container(ft.Column([
                T(label, 12, ft.FontWeight.W_600, INK2),
                T(value, color=INK, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                  tooltip=value if len(value) > 36 else None)], spacing=2),
                padding=ft.Padding.symmetric(vertical=10), border=ft.Border.only(top=ft.BorderSide(1, LINE2))))
        return panel(ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            ft.Container(ft.Row([section_title(icon, title), ft.Container(expand=True), *self._section_badge(key),
                                 self._test_button(key)], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                         padding=ft.Padding.only(bottom=10)),
            *rows]), padding=20, expand=grow)

    def _connect(self) -> ft.Control:
        (files, database), mmctl = (self._section(*s) for s in self.SECTIONS[:2]), self._section(*self.SECTIONS[2], grow=False)
        check_rows = []
        for key, _, name in self.SECTIONS:
            if key in self.testing:
                check_rows.append(ft.Container(ft.Row([spinner(18, PRIMARY), T(f"Checking {name}…", color=INK2)], spacing=12),
                                               padding=ft.Padding.symmetric(vertical=11), border=ft.Border.only(bottom=ft.BorderSide(1, LINE2))))
            else:
                check_rows += [self._check_row(*c) for c in self.results.get(key, [])]
        if not check_rows:
            check_rows = [T("Binday checks the data directory, the database and mmctl. Nothing on the server changes.", 13, color=INK2)]
        connected = self.max_step >= 1 and not self.connecting
        wide = (self.page.width or 1280) >= 1200  # logical px: three columns; narrower windows stack
        status = panel(ft.Column(spacing=0, controls=[
            section_title(ft.Icons.LAN_OUTLINED, "Checks"), ft.Container(height=8), ft.Column(check_rows, spacing=0)]),
            width=340 if wide else None)
        stretch = ft.CrossAxisAlignment.STRETCH
        forms = ft.Row([files, database], spacing=GAP, vertical_alignment=stretch, intrinsic_height=True)
        if wide:
            body = [ft.Row([ft.Column([forms, mmctl], spacing=GAP, expand=True, horizontal_alignment=stretch), status],
                           spacing=GAP, vertical_alignment=ft.CrossAxisAlignment.START)]
        else:  # narrow: the result rides above the settings as a strip of chips, so it's never below the fold
            body = ([self._check_strip()] if (self.results or self.testing) else []) + [forms, mmctl]
        head = title_row("Check the setup", "Binday runs next to Mattermost. Nothing on the server changes until you confirm a deletion.")
        return screen(head, body, scroll=True,
                      right=[btn("Check again" if connected else "Connect",
                                 ft.Icons.REFRESH_ROUNDED if connected else ft.Icons.POWER_ROUNDED,
                                 self._on_connect, "outline" if connected else "fill", disabled=self.connecting or self.locked),
                             *([btn("Continue", ft.Icons.ARROW_FORWARD_ROUNDED, lambda e: self.go(1))] if connected else [])])

    # ---- per-section Check buttons
    def _test_button(self, key) -> ft.Control:
        if key in self.testing:
            return ft.Row([spinner(16, PRIMARY), T("Checking…", 13, ft.FontWeight.W_600, INK2)], spacing=8, tight=True)
        return btn("Check", ft.Icons.PLAY_CIRCLE_OUTLINE_ROUNDED, lambda e, k=key: self._on_test(k), "outline", small=True,
                   disabled=self.connecting)

    def _section_badge(self, key) -> list:
        """A small Passed / Failed / Warning mark beside a section's button (same row, so panel heights don't move)."""
        rows = [] if key in self.testing else self.results.get(key, [])
        if not rows:
            return []
        ok, _, _, hover = self._summary(self.TEST_NAMES[key], rows)
        icon, color, word = {True: (ft.Icons.CHECK_CIRCLE_ROUNDED, OK, "Passed"), False: (ft.Icons.CANCEL_OUTLINED, INK, "Failed"),
                             None: (ft.Icons.WARNING_AMBER_ROUNDED, INK, "Warning")}[ok]
        return [ft.Container(ft.Row([ft.Icon(icon, color=color, size=18), T(word, 13, ft.FontWeight.W_600, INK)], spacing=6, tight=True),
                             tooltip=hover)]

    @staticmethod
    def _summary(name, rows):
        """One line for a section: all passed, or the first problem; every row's detail on hover."""
        bad = [r for r in rows if r[0] is False] or [r for r in rows if r[0] is None]
        hover = chr(10).join(f"{'✓' if ok else '!' if ok is None else '✗'} {t}: {d}" for ok, t, d in rows)
        if not bad:
            return True, f"{name}: {len(rows)} check{'s' if len(rows) != 1 else ''} passed", ", ".join(t for _, t, _ in rows), hover
        ok, title, detail = bad[0]
        more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
        head = title if title.lower().startswith(name.lower()) else f"{name}: {title}"  # no "Database: Database …"
        return ok, head + more, detail, hover

    def _on_test(self, key):
        self.testing.add(key)
        self.paint()
        self.page.run_thread(self._test_worker, key)

    def _test_worker(self, key):
        try:
            self.results[key] = getattr(core, self.TESTS[key])(self.settings)
        except Exception as ex:
            logging.exception("Check %s failed", key)
            self.results[key] = [(False, "Check failed", core._short(ex))]
        self.testing.discard(key)
        self.paint()

    def _check_strip(self) -> ft.Control:
        icons = {True: (ft.Icons.CHECK_CIRCLE_ROUNDED, OK), False: (ft.Icons.CANCEL_OUTLINED, INK),
                 None: (ft.Icons.WARNING_AMBER_ROUNDED, INK)}
        chips = []
        for key, _, name in self.SECTIONS:
            if key in self.testing:
                chips.append((spinner(16, PRIMARY), f"Checking {name}…", None))
            elif self.results.get(key):
                ok, head, _, hover = self._summary(name, self.results[key])
                chips.append((ft.Icon(icons[ok][0], color=icons[ok][1], size=18), head, hover))
        return ft.Row(wrap=True, spacing=8, run_spacing=8, controls=[
            ft.Container(ft.Row([icon, T(title, 13, ft.FontWeight.W_600, INK)], spacing=8, tight=True), tooltip=detail,
                         padding=ft.Padding.symmetric(horizontal=12, vertical=8), border_radius=10, bgcolor=SURF,
                         border=ft.Border.all(1, LINE)) for icon, title, detail in chips])

    @staticmethod
    def _check_row(ok, title, detail) -> ft.Control:
        icon, color = {True: (ft.Icons.CHECK_CIRCLE_ROUNDED, OK), False: (ft.Icons.CANCEL_OUTLINED, INK),
                       None: (ft.Icons.WARNING_AMBER_ROUNDED, INK)}[ok]
        return ft.Container(ft.Row([ft.Icon(icon, color=color, size=21),
                                    ft.Column([T(title, weight=ft.FontWeight.W_600, color=INK),
                                               T(detail, 13, color=INK2)], spacing=1, expand=True)],
                                   spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
                            padding=ft.Padding.symmetric(vertical=11), border=ft.Border.only(bottom=ft.BorderSide(1, LINE2)))

    def _on_connect(self, e=None):
        if self.scanning or self.locked or self.connecting:
            return
        self.connecting, self.max_step = True, 0
        self.testing = {k for k, _, _ in self.SECTIONS}
        self.paint()
        self.page.run_thread(self._connect_worker)

    def _connect_worker(self):
        if self.sess:
            self.sess.close()
            self.sess = None
        for key in self.TESTS:
            self._test_worker(key)
        ready = all(ok is not False for ok, _, _ in self.results["files"] + self.results["database"])
        try:
            if ready:
                self.sess = core.Session(self.settings)
                self.deletion_enabled = core.channel_deletion_enabled(self.sess)
                self.post_problem = core.post_deletion_problem(self.sess)
                self.storage_before = core.storage_usage(self.sess)
                self.server_name, self.server_state = core.site_name(self.sess), "connected"
                self.max_step, self.items, self.rows, self.found, self.nested, self.selected = 1, [], [], [], [], set()
            else:
                self.server_name = ""
        except Exception as ex:
            logging.exception("Connect failed")
            self.results["database"] = self.results["database"] + [(False, "Couldn't connect", core._short(ex))]
            self.server_name = ""
        self.connecting = False
        self.paint()

    # ----------------------------------------------------------------- 2. Scan
    def _scan(self) -> ft.Control:
        counts = {k: [0, 0, 0] for k in KIND}  # items (rows for a tidy), files, bytes (table space for a tidy)
        for it in self.found:
            c = counts[it["kind"]]
            c[0] += it.get("rows", 1); c[1] += len(it["paths"]); c[2] += it["bytes"] or it.get("db_bytes", 0)
        current = next((k for k in core.KINDS if k in self.kinds and k not in self.scan_done_kinds), None) if self.scanning else None

        header = ft.Container(ft.Row([ft.Container(width=40 + 36 + 14), *[ft.Container(B(h.upper(), 12, INK2), width=w, expand=x, alignment=ft.Alignment(1, 0) if h in ("Items", "Files", "Size") else None)
                              for h, w, x in (("Bin · what it removes", None, True),
                                              ("Items", 64, False), ("Files", 64, False), ("Size", 140, False))]], spacing=14),
                              bgcolor=SURF2, padding=ft.Padding.symmetric(horizontal=14, vertical=11),
                              border=ft.Border.only(bottom=ft.BorderSide(1, LINE)))
        rows = [header]
        for title, kinds in SECTIONS:
            rows.append(ft.Container(T(title.upper(), 11, ft.FontWeight.W_700, INK2), bgcolor=SURF2,
                                     padding=ft.Padding.only(left=14, right=14, top=8, bottom=6),
                                     border=ft.Border.only(bottom=ft.BorderSide(1, LINE2))))
            for kind in kinds:
                icon, bg, fg, short, name, removes, stays = KIND[kind]
                items, files, size = counts[kind]
                approx = "≈ " if kind in core.TIDY else ""
                on = kind in self.kinds
                if not on:
                    tail = [T("Skipped", color=INK2)]
                    cells = ("–", "–")
                elif kind in self.scan_done_kinds:
                    tail = [B(approx + gb(size), 14, INK), ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, color=OK, size=18)]
                    cells = (items, files)
                elif kind == current:
                    tail = [B(approx + gb(size), 14, INK), spinner(16, OK)]
                    cells = (items, files)
                else:
                    tail = [T("Waiting" if self.scanning else "Not scanned", color=INK2)]
                    cells = ("–", "–")
                rows.append(ft.Container(ft.Row(spacing=14, controls=[
                    ft.Checkbox(value=on, disabled=self.scanning, on_change=lambda e, k=kind: self._toggle_kind(k)),
                    chip(kind, 36),
                    ft.Container(ft.Column([B(name, 15, INK), T(removes, 13, color=INK2),
                                            T(f"Keeps {stays[0].lower() + stays[1:]}", 12, color=INK2)], spacing=1), expand=True),
                    ft.Container(B(f"{cells[0]:,}" if isinstance(cells[0], int) else cells[0], 14, INK), width=64, alignment=ft.Alignment(1, 0)),
                    ft.Container(T(f"{cells[1]:,}" if isinstance(cells[1], int) else cells[1], color=INK), width=64, alignment=ft.Alignment(1, 0)),
                    ft.Container(ft.Row(tail, spacing=6, alignment=ft.MainAxisAlignment.END), width=140)]),
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    border=ft.Border.only(bottom=ft.BorderSide(1, LINE2)) if kind != "links" else None))
        bins = panel(ft.Column(rows, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH), padding=0)

        head = title_row("Choose what to collect",
                         "A scan only reads. It lists each item and measures it on disk, so you can review before anything is deleted.")
        blocks = [bins]
        total = sum(c[2] for k, c in counts.items() if k not in core.TIDY)
        if self.scanning or self.found:
            elapsed = int(time.monotonic() - self.scan_started) if self.scanning else 0
            prog = panel(ft.Column(spacing=10, controls=[
                ft.Row([B(self.scan_msg or "Starting…", 14, INK), ft.Container(expand=True),
                        T(f"{elapsed // 60} min {elapsed % 60:02d} s" if self.scanning else "", color=INK2)]),
                ft.ProgressBar(value=None if self.scanning else 1, color=PRIMARY, bgcolor=LINE2, bar_height=6, border_radius=3)]),
                padding=ft.Padding.symmetric(horizontal=22, vertical=16))
            recent = list(reversed(self.found[-30:]))  # fewer controls per repaint keeps the scan screen responsive
            found_rows = [ft.Container(ft.Row(spacing=14, controls=[
                ft.Container(bin_label(it["kind"], it["label"]), expand=2), ft.Container(T(it["group"], color=INK2), expand=1),
                ft.Container(T(f"{it['rows']:,} rows" if "rows" in it else f"{len(it['paths'])} file{'s' if len(it['paths']) != 1 else ''}",
                               color=INK), width=90, alignment=ft.Alignment(1, 0)),
                ft.Container(B(f"≈ {gb(it['db_bytes'])}" if "rows" in it else gb(it["bytes"]), 14, INK), width=110, alignment=ft.Alignment(1, 0))]),
                padding=ft.Padding.symmetric(horizontal=16, vertical=8), border=ft.Border.only(bottom=ft.BorderSide(1, LINE2)))
                for it in recent]
            found = panel(ft.Column(spacing=0, height=300, controls=[
                ft.Container(ft.Row([B("Found so far", 14, INK), T(f"{len(self.found)} items · {gb(total)} · newest first", color=INK2)], spacing=10),
                             padding=ft.Padding.symmetric(horizontal=16, vertical=12), border=ft.Border.only(bottom=ft.BorderSide(1, LINE))),
                ft.ListView(found_rows, expand=True)]), padding=0)
            blocks = [prog, bins, found]
        return screen(head, blocks, scroll=True, left=[note(ft.Icons.VISIBILITY_OUTLINED, "Dry run · nothing is deleted at this step")],
                      right=[btn("Stop scan", ft.Icons.STOP_CIRCLE_OUTLINED, self._on_stop, "outline") if self.scanning else
                             btn("Scan again" if self.found else "Run dry-run scan", ft.Icons.RADAR_ROUNDED, self._on_scan,
                                 "outline" if self.found else "fill", disabled=not self.kinds),
                             btn("Review", ft.Icons.ARROW_FORWARD_ROUNDED, lambda e: self.go(2),
                                 disabled=self.scanning or self.max_step < 2)])

    def _toggle_kind(self, kind):
        self.kinds ^= {kind}
        self.paint()

    def _on_scan(self, e=None):
        if self.scanning or self.locked:
            return
        self.collected = False
        self.scanning, self.stop_scan, self.found, self.scan_done_kinds = True, False, [], set()
        self.scan_started, self.scan_msg, self.max_step = time.monotonic(), "", 1
        self.paint()
        self.page.run_thread(self._scan_worker, set(self.kinds))

    def _on_stop(self, e=None):
        self.stop_scan = True
        self.scan_msg = "Stopping after the current item…"
        self.paint()

    def _scan_worker(self, kinds):
        class Stopped(Exception):
            pass

        def progress(msg):
            if self.stop_scan:
                raise Stopped()
            self.scan_msg = msg
            self.paint(force=False)

        def on_item(it):
            # kinds are scanned in order; seeing a later kind means the earlier ones are done
            for k in core.KINDS:
                if k == it["kind"]:
                    break
                self.scan_done_kinds.add(k)
            self.found.append(it)
            progress(f"Measuring {it['label']}")

        try:
            self.sess.errors.clear()
            found = core.scan(self.sess, kinds, progress=progress, on_item=on_item)
            self.items = [it for it in found if not it.get("inside")]
            self.nested = [it for it in found if it.get("inside")]  # go with their channel/DM unless it's kept
            self.scan_done_kinds = set(kinds)
            self.scan_msg = f"Dry run finished {time.strftime('%H:%M')}"
            if self.sess.errors:
                self.scan_msg += f" · {self.sess.errors[-1]}"
            self._build_rows()
            self.max_step = 2
        except Stopped:
            self.items, self.scan_msg = [], "Scan stopped. Nothing was deleted."
        except Exception as ex:
            logging.exception("Scan failed")
            self.items, self.scan_msg = [], f"Scan failed: {ex}"
        self.scanning = False
        if self.max_step == 2:
            self.step = 2
        self.paint()

    # ----------------------------------------------------------------- 3. Review
    def _build_rows(self):
        rows = [[it] for it in self.items if it["kind"] not in GROUPED]
        for k in KIND:  # ponytail: leftovers and database tidies are one all-or-nothing row each; thousands of rows are slow
            group = [it for it in self.items if it["kind"] == k and k in GROUPED]
            if group:
                rows.append(group)
        rows.sort(key=lambda r: -sum(i["bytes"] for i in r))
        for n, r in enumerate(rows, 1):
            for it in r:
                it["plan"] = n
        deleted_plan = next((r[0]["plan"] for r in rows if r[0]["kind"] == "deleted"), None)
        for it in self.nested:
            it["plan"] = deleted_plan
        self.rows = rows
        self.selected = set(range(len(rows)))
        self.filter_kind, self.search, self.f_search.value = None, "", ""

    def _sel_items(self):
        sel = [it for i in sorted(self.selected) for it in self.rows[i]]
        deleted_row = next((i for i, r in enumerate(self.rows) if r[0]["kind"] == "deleted"), None)
        if deleted_row is not None and deleted_row in self.selected:
            # deleted messages inside a kept channel or DM still go, as part of the Deleted messages bin
            kept = {r[0]["id"] for i, r in enumerate(self.rows) if i not in self.selected and r[0]["kind"] in ("channel", "dm")}
            sel += core.collectable(self.nested, kept)
        return sel

    def _review(self) -> ft.Control:
        found_bytes = sum(it["bytes"] for it in self.items)
        sel = self._sel_items()
        by_kind = {k: [it for it in sel if it["kind"] == k] for k in KIND}
        kept = [it for i, r in enumerate(self.rows) if i not in self.selected for it in r]
        sel_bytes, kept_bytes = sum(it["bytes"] for it in sel), sum(it["bytes"] for it in kept)
        found_bytes = max(found_bytes, sel_bytes + kept_bytes)  # nested deleted messages can add to a kept channel
        segs = [(sum(i["bytes"] for i in by_kind[k]) / found_bytes if found_bytes else 0, KIND[k][1], None, None) for k in KIND]
        segs.append((kept_bytes / found_bytes if found_bytes else 0, None, HATCH, None))
        load = panel(ft.Column(spacing=12, controls=[
            ft.Row(vertical_alignment=ft.CrossAxisAlignment.END, controls=[
                T(gb(sel_bytes), 32, ft.FontWeight.W_800, INK), T(f"selected to reclaim, of {gb(found_bytes)} found", color=INK2),
                ft.Container(expand=True),
                T(f"{len(sel):,} items · {sum(len(i['paths']) for i in sel):,} files selected", color=INK2)]),
            load_bar(segs),
            legend([(KIND[k][1], None, CHIP_LABEL[k], f"{count_of(by_kind[k]):,}", gb(sum(i["bytes"] for i in by_kind[k])))
                    for k in KIND if k not in core.TIDY and any(i["kind"] == k for i in self.items)] + db_legend(sel)
                   + ([(None, HATCH, "Kept", len(kept), gb(kept_bytes))] if kept else []))]),
            padding=ft.Padding.only(left=22, right=22, top=18, bottom=16))

        counts = {k: count_of([it for it in self.items if it["kind"] == k]) for k in KIND}
        filters = ft.Row(spacing=8, controls=[
            filter_chip(f"All {len(self.rows):,}", self.filter_kind is None, lambda e: self._set_filter(None)),
            *[filter_chip(f"{name} {sum(1 for r in self.rows if r[0]['kind'] in kinds):,}", self.filter_kind == name,
                          lambda e, n=name: self._set_filter(n), KIND[next(iter(kinds))][1])
              for name, kinds in FILTERS if any(it["kind"] in kinds for it in self.items)]])
        toolbar = ft.Row([filters, ft.Container(expand=True), self.f_search,
                          btn("Select none" if self._all_visible_selected() else "Select all", None,
                              lambda e: self._select_all(not self._all_visible_selected()), "text", small=True)])

        max_bytes = max((sum(i["bytes"] for i in r) for r in self.rows), default=0)
        drows, shown = [], 0
        for idx, r in enumerate(self.rows):
            first = r[0]
            name = row_name(r)
            if self.filter_kind and first["kind"] not in dict(FILTERS)[self.filter_kind]:
                continue
            if self.search and self.search.lower() not in name.lower():
                continue
            shown += 1
            on = idx in self.selected
            files = sum(len(i["paths"]) for i in r)
            missing = sum(i["missing"] for i in r)
            nbytes = sum(i["bytes"] for i in r)
            name_cell = ft.Row([T(name, weight=ft.FontWeight.W_600, color=INK if on else INK2)] + ([tag("Kept")] if not on else []), spacing=8)
            drows.append(ft.DataRow(selected=on, on_select_change=lambda e, i=idx: self._toggle_row(i), cells=[
                ft.DataCell(T(f"#{first['plan']:03d}", 12, ft.FontWeight.W_600, INK3)),
                ft.DataCell(name_cell),
                ft.DataCell(bin_label(first["kind"])),
                ft.DataCell(T(LOCATION.get(first["kind"], first["group"]), color=INK2 if not on else INK)),
                ft.DataCell(ft.Row([T(f"{files:,}" if files else "–", color=INK if on else INK2)] + ([tag(f"{missing} missing")] if missing else []),
                                   spacing=8, alignment=ft.MainAxisAlignment.END)),
                ft.DataCell(ft.Row([T(f"≈ {gb(sum(i['db_bytes'] for i in r))} of table", color=INK2)], alignment=ft.MainAxisAlignment.END)
                            if first["kind"] in core.TIDY else size_cell(nbytes, max_bytes, kept=not on))]))
        tbl = table(["Plan", "Name", "Bin", "Location", "Files", "Size"], drows, checkbox=True,
                    on_select_all=lambda e: self._select_all(not self._all_visible_selected()))
        orphan_note = " · each leftover and database bin is one row" if any(counts[k] for k in GROUPED) else ""
        short = self._short()
        table_panel = panel(ft.Column(spacing=0, expand=True, controls=[
            ft.Column([ft.Row([tbl])], scroll=ft.ScrollMode.AUTO, expand=True),
            footer(ft.Icons.SWAP_VERT_ROUNDED, f"{shown} of {len(self.rows)} rows{' · scroll for more' if shown > 8 else ''}{orphan_note}")]),
            padding=0, expand=not short, height=360 if short else None)
        if not self.rows:
            table_panel = panel(ft.Container(T("Already collected. Scan again to see what's left." if getattr(self, "collected", False)
                                               else "Nothing to collect. Your server is tidy.", 15, color=INK2),
                                             alignment=ft.Alignment(0, 0)), expand=True)

        return screen(title_row("Review the load", f"{self.scan_msg}. Untick anything you want to keep. Largest first."),
                      [load, toolbar, table_panel], scroll=short,
                      left=[ft.Checkbox(value=self.vacuum_after, on_change=lambda e: setattr(self, "vacuum_after", e.control.value)),
                            T("Run VACUUM FULL afterwards", color=INK),
                            ft.Container(T("· shrinks the database file, locks the cleaned tables while it runs", color=INK2, max_lines=1,
                                           overflow=ft.TextOverflow.ELLIPSIS), expand=True)],
                      right=[btn(f"Delete {len(sel):,} items · {gb(sel_bytes)}…", ft.Icons.DELETE_FOREVER_ROUNDED,
                                 self._on_delete, "danger", disabled=not sel)])

    def _set_filter(self, kind):
        self.filter_kind = kind
        self.paint()

    def _on_search(self, e):
        self.search = self.f_search.value or ""
        self.paint()

    def _toggle_row(self, i):
        self.selected ^= {i}
        self.paint()

    def _visible(self) -> List[int]:
        """Indexes of the rows the filter and search currently show."""
        return [i for i, r in enumerate(self.rows)
                if (not self.filter_kind or r[0]["kind"] in dict(FILTERS)[self.filter_kind])
                and (not self.search or self.search.lower() in row_name(r).lower())]

    def _all_visible_selected(self) -> bool:
        return set(self._visible()) <= self.selected

    def _select_all(self, value):
        """Tick or untick only the rows on screen: a row hidden by a filter keeps its choice."""
        shown = set(self._visible())
        self.selected = (self.selected | shown) if value else (self.selected - shown)
        self.paint()

    # ----------------------------------------------------------------- 3b. Confirm
    def _on_delete(self, e=None):
        sel = self._sel_items()
        if not sel:
            return
        size_str = gb(sum(i["bytes"] for i in sel))
        no_channels = self.deletion_enabled is not True and any(i["kind"] == "channel" for i in sel)
        no_posts = bool(self.post_problem) and any(i["kind"] in ("dm", "deleted") for i in sel)
        blocked = no_channels or no_posts
        lines = []
        tidy = [i for i in sel if i["kind"] in core.TIDY]
        groups = [(k, [i for i in sel if i["kind"] == k], None) for k in KIND if k not in core.TIDY]
        if tidy:
            groups.append((tidy[0]["kind"], tidy, f"{count_of(tidy):,} database rows"))
        for k, its, text in groups:
            if its:
                size = f"≈ {gb(sum(i['db_bytes'] for i in its))} after VACUUM" if k in core.TIDY else gb(sum(i["bytes"] for i in its))
                lines.append(ft.Container(ft.Row([chip(k), T(text or counted(k, count_of(its)), color=INK, expand=True, max_lines=1,
                                                              overflow=ft.TextOverflow.ELLIPSIS),
                                                  B(size, 14, INK)], spacing=12),
                                          padding=ft.Padding.symmetric(horizontal=14, vertical=6),
                                          border=ft.Border.only(bottom=ft.BorderSide(1, LINE2))))
        lines.append(ft.Container(ft.Row([ft.Icon(ft.Icons.FUNCTIONS_ROUNDED, size=20, color=INK),
                                          T(f"Total · {sum(len(i['paths']) for i in sel):,} files", weight=ft.FontWeight.W_800, color=INK),
                                          ft.Container(expand=True), T(size_str, weight=ft.FontWeight.W_800, color=INK)], spacing=12),
                                  padding=ft.Padding.symmetric(horizontal=14, vertical=11), bgcolor=SURF2))
        confirm = btn(f"Delete {size_str}", ft.Icons.DELETE_FOREVER_ROUNDED, None, "danger", disabled=True)
        ok_icon = ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, color=OK, visible=False)
        typed = field("Type DELETE to confirm", width=484)
        typed.disabled = blocked
        typed.suffix = ok_icon
        typed.autofocus = True

        def on_type(ev):
            match = typed.value.strip() == "DELETE"
            ok_icon.visible = match
            confirm.disabled = blocked or not match
            self.page.update()

        def do_delete(ev):
            if confirm.disabled or self.locked:  # a second click while the dialog closes must not start a second run
                return
            confirm.disabled = True
            self.page.pop_dialog()
            self._start_collect(sel)

        typed.on_change, confirm.on_click = on_type, do_delete
        warn = ([self._check_row(None, "Channel deletion is off on the server",
                                 "Untick archived channels, or set EnableAPIChannelDeletion = true and check again.")] if no_channels else []) + \
               ([self._check_row(None, core.POST_DELETION_TITLE,
                                 f"{self.post_problem}. Untick DMs and deleted messages to go on.")] if no_posts else [])
        self.page.show_dialog(ft.AlertDialog(
            modal=True, bgcolor=SURF, barrier_color=ft.Colors.with_opacity(0.46, C.SCRIM),
            shape=ft.RoundedRectangleBorder(radius=22), content_padding=ft.Padding.only(left=28, right=28, top=26, bottom=8),
            content=ft.Container(width=484, content=ft.Column(tight=True, spacing=16, controls=[
                ft.Row(spacing=14, controls=[
                    ft.Container(ft.Icon(ft.Icons.WARNING_ROUNDED, color=C.ON_ERROR_CONTAINER, size=28), width=48, height=48,
                                 border_radius=14, bgcolor=C.ERROR_CONTAINER, alignment=ft.Alignment(0, 0)),
                    ft.Column([T(f"Delete {len(sel):,} items for good?", 22, ft.FontWeight.W_800, INK),
                               T(f"From {self.server_name} · {self.settings.data_dir}", color=INK2)], spacing=2, expand=True)]),
                ft.Container(ft.Column([  # many bins scroll inside the list; the total row stays put
                    ft.Column(lines[:-1], spacing=0, scroll=ft.ScrollMode.AUTO, height=max(78, min(39 * (len(lines) - 1), 312, (self.page.height or 800) - 410
                                       - 44 * self.vacuum_after - 62 * (no_channels + no_posts)))), lines[-1]],
                    spacing=0), border=ft.Border.all(1, LINE), border_radius=14, clip_behavior=ft.ClipBehavior.ANTI_ALIAS),
                ft.Text(spans=[ft.TextSpan("Mattermost deletes the channels and messages through mmctl; Binday then removes the files and "
                                           "database rows left behind. ", ft.TextStyle(color=INK2)),
                               ft.TextSpan("This can't be undone.", ft.TextStyle(color=INK, weight=ft.FontWeight.W_700)),
                               ft.TextSpan(" Back up the database and the data directory first.", ft.TextStyle(color=INK2))], size=14),
                *warn,
                *([T(f"Then VACUUM FULL on {', '.join(core.vacuum_tables(sel)) or 'nothing'}: each table is locked while it's rewritten.",
                     13, color=INK2)] if self.vacuum_after else []),
                ft.Container(typed, margin=ft.Margin.only(top=6))])),
            actions=[btn("Cancel", None, lambda ev: self.page.pop_dialog(), "text"), confirm],
            actions_padding=ft.Padding.only(left=28, right=28, bottom=22, top=4)))

    # ----------------------------------------------------------------- 4. Collecting / Results
    def _start_collect(self, sel):
        if self.locked:
            return
        plan_rows = sorted({it["plan"] for it in sel})
        self.route = [[it for it in sel if it["plan"] == p] for p in plan_rows]
        self.route_status = {p: {"status": "queued", "freed": 0, "deleted": 0, "failed": 0, "skipped": 0, "errors": []} for p in plan_rows}
        self.current, self.result, self.results_filter = None, None, "problems"
        self.collect_started, self.vacuum_ran = time.monotonic(), False
        self.locked, self.step, self.max_step, self.server_state = True, 3, 3, "deleting"
        self.paint()
        ordered = [it for row in self.route for it in row]
        self.page.run_thread(self._collect_worker, ordered, self.vacuum_after)

    def _collect_worker(self, ordered, run_vacuum):
        def progress(i, n, label):
            if i < n:
                self.current = ordered[i]["plan"]
                self.route_status[self.current]["status"] = "now"
            self.paint(force=False)

        def on_item(it, status, freed, errors):
            st = self.route_status[it["plan"]]
            st[status] += 1
            st["freed"] += freed
            st["errors"] += errors
            done = st["deleted"] + st["failed"] + st["skipped"]
            if done == len(self.route[[r[0]["plan"] for r in self.route].index(it["plan"])]):
                st["status"] = "failed" if st["failed"] else ("skipped" if st["skipped"] and not st["deleted"] else "done")
            self.paint(force=False)

        self.sess.errors.clear()
        try:
            self.result = core.apply(self.sess, ordered, progress=progress, on_item=on_item)
            if run_vacuum:
                self.current = "vacuum"
                self.paint()
                n = len(self.sess.errors)
                core.vacuum(self.sess, core.vacuum_tables(ordered))
                self.vacuum_ran = len(self.sess.errors) == n
            self.storage_after = core.storage_usage(self.sess)
        except Exception as ex:
            logging.exception("Collect failed")
            self.sess.error(f"Stopped: {ex}")
            self.result = self.result or {"deleted": 0, "skipped": 0, "bytes": 0}
        self.locked, self.current, self.server_state = False, None, "connected"
        self.result["seconds"] = int(time.monotonic() - self.collect_started)
        self.max_step = 3
        # the reviewed plan is spent: Review shows nothing until a new scan
        self.items, self.rows, self.nested, self.selected, self.collected = [], [], [], set(), True
        self.paint()

    def _bar_and_legend(self, planned):
        by_kind = {k: [it for it in planned if it["kind"] == k] for k in KIND}
        total = sum(it["bytes"] for it in planned) or 1
        segs, entries = [], []
        for k, its in by_kind.items():
            if not its or k in core.TIDY:
                continue
            kb = sum(i["bytes"] for i in its) or 1
            plans = sorted({i["plan"] for i in its})
            freed = sum(self.route_status[p]["freed"] for p in plans)
            failed_b = sum(i["bytes"] for i in its if self.route_status[i["plan"]]["status"] == "failed") - \
                sum(self.route_status[p]["freed"] for p in plans if self.route_status[p]["status"] == "failed")
            skipped_b = sum(i["bytes"] for i in its if self.route_status[i["plan"]]["status"] == "skipped")
            segs.append((kb / total, LINE2, None, [(freed / kb, KIND[k][1], None), (max(0, skipped_b) / kb, None, HATCH),
                                                   (max(0, failed_b) / kb, None, XHATCH),
                                                   (max(0, 1 - (freed + max(0, skipped_b) + max(0, failed_b)) / kb), None, None)]))
            done_n = sum(self.route_status[p]["deleted"] for p in plans)
            entries.append((KIND[k][1], None, CHIP_LABEL[k],
                            f"{done_n:,}" + ("" if self.result else f" of {len(its):,}"), gb(freed) if self.result else ""))
        tidy_plans = sorted({i["plan"] for i in planned if i["kind"] in core.TIDY})
        if tidy_plans:
            done_rows = sum(i.get("rows_deleted", 0) for i in planned if i["kind"] in core.TIDY)
            entries += db_legend(planned, done_rows if self.result else True)
        skipped = sum(s["skipped"] for s in self.route_status.values())
        failed = sum(s["failed"] for s in self.route_status.values())
        if skipped:
            entries.append((None, HATCH, "Not collected: skipped", skipped, ""))
        if failed:
            entries.append((None, XHATCH, "Not collected: failed", failed, ""))
        return load_bar(segs), legend(entries)

    def _status_cell(self, plan) -> ft.Control:
        st = self.route_status[plan]
        s = st["status"]
        if s == "now" or plan == self.current:
            return ft.Row([spinner(16, PRIMARY), T("Deleting…", color=INK)], spacing=6)
        if s == "queued":
            return ft.Row([ft.Icon(ft.Icons.SCHEDULE_ROUNDED, size=18, color=INK2), T("Queued", color=INK2)], spacing=6)
        parts = []
        if st["deleted"]:
            parts += [ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, size=18, color=OK), T("Deleted" if st["deleted"] == 1 and not (st["failed"] or st["skipped"]) else f"{st['deleted']:,} deleted", color=INK)]
        if st["skipped"]:
            parts += [ft.Icon(ft.Icons.SKIP_NEXT_ROUNDED, size=18, color=INK), T(f"{st['skipped']} skipped" if st["deleted"] else "Skipped", color=INK)]
        if st["failed"]:
            parts += [ft.Icon(ft.Icons.CANCEL_OUTLINED, size=18, color=INK), T(f"{st['failed']} failed" if st["deleted"] else "Failed", color=INK)]
        return ft.Row(parts, spacing=6)

    def _collect(self) -> ft.Control:
        planned = [it for row in self.route for it in row]
        planned_b = sum(it["bytes"] for it in planned)
        freed = sum(s["freed"] for s in self.route_status.values())
        done_items = sum(s["deleted"] + s["failed"] + s["skipped"] for s in self.route_status.values())
        bar, leg = self._bar_and_legend(planned)
        running = self.result is None

        if running:
            elapsed = int(time.monotonic() - self.collect_started)
            head = title_row("Collecting the load…", "Each item is checked again right before it is deleted.")
            right = T(f"{done_items:,} of {len(planned):,} items · {elapsed // 60} min {elapsed % 60:02d} s", color=INK2)
            sub = "collected of " + gb(planned_b)
        else:
            problems = sum(1 for s in self.route_status.values() if s["status"] in ("failed", "skipped"))
            secs = self.result.get("seconds", 0)
            head = title_row("Done" if not problems else f"Finished, with {problems} problem{'s' if problems > 1 else ''}",
                             f"{time.strftime('%H:%M')} · took {secs // 60} min {secs % 60:02d} s · {self.result['deleted']:,} deleted, "
                             f"{sum(s['skipped'] for s in self.route_status.values())} skipped, "
                             f"{sum(s['failed'] for s in self.route_status.values())} failed")
            right = ft.Row([T("Data directory", color=INK2), B(gb(self.storage_before), 14, INK),
                            ft.Icon(ft.Icons.ARROW_FORWARD_ROUNDED, size=16, color=INK2), B(gb(self.storage_after), 14, INK)], spacing=6) \
                if self.storage_after else T("")
            sub = f"collected of {gb(planned_b)} planned"
        load = panel(ft.Column(spacing=12, controls=[
            ft.Row([T(gb(freed), 32, ft.FontWeight.W_800, INK), T(sub, color=INK2), ft.Container(expand=True), right],
                   vertical_alignment=ft.CrossAxisAlignment.END), bar, leg]),
            padding=ft.Padding.only(left=22, right=22, top=18, bottom=16))

        if running:
            cur_row = next((r for r in self.route if r[0]["plan"] == self.current), None)
            cur_text = "Running VACUUM FULL…" if self.current == "vacuum" else \
                (f"#{self.current:03d} · {row_name(cur_row)}" if cur_row else "Starting…")
            pct = done_items / len(planned) if planned else 1
            rows = []
            at = next((n for n, r in enumerate(self.route) if r[0]["plan"] == self.current), 0)
            first = max(0, at - 2)  # ponytail: a window, not scroll_to; DataRow has no key to scroll to
            for r in self.route[first:]:
                p = r[0]["plan"]
                name = row_name(r)
                st = self.route_status[p]
                rows.append(ft.DataRow(color=ft.Colors.with_opacity(0.09, PRIMARY) if p == self.current else None, cells=[
                    ft.DataCell(T(f"#{p:03d}", 12, ft.FontWeight.W_600, INK3)),
                    ft.DataCell(T(name, weight=ft.FontWeight.W_600, color=INK if st["status"] != "queued" else INK2)),
                    ft.DataCell(bin_label(r[0]["kind"])), ft.DataCell(self._status_cell(p)),
                    ft.DataCell(T(gb(st["freed"]) if st["freed"] else "–", color=INK))]))
            queued = sum(1 for s in self.route_status.values() if s["status"] == "queued")
            route = panel(ft.Column(spacing=0, expand=True, controls=[
                ft.Container(ft.Row([B("Route", 14, INK), T("in plan order", color=INK2), ft.Container(expand=True),
                                     T(cur_text, 13, color=INK2),
                                     ft.ProgressBar(value=pct, width=160, color=PRIMARY, bgcolor=LINE2, bar_height=6, border_radius=3)], spacing=10),
                             padding=ft.Padding.symmetric(horizontal=16, vertical=12), border=ft.Border.only(bottom=ft.BorderSide(1, LINE))),
                ft.Column([ft.Row([table(["Plan", "Item", "Bin", "Status", "Freed"], rows)])], scroll=ft.ScrollMode.AUTO, expand=True),
                footer(ft.Icons.SWAP_VERT_ROUNDED, (f"{first} finished above · " if first else "") + f"{queued} rows queued")]),
                padding=0, expand=not self._short(), height=320 if self._short() else None)
            return screen(head, [load, route], scroll=self._short(), left=[note(ft.Icons.LOCK_OUTLINE_ROUNDED,
                          "Navigation is locked while collecting. The run continues on the server if you close this tab; open Binday again to follow it.")])

        # results
        problems = [(r, self.route_status[r[0]["plan"]]) for r in self.route
                    if self.route_status[r[0]["plan"]]["status"] in ("failed", "skipped")]
        deleted = [(r, self.route_status[r[0]["plan"]]) for r in self.route if self.route_status[r[0]["plan"]]["status"] == "done"]
        show = {"problems": problems, "deleted": deleted, "all": [(r, self.route_status[r[0]["plan"]]) for r in self.route]}[self.results_filter]
        rows = []
        for r, st in show:
            name = row_name(r)
            if st["status"] in ("failed", "skipped"):
                what = (st["errors"][0].split(":")[-1].strip() if st["errors"] else "changed after the scan")
                n_bad = st["failed"] or st["skipped"]
                word = st["status"].title() if len(r) == 1 else f"{n_bad:,} of {len(r):,} {st['status']}"
                happened = ft.Row([ft.Icon(ft.Icons.CANCEL_OUTLINED if st["status"] == "failed" else ft.Icons.SKIP_NEXT_ROUNDED, size=18, color=INK),
                                   ft.Text(spans=[ft.TextSpan(word, ft.TextStyle(weight=ft.FontWeight.W_700)),
                                                  ft.TextSpan(f": {what}")], color=INK, size=14, max_lines=1,
                                           overflow=ft.TextOverflow.ELLIPSIS, width=240)], spacing=6)
                todo = what_to_do(st["status"], st["errors"])
            else:
                happened, todo = self._status_cell(r[0]["plan"]), "–"
            rows.append(ft.DataRow(cells=[ft.DataCell(T(f"#{r[0]['plan']:03d}", 12, ft.FontWeight.W_600, INK3)),
                                          ft.DataCell(ft.Row([chip(r[0]["kind"]), ft.Container(  # long names ellipsize, never overlap
                                              T(name, 13, color=INK, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), expand=True)],
                                              spacing=8, width=210)), ft.DataCell(happened),
                                          ft.DataCell(T(todo, 13, color=INK2))]))
        filters = ft.Row(spacing=8, controls=[
            filter_chip(f"Problems {len(problems)}", self.results_filter == "problems", lambda e: self._set_results_filter("problems")),
            filter_chip(f"Deleted {len(deleted):,}", self.results_filter == "deleted", lambda e: self._set_results_filter("deleted")),
            filter_chip(f"All {len(self.route):,}", self.results_filter == "all", lambda e: self._set_results_filter("all"))])
        body = ft.Column([ft.Row([table(["Plan", "Item", "What happened", "What to do"], rows)])], scroll=ft.ScrollMode.AUTO) if rows else \
            ft.Container(T("No problems. Everything in the plan was collected.", color=INK2), padding=16)
        problem_panel = panel(body, padding=0)
        blocks = [load, filters, problem_panel]
        if not self.vacuum_ran:
            blocks.append(panel(ft.Row(spacing=16, controls=[
                ft.Icon(ft.Icons.STORAGE_ROUNDED, size=28, color=PRIMARY),
                ft.Column([B("The database file hasn't shrunk yet", 14, INK),
                           T("Deleted rows free space inside PostgreSQL, but the file on disk only shrinks after VACUUM FULL. "
                             "It locks the tables Binday cleaned while it runs, so do it in a maintenance window.", color=INK2)], spacing=2, expand=True),
                btn("Run VACUUM FULL…", ft.Icons.COMPRESS_ROUNDED, self._on_vacuum, "outline", disabled=self.locked)]),
                padding=20))
        return screen(head, blocks, scroll=True, left=[note(ft.Icons.DESCRIPTION_OUTLINED, f"Full details for every item are in the log, {LOG_SHOWN}")],
                      right=[btn("Open log", ft.Icons.DESCRIPTION_OUTLINED, self._show_log, "outline"),
                             btn("Scan again", ft.Icons.RADAR_ROUNDED, self._scan_again)])

    def _show_log(self, e=None):
        try:
            text = chr(10).join(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]) or "The log is empty."
        except OSError as ex:
            text = f"Couldn't read the log: {ex}"
        self.page.show_dialog(ft.AlertDialog(
            modal=False, bgcolor=SURF, shape=ft.RoundedRectangleBorder(radius=22),
            title=ft.Column([T("Log", 22, ft.FontWeight.W_800, INK), T(f"Last 400 lines of {LOG_SHOWN}", 13, color=INK2)], spacing=2, tight=True),
            content=ft.Container(width=860, height=460, bgcolor=SURF2, border=ft.Border.all(1, LINE), border_radius=10, padding=14,
                                 content=ft.ListView([T(text, 12, color=INK, selectable=True)], auto_scroll=True)),
            actions=[btn("Close", None, lambda ev: self.page.pop_dialog(), "text")]))

    def _set_results_filter(self, f):
        self.results_filter = f
        self.paint()

    def _scan_again(self, e=None):
        self.route, self.route_status, self.result, self.items, self.rows, self.found = [], {}, None, [], [], []
        self.scan_done_kinds, self.scan_msg = set(), ""
        self.max_step, self.step = 1, 1
        self.storage_before = self.storage_after or self.storage_before
        self.paint()

    def _on_vacuum(self, e=None):
        def run(ev):
            if self.locked:
                return
            self.page.pop_dialog()
            self.locked, self.server_state = True, "deleting"  # no navigation, reconnect or second vacuum meanwhile
            self.paint()
            self.toast("Running VACUUM FULL… the cleaned tables are locked until it finishes.")
            self.page.run_thread(worker)

        def worker():
            n = len(self.sess.errors)
            try:
                core.vacuum(self.sess, core.vacuum_tables([it for row in self.route for it in row]))
                self.storage_after = core.storage_usage(self.sess)
            finally:
                self.vacuum_ran = len(self.sess.errors) == n
                self.locked, self.server_state = False, "connected"
            self.paint()
            self.toast("VACUUM FULL finished." if self.vacuum_ran else "VACUUM FULL failed. See the log.")

        self.page.show_dialog(ft.AlertDialog(
            modal=True, bgcolor=SURF, shape=ft.RoundedRectangleBorder(radius=22),
            title=T("Run VACUUM FULL now?", 22, ft.FontWeight.W_800, INK),
            content=T(f"It rewrites {', '.join(core.vacuum_tables([it for row in self.route for it in row])) or 'nothing'} "
                      "(the tables this run deleted from) and locks each until it finishes. Mattermost can't show messages or "
                      "files from a locked table, so only do this in a maintenance window.", color=INK2, width=440),
            actions=[btn("Cancel", None, lambda ev: self.page.pop_dialog(), "text"),
                     btn("Run VACUUM FULL", ft.Icons.COMPRESS_ROUNDED, run)]))


APP = None
_APP_LOCK = threading.Lock()


def open_app(page: ft.Page, demo: bool) -> None:
    global APP
    with _APP_LOCK:
        if APP is None:
            APP = PurgeApp(page, demo=demo)
        else:
            APP.attach(page)
    page.on_resize = lambda e: APP.page is page and APP.paint(force=False)


def gate(page: ft.Page, password: str, demo: bool) -> None:
    """Binday deletes for good, so the page asks for BINDAY_PASSWORD before anything else."""
    if not password:
        notice(page, ft.Icons.LOCK_OUTLINE_ROUNDED, "Set a password to open Binday",
               "Binday deletes data for good, so it won't open without one. Set BINDAY_PASSWORD for the Binday container "
               "and restart it.")
        return
    pw = field("Password", password=True)
    pw.autofocus = True
    wrong = ft.Semantics(content=ft.Row([ft.Icon(ft.Icons.CANCEL_OUTLINED, size=18, color=INK),
                                 T("Wrong password. Try again.", 13, ft.FontWeight.W_600, INK)], spacing=6),
                         live_region=True, visible=False)

    def unlock(e=None):
        if hmac.compare_digest(pw.value.encode(), password.encode()):
            open_app(page, demo)
            return
        time.sleep(1)  # slows guessing
        pw.value, wrong.visible = "", True
        page.update()
        pw.focus()

    pw.on_submit = unlock
    notice(page, ft.Icons.LOCK_OUTLINE_ROUNDED, "Binday", "Enter the password to continue.", body=[ft.Column([pw, wrong], spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)],
           action=btn("Unlock", ft.Icons.ARROW_FORWARD_ROUNDED, unlock))


def main(page: ft.Page, demo: bool = False):
    page.title = "Binday"
    page.fonts = {"Public Sans": FONT_FILE}
    page.theme_mode = ft.ThemeMode.SYSTEM
    page.theme = ft.Theme(color_scheme=ft.ColorScheme(**LIGHT), font_family="Public Sans", use_material3=True)
    page.dark_theme = ft.Theme(color_scheme=ft.ColorScheme(**DARK), font_family="Public Sans", use_material3=True)
    page.bgcolor = GROUND
    page.padding = 0
    theme = _arg("--theme")
    if theme in ("light", "dark"):
        page.theme_mode = ft.ThemeMode.LIGHT if theme == "light" else ft.ThemeMode.DARK
    if demo:
        open_app(page, demo)
        if _arg("--demo-screen"):
            page.run_thread(_autoplay, APP, _arg("--demo-screen"))
    else:
        gate(page, os.environ.get("BINDAY_PASSWORD", ""), demo)


# The browser may load and connect to this server only. Flet's web client also asks a public CDN for an
# animation runtime (Rive) that Binday never uses; this policy blocks that request, so the page stays offline.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
                               "connect-src 'self'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; "
                               "form-action 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
}


def serve(target, host: str, port: int) -> None:
    """Flet's web app, served by uvicorn with SECURITY_HEADERS on every response."""
    import uvicorn
    import flet_web.fastapi as flet_fastapi

    web = flet_fastapi.app(target, assets_dir=str(Path(__file__).parent / "assets"), no_cdn=True, app_name="Binday")

    @web.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    uvicorn.run(web, host=host, port=port, log_level="warning")


def _arg(name):
    """Value of a `--name=value` command-line flag, or None."""
    return next((a.split("=", 1)[1] for a in sys.argv if a.startswith(name + "=")), None)


def _autoplay(app, screen):
    """Demo only: walk to a screen with synthetic data, for README screenshots (`--demo --demo-screen=review`)."""
    while app.connecting:
        time.sleep(0.05)
    if screen == "connect":
        return
    app.step = 1
    app._scan_worker(set(app.kinds))
    keep = next((i for i, r in enumerate(app.rows) if r[0]["label"] == "payroll-2023"), None)
    if keep is not None:
        app.selected.discard(keep)  # show a kept row
    app.paint()
    if screen == "review":
        return
    app._start_collect(app._sel_items())
    while app.result is None:
        time.sleep(0.1)
    app.result["seconds"] = 552  # synthetic run; the demo skips its delays when autoplaying
    app.paint()


if __name__ == "__main__":
    demo = "--demo" in sys.argv
    if demo:
        import demo as _demo  # patches app.Session & friends with a synthetic server
        _demo.install(fast=bool(_arg("--demo-screen")))
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # the log is Binday's own record: what it deleted, kept and failed; the web server only adds warnings
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s",
                        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)], force=True)
    core.logger.setLevel(logging.INFO)
    host, port = os.environ.get("BINDAY_HOST") or "127.0.0.1", int(os.environ.get("BINDAY_PORT") or 8550)
    print(f"Binday on http://{host}:{port}", flush=True)
    serve(lambda page: main(page, demo), host, port)
