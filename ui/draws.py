import streamlit as st

from scripts.service.draws import (DrawAuthError, fetch_event_draw,
                                   signin_playtennis, fetch_missing_utrs,
                                   missing_utr_players, apply_utr_ratings)
from scripts.service.render import build_draw_html
from ui.theme import is_dark


def render_draw_for_event(tournament_id, event_id, event_label, key_prefix):
    data_key = f"_draw_data_{tournament_id}_{event_id}"
    auth_key = f"_draw_auth_{tournament_id}"
    st.caption(f"Published draw for {event_label}. WTN comes from the draw; "
               "UTR is read from the local cache.")

    data = st.session_state.get(data_key)
    if st.session_state.get(auth_key):
        st.warning("Draws require a signed-in USTA / PlayTennis session. "
                   "The normal sidebar login only covers USTA profiles.")
        if st.button("Sign in to USTA / PlayTennis",
                     key=f"{key_prefix}_signin_draw"):
            with st.spinner("Waiting for sign-in in the browser..."):
                ok = signin_playtennis(tournament_id)
            if ok:
                try:
                    st.session_state[data_key] = fetch_event_draw(
                        tournament_id, event_id, force=True)
                    st.session_state.pop(auth_key, None)
                except Exception as e:
                    st.error(f"Signed in, but draw fetch failed: {e}")
                st.rerun()
            else:
                st.error("Sign-in was not detected. Complete the login in the browser and retry.")
        return

    if not data:
        if st.button("Show draw", type="primary", key=f"{key_prefix}_load_draw"):
            with st.status("Fetching published draw...", expanded=True) as status:
                try:
                    st.session_state[data_key] = fetch_event_draw(tournament_id, event_id)
                    st.session_state.pop(auth_key, None)
                    status.update(label="Draw loaded", state="complete", expanded=False)
                except DrawAuthError:
                    st.session_state[auth_key] = True
                    status.update(label="PlayTennis sign-in required",
                                  state="error", expanded=False)
                except Exception as e:
                    status.update(label="Draw fetch failed", state="error", expanded=False)
                    st.error(f"Could not load draw: {e}")
            data = st.session_state.get(data_key)
        if not data:
            st.caption("Click **Show draw** to fetch this event's published bracket.")
            return

    if data:
        if st.button("⟳ Refresh draw", key=f"{key_prefix}_refresh_draw"):
            with st.status("Refreshing draw from USTA...", expanded=True) as status:
                try:
                    st.session_state[data_key] = fetch_event_draw(
                        tournament_id, event_id, force=True)
                    st.session_state.pop(auth_key, None)
                    status.update(label="Draw refreshed", state="complete",
                                  expanded=False)
                except DrawAuthError:
                    st.session_state[auth_key] = True
                    status.update(label="PlayTennis sign-in required",
                                  state="error", expanded=False)
                except Exception as e:
                    status.update(label="Draw refresh failed", state="error",
                                  expanded=False)
                    st.error(f"Could not refresh draw: {e}")
            data = st.session_state.get(data_key)

    if data.get("cached_at"):
        st.caption(f"Cached draw from {data['cached_at']}. Use **Refresh draw** "
                   "to pull the latest from USTA.")

    st.caption("Player row colour = combined strength within this event "
               "(green = stronger; higher UTR / lower WTN).")

    if str((data.get("event") or {}).get("id")) != str(event_id):
        st.warning("The cached draw is for a different event; click **Load draw** again.")
        return

    apply_utr_ratings(data)
    missing = missing_utr_players(data)
    if missing:
        col_btn, col_note = st.columns([1.4, 4])
        if col_btn.button(f"Fetch missing UTRs ({len(missing)})",
                          key=f"{key_prefix}_fetch_utr"):
            status = col_note.status(
                f"Matching {len(missing)} player(s)...", expanded=True)
            updated, skipped, rate_limited = fetch_missing_utrs(
                data, progress=status.write)
            status.update(
                label=f"UTR updated for {updated}; skipped {skipped}",
                state="complete", expanded=False)
            if rate_limited:
                st.warning("UTR rate limit hit; wait for the cooldown and retry.")
            st.rerun()
        col_note.caption("UTR values are cached; this button tries to match missing players.")
    else:
        st.caption("WTN comes from the draw; UTR is read from the local cache.")

    draws = data.get("draws") or []
    if not draws:
        st.info("No published draw found for this event.")
        return

    dark = is_dark()
    tab_labels = [f"Flight {d.get('name')}" if len(draws) > 1 else f"Draw {d.get('name')}"
                  for d in draws]
    for tab, draw in zip(st.tabs(tab_labels), draws):
        with tab:
            st.markdown(f"**{data['event'].get('name')} — {draw.get('name')}**")
            structures = draw.get("structures") or []
            if not structures:
                st.info("No bracket structure available.")
                continue
            main_idx = next(
                (i for i, s in enumerate(structures)
                 if str(s.get("stage") or "").upper() == "MAIN"), 0)
            s_idx = st.selectbox(
                "Bracket", range(len(structures)), index=main_idx,
                format_func=lambda i: (
                    f"{structures[i].get('name')} "
                    f"({str(structures[i].get('stage') or '').replace('_', ' ').title()})"),
                key=f"{key_prefix}_struct_{draw.get('id')}",
            )
            structure = structures[s_idx]
            if not structure.get("rounds"):
                st.info("This bracket has no published matches yet.")
            else:
                st.html(build_draw_html(draw, structure, dark=dark,
                                        scale_draws=draws))
            if draw.get("updated_at"):
                st.caption(f"Draw updated {draw['updated_at']}")
