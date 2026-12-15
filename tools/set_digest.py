"""Everything known about one champion's builds, on one sheet, for writing its saved item set (see aramcoach/sets.py).

Run from the project folder:  .venv\\Scripts\\python.exe tools/set_digest.py Nocturne [Skarner ...]

Sources, each fetched once and kept under cache/setdata/ (delete a file there to fetch it again):
- arammayhem.com: what players of the champion build in ARAM: Mayhem (cores, boots, starts, augment grades);
- Blitz's Mayhem tiers: a 1 to 5 tier for each item and augment on the champion (1 is best);
- Blitz's ARAM builds: cores, and for each item how often it is built, how often those games are won and where in
  the order it comes. These are from the standard ARAM queue, which has no augments;
- the game's own data: the kit with its numbers.
Nothing about the player is sent: each request names a champion and nothing else.
"""
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import config, field  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

FOLDER = config.CACHE_DIR / "setdata"
BLITZ = "https://data.v2.iesdev.com/api/v1/query_objects/prod/lol"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_COLUMNS = "champion_id,games,win_rate,pick_rate,postmatch_damage,patch"


def _get(name: str, url: str, params: dict | None = None) -> str:
    """The saved copy of a page, or the page itself, saved for next time. Waits a moment after a real request."""
    path = FOLDER / name
    if path.exists():
        return path.read_text(encoding="utf-8")
    response = requests.get(url, params=params, headers=_HEADERS, timeout=30)
    response.raise_for_status()
    response.encoding = "utf-8"
    FOLDER.mkdir(parents=True, exist_ok=True)
    path.write_text(response.text, encoding="utf-8")
    time.sleep(0.5)
    return response.text


def sources(sd, cid: str) -> dict:
    """The three sources for one champion: {field, tiers, aram, damage}. A source that cannot be had is None."""
    key = next(k for k, v in sd.champ_by_key.items() if v == cid)
    out = {"field": None, "tiers": None, "aram": None, "damage": None}
    try:
        out["field"] = field.parse_champion(_get(f"field_{cid}.html", f"{field.SITE}/build/{cid.lower()}/"))
    except (requests.RequestException, ValueError) as exc:
        print(f"  arammayhem.com: {exc!r}")
    try:
        rows = json.loads(_get(f"blitz_mayhem_{cid}.json", f"{BLITZ}/aram_mayhem_champion", {"champion_id": key}))["data"]
        out["tiers"] = rows[0]["data"] if rows else None
    except (requests.RequestException, ValueError, KeyError) as exc:
        print(f"  Blitz Mayhem tiers: {exc!r}")
    try:
        rows = json.loads(_get(f"blitz_aram_{cid}.json", f"{BLITZ}/champion_builds_tags",
                               {"champion_id": key, "queue_id": "HOWLING_ABYSS_ARAM"}))["data"]
        out["aram"] = rows or None
    except (requests.RequestException, ValueError, KeyError) as exc:
        print(f"  Blitz ARAM builds: {exc!r}")
    try:
        rows = json.loads(_get(f"blitz_stats_{cid}.json", f"{BLITZ}/champion_postmatch_stats",
                               {"champion_id": key, "queue_id": "HOWLING_ABYSS_ARAM", "region": "WORLD",
                                "columns": _COLUMNS}))["data"]
        out["damage"] = rows[0] if rows else None
    except (requests.RequestException, ValueError, KeyError) as exc:
        print(f"  Blitz ARAM stats: {exc!r}")
    return out


def digest(sd, cid: str) -> str:
    champ, found = sd.champions[cid], sources(sd, cid)
    item = lambda i: (sd.items.get(int(i)) or {}).get("name") or f"item {i}"
    finished = {it["id"] for it in sd.catalog("std")}
    base = champ["base"]
    lines = [f"===== {champ['name']} ({cid}) | {', '.join(champ['tags'])} | {champ['resource']} | "
             f"hp {base.get('hp')}+{base.get('hpperlevel')} armor {base.get('armor')} mr {base.get('spellblock')} "
             f"range {base.get('attackrange')} ad {base.get('attackdamage')} as {base.get('attackspeed')}"]
    notes = sd.champion_notes(cid)
    if notes:
        lines += ["KIT", "  " + notes["passive"][:700]] + ["  " + s[:900] for s in notes["spells"]]
    data = found["field"]
    if data:
        lines.append(f"ARAMMAYHEM.COM (patch {data['patch']}, {data['date']}): tier {data['tier']}, wins {data['win']}%")
        row = lambda r: f"{' > '.join(r['names'])} {r['pick']:g}% ({r['win']:g}% won)"
        lines.append("  starts: " + "; ".join(row(r) for r in data["starts"]))
        lines.append("  boots: " + "; ".join(row(r) for r in data["boots"]))
        lines.append("  cores, in the order bought: " + "; ".join(row(r) for r in data["builds"]))
        merged = field.cores(data, sd.catalog("std"))
        lines.append("  cores, orders merged: " + "; ".join(f"{', '.join(c['names'])} {c['pick']:g}% ({c['win']:g}%)" for c in merged))
        lines.append("  finished items: " + "; ".join(row(r) for r in data["items"]))
        lines.append("  augments rated on this champion: " + ", ".join(
            f"{a['name']} {a['rating_here']}" for a in sorted(data["augments"], key=lambda a: a["rank_here"])))
    tiers = found["tiers"]
    if tiers:
        lines.append(f"BLITZ MAYHEM TIERS (1 best): champion tier {tiers.get('tier')}")
        for tier in (1, 2, 3):
            names = [item(i) for i, v in tiers["items"].items() if v.get("tier") == tier and int(i) in finished]
            lines.append(f"  items tier {tier}: " + ", ".join(names))
        low = [item(i) for i, v in tiers["items"].items() if v.get("tier") in (4, 5) and int(i) in finished]
        lines.append("  items tier 4-5: " + ", ".join(low))
        for tier in (1, 2):
            names = [(sd.augment(int(a)) or {}).get("name") or a for a, v in tiers["augments"].items() if v.get("tier") == tier]
            lines.append(f"  augments tier {tier}: " + ", ".join(n for n in names if n.strip()))
    for build in found["aram"] or []:
        lines.append(f"BLITZ ARAM BUILD (no augments) '{'/'.join(build.get('name_tags') or [])}': {build.get('games')} games, "
                     f"{100 * (build.get('win_rate') or 0):.1f}% won")
        for core in build.get("coreItems") or []:
            lines.append(f"  core: {' > '.join(item(i) for i in core['itemIds'].split(','))} {core['games']} games, "
                         f"{100 * core['win_rate']:.1f}% won")
        for start in sorted(build.get("startingItems") or [], key=lambda s: -s["games"])[:3]:
            lines.append(f"  start: {', '.join(item(i) for i in start['itemIds'])} {start['games']} games")
        rows = sorted(build.get("situationalItems") or [], key=lambda r: -r["games"])
        rows = [r for r in rows if r["itemId"] in finished][:22]
        lines.append("  items (share of games, won, usual place in the order from 0): " + "; ".join(
            f"{item(r['itemId'])} {100 * r['pick_rate']:.0f}% {100 * r['win_rate']:.0f}% #{r['averageIndex']:.1f}" for r in rows))
    damage = (found["damage"] or {}).get("postmatch_damage")
    if damage and damage.get("total_damage_dealt_to_champions"):
        total = damage["total_damage_dealt_to_champions"]
        lines.append(f"DAMAGE DEALT IN ARAM: physical {100 * damage['physical_damage_dealt_to_champions'] / total:.0f}%, "
                     f"magic {100 * damage['magic_damage_dealt_to_champions'] / total:.0f}%, "
                     f"true {100 * damage['true_damage_dealt_to_champions'] / total:.0f}%")
    return "\n".join(lines)


if __name__ == "__main__":
    game = StaticData()
    for name in sys.argv[1:]:
        champion = game.champ_id(name)
        print(digest(game, champion) if champion else f"No champion called {name}.")
        print()
