import pandas as pd
import streamlit as st

from scripts.service.bootstrap import bootstrap_from_seed
from scripts.service.config import BOOTSTRAP_MIN_PLAYERS, BOOTSTRAP_MAX_PLAYERS
from scripts.service.db import count_mappings
from scripts.service.render import format_duration
from scripts.service.usta_scraper import USTAScraper
from scripts.service.utr_scraper import UTRScraper
from ui.auth import check_usta_login, check_utr_login, open_login_browser


def render_bootstrap_tab():
    """Bootstrap the mapping DB from a known pair (its own tab)."""
    st.subheader("Bootstrap mapping DB")
    try:
        count = count_mappings()
    except Exception:
        count = 0
    st.caption(f"Current mapping DB: **{count}** player(s).")

    result = st.session_state.get("_bootstrap_result")
    if result and result.get("ok"):
        render_bootstrap_summary()
        st.divider()

    if count >= BOOTSTRAP_MIN_PLAYERS:
        st.info(
            f"Mapping DB already has {count} players (≥ {BOOTSTRAP_MIN_PLAYERS}). "
            f"You can still seed an extra pair below."
        )

    st.markdown(
        "Seed the DB from one **USTA ↔ UTR pair you already know**. TennisLink then "
        "cross-checks each player's match history (date + score + opponent) to discover "
        "more high-confidence pairs."
    )
    with st.expander("Seed from a known pair", expanded=True):
        usta_ok = st.session_state._usta_login
        utr_ok = st.session_state._utr_login
        c1, c2, c3 = st.columns([1, 1, 2])
        c1.markdown(f"**USTA:** {'✅' if usta_ok else '❌'}")
        c2.markdown(f"**UTR:** {'✅' if utr_ok else '❌'}")
        if st.button("🔍 Check logins", key="bs_check"):
            with st.spinner("Checking USTA/UTR sessions..."):
                st.session_state._usta_login = check_usta_login()
                st.session_state._utr_login = check_utr_login()
            st.rerun()

        if not (usta_ok and utr_ok):
            st.info("Bootstrap requires **both** USTA and UTR logins. Log in first.")
            lg1, lg2 = st.columns(2)
            if not usta_ok and lg1.button("🔑 Login USTA", key="bs_lg_usta", use_container_width=True):
                open_login_browser("USTA")
                st.session_state._usta_login = None
                st.rerun()
            if not utr_ok and lg2.button("🔑 Login UTR", key="bs_lg_utr", use_container_width=True):
                open_login_browser("UTR")
                st.session_state._utr_login = None
                st.rerun()
            return

        st.caption("Enter a pair you already know (both numeric IDs).")
        col_a, col_b = st.columns(2)
        seed_usta = col_a.text_input("USTA ID", key="bs_usta_id", placeholder="e.g. 2018671404")
        seed_utr = col_b.text_input("UTR ID", key="bs_utr_id", placeholder="e.g. 3639763")
        mp_col, alert_col = st.columns([1, 2])
        max_players = mp_col.number_input(
            "Max players to collect (includes the seed; lower it for a quick test)",
            min_value=2, max_value=99, value=min(BOOTSTRAP_MAX_PLAYERS, 99), step=1,
            key="bs_max_players",
            help="Keep this under 100 — too many requests may get you rate-limited or blocked by USTA/UTR.",
        )
        alert_col.warning(
            "⚠️ Keep this **under 100**. Too many requests may get you blocked by USTA or UTR.",
            icon="⚠️",
        )

        start = st.button("Start bootstrap", type="primary", key="bs_start", use_container_width=True)

        if start:
            if not (seed_usta.strip().isdigit() and seed_utr.strip().isdigit()):
                st.error("Both USTA ID and UTR ID must be numeric.")
                return
            from scripts.service.bootstrap import bootstrap_from_seed
            usta = USTAScraper()
            utr = UTRScraper()
            status = st.status("Bootstrapping mapping DB...", expanded=True)
            if UTRScraper.is_rate_limited():
                status.update(label="UTR rate-limited", state="error")
                st.error(
                    "UTR is rate-limiting. Please wait "
                    f"~{format_duration(UTRScraper.rate_limit_remaining())} before bootstrapping."
                )
                return
            if not usta.check_usta_token():
                status.update(label="USTA token unavailable", state="error")
                st.error("Could not find a valid USTA match-API token. Please (re)login to USTA.")
                return
            if not utr._ensure_jwt():
                status.update(label="UTR login required", state="error")
                st.error("No UTR JWT available. Please login to UTR.")
                return
            result = bootstrap_from_seed(
                seed_usta.strip(), seed_utr.strip(),
                max_players=int(max_players),
                progress_cb=status.write, usta=usta, utr=utr,
            )
            if not result["ok"]:
                status.update(label="Bootstrap failed", state="error")
                st.error(result["error"])
            else:
                status.update(label=f"Bootstrap complete — {result['added']} players mapped",
                              state="complete", expanded=False)
                st.session_state._bootstrap_done = True
                st.session_state._bootstrap_result = result
                st.rerun()


def render_bootstrap_summary():
    """Show what the last bootstrap collected (persists for the session)."""
    result = st.session_state.get("_bootstrap_result")
    if not result or not result.get("ok"):
        return
    players = result.get("players", [])
    st.success(
        f"Mapping DB bootstrapped — **{result['added']}** players mapped "
        f"over {result['depth']} layer(s)."
    )
    if players:
        rows = [{
            "Player": p.get("name"),
            "USTA ID": p.get("usta_id"),
            "UTR ID": p.get("utr_id"),
            "Confidence": p.get("confidence"),
            "Method": p.get("match_method"),
        } for p in players]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("Bad pairs can be fixed later via **Report Wrong Mapping** after a tournament run.")
