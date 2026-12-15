"""Build the damage estimate's own record from the matches already recorded, and show what it would correct.

    .venv\\Scripts\\python.exe tests\\estimate_record.py            show only
    .venv\\Scripts\\python.exe tests\\estimate_record.py --write    also write captures\\estimate_record.json

The coach adds a row after every match (postgame.remember_estimate). This script makes the rows for matches
played before that existed, from captures\\<match>\\: the estimate replayed over the saved snapshots, without the
record's own correction, against the split the post-game record measured. Run it again with --write after the
estimate itself changes (threats.MODEL), because rows of an older version stop counting.

It also checks the correction honestly: each match is corrected from the matches on the same champion played
before it, never from itself, and the errors with and without are printed.

No Claude call, nothing sent anywhere.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from aramcoach import config, lcu, threats  # noqa: E402
from aramcoach.static_data import StaticData  # noqa: E402

real_captures = config.CAPTURE_DIR
work = Path(tempfile.mkdtemp(prefix="aramcoach-record-"))
config.CAPTURE_DIR, config.LOG_FILE = work / "captures", work / "logs" / "coach.log"
lcu.queue_info = lambda: {"description": "ARAM: Mayhem", "mapId": 12, "mode": "KIWI"}
lcu.current_game_id = lambda: None
import audit_matches  # noqa: E402  (it also sets up UTF-8 output; a second wrapper here would close the first one's stream)


def main():
    sd = StaticData()
    rows = []
    for folder in sorted(real_captures.glob("2026*")):
        post = folder / "postgame.json"
        if not post.exists():
            continue
        summary = json.loads(post.read_text(encoding="utf-8"))
        me = next((p for p in summary["players"] if p.get("me")), None)
        physical, magic = ((me or {}).get("taken_kinds") or (0, 0))[:2]
        if me is None or len(summary["players"]) != 10 or physical + magic < 5000:
            continue
        truth = physical / (physical + magic)
        error = audit_matches.estimate_error(sd, folder, truth)
        if error is not None:
            rows.append({"game": folder.name, "champion": me["champion"], "champ_id": me["champ_id"],
                         "estimate": error + truth, "measured": truth})
    # Each match corrected from the earlier matches on the same champion only.
    before, after, fired = [], [], []
    for i, row in enumerate(rows):
        earlier = [r["estimate"] - r["measured"] for r in rows[:i] if r["champ_id"] == row["champ_id"]]
        one_sided = len(earlier) >= threats.LEARN_MATCHES and (all(m >= threats.LEARN_MISS for m in earlier)
                                                               or all(m <= -threats.LEARN_MISS for m in earlier))
        shift = -sum(earlier) / len(earlier) * len(earlier) / (len(earlier) + 1) if one_sided else 0.0
        miss = row["estimate"] - row["measured"]
        before.append(abs(miss))
        after.append(abs(miss + shift))
        if shift:
            fired.append(f"{row['game']} {row['champion']}: off {100 * miss:+.0f} points, {100 * (miss + shift):+.0f} with the "
                         f"correction of {100 * shift:+.0f} from {len(earlier)} earlier matches")
    mean = lambda values: 100 * sum(values) / len(values) if values else 0.0
    print(f"{len(rows)} matches | off by {mean(before):.1f} points on average, {100 * max(before):.0f} at worst, more than 12 in "
          f"{sum(v > 0.12 for v in before)}")
    print(f"corrected from earlier matches only: {mean(after):.1f} on average, {100 * max(after):.0f} at worst, more than 12 in "
          f"{sum(v > 0.12 for v in after)} | the correction applied in {len(fired)}")
    for line in fired:
        print("   " + line)
    by_champion = {}
    for row in rows:
        by_champion.setdefault(row["champ_id"], []).append(row)
    print("champions the record would correct from now on:")
    for champ_id, mine in by_champion.items():
        misses = [r["estimate"] - r["measured"] for r in mine]
        if len(misses) >= threats.LEARN_MATCHES and (all(m >= threats.LEARN_MISS for m in misses)
                                                     or all(m <= -threats.LEARN_MISS for m in misses)):
            shift = -sum(misses) / len(misses) * len(misses) / (len(misses) + 1)
            print(f"   {mine[0]['champion']}: {len(misses)} matches off by {', '.join(f'{100 * m:+.0f}' for m in misses)} "
                  f"-> moved {100 * shift:+.0f} points")
    if "--write" in sys.argv:
        config.CAPTURE_DIR = real_captures
        for row in rows:
            threats.remember(row["game"], row["champ_id"], row["estimate"], row["measured"])
        print(f"wrote {len(rows)} rows to {threats.record_file()}")


if __name__ == "__main__":
    main()
