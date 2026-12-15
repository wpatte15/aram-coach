"""Checks for the saved item sets (sets.py). Run: python tests/test_sets.py

Uses the game data cached on disk. No network beyond what StaticData does, and no Claude calls.
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import config, sets  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

GOOD = {
    "champion": "Ornn", "title": "Ornn", "patch": "16.24", "written": "2026-12-13",
    "rows": [
        {"kind": "start", "label": "START (1400g)", "items": ["Giant's Belt", "Ruby Crystal"]},
        {"kind": "build", "label": "A: MIXED DAMAGE", "items": ["Heartsteel", "Mercury's Treads", "Unending Despair",
                                                                "Warmog's Armor", "Jak'Sho, The Protean", "Spirit Visage"]},
        {"kind": "options", "label": "VS HEALING: buy one early", "items": ["Thornmail"]},
    ],
}


def broken(change) -> list:
    data = copy.deepcopy(GOOD)
    change(data)
    return data


def test_checks(sd):
    config.presses_item_buttons = lambda: False
    assert sets.problems(sd, GOOD) == []
    found = lambda change: " | ".join(sets.problems(sd, broken(change)))
    assert "no item called 'Heartsteal'" in found(lambda d: d["rows"][1]["items"].__setitem__(0, "Heartsteal"))
    assert "characters" in found(lambda d: d["rows"][2].__setitem__("label", "x" * (sets.MAX_LABEL + 1)))
    assert "used twice" in found(lambda d: d["rows"][2].__setitem__("label", "A: MIXED DAMAGE"))
    assert "starting gold" in found(lambda d: d["rows"][0]["items"].append("Giant's Belt"))
    assert "component" in found(lambda d: d["rows"][2]["items"].append("Giant's Belt"))
    assert "first row" in found(lambda d: d["rows"].reverse())
    assert "more than one pair of boots" in found(lambda d: d["rows"][1]["items"].__setitem__(5, "Plated Steelcaps"))
    # Two items of one group cannot both be bought: one read from the item text, one from the known groups.
    assert "Immolate" in found(lambda d: d["rows"][1].__setitem__("items", ["Heartsteel", "Sunfire Aegis", "Hollow Radiance",
                                                                            "Warmog's Armor", "Spirit Visage"]))
    assert "Fatality" in found(lambda d: d["rows"][1].__setitem__("items", ["Black Cleaver", "Serylda's Grudge", "Heartsteel",
                                                                            "Warmog's Armor", "Spirit Visage"]))
    # The player never presses item buttons: an item that is only a button is refused, unless the row allows it.
    assert "button" in found(lambda d: d["rows"][2]["items"].append("Zhonya's Hourglass"))
    assert found(lambda d: d["rows"][2].update(items=["Zhonya's Hourglass"], allow=["Zhonya's Hourglass"])) == ""
    # Ornn heals and shields nobody, so an item that fires on healing an ally is refused.
    assert "healing or shielding an ally" in found(lambda d: d["rows"][2]["items"].append("Moonstone Renewer"))
    # Garen has no mana.
    assert "mana" in found(lambda d: (d.__setitem__("champion", "Garen"), d["rows"][2]["items"].append("Frozen Heart")))
    # Lux is neither a tank nor a fighter: no purely defensive item, unless the row allows it. An item with ability
    # power and a defensive stat is not purely defensive.
    lux = {"champion": "Lux", "rows": [
        {"kind": "start", "label": "START (1400g)", "items": ["Lost Chapter"]},
        {"kind": "build", "label": "A", "items": ["Luden's Echo", "Sorcerer's Shoes", "Shadowflame", "Rabadon's Deathcap",
                                                  "Void Staff"]},
        {"kind": "options", "label": "THEY DIVE YOU", "items": ["Banshee's Veil", "Rylai's Crystal Scepter"]}]}
    assert sets.problems(sd, lux) == [], sets.problems(sd, lux)
    lux["rows"][2]["items"].append("Warmog's Armor")
    assert "purely defensive" in " | ".join(sets.problems(sd, lux))
    lux["rows"][2]["allow"] = ["Warmog's Armor"]
    assert sets.problems(sd, lux) == []
    # A start row holds parts of the builds below it, a potion or a Guardian item.
    lux["rows"][0]["items"] = ["Long Sword", "Guardian's Orb"]
    assert [p for p in sets.problems(sd, lux) if "builds into nothing" in p] == [
        "row 1 (START (1400g)): Long Sword builds into nothing in this set"]
    # A potion is a button and nothing else.
    lux["rows"][0]["items"] = ["Lost Chapter", "Refillable Potion"]
    assert "works only when its button is pressed" in " | ".join(sets.problems(sd, lux))


def test_check_writes_nothing(sd):
    """`check` is run while sets are being written; only the full run may rewrite the file the watcher reads."""
    import contextlib
    import io
    before = sets.COMPILED.stat().st_mtime_ns if sets.COMPILED.exists() else None
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = sets.main(["check", "Nocturne", "NoSuchChampion"])
    assert code == 1 and "Nocturne: ok" in out.getvalue() and "no file NoSuchChampion.json" in out.getvalue()
    assert (sets.COMPILED.stat().st_mtime_ns if sets.COMPILED.exists() else None) == before


def test_compiled_form(sd):
    made = sets.compile_set(sd, GOOD)
    assert made["title"] == "Coach: Ornn" and made["championKey"] == "Ornn"
    assert [b["type"] for b in made["blocks"]] == ["START (1400g)", "A: MIXED DAMAGE", "VS HEALING: buy one early"]
    assert made["blocks"][1]["items"][0] == {"id": "3084", "count": 1}, "Heartsteel"
    assert made["blocks"][2]["items"] == [{"id": "3075", "count": 1}], "Thornmail"


def test_augment_rows(sd):
    """The rows that name augments: our adjustments, the fit to one line, and their place in the set."""
    known = sets.augment_tiers(sd)
    row = lambda *names: [{"name": n} for n in names]                # noqa: E731
    picks = {"Ornn": {"Silver": row("Escape Plan", "Heavy Hitter", "Slime Time"),
                      "Gold": row("Tank Engine", "Weapon of Destiny", "The Boom and the Bass", "Still Here", "Celestial Body"),
                      "Prismatic": row("Goliath")}}
    order, left = sets.augment_order(known, "Ornn", picks, {})
    assert order["Silver"] == ["Escape Plan", "Heavy Hitter", "Slime Time"] and left == {}
    # Left out for everyone; one champion's own `first` wins over that; `first` for everyone needs the name ranked.
    adjust = {"all": {"skip": {"Heavy Hitter": "few attacks"}, "first": {"Still Here": "", "Eureka": ""}}}
    order, left = sets.augment_order(known, "Ornn", picks, adjust)
    assert order["Silver"] == ["Escape Plan", "Slime Time"] and left == {"Heavy Hitter": "few attacks"}
    assert order["Gold"][0] == "Still Here" and order["Prismatic"] == ["Goliath"], "Eureka is not in Ornn's ranking"
    adjust["champions"] = {"Ornn": {"first": ["heavy hitter", "Eureka"], "skip": ["Goliath"]}}
    order, left = sets.augment_order(known, "Ornn", picks, adjust)
    assert order["Silver"][0] == "Heavy Hitter" and order["Prismatic"] == ["Eureka"] and left == {"Goliath": ""}
    assert sets.augment_order(known, "Garen", picks, adjust)[0] == {"Silver": [], "Gold": [], "Prismatic": []}

    labels = sets.augment_labels(sets.augment_order(known, "Ornn", picks, {})[0])
    assert labels == ["SILVER: Escape Plan, Heavy Hitter",               # a third name would pass 42 characters
                      "GOLD: Tank Engine, Weapon of Destiny",            # The Boom and the Bass is too long for this line
                      "GOLD: The Boom and the Bass, Still Here",
                      "PRISM: Goliath"], labels
    assert all(len(label) <= sets.MAX_LABEL for label in labels)
    assert sets.augment_labels({}) == []

    made = sets.compile_set(sd, GOOD, labels)
    assert [b["type"] for b in made["blocks"]][:5] == labels + ["START (1400g)"], "augment rows go first"
    assert all(b["items"] == [] for b in made["blocks"][:4]) and made["blocks"][4]["items"], "words alone, no items"

    assert sets.augment_problems(sd, picks, adjust) == []
    assert "not an augment" in " ".join(sets.augment_problems(sd, picks, {"all": {"skip": ["Heavy Hiter"]}}))
    assert "no champion" in " ".join(sets.augment_problems(sd, picks, {"champions": {"Orn": {}}}))
    assert "game data does not" in " ".join(sets.augment_problems(sd, {"Ornn": {"Gold": row("Goliath")}}, {}))
    assert "must hold an object" in " ".join(sets.augment_problems(sd, picks, {"all": ["Heavy Hitter"]}))


def test_every_saved_set(sd):
    """Each file in sets/ must pass with the player's own settings, whatever they are."""
    for path in sets.files():
        data = sets.read(path)
        assert sets.problems(sd, data) == [], f"{path.name}: {sets.problems(sd, data)}"
        assert data["champion"] == path.stem, path.name
    picks, adjust = sets.augment_files()
    assert sets.augment_problems(sd, picks, adjust) == [], sets.augment_problems(sd, picks, adjust)
    known = sets.augment_tiers(sd)
    for path in sets.files():
        for label in sets.augment_labels(sets.augment_order(known, path.stem, picks, adjust)[0]):
            assert len(label) <= sets.MAX_LABEL, f"{path.stem}: {label}"


if __name__ == "__main__":
    game = StaticData()
    test_checks(game)
    test_compiled_form(game)
    test_augment_rows(game)
    test_check_writes_nothing(game)
    test_every_saved_set(game)
    print("sets checks ok")
