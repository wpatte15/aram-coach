"""Checks for the background item set writer (setwatch.py). Run: python tests/test_setwatch.py

A made-up League client and a temporary folder stand in for the real ones. No network, no game data.
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import itemset, pregame, setwatch  # noqa: E402


class Client:
    """What the League client would answer. Set the attributes, then call the watcher's tick."""

    def __init__(self):
        self.now, self.mine, self.map, self.teams = "None", 0, 12, None

    def phase(self):
        return self.now

    def champ_select(self):
        return (self.mine, [1, 2]) if self.mine and self.now == "ChampSelect" else None

    def match_teams(self):
        return self.teams

    def queue_info(self):
        return {"mapId": self.map} if self.map is not None else None


def item_set(name: str) -> dict:
    return {"title": f"Coach: {name}", "championKey": name, "blocks": [itemset._block("START", [1036])]}


def setup(coach=lambda: False):
    work = Path(tempfile.mkdtemp(prefix="aramcoach-setwatch-"))
    compiled, target = work / "compiled.json", work / "Recommended" / itemset.FILE_NAME
    compiled.write_text(json.dumps({"sets": {"56": item_set("Nocturne"), "37": item_set("Sona")}}), encoding="utf-8")
    client, notes = Client(), []
    watcher = setwatch.Watcher(client=client, path=lambda: target, compiled=compiled, coach=coach,
                               note=lambda event, **fields: notes.append((event, fields)),
                               coach_path=lambda: target.with_name(itemset.COACH_FILE))
    return client, watcher, target, compiled, notes


def title(target):
    return json.loads(target.read_text(encoding="utf-8"))["title"] if target.exists() else None


def test_champion_select_to_end_of_match():
    client, watcher, target, _compiled, notes = setup()
    target.parent.mkdir(parents=True)
    target.write_text("{}", encoding="utf-8")          # left behind by an earlier run
    watcher.tick()
    assert not target.exists(), "a set left from an earlier run is removed when no match is on"

    client.now, client.mine = "ChampSelect", 56
    assert watcher.tick() == 1.0 and title(target) == "Coach: Nocturne"
    written = target.stat().st_mtime_ns
    watcher.tick()
    assert target.stat().st_mtime_ns == written, "the same champion is not written twice"

    client.mine = 37                                   # a reroll
    watcher.tick()
    assert title(target) == "Coach: Sona"
    client.mine = 999                                  # a champion with no saved set
    watcher.tick()
    assert not target.exists(), "another champion's set must not stay in the shop"
    client.mine = 56
    watcher.tick()
    assert title(target) == "Coach: Nocturne"

    # A swap in the last second of champion select, seen only once the match is starting.
    client.now, client.teams = "GameStart", (37, [1, 2], [3, 4])
    watcher.tick()
    assert title(target) == "Coach: Sona" and watcher.final
    client.now = "InProgress"
    assert watcher.tick() == 5.0 and title(target) == "Coach: Sona"

    client.now = "EndOfGame"
    watcher.tick()
    assert not target.exists(), "the set is removed when the match is over"
    assert [event for event, _ in notes].count("setwatch_wrote") == 4


def test_other_maps_and_the_coach():
    client, watcher, target, _compiled, _notes = setup()
    client.now, client.mine, client.map = "ChampSelect", 56, 11
    watcher.tick()
    assert not target.exists(), "no set outside the ARAM map"

    # The coach has a file of its own. The saved set is written all the same, and the coach's file is left alone.
    running = [True]
    client, watcher, target, _compiled, _notes = setup(coach=lambda: running[0])
    own = target.with_name(itemset.COACH_FILE)
    target.parent.mkdir(parents=True)
    own.write_text(json.dumps(item_set("the coach's own")), encoding="utf-8")
    client.now, client.mine = "ChampSelect", 56
    watcher.tick()
    assert title(target) == "Coach: Nocturne" and own.exists()
    client.now = "Lobby"
    watcher.tick()
    assert not target.exists() and own.exists()
    running[0] = False
    client.now = "ChampSelect"
    watcher.tick()
    assert title(target) == "Coach: Nocturne" and not own.exists(), "a set left by a closed coach is removed"


def test_the_coach_started_in_champion_select():
    """2026-12-16, a real match: the coach started 18 seconds after the saved set was written, and removed it."""
    client, watcher, target, _compiled, _notes = setup(coach=lambda: True)
    league = Path(tempfile.mkdtemp(prefix="aramcoach-league-"))
    original, itemset.lcu = itemset.lcu, SimpleNamespace(install_dir=lambda: league)
    try:
        watcher.path = itemset._path
        watcher.coach_path = lambda: itemset._path(itemset.COACH_FILE)
        target = itemset._path()
        client.now, client.mine = "ChampSelect", 56
        watcher.tick()
        assert title(target) == "Coach: Nocturne"
        itemset.clear()                                # what the coach does when it starts, and at each reroll
        assert title(target) == "Coach: Nocturne", "the coach must not remove the saved set"
        target.unlink()                                # anything else that removes the file before the match loads
        watcher.tick()
        assert title(target) == "Coach: Nocturne", "a saved set that went missing is written again"
    finally:
        itemset.lcu = original


def test_a_failed_plan_is_not_asked_for_every_two_seconds():
    pre = pregame.Pregame(SimpleNamespace(champ_by_key={56: "Nocturne"}), None)
    asked = []
    pre._plan = lambda *args: asked.append(args)
    original, pregame.lcu = pregame.lcu, SimpleNamespace(queue_info=lambda: {"mapId": 12})
    log, pregame.log = pregame.log, lambda *args, **fields: None
    try:
        for _ in range(3):
            pre._consider(56, [], [], enemies_known=False)
        time.sleep(0.1)
        assert len(asked) == 1
        pre._planned, pre._failed = None, ((56, False), time.time())      # what a failed plan leaves
        pre._consider(56, [], [], enemies_known=False)
        time.sleep(0.1)
        assert len(asked) == 1, "a plan that just failed must wait"
        pre._consider(56, [], [1], enemies_known=True)
        time.sleep(0.1)
        assert len(asked) == 2, "the loading-screen plan is another request and gets its own attempt"
        pre._planned, pre._failed = None, ((56, False), time.time() - pregame.RETRY_SECONDS - 1)
        pre._consider(56, [], [], enemies_known=False)
        time.sleep(0.1)
        assert len(asked) == 3, "and after the wait it is asked for again"
    finally:
        pregame.lcu, pregame.log = original, log


def test_started_during_a_match_and_new_sets():
    client, watcher, target, compiled, _notes = setup()
    client.now, client.teams = "InProgress", None
    assert watcher.tick() == 1.0 and not watcher.final, "keeps asking until the client names the champion"
    client.teams = (56, [], [])
    watcher.tick()
    assert title(target) == "Coach: Nocturne"

    # The saved sets are rebuilt while a champion is held: the new version is written.
    client, watcher, target, compiled, _notes = setup()
    client.now, client.mine = "ChampSelect", 56
    watcher.tick()
    changed = item_set("Nocturne")
    changed["title"] = "Coach: Nocturne v2"
    compiled.write_text(json.dumps({"sets": {"56": changed}}), encoding="utf-8")
    watcher.tick()
    assert title(target) == "Coach: Nocturne v2"
    compiled.write_text("{ not json", encoding="utf-8")
    assert watcher.saved()["56"]["title"] == "Coach: Nocturne v2", "a half-written file keeps the last good sets"


def test_process_check_does_not_signal():
    assert not setwatch._alive(0x7FFFFFF0), "a process id that does not exist"
    import os
    assert setwatch._alive(os.getpid())


if __name__ == "__main__":
    test_champion_select_to_end_of_match()
    test_other_maps_and_the_coach()
    test_the_coach_started_in_champion_select()
    test_a_failed_plan_is_not_asked_for_every_two_seconds()
    test_started_during_a_match_and_new_sets()
    test_process_check_does_not_signal()
    print("setwatch checks ok")
