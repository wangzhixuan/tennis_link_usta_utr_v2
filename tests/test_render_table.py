import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd

print("=" * 60)
print("Results table rendering: pinned # column")
print("=" * 60)

from scripts.service.render import (
    build_results_html, short_ranking_label, level_color, distance_color,
    tournament_header_html, format_duration, order_checked_events,
    checked_event_label, ranking_selection_mode, selection_cutoff,
    selected_by_ranking, flight_assignments, split_withdrawn,
    format_short_date,
)

# Profile/UTR dates in the results table (MM-DD, blank when absent)
assert format_short_date("2026-11-28T11:01:00.503748") == "11-28"
assert format_short_date("2026-11-28") == "11-28"
assert format_short_date(None) == ""
assert format_short_date("N/A") == ""
assert format_short_date("") == ""
print("  Profile date formatting: PASSED")

rlabel = "Girls' 14 National Standings List (combined)"
df = pd.DataFrame([
    {"#": 1, "Player Name": "Alice <b>Smith</b>", "Status": "Accepted", "Gender": "F",
     "WTN": 22.9, "UTR": 6.8, "UTR ID": "2791433",
     rlabel: 350,
     "USTA Profile": "https://www.usta.com/en/home/play/player-search/profile.html#?uaid=1",
     "UTR Profile": "https://app.utrsports.net/profiles/2791433"},
    {"#": 2, "Player Name": "Bob Jones", "Status": "Withdrawn", "Gender": "M",
     "WTN": 30.0, "UTR": "Unrated", "UTR ID": "5213623",
     rlabel: 120,
     "USTA Profile": "https://www.usta.com/en/home/play/player-search/profile.html#?uaid=2",
     "UTR Profile": "https://app.utrsports.net/profiles/5213623"},
])
order = ["#", "Player Name", "Status", "Gender", "WTN", rlabel, "UTR", "Hometown",
         "USTA Profile", "UTR Profile"]

html = build_results_html(df, order, rlabel)

# Pinned first column + sticky header
assert "position:sticky" in html and "left:0" in html
assert "tl-rank" in html
# # is the first header cell
assert html.index("<th>#</th>") < html.index("<th>Player Name</th>")
# Values formatted
assert "22.90" not in html and "22.9" in html  # WTN 1 decimal
assert "6.80" in html or "6.8" in html
assert "Unrated" in html
# Links rendered
assert "app.utrsports.net/profiles/2791433" in html
assert ">USTA</a>" in html and ">UTR</a>" in html
# HTML escaping
assert "&lt;b&gt;Smith&lt;/b&gt;" in html and "<b>Smith</b>" not in html
print("  PASSED")

# Short ranking column header (<= 10 chars, any gender/age)
assert short_ranking_label("Girls U12") == "G12 Rank"
assert short_ranking_label("Boys 18") == "B18 Rank"
assert short_ranking_label("Singles Girls U14") == "G14 Rank"
assert short_ranking_label("Girls' 14") == "G14 Rank"
assert short_ranking_label("U14") == "U14 Rank"
assert short_ranking_label("Girls' 14 National Standings List (combined)") == "G14 Rank"
assert short_ranking_label("") is None
for d in ["Girls U12", "Boys 18", "Singles Boys U10",
          "Girls' 12 National Standings List (combined)"]:
    label = short_ranking_label(d)
    assert label is not None and len(label) <= 10, f"{d} -> {label} ({len(label)})"
print("  Short ranking label: PASSED")

# Level colors + log-scale distance color
assert level_color("Level 1") != level_color("Level 7")
assert level_color("Level 5 Open") == level_color("Level 5 Closed")
assert level_color("Level 6") == level_color("Level 6") != level_color("Level 4 Open")
assert level_color("Unsanctioned") == "#607d8b"

import re as _re
hue = lambda c: int(_re.search(r"hsl\((\d+)", c).group(1))
assert hue(distance_color(0)) == 120       # green
assert hue(distance_color(100)) == 0       # red
assert 0 < hue(distance_color(10)) < 120   # in between
assert distance_color(None) == "#9e9e9e"
print("  Level/distance colors: PASSED")

# Colored tournament header
header = tournament_header_html(
    {"name": "Seal Beach <Open>", "level": "Level 5 Open", "distance": 12.3},
    "Nov 29, 2026 – Dec 01, 2026",
)
assert "Nov 29, 2026" in header
assert level_color("Level 5 Open") in header
assert distance_color(12.3) in header
assert "&lt;Open&gt;" in header and "<Open>" not in header
print("  Tournament header: PASSED")

assert format_duration(0) == "0 min 0 sec"
assert format_duration(61) == "1 min 1 sec"
assert format_duration(299) == "4 min 59 sec"
print("  Duration format: PASSED")

# New-player column: badge + row highlight
new_df = pd.DataFrame([
    {"#": 1, "Player Name": "Alice", "New": "", "Status": "Accepted"},
    {"#": 2, "Player Name": "Bob", "New": "NEW", "Status": "Accepted"},
])
new_html = build_results_html(new_df, ["#", "Player Name", "New", "Status"], "Rank Pts")
assert "tl-new-badge" in new_html and "tl-new-row" in new_html
assert "<th>New</th>" in new_html
dark_html = build_results_html(new_df, ["#", "Player Name", "New", "Status"],
                               "Rank Pts", dark=True)
assert "tl-wrap tl-dark" in dark_html and "tl-wrap tl-dark" not in new_html
print("  New-player badge/row: PASSED")

# History ordering: future by date asc, past hidden unless requested
import datetime as _dt
today = _dt.date(2026, 11, 14)
events = [
    {"event_date": "2026-11-20", "last_checked": "2026-11-01"},
    {"event_date": "2026-11-15", "last_checked": "2026-11-02"},
    {"event_date": "2026-10-01", "last_checked": "2026-09-30"},
    {"event_date": "2026-12-01", "last_checked": "2026-11-03"},
    {"event_date": None, "last_checked": "2026-11-04"},
]
ordered = order_checked_events(events, include_past=False, today=today)
assert [e["event_date"] for e in ordered] == ["2026-11-15", "2026-11-20", "2026-12-01", None]
ordered_all = order_checked_events(events, include_past=True, today=today)
assert ordered_all[-1]["event_date"] == "2026-10-01"
print("  Checked-event date ordering: PASSED")

# History label: no [Tournament]/[Event] prefix
lbl = checked_event_label({
    "event_date": "2026-11-21", "last_checked": "2026-11-16T15:54:47",
    "tournament_name": "Seal Beach Open", "event_label": "Singles Girls U14",
    "player_count": 62,
})
assert not lbl.startswith("["), lbl
assert "Seal Beach Open" in lbl and "Singles Girls U14" in lbl and "62 players" in lbl
print("  Checked-event label has no type prefix: PASSED")

# Selection cutoff: top-down = descending, bottom-up = ascending
assert ranking_selection_mode("Top-down by ranking") == "desc"
assert ranking_selection_mode("bottom_up_by_ranking") == "asc"
assert ranking_selection_mode("Top-down by WTN") is None
assert ranking_selection_mode("First come first served") is None

cut_df = pd.DataFrame([
    {"#": 1, "Player Name": "A", "USTA ID": "1", "G14 Rank": 10},
    {"#": 2, "Player Name": "B", "USTA ID": "2", "G14 Rank": 30},
    {"#": 3, "Player Name": "C", "USTA ID": "3", "G14 Rank": 20},
    {"#": 4, "Player Name": "D", "USTA ID": "4", "G14 Rank": None},
])
ids, after, n, limit = selection_cutoff(cut_df, "G14 Rank", "Top-down by ranking", 2)
assert ids == {"2", "3"} and n == 2 and limit == 2 and after is None, (ids, n, limit, after)
ids, after, n, limit = selection_cutoff(cut_df, "G14 Rank", "Bottom-up by ranking", 2)
assert ids == {"1", "3"} and n == 2 and after is None, (ids, n, after)

top_sorted = cut_df.assign(_k=pd.to_numeric(cut_df["G14 Rank"], errors="coerce")) \
    .sort_values("_k", ascending=False, na_position="last").drop(columns="_k")
ids, after, n, limit = selection_cutoff(
    top_sorted, "G14 Rank", "Top-down by ranking", 2,
    sort_choice="G14 Rank", ascending=False)
assert after == 2, after

bottom_sorted = cut_df.assign(_k=pd.to_numeric(cut_df["G14 Rank"], errors="coerce")) \
    .sort_values("_k", ascending=True, na_position="last").drop(columns="_k")
ids, after, n, limit = selection_cutoff(
    bottom_sorted, "G14 Rank", "Bottom-up by ranking", 2,
    sort_choice="G14 Rank", ascending=True)
assert after == 2, after

cut_html = build_results_html(cut_df, ["#", "Player Name", "G14 Rank"],
                              "G14 Rank", cutoff_ids={"2", "3"}, cutoff_after=2)
assert "tl-above-cutoff" in cut_html and "tl-cutoff-edge" in cut_html
print("  Ranking selection cutoff: PASSED")

# Flighted draws: selected by ranking, flights by WTN ascending
flight_df = pd.DataFrame([
    {"#": i, "Player Name": f"P{i}", "USTA ID": str(i),
     "WTN": float(i), "G14 Rank": 1000 - i}
    for i in range(1, 49)
])
selected, mode, limit = selected_by_ranking(
    flight_df, "G14 Rank", "Top-down by ranking", 48)
assert len(selected) == 48 and mode == "desc" and limit == 48
flights, sizes = flight_assignments(flight_df, selected)
assert sizes == [16, 16, 16], sizes
assert flights["1"] == 1 and flights["16"] == 1
assert flights["17"] == 2 and flights["32"] == 2
assert flights["33"] == 3 and flights["48"] == 3

selected37 = {str(i) for i in range(1, 38)}
flights37, sizes37 = flight_assignments(flight_df, selected37)
assert sizes37 == [13, 12, 12], sizes37
assert flights37["13"] == 1 and flights37["14"] == 2 and flights37["26"] == 3
assert "38" not in flights37

_, sizes36 = flight_assignments(flight_df, {str(i) for i in range(1, 37)})
assert sizes36 == [12, 12, 12], sizes36
_, sizes35 = flight_assignments(flight_df, {str(i) for i in range(1, 36)})
assert sizes35 == [12, 12, 11], sizes35

withdrawn_df = flight_df.copy()
withdrawn_df["Status"] = "Accepted"
withdrawn_df.loc[withdrawn_df["USTA ID"] == "1", "Status"] = "Withdrawn"
flights_w, sizes_w = flight_assignments(
    withdrawn_df, {str(i) for i in range(1, 49)})
assert "1" not in flights_w, "withdrawn player should have no flight"
assert sizes_w == [16, 16, 15], sizes_w
assert flights_w["2"] == 1

status_df = pd.DataFrame([
    {"USTA ID": "1", "Status": "Withdrawn"},
    {"USTA ID": "2", "Status": "Accepted"},
    {"USTA ID": "3", "Status": "N/A"},
])
eligible, n_withdrawn = split_withdrawn(status_df)
assert n_withdrawn == 1
assert set(eligible["USTA ID"]) == {"2", "3"}
no_status, n_none = split_withdrawn(pd.DataFrame([{"USTA ID": "1"}]))
assert n_none == 0 and len(no_status) == 1

flight_html = build_results_html(
    flight_df.head(5), ["#", "Player Name", "WTN"], "WTN",
    flight_ids={"1": 1, "2": 2, "3": 3})
for cls in ("tl-flight-1", "tl-flight-2", "tl-flight-3", "tl-outside-cutoff"):
    assert cls in flight_html, cls
print("  Flight assignment by WTN: PASSED")

print("\n" + "=" * 60)
print("Results table rendering: ALL TESTS PASSED")
print("=" * 60)
