"""Floating Claude progress widget, warm look (Claude design template).

Reads one JSON file per session in STATE_DIR: <session>.json from the
task-progress-bar mod (Claude desktop app) and cli-<session>.json from the
terminal hook (Claude Code in a terminal). One row per session that is
working or waiting for the person, kept green for a moment after it
finishes. Click a desktop-app row to open that session; right-click for
settings. Frameless, draggable, resizable, one copy at a time.
"""

import glob
import hashlib
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.request
import zipfile

CLAUDE_HOME = os.path.join(os.path.expanduser("~"), ".claude")
STATE_DIR = os.path.join(CLAUDE_HOME, "task-progress")
# Old files are deleted only in the real state folder, never in a folder
# given on the command line (used for testing).
CLEANUP_ALLOWED = True
if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
    STATE_DIR = sys.argv[1]
    CLEANUP_ALLOWED = False

FRESH_MS = 5000                 # desktop sessions heartbeat every second
CLI_FRESH_MS = 15 * 60 * 1000   # terminal sessions only report on events
SHOW_DONE_MS = 15000
SHOW_WAITING_MS = 3 * 3600 * 1000
CLEANUP_MS = 2 * 24 * 3600 * 1000
DEFAULT_STEP_MS = 20000

# Claude design template. Dark: surface-dark family; light: cream canvas.
THEMES = {
    "dark": dict(card="#1f1e1b", border="#5c574e", edge="#33302b",
                 track="#2e2b27", ink="#faf9f5", soft="#a09d96",
                 coral="#cc785c", coral_hi="#e8a58c", success="#5db872",
                 amber="#e8a55a"),
    "light": dict(card="#faf9f5", border="#d6cdbf", edge="#e6dfd8",
                  track="#ebe6df", ink="#141413", soft="#6c6a64",
                  coral="#cc785c", coral_hi="#e9b09b", success="#3f9a55",
                  amber="#c7822e"),
}
KEY = "#010203"  # made transparent: gives the card rounded corners

TITLE = "Claude progress"
VERSION = "0.3.1"  # keep in step with .claude-plugin/plugin.json
AUTHOR = "OhMyGodItIsMe"
PROJECT_URL = "https://github.com/OhMyGodItIsMe/task-progress-widget"
RELEASES_API = ("https://api.github.com/repos/OhMyGodItIsMe/"
                "task-progress-widget/releases/latest")
UPDATE_FIRST_CHECK_S = 20      # after the widget opens
UPDATE_CHECK_S = 6 * 3600      # then this often
LOAD_EVERY_S = 0.25            # how often session files are looked at
W = 320
PAD = 16
RADIUS = 14
BAR_H = 6
HEADER_H = 40
ROW_H = 62
EMPTY_H = 34
MORE_H = 26  # the "+N more sessions" line under the rows
MAX_ROWS = 8
CLICK_SLOP = 4  # px the pointer may move and still count as a click

GRIP = 18                # corner area that resizes, at scale 1
MIN_SCALE, MAX_SCALE = 0.75, 2.0
# After Claude's computer control last minimized us, stay invisible to
# screenshots and click-through this long.
CONTROL_QUIET_S = 60
ERROR_LOG = os.path.join(CLAUDE_HOME, "task-progress-widget.log")
# Where the Claude desktop app keeps its session files (titles live there):
# %LOCALAPPDATA%\Claude-Data\claude_<account>\claude-code-sessions
APP_SESSIONS_GLOB = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                 "Claude-Data", "claude_*",
                                 "claude-code-sessions")
SESSION_LINK = "claude://claude.ai/epitaxy/{}"
TITLE_REFRESH_S = 10
SETTINGS_FILE = os.path.join(CLAUDE_HOME, "task-progress-widget.json")
DEFAULTS = {"scale": 1.0, "x": None, "y": None, "sound": True,
            "theme": "auto", "last_version": None, "skip_version": ""}

WAITING_TEXT = {
    "permission": "Waiting for your permission",
    "question": "Claude asked you something",
    "answer": "Your turn: Claude asked a question",
}

SERIF = ("Georgia", 11)
SANS = "Segoe UI"


def fmt_eta(ms: float) -> str:
    s = max(0, int(ms / 1000))
    if s < 2:
        return "almost done"
    if s < 60:
        return f"~{s}s left"
    m, r = divmod(s, 60)
    return f"~{m}m {r:02d}s left"


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def mix(a: str, b: str, t: float) -> str:
    """Blend two #rrggbb colors; t=0 gives a, t=1 gives b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def log_error(where: str, ex: Exception) -> None:
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.ctime()} {where}: {ex!r}\n")
    except OSError:
        pass


def load_settings() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update({k: saved[k] for k in DEFAULTS if k in saved})
    except (OSError, ValueError):
        pass
    try:
        cfg["scale"] = max(MIN_SCALE, min(MAX_SCALE, float(cfg["scale"])))
    except (TypeError, ValueError):
        cfg["scale"] = 1.0
    if cfg["theme"] not in ("auto", "dark", "light"):
        cfg["theme"] = "auto"
    return cfg


def save_settings(cfg: dict) -> None:
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump({k: cfg.get(k) for k in DEFAULTS}, f)
    except OSError:
        pass


def windows_uses_light_theme() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion"
                            r"\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 1
    except OSError:
        return False


def point_on_a_screen(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    import ctypes.wintypes as wt
    u32 = ctypes.windll.user32
    u32.MonitorFromPoint.restype = ctypes.c_void_p
    return bool(u32.MonitorFromPoint(wt.POINT(int(x), int(y)), 0))


def sound_file(kind: str) -> str:
    """The widget's own sound for "waiting" or "finished", or '' if missing.

    Looked up inside the .exe (PyInstaller unpacks bundled files to
    sys._MEIPASS) and next to the script or .exe, in a sounds folder.
    """
    name = "needs_you.wav" if kind == "waiting" else "finished.wav"
    here = os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, "frozen", False) else __file__))
    for base in (getattr(sys, "_MEIPASS", ""), here):
        path = os.path.join(base, "sounds", name)
        if base and os.path.isfile(path):
            return path
    return ""


def beep(kind: str) -> None:
    if sys.platform != "win32":
        return
    import winsound
    path = sound_file(kind)
    if path:
        # Our own chimes, so they don't sound like every other app's alert.
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC
                           | winsound.SND_NODEFAULT)
    else:
        # Asterisk for "finished", exclamation for "needs you".
        winsound.MessageBeep(0x30 if kind == "waiting" else 0x40)


def already_running() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    k32 = ctypes.windll.kernel32
    u32 = ctypes.windll.user32
    k32.CreateMutexW.restype = ctypes.c_void_p
    main.mutex = k32.CreateMutexW(None, False, "Local\\ClaudeProgressWidget")
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, TITLE)
    if hwnd:
        u32.ShowWindow(hwnd, 9)
        u32.SetForegroundWindow(hwnd)
    return True


class TitleIndex:
    """Session id -> (title, app session id), from the Claude app's files.

    The app keeps one JSON file per session (local_*.json) with its title,
    its own id (for the claude:// link) and the id the mod writes under
    (cliSessionId). This is the app's private format, so anything missing
    just means falling back to the request text and no link.

    People with many sessions have hundreds of these files, some large, so
    they are read on a background thread (the window never waits for it)
    and a file is parsed again only when it changed.
    """

    def __init__(self) -> None:
        self.map = {}    # read by the window; replaced whole, never edited
        self._cache = {}  # path -> ((mtime, size), [(sid, (title, id))])

    def start(self) -> None:
        threading.Thread(target=self._loop, name="titles", daemon=True).start()

    def _loop(self) -> None:
        logged = False
        while True:
            try:
                self.scan()
            except Exception as ex:  # keep going; titles are a nicety
                if not logged:
                    logged = True
                    log_error("titles", ex)
            time.sleep(TITLE_REFRESH_S)

    @staticmethod
    def _parse(path: str, name: str) -> list:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return []
        title = str(d.get("title") or "").strip()
        app_id = str(d.get("sessionId") or name[:-5])
        return [(str(d[k]), (title, app_id))
                for k in ("cliSessionId", "lastAssistantCliSessionId")
                if d.get(k)]

    def scan(self) -> None:
        found, live, cache = {}, set(), self._cache
        for top in glob.glob(APP_SESSIONS_GLOB):
            for dirpath, _dirs, files in os.walk(top):
                for name in files:
                    if not (name.startswith("local_") and name.endswith(".json")):
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    live.add(path)
                    key = (st.st_mtime_ns, st.st_size)
                    hit = cache.get(path)
                    if hit is None or hit[0] != key:
                        try:
                            hit = (key, self._parse(path, name))
                        except (OSError, ValueError):
                            continue  # mid-write; next scan gets it
                        cache[path] = hit
                    for sid, val in hit[1]:
                        found[sid] = val
        for path in [p for p in cache if p not in live]:
            del cache[path]
        self.map = found


titles = TitleIndex()
_files = {}  # state file name -> ((mtime, size), parsed JSON)
_failing = {}  # state file name -> when reading it first failed
KEEP_LAST_GOOD_MS = 10000  # a file caught mid-write keeps its last good copy


def _cached_json(entry: "os.DirEntry", st: "os.stat_result", now_ms: float):
    """A state file's JSON, parsed again only when the file changed.

    If the file can't be read right now (caught mid-write, locked), the
    last good copy is used for a few seconds so the row doesn't flicker
    or re-trigger a sound. Raises once that copy is too old.
    """
    key = (st.st_mtime_ns, st.st_size)
    hit = _files.get(entry.name)
    if hit is not None and hit[0] == key:
        return hit[1]
    try:
        with open(entry.path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        first = _failing.setdefault(entry.name, now_ms)
        if hit is not None and now_ms - first < KEEP_LAST_GOOD_MS:
            return hit[1]
        raise
    _failing.pop(entry.name, None)
    if not isinstance(d, dict):
        d = {}
    _files[entry.name] = (key, d)
    return d


def _num(v, default: float = 0.0, most: float = 1e15) -> float:
    """A finite number from 0 to `most` from a JSON value, else `default`.

    1e15 ms is about 30,000 years, so every real timestamp fits.
    """
    if isinstance(v, bool):
        return default
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return x if math.isfinite(x) and 0 <= x <= most else default


def _session_row(name: str, sid: str, cli: bool, age: float, d: dict,
                 flags: dict, known: dict):
    """One file's row, or None if it isn't shown. Never raises on odd data."""
    running = d.get("running")
    if not isinstance(running, bool):
        return None  # not a file we wrote, or a damaged one
    waiting = str(d.get("waiting") or "") or ("" if cli else flags.get(sid, ""))
    started = _num(d.get("stepStartedAt"))
    working = running and age < (CLI_FRESH_MS if cli else FRESH_MS)
    if waiting and age < SHOW_WAITING_MS and (working or not running):
        status = "waiting"
    elif working:
        status = "working"
    elif not running and started > 0 and age < SHOW_DONE_MS:
        # Only a turn that reported its own end counts as finished; a
        # heartbeat that just went quiet (app closed or stuck) is hidden.
        status = "finished"
    else:
        return None
    title, app_id = known.get(sid, ("", ""))
    if cli:
        title = str(d.get("title") or "")
    total = int(min(_num(d.get("total")), 10000))
    return {
        "status": status,
        "waiting": waiting,
        "cli": cli,
        "total": total,
        "completed": int(min(_num(d.get("completed")), total)),
        "label": str(d.get("label") or ""),
        "prompt": str(d.get("prompt") or ""),
        "title": title,
        "link": SESSION_LINK.format(app_id) if app_id else "",
        "started": started,
        "avg": _num(d.get("avgStepMs"), most=24 * 3600 * 1000) or DEFAULT_STEP_MS,
        "id": name,
    }


STATUS_ORDER = {"waiting": 0, "working": 1, "finished": 2}


def load_sessions(now_ms: float) -> list:
    """Every session to show: waiting on you first, then working, then just
    finished, each group in file-name order (so rows don't jump around)."""
    try:
        entries = list(os.scandir(STATE_DIR))
    except OSError:
        return []
    desktop_ts = {}  # desktop session id -> when its file was last written
    parsed = []
    flags = {}  # desktop session id -> waiting reason, from <sid>.waiting.json
    seen = set()
    for entry in entries:
        name = entry.name
        if not name.endswith(".json"):
            continue
        try:
            st = entry.stat()  # free on Windows: comes with the listing
        except OSError:
            continue
        file_age = now_ms - st.st_mtime_ns / 1e6
        if file_age > CLEANUP_MS:
            if CLEANUP_ALLOWED:
                try:
                    os.remove(entry.path)
                except OSError:
                    pass
            continue
        if file_age > SHOW_WAITING_MS + 60000:
            continue  # nothing this old is ever shown: don't even open it
        seen.add(name)
        try:
            d = _cached_json(entry, st, now_ms)
        except (OSError, ValueError):
            continue  # unreadable for a while now; skip just this one
        ts = _num(d.get("ts"))
        if name.endswith(".waiting.json"):
            # Written by the hook while a permission prompt is on screen.
            if now_ms - ts < SHOW_WAITING_MS:
                flags[name[:-len(".waiting.json")]] = str(d.get("waiting") or "permission")
            elif CLEANUP_ALLOWED:
                try:
                    os.remove(entry.path)
                except OSError:
                    pass
            continue
        cli = name.startswith("cli-")
        sid = name[4:-5] if cli else name[:-5]
        if not cli:
            desktop_ts[sid] = ts
        parsed.append((name, sid, cli, now_ms - ts, ts, d))
    for gone in [n for n in _files if n not in seen]:
        del _files[gone]
    for gone in [n for n in _failing if n not in seen]:
        del _failing[gone]

    rows, shown_desktop, ended_desktop = [], set(), set()
    known = titles.map
    # Desktop files first, so their terminal twins can be judged against them.
    parsed.sort(key=lambda t: t[2])
    for name, sid, cli, age, ts, d in parsed:
        # The terminal hooks also fire inside the desktop app, so most desktop
        # sessions have a cli- twin. Skip the twin while the desktop line is
        # shown, or when the desktop turn ended properly and the terminal file
        # isn't clearly newer (a session resumed in a terminal is).
        if cli and (sid in shown_desktop or
                    (sid in ended_desktop and ts <= desktop_ts[sid] + FRESH_MS)):
            continue
        try:
            row = _session_row(name, sid, cli, age, d, flags, known)
        except Exception as ex:  # odd data in one file never hides the rest
            log_error(f"session {name}", ex)
            row = None
        if not cli:
            if row:
                shown_desktop.add(sid)
            elif d.get("running") is False:
                ended_desktop.add(sid)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: (STATUS_ORDER[r["status"]], r["id"]))
    return rows


# ---------------------------------------------------------------- updates

def version_tuple(text: str) -> tuple:
    """'v0.10.2' -> (0, 10, 2); anything unreadable sorts lowest."""
    return tuple(int(n) for n in re.findall(r"\d+", str(text or ""))[:3])


def bundled_file(name: str) -> str:
    """A file shipped with the widget: inside the .exe, next to it, or in
    the repository root when run from a checkout. '' if missing."""
    here = os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, "frozen", False) else __file__))
    for base in (getattr(sys, "_MEIPASS", ""), here,
                 os.path.join(here, os.pardir, os.pardir)):
        path = os.path.join(base, name)
        if base and os.path.isfile(path):
            return path
    return ""


def changelog_since(old: str, new: str = VERSION) -> str:
    """The CHANGELOG.md sections for versions after `old`, up to `new`."""
    path = bundled_file("CHANGELOG.md")
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    keep, out = False, []
    for line in text.splitlines():
        if line.startswith("## "):
            v = version_tuple(line)
            keep = bool(v) and version_tuple(old) < v <= version_tuple(new)
        if keep:
            out.append(line)
    return "\n".join(out).strip()


UPDATE_STATUS = os.path.join(CLAUDE_HOME, "task-progress-widget-update.json")
UPDATE_LOG = os.path.join(CLAUDE_HOME, "task-progress-widget-update.log")
DOWNLOAD_PREFIX = ("https://github.com/OhMyGodItIsMe/task-progress-widget/"
                   "releases/download/")
MAX_DOWNLOAD = 60 * 1024 * 1024    # bytes; a release ZIP is about 12 MB
MAX_UNPACKED = 150 * 1024 * 1024
MAX_MEMBERS = 300
# What a real release ZIP holds, under its one top folder.
REQUIRED_FILES = ("install.ps1", "task-progress-bar/.claude-plugin/plugin.json",
                  "task-progress-bar/hooks/hooks.json",
                  "task-progress-bar/hooks/register.tsx",
                  "task-progress-bar/cli/progress-hook.ps1",
                  "task-progress-bar/widget/TaskProgressWidget.exe",
                  "task-progress-bar/widget/Open Claude Progress.vbs",
                  "task-progress-bar/widget/progress_widget.py")


class Updater:
    """Asks GitHub for the latest release now and then, on a background
    thread; downloads and runs its installer when the person says so.

    The window only reads `latest`, `phase` and `error`; this class never
    touches Tk.
    """

    def __init__(self) -> None:
        self.latest = None  # {"version", "notes", "zip", "digest", "page"}
        self.phase = ""     # "", "downloading", "installing", "failed"
        self.error = ""

    def start(self) -> None:
        threading.Thread(target=self._loop, name="updates", daemon=True).start()

    def _loop(self) -> None:
        time.sleep(UPDATE_FIRST_CHECK_S)
        while True:
            try:
                self.check()
            except Exception:  # offline, GitHub blocked, rate limit: try later
                pass
            time.sleep(UPDATE_CHECK_S)

    def check(self) -> None:
        req = urllib.request.Request(RELEASES_API, headers={
            "User-Agent": f"task-progress-widget/{VERSION}",
            "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        tag = str(d.get("tag_name") or "")
        if version_tuple(tag) <= version_tuple(VERSION):
            return
        asset = next((a for a in d.get("assets") or []
                      if str(a.get("name", "")).startswith("task-progress-widget-")
                      and str(a.get("name", "")).endswith(".zip")), None) or {}
        url = str(asset.get("browser_download_url") or "")
        digest = str(asset.get("digest") or "").lower()
        # Install by itself only from our own release, with a checksum to
        # check the download against; otherwise just point to the page.
        ok = (url.startswith(DOWNLOAD_PREFIX)
              and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None)
        self.latest = {
            "version": tag.lstrip("v"),
            "notes": str(d.get("body") or "").strip(),
            "zip": url if ok else "",
            "digest": digest if ok else "",
            "page": str(d.get("html_url") or PROJECT_URL + "/releases/latest"),
        }

    def install(self) -> None:
        """Download the release ZIP, check it, and start its installer.

        The installer closes this widget, swaps in the new files and opens
        the new widget, which then shows what changed (or why it failed).
        """
        info = self.latest
        if not info or not info["zip"] or self.phase in ("downloading", "installing"):
            return
        self.phase, self.error = "downloading", ""
        threading.Thread(target=self._install, args=(info,), daemon=True).start()

    def _install(self, info: dict) -> None:
        try:
            work = tempfile.mkdtemp(prefix="task-progress-update-")
            zpath = os.path.join(work, "update.zip")
            req = urllib.request.Request(info["zip"], headers={
                "User-Agent": f"task-progress-widget/{VERSION}"})
            sha, size = hashlib.sha256(), 0
            with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as f:
                for chunk in iter(lambda: r.read(1 << 16), b""):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise ValueError("the download is far bigger than a release")
                    sha.update(chunk)
                    f.write(chunk)
            if info["digest"] != "sha256:" + sha.hexdigest():
                raise ValueError("the download doesn't match the release checksum")
            out = os.path.join(work, "x")
            root = os.path.realpath(out)
            with zipfile.ZipFile(zpath) as z:
                infos = z.infolist()
                if len(infos) > MAX_MEMBERS:
                    raise ValueError("the update has too many files")
                if sum(i.file_size for i in infos) > MAX_UNPACKED:
                    raise ValueError("the update is too big once unpacked")
                tops, names = set(), set()
                for i in infos:
                    name = i.filename.replace("\\", "/")
                    target = os.path.realpath(os.path.join(out, name))
                    if not target.startswith(root + os.sep):
                        raise ValueError(f"unsafe path in the update: {name}")
                    if target.lower() in names:
                        raise ValueError(f"duplicate file in the update: {name}")
                    names.add(target.lower())
                    tops.add(name.split("/", 1)[0])
                if len(tops) != 1:
                    raise ValueError("the update isn't laid out like a release")
                top = tops.pop()
                for need in REQUIRED_FILES:
                    if f"{top}/{need}" not in {i.filename.replace("\\", "/") for i in infos}:
                        raise ValueError(f"the update is missing {need}")
                z.extractall(out)
            base = os.path.join(out, top)
            with open(os.path.join(base, "task-progress-bar", ".claude-plugin",
                                   "plugin.json"), "r", encoding="utf-8") as f:
                if str(json.load(f).get("version")) != info["version"]:
                    raise ValueError("the update's version doesn't match the release")
            self.phase = "installing"
            run_installer(os.path.join(base, "install.ps1"), work, info["version"])
        except Exception as ex:
            log_error("update", ex)
            self.error = str(ex) or ex.__class__.__name__
            self.phase = "failed"


def installed_widget_paths() -> tuple:
    widget = os.path.join(CLAUDE_HOME, "mods", "task-progress-bar", "widget")
    return (os.path.join(widget, "TaskProgressWidget.exe"),
            os.path.join(widget, "progress_widget.py"),
            os.path.join(widget, "Open Claude Progress.vbs"))


def run_installer(install_ps1: str, work: str, version: str) -> None:
    """Start the installer detached and hidden, in update mode.

    A small runner script logs everything to UPDATE_LOG, records the result
    in UPDATE_STATUS for the next widget to show, and reopens the widget if
    the installer didn't.
    """
    exe, script, launcher = installed_widget_paths()
    runner = os.path.join(work, "run-update.ps1")
    q = lambda p: "'" + str(p).replace("'", "''") + "'"
    with open(runner, "w", encoding="utf-8-sig") as f:
        f.write(f"""Start-Transcript -Path {q(UPDATE_LOG)} -Force | Out-Null
$ok = $false; $err = ''
try {{
    $global:LASTEXITCODE = 0
    & {q(install_ps1)} -Update
    if ($LASTEXITCODE -ne 0) {{ $err = "The installer stopped with code $LASTEXITCODE." }} else {{ $ok = $true }}
}} catch {{ $err = "$_" }}
finally {{
    $status = [ordered]@{{ ok = $ok; version = {q(version)}; error = $err; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() }}
    [IO.File]::WriteAllText({q(UPDATE_STATUS)}, ($status | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
    Start-Sleep -Seconds 2
    $up = Get-CimInstance Win32_Process -Filter "Name='TaskProgressWidget.exe' OR Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object {{ $_.ExecutablePath -eq {q(exe)} -or ($_.CommandLine -and $_.CommandLine.Contains({q(script)})) }}
    if (-not $up -and (Test-Path {q(launcher)})) {{ Start-Process explorer.exe ('"' + {q(launcher)} + '"') }}
    Stop-Transcript | Out-Null
}}
""")
    flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy",
                      "Bypass", "-WindowStyle", "Hidden", "-File", runner],
                     creationflags=flags, close_fds=True,
                     cwd=os.path.dirname(install_ps1))


def take_update_status() -> dict:
    """The result the last update left behind (and forget it), or {}."""
    try:
        with open(UPDATE_STATUS, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        os.remove(UPDATE_STATUS)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def round_rect(c: tk.Canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def pill(c: tk.Canvas, x1, y, x2, h, color):
    """A bar with round ends from x1 to x2, centered on y."""
    if x2 - x1 < h:
        x2 = x1 + h
    c.create_line(x1 + h / 2, y, x2 - h / 2, y, width=h, fill=color,
                  capstyle=tk.ROUND)


def main() -> None:
    if already_running():
        return
    root = tk.Tk()
    root.title(TITLE)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=KEY)
    try:
        root.attributes("-transparentcolor", KEY)
    except tk.TclError:
        pass

    had_settings = os.path.isfile(SETTINGS_FILE)
    cfg = load_settings()
    # Everything is laid out at scale 1 and multiplied by cfg["scale"], so
    # text, bars and spacing all grow and shrink together.

    def s(v: float) -> float:
        return v * cfg["scale"]

    def font(size: float, *style: str) -> tuple:
        return (SANS, max(6, round(size * cfg["scale"])), *style)

    def width() -> int:
        return round(W * cfg["scale"])

    theme = {"at": 0.0, "c": THEMES["dark"]}

    def colors() -> dict:
        if cfg["theme"] != "auto":
            return THEMES[cfg["theme"]]
        if time.time() - theme["at"] > 5:  # follow Windows, checked lazily
            theme["at"] = time.time()
            theme["c"] = THEMES["light" if windows_uses_light_theme() else "dark"]
        return theme["c"]

    def default_xy() -> tuple:
        return max(0, root.winfo_screenwidth() - width() - 24), 48

    x, y = cfg["x"], cfg["y"]
    h0 = round(s(HEADER_H + EMPTY_H))
    if not (isinstance(x, int) and isinstance(y, int)
            and point_on_a_screen(x + 10, y + 10)
            and point_on_a_screen(x + width() - 10, y + 10)):
        x, y = default_xy()  # unset, or that monitor is gone
    root.geometry(f"{width()}x{h0}+{x}+{y}")

    canvas = tk.Canvas(root, bg=KEY, highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    state = {"h": 0, "mode": "", "x": 0, "y": 0, "px": 0, "py": 0,
             "hits": [], "seen": {}, "rows": [], "loaded": 0.0,
             "update_hit": None, "offered": "", "dialog": None,
             "failure_shown": False}
    updater = Updater()
    ui_jobs = queue.SimpleQueue()  # work from other threads, run on Tk's

    def on_grip(e: "tk.Event") -> bool:
        return e.x >= width() - s(GRIP) and e.y >= state["h"] - s(GRIP)

    def row_link(e: "tk.Event") -> str:
        for y0, y1, link in state["hits"]:
            if y0 <= e.y < y1:
                return link
        return ""

    def set_scale(v: float) -> None:
        v = max(MIN_SCALE, min(MAX_SCALE, v))
        if abs(v - cfg["scale"]) > 0.001:
            cfg["scale"] = v
            state["h"] = 0  # force a resize on the next draw
            draw()

    def press(e: "tk.Event") -> None:
        if e.x >= width() - s(34) and e.y <= s(HEADER_H):
            root.destroy()
            return
        box = state["update_hit"]
        if box and box[0] <= e.x <= box[1] and e.y <= s(HEADER_H):
            offer_update(force=True)
            return
        state["mode"] = "resize" if on_grip(e) else "move"
        state["x"], state["y"] = e.x, e.y
        state["px"], state["py"] = root.winfo_pointerx(), root.winfo_pointery()

    def motion(e: "tk.Event") -> None:
        if state["mode"] == "resize":
            set_scale((root.winfo_pointerx() - root.winfo_rootx()) / W)
        elif state["mode"] == "move":
            root.geometry(f"+{root.winfo_pointerx() - state['x']}"
                          f"+{root.winfo_pointery() - state['y']}")

    def release(e: "tk.Event") -> None:
        mode, state["mode"] = state["mode"], ""
        moved = (abs(root.winfo_pointerx() - state["px"])
                 + abs(root.winfo_pointery() - state["py"]))
        if mode == "resize":
            save_settings(cfg)
        elif mode == "move" and moved <= CLICK_SLOP:
            link = row_link(e)  # a click, not a drag: open that session
            if link and sys.platform == "win32":
                try:
                    os.startfile(link)
                except OSError as ex:
                    log_error("open session", ex)
        elif mode == "move":
            cfg["x"], cfg["y"] = root.winfo_x(), root.winfo_y()
            save_settings(cfg)

    def hover(e: "tk.Event") -> None:
        box = state["update_hit"]
        if on_grip(e):
            canvas.config(cursor="size_nw_se")
        elif box and box[0] <= e.x <= box[1] and e.y <= s(HEADER_H):
            canvas.config(cursor="hand2")
        else:
            canvas.config(cursor="hand2" if row_link(e) else "")

    def wheel(e: "tk.Event") -> None:
        set_scale(cfg["scale"] + (0.1 if e.delta > 0 else -0.1))
        save_settings(cfg)

    # Right-click menu: settings.
    sound_var = tk.BooleanVar(value=bool(cfg["sound"]))
    theme_var = tk.StringVar(value=cfg["theme"])

    def apply_sound() -> None:
        cfg["sound"] = bool(sound_var.get())
        save_settings(cfg)

    def apply_theme() -> None:
        cfg["theme"] = theme_var.get()
        theme["at"] = 0.0
        save_settings(cfg)

    def reset_place() -> None:
        cfg["scale"], cfg["x"], cfg["y"] = 1.0, None, None
        save_settings(cfg)
        state["h"] = 0
        draw()
        nx, ny = default_xy()
        root.geometry(f"+{nx}+{ny}")

    menu = tk.Menu(root, tearoff=0)
    menu.add_checkbutton(label="Sound when a session finishes or needs you",
                         variable=sound_var, command=apply_sound)
    themes = tk.Menu(menu, tearoff=0)
    for label, value in (("Match Windows", "auto"), ("Dark", "dark"),
                         ("Light", "light")):
        themes.add_radiobutton(label=label, value=value, variable=theme_var,
                               command=apply_theme)
    menu.add_cascade(label="Theme", menu=themes)
    menu.add_separator()
    menu.add_command(label="Reset size and position", command=reset_place)
    menu.add_command(label="Close widget", command=root.destroy)
    menu.add_separator()

    def open_project() -> None:
        try:
            import webbrowser
            webbrowser.open(PROJECT_URL)
        except Exception as ex:
            log_error("open project page", ex)

    def show_changes() -> None:
        notes = changelog_since("0") or "No changelog in this copy."
        note_window(f"What's new  ·  v{VERSION}", notes, [("Close", None)])

    menu.add_command(label="What's new (changelog)", command=show_changes)
    menu.add_command(label="Check for updates", command=lambda: check_now())
    menu.add_command(label=f"About: Task progress widget v{VERSION} by {AUTHOR}",
                     command=open_project)

    def context(e: "tk.Event") -> None:
        latest = updater.latest
        menu.entryconfig(menu.index("end") - 1, label=(
            f"Update to v{latest['version']}..." if latest else "Check for updates"))
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    def check_now() -> None:
        if updater.latest:
            offer_update(force=True)
            return

        def work() -> None:
            try:
                updater.check()
                found = "new" if updater.latest else "none"
            except Exception:
                found = "error"
            ui_jobs.put(lambda: checked(found))

        def checked(found: str) -> None:
            if found == "new":
                offer_update(force=True)
            elif found == "none":
                note_window("Up to date", f"You have the latest version, v{VERSION}.",
                            [("OK", None)])
            else:
                note_window("Couldn't check", "GitHub could not be reached. "
                            "The widget will try again later by itself.",
                            [("OK", None)])

        threading.Thread(target=work, daemon=True).start()

    def note_window(title: str, body: str, buttons: list) -> None:
        """A small card in the widget's own look, next to the widget.

        `buttons` is [(label, callback or None)]; the first is the main one.
        Any button closes the card.
        """
        c = colors()
        old = state["dialog"]
        if old is not None:  # one card at a time: the new one replaces it
            try:
                old.destroy()
            except tk.TclError:
                pass
        win = tk.Toplevel(root)
        state["dialog"] = win
        win.bind("<Destroy>", lambda e: state.update(dialog=None)
                 if e.widget is win and state["dialog"] is win else None)
        win.title(title)
        win.configure(bg=c["card"])
        win.attributes("-topmost", True)
        win.resizable(False, False)
        frame = tk.Frame(win, bg=c["card"], padx=18, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=title, bg=c["card"], fg=c["ink"],
                 font=(SERIF[0], 13), anchor="w").pack(fill="x")
        text = tk.Text(frame, width=58, height=4,
                       bg=c["card"], fg=c["ink"], relief="flat", wrap="word",
                       font=(SANS, 9), highlightthickness=0, padx=0, pady=8,
                       spacing1=1, spacing3=3)
        text.tag_configure("h", font=(SANS, 10, "bold"), foreground=c["coral"],
                           spacing1=8)
        text.tag_configure("b", font=(SANS, 9, "bold"))
        # Count the wrapped lines ourselves, with the fonts' own widths, so
        # the box fits the text without waiting for Tk to lay it out.
        import tkinter.font as tkfont
        fonts = {"": tkfont.Font(family=SANS, size=9),
                 "b": tkfont.Font(family=SANS, size=9, weight="bold"),
                 "h": tkfont.Font(family=SANS, size=10, weight="bold")}
        wrap_px = int(text.cget("width")) * fonts[""].measure("0")
        shown = 0

        def wrapped(line: str, f) -> int:
            rows, cur = 1, ""
            for word in line.split(" "):
                trial = f"{cur} {word}" if cur else word
                if cur and f.measure(trial) > wrap_px:
                    rows, cur = rows + 1, word
                else:
                    cur = trial
            return rows

        for line in body.strip().splitlines():
            tag = ()
            if line.startswith("#"):
                line, tag = line.lstrip("# ").strip(), ("h",)
            elif line.lstrip().startswith(("- ", "* ")):
                line = "  •  " + line.lstrip()[2:]
            # Markdown **bold** and `code`, shown plainly.
            parts = line.replace("`", "").split("**")
            for i, part in enumerate(parts):
                text.insert("end", part, tag + (("b",) if i % 2 else ()))
            text.insert("end", "\n", tag)
            plain = "".join(parts)
            shown += wrapped(plain, fonts["h" if tag else ("b" if len(parts) > 1 else "")])
        text.configure(state="disabled")
        text.pack(fill="both", expand=True)
        row = tk.Frame(frame, bg=c["card"])
        row.pack(fill="x", pady=(8, 0))

        def press_btn(cb) -> None:
            win.destroy()
            if cb:
                cb()

        for i, (label, cb) in enumerate(reversed(buttons)):
            main_btn = i == len(buttons) - 1
            tk.Button(row, text=label, command=lambda cb=cb: press_btn(cb),
                      bg=c["coral"] if main_btn else c["track"],
                      fg="#ffffff" if main_btn else c["ink"],
                      activebackground=c["coral_hi"], relief="flat", bd=0,
                      padx=14, pady=5, font=(SANS, 9, "bold" if main_btn else ""),
                      cursor="hand2").pack(side="right", padx=(8, 0))
        win.update_idletasks()
        if sys.platform == "win32" and c is THEMES["dark"]:
            try:  # dark title bar to match (Windows 10 2004+ / 11)
                import ctypes
                hwnd = ctypes.c_void_p(int(win.wm_frame(), 16))
                on = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
            except Exception:
                pass
        # Fit the text box to the wrapped text, now that it has its width.
        text.configure(height=min(24, max(2, shown)))
        win.update_idletasks()
        ww, wh = win.winfo_width(), win.winfo_height()
        x = root.winfo_x() - ww - 12
        if x < 0:
            x = root.winfo_x() + width() + 12
        win.geometry(f"+{max(0, x)}+{max(0, root.winfo_y())}")

    def offer_update(force: bool = False) -> None:
        """Tell the person about a new release, once per version unless asked."""
        latest = updater.latest
        if not latest:
            return
        v = latest["version"]
        if not force and (state["offered"] == v or cfg.get("skip_version") == v):
            return
        state["offered"] = v

        def skip() -> None:
            cfg["skip_version"] = v
            save_settings(cfg)

        notes = "\n".join(
            line for line in latest["notes"].splitlines()
            if not line.startswith(("Download `", "Upgrading:", "Not affiliated"))
        ).strip() or "See the release page for what changed."
        buttons = [("Update now", updater.install), ("Later", None)]
        if not latest["zip"]:
            buttons = [("Open release page",
                        lambda: __import__("webbrowser").open(latest["page"])),
                       ("Later", None)]
        buttons.append(("Skip this version", skip))
        note_window(f"Update available: v{v}",
                    f"You have v{VERSION}.\n\n{notes}", buttons)

    canvas.bind("<Button-1>", press)
    canvas.bind("<B1-Motion>", motion)
    canvas.bind("<ButtonRelease-1>", release)
    canvas.bind("<Motion>", hover)
    canvas.bind("<Control-MouseWheel>", wheel)
    canvas.bind("<Button-3>", context)

    def draw_row(y: float, r: dict, now_ms: float, c: dict) -> None:
        total, completed = r["total"], r["completed"]
        elapsed = (now_ms - r["started"]) if r["started"] > 0 else 0
        pad, bar_w, bar_h = s(PAD), s(W - 2 * PAD), s(BAR_H)
        w = width()
        status = r["status"]

        # Status dot: breathing coral while working, slow amber pulse while
        # waiting on the person, green when done.
        cy = y + s(11)
        if status == "finished":
            canvas.create_oval(pad, cy - s(3.5), pad + s(7), cy + s(3.5),
                               fill=c["success"], width=0)
        else:
            amber = status == "waiting"
            t = (math.sin(now_ms / (520.0 if amber else 260.0)) + 1) / 2
            rad, cx = s(3 + 1.2 * t), pad + s(3)
            canvas.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, width=0,
                               fill=mix(c["card"], c["amber" if amber else "coral"],
                                        0.55 + 0.45 * t))

        # The session's title as the app shows it; the request text if the
        # app's files don't have one.
        name = r["title"] or r["prompt"] or "(untitled session)"
        if r["cli"]:
            name = "› " + name  # terminal session
        canvas.create_text(pad + s(14), cy, text=clip(name, 34), fill=c["ink"],
                           anchor="w", font=font(9))

        by = y + s(30)
        pill(canvas, pad, by, pad + bar_w, bar_h, c["track"])
        frac = 0.0
        if total:
            within = 0.0
            if status == "working" and r["avg"] > 0:
                within = max(0.0, min(0.95, elapsed / r["avg"]))
            frac = min(1.0, (completed + within) / total)

        if status == "finished":
            pill(canvas, pad, by, pad + bar_w, bar_h, c["success"])
            right, right_c = "done", c["success"]
            info, info_c = "Finished", c["success"]
        elif status == "waiting":
            if total:
                pill(canvas, pad, by, pad + max(bar_h, bar_w * frac), bar_h,
                     c["amber"])
            right, right_c = "needs you", c["amber"]
            info = WAITING_TEXT.get(r["waiting"], "Waiting for you")
            info_c = c["amber"]
        elif total == 0:
            seg = bar_w / 4
            phase = (now_ms % 2400) / 1200.0
            pos = phase if phase <= 1 else 2 - phase
            # ease in/out so it glides instead of bouncing
            pos = 0.5 - 0.5 * math.cos(pos * math.pi)
            left = pad + (bar_w - seg) * pos
            pill(canvas, left, by, left + seg, bar_h, c["coral"])
            right, right_c = f"{int(elapsed / 1000)}s", c["soft"]
            info, info_c = "Working, no task list", c["soft"]
        else:
            fill_x = pad + max(bar_h, bar_w * frac)
            pill(canvas, pad, by, fill_x, bar_h, c["coral"])
            # Soft highlight drifting across the filled part.
            span = fill_x - pad - bar_h
            if span > s(24):
                gx = pad + bar_h / 2 + ((now_ms % 1600) / 1600.0) * span
                for k, gw in enumerate((18, 10, 4)):
                    col = mix(c["coral"], c["coral_hi"], (k + 1) / 3)
                    a = max(pad + bar_h / 2, gx - s(gw) / 2)
                    b = min(fill_x - bar_h / 2, gx + s(gw) / 2)
                    if b > a:
                        canvas.create_line(a, by, b, by,
                                           width=max(1, bar_h - s(2)),
                                           fill=col, capstyle=tk.ROUND)
            right, right_c = f"{int(frac * 100)}%", c["coral"]
            eta = fmt_eta(r["avg"] * (total - completed) - elapsed)
            step = f"  ·  {r['label']}" if r["label"] else ""
            info = clip(f"{completed} of {total}  ·  {eta}{step}", 50)
            info_c = c["soft"]

        canvas.create_text(w - pad, cy, text=right, fill=right_c, anchor="e",
                           font=font(9, "bold"))
        canvas.create_text(pad, by + s(15), text=info, fill=info_c,
                           anchor="w", font=font(8))

    def notify(rows: list) -> None:
        """Beep when a session finishes or starts waiting on the person."""
        seen, now = state["seen"], {r["id"]: r["status"] for r in rows}
        if cfg["sound"] and seen is not None:
            for rid, st in now.items():
                before = seen.get(rid)
                if st == "waiting" and before != "waiting":
                    beep("waiting")
                    break
                if st == "finished" and before in ("working", "waiting"):
                    beep("finished")
                    break
        state["seen"] = now

    def draw() -> int:
        """Draw everything once; returns how many rows are animating."""
        now_ms = time.time() * 1000
        if now_ms / 1000 - state["loaded"] >= LOAD_EVERY_S:
            state["loaded"] = now_ms / 1000
            state["rows"] = load_sessions(now_ms)
        every = state["rows"]
        rows = every[:MAX_ROWS]
        hidden = len(every) - len(rows)
        c = colors()
        w = width()
        pad = s(PAD)

        h = round(s(HEADER_H + (len(rows) * ROW_H if rows else EMPTY_H) + 6
                    + (MORE_H if hidden else 0)))
        if h != state["h"]:
            state["h"] = h
            root.geometry(f"{w}x{h}")

        canvas.delete("all")
        # Card with a 1px soft border.
        round_rect(canvas, 0, 0, w - 1, h - 1, s(RADIUS), fill=c["border"],
                   outline="")
        round_rect(canvas, 1, 1, w - 2, h - 2, s(RADIUS) - 1, fill=c["card"],
                   outline="")

        working = sum(1 for r in every if r["status"] == "working")
        waiting = sum(1 for r in every if r["status"] == "waiting")
        canvas.create_text(pad, s(21), text="Claude", fill=c["ink"], anchor="w",
                           font=(SERIF[0], max(7, round(SERIF[1] * cfg["scale"]))))
        parts = []
        if working:
            parts.append(f"{working} working")
        if waiting:
            parts.append(f"{waiting} needs you")
        sub = "  ·  ".join(parts) if parts else ("idle" if not rows else "")
        canvas.create_text(w - pad - s(2), s(21), text="✕", fill=c["soft"],
                           font=font(9))
        sub_end = w - pad - s(18)  # the subtitle stops short of the ✕
        state["update_hit"] = None
        if updater.latest or updater.phase:
            label = {"downloading": "Downloading...", "installing": "Installing...",
                     "failed": "Update failed"}.get(updater.phase, "Update")
            right_x = w - pad - s(22)
            tid = canvas.create_text(right_x, s(21), text=label, anchor="e",
                                     fill="#ffffff", font=font(8, "bold"))
            x0, y0, x1, y1 = canvas.bbox(tid)
            round_rect(canvas, x0 - s(8), y0 - s(2), x1 + s(8), y1 + s(2), s(8),
                       fill=c["amber"] if updater.phase == "failed" else c["coral"],
                       outline="")
            canvas.tag_raise(tid)
            state["update_hit"] = (x0 - s(8), x1 + s(8))
            sub_end = x0 - s(14)
        if sub:
            # Shorter wordings, tried in turn, so it never runs under the badge.
            options = [sub, sub.replace("  ·  ", " · ")]
            if working and waiting:
                options.append(f"{working + waiting} busy · {waiting} needs you")
            options.append(f"{working + waiting} busy" if parts else sub)
            tid = canvas.create_text(pad + s(60), s(22), text=sub, fill=c["soft"],
                                     anchor="w", font=font(8))
            for text in options:
                canvas.itemconfigure(tid, text=text)
                if canvas.bbox(tid)[2] <= sub_end:
                    break
        canvas.create_line(pad, s(HEADER_H - 2), w - pad, s(HEADER_H - 2),
                           fill=c["edge"])

        hits = []
        if not rows:
            canvas.create_text(pad, s(HEADER_H + 14), text="Nothing running",
                               fill=c["soft"], anchor="w", font=font(8))
        for i, r in enumerate(rows):
            y = s(HEADER_H + 4 + i * ROW_H)
            if i:
                canvas.create_line(pad, y - s(4), w - pad, y - s(4),
                                   fill=c["track"])
            draw_row(y, r, now_ms, c)
            if r["link"]:
                hits.append((y - s(4), y + s(ROW_H - 4), r["link"]))
        state["hits"] = hits
        if hidden:
            # Rows are sorted waiting-first, so what's hidden is the least urgent.
            hw = sum(1 for r in every[MAX_ROWS:] if r["status"] == "waiting")
            more = f"+{hidden} more session{'s' if hidden > 1 else ''}"
            if hw:
                more += f" ({hw} need{'s' if hw == 1 else ''} you)"
            yb = s(HEADER_H + 4 + len(rows) * ROW_H)
            canvas.create_line(pad, yb - s(4), w - pad, yb - s(4), fill=c["track"])
            canvas.create_text(pad, yb + s(MORE_H / 2 - 4), text=more, anchor="w",
                               fill=c["amber"] if hw else c["soft"], font=font(8))

        # Resize grip: three short diagonal strokes in the bottom-right corner.
        gx, gy = w - s(6), h - s(6)
        for n in (4, 8, 12):
            canvas.create_line(gx - s(n), gy, gx, gy - s(n), fill=c["edge"],
                               width=max(1, s(1.2)))
        notify(every)
        return working + waiting

    # Claude's computer control minimizes every window it wasn't given, this
    # one included, and leaves it minimized. Our window can't be minimized any
    # other way (it has no title bar or taskbar button), so a minimize means
    # Claude is controlling the screen: come straight back, but hidden from
    # screenshots and letting clicks pass through, so Claude never sees or
    # clicks it. Back to normal once no minimize has happened for a while.
    ctl = {"top": 0, "until": 0.0, "on": False}

    def guard() -> None:
        if sys.platform != "win32":
            return
        import ctypes
        u32 = ctypes.windll.user32
        vp = ctypes.c_void_p
        if not ctl["top"]:
            u32.FindWindowW.restype = vp
            u32.GetWindowThreadProcessId.argtypes = [vp, vp]
            for fn in ("IsIconic", "IsWindowVisible"):
                getattr(u32, fn).argtypes = [vp]
            u32.ShowWindow.argtypes = [vp, ctypes.c_int]
            u32.SetWindowDisplayAffinity.argtypes = [vp, ctypes.c_uint]
            u32.GetWindowLongW.argtypes = [vp, ctypes.c_int]
            u32.SetWindowLongW.argtypes = [vp, ctypes.c_int, ctypes.c_long]
            u32.SetWindowPos.argtypes = [vp, vp, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int,
                                         ctypes.c_uint]
            # The widget's real window: the titled "TkTopLevel" one in this
            # process. Tk keeps another, hidden helper window; never touch it.
            top = u32.FindWindowW(None, TITLE)
            pid = ctypes.c_ulong()
            if top:
                u32.GetWindowThreadProcessId(top, ctypes.byref(pid))
            if not top or pid.value != os.getpid():
                return  # not created yet; try again next tick
            ctl["top"] = top
        top = ctl["top"]
        now = time.time()
        if u32.IsIconic(top):
            ctl["until"] = now + CONTROL_QUIET_S
            if not ctl["on"]:
                ctl["on"] = True
                u32.SetWindowDisplayAffinity(top, 0x11)  # hide from capture
                ex = u32.GetWindowLongW(top, -20)
                # click-through (needs layered, which it already is)
                u32.SetWindowLongW(top, -20, ex | 0x20 | 0x80000)
            u32.ShowWindow(top, 4)  # SW_SHOWNOACTIVATE: back, no focus steal
            # HWND_TOPMOST, without moving, resizing or taking focus
            u32.SetWindowPos(top, vp(-1), 0, 0, 0, 0, 0x13)
        elif ctl["on"] and now > ctl["until"]:
            ctl["on"] = False
            u32.SetWindowDisplayAffinity(top, 0)
            ex = u32.GetWindowLongW(top, -20)
            u32.SetWindowLongW(top, -20, ex & ~0x20)

    def update_failed(reason: str) -> None:
        note_window("Update didn't finish",
                    f"{reason}\n\nYour current version still works. You can "
                    "try again from the right-click menu, or download the "
                    f"update from the project page.\n\nDetails: {UPDATE_LOG}",
                    [("OK", None), ("Open project page", open_project)])

    def refresh() -> None:
        busy = 0
        try:
            try:
                guard()
            except Exception as ex:  # never let this stop the widget drawing
                if not ctl.get("logged"):
                    ctl["logged"] = True
                    log_error("guard", ex)
            try:
                busy = draw()
            except Exception as ex:
                log_error("draw", ex)
            try:
                while True:
                    try:
                        job = ui_jobs.get_nowait()
                    except queue.Empty:
                        break
                    job()
                if updater.latest and not updater.phase:
                    offer_update()
                if updater.phase == "installing" and time.time() - state.get("polled", 0) > 2:
                    # The installer closes this widget when it gets going; if
                    # it fails before that, its result shows up here instead.
                    state["polled"] = time.time()
                    result = take_update_status()
                    if result and not result.get("ok"):
                        updater.error = str(result.get("error") or "the installer stopped")
                        updater.phase = "failed"
                if updater.phase == "failed" and not state["failure_shown"]:
                    state["failure_shown"] = True
                    update_failed(f"The update couldn't be installed: {updater.error}.")
                elif updater.phase != "failed":
                    state["failure_shown"] = False
            except Exception as ex:
                log_error("update notice", ex)
        finally:
            try:
                root.after(50 if busy or state["mode"] else 500, refresh)
            except tk.TclError:
                pass  # the window is gone

    # First run after an update the widget started: say if it failed.
    def later(fn) -> None:
        """Run fn shortly after start; a failing notice never stops the widget."""
        def run() -> None:
            try:
                fn()
            except Exception as ex:
                log_error("notice", ex)
        root.after(800, run)

    result = take_update_status()
    if result and not result.get("ok"):
        later(lambda: update_failed(
            str(result.get("error") or "The installer stopped part-way.")))

    # First run of a new version: show what changed since the last one.
    last = cfg.get("last_version")
    if last != VERSION:
        if had_settings and version_tuple(last or "0.2.2") < version_tuple(VERSION):
            notes = changelog_since(last or "0.2.2")
            if notes:
                later(lambda: note_window(
                    f"Updated to v{VERSION}", notes + "\n\nIf this update changed "
                    "the Claude mod, fully quit and reopen Claude to finish.",
                    [("Got it", None)]))
        cfg["last_version"] = VERSION
        save_settings(cfg)

    titles.start()
    updater.start()
    state["seen"] = None  # first draw only records, never beeps
    refresh()
    root.mainloop()


if __name__ == "__main__":
    main()
