"""Ranks the augments for every champion from the two public sources and writes `sets/augments.json`.

    python tools/augment_picks.py

The sources are the pages `tools/set_digest.py` saved under `cache/setdata`: Blitz's ARAM: Mayhem tier (1 best, 5 worst)
for about 150 augments on each champion, and arammayhem.com's grade for the 18 augments most often held on the champion.
An augment's place is its Blitz tier moved up or down by the site's grade. Ties go to the augment held more often on
the champion, then to the one the site ranks higher over all champions.
Nothing here is a judgment of ours: that goes in `sets/augment_adjust.json`, which `aramcoach.sets` applies when it
writes the rows for the shop.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aramcoach import config, field, sets  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

FOLDER = config.CACHE_DIR / "setdata"
KEEP = 10                                   # names kept for each tier of each champion
_BLITZ = {1: 4.0, 2: 3.0, 3: 2.0, 4: 1.0, 5: 0.0}
_SITE = {"S+": 2.0, "S": 1.5, "S-": 1.0, "A+": 0.5, "A": 0.0, "A-": -0.5, "B+": -1.0, "B": -1.5}
_SITE_LOW = -2.0                            # every grade under B


def _site_name(name: str) -> str:
    return name.replace("Quest: ", "").strip().lower()


def _site_rows(cid: str) -> list:
    path = FOLDER / f"field_{cid}.html"
    try:
        return field.parse_champion(path.read_text(encoding="utf-8"))["augments"] if path.exists() else []
    except ValueError:
        return []


def overall(sd) -> dict:
    """{augment name in lower case: the site's rank over all champions, 1 best}, from every champion's page."""
    return {_site_name(row["name"]): row["rank"] for cid in sd.champions for row in _site_rows(cid) if row.get("rank")}


def ranked(sd, cid: str, everywhere: dict) -> dict:
    """{tier name: [{name, blitz, site, held, score}]} for one champion, best first. `everywhere` is `overall(sd)`."""
    blitz, site = {}, {}
    path = FOLDER / f"blitz_mayhem_{cid}.json"
    if path.exists():
        rows = json.loads(path.read_text(encoding="utf-8"))["data"]
        for number, value in (rows[0]["data"]["augments"] if rows else {}).items():
            found = sd.augment(int(number)) or {}
            if (found.get("name") or "").strip() and value.get("tier") in _BLITZ:
                blitz[found["name"].strip().lower()] = value["tier"]
    for row in _site_rows(cid):
        site[_site_name(row["name"])] = row
    out = {}
    for augment in sd.augments_all():                      # described or not: only the name and tier are used
        name = (augment.get("name") or "").strip()
        key = name.lower()
        if not name or (key not in blitz and key not in site):
            continue
        row = site.get(key) or {}
        grade = row.get("rating_here")
        score = _BLITZ.get(blitz.get(key), 2.0) + (_SITE.get(grade, _SITE_LOW) if grade else 0.0)
        out.setdefault(augment["tier"], []).append(
            {"name": name, "blitz": blitz.get(key), "site": grade, "held": row.get("taken"), "score": score})
    for rows in out.values():
        rows.sort(key=lambda r: (-r["score"], -(r["held"] or 0), everywhere.get(r["name"].lower(), 999), r["name"]))
        del rows[KEEP:]
    return out


def main() -> int:
    sd = StaticData()
    everywhere = overall(sd)
    picks = {cid: ranked(sd, cid, everywhere) for cid in sorted(sd.champions)}
    empty = [cid for cid, tiers in picks.items() if not tiers]
    head = {"built": time.strftime("%Y-%m-%d %H:%M:%S"), "game_data": sd.version,
            "sources": "Blitz ARAM: Mayhem augment tiers and arammayhem.com champion pages, as saved in cache/setdata",
            "columns": "blitz: tier 1 (best) to 5. site: arammayhem.com grade on this champion. held: percent of the "
                       "champion's matches that hold it. score: the place in the order."}
    champions = []
    for cid, tiers in picks.items():                       # one augment to a line, so the file can be read and compared
        parts = [f'   {json.dumps(tier)}: [\n' + ",\n".join("    " + json.dumps(row, ensure_ascii=False) for row in rows)
                 + "\n   ]" for tier, rows in tiers.items()]
        champions.append(f'  {json.dumps(cid)}: {{\n' + ",\n".join(parts) + "\n  }")
    text = (json.dumps(head, indent=1, ensure_ascii=False)[:-2] + ',\n "picks": {\n' + ",\n".join(champions) + "\n }\n}\n")
    json.loads(text)                                       # the file is put together by hand above: it must still parse
    sets.AUGMENTS.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(picks) - len(empty)} champions ranked. {len(empty)} with no data{': ' + ', '.join(empty) if empty else ''}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
