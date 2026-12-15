"""Item sets written ahead of time, one per champion, and the checks they must pass.

Why this exists. Until 2026-12-13 the coach asked Claude for a build in every champion select and again through
the match. The player decided the live reasoning was not worth what it cost and that the part they used was the
item set in the shop: "create a bunch of different labels that account for different scenarios, like if were a
tank then having one line thats a set for ap heavy opponents and one for ad heavy opponents". So the sets are now
written once, with time to reason about each champion, and kept on disk. `setwatch.py` puts the right one into
the shop when a champion is picked. No request to Claude is made during a match.

A saved set is a file `sets/<champion id>.json`, written by hand and by name so that it can be read and argued with:

    {"champion": "Ornn", "title": "Ornn", "patch": "16.24", "written": "2026-12-13",
     "rows": [{"kind": "start",   "label": "START (1400g)", "items": ["Giant's Belt", "Ruby Crystal"]},
              {"kind": "build",   "label": "A: MIXED DAMAGE. Buy left to right", "items": [...], "why": "..."},
              {"kind": "options", "label": "VS HEALING: buy one early", "items": [...], "why": "..."}],
     "basis": ["what the public build data shows, and where this set leaves it and why"]}

Each row is one labelled line in the shop. A `start` row is what the starting gold buys and may hold components.
A `build` row is a whole build in the order to finish it. An `options` row is a short list to take from when its
label applies. `why` and `basis` are for the reader of the file and are not shown in the game.

`python -m aramcoach.sets` checks every file and writes `sets/compiled.json`, the same sets with item numbers in
the form the game reads. `setwatch.py` reads only that file, so it needs no game data and no network.
`python -m aramcoach.sets show Ornn` prints one set with prices.
`python -m aramcoach.sets check Ornn Garen` checks the named sets and writes nothing, for use while sets are
being written: the full run rewrites the file that the background program reads.
`python -m aramcoach.sets plain` writes the sets with no augment rows.

Augment rows. Since 2026-12-15 each set in the shop begins with rows that name the augments to take on this champion,
best first: one row for Silver, two for Gold, one for Prismatic. They hold words and no items. The order comes from
two files. `sets/augments.json` is every champion's augments ranked from the public grades, written by
`tools/augment_picks.py`. `sets/augment_adjust.json` is written by hand and holds our own judgment where it differs:

    {"all": {"skip": {"Heavy Hitter": "why"}, "first": {}},
     "champions": {"Sett": {"skip": ["Slime Time"], "first": ["Tank Engine"]}}}

`skip` leaves an augment out of the rows and `first` puts it at the front of its tier. An entry under `all` applies
to every champion whose ranking holds the augment. An entry under a champion applies to that champion and wins over
`all`. Run `python -m aramcoach.sets` after changing either file.
"""
from __future__ import annotations

import json
import sys
import time

from . import config, itemcheck, itemset

FOLDER = config.ROOT / "sets"
COMPILED = FOLDER / "compiled.json"
KINDS = ("start", "build", "options")
MAX_LABEL = 42          # characters. The shop cuts a longer row title off; the longest used in real matches was 39.
MAX_ITEMS = 7           # one line of the shop's item set view
MAX_ROWS = 11
AUGMENTS = FOLDER / "augments.json"           # every champion's augments in order, written by tools/augment_picks.py
ADJUST = FOLDER / "augment_adjust.json"       # our own judgment of augments, written by hand
# The rows that name augments: (tier in the game data, word on the row, rows it gets). Gold gets two because about
# half of all offer rounds are Gold (225 of the player's matches, counted 2026-12-15).
AUGMENT_ROWS = (("Silver", "SILVER", 1), ("Gold", "GOLD", 2), ("Prismatic", "PRISM", 1))
# An item to put into each augment row, or None for rows of words alone. Whether the shop shows a row that holds no
# item had not been seen in a match when this was written (2026-12-15). If the rows do not show, name an item here.
AUGMENT_ROW_ITEM = None
AUGMENT_FAULT = "augment rows"                # the key in `build`'s faults when the two files above cannot be used
# Items a player can hold only one of, which the item text does not show (the groups it does show come from
# StaticData.exclusive_groups). These are the standard game's item groups as of 2025; they were not confirmed for
# this mode from local data. The shop refuses the second item of a group, so a build row must not hold two.
KNOWN_GROUPS = {
    "Fatality": ["Black Cleaver", "Lord Dominik's Regards", "Mortal Reminder", "Serylda's Grudge", "Terminus"],
    "Blight": ["Abyssal Mask", "Bloodletter's Curse", "Cryptbloom", "Terminus", "Void Staff"],
    "Guardian": ["Guardian's Blade", "Guardian's Hammer", "Guardian's Horn", "Guardian's Orb"],
}


# Stats that make an item more than armor, magic resist and health. An item with none of them is purely defensive.
_OFFENSE = {"Ability Power", "Attack Damage", "Attack Speed%", "Critical Strike Chance%", "Critical Strike Damage%",
            "Lethality", "Armor Penetration%", "Magic Penetration", "Magic Penetration%", "Omnivamp%", "Life Steal%",
            "Heal and Shield Power%"}
_DEFENSE = {"Health", "Armor", "Magic Resist"}
# Start-row items that need not build into anything.
_LOOSE_STARTS = set(KNOWN_GROUPS["Guardian"])
# Potions do nothing until their button is pressed.
_POTIONS = {"Refillable Potion", "Health Potion"}


def plain_defense(item: dict) -> bool:
    """Whether an item gives armor, magic resist or health and nothing that adds damage, healing or shielding."""
    stats = set(item["stats"])
    return bool(stats & _DEFENSE) and not stats & _OFFENSE and "Boots" not in item["tags"]


def fragile(sd, cid: str) -> bool:
    """Whether the game classes the champion as neither a tank nor a fighter. The player's rule (2026-11-13, after a
    match with friends: "just build more ap") is that such champions buy no purely defensive items."""
    return not set(sd.champions[cid].get("tags") or []) & {"Tank", "Fighter"}


def _parts(sd, item_id: int, seen: set) -> set:
    """Every item that builds into this one, at any depth, and the item itself."""
    if item_id in seen:
        return seen
    seen.add(item_id)
    for part in (sd.items.get(int(item_id)) or {}).get("from") or []:
        _parts(sd, int(part), seen)
    return seen


def files() -> list:
    return sorted(p for p in FOLDER.glob("*.json") if p.name not in (COMPILED.name, AUGMENTS.name, ADJUST.name))


def read(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _find(sd, name: str):
    """An item the ARAM shop sells, by name: finished items first, then components."""
    return sd.find_item(name)


def problems(sd, data: dict) -> list:
    """Everything wrong with one saved set, as sentences. Empty when it can be written into the shop."""
    out = []
    cid = data.get("champion")
    if cid not in sd.champions:
        return [f"no champion with the id {cid!r}"]
    rows = data.get("rows") or []
    if not 3 <= len(rows) <= MAX_ROWS:
        out.append(f"{len(rows)} rows; a set has 3 to {MAX_ROWS}")
    if not rows or rows[0].get("kind") != "start":
        out.append("the first row must be the start row")
    if sum(1 for r in rows if r.get("kind") == "build") < 1:
        out.append("no build row")
    catalog = sd.catalog("std")
    finished = {it["id"] for it in catalog}
    refused = itemcheck.rejected(sd, cid, catalog)
    groups = {**sd.exclusive_groups("std"), **KNOWN_GROUPS}
    mana = sd.champions[cid].get("resource") == "Mana"
    soft = fragile(sd, cid)
    used = set()            # every item of every build and options row, with all their parts
    for row in rows:
        if row.get("kind") != "start":
            for name in row.get("items") or []:
                item = _find(sd, name)
                if item:
                    _parts(sd, item["id"], used)
    labels = set()
    for number, row in enumerate(rows, 1):
        label, kind, names = str(row.get("label") or ""), row.get("kind"), row.get("items") or []
        where = f"row {number} ({label or 'no label'})"
        if kind not in KINDS:
            out.append(f"{where}: kind must be one of {', '.join(KINDS)}")
        if not label or len(label) > MAX_LABEL:
            out.append(f"{where}: the label has {len(label)} characters; 1 to {MAX_LABEL} fit in the shop")
        if label in labels:
            out.append(f"{where}: the label is used twice")
        labels.add(label)
        if not 1 <= len(names) <= MAX_ITEMS:
            out.append(f"{where}: {len(names)} items; a row holds 1 to {MAX_ITEMS}")
        if len(set(names)) != len(names) and kind != "start":
            out.append(f"{where}: an item is listed twice")
        items = []
        for name in names:
            item = _find(sd, name)
            if item is None:
                out.append(f"{where}: the ARAM shop has no item called {name!r}")
            else:
                items.append(item)
        allowed = set(row.get("allow") or [])
        for item in items:
            if kind != "start" and item["id"] not in finished:
                out.append(f"{where}: {item['name']} is a component, not a finished item")
            if item["id"] in refused and item["name"] not in allowed:
                out.append(f"{where}: {item['name']}: {refused[item['id']]}")
            if not mana and item["stats"].get("Mana") and item["name"] not in allowed:
                out.append(f"{where}: {item['name']} gives mana, which {sd.champions[cid]['name']} does not use")
            if soft and kind != "start" and plain_defense(item) and item["name"] not in allowed:
                out.append(f"{where}: {item['name']} is purely defensive, which the player does not buy on a champion "
                           "that is neither a tank nor a fighter")
            if item["name"] in _POTIONS:
                if not config.presses_item_buttons() and item["name"] not in allowed:
                    out.append(f"{where}: {item['name']} works only when its button is pressed, and the player never "
                               "presses item buttons")
            elif kind == "start" and item["id"] not in used and item["name"] not in _LOOSE_STARTS | allowed:
                out.append(f"{where}: {item['name']} builds into nothing in this set")
        held = {item["name"] for item in items}
        if kind == "start":
            cost = sum(item["total"] for item in items)
            if cost > itemset.START_GOLD:
                out.append(f"{where}: costs {cost} gold; the starting gold is {itemset.START_GOLD}")
            if len(held & set(KNOWN_GROUPS["Guardian"])) > 1:
                out.append(f"{where}: a player can hold only one Guardian item")
        if kind == "build":
            if not 5 <= len(names) <= MAX_ITEMS:
                out.append(f"{where}: a build row holds 5 to {MAX_ITEMS} items")
            if sum(1 for item in items if "Boots" in item["tags"]) > 1:
                out.append(f"{where}: more than one pair of boots")
            for passive, members in groups.items():
                both = sorted(held & set(members))
                if len(both) > 1:
                    out.append(f"{where}: {' and '.join(both)} share the {passive} group; a player can hold only one")
    return out


def augment_files() -> tuple:
    """(the ranking by champion, our adjustments). Either is empty when its file is missing."""
    picks = (read(AUGMENTS).get("picks") or {}) if AUGMENTS.exists() else {}
    adjust = read(ADJUST) if ADJUST.exists() else {}
    return picks, adjust


def augment_tiers(sd) -> dict:
    """{augment name in lower case: (name as the game writes it, tier)}.

    Every augment the game data names, described or not: a new copy of this repository has no description for the
    few augments whose text the coach fetches while it runs, and their names and tiers are known all the same.
    """
    return {a["name"].strip().lower(): (a["name"].strip(), a["tier"]) for a in sd.augments_all()
            if (a.get("name") or "").strip()}


def augment_problems(sd, picks: dict, adjust: dict) -> list:
    """Everything wrong with the two augment files, as sentences."""
    known, out = augment_tiers(sd), []
    for cid, tiers in picks.items():
        if cid not in sd.champions:
            out.append(f"{AUGMENTS.name}: no champion with the id {cid!r}")
        for tier, rows in tiers.items():
            for row in rows:
                if known.get(str(row.get("name")).lower(), (None, None))[1] != tier:
                    out.append(f"{AUGMENTS.name}: {cid} lists {row.get('name')!r} as {tier}, which the game data does not")
    if not isinstance(adjust, dict) or any(not isinstance(adjust.get(k) or {}, dict) for k in ("all", "champions")):
        return out + [f"{ADJUST.name}: must hold an object with `all` and `champions`"]
    places = [("all", adjust.get("all") or {})]
    for cid, entry in (adjust.get("champions") or {}).items():
        if cid not in sd.champions:
            out.append(f"{ADJUST.name}: no champion with the id {cid!r}")
        places.append((cid, entry if isinstance(entry, dict) else {}))
    for where, entry in places:
        for kind in ("skip", "first"):
            for name in entry.get(kind) or []:
                if str(name).lower() not in known:
                    out.append(f"{ADJUST.name}: {where} {kind} names {name!r}, which is not an augment in the game data")
    return out


def augment_order(known: dict, cid: str, picks: dict, adjust: dict) -> tuple:
    """({tier: [augment names, best first]}, {name left out: why}) for one champion, after our adjustments.

    `known` is `augment_tiers(sd)`. A champion's own `first` wins over a `skip` for every champion.
    """
    everyone = adjust.get("all") or {}
    mine = (adjust.get("champions") or {}).get(cid) or {}
    low = lambda names: [str(n).lower() for n in names or []]        # noqa: E731
    reasons = {}
    for entry in (everyone, mine):
        skip = entry.get("skip") or []
        reasons.update({str(n).lower(): (skip[n] if isinstance(skip, dict) else "") for n in skip})
    for name in low(mine.get("first")):
        reasons.pop(name, None)
    order, left = {}, {}
    for tier, _, _ in AUGMENT_ROWS:
        ranked = [str(row["name"]).lower() for row in (picks.get(cid) or {}).get(tier) or []]
        front = [n for n in low(mine.get("first")) if known.get(n, ("", ""))[1] == tier]
        front += [n for n in low(everyone.get("first")) if n in ranked]
        names = []
        for name in front + ranked:
            if name in reasons:
                left[known[name][0]] = reasons[name]
            elif name not in names:
                names.append(name)
        order[tier] = [known[n][0] for n in names]
    return order, left


def augment_labels(order: dict) -> list:
    """The row titles that name augments. Each holds as many names as the shop shows on one line.

    Names are taken in order. When the next one is too long for what is left of the line, a later one that fits
    takes the place, so a line is not left with one name. Only the first four names for each row a tier gets are
    looked at, so a line never reaches far down the ranking to fill itself.
    """
    out = []
    for tier, word, rows in AUGMENT_ROWS:
        names = list(order.get(tier) or [])[:4 * rows]
        for _ in range(rows):
            label = ""
            for name in list(names):
                longer = f"{label}, {name}" if label else f"{word}: {name}"
                if len(longer) <= MAX_LABEL:
                    label = longer
                    names.remove(name)
            if label:
                out.append(label)
    return out


def compile_set(sd, data: dict, augment_rows=()) -> dict:
    """One saved set in the form the game reads (see itemset.py). Call only when `problems` is empty.

    `augment_rows` are row titles from `augment_labels`. They go first: the first offer comes as the match starts.
    """
    marker = [_find(sd, AUGMENT_ROW_ITEM)["id"]] if AUGMENT_ROW_ITEM else []
    blocks = [itemset._block(label, marker) for label in augment_rows]
    blocks += [itemset._block(row["label"], [_find(sd, name)["id"] for name in row["items"]]) for row in data["rows"]]
    return {
        "title": f"Coach: {data.get('title') or sd.champions[data['champion']]['name']}",
        "championKey": data["champion"],     # informational: the game shows Global sets for every champion
        "map": "any", "mode": "any", "type": "custom", "priority": True, "sortrank": 1000000001,
        "blocks": blocks,
    }


def file_problems(sd, path) -> tuple:
    """(the set or None, everything wrong with one file)."""
    try:
        data = read(path)
    except ValueError as exc:
        return None, [f"not valid JSON: {exc}"]
    if not isinstance(data, dict):
        return None, ["not a set: the file must hold one object"]
    found = problems(sd, data)
    if data.get("champion") != path.stem:
        found.append(f"the file is named {path.name} but holds the set for {data.get('champion')!r}")
    return data, found


def build(sd, augments: bool = True) -> tuple:
    """Check every saved set and write the ones that pass to COMPILED. Returns ({champion id: problems}, count written).

    `augments=False` writes the item rows alone.
    """
    faults, sets = {}, {}
    keys = {cid: key for key, cid in sd.champ_by_key.items()}
    try:
        picks, adjust = augment_files() if augments else ({}, {})
        wrong = augment_problems(sd, picks, adjust)
    except ValueError as exc:
        wrong = [f"not valid JSON: {exc}"]
    if wrong:                                # the item rows are still written; a bad augment file must not cost them
        faults[AUGMENT_FAULT], picks, adjust = wrong, {}, {}
    known = augment_tiers(sd)
    for path in files():
        data, found = file_problems(sd, path)
        if found:
            faults[path.stem] = found
        else:
            rows = augment_labels(augment_order(known, data["champion"], picks, adjust)[0])
            sets[str(keys[data["champion"]])] = compile_set(sd, data, rows)
    text = json.dumps({"built": time.strftime("%Y-%m-%d %H:%M:%S"), "game_data": sd.version, "sets": sets}, indent=1)
    part = COMPILED.with_suffix(".tmp")      # the background program reads COMPILED at any moment: never half a file
    part.write_text(text, encoding="utf-8", newline="\n")
    part.replace(COMPILED)
    return faults, len(sets)


def show(sd, data: dict) -> str:
    lines = [f"{sd.champions[data['champion']]['name']}: written {data.get('written')} on patch {data.get('patch')}"]
    for row in data["rows"]:
        items = [_find(sd, name) for name in row["items"]]
        cost = sum(item["total"] for item in items if item)
        lines.append(f"  {row['label']}  [{cost} gold]")
        lines.append("      " + " > ".join(row["items"]) if row["kind"] != "options" else "      " + ", ".join(row["items"]))
        if row.get("why"):
            lines.append(f"      why: {row['why']}")
    lines += [f"  basis: {text}" for text in data.get("basis") or []]
    return "\n".join(lines)


def show_augments(sd, cid: str) -> str:
    """One champion's augment rows as the shop gets them, then the whole ranking with what each source says."""
    picks, adjust = augment_files()
    order, left = augment_order(augment_tiers(sd), cid, picks, adjust)
    if not any(order.values()):
        return "  no augment ranking for this champion"
    lines = ["  augment rows in the shop:"] + [f"      {label}" for label in augment_labels(order)]
    lines.append("  whole ranking (Blitz tier 1 best to 5, arammayhem.com grade, share of this champion's matches that hold it):")
    marks = {row["name"]: row for rows in (picks.get(cid) or {}).values() for row in rows}
    for tier, _, _ in AUGMENT_ROWS:
        parts = []
        for name in order[tier]:
            row = marks.get(name) or {}
            held = f"{row['held']:.0f}%" if row.get("held") is not None else "-"
            parts.append(f"{name} ({row.get('blitz') or '-'}, {row.get('site') or '-'}, {held})" if row else f"{name} (ours)")
        lines.append(f"      {tier}: " + "; ".join(parts))
    lines += [f"      left out by us: {name}. {why}".rstrip() for name, why in left.items()]
    return "\n".join(lines)


def main(args: list) -> int:
    from .static_data import StaticData
    sd = StaticData()
    if args[:1] == ["show"]:
        for name in args[1:]:
            cid = sd.champ_id(name)
            path = FOLDER / f"{cid}.json"
            print(show(sd, read(path)) if cid and path.exists() else f"No saved set for {name}.")
            if cid:
                print(show_augments(sd, cid))
            print()
        return 0
    if args[:1] == ["check"]:
        bad = 0
        for name in args[1:]:
            cid = sd.champ_id(name) or name
            path = FOLDER / f"{cid}.json"
            found = file_problems(sd, path)[1] if path.exists() else [f"no file {path.name}"]
            print(f"{cid}: {'ok' if not found else 'PROBLEMS'}")
            for text in found:
                print(f"  - {text}")
            bad += bool(found)
        return 1 if bad else 0
    faults, count = build(sd, augments=args[:1] != ["plain"])
    for cid, found in faults.items():
        print("AUGMENT ROWS LEFT OUT OF EVERY SET" if cid == AUGMENT_FAULT else f"{cid}: NOT WRITTEN")
        for text in found:
            print(f"  - {text}")
    missing = sorted(set(sd.champions) - {p.stem for p in files()})
    bad = len(faults) - (AUGMENT_FAULT in faults)
    print(f"{count} sets written to {COMPILED}. {bad} with problems. {len(missing)} champions have no set yet.")
    return 1 if faults else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
