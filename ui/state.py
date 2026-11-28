import streamlit as st

TAB_TOURNAMENT = "🎾 Tournament Players"


def init_state():
    defaults = {
        "last_run": None,
        "force_refresh": set(),
        "sidebar_open": True,
        "_usta_login": None,
        "_utr_login": None,
        "_login_checked": False,
        "_run_pending": False,
        "_saved_inputs": {},
        "_bootstrap_skip": False,
        "_bootstrap_done": False,
        "_bootstrap_result": None,
        "_finder_results": [],
        "_finder_details": {},
        "_finder_runs": {},
        "_finder_selected": [],
        "_cached_events": [],
        "_cached_runs": {},
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value
