"""Puts the saved item set for the champion just picked into the in-game shop. No panel and no Claude.

It runs in the background without a window and does one thing: in champion select it reads the player's champion
from the League client and writes that champion's set from `sets/compiled.json` (see sets.py) to the file the
game loads. A reroll or a swap writes the new champion's set. When the match is over the file is removed, because
a set in that folder shows for every champion (see itemset.py).

The game reads the file once, when the match loads, so the set in the shop is the one for the champion held when
champion select ended. The client is polled once a second in champion select to keep that current.

It works the same whether or not the full coach is running. The coach writes the set from its own plan to a second
file (see itemset.py), so the shop can list both. If the coach was closed in the middle of a match its file is left
behind, and this program removes it.

    pythonw -m aramcoach.setwatch            run it (no window)
    python  -m aramcoach.setwatch --install  start it with Windows, and start it now
    python  -m aramcoach.setwatch --status   is it running, and how many sets it has
    python  -m aramcoach.setwatch --restart  stop it and start it again, after its code changed
    python  -m aramcoach.setwatch --stop
    python  -m aramcoach.setwatch --uninstall
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import config, itemset, lcu, sets
from .log import log

ARAM_MAP = 12
IN_MATCH = ("GameStart", "InProgress", "Reconnect", "FailedToLaunch")
PID_FILE = config.CACHE_DIR / "setwatch.json"
STOP_FILE = config.CACHE_DIR / "setwatch.stop"
_MUTEX = "Local\\aramcoach-setwatch"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CODE = ("setwatch.py", "sets.py", "itemset.py", "lcu.py", "config.py")


def _kernel():
    """kernel32 with handle-sized return types: the default, a C int, can cut a handle short on 64-bit Windows."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name in ("OpenProcess", "CreateMutexW", "OpenMutexW"):
        getattr(kernel, name).restype = ctypes.c_void_p
    kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel


# ---- the full coach ----------------------------------------------------------

def _alive(pid: int) -> bool:
    """Whether a process with this id exists. Never signals it: on Windows os.kill(pid, 0) would end it."""
    if os.name != "nt":
        return Path(f"/proc/{pid}").exists()
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000, False, int(pid))                    # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    found = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(found) and code.value == 259                               # STILL_ACTIVE


def coach_running() -> bool:
    """Whether the full coach is up. Its run file can outlive it, so the process and the port are both checked."""
    try:
        other = json.loads(config.RUN_FILE.read_text(encoding="utf-8"))
        pid, port = int(other["pid"]), int(other["port"])
    except (OSError, ValueError, TypeError, KeyError):
        return False
    if not _alive(pid):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


# ---- the watcher -------------------------------------------------------------

class Watcher:
    """Keeps the item set file in step with the champion the player holds. `tick` is one look at the client."""

    def __init__(self, client=lcu, path=None, compiled=None, coach=coach_running, note=log, coach_path=None):
        self.client = client
        self.path = path or itemset._path            # where the game reads the set; None while the folder is unknown
        self.coach_path = coach_path or (lambda: itemset._path(itemset.COACH_FILE))
        self.compiled = compiled or sets.COMPILED
        self.coach = coach
        self.note = note
        self.phase = None        # the client's phase at the last look; None while the client is closed
        self.written = None      # (champion number, version of the saved sets) the file on disk was last settled for
        self.final = False       # the champion of the match now loading or running has been dealt with
        self.clean = False       # the file is known to be gone; False until this program has looked once
        self.aram = None         # whether this champion select is on the ARAM map; None until the client says
        self.tries = 0           # looks at a starting match that did not yet name the player's champion
        self._sets, self._stamp = {}, None

    def saved(self) -> dict:
        """The saved sets by champion number, read again whenever the file changes."""
        try:
            found = self.compiled.stat()
        except OSError:
            return self._sets
        stamp = (found.st_mtime_ns, found.st_size)   # the time alone can be the same for two writes close together
        if stamp != self._stamp:
            try:
                self._sets = json.loads(self.compiled.read_text(encoding="utf-8")).get("sets") or {}
                self._stamp = stamp
            except (OSError, ValueError):
                pass             # caught halfway through a rewrite: keep the last good copy and look again next time
        return self._sets

    def tick(self) -> float:
        """Look at the client once and bring the file up to date. Returns the seconds to wait before the next look."""
        phase = self.client.phase()
        if phase is None:
            self.phase = None
            return 5.0                               # the client is closed
        previous, self.phase = self.phase, phase
        if phase != previous:
            self.note("setwatch_phase", phase=phase)
        if phase == "ChampSelect":
            if previous != "ChampSelect":
                self.aram, self.final, self.tries = None, False, 0
            self._read_map()
            picks = self.client.champ_select()
            if picks:
                self.want(picks[0])
            return 1.0
        if phase in IN_MATCH:
            if not self.final:
                # The champion is settled now. One more look covers a swap in the last second of champion select,
                # and a start of this program while a match was already loading.
                self._read_map()
                teams = self.client.match_teams()
                self.tries += 1
                if teams:
                    self.final = True
                    self.want(teams[0])
                elif self.tries >= 60:
                    self.final = True                # the client never named the champion; stop asking for this match
            return 5.0 if self.final else 1.0
        self.final, self.aram, self.tries = False, None, 0
        if not self.clean:
            self.clear()                             # back in the client with no match: the set no longer applies
        return 3.0

    def _read_map(self):
        if self.aram is None:
            queue = self.client.queue_info() or {}
            if queue.get("mapId") is not None:
                self.aram = queue["mapId"] == ARAM_MAP

    def want(self, key: int):
        """Make the file on disk the set for this champion, or remove it when there is none to show."""
        sets_now = self.saved()
        marker = (key, self._stamp, self.aram)
        path = self.path()
        if path is None:
            return                                   # League's folder was not found; the next look tries again
        item_set = sets_now.get(str(key)) if self.aram is not False else None
        if marker == self.written:
            if item_set is None or path.exists():
                return
            self.note("setwatch_missing", champion=item_set.get("championKey"))   # something removed it: write it again
        try:
            self._drop_coach_file()
            if item_set is None:
                path.unlink(missing_ok=True)
                self.clean = True
                self.note("setwatch_none", champion=key,
                          why="not on the ARAM map" if self.aram is False else "no saved set for this champion")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Written beside the file and moved over it, so the game never reads half a set.
                draft = path.with_suffix(".tmp")
                draft.write_text(json.dumps(item_set, indent=2), encoding="utf-8")
                os.replace(draft, path)
                self.clean = False
                self.note("setwatch_wrote", champion=item_set.get("championKey"), title=item_set.get("title"),
                          rows=len(item_set.get("blocks") or []), phase=self.phase)
        except OSError as exc:
            self.note("setwatch_error", error=repr(exc))
            return                                   # the file was in use; the next look tries again
        self.written = marker

    def _drop_coach_file(self):
        """Remove the coach's own set when the coach is not running: it is for an earlier champion or match."""
        path = self.coach_path()
        if path is not None and path.exists() and not self.coach():
            path.unlink(missing_ok=True)
            self.note("setwatch_removed", what="a set left by a coach that is no longer running")

    def clear(self):
        path = self.path()
        if path is None:
            return
        try:
            existed = path.exists()
            path.unlink(missing_ok=True)
            self._drop_coach_file()
        except OSError as exc:
            self.note("setwatch_error", error=repr(exc))
            return
        self.clean, self.written = True, None
        if existed:
            self.note("setwatch_removed")


# ---- running it --------------------------------------------------------------

def _mutex(create: bool):
    """Windows keeps one named mutex for as long as a watcher runs. Returns (handle, it already existed)."""
    if os.name != "nt":
        return None, False
    kernel = _kernel()
    if create:
        handle = kernel.CreateMutexW(None, False, _MUTEX)
        return handle, ctypes.get_last_error() == 183                      # ERROR_ALREADY_EXISTS
    handle = kernel.OpenMutexW(0x00100000, False, _MUTEX)                    # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
    return None, bool(handle)


def is_running() -> bool:
    return _mutex(create=False)[1]


def run() -> int:
    handle, already = _mutex(create=True)
    if already:
        return 0                                     # one is enough; the one already running carries on
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    STOP_FILE.unlink(missing_ok=True)
    PID_FILE.write_text(json.dumps({"pid": os.getpid(), "started": time.time()}), encoding="utf-8")
    watcher = Watcher()
    log("setwatch_start", pid=os.getpid(), sets=len(watcher.saved()))
    try:
        while not STOP_FILE.exists():
            try:
                wait = watcher.tick()
            except Exception as exc:                 # nothing here is worth stopping for: note it and look again
                log("setwatch_error", error=repr(exc))
                wait = 5.0
            until = time.time() + wait
            while time.time() < until and not STOP_FILE.exists():
                time.sleep(0.5)
    finally:
        STOP_FILE.unlink(missing_ok=True)
        PID_FILE.unlink(missing_ok=True)
        log("setwatch_stop", pid=os.getpid())
    return 0


def _pythonw() -> Path:
    windowless = Path(sys.executable).with_name("pythonw.exe")
    return windowless if windowless.exists() else Path(sys.executable)


def start() -> bool:
    """Start a watcher in the background with no window. True when one is running afterwards."""
    if not is_running():
        flags = _NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(_pythonw()), "-m", "aramcoach.setwatch"], cwd=str(config.ROOT), creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        deadline = time.time() + 15
        while not is_running() and time.time() < deadline:
            time.sleep(0.3)
    return is_running()


def stop() -> bool:
    """Ask the running watcher to stop. True when none is running afterwards."""
    if is_running():
        STOP_FILE.write_text("stop", encoding="utf-8")
        deadline = time.time() + 15
        while is_running() and time.time() < deadline:
            time.sleep(0.3)
    if not is_running():
        STOP_FILE.unlink(missing_ok=True)
    return not is_running()


def _shortcut() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "ARAM Coach item sets.lnk"


def install() -> Path:
    """A shortcut in the Windows Startup folder that runs the watcher without a window at sign-in."""
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ARAMCOACH_LNK); "
              "$s.TargetPath = $env:ARAMCOACH_EXE; $s.Arguments = '-m aramcoach.setwatch'; "
              "$s.WorkingDirectory = $env:ARAMCOACH_DIR; "
              "$s.Description = 'Puts the saved item set for your champion into the League shop'; $s.Save()")
    env = dict(os.environ, ARAMCOACH_LNK=str(_shortcut()), ARAMCOACH_EXE=str(_pythonw()), ARAMCOACH_DIR=str(config.ROOT))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env, check=True,
                   timeout=60, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL, capture_output=True)
    return _shortcut()


def status() -> str:
    lines = []
    try:
        started = json.loads(PID_FILE.read_text(encoding="utf-8")).get("started")
    except (OSError, ValueError):
        started = None
    if is_running():
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(started)) if started else "an unknown time"
        lines.append(f"Running since {since}.")
        changed = max((config.PKG_DIR / name).stat().st_mtime for name in _CODE)
        if started and changed > started + 2:
            lines.append("Its code changed after it started, so it is running the old code. Use --restart.")
    else:
        lines.append("Not running.")
    lines.append(f"Starts with Windows: {'yes' if os.name == 'nt' and _shortcut().exists() else 'no'}.")
    try:
        data = json.loads(sets.COMPILED.read_text(encoding="utf-8"))
        lines.append(f"{len(data.get('sets') or {})} saved sets, built {data.get('built')}.")
    except (OSError, ValueError):
        lines.append("No saved sets yet. Run: python -m aramcoach.sets")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(prog="aramcoach.setwatch", description=__doc__.split("\n\n")[0])
    for flag in ("install", "uninstall", "start", "stop", "restart", "status"):
        parser.add_argument(f"--{flag}", action="store_true")
    args = parser.parse_args()
    if args.status:
        print(status())
    elif args.install:
        print(f"Created {install()}")
        print("Started." if start() else "The shortcut is in place but the program did not start.")
    elif args.uninstall:
        _shortcut().unlink(missing_ok=True)
        print("Removed from Windows startup." + (" Stopped." if stop() else " It is still running."))
    elif args.stop:
        print("Stopped." if stop() else "It did not stop within 15 seconds.")
    elif args.restart or args.start:
        if args.restart and not stop():
            print("It did not stop within 15 seconds.")
            return 1
        print("Started." if start() else "It did not start.")
    else:
        return run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
