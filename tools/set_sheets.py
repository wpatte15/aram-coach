"""Reference sheets for writing saved item sets (see aramcoach/sets.py), written under cache/setdata/.

Run from the project folder:  .venv\\Scripts\\python.exe tools/set_sheets.py [sheets | digests | all] [backwards]

- sheet_items.txt: every item the ARAM shop sells, with price, parts, stats and passive text, and the items a
  player can hold only one of. Items the player's rules forbid are marked.
- sheet_augments.txt: every Mayhem augment with what it does.
- digest_<champion id>.txt: the data sheet of tools/set_digest.py for each champion without a saved set. The
  champion pages of arammayhem.com that the on/off page already fetched are reused; Blitz is asked three times
  per champion, one champion after another, and each answer is kept.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from aramcoach import config, sets  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402
import set_digest  # noqa: E402

FOLDER = config.CACHE_DIR / "setdata"
FIELD = config.CACHE_DIR / "onoff" / "field"


def items_sheet(sd) -> str:
    catalog = sd.catalog("std")
    name = lambda i: (sd.items.get(int(i)) or {}).get("name") or f"item {i}"
    price = lambda i: (sd.items.get(int(i)) or {}).get("total")
    lines = ["ITEMS THE ARAM SHOP SELLS (game data " + sd.version + "). Use these exact names.",
             "Format: name | price | built from (part price) | stats and passives", ""]
    boots = [it for it in catalog if "Boots" in it["tags"]]
    for title, group in (("BOOTS", boots), ("FINISHED ITEMS", [it for it in catalog if it not in boots])):
        lines.append(title)
        for it in sorted(group, key=lambda it: it["name"]):
            marks = (" [FORBIDDEN: button-only]" if it["button_only"] else "") + (
                " [ALLY-TRIGGER: only for champions who heal or shield allies]" if it["ally_trigger"] else "")
            parts = ", ".join(f"{name(p)} ({price(p)})" for p in it["from"])
            lines.append(f"- {it['name']}{marks} | {it['total']} | {parts} | {it['text'][:520]}")
        lines.append("")
    lines.append("ONLY ONE OF EACH GROUP CAN BE HELD")
    for passive, members in {**sd.exclusive_groups("std"), **sets.KNOWN_GROUPS}.items():
        lines.append(f"- {passive}: {', '.join(members)}")
    lines += ["", "PARTS AND STARTING ITEMS (for start rows; starting gold is 1400)"]
    finished = {it["id"] for it in catalog}
    parts = {}
    for it in catalog:
        for p in it["from"]:
            for q in [p] + list((sd.items.get(int(p)) or {}).get("from") or []):
                parts.setdefault(int(q), set()).add(it["name"])
    for pid, into in sorted(parts.items(), key=lambda kv: name(kv[0])):
        item = sd.items.get(pid) or {}
        if pid in finished or not item.get("name"):
            continue
        lines.append(f"- {item['name']} | {item.get('total')} | {item.get('text', '')[:140]} | into: {', '.join(sorted(into))[:260]}")
    lines.append("")
    for extra in ("Guardian's Horn", "Guardian's Blade", "Guardian's Hammer", "Guardian's Orb", "Refillable Potion",
                  "Health Potion", "Boots", "Tear of the Goddess", "Doran's Blade", "Doran's Ring", "Doran's Shield"):
        item = sd.find_item(extra)
        if item:
            lines.append(f"- {item['name']} | {item['total']} | {item['text'][:300]}")
    return "\n".join(lines)


def augments_sheet(sd) -> str:
    lines = ["MAYHEM AUGMENTS (name | rarity | what it does). Use these exact names.", ""]
    for a in sorted(sd.augments_described(), key=lambda a: a.get("name") or ""):
        text = " ".join(str(a.get(k) or "") for k in ("desc", "description", "text", "notes") if a.get(k))
        lines.append(f"- {a.get('name')} | {a.get('rarity') or a.get('tier') or ''} | {text[:300]}")
    return "\n".join(lines)


def digests(sd, backwards: bool = False) -> None:
    have = {p.stem for p in sets.files()}
    todo = [cid for cid in sorted(sd.champions, reverse=backwards) if cid not in have]
    for number, cid in enumerate(todo, 1):
        out = FOLDER / f"digest_{cid}.txt"
        if out.exists():
            continue
        page, kept = FIELD / f"build_{cid.lower()}.html", FOLDER / f"field_{cid}.html"
        if page.exists() and not kept.exists():
            shutil.copyfile(page, kept)
        try:
            out.write_text(set_digest.digest(sd, cid), encoding="utf-8", newline="\n")
            print(f"{number}/{len(todo)} {cid}", flush=True)
        except Exception as exc:  # one champion's page must not stop the rest
            print(f"{number}/{len(todo)} {cid}: FAILED {exc!r}", flush=True)


if __name__ == "__main__":
    what = (sys.argv[1:] or ["all"])[0]
    game = StaticData()
    FOLDER.mkdir(parents=True, exist_ok=True)
    if what in ("sheets", "all"):
        (FOLDER / "sheet_items.txt").write_text(items_sheet(game), encoding="utf-8", newline="\n")
        (FOLDER / "sheet_augments.txt").write_text(augments_sheet(game), encoding="utf-8", newline="\n")
        print("sheets written", flush=True)
    if what in ("digests", "all"):
        digests(game, backwards="backwards" in sys.argv)
