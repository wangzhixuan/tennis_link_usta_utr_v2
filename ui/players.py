import os
import re

import pandas as pd
import streamlit as st

from scripts.service.config import BASE_DIR
from scripts.service.db import (get_checked_event_for_label, get_checked_events,
                                normalize_event_label, save_mapping)
from scripts.service.event_runner import run_event, run_division
from scripts.service.render import short_ranking_label
from scripts.service.usta_scraper import USTAScraper
from scripts.service.utr_scraper import UTRScraper
from ui.auth import check_usta_login, check_utr_login
from ui.finder import render_finder_tab
from ui.history import render_checked_events_panel
from ui.progress import finish_progress, start_progress
from ui.results import render_event_result, render_result_view
from ui.state import TAB_TOURNAMENT

DATA_DIR = os.path.join(BASE_DIR, "data", "tournaments")


def render_players_form():
    """Tournament Players settings live in the tab (not the global sidebar)."""
    st.caption("Paste a tournament GUID or URL, choose a division, and run.")
    saved = st.session_state.get("_saved_inputs") or {}

    tournament = st.text_input(
        "Tournament GUID or URL",
        value=saved.get("tournament", ""),
        placeholder="e.g. 2506261054211502 or https://...",
        key="players_tournament",
    )

    division = ""
    if tournament:
        cache_key = f"_divs_{tournament}"
        if cache_key not in st.session_state:
            try:
                st.session_state[cache_key] = USTAScraper().get_tournament_divisions(tournament)
            except Exception:
                st.session_state[cache_key] = []
        opts = ["All divisions"] + sorted(st.session_state[cache_key])
        current = saved.get("division") or "All divisions"
        if current not in opts:
            current = "All divisions"
        division = st.selectbox("Division", opts, index=opts.index(current),
                                key="players_division")
        if division == "All divisions":
            division = ""

    if (tournament and division
            and not st.session_state.get("finder_history_select")):
        try:
            tid = USTAScraper.extract_guid(tournament)
        except Exception:
            tid = None
        if tid:
            auto_key = f"_auto_saved_{tid}_{division}"
            if not st.session_state.get(auto_key):
                saved_event = get_checked_event_for_label(tid, division)
                st.session_state._cached_events = (
                    [saved_event]
                    if saved_event and _find_report_path(saved_event) else [])
                st.session_state[auto_key] = True

    with st.expander("Run options", expanded=False):
        no_login = st.checkbox("Skip UTR login", key="players_no_login")
        no_profiles = st.checkbox("Skip detailed profiles", key="players_no_profiles")
        no_cross_ref = st.checkbox("Skip cross-reference", key="players_no_cross_ref")
        visible = st.checkbox("Visible browser", key="players_visible")

    if st.button("Run", type="primary", key="players_run"):
        if not tournament.strip():
            st.error("Enter a tournament GUID or URL.")
        else:
            st.session_state._saved_inputs = {
                "tournament": tournament.strip(),
                "division": division,
                "no_login": no_login,
                "no_profiles": no_profiles,
                "no_cross_ref": no_cross_ref,
                "visible": visible,
            }
            st.session_state._run_pending = True
            st.rerun()


def render_players_tab():
    """Tournament Players: history or new-event inputs, then event results."""
    view_mode = st.radio(
        "Events", ["Previously Checked Events", "New Events"],
        index=0, horizontal=True, key="players_events_view",
    )
    st.divider()

    if view_mode == "Previously Checked Events":
        render_checked_events_panel()
    else:
        st.subheader("New events")
        source = st.radio(
            "New event source", ["🔗 Tournament link", "🔎 Search tournaments"],
            horizontal=True, key="new_event_source", label_visibility="collapsed",
        )
        if source == "🔗 Tournament link":
            render_players_form()
        else:
            render_finder_tab()

    st.divider()
    st.subheader("Event Result")
    render_event_results()


def render_direct_result(res):
    """Render the direct tournament-link result with refresh/correction."""
    def _refresh():
        st.session_state.force_refresh = set(res.get("usta_ids") or [])
        st.session_state._run_pending = True

    def _reload():
        st.session_state.force_refresh = set()
        st.session_state._run_pending = True

    def _correct(usta_id, new_utr):
        save_mapping(usta_id, new_utr, match_method="manual_correct", confidence=1.0)
        try:
            UTRScraper().get_player_profile(new_utr)
        except Exception:
            pass
        st.session_state.force_refresh = set()
        st.session_state._run_pending = True
        st.rerun()

    render_result_view(
        res, res.get("tournament_id"), res.get("event_id"),
        res.get("event_label") or res.get("division"), "players",
        on_refresh=_refresh, on_correct=_correct, on_reload=_reload,
    )


def _find_report_path(event):
    path = event.get("report_path")
    if path and os.path.exists(path):
        return path
    guid8 = str(event.get("tournament_id") or "")[:8].lower()
    if not guid8:
        return None
    try:
        files = os.listdir(DATA_DIR)
    except OSError:
        return None
    eid = str(event.get("event_id") or "")[:8].lower()
    label = event.get("event_label") or ""
    safe_label = re.sub(r"[^a-zA-Z0-9]+", "_", label).strip("_").lower()
    best = None
    best_time = 0
    for fn in files:
        low = fn.lower()
        if not low.endswith(".tsv") or guid8 not in low:
            continue
        if eid:
            if eid not in low:
                continue
        elif safe_label:
            if safe_label not in low.replace("-", "_"):
                continue
        else:
            continue
        full = os.path.join(DATA_DIR, fn)
        try:
            mtime = os.path.getmtime(full)
        except OSError:
            continue
        if mtime > best_time:
            best, best_time = full, mtime
    return best


def _load_saved_result(event):
    path = _find_report_path(event)
    if not path:
        return None
    try:
        df = pd.read_csv(path, sep="\t")
    except Exception:
        return None
    meta = event.get("result_meta") or {}
    label = event.get("event_label") or meta.get("event_label") or ""
    ranking_label = (meta.get("ranking_label")
                     or short_ranking_label(label) or "Rank Pts")
    if ranking_label not in df.columns:
        alt = next((c for c in df.columns
                    if c == "Rank Pts" or str(c).lower().endswith("rank")), None)
        if alt:
            ranking_label = alt
    return {
        "df": df,
        "fname": os.path.basename(path),
        "out_path": path,
        "ranking_label": ranking_label,
        "player_selection": meta.get("player_selection"),
        "draw_limit": meta.get("draw_limit"),
        "flighted": meta.get(
            "flighted",
            "flighted" in str(event.get("tournament_name") or "").lower()),
        "usta_ids": (df["USTA ID"].astype(str).tolist()
                     if "USTA ID" in df.columns else []),
        "tournament_id": event.get("tournament_id"),
        "event_id": event.get("event_id") or meta.get("event_id"),
        "event_label": label,
        "tournament_name": event.get("tournament_name"),
        "division": label,
        "cached": True,
        "last_checked": event.get("last_checked"),
    }


def _latest_saved_event():
    seen = set()
    for event in get_checked_events():
        key = (str(event.get("tournament_id") or "").lower(),
               str(event.get("event_label") or "").lower())
        if key in seen:
            continue
        seen.add(key)
        if _find_report_path(event):
            return event
    return None


def render_cached_result(event, res):
    """Render a saved TSV result, with refresh-list/profiles actions."""
    event_key = event.get("event_key") or ""
    tournament_id = event.get("tournament_id")
    event_id = event.get("event_id") or (event.get("result_meta") or {}).get("event_id")
    event_label = event.get("event_label") or "All divisions"
    cached_runs = st.session_state.get("_cached_runs") or {}
    current = cached_runs.get(event_key) or res

    if current.get("last_checked"):
        st.caption(f"Showing saved result checked {current['last_checked']}.")
    elif event.get("last_checked"):
        st.caption(f"Showing saved result checked {event['last_checked']}.")

    def _run(force_profiles):
        ids = set(current["df"]["USTA ID"].astype(str)) if "USTA ID" in current["df"] else set()
        label = "Refreshing profiles..." if force_profiles else "Refreshing player list..."
        status = st.status(label, expanded=True)
        bar, progress = start_progress(status)
        try:
            if event_id:
                ev = {"id": event_id, "label": event_label,
                      "level": event.get("level"),
                      "division": event.get("division") or {}}
                new_res = run_event(
                    tournament_id, ev, progress=progress,
                    force_refresh_ids=ids if force_profiles else None)
            else:
                division = "" if event_label in ("All divisions", "") else event_label
                new_res = run_division(
                    tournament_id, division, progress=progress,
                    force_refresh_ids=ids if force_profiles else None)
        except Exception as exc:
            status.update(label=f"Refresh failed: {exc}", state="error",
                          expanded=True)
            raise
        finish_progress(bar, "Profiles refreshed" if force_profiles else "List refreshed")
        status.update(label="Refresh complete", state="complete", expanded=False)
        st.session_state._cached_runs = {
            **(st.session_state.get("_cached_runs") or {}), event_key: new_res}
        st.rerun()

    def _correct(usta_id, new_utr):
        save_mapping(usta_id, new_utr, match_method="manual_correct", confidence=1.0)
        try:
            UTRScraper().get_player_profile(new_utr)
        except Exception:
            pass
        _run(False)

    render_result_view(
        current, tournament_id, event_id, event_label,
        key_prefix=f"cached_{event_key}",
        on_refresh=lambda: _run(True),
        on_correct=_correct,
        on_reload=lambda: _run(False),
    )


def render_event_results():
    """Event Result area: one tab per direct/Finder/saved event."""
    entries = []
    live_keys = set()
    last = st.session_state.get("last_run")
    if last:
        name = last.get("tournament_name") or ""
        event_label = last.get("event_label") or last.get("division") or "Result"
        label = f"{name} — {event_label}".strip(" —")
        entries.append({"kind": "direct", "res": last,
                        "label": label or "Tournament link result"})
        live_keys.add((str(last.get("tournament_id") or "").lower(),
                       normalize_event_label(event_label)))

    runs = st.session_state.get("_finder_runs") or {}
    picked = st.session_state.get("_finder_selected") or []
    for p in picked:
        res = runs.get(p.get("key"))
        if res and res.get("ok"):
            entries.append({
                "kind": "finder", "res": res, "item": p,
                "label": f"{p.get('name')} — {p.get('label')}",
            })
            live_keys.add((str(p.get("tid") or "").lower(),
                           normalize_event_label(p.get("label") or "")))

    cached_events = list(st.session_state.get("_cached_events") or [])
    if not entries and not cached_events:
        latest = _latest_saved_event()
        if latest:
            cached_events = [latest]
    for event in cached_events:
        key = (str(event.get("tournament_id") or "").lower(),
               normalize_event_label(event.get("event_label") or ""))
        if key in live_keys:
            continue
        res = ((st.session_state.get("_cached_runs") or {}).get(
                   event.get("event_key")) or _load_saved_result(event))
        if not res:
            continue
        entries.append({
            "kind": "cached", "res": res, "event": event,
            "label": f"Saved: {event.get('tournament_name') or ''} — "
                     f"{event.get('event_label') or ''}",
        })

    if not entries:
        st.info("Run a tournament/event, or pick a saved result from the history.")
        return

    labels = [e["label"] for e in entries]
    seen = {}
    for i, label in enumerate(labels):
        seen[label] = seen.get(label, 0) + 1
        if seen[label] > 1:
            labels[i] = f"{label} ({seen[label]})"

    for tab, entry in zip(st.tabs(labels), entries):
        with tab:
            res = entry["res"]
            if entry["kind"] == "finder":
                if res.get("rate_limited"):
                    st.warning("UTR was rate-limited during this run; cached ratings "
                               "were used where available.")
                render_event_result(res, entry["item"])
            elif entry["kind"] == "cached":
                render_cached_result(entry["event"], res)
            else:
                render_direct_result(res)


def execute_pending_run():
    if not st.session_state.get("_run_pending"):
        return
    st.session_state._run_pending = False
    saved = st.session_state.get("_saved_inputs") or {}
    tournament = saved.get("tournament", "")
    division = saved.get("division", "")
    no_login = saved.get("no_login", False)
    no_profiles = saved.get("no_profiles", False)
    no_cross_ref = saved.get("no_cross_ref", False)
    visible = saved.get("visible", False)

    if not tournament:
        st.error("Enter a tournament GUID or URL.")
        st.stop()

    status = st.status("Starting...", expanded=True)
    bar, progress = start_progress(status)
    if not check_usta_login():
        st.warning("USTA not logged in - tournament draw may be unavailable.")
    if not check_utr_login():
        st.info("UTR not logged in - precise UTR scrape skipped; cached ratings still used.")

    try:
        res = run_division(
            tournament, division,
            run_profiles=not no_profiles,
            no_login=no_login,
            no_cross_ref=no_cross_ref,
            force_refresh_ids=st.session_state.force_refresh,
            headless=not visible,
            progress=progress,
        )
        if not res.get("ok"):
            status.update(label="Error", state="error")
            st.error(res.get("error", "Run failed"))
        else:
            finish_progress(bar, "Complete")
            st.session_state.force_refresh = set()
            status.update(label="Complete!", state="complete", expanded=False)
            try:
                tournament_guid = USTAScraper.extract_guid(tournament)
            except Exception:
                tournament_guid = tournament
            st.session_state.last_run = {
                "df": res["df"],
                "fname": res["fname"],
                "out_path": res["out_path"],
                "usta_ids": res["df"]["USTA ID"].tolist(),
                "ranking_label": res["ranking_label"],
                "player_selection": res.get("player_selection"),
                "draw_limit": res.get("draw_limit"),
                "flighted": res.get("flighted", False),
                "tournament_id": tournament_guid,
                "tournament_name": res.get("tournament_name"),
                "event_id": res.get("event_id"),
                "event_label": res.get("event_label"),
            }
            st.session_state._active_tab = TAB_TOURNAMENT
            st.rerun()
    except Exception as exc:
        status.update(label="Error", state="error")
        st.exception(exc)
