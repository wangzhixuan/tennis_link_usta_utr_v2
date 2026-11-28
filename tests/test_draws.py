import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from scripts.service import db

db.DB_PATH = os.path.join(tempfile.gettempdir(), "tennislink_test_draws.db")
db.init_db()
db.reset_all()

print("=" * 60)
print("Draws: USTA published-draw parsing + bracket HTML")
print("=" * 60)

from scripts.service.draws import (apply_utr_ratings, missing_utr_players,
                                   normalize_draw)
from scripts.service.render import (build_draw_html, combined_strength,
                                    strength_color)

db.save_mapping("U1", "UTR1", "golden", 1.0)
db.save_utr_player_profile("UTR1", "Alice Alpha", city="San Diego", state="CA",
                           utr_singles=5.23, utr_doubles=4.8)


def participant(pid, name, usta_id, wtn):
    return {
        "participantId": pid,
        "participantName": name,
        "ratings": {"SINGLES": [{"scaleName": "WTN",
                                 "scaleValue": {"wtnRating": wtn}}]},
        "person": {
            "personOtherIds": [{"uniqueOrganisationName": "USTA",
                                "personId": usta_id}],
            "addresses": [{"city": "San Diego", "state": "CA"}],
        },
    }


def side(num, pid=None, seed=None):
    return {"sideNumber": num, "participantId": pid, "seedValue": seed,
            "participant": {"entryStatus": "DIRECT_ACCEPTANCE"}}


payload = {
    "participants": [
        participant("P1", "Alice Alpha", "U1", 20.1),
        participant("P2", "Bob Beta", "U2", 25.0),
    ],
    "eventData": {
        "eventInfo": {"eventId": "E1", "eventName": "Boys' 12 & under singles",
                      "eventType": "SINGLES", "gender": "MALE",
                      "startDate": "2026-11-21T00:00:00.000Z"},
        "drawsData": [{
            "drawId": "D1", "drawName": "Blue", "drawType": "SINGLE_ELIMINATION",
            "updatedAt": "2026-11-20T10:00:00Z", "drawCompleted": False,
            "structures": [{
                "structureId": "S1", "structureName": "Main", "stage": "MAIN",
                "structureCompleted": False,
                "roundMatchUps": {
                    "1": [{
                        "matchUpId": "M1", "roundNumber": 1, "roundName": "R16",
                        "roundPosition": 1, "matchUpStatus": "COMPLETED",
                        "winningSide": 1,
                        "score": {"scoreStringSide1": "6-4 6-3",
                                  "scoreStringSide2": "4-6 3-6"},
                        "schedule": {"scheduledDate": "2026-11-21",
                                     "scheduledTime": "10:00",
                                     "venueAbbreviation": "SEAL"},
                        "sides": [side(1, "P1", "1"), side(2, "P2")],
                    }],
                    "2": [{
                        "matchUpId": "M2", "roundNumber": 2,
                        "roundName": "Quarterfinals", "roundPosition": 1,
                        "matchUpStatus": "SCHEDULED",
                        "sides": [side(1, "P1"), side(2, None)],
                    }],
                },
            }],
        }],
    },
}

meta = {"name": "Test Open", "slug": "test", "selections_published": True}
data = normalize_draw(payload, meta, "T1", "E1")
draw = data["draws"][0]
main = draw["structures"][0]
print("\n[1/4] Normalized draw...")
assert draw["name"] == "Blue" and main["stage"] == "MAIN"
assert [r["name"] for r in main["rounds"]] == ["R16", "Quarterfinals"]
r16 = main["rounds"][0]["matches"][0]
assert r16["sides"][0]["name"] == "Alice Alpha"
assert r16["sides"][0]["usta_id"] == "U1"
assert abs(r16["sides"][0]["wtn"] - 20.1) < 1e-6
assert abs(r16["sides"][0]["utr"] - 5.23) < 1e-6
assert r16["sides"][1]["utr"] is None
assert r16["score_side1"] == "6-4 6-3" and r16["winner_side"] == 1
print("  fields, WTN, UTR: PASSED")

print("\n[2/4] Bye/TBD detection...")
r2 = main["rounds"][1]["matches"][0]
assert r2["sides"][0]["name"] == "Alice Alpha"
assert r2["sides"][1]["name"] == "Bye", r2["sides"][1]
print("  bye side: PASSED")

print("\n[3/4] Missing UTR players...")
missing = missing_utr_players(data)
assert [p["usta_id"] for p in missing] == ["U2"], missing
print("  missing UTRs: PASSED")

print("\n[4/4] Bracket HTML...")
assert combined_strength(20, 7) > combined_strength(30, 3)
assert strength_color(1).startswith("rgb(")
html = build_draw_html(draw, main)
assert "Alice Alpha" in html and "Bob Beta" in html
assert "WTN 20.1" in html and "UTR 5.23" in html
assert "tl-draw-agree" not in html
assert "style='background:rgb(" in html
assert "box-shadow:inset 0 0 0 2px rgb" not in html
assert "box-shadow:inset 0 0 0 1px var(--d-border)" in html
assert "color:inherit" in html
assert "tl-draw-winner" in html and "6-4 6-3" in html
dark_html = build_draw_html(draw, main, dark=True)
assert "tl-draw-wrap tl-dark" in dark_html
print("  bracket html: PASSED")

print("\n[5/5] Ratings refresh after profile update...")
db.save_usta_player_profile("U1", "Alice Alpha", wtn_singles=18.8)
db.save_utr_player_profile("UTR1", "Alice Alpha", city="San Diego", state="CA",
                           utr_singles=5.55, utr_doubles=4.8)
apply_utr_ratings(data)
assert abs(r16["sides"][0]["wtn"] - 18.8) < 1e-6, r16["sides"][0]["wtn"]
assert abs(r16["sides"][0]["utr"] - 5.55) < 1e-6, r16["sides"][0]["utr"]
print("  draw WTN/UTR refreshed: PASSED")

import gc
import sqlite3
import time

sqlite3.connect(db.DB_PATH).close()
for _ in range(3):
    try:
        os.remove(db.DB_PATH)
        break
    except PermissionError:
        time.sleep(0.5)
        gc.collect()

print("\n" + "=" * 60)
print("Draws: ALL TESTS PASSED")
print("=" * 60)
