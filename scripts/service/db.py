import sqlite3
import json
import re
import datetime
from scripts.service.config import DB_PATH

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def _column_exists(cursor, table, column):
    cols = [r[1] for r in cursor.execute(f"PRAGMA table_info({table})")]
    return column in cols

def _table_exists(cursor, name):
    row = cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None

def init_db():
    with get_connection() as conn:
        cursor = conn.cursor()

        # Migration: rename old table names to new names
        old_new = [
            ("usta_cache", "usta_player_profiles"),
            ("utr_cache", "utr_player_profiles"),
            ("usta_rankings", "usta_player_rankings"),
        ]
        for old, new in old_new:
            if _table_exists(cursor, old) and not _table_exists(cursor, new):
                cursor.execute(f"ALTER TABLE {old} RENAME TO {new}")

        # Create usta_player_profiles (if not exists from rename)
        if not _table_exists(cursor, "usta_player_profiles"):
            cursor.execute("""
                CREATE TABLE usta_player_profiles (
                    usta_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    city TEXT,
                    state TEXT,
                    wtn_singles REAL,
                    wtn_doubles REAL,
                    usta_ranking INTEGER,
                    section TEXT,
                    district TEXT,
                    gender TEXT,
                    age_category TEXT,
                    ball_color TEXT,
                    competition_level TEXT,
                    itf_tennis_id TEXT,
                    nationality TEXT,
                    wtn_singles_confidence INTEGER,
                    wtn_singles_date TEXT,
                    wtn_doubles_confidence INTEGER,
                    wtn_doubles_date TEXT,
                    ranking_json TEXT,
                    last_updated TEXT NOT NULL
                )
            """)
        else:
            # Add ranking_json column if missing (migration)
            if not _column_exists(cursor, "usta_player_profiles", "ranking_json"):
                cursor.execute("ALTER TABLE usta_player_profiles ADD COLUMN ranking_json TEXT")

        # Create usta_player_rankings (legacy, populated from ranking_json)
        if not _table_exists(cursor, "usta_player_rankings"):
            cursor.execute("""
                CREATE TABLE usta_player_rankings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    usta_id TEXT NOT NULL,
                    display_label TEXT,
                    age_restriction TEXT,
                    list_type TEXT,
                    match_format TEXT,
                    rank_list_gender TEXT,
                    rank_national INTEGER,
                    rank_section INTEGER,
                    rank_district INTEGER,
                    points INTEGER,
                    points_singles INTEGER,
                    points_doubles INTEGER,
                    points_bonus INTEGER,
                    wins INTEGER,
                    losses INTEGER,
                    trend_direction TEXT,
                    publish_date TEXT,
                    last_updated TEXT NOT NULL,
                    FOREIGN KEY (usta_id) REFERENCES usta_player_profiles(usta_id)
                )
            """)

        # Create utr_player_profiles
        if not _table_exists(cursor, "utr_player_profiles"):
            cursor.execute("""
                CREATE TABLE utr_player_profiles (
                    utr_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    city TEXT,
                    state TEXT,
                    utr_singles REAL,
                    utr_doubles REAL,
                    last_updated TEXT NOT NULL
                )
            """)

        # Create history tables
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS usta_player_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usta_id TEXT NOT NULL,
                snapshot_date TEXT NOT NULL,
                profile_json TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS utr_player_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                utr_id TEXT NOT NULL,
                snapshot_date TEXT NOT NULL,
                profile_json TEXT NOT NULL
            )
        """)

        # player_mappings (unchanged)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS player_mappings (
                usta_id TEXT PRIMARY KEY,
                utr_id TEXT,
                match_method TEXT,
                confidence REAL,
                last_updated TEXT NOT NULL
            )
        """)

        # Checked events/rosters (for "previously checked" + new-player detection)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS checked_events (
                event_key TEXT PRIMARY KEY,
                tournament_id TEXT NOT NULL,
                event_id TEXT,
                tournament_name TEXT,
                event_label TEXT,
                level TEXT,
                event_date TEXT,
                division_json TEXT,
                last_checked TEXT NOT NULL,
                player_count INTEGER,
                roster_json TEXT,
                report_path TEXT,
                result_meta_json TEXT
            )
        """)
        if not _column_exists(cursor, "checked_events", "event_date"):
            cursor.execute("ALTER TABLE checked_events ADD COLUMN event_date TEXT")
        if not _column_exists(cursor, "checked_events", "report_path"):
            cursor.execute("ALTER TABLE checked_events ADD COLUMN report_path TEXT")
        if not _column_exists(cursor, "checked_events", "result_meta_json"):
            cursor.execute("ALTER TABLE checked_events ADD COLUMN result_meta_json TEXT")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS event_draws (
                tournament_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                draw_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (tournament_id, event_id)
            )
        """)

        conn.commit()


# ── USTA player profiles ──

def save_usta_player_profile(usta_id, name, city=None, state=None, section=None, district=None,
                             gender=None, age_category=None, ball_color=None, competition_level=None,
                             itf_tennis_id=None, nationality=None,
                             wtn_singles=None, wtn_singles_confidence=None, wtn_singles_date=None,
                             wtn_doubles=None, wtn_doubles_confidence=None, wtn_doubles_date=None,
                             rankings=None):
    now = datetime.datetime.now().isoformat()
    ranking_json = json.dumps(rankings) if rankings else None
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO usta_player_profiles (
                usta_id, name, city, state, section, district,
                gender, age_category, ball_color, competition_level,
                itf_tennis_id, nationality,
                wtn_singles, wtn_singles_confidence, wtn_singles_date,
                wtn_doubles, wtn_doubles_confidence, wtn_doubles_date,
                ranking_json, last_updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(usta_id) DO UPDATE SET
                name=excluded.name, city=excluded.city, state=excluded.state,
                section=excluded.section, district=excluded.district,
                gender=excluded.gender, age_category=excluded.age_category,
                ball_color=excluded.ball_color, competition_level=excluded.competition_level,
                itf_tennis_id=excluded.itf_tennis_id, nationality=excluded.nationality,
                wtn_singles=excluded.wtn_singles,
                wtn_singles_confidence=excluded.wtn_singles_confidence,
                wtn_singles_date=excluded.wtn_singles_date,
                wtn_doubles=excluded.wtn_doubles,
                wtn_doubles_confidence=excluded.wtn_doubles_confidence,
                wtn_doubles_date=excluded.wtn_doubles_date,
                ranking_json=COALESCE(excluded.ranking_json, ranking_json),
                last_updated=excluded.last_updated
        """, (usta_id, name, city, state, section, district,
              gender, age_category, ball_color, competition_level,
              itf_tennis_id, nationality,
              wtn_singles, wtn_singles_confidence, wtn_singles_date,
              wtn_doubles, wtn_doubles_confidence, wtn_doubles_date,
              ranking_json, now))

        # Also populate legacy player_rankings table. An empty fetch must not
        # erase previously cached ranking lists.
        if rankings:
            conn.execute("DELETE FROM usta_player_rankings WHERE usta_id = ?", (usta_id,))
            for r in rankings:
                if not r.get("display_label"):
                    continue
                conn.execute("""
                    INSERT INTO usta_player_rankings (
                        usta_id, display_label, age_restriction, list_type, match_format,
                        rank_list_gender, rank_national, rank_section, rank_district,
                        points, points_singles, points_doubles, points_bonus,
                        wins, losses, trend_direction, publish_date, last_updated
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    usta_id,
                    r.get("display_label"),
                    r.get("age_restriction"),
                    r.get("list_type"),
                    r.get("match_format"),
                    r.get("rank_list_gender"),
                    r.get("rank_national"),
                    r.get("rank_section"),
                    r.get("rank_district"),
                    r.get("points"),
                    r.get("points_singles"),
                    r.get("points_doubles"),
                    r.get("points_bonus"),
                    r.get("wins"),
                    r.get("losses"),
                    r.get("trend_direction"),
                    r.get("publish_date"),
                    now
                ))
        conn.commit()


def get_usta_player_profile(usta_id):
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM usta_player_profiles WHERE usta_id = ?", (usta_id,)).fetchone()
        if row:
            d = dict(row)
            if d.get("ranking_json"):
                d["rankings"] = json.loads(d["ranking_json"])
            return d
        return None


def get_usta_rankings(usta_id):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM usta_player_rankings WHERE usta_id = ? ORDER BY age_restriction, list_type",
            (usta_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def save_usta_player_history(usta_id, profile_data: dict):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO usta_player_history (usta_id, snapshot_date, profile_json) VALUES (?, ?, ?)",
            (usta_id, now, json.dumps(profile_data, default=str))
        )
        conn.commit()


# ── UTR player profiles ──

def save_utr_player_profile(utr_id, name, city=None, state=None, utr_singles=None, utr_doubles=None):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO utr_player_profiles (utr_id, name, city, state, utr_singles, utr_doubles, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(utr_id) DO UPDATE SET
                name=excluded.name, city=excluded.city, state=excluded.state,
                utr_singles=CASE
                    WHEN excluded.utr_singles IS NOT NULL
                         AND excluded.utr_singles = ROUND(excluded.utr_singles)
                         AND utr_singles IS NOT NULL
                         AND utr_singles != ROUND(utr_singles)
                    THEN utr_singles
                    ELSE COALESCE(excluded.utr_singles, utr_singles)
                END,
                utr_doubles=CASE
                    WHEN excluded.utr_doubles IS NOT NULL
                         AND excluded.utr_doubles = ROUND(excluded.utr_doubles)
                         AND utr_doubles IS NOT NULL
                         AND utr_doubles != ROUND(utr_doubles)
                    THEN utr_doubles
                    ELSE COALESCE(excluded.utr_doubles, utr_doubles)
                END,
                last_updated=excluded.last_updated
        """, (utr_id, name, city, state, utr_singles, utr_doubles, now))
        conn.commit()


def get_utr_player_profile(utr_id):
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM utr_player_profiles WHERE utr_id = ?", (utr_id,)).fetchone()
        return dict(row) if row else None


def save_utr_player_history(utr_id, profile_data: dict):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO utr_player_history (utr_id, snapshot_date, profile_json) VALUES (?, ?, ?)",
            (utr_id, now, json.dumps(profile_data, default=str))
        )
        conn.commit()


# ── Legacy aliases for backward compatibility ──
save_usta_cache = save_usta_player_profile
get_usta_cache = get_usta_player_profile
save_utr_cache = save_utr_player_profile
get_utr_cache = get_utr_player_profile
save_rankings = lambda usta_id, rankings: None  # no-op, rankings stored in profile JSON


# ── Mappings ──

def save_mapping(usta_id, utr_id, match_method="manual", confidence=1.0):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO player_mappings (usta_id, utr_id, match_method, confidence, last_updated)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(usta_id) DO UPDATE SET
                utr_id=excluded.utr_id, match_method=excluded.match_method,
                confidence=excluded.confidence, last_updated=excluded.last_updated
        """, (usta_id, utr_id, match_method, confidence, now))
        conn.commit()


def get_mapping(usta_id):
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM player_mappings WHERE usta_id = ?", (usta_id,)).fetchone()
        return dict(row) if row else None


def delete_mapping(usta_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM player_mappings WHERE usta_id = ?", (usta_id,))
        conn.commit()


def get_all_cache(table_name):
    with get_connection() as conn:
        rows = conn.execute(f"SELECT * FROM {table_name}").fetchall()
        return [dict(r) for r in rows]


def count_mappings() -> int:
    with get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM player_mappings").fetchone()[0]


def get_all_mappings() -> list:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM player_mappings").fetchall()
        return [dict(r) for r in rows]


def reset_all():
    """Delete every row from every table. Intended for scratch/bootstrap DBs only."""
    tables = (
        "checked_events",
        "event_draws",
        "player_mappings",
        "usta_player_rankings",
        "usta_player_history",
        "usta_player_profiles",
        "utr_player_history",
        "utr_player_profiles",
    )
    with get_connection() as conn:
        for t in tables:
            conn.execute(f"DELETE FROM {t}")
        conn.commit()


# ── Checked events / rosters ──

def normalize_event_label(label):
    """Normalize an event label for matching (ignore Singles/Doubles/Team prefixes)."""
    s = (label or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    words = [w for w in s.split() if w not in ("singles", "doubles", "team")]
    return " ".join(words)


def delete_checked_event(event_key):
    with get_connection() as conn:
        conn.execute("DELETE FROM checked_events WHERE event_key = ?", (event_key,))
        conn.commit()


def _canonical_tournament_id(tournament_id):
    return str(tournament_id or "").strip().upper()


def _canonical_event_key(event_key, tournament_id):
    """Normalize the tournament-id prefix of a division-style key."""
    key = str(event_key or "")
    old = str(tournament_id or "")
    if old and key.upper().startswith(old.upper()):
        return _canonical_tournament_id(old) + key[len(old):]
    return key


def save_checked_event(event_key, tournament_id, event_id, tournament_name,
                       event_label, level, division, roster, event_date=None,
                       checked_at=None, report_path=None, result_meta=None):
    """Upsert a checked event, one row per (tournament, normalized event label)."""
    now = checked_at or datetime.datetime.now().isoformat()
    tid = _canonical_tournament_id(tournament_id)
    eid = str(event_id) if event_id else None

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM checked_events WHERE UPPER(tournament_id) = ?", (tid,)
        ).fetchall()

    target = normalize_event_label(event_label)
    group = [r for r in rows if normalize_event_label(r["event_label"]) == target]

    merged_eid = eid or next((r["event_id"] for r in group if r["event_id"]), None)

    merged_division = division or {}
    if not merged_division:
        for r in group:
            try:
                d = json.loads(r["division_json"] or "{}")
            except Exception:
                d = {}
            if d:
                merged_division = d
                break

    merged_level = level or next((r["level"] for r in group if r["level"]), None)
    merged_date = event_date or next(
        (r["event_date"] for r in group if r["event_date"]), None)
    merged_name = tournament_name or next(
        (r["tournament_name"] for r in group if r["tournament_name"]), None)
    merged_label = event_label or next(
        (r["event_label"] for r in group if r["event_label"]), None)
    merged_report = report_path or next(
        (r["report_path"] for r in group if r["report_path"]), None)
    merged_meta = result_meta
    if not merged_meta:
        for r in group:
            try:
                m = json.loads(r["result_meta_json"] or "{}")
            except Exception:
                m = {}
            if m:
                merged_meta = m
                break

    if merged_eid:
        canonical_key = f"{tid}:{merged_eid}"
    elif group:
        canonical_key = group[0]["event_key"]
    else:
        canonical_key = _canonical_event_key(event_key, tournament_id)

    division_json = json.dumps(merged_division or {})
    roster_json = json.dumps(roster or [])
    result_meta_json = json.dumps(merged_meta) if merged_meta else None

    with get_connection() as conn:
        for r in group:
            conn.execute("DELETE FROM checked_events WHERE event_key = ?",
                         (r["event_key"],))
        conn.execute("DELETE FROM checked_events WHERE event_key = ?",
                     (canonical_key,))
        conn.execute("""
            INSERT INTO checked_events (
                event_key, tournament_id, event_id, tournament_name, event_label,
                level, event_date, division_json, last_checked, player_count,
                roster_json, report_path, result_meta_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (canonical_key, tid, merged_eid, merged_name, merged_label,
              merged_level, merged_date, division_json, now,
              len(roster or []), roster_json, merged_report, result_meta_json))
        conn.commit()


def dedupe_checked_events():
    """Collapse duplicate history rows by (tournament id, normalized event label)."""
    rows = get_checked_events()
    groups = {}
    for r in rows:
        key = (_canonical_tournament_id(r.get("tournament_id")),
               normalize_event_label(r.get("event_label")))
        groups.setdefault(key, []).append(r)

    removed = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        keep = max(group, key=lambda r: r.get("last_checked") or "")
        merged_division = next(
            (r.get("division") for r in group if r.get("division")), {})
        merged_level = next((r.get("level") for r in group if r.get("level")), None)
        merged_date = next(
            (r.get("event_date") for r in group if r.get("event_date")), None)
        merged_name = next(
            (r.get("tournament_name") for r in group if r.get("tournament_name")), None)
        save_checked_event(
            keep.get("event_key"), keep.get("tournament_id"), keep.get("event_id"),
            merged_name, keep.get("event_label"), merged_level, merged_division,
            keep.get("roster") or [], event_date=merged_date,
            checked_at=keep.get("last_checked"),
        )
        removed += len(group) - 1
    return removed


def _checked_row_to_dict(row):
    d = dict(row)
    try:
        d["division"] = json.loads(d.pop("division_json") or "{}")
    except Exception:
        d["division"] = {}
    try:
        d["roster"] = json.loads(d.pop("roster_json") or "[]")
    except Exception:
        d["roster"] = []
    try:
        d["result_meta"] = json.loads(d.pop("result_meta_json") or "{}")
    except Exception:
        d["result_meta"] = {}
    return d


def get_checked_event(event_key):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM checked_events WHERE event_key = ?", (event_key,)
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM checked_events WHERE UPPER(event_key) = UPPER(?)",
                (event_key,)
            ).fetchone()
    return _checked_row_to_dict(row) if row else None


def get_checked_event_for_label(tournament_id, event_label):
    """Find a checked event for a tournament by normalized event label."""
    target = normalize_event_label(event_label)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM checked_events WHERE UPPER(tournament_id) = UPPER(?)",
            (tournament_id,)
        ).fetchall()
    for row in rows:
        if normalize_event_label(row["event_label"]) == target:
            return _checked_row_to_dict(row)
    return None


def get_checked_events():
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM checked_events ORDER BY last_checked DESC"
        ).fetchall()
    return [_checked_row_to_dict(r) for r in rows]


def save_event_draw(tournament_id, event_id, draw_data):
    tid = _canonical_tournament_id(tournament_id)
    eid = str(event_id)
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO event_draws (tournament_id, event_id, draw_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tournament_id, event_id) DO UPDATE SET
                draw_json=excluded.draw_json, updated_at=excluded.updated_at
        """, (tid, eid, json.dumps(draw_data, default=str), now))
        conn.commit()
    return now


def get_event_draw(tournament_id, event_id):
    tid = _canonical_tournament_id(tournament_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM event_draws WHERE tournament_id=? AND event_id=?",
            (tid, str(event_id)),
        ).fetchone()
    if not row:
        return None
    try:
        draw = json.loads(row["draw_json"])
    except Exception:
        return None
    return {"draw": draw, "updated_at": row["updated_at"]}


init_db()
