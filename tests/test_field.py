"""Checks for the field's builds (field.py). Run: python tests/test_field.py

Uses made-up page data shaped like the site's, the game data cached on disk, and no network or Claude calls.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import advisor, config, field, live  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

config.player_profile = lambda: "I am new to the game."
config.CAPTURE_DIR = Path(tempfile.mkdtemp(prefix="aramcoach-test-"))

row = lambda names, pick, win: {"names": names, "pick": pick, "win": win}

# Tryndamere's page on 2026-11-28, cut down.
TRYNDAMERE = {
    "patch": "26.23", "date": "2026-11-26", "tier": "B", "win": 50.74,
    "builds": [row(["Heartsteel", "Blade of the Ruined King", "Navori Flickerblade"], 4.36, 47.82),
               row(["Heartsteel", "Blade of the Ruined King", "Phantom Dancer"], 3.0, 49.38),
               row(["Heartsteel", "Blade of the Ruined King", "Infinity Edge"], 2.89, 50.19),
               row(["Blade of the Ruined King", "Phantom Dancer", "Infinity Edge"], 2.79, 55.81),
               row(["Blade of the Ruined King", "Navori Flickerblade", "Infinity Edge"], 2.64, 53.43)],
    "boots": [row(["Berserker's Greaves"], 20.0, 51.0)],
    "items": [row(["Blade of the Ruined King"], 61.5, 51.3), row(["Infinity Edge"], 61.5, 53.1), row(["Sterak's Gage"], 12.0, 52.0)],
    "augments": [{"name": "Jeweled Gauntlet", "rarity": "Prismatic", "rating_here": "S", "rank_here": 2, "rating": "S", "rank": 11, "taken": 5.0}],
}
AUGMENTS = {"juiced": {"name": "Juiced", "rank": 174, "rarity": "Gold", "pick": 1.0, "rating": "B"},
            "twinfire": {"name": "Twin Fire", "rank": 69, "rarity": "Gold", "pick": 2.0, "rating": "A+"}}


def _page(*rows) -> str:
    return "".join(f"<p>{line}</p>" for line in ("Best Augments for Nocturne", "Data date: 2026-12-15", *rows, "Skill Priority"))


def test_augment_rows_old_and_new():
    """The site dropped the overall grade from champion pages between 2026-12-12 and 2026-12-15."""
    old = field.parse_champion(_page("Prismatic Augments", "Clown College", "A+ · #10", "Overall A+ · #29", "Appearance rate:", "9.30%"))
    assert old["augments"] == [{"name": "Clown College", "rarity": "Prismatic", "rating_here": "A+", "rank_here": 10,
                                "rating": "A+", "rank": 29, "taken": 9.3}]
    new = field.parse_champion(_page("Prismatic Augments", "Clown College", "S · #1", "Appearance rate:", "9.33%",
                                     "Final Form", "S · #2", "Appearance rate:", "6.76%",
                                     "Silver Augments", "Ultimate Recursion", "A · #6", "Appearance rate:", "8.47%"))
    assert [(a["name"], a["rarity"], a["rating_here"], a["rank_here"], a["rating"], a["rank"], a["taken"]) for a in new["augments"]] == [
        ("Clown College", "Prismatic", "S", 1, "", None, 9.33), ("Final Form", "Prismatic", "S", 2, "", None, 6.76),
        ("Ultimate Recursion", "Silver", "A", 6, "", None, 8.47)]
    original = field.champion, field.augment_list
    field.champion, field.augment_list = lambda cid: new, lambda: {"clowncollege": {"name": "Clown College", "rating": "S-", "rank": 47}}
    try:
        me = {"champ_id": "Nocturne", "champion": "Nocturne"}
        assert field.grade_line(me, "Clown College")[0] == \
            "Clown College: S on Nocturne (number 1 of the Prismatic cards rated for it), S- overall"
        assert field.grade_line(me, "Final Form")[0] == "Final Form: S on Nocturne (number 2 of the Prismatic cards rated for it)"
    finally:
        field.champion, field.augment_list = original


def test_cores_and_start(sd):
    catalog = sd.catalog("std")
    found = field.cores(TRYNDAMERE, catalog)
    assert all(len(c["names"]) == 3 for c in found)
    assert found[0]["names"][1] == "Blade of The Ruined King", "the catalog's spelling"
    start = field.starting_core(found)
    assert start["names"] == ["Blade of The Ruined King", "Phantom Dancer", "Infinity Edge"], start
    # Orders of the same three items merge, keeping the most taken order.
    merged = field.cores({"builds": [row(["Hubris", "Axiom Arc", "The Collector"], 15.2, 50.6),
                                     row(["Hubris", "The Collector", "Axiom Arc"], 14.3, 50.4)]}, catalog)
    assert len(merged) == 1 and merged[0]["pick"] == 29.5 and merged[0]["names"][1] == "Axiom Arc"
    # A core naming an item the catalog lacks is left out.
    assert field.cores({"builds": [row(["Hubris", "Not An Item", "The Collector"], 15.2, 50.6)]}, catalog) == []


def test_request_lines(sd):
    state = live.pregame_state(sd, sd.champ_id("Tryndamere"), [], [sd.champ_id("Jinx")], "ARAM: Mayhem")
    original = field.champion, field.augment_list
    field.champion = lambda cid: TRYNDAMERE if cid == "Tryndamere" else None
    field.augment_list = lambda: AUGMENTS
    try:
        config.FIELD = False
        assert field.plan_lines(sd, state, sd.catalog("std")) == [] and field.card_lines(state, ["Juiced"]) == []
        assert "WHAT THE FIELD BUILDS" not in advisor.render_request(sd, state, "", "REQUEST: plan")
        config.FIELD = True
        text = "\n".join(field.plan_lines(sd, state, sd.catalog("std")))
        assert "Baseline core: Blade of The Ruined King, Phantom Dancer, Infinity Edge (2.8% of games" in text, text
        assert "Other items players finish: Sterak's Gage" in text, "the core's own items are not listed again"
        assert '"departures"' in text and "Liking another item better in general is not a reason" in text and "Step 2, the augments" in text
        request = advisor.render_request(sd, state, "", "REQUEST: plan")
        assert "WHAT THE FIELD BUILDS" in request
        assert "WHAT THE FIELD BUILDS" not in advisor.render_request(sd, state, "", "REQUEST: augments")
        cards = "\n".join(field.card_lines(state, ["Jeweled Gauntlet", "Juiced", "Nothing Known"]))
        assert "Jeweled Gauntlet: S on Tryndamere" in cards and "Juiced: B overall" in cards and "Nothing Known: no grade" in cards
        assert advisor.WITH_FIELD[:30] in Path(advisor.system_prompt_file(sd, "std")).read_text(encoding="utf-8")
        # No saved page: no block, and the request still renders.
        other = live.pregame_state(sd, sd.champ_id("Jinx"), [], [], "ARAM: Mayhem")
        assert field.plan_lines(sd, other, sd.catalog("std")) == []
    finally:
        config.FIELD = False
        field.champion, field.augment_list = original
    assert advisor.WITH_FIELD[:30] not in Path(advisor.system_prompt_file(sd, "std")).read_text(encoding="utf-8")


def test_departures_reach_the_plan(sd):
    catalog = sd.catalog("std")
    ids = {it["name"]: it["id"] for it in catalog}
    raw = {"build_order": [{"item_id": ids[n], "name": n, "why": "x"} for n in
                           ("Blade of The Ruined King", "Berserker's Greaves", "Infinity Edge", "Sterak's Gage")],
           "departures": [{"field": "Phantom Dancer", "coach": "Sterak's Gage", "why": "five ranged attackers dive you"},
                          {"field": "", "coach": "x", "why": "no field item: ignored"}, "not a dict"]}
    plan = advisor._validate(raw, catalog)
    assert plan["departures"] == [{"field": "Phantom Dancer", "coach": "Sterak's Gage", "why": "five ranged attackers dive you", "step": ""}]
    assert advisor._validate({"build_order": raw["build_order"]}, catalog)["departures"] == []
    # A plan whose build is held to the old one carries the old plan's departures, which describe what is shown.
    old = dict(plan, departures=[{"field": "Infinity Edge", "coach": "", "why": "old reason"}])
    new = dict(plan, build_order=list(reversed(plan["build_order"])), changed="")
    shown = advisor.steady(sd, old, new, [], fresh=False)
    assert shown["kept"] == "build" and shown["departures"] == old["departures"]


if __name__ == "__main__":
    data = StaticData()
    test_augment_rows_old_and_new()
    test_cores_and_start(data)
    test_request_lines(data)
    test_departures_reach_the_plan(data)
    print("field checks ok")
