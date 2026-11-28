import streamlit as st

from scripts.service.db import dedupe_checked_events, get_checked_events
from scripts.service.render import checked_event_label, order_checked_events


def render_checked_events_panel():
    """One unified history stream (event checks + tournament runs), date-sorted."""
    try:
        dedupe_checked_events()
        events = get_checked_events()
    except Exception:
        return
    if not events:
        return

    with st.expander(f"Previously checked events ({len(events)})", expanded=False):
        include_past = st.checkbox("Include past events", value=False,
                                   key="finder_history_past")
        ordered = order_checked_events(events, include_past=include_past)
        if not ordered:
            st.caption("No upcoming events. Tick 'Include past events' to see older checks.")
            return

        labels = {}
        for e in ordered:
            labels[checked_event_label(e)] = e

        chosen = st.multiselect("Select events to view", list(labels.keys()),
                                key="finder_history_select")
        st.session_state._cached_events = [labels[l] for l in chosen]
