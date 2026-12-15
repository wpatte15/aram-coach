"""Checks that a coach running old code says so, and that starting the coach again replaces an idle one.

Run: python tests/test_restart.py. Uses the game data cached on disk; starts no server and makes no Claude calls.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import __main__ as entry  # noqa: E402
from aramcoach import config, server  # noqa: E402
from aramcoach.coach import Coach  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="aramcoach-restart-"))
config.CAPTURE_DIR, config.LOG_FILE, config.RUN_FILE = work / "captures", work / "logs" / "coach.log", work / "running.json"


def test_a_coach_notices_newer_files():
    """Files changed after the process started mean it runs old code. A file older than the start does not."""
    real_dir, real_root, real_started = config.PKG_DIR, config.ROOT, config.STARTED
    package = work / "package"
    package.mkdir()
    source = package / "advisor.py"
    source.write_text("x = 1\n", encoding="utf-8")
    try:
        config.PKG_DIR = config.ROOT = package
        config.STARTED, config._changed[:] = time.time() + 60, [0.0, None]
        assert config.code_changed() is None, "written before the coach started"
        config.STARTED, config._changed[:] = time.time() - 600, [0.0, None]
        os.utime(source, (time.time() - 900, time.time() - 900))
        assert config.code_changed() is None
        os.utime(source, (time.time() - 30, time.time() - 30))
        assert config.code_changed() is None, "the answer is kept for ten seconds"
        config._changed[:] = [0.0, None]
        changed = config.code_changed()
        assert changed and abs(changed - (time.time() - 30)) < 5
        # Settings are read once as well: a changed .env needs a restart too.
        os.utime(source, (time.time() - 900, time.time() - 900))
        (package / ".env").write_text("ARAMCOACH_TOOLS=plan\n", encoding="utf-8")
        config._changed[:] = [0.0, None]
        assert config.code_changed()
    finally:
        config.PKG_DIR, config.ROOT, config.STARTED = real_dir, real_root, real_started
        config._changed[:] = [0.0, None]


def test_the_panel_says_so(sd):
    coach = Coach(sd, SimpleNamespace(capture=False))
    real = config.code_changed
    try:
        config.code_changed = lambda: None
        view = coach.view()
        assert "stale" not in view and not view["error"] and view["busy"] == "" and view["started"].startswith("20")
        config.code_changed = lambda: time.time() - 120
        view = coach.view()
        assert view["stale"] and "still running the older version" in view["error"] and "start.bat" in view["error"]
        coach.error = "Rate limited by the API. The coach retries shortly."
        assert coach.view()["error"] == coach.error, "a real error is shown first"
    finally:
        config.code_changed = real
    # Busy while a match is on and while the review of the last one is being written.
    assert coach.busy() == ""
    coach.status = "live"
    assert coach.busy() == "a match is running"
    coach.status, coach._review_until = "waiting", time.time() + 60
    assert "review" in coach.busy() and coach.view()["busy"] == coach.busy()
    coach.set_debrief({"verdict": "v"}, 0.1)
    assert coach.busy() == ""


def test_only_this_machine_can_stop_it(sd):
    coach = Coach(sd, SimpleNamespace(capture=False))
    stopped = []
    ask = lambda token: server.stop_request(coach, token, "secret", lambda: stopped.append(1))
    assert ask("") == {"ok": False, "why": "the token does not match"} and ask("guess")["ok"] is False and not stopped
    assert server.stop_request(coach, "", "", lambda: stopped.append(1))["ok"] is False, "no token set means nobody can"
    coach.status = "live"
    assert ask("secret") == {"ok": False, "why": "a match is running"} and not stopped
    coach.status = "waiting"
    assert ask("secret") == {"ok": True, "why": ""} and stopped == [1]


class _Reply:
    def __init__(self, body):
        self.body = body

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def test_starting_again_replaces_an_idle_coach():
    """What a second start does about the coach already holding the port."""
    real_get, real_post = entry.requests.get, entry.requests.post
    posted = []

    def blocked(taken, state, shutdown=None, run_file=None):
        """Run make_way against a pretend older coach. Returns its sentence, or the reason it gave for not starting."""
        if run_file is None:
            config.RUN_FILE.unlink(missing_ok=True)
        else:
            config.RUN_FILE.write_text(json.dumps(run_file), encoding="utf-8")
        entry.requests.get = lambda url, timeout: _Reply(state)

        def post(url, json, timeout):
            posted.append(json)
            return _Reply(shutdown if shutdown is not None else ValueError("404"))

        entry.requests.post = post
        answers = iter(taken)
        try:
            return entry.make_way(8777, taken=lambda port: next(answers), wait=0.6)
        except SystemExit as stop:
            return f"EXIT {stop}"

    try:
        assert blocked([False], {}) is None and not posted, "a free port: nothing to do"
        # Another program on the port.
        assert "in use by another program" in blocked([True], ValueError("not json"))
        # A coach in a match, or writing its review, is left alone, whatever version it is.
        left = blocked([True], {"status": "live"}, run_file={"port": 8777, "token": "t", "started": "2026-11-13 22:57"})
        assert left.startswith("EXIT") and "a match is running" in left and "was left alone" in left and not posted
        assert "2026-11-13 22:57" in left
        assert "review of the last match" in blocked([True], {"status": "waiting", "busy": "the review of the last match is being written"},
                                                     run_file={"port": 8777, "token": "t"})
        # An idle coach that left its token is asked to stop, and this one starts once the port is free.
        took_over = blocked([True, True, False, False], {"status": "waiting", "busy": "", "started": "2026-11-14 22:51"},
                            shutdown={"ok": True}, run_file={"port": 8777, "token": "t"})
        assert took_over.startswith("Stopped the coach that was already running, started 2026-11-14 22:51,") and posted == [{"token": "t"}]
        # A coach from before this existed has no token on disk: the player is told to close its window.
        posted.clear()
        old = blocked([True, True], {"status": "waiting"})
        assert old.startswith("EXIT") and "could not be stopped from here" in old and "Close its window" in old and not posted
        # One that says no, or does not go away, is reported the same way and never waited on without end.
        assert "could not be stopped" in blocked([True, True], {"status": "waiting"}, shutdown={"ok": False, "why": "the token does not match"},
                                                 run_file={"port": 8777, "token": "stale"})
        assert "could not be stopped" in blocked([True] * 10, {"status": "waiting"}, shutdown={"ok": True},
                                                 run_file={"port": 8777, "token": "t"})
        # A token left by a coach on another port is not used on this one.
        posted.clear()
        assert "could not be stopped" in blocked([True, True], {"status": "waiting"}, run_file={"port": 9000, "token": "t"}) and not posted
    finally:
        entry.requests.get, entry.requests.post = real_get, real_post
        config.RUN_FILE.unlink(missing_ok=True)
    logged = [json.loads(line)["event"] for line in config.LOG_FILE.read_text(encoding="utf-8").splitlines()]
    assert logged.count("startup_replaced") == 1 and logged.count("startup_blocked") >= 6


if __name__ == "__main__":
    data = StaticData()
    test_a_coach_notices_newer_files()
    test_the_panel_says_so(data)
    test_only_this_machine_can_stop_it(data)
    test_starting_again_replaces_an_idle_coach()
    print("restart checks ok")
