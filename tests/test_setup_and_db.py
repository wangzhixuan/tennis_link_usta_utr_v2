import os
import sys
import json
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Setup & Database: verify imports, config, and database
print("=" * 60)
print("Setup & Database: config + schema/CRUD")
print("=" * 60)

# 1. Verify config loads
print("\n[1/4] Testing config...")
from scripts.service import config
assert config.BASE_DIR.exists(), "BASE_DIR should exist"
assert config.DB_PATH.endswith(".db"), "DB_PATH should be a .db file"
print(f"  BASE_DIR:  {config.BASE_DIR}")
print(f"  DB_PATH:   {config.DB_PATH}")
print(f"  HEADLESS:  {config.HEADLESS}")
print("  PASSED")

# 2. Verify DB module imports and table creation
print("\n[2/4] Testing database initialization...")
from scripts.service.db import get_connection, init_db, save_usta_player_profile, get_usta_player_profile, save_utr_player_profile, get_utr_player_profile, save_mapping, get_mapping

# Use a temporary database for testing
from scripts.service import db
original_db_path = db.DB_PATH
db.DB_PATH = os.path.join(tempfile.gettempdir(), "tennislink_test.db")

# Re-init with test DB
db.init_db()
db.reset_all()

with db.get_connection() as conn:
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    table_names = [t[0] for t in tables]
    print(f"  Tables created: {table_names}")
    assert "usta_player_profiles" in table_names, "usta_player_profiles table should exist"
    assert "utr_player_profiles" in table_names, "utr_player_profiles table should exist"
    assert "player_mappings" in table_names, "player_mappings table should exist"
print("  PASSED")

# 3. Test CRUD on usta_player_profiles

save_usta_player_profile("TEST001", "John Doe", city="Austin", state="TX",
                         wtn_singles=12.5, wtn_doubles=14.2,
                         rankings=[{"display_label": "Boys' 14 National Standings List (combined)", "points": 42}])
row = get_usta_player_profile("TEST001")
import json
assert row["name"] == "John Doe"
assert row["city"] == "Austin"
assert row["state"] == "TX"
assert row["wtn_singles"] == 12.5
assert row["wtn_doubles"] == 14.2
ranking_data = json.loads(row["ranking_json"]) if row["ranking_json"] else []
assert ranking_data[0]["points"] == 42
print("  usta_player_profiles: CREATE + READ = PASSED")

# Test update
save_usta_player_profile("TEST001", "John Doe", city="Dallas", state="TX", wtn_singles=11.0)
row = get_usta_player_profile("TEST001")
assert row["city"] == "Dallas"
assert row["wtn_doubles"] is None
print("  usta_player_profiles: UPDATE = PASSED")

# Empty ranking fetch must not erase cached ranking lists
from scripts.service.db import save_usta_player_profile as _save_profile
_save_profile("RANK_KEEP", "Rank Keep",
              rankings=[{"display_label": "Boys' 12 Test List", "points": 123}])
_save_profile("RANK_KEEP", "Rank Keep", city="Irvine")
row = get_usta_player_profile("RANK_KEEP")
kept = json.loads(row["ranking_json"]) if row["ranking_json"] else []
assert kept and kept[0]["points"] == 123, kept
_save_profile("RANK_KEEP", "Rank Keep", rankings=[])
row = get_usta_player_profile("RANK_KEEP")
kept = json.loads(row["ranking_json"]) if row["ranking_json"] else []
assert kept and kept[0]["points"] == 123, kept
with db.get_connection() as conn:
    legacy = conn.execute(
        "SELECT * FROM usta_player_rankings WHERE usta_id='RANK_KEEP'"
    ).fetchall()
assert len(legacy) == 1
print("  usta_player_profiles: preserve rankings on empty fetch = PASSED")

# Test utr_player_profiles CRUD
save_utr_player_profile("UTR001", "John Doe", city="Austin", state="TX",
                         utr_singles=8.5, utr_doubles=9.0)
row = get_utr_player_profile("UTR001")
assert row["utr_singles"] == 8.5
assert row["utr_doubles"] == 9.0
print("  utr_player_profiles: CRUD = PASSED")

# Rounded UTR fetches must not erase a cached precise rating
save_utr_player_profile("UTR_PREC", "Precise Player", utr_singles=5.19,
                        utr_doubles=4.81)
save_utr_player_profile("UTR_PREC", "Precise Player", utr_singles=5.0,
                        utr_doubles=5.0)
row = get_utr_player_profile("UTR_PREC")
assert row["utr_singles"] == 5.19, row
assert row["utr_doubles"] == 4.81, row
save_utr_player_profile("UTR_PREC", "Precise Player", utr_singles=6.12,
                        utr_doubles=5.03)
row = get_utr_player_profile("UTR_PREC")
assert row["utr_singles"] == 6.12 and row["utr_doubles"] == 5.03, row
print("  utr_player_profiles: preserve precise over rounded = PASSED")

# Test mappings CRUD
save_mapping("TEST001", "UTR001", "test_script", 0.95)
row = get_mapping("TEST001")
assert row["utr_id"] == "UTR001"
assert row["confidence"] == 0.95
assert row["match_method"] == "test_script"
print("  player_mappings: CRUD = PASSED")
print("  PASSED")

# 4. Verify requirements.txt packages are importable
print("\n[4/5] Testing third-party imports...")
import pandas
import openpyxl
import dotenv
import requests
print("  All packages import successfully!")
print("  PASSED")

# 5. Checked-event dedup by (tournament id, normalized event label)
print("\n[5/5] Testing checked-event dedup...")
from scripts.service.db import (save_checked_event, get_checked_events,
                                dedupe_checked_events, save_event_draw,
                                get_event_draw)

div_g14 = {"gender": "GIRLS", "ageCategory": {"todsCode": "U14"}}
r1 = [{"usta_id": "1", "name": "Alice", "status": "Accepted"}]
r2 = r1 + [{"usta_id": "2", "name": "Bob", "status": "Alternate"}]
tid = "AAAAAAAA-1111-2222-3333-444444444444"

# event-level first, then division-level (mixed case) -> one row, event id kept
save_checked_event(f"{tid}:E1", tid, "E1", "Cup", "Singles Girls U14",
                   "Level 6", div_g14, r1, event_date="2026-12-01",
                   checked_at="2026-12-01T10:00:00",
                   report_path="data/tournaments/report.tsv",
                   result_meta={"ranking_label": "G14 Rank"})
save_checked_event(f"{tid.lower()}:division:Singles Girls U14", tid.lower(), None,
                   "Cup", "Singles Girls U14", None, {}, r2,
                   event_date="2026-12-01", checked_at="2026-12-01T11:00:00")
rows = [e for e in get_checked_events() if e["tournament_id"].upper() == tid]
assert len(rows) == 1, rows
assert rows[0]["event_id"] == "E1"
assert rows[0]["player_count"] == 2
assert rows[0]["division"].get("gender") == "GIRLS"
assert rows[0]["report_path"] == "data/tournaments/report.tsv"
assert rows[0]["result_meta"].get("ranking_label") == "G14 Rank"

# division-level first, then event-level -> canonical event key
tid2 = "BBBBBBBB-1111-2222-3333-444444444444"
save_checked_event(f"{tid2}:division:Singles Boys U12", tid2, None,
                   "Cup Two", "Singles Boys U12", None, {}, r1,
                   event_date="2026-12-02", checked_at="2026-12-02T09:00:00")
save_checked_event(f"{tid2}:E2", tid2, "E2", "Cup Two", "Singles Boys U12",
                   "Level 5", {"gender": "BOYS",
                               "ageCategory": {"todsCode": "U12"}},
                   r2, event_date="2026-12-02", checked_at="2026-12-02T10:00:00")
rows = [e for e in get_checked_events() if e["tournament_id"].upper() == tid2]
assert len(rows) == 1, rows
assert rows[0]["event_id"] == "E2"
assert rows[0]["event_key"] == f"{tid2}:E2", rows[0]["event_key"]

# legacy duplicates inserted directly still collapse, keeping the event id
tid3 = "CCCCCCCC-1111-2222-3333-444444444444"
with db.get_connection() as conn:
    conn.execute(
        "INSERT INTO checked_events (event_key, tournament_id, event_id, "
        "tournament_name, event_label, level, event_date, division_json, "
        "last_checked, player_count, roster_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"{tid3.lower()}:E3", tid3.lower(), "E3", "Cup Three",
         "Singles Girls U14", None, "2026-12-03", json.dumps(div_g14),
         "2026-12-03T10:00:00", 1, json.dumps(r1)))
    conn.execute(
        "INSERT INTO checked_events (event_key, tournament_id, event_id, "
        "tournament_name, event_label, level, event_date, division_json, "
        "last_checked, player_count, roster_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"{tid3}:division:Singles Girls U14", tid3, None, "Cup Three",
         "Singles Girls U14", None, "2026-12-03", json.dumps(div_g14),
         "2026-12-03T12:00:00", 2, json.dumps(r2)))
    conn.commit()

removed = dedupe_checked_events()
rows = [e for e in get_checked_events() if e["tournament_id"].upper() == tid3]
assert removed >= 1 and len(rows) == 1, (removed, rows)
assert rows[0]["event_id"] == "E3"
assert rows[0]["player_count"] == 2
print("  PASSED")

save_event_draw(tid, "E1", {"draws": [{"name": "Blue"}]})
cached_draw = get_event_draw(tid, "E1")
assert cached_draw and cached_draw["draw"]["draws"][0]["name"] == "Blue"
assert cached_draw["updated_at"]
print("  event draw cache: PASSED")

# Cleanup test DB - force close all connections
import sqlite3
sqlite3.connect(db.DB_PATH).close()  # Close any lingering connections
for _ in range(3):
    try:
        os.remove(db.DB_PATH)
        break
    except PermissionError:
        import time
        time.sleep(0.5)
        # Force garbage collection
        import gc
        gc.collect()

print("\n" + "=" * 60)
print("Setup & Database: ALL TESTS PASSED")
print("=" * 60)
