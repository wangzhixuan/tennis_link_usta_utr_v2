import streamlit as st

st.set_page_config(page_title="TennisLink", layout="wide", initial_sidebar_state="expanded")

from scripts.service.config import BOOTSTRAP_MIN_PLAYERS
from scripts.service.db import count_mappings
from ui.auth import (check_usta_login, check_utr_login, ensure_login_checked,
                     open_login_browser)
from ui.banners import render_utr_rate_limit_banner
from ui.bootstrap import render_bootstrap_tab
from ui.guide import render_user_guide
from ui.players import execute_pending_run, render_players_tab
from ui.state import TAB_TOURNAMENT, init_state

init_state()
ensure_login_checked()

# Header + sidebar
col_title, col_toggle = st.columns([6, 1])
with col_title:
    st.markdown("### TennisLink")
if col_toggle.button("☰", help="Toggle sidebar"):
    st.session_state.sidebar_open = not st.session_state.sidebar_open
    st.rerun()

render_utr_rate_limit_banner()

if st.session_state.sidebar_open:
    with st.sidebar:
        st.subheader("Login Status")
        usta_ok = st.session_state._usta_login
        utr_ok = st.session_state._utr_login

        col_a, col_b = st.columns(2)
        col_a.markdown(f"**USTA:** {'✅' if usta_ok else '❌'}")
        col_b.markdown(f"**UTR:** {'✅' if utr_ok else '❌'}")
        if st.button("🔍 Check Login Status", use_container_width=True, key="ck_both"):
            with st.spinner("Checking login status..."):
                st.session_state._usta_login = check_usta_login()
                st.session_state._utr_login = check_utr_login()
            st.rerun()

        if usta_ok is False:
            if st.button("🔑 Login USTA", use_container_width=True, key="lg_usta"):
                open_login_browser("USTA")
                st.session_state._usta_login = None
                st.rerun()
        if utr_ok is False:
            if st.button("🔑 Login UTR", use_container_width=True, key="lg_utr"):
                open_login_browser("UTR")
                st.session_state._utr_login = None
                st.rerun()
            st.caption("⚠️ UTR not logged in — precise UTR ratings unavailable if uncached.")

        st.divider()
        try:
            st.caption(f"Mapping DB: {count_mappings()} player(s)")
        except Exception:
            pass

execute_pending_run()

# Main tabs
TAB_GUIDE = "📖 User Guide"
TAB_BOOTSTRAP = "🧩 Bootstrap Pairs"
_TABS = [TAB_GUIDE, TAB_TOURNAMENT, TAB_BOOTSTRAP]

try:
    _mapping_count = count_mappings()
except Exception:
    _mapping_count = 0

if "_active_tab" not in st.session_state or st.session_state._active_tab not in _TABS:
    st.session_state._active_tab = (
        TAB_BOOTSTRAP
        if (_mapping_count < BOOTSTRAP_MIN_PLAYERS
            and not st.session_state._bootstrap_done)
        else TAB_GUIDE
    )

st.session_state._active_tab = st.radio(
    "Navigation", _TABS,
    index=_TABS.index(st.session_state._active_tab),
    horizontal=True, label_visibility="collapsed",
)

if st.session_state._active_tab == TAB_GUIDE:
    render_user_guide()
elif st.session_state._active_tab == TAB_TOURNAMENT:
    render_players_tab()
elif st.session_state._active_tab == TAB_BOOTSTRAP:
    render_bootstrap_tab()
