import datetime
import re

import streamlit as st

from scripts.service.event_runner import run_event
from scripts.service.render import tournament_header_html
from scripts.service.tournament_finder import (JUNIOR_LEVELS, search_tournaments,
                                               fetch_tournament_events, event_tooltip,
                                               tournament_sort_key)
from scripts.service.usta_scraper import USTAScraper
from scripts.service.utr_scraper import UTRScraper


FINDER_DEFAULT_INCLUDE = {"Level 7", "Level 6", "Level 5 Open", "Level 5 Closed"}


FINDER_DEFAULT_RADIUS = {
    "Level 1": 100, "Level 2": 100,
    "Level 3 Open": 100, "Level 3 Closed": 100,
    "Level 4 Open": 60, "Level 4 Closed": 60,
    "Level 5 Open": 150, "Level 5 Closed": 150,
    "Level 6": 80, "Level 7": 30,
}


def _fmt_short_date(value):
    if not value:
        return ""
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%b %d, %Y")
    except Exception:
        return str(value)[:10]


def _fmt_date_range(start, end):
    s = (start or "")[:10]
    e = (end or "")[:10]
    if s and e and s != e:
        return f"{_fmt_short_date(s)} – {_fmt_short_date(e)}"
    return _fmt_short_date(s or e)


def _sorted_events(evs):
    return sorted(evs.items(), key=lambda kv: (kv[1].get("label") or "").lower())


def render_finder_tab():
    st.caption("Search USTA junior tournaments by ZIP; each level has its own radius.")

    results = sorted(st.session_state.get("_finder_results") or [], key=tournament_sort_key)

    with st.expander("Search configuration", expanded=not bool(results)):
        location = st.text_input(
            "Location (ZIP or City, State)",
            value=st.session_state.get("_finder_location", "92130, CA"),
            key="finder_location",
        )

        today = datetime.date.today()
        d1, d2 = st.columns(2)
        date_from = d1.date_input(
            "From date", value=st.session_state.get("_finder_date_from", today),
            key="finder_date_from",
        )
        date_to = d2.date_input(
            "To date",
            value=st.session_state.get("_finder_date_to", today + datetime.timedelta(days=45)),
            key="finder_date_to",
        )

        st.markdown("**Levels & radius (miles)**")
        level_radius = {}
        for lvl in JUNIOR_LEVELS:
            c0, c1, c2 = st.columns([0.35, 3, 1])
            inc = c0.checkbox(
                "", value=(lvl["name"] in FINDER_DEFAULT_INCLUDE),
                key=f"finder_inc_{lvl['id']}", label_visibility="collapsed",
            )
            c1.markdown(lvl["name"])
            rad = c2.number_input(
                "", min_value=0, max_value=500, step=5,
                value=FINDER_DEFAULT_RADIUS.get(lvl["name"], 100),
                key=f"finder_rad_{lvl['id']}", label_visibility="collapsed",
            )
            if inc and rad > 0:
                level_radius[lvl["id"]] = int(rad)

        if st.button("Search tournaments", type="primary", key="finder_search_btn"):
            if not location.strip():
                st.error("Enter a location.")
            elif not level_radius:
                st.error("Include at least one level with a radius > 0.")
            elif date_to < date_from:
                st.error("The end date must be on or after the start date.")
            else:
                st.session_state._finder_location = location.strip()
                st.session_state._finder_date_from = date_from
                st.session_state._finder_date_to = date_to
                iso_from = datetime.datetime.combine(
                    date_from, datetime.time.min).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                iso_to = datetime.datetime.combine(
                    date_to, datetime.time.max).strftime("%Y-%m-%dT%H:%M:%S.999Z")
                with st.spinner("Searching USTA tournaments..."):
                    try:
                        results = search_tournaments(
                            location.strip(), level_radius,
                            date_from=iso_from, date_to=iso_to,
                        )
                    except Exception as e:
                        st.error(f"Search failed: {e}")
                        results = []
                if results:
                    details = {}
                    prog = st.progress(0.0, text="Loading event details...")
                    for i, t in enumerate(results):
                        prog.progress(
                            (i + 1) / len(results),
                            text=f"Loading event details {i+1}/{len(results)}: {t['name'][:40]}",
                        )
                        try:
                            details[t["id"]] = fetch_tournament_events(t["id"])
                        except Exception:
                            details[t["id"]] = {}
                    st.session_state._finder_results = results
                    st.session_state._finder_details = details
                    st.session_state._finder_runs = {}
                    st.session_state._finder_selected = []
                else:
                    st.session_state._finder_results = []
                    st.session_state._finder_details = {}
                    st.session_state._finder_runs = {}
                    st.session_state._finder_selected = []
                    st.warning("No tournaments found.")
                st.rerun()
    details = st.session_state.get("_finder_details") or {}

    if results:
        st.divider()
        st.write(f"**{len(results)} tournaments** (sorted by date, level, then distance)")
        st.caption("Level has a distinct color; distance is green (near) → red (far).")

        for t in results:
            evs = details.get(t["id"]) or {}
            st.markdown(
                tournament_header_html(t, _fmt_date_range(t.get("start"), t.get("end"))),
                unsafe_allow_html=True,
            )
            with st.expander(f"Events ({len(evs)})", expanded=False):
                st.caption(
                    f"{t['city']}, {t['state']} • entries close "
                    f"{_fmt_short_date(t.get('entry_deadline'))}"
                )
                if t.get("url"):
                    label = "Open on USTA" if t.get("url_exact", True) else "Find on USTA"
                    st.markdown(f"[{label}]({t['url']})")
                if not evs:
                    st.caption("No event details available.")
                for eid, ev in _sorted_events(evs):
                    st.checkbox(
                        ev.get("label") or eid,
                        key=f"finder_sel_{t['id']}_{eid}",
                        help=event_tooltip(ev),
                    )

        if st.button("Run selected", type="primary", key="finder_run_btn"):
            selected = []
            for t in results:
                for eid, ev in _sorted_events(details.get(t["id"]) or {}):
                    if st.session_state.get(f"finder_sel_{t['id']}_{eid}"):
                        selected.append((t, ev))
            if not selected:
                st.warning("Select at least one event.")
            else:
                usta = USTAScraper()
                utr = UTRScraper()
                runs = {}
                status = st.status("Running selected events...", expanded=True)
                for i, (t, ev) in enumerate(selected):
                    status.write(f"[{i+1}/{len(selected)}] {t['name']} — {ev.get('label')}")
                    res = run_event(t["id"], ev, progress=status.write, usta=usta, utr=utr)
                    runs[(t["id"], ev["id"])] = res
                    if res.get("ok"):
                        newc = res.get("new_count") or 0
                        suffix = f", {newc} new" if newc else ""
                        status.write(f"  → {len(res['df'])} players{suffix}")
                    else:
                        status.write(f"  ✗ {res.get('error')}")
                st.session_state._finder_runs = runs
                st.session_state._finder_selected = [
                    {"kind": "event", "tid": t["id"], "key": (t["id"], ev["id"]),
                     "key_slug": f"{t['id']}_{ev['id']}",
                     "name": t["name"], "label": ev.get("label"),
                     "event": ev, "division": ""}
                    for t, ev in selected
                ]
                status.update(label="Done", state="complete", expanded=False)
                st.rerun()
