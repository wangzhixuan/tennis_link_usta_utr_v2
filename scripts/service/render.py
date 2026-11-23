"""Streamlit-free HTML rendering helpers (unit-testable)."""
import datetime
import html
import math
import re

import pandas as pd


# Distinct, dark-enough colors for white text
LEVEL_COLORS = {
    1: "#5e35b1",  # deep purple
    2: "#8e24aa",  # purple
    3: "#c2185b",  # pink
    4: "#d84315",  # orange-red
    5: "#a66b00",  # dark amber
    6: "#2e7d32",  # green
    7: "#1565c0",  # blue
}
UNKNOWN_LEVEL_COLOR = "#607d8b"


def format_duration(seconds):
    """Format a number of seconds as 'X min Y sec'."""
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        total = 0
    minutes, secs = divmod(total, 60)
    return f"{minutes} min {secs} sec"


def order_checked_events(events, include_past=False, today=None):
    """
    Order checked events by tournament date: upcoming first (soonest first), then
    past events (most recent first) when include_past is True. Defaults to future only.
    """
    today = today or datetime.date.today()

    def event_day(e):
        raw = (e.get("event_date") or "")[:10]
        try:
            return datetime.date.fromisoformat(raw)
        except (TypeError, ValueError):
            return None

    future = [e for e in events if event_day(e) is None or event_day(e) >= today]
    future.sort(key=lambda e: (event_day(e) is None,
                               event_day(e) or datetime.date.max,
                               e.get("last_checked") or ""))
    if not include_past:
        return future

    past = [e for e in events if event_day(e) is not None and event_day(e) < today]
    past.sort(key=event_day, reverse=True)
    return future + past


def checked_event_label(event):
    """Compact history label for one checked event (no type prefix)."""
    day = (event.get("event_date") or "no date")[:10]
    checked = (event.get("last_checked") or "")[:10]
    name = event.get("tournament_name") or event.get("tournament_id")
    label = event.get("event_label") or event.get("event_id")
    return (f"{day} · {name} — {label} "
            f"(checked {checked}, {event.get('player_count')} players)")


def ranking_selection_mode(player_selection):
    """'desc' for top-down by ranking, 'asc' for bottom-up, else None."""
    s = (player_selection or "").lower().replace("_", " ").replace("-", " ")
    s = " ".join(s.split())
    if "top down" in s and "ranking" in s:
        return "desc"
    if "bottom up" in s and "ranking" in s:
        return "asc"
    return None


def split_withdrawn(df):
    """Return (non-withdrawn rows, withdrawn count). No Status column treats all as active."""
    if "Status" not in df.columns:
        return df, 0
    mask = df["Status"].astype(str).str.strip().str.lower() == "withdrawn"
    return df[~mask].copy(), int(mask.sum())


def selected_by_ranking(df, ranking_label, player_selection, draw_limit):
    """Players provisionally selected by ranking points (top/bottom N)."""
    mode = ranking_selection_mode(player_selection)
    try:
        limit = int(draw_limit) if draw_limit is not None else 0
    except (TypeError, ValueError):
        limit = 0
    if (not mode or limit <= 0 or ranking_label not in df.columns
            or "USTA ID" not in df.columns):
        return set(), mode, limit

    pts = pd.to_numeric(df[ranking_label], errors="coerce")
    ranked = df[pts.notna()].copy()
    ranked["_pts"] = pts[pts.notna()]
    ranked = ranked.sort_values("_pts", ascending=(mode == "asc"), kind="mergesort")
    count = min(limit, len(ranked))
    ids = {str(x) for x in ranked.iloc[:count]["USTA ID"]}
    return ids, mode, limit


def selection_cutoff(df, ranking_label, player_selection, draw_limit,
                     sort_choice=None, ascending=None):
    """
    Return (cutoff_ids, cutoff_after, cutoff_count, draw_limit).

    cutoff_ids are the provisionally selected players (top N by ranking points for
    top-down, bottom N for bottom-up). cutoff_after is set only when the current
    display sort matches the selection order, so the line can be placed after N rows.
    """
    ids, mode, limit = selected_by_ranking(
        df, ranking_label, player_selection, draw_limit)
    count = len(ids)
    if count <= 0 or count >= len(df):
        return set(), None, count, limit

    cutoff_after = None
    if (sort_choice == ranking_label and ascending is not None
            and ascending == (mode == "asc")):
        cutoff_after = count
    return ids, cutoff_after, count, limit


def flight_assignments(df, selected_ids, flight_count=3, exclude_withdrawn=True):
    """
    Split selected players into flights by WTN ascending (lowest WTN = Flight 1).
    Withdrawn players are excluded (no flight color). When the count isn't divisible
    by the flight count, higher flights get the extra.
    Returns ({usta_id: flight_number}, [sizes...]).
    """
    if not selected_ids or "USTA ID" not in df.columns:
        return {}, []
    try:
        flight_count = max(1, int(flight_count))
    except (TypeError, ValueError):
        flight_count = 3

    selected = df[df["USTA ID"].astype(str).isin(selected_ids)].copy()
    selected = selected.drop_duplicates("USTA ID", keep="first")
    if exclude_withdrawn and "Status" in selected.columns:
        status = selected["Status"].astype(str).str.strip().str.lower()
        selected = selected[status != "withdrawn"]
    if "WTN" in selected.columns:
        selected["_wtn"] = pd.to_numeric(selected["WTN"], errors="coerce")
        selected = selected.sort_values("_wtn", ascending=True,
                                        na_position="last", kind="mergesort")

    base, rem = divmod(len(selected), flight_count)
    sizes = [base + (1 if i < rem else 0) for i in range(flight_count)]
    out = {}
    start = 0
    for flight, size in enumerate(sizes, start=1):
        for uid in selected.iloc[start:start + size]["USTA ID"].astype(str):
            out[uid] = flight
        start += size
    return out, sizes


def level_color(level_name):
    """Return a distinct color for a USTA level name (Open/Closed share the number)."""
    m = re.search(r"level\s*(\d+)", level_name or "", re.I)
    if m:
        return LEVEL_COLORS.get(int(m.group(1)), UNKNOWN_LEVEL_COLOR)
    return UNKNOWN_LEVEL_COLOR


def distance_color(distance, reference_miles=100.0):
    """
    Green -> red color based on log(distance), clamped to a reference distance.

    The closer the tournament, the greener (hue 120°); farther is redder (hue 0°).
    """
    if distance is None:
        return "#9e9e9e"
    try:
        d = max(0.0, float(distance))
    except (TypeError, ValueError):
        return "#9e9e9e"
    denom = math.log1p(max(1.0, float(reference_miles)))
    t = max(0.0, min(1.0, math.log1p(d) / denom))
    hue = 120.0 * (1.0 - t)
    return f"hsl({hue:.0f}, 70%, 38%)"


def tournament_header_html(tournament, date_range_text):
    """Colored, always-visible tournament header (date • level chip • distance chip • name)."""
    level = tournament.get("level") or ""
    dist = tournament.get("distance")
    dist_text = f"{float(dist):.1f} mi" if dist is not None else ""
    lc = level_color(level)
    dc = distance_color(dist)
    return (
        "<div style='display:flex;align-items:center;gap:8px;flex-wrap:wrap;"
        "margin:6px 0 2px 0;'>"
        f"<span style='font-weight:600'>{html.escape(date_range_text)}</span>"
        f"<span style='background:{lc};color:#fff;padding:1px 8px;border-radius:10px;"
        f"font-size:12px;white-space:nowrap'>{html.escape(level)}</span>"
        f"<span style='background:{dc};color:#fff;padding:1px 8px;border-radius:10px;"
        f"font-size:12px;white-space:nowrap'>{html.escape(dist_text)}</span>"
        f"<span style='font-size:15px'>{html.escape(str(tournament.get('name') or ''))}</span>"
        "</div>"
    )


def short_ranking_label(division):
    """
    Compact ranking column header (<=10 chars), e.g. 'G14 Rank', 'B18 Rank'.

    Handles Boys/Girls and any age, with or without a 'U' prefix:
      "Girls U12" -> "G12 Rank", "Boys' 18" -> "B18 Rank", "U14" -> "U14 Rank".
    """
    if not division:
        return None
    parts = str(division).replace("'", " ").split()
    gender = None
    age = None
    for p in parts:
        pl = p.lower()
        if pl in ("girls", "girl"):
            gender = "G"
        elif pl in ("boys", "boy"):
            gender = "B"
        elif pl.startswith("u") and pl[1:].isdigit():
            age = pl[1:]
        elif pl.isdigit():
            age = pl
    if gender and age:
        return f"{gender}{age} Rank"
    if gender:
        return f"{gender} Rank"
    if age:
        return f"U{age} Rank"
    return None


def build_results_html(display_df, col_order, ranking_label,
                       cutoff_ids=None, cutoff_after=None, flight_ids=None,
                       dark=False):
    """
    Build a static HTML results table with a pinned (position: sticky) '#' column.

    Because the table is static, sorting is done server-side; the '#' column is always
    numbered 1..N in the current display order and stays pinned when scrolling.
    cutoff_ids/after mark the provisional selection cutoff (draw limit). flight_ids
    maps selected players to flight numbers; missing ids are shown outside the cutoff.
    dark=True uses dark-mode row/header colors.
    """
    headers = {
        "#": "#",
        "Player Name": "Player Name",
        "New": "New",
        "Status": "Status",
        "Gender": "Gender",
        "WTN": "WTN",
        ranking_label: ranking_label,
        "Profile Updated": "Profiled",
        "UTR": "UTR Rtng",
        "UTR Updated": "UTR Profiled",
        "Hometown": "Hometown",
        "USTA Profile": "USTA",
        "UTR Profile": "UTR",
    }

    def cell_text(col, val):
        if val is None:
            return ""
        try:
            if pd.isna(val):
                return ""
        except (TypeError, ValueError):
            pass
        if col in ("WTN", "UTR"):
            try:
                return f"{float(val):.2f}" if col == "UTR" else f"{float(val):.1f}"
            except (TypeError, ValueError):
                return str(val)
        if col in ("USTA ID", "UTR ID", "#", "Player Name", "Hometown",
                   "Status", "Gender", "Profile Updated", "UTR Updated"):
            return str(val)
        try:
            f = float(val)
            return f"{int(f)}" if f.is_integer() else f"{f:g}"
        except (TypeError, ValueError):
            return str(val)

    head = "".join(f"<th>{html.escape(headers.get(c, c))}</th>" for c in col_order)
    cutoff_ids = {str(x) for x in (cutoff_ids or set())}
    flight_ids = {str(k): v for k, v in (flight_ids or {}).items()}
    body = []
    for idx, (_, row) in enumerate(display_df.iterrows()):
        is_new = str(row.get("New") or "").strip().lower() not in ("", "nan", "none")
        in_cutoff = str(row.get("USTA ID")) in cutoff_ids
        flight = flight_ids.get(str(row.get("USTA ID")))
        classes = []
        if is_new:
            classes.append("tl-new-row")
        if in_cutoff:
            classes.append("tl-above-cutoff")
        if cutoff_after is not None and idx == cutoff_after - 1:
            classes.append("tl-cutoff-edge")
        if flight in (1, 2, 3):
            classes.append(f"tl-flight-{flight}")
        elif flight_ids:
            classes.append("tl-outside-cutoff")
        cells = []
        for c in col_order:
            v = row.get(c)
            if c == "New":
                badge = "<span class='tl-new-badge'>NEW</span>" if is_new else ""
                cells.append(f"<td>{badge}</td>")
            elif c == "USTA Profile" and v:
                cells.append(f"<td><a href='{html.escape(str(v))}' target='_blank'>USTA</a></td>")
            elif c == "UTR Profile" and v:
                cells.append(f"<td><a href='{html.escape(str(v))}' target='_blank'>UTR</a></td>")
            else:
                cls = " class='tl-rank'" if c == "#" else ""
                cells.append(f"<td{cls}>{html.escape(cell_text(c, v))}</td>")
        tr_cls = f" class='{' '.join(classes)}'" if classes else ""
        body.append(f"<tr{tr_cls}>" + "".join(cells) + "</tr>")

    style = """
    <style>
    .tl-wrap {
        --tl-border:#e3e3e8;
        --tl-row-border:#eee;
        --tl-text:#1f1f1f;
        --tl-header-bg:#f6f6f8;
        --tl-rank-bg:#fff;
        --tl-rank-color:#555;
        --tl-hover-bg:#fafafa;
        --tl-cutoff-bg:#eef6ff;
        --tl-cutoff-edge:#1a73e8;
        --tl-new-bg:#eefaf0;
        --tl-flight1-bg:#e8f0fe;
        --tl-flight2-bg:#e6f4ea;
        --tl-flight3-bg:#fff4e5;
        --tl-outside-bg:#f1f3f4;
        --tl-outside-color:#777;
        --tl-link:#1a73e8;
        --tl-badge-bg:#137333;
        --tl-badge-color:#fff;
    }
    .tl-wrap.tl-dark {
        --tl-border:#3a3a45;
        --tl-row-border:#33333d;
        --tl-text:#e6e6eb;
        --tl-header-bg:#262730;
        --tl-rank-bg:#1a1a22;
        --tl-rank-color:#d5d5dd;
        --tl-hover-bg:#1c1c26;
        --tl-cutoff-bg:#16263d;
        --tl-cutoff-edge:#8ab4f8;
        --tl-new-bg:#173322;
        --tl-flight1-bg:#16263d;
        --tl-flight2-bg:#173322;
        --tl-flight3-bg:#3a2c16;
        --tl-outside-bg:#202027;
        --tl-outside-color:#9aa0a6;
        --tl-link:#8ab4f8;
        --tl-badge-bg:#2e7d32;
        --tl-badge-color:#fff;
    }
    .tl-wrap { overflow:auto; max-height:70vh; border:1px solid var(--tl-border); border-radius:8px; color:var(--tl-text); }
    table.tl-table { border-collapse:separate; border-spacing:0; width:100%; font-size:13px; }
    .tl-table th, .tl-table td { padding:6px 10px; border-bottom:1px solid var(--tl-row-border); white-space:nowrap; text-align:left; }
    .tl-table thead th { position:sticky; top:0; background:var(--tl-header-bg); z-index:2; }
    .tl-table td.tl-rank, .tl-table th:first-child {
        position:sticky; left:0; background:var(--tl-rank-bg); z-index:3; font-weight:600; color:var(--tl-rank-color);
        border-right:1px solid var(--tl-border);
    }
    .tl-table thead th:first-child { z-index:4; background:var(--tl-header-bg); }
    .tl-table tbody tr:hover td { background:var(--tl-hover-bg); }
    .tl-table tbody tr:hover td.tl-rank { background:var(--tl-hover-bg); }
    .tl-table tbody tr.tl-above-cutoff td { background:var(--tl-cutoff-bg); }
    .tl-table tbody tr.tl-above-cutoff td.tl-rank { background:var(--tl-cutoff-bg); }
    .tl-table tbody tr.tl-cutoff-edge td { border-bottom:2px dashed var(--tl-cutoff-edge); }
    .tl-table tbody tr.tl-new-row td { background:var(--tl-new-bg); }
    .tl-table tbody tr.tl-new-row td.tl-rank { background:var(--tl-new-bg); }
    .tl-table tbody tr.tl-flight-1 td { background:var(--tl-flight1-bg); }
    .tl-table tbody tr.tl-flight-1 td.tl-rank { background:var(--tl-flight1-bg); }
    .tl-table tbody tr.tl-flight-2 td { background:var(--tl-flight2-bg); }
    .tl-table tbody tr.tl-flight-2 td.tl-rank { background:var(--tl-flight2-bg); }
    .tl-table tbody tr.tl-flight-3 td { background:var(--tl-flight3-bg); }
    .tl-table tbody tr.tl-flight-3 td.tl-rank { background:var(--tl-flight3-bg); }
    .tl-table tbody tr.tl-outside-cutoff td { background:var(--tl-outside-bg); color:var(--tl-outside-color); }
    .tl-table tbody tr.tl-outside-cutoff td.tl-rank { background:var(--tl-outside-bg); }
    .tl-new-badge { background:var(--tl-badge-bg); color:var(--tl-badge-color); padding:1px 6px;
        border-radius:8px; font-size:11px; font-weight:700; letter-spacing:0.3px; }
    .tl-table a { color:var(--tl-link); text-decoration:none; }
    </style>
    """
    wrapper_cls = "tl-wrap tl-dark" if dark else "tl-wrap"
    return (
        style
        + f"<div class='{wrapper_cls}'><table class='tl-table'><thead><tr>"
        + head
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )
