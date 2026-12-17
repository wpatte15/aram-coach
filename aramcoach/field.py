"""What players of a champion build in ARAM: Mayhem, from arammayhem.com: the plan's starting point.

Why this exists. Until 2026-11-28 the coach worked every build out from the item and champion
texts, and the player had ruled out usage statistics ("bias us towards the norm"). Each mistake
an experienced player would never make was then fixed with a rule of its own: no armor on mages,
the one-passive check, divers. After a Nocturne match ended on Kraken Slayer, Blade of The Ruined
King and Phantom Dancer with no health, against a field that builds Hubris, Axiom Arc and The
Collector in 70 to 78% of games, the player said: "were clearly messing things up and it looks
like kind of bandaiding over things instead of the system handling it". They chose the field's
build as the starting point, with every departure stated.

What it gives. For the plan: the field's three-item cores merged across orders, the boots, the
items added after the core, each with how often it is taken and how often those games were won.
The starting point is the core that is both common and winning, not merely the most taken: on 21
champions compared on 2026-11-13 the most-taken core was the best-winning one on only two. For an
augment offer: each card's grade on this champion, or overall.

What it cannot give. The site does not state sample sizes, its games come from a server in China,
and a win rate is confounded by who picks the item and when. The field also knows nothing of the
augments the player holds, the enemy team or the items already owned. Those are what a departure
is for.

Pages are fetched in the background when a champion is picked and kept under cache/field/ for a
day. A request never waits on the network: with no page saved it carries no field block.
`ARAMCOACH_FIELD=1` turns it on.
"""
from __future__ import annotations

import html
import json
import re
import threading
import time

import requests

from . import config
from .static_data import norm

SITE = "https://arammayhem.com"
KEEP_SECONDS = 86400
RETRY_SECONDS = 600        # a page that failed is not asked for again before this
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_RATING = re.compile(r"^([SABCDF][+-]?) · #(\d+)$")
_OVERALL = re.compile(r"^Overall ([SABCDF][+-]?) · #(\d+)$")
_PERCENT = re.compile(r"^(\d+(?:\.\d+)?)\s*%$")
_RARITIES = {"Prismatic Augments": "Prismatic", "Gold Augments": "Gold", "Silver Augments": "Silver"}
_SECTIONS = ("Starting Items", "Boots", "Core Builds", "Other completed items")
_GRADES = ["S+", "S", "S-", "A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "F"]
_lock = threading.Lock()
_fetching: set = set()
_failed: dict = {}         # page name -> when its last fetch failed


# ---- reading the pages -------------------------------------------------------

def _key(name: str) -> str:
    return norm(re.sub(r"^\s*quest\s*:", "", name, flags=re.I))


def _lines(page: str) -> list:
    page = re.sub(r"<!--.*?-->|<script.*?</script>|<style.*?</style>", " ", page, flags=re.S)
    return [html.unescape(piece.strip()) for piece in re.sub(r"<[^>]+>", "\n", page).split("\n") if piece.strip()]


def _percent(text: str):
    found = _PERCENT.match(text)
    return float(found.group(1)) if found else None


def _rated_rows(lines: list) -> list:
    rows, names, i = [], [], 0
    while i < len(lines):
        if lines[i] == "Pick Rate" and i + 3 < len(lines) and lines[i + 2] == "Win Rate":
            pick, win = _percent(lines[i + 1]), _percent(lines[i + 3])
            if names and pick is not None and win is not None:
                rows.append({"names": names, "pick": pick, "win": win})
            names, i = [], i + 4
            continue
        if lines[i] not in ("›", "→", ">"):
            names.append(lines[i])
        i += 1
    return rows


def parse_champion(page: str) -> dict:
    """One champion's page: {patch, date, tier, win, augments, boots, builds, items}."""
    lines = _lines(page)
    out = {"patch": "", "date": "", "tier": "", "win": None, "augments": [], "starts": [], "boots": [], "builds": [], "items": []}
    for line in lines:
        found = re.search(r"is ([SABCDF][+-]?) tier in ARAM: Mayhem patch ([\d.]+) with a ([\d.]+)% win rate", line)
        if found:
            out.update(tier=found.group(1), patch=found.group(2), win=float(found.group(3)))
            break
    for i, line in enumerate(lines):
        found = re.match(r"^Data date:?\s*(\d{4}-\d{2}-\d{2})?$", line)
        if found:
            out["date"] = found.group(1) or (lines[i + 1] if i + 1 < len(lines) and re.match(r"^\d{4}-\d{2}-\d{2}$", lines[i + 1]) else "")
            if out["date"]:
                break

    def between(start, ends):
        begin = next((i for i, l in enumerate(lines) if l.startswith(start)), None)
        if begin is None:
            return []
        stop = next((i for i in range(begin + 1, len(lines)) if any(lines[i].startswith(e) for e in ends)), len(lines))
        return lines[begin + 1: stop]

    rarity = ""
    part = between("Best Augments for", ("Augment Combos for", "Skill Priority", "Starting Items"))
    for i, line in enumerate(part):
        if line in _RARITIES:
            rarity = _RARITIES[line]
        elif i + 3 < len(part) and _RATING.match(part[i + 1]):
            # Until 2026-12-12 a line with the overall grade and rank followed. The site has since dropped it,
            # and the rank on this champion now counts within one rarity.
            here, overall = _RATING.match(part[i + 1]), _OVERALL.match(part[i + 2])
            rest = part[i + 3: i + 5] if overall else part[i + 2: i + 4]
            taken = _percent(rest[1]) if len(rest) == 2 and rest[0].startswith("Appearance") else None
            if rarity and taken is not None:
                out["augments"].append({"name": line, "rarity": rarity, "rating_here": here.group(1), "rank_here": int(here.group(2)),
                                        "rating": overall.group(1) if overall else "", "rank": int(overall.group(2)) if overall else None,
                                        "taken": taken})
    ends = _SECTIONS + ("Best Champion Partners", "Recent Snapshots", "Stats history", "Explore more")
    for key, title in (("starts", "Starting Items"), ("boots", "Boots"), ("builds", "Core Builds"), ("items", "Other completed items")):
        out[key] = _rated_rows(between(title, tuple(e for e in ends if e != title)))[:12]
    return out


def parse_augment_list(page: str) -> dict:
    """The list of all augments: {key: {name, rank, rarity, pick, rating}}."""
    lines, out = _lines(page), {}
    for i, line in enumerate(lines):
        if (line.isdigit() and i + 4 < len(lines) and lines[i + 2] in ("Prismatic", "Gold", "Silver")
                and _percent(lines[i + 3]) is not None and re.match(r"^[SABCDF][+-]?$", lines[i + 4])):
            name = lines[i + 1]
            out[_key(name)] = {"name": name, "rank": int(line), "rarity": lines[i + 2], "pick": _percent(lines[i + 3]),
                               "rating": lines[i + 4]}
    return out


# ---- keeping them ------------------------------------------------------------

def _folder():
    return config.CACHE_DIR / "field"


def _saved(name: str):
    path = _folder() / f"{name}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _fetch(name: str, url: str, parse, enough) -> str:
    try:
        response = requests.get(url, headers=_HEADERS, timeout=15)
        response.raise_for_status()
        response.encoding = "utf-8"
        data = parse(response.text)
    except (requests.RequestException, ValueError) as exc:
        return repr(exc)[:160]
    if not enough(data):
        return "the page did not read as expected"
    _folder().mkdir(parents=True, exist_ok=True)
    (_folder() / f"{name}.json").write_text(json.dumps({"fetched": time.time(), "source": url, "data": data},
                                                       ensure_ascii=False), encoding="utf-8")
    return "ok"


def refresh(champ_ids, wait: bool = False):
    """Fetch the pages for these champions and the augment list, where the saved ones are older than a day.

    Runs in a thread unless `wait`. Never raises: a failed fetch leaves the older page in use.
    """
    if not config.FIELD:
        return

    def work():
        from .log import log
        jobs = [("augments", f"{SITE}/augments/", parse_augment_list, lambda d: len(d) >= 100)]
        jobs += [(f"champion_{c}", f"{SITE}/build/{c.lower()}/", parse_champion,
                  lambda d: bool(d["builds"]) and bool(d["augments"])) for c in champ_ids if c]
        for name, url, parse, enough in jobs:
            with _lock:
                kept = _saved(name)
                if name in _fetching or (kept and time.time() - kept.get("fetched", 0) < KEEP_SECONDS):
                    continue
                if time.time() - _failed.get(name, 0) < RETRY_SECONDS:
                    continue
                _fetching.add(name)
            try:
                result = _fetch(name, url, parse, enough)
                if result != "ok":
                    _failed[name] = time.time()
                    log("field_fetch", page=name, result=result)
            finally:
                with _lock:
                    _fetching.discard(name)

    if wait:
        work()
    else:
        threading.Thread(target=work, name="field", daemon=True).start()


def champion(champ_id) -> dict | None:
    saved = _saved(f"champion_{champ_id}") if champ_id else None
    return saved["data"] if saved else None


def augment_list() -> dict:
    saved = _saved("augments")
    return saved["data"] if saved else {}


# ---- what the requests are told ----------------------------------------------

def cores(data: dict, catalog: list) -> list:
    """The field's three-item cores, with orders of the same items merged: [{names, pick, win}], most taken first.

    Each core keeps its most-taken order. A core naming an item the catalog lacks is left out.
    """
    by_name = {norm(it["name"]): it["name"] for it in catalog}
    merged = {}
    for row in data.get("builds") or []:
        names = [by_name.get(norm(n)) for n in row["names"]]
        if not names or None in names:
            continue
        entry = merged.setdefault(frozenset(names), {"names": names, "pick": 0.0, "won": 0.0, "top": 0.0})
        if row["pick"] > entry["top"]:
            entry["names"], entry["top"] = names, row["pick"]
        entry["pick"] += row["pick"]
        entry["won"] += row["pick"] * row["win"]
    out = [{"names": e["names"], "pick": round(e["pick"], 1), "win": round(e["won"] / e["pick"], 1)}
           for e in merged.values() if e["pick"] > 0]
    return sorted(out, key=lambda c: -c["pick"])


# How many points of pick rate a core's own win rate is weighed against the average of its listed cores. A core
# taken in 3% of games counts half its own result and half that average.
SHRINK = 3.0
LEAST_PICK = 2.0


def starting_core(found: list) -> dict | None:
    """The core with the best win rate once each is pulled toward the champion's average by how rarely it is taken.

    Neither the most taken core nor the best-winning one is right alone. Tryndamere's page on 2026-11-28: Heartsteel,
    Blade of The Ruined King, Navori Flickerblade in 4.4% of games, 47.8% won; Blade of The Ruined King, Phantom Dancer,
    Infinity Edge in 2.8%, 55.8% won. Malphite's: ability power cores in 9.7% and 15.8% (47.3% and 46.4% won), the tank
    core Heartsteel, Unending Despair, Warmog's in 3.4% (51.9% won). A cut-off at a quarter of the top pick chose the
    losing core on both. Weighting each win rate by its pick (SHRINK) chooses the winning ones, and still keeps a
    core seen in very few games from winning on luck. Cores under LEAST_PICK are not chosen unless nothing else is.
    """
    if not found:
        return None
    # The average is that of the listed cores, not the champion's overall win rate: Thresh wins 50.8% overall and
    # every listed core under 48.1% (games that reach three items), and pulling toward 50.8 made the rarest core best.
    base = sum(c["pick"] * c["win"] for c in found) / sum(c["pick"] for c in found)
    pool = [c for c in found if c["pick"] >= LEAST_PICK] or found
    return max(pool, key=lambda c: ((c["pick"] * c["win"] + SHRINK * base) / (c["pick"] + SHRINK), c["pick"]))


def _rows(rows: list, catalog: list, count: int) -> str:
    by_name = {norm(it["name"]): it["name"] for it in catalog}
    shown = [f"{by_name.get(norm(r['names'][-1]), r['names'][-1])} {r['pick']:g}% ({r['win']:g}% won)" for r in rows[:count]]
    return ", ".join(shown) or "none listed"


# The order the player asked for on 2026-11-28: "baseline good items, step 1 adjust for enemy team/our team comp, step 2
# adjust for augments. like if we get the thing that increases our damage proportional to our armor, we should be
# adjusting to build with that in mind, not sticking to some predetermined core." An earlier version let only an
# augment the field grades A- or better move the core. A grade is an augment's average over every game, most of them
# not built for it, so it says how strong a card usually is and not whether to build around it once held.
FIELD_RULES = (
    "HOW TO BUILD THE PLAN FROM THIS, IN THREE STEPS:",
    "  Step 0, the baseline. Start from the field's baseline core above, in that order, after boots, and fill the other "
    "slots from the items players finish. The field has played this champion in this mode far more than you can reason "
    "through, and it catches what the item texts do not show. Liking another item better in general is not a reason to "
    "leave it.",
    "  Step 1, the two teams. Adjust the baseline for this match's teams: the kind of damage that is killing the player and "
    "who deals it, how much the enemies heal or shield, whether they have tanks to cut through or only fragile targets, "
    "their crowd control, and what the player's own team lacks (a front line, a second kind of damage, a healing cut). "
    "Swap only the items the teams make worse, for the item that answers them.",
    "  Step 2, the augments. For each augment the player holds, ask what it rewards: a stat it turns into damage, healing "
    "or shielding (bonus armor, health, ability power), or a count it grows with (attacks, crits, casts, ability haste). "
    "Then work out, with evaluate, what the augment adds with the build from step 1 and what it would add with the items "
    "that feed it, and set that against what the items they replace gave. Rebuild toward the augment as far as those "
    "numbers come out ahead: all the way when it multiplies a stat the baseline barely has (220% of bonus armor on a build "
    "with none), one item or none when its gain from more of the stat is small next to the item it would replace. An "
    "augment that works the same whatever is bought needs no change. Say the numbers in `changed`.",
    "  An item the player already owns stays in the build, whatever the steps would say.",
    "  A calculation counts only what it says it counts. attack_damage counts basic attacks for six seconds and nothing of "
    "the champion's abilities, so it cannot weigh lethality, ability haste or anything that pays through abilities or a "
    "burst: do not use it to take out an item of that kind.",
    "  Win rates within about two points of each other do not tell items apart.",
    "  Add one more key at the end of the JSON: \"departures\": [{\"step\": \"team\" or \"augment\" or \"owned\", "
    "\"field\": string, \"coach\": string, \"why\": string}]. One entry for each item of the baseline core that your build "
    "leaves out or moves out of the first three: the step that moved it, the field's item, the item in its place (empty if "
    "none), and the reason from this match in at most 15 words, naming the enemy or the augment. Leave it empty when the "
    "build starts with the baseline core. The panel shows these to the player under the build.",
)


def plan_lines(sd, state: dict, catalog: list) -> list:
    """The field block for a plan or pregame request, or [] when the setting is off or no page is saved."""
    if not config.FIELD or state.get("me") is None:
        return []
    me = state["me"]
    data = champion(me.get("champ_id"))
    found = cores(data, catalog) if data else []
    start = starting_core(found)
    if start is None:
        return []
    in_core = {norm(n) for n in start["names"]}
    after = [r for r in data.get("items") or [] if norm(r["names"][-1]) not in in_core]
    when = f"patch {data['patch']}" + (f", data of {data['date']}" if data.get("date") else "")
    out = ["", f"WHAT THE FIELD BUILDS: players of {me['champion']} in ARAM: Mayhem ({when}, from arammayhem.com, whose games "
               f"come from a server in China). Pick rate is the share of games with that choice; won is how many of those "
               f"games were won. Sample sizes are not given."]
    out.append(f"  Baseline core: {', '.join(start['names'])} ({start['pick']:g}% of games in any order, {start['win']:g}% won).")
    others = [c for c in found if c is not start][:4]
    if others:
        out.append("  Other cores: " + "; ".join(f"{', '.join(c['names'])} {c['pick']:g}% ({c['win']:g}% won)" for c in others) + ".")
    out.append(f"  Boots: {_rows(data.get('boots') or [], catalog, 4)}.")
    out.append(f"  Other items players finish: {_rows(after, catalog, 10)}.")
    if data.get("win") is not None:
        out.append(f"  {me['champion']} wins {data['win']:g}% of its games in this mode overall.")
    return out + list(FIELD_RULES)


def _grade(text: str) -> int | None:
    return _GRADES.index(text) if text in _GRADES else None


def grade_line(me: dict, name: str) -> tuple:
    """One augment's grade from the field, on this champion where its page rates the card, else overall: (text, grade)."""
    data = champion(me.get("champ_id")) or {}
    a = next((x for x in data.get("augments") or [] if _key(x["name"]) == _key(name)), None)
    o = augment_list().get(_key(name))
    if a:
        overall = a["rating"] or (o or {}).get("rating")
        among = "cards" if a["rating"] else f"{a['rarity']} cards"
        return (f"{name}: {a['rating_here']} on {me['champion']} (number {a['rank_here']} of the {among} rated for it)"
                + (f", {overall} overall" if overall else ""), _grade(a["rating_here"]))
    if o:
        return f"{name}: {o['rating']} overall (number {o['rank']} of all augments); not rated for {me['champion']}", _grade(o["rating"])
    return f"{name}: no grade", None


def card_lines(state: dict, names: list) -> list:
    """Each offered card's grade from the field, on this champion where its page rates the card, else overall."""
    if not config.FIELD or state.get("me") is None or not names:
        return []
    found = [grade_line(state["me"], name) for name in names]
    rows, grades = [f"  {text}" for text, _ in found], [g for _, g in found]
    if not any(g is not None for g in grades):
        return []
    return (["THE FIELD'S GRADE FOR EACH CARD (from players' results with it in this mode; letter grades, S+ best, F worst):"]
            + rows
            + ["  A card two or more grades below the best on offer (A below S-, for example) is a pick only when it starts, "
               "extends or completes a combination the player has under way, or this match gives a reason the grade cannot "
               "see. Then `why` says which. Between cards a grade apart or closer, decide on this match."])


def departures(raw) -> list:
    """The plan's stated departures from the field's core, normalised: [{field, coach, why}], one per field item.

    In the replays one plan listed "Warmog's Armor -> Sunfire Aegis" twice with two wordings.
    """
    out, seen = [], set()
    for d in raw if isinstance(raw, list) else []:
        if isinstance(d, dict) and str(d.get("field") or "").strip() and norm(str(d["field"])) not in seen:
            seen.add(norm(str(d["field"])))
            entry = {k: " ".join(str(d.get(k) or "").split())[:160] for k in ("field", "coach", "why")}
            step = str(d.get("step") or "").strip().lower()
            entry["step"] = step if step in ("team", "augment", "owned") else ""
            out.append(entry)
    return out[:6]
