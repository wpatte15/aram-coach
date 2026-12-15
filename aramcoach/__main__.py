"""Entry point: `py -3.12 -m aramcoach`."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import threading
import time

import requests
import uvicorn

from . import config, llm, screen
from .coach import Coach
from .demo import DemoSource
from .live import LiveSource, ReplaySource
from .log import log
from .pregame import Pregame
from .server import create_app
from .static_data import StaticData


def port_taken(port: int) -> bool:
    """Whether something on this machine already answers on the port."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def make_way(port: int, taken=port_taken, wait: float = 20.0):
    """Deal with a coach that is already running on the port, before this one starts.

    Running start.bat again is how the player restarts the coach. Until this existed, the second
    coach logged its start, failed to open the panel's port and quit in a window that closed at
    once, and the first one went on serving the panel with the code it had been started with.
    The player played seven matches that way, a day after fixes they believed were running.

    Returns a sentence to print when an older coach was stopped, or None when the port was free.
    Raises SystemExit with what to do when this coach cannot start:
    - the coach already running is in a match or writing a review: it is left alone;
    - it is a version from before coaches could be stopped this way: its window must be closed;
    - the port belongs to another program.
    """
    if not taken(port):
        return None
    try:
        other = json.loads(config.RUN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        other = {}
    other = other if isinstance(other, dict) and other.get("port") == port else {}
    url = f"http://127.0.0.1:{port}/api/"
    try:
        state = requests.get(url + "state", timeout=3).json()
    except (requests.RequestException, ValueError):
        state = None
    if not isinstance(state, dict) or "status" not in state:
        log("startup_blocked", why="the port is in use by another program", port=port)
        raise SystemExit(f"Port {port} is in use by another program, so the coach cannot start. "
                         f"Set ARAMCOACH_PORT in .env to a free port.")
    since = state.get("started") or other.get("started")
    since = f", started {since}," if since else ""
    busy = state.get("busy") or ("a match is running" if state["status"] in ("live", "loading") else "")
    if busy:
        log("startup_blocked", why=busy)
        raise SystemExit(f"A coach is already running{since} and {busy}, so it was left alone and this one did not "
                         f"start. Run start.bat again when it is done.")
    stopped = False
    if other.get("token"):
        try:
            stopped = bool(requests.post(url + "shutdown", json={"token": other["token"]}, timeout=3).json().get("ok"))
        except (requests.RequestException, ValueError):
            stopped = False
    deadline = time.time() + wait
    while stopped and taken(port) and time.time() < deadline:
        time.sleep(0.5)
    if stopped and not taken(port):
        log("startup_replaced", older=since.strip(" ,"))
        return f"Stopped the coach that was already running{since} so that this one runs the current files."
    log("startup_blocked", why="an older coach holds the port and could not be stopped")
    raise SystemExit(f"A coach is already running{since} and it could not be stopped from here. It is still serving the "
                     f"panel with the files it was started with. Close its window, then run start.bat again.")


def main():
    parser = argparse.ArgumentParser(prog="aramcoach", description="Live ARAM coach panel.")
    parser.add_argument("--demo", action="store_true", help="use a built-in sample game instead of the live client")
    parser.add_argument("--replay", metavar="PATH", help="replay a captured payload file, or a folder of them")
    parser.add_argument("--host", default=config.HOST, help=f"address to serve on (default {config.HOST})")
    parser.add_argument("--port", type=int, default=config.PORT, help=f"port to serve on (default {config.PORT})")
    args = parser.parse_args()

    replaced = make_way(args.port)
    if replaced:
        print(replaced)
    print("Loading game data...")
    sd = StaticData()
    if sd.augment_error:
        print(f"Augment data is unavailable ({sd.augment_error}). Continuing without it.")
    live_mode = not (args.demo or args.replay)
    source = DemoSource(sd) if args.demo else ReplaySource(args.replay) if args.replay else LiveSource()
    threading.Thread(target=llm.warm_up, name="warm-up", daemon=True).start()
    coach = Coach(sd, source)
    coach.start(watch_screen=live_mode)      # in a live game, watch the screen for augment offers
    if live_mode:
        Pregame(sd, coach).start()           # champion select and loading screen plans, item set
    hotkey = live_mode and screen.watch_keys(config.HOTKEY, coach.read_screen, coach.capture_scoreboard)

    backend = (f"Anthropic API, {config.SPEED} speed" if config.BACKEND == "api" else "Claude Code login")
    log("startup", mode="demo" if args.demo else "replay" if args.replay else "live", model=config.MODEL,
        effort=config.EFFORT, backend=backend, hotkey=config.HOTKEY if hotkey else None, game_data=sd.version,
        pid=os.getpid(), tools=config.TOOLS)
    print(f"ARAM Coach is running at http://{args.host}:{args.port}")
    print(f"Game data {sd.version}. Model {config.MODEL}, effort {config.EFFORT}, via {backend}.")
    if hotkey:
        print(f"Press {config.HOTKEY} in game to have the coach read your screen, for example at an augment choice.")

    serve(coach, args.host, args.port)


def serve(coach, host: str, port: int):
    """Serve the panel until the process is closed or a newer coach asks this one to stop.

    Writes config.RUN_FILE first: which process this is, and the token that lets a coach
    started later stop it (see make_way and server.stop_request). The file is removed on the
    way out.
    """
    token = secrets.token_hex(16)
    server = uvicorn.Server(uvicorn.Config(
        create_app(coach, token, stop=lambda: setattr(server, "should_exit", True)),
        host=host, port=port, log_level="warning"))
    try:
        config.RUN_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.RUN_FILE.write_text(json.dumps({
            "pid": os.getpid(), "port": port, "token": token,
            "started": time.strftime("%Y-%m-%d %H:%M", time.localtime(config.STARTED))}), encoding="utf-8")
    except OSError:
        pass                                 # without the file a newer coach asks the player to close this one
    try:
        server.run()
    finally:
        try:
            if json.loads(config.RUN_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                config.RUN_FILE.unlink()
        except (OSError, ValueError):
            pass
        log("shutdown", pid=os.getpid())


if __name__ == "__main__":
    main()
