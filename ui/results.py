import io

import pandas as pd
import streamlit as st

from scripts.service.db import save_mapping
from scripts.service.event_runner import run_event, run_division
from scripts.service.render import (build_results_html, ranking_selection_mode,
                                    selection_cutoff, selected_by_ranking,
                                    flight_assignments, split_withdrawn)
from scripts.service.utr_scraper import UTRScraper
from ui.draws import render_draw_for_event
from ui.theme import is_dark


def render_results_table(display_df, col_order, ranking_label,
                         cutoff_ids=None, cutoff_after=None, flight_ids=None):
    st.html(build_results_html(display_df, col_order, ranking_label,
                               cutoff_ids=cutoff_ids, cutoff_after=cutoff_after,
                               flight_ids=flight_ids, dark=is_dark()))


def render_results_panel(df, fname, ranking_label, key_prefix, out_path=None,
                         on_refresh=None, on_correct=None,
                         player_selection=None, draw_limit=None, flighted=False):
    """Shared results view: toolbar, sortable pinned table, downloads, correction."""
    if on_refresh:
        c_ref, c_tsv, c_xlsx, _ = st.columns([1.5, 1, 1, 5])
        if c_ref.button("⟳ Refresh profiles", type="secondary", key=f"{key_prefix}_refresh"):
            on_refresh()
            st.rerun()
        tsv_col, xlsx_col = c_tsv, c_xlsx
    else:
        c_tsv, c_xlsx, _ = st.columns([1, 1, 5])
        tsv_col, xlsx_col = c_tsv, c_xlsx

    tsv_buf = io.BytesIO()
    df.to_csv(tsv_buf, index=False, sep="\t", encoding="utf-8")
    tsv_col.download_button("Download TSV", data=tsv_buf.getvalue(), file_name=fname,
                            mime="text/tab-separated-values",
                            key=f"{key_prefix}_dl_tsv")

    xlsx_buf = io.BytesIO()
    with pd.ExcelWriter(xlsx_buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Results")
    xlsx_col.download_button(
        "Download Excel", data=xlsx_buf.getvalue(),
        file_name=fname.replace(".tsv", ".xlsx"),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"{key_prefix}_dl_xlsx",
    )

    st.subheader("Results")
    if "New" in df.columns:
        nnew = int((df["New"].astype(str) == "NEW").sum())
        if nnew:
            st.success(f"{nnew} new player(s) since the last check.")
    display_df = df.copy()
    display_df["USTA Profile"] = display_df["USTA ID"].apply(
        lambda x: f"https://www.usta.com/en/home/play/player-search/profile.html#?uaid={x}"
    )
    display_df["UTR Profile"] = display_df["UTR ID"].apply(
        lambda x: f"https://app.utrsports.net/profiles/{x}" if x != "N/A" else ""
    )
    for col in ["WTN", ranking_label, "UTR"]:
        if col in display_df.columns:
            display_df[col] = display_df[col].replace("N/A", None)

    eligible_df, withdrawn_count = split_withdrawn(display_df)
    show_withdrawn = False
    if withdrawn_count:
        show_withdrawn = st.checkbox(
            f"Show withdrawn ({withdrawn_count})", value=False,
            key=f"{key_prefix}_show_withdrawn")
    display_df = display_df if show_withdrawn else eligible_df

    flight_map, flight_sizes = {}, []
    selected_ids = set()
    show_flights = False
    if flighted:
        selected_ids, _, _ = selected_by_ranking(
            eligible_df, ranking_label, player_selection, draw_limit)
        if selected_ids:
            flight_map, flight_sizes = flight_assignments(eligible_df, selected_ids)
            show_flights = bool(flight_map)

    def _fmt_ts(val):
        if val and val != "N/A":
            try:
                return datetime.datetime.fromisoformat(val).strftime("%m-%d")
            except Exception:
                pass
        return ""

    display_df["Profile Updated"] = df["Profile Updated"].apply(_fmt_ts)
    display_df["UTR Updated"] = df["UTR Updated"].apply(_fmt_ts)

    if "Gender" in display_df.columns:
        gender_vals = sorted([g for g in display_df["Gender"].dropna().unique() if g])
        gender_opts = ["All"] + gender_vals
        gender_filter = st.radio("Gender", options=gender_opts, index=0, horizontal=True,
                                 key=f"{key_prefix}_gender")
        if gender_filter != "All":
            display_df = display_df[display_df["Gender"] == gender_filter]

    numeric_cols = [c for c in ["WTN", ranking_label, "UTR"] if c in display_df.columns]
    sort_options = []
    for c in [ranking_label, "WTN", "UTR", "Status", "Player Name", "Hometown"]:
        if c in display_df.columns and c not in sort_options:
            sort_options.append(c)
    if not sort_options:
        sort_options = ["Player Name"]

    s_col, o_col = st.columns([1, 1])
    selection_mode = ranking_selection_mode(player_selection)
    if show_flights and "WTN" in sort_options:
        default_sort = "WTN"
        default_order = 1
    else:
        default_sort = (ranking_label if (selection_mode and ranking_label in sort_options)
                        else sort_options[0])
        default_order = (1 if (selection_mode == "asc" and default_sort == ranking_label)
                         else 0)
    sort_choice = s_col.selectbox("Sort by", sort_options,
                                  index=sort_options.index(default_sort),
                                  key=f"{key_prefix}_sort")
    order = o_col.radio("Order", ["Descending", "Ascending"], index=default_order,
                        horizontal=True, key=f"{key_prefix}_order")
    ascending = order == "Ascending"
    st.caption("The **#** column is pinned left and numbered 1..N for the current **Sort by** order.")

    if sort_choice in numeric_cols:
        display_df["_sort_key"] = pd.to_numeric(display_df[sort_choice], errors="coerce")
        display_df = display_df.sort_values("_sort_key", ascending=ascending, na_position="last")
        display_df = display_df.drop(columns=["_sort_key"])
    else:
        display_df = display_df.sort_values(
            sort_choice, ascending=ascending, na_position="last",
            key=lambda s: s.astype(str).str.lower(),
        )

    display_df = display_df.reset_index(drop=True)
    display_df.insert(0, "#", display_df.index + 1)

    cutoff_ids, cutoff_after, cutoff_count, cutoff_limit = None, None, 0, 0
    if show_flights:
        st.caption(
            "Provisional flights (WTN ascending): Flight 1 (blue) = lowest WTN · "
            "Flight 2 (green) = middle · Flight 3 (orange) = highest WTN · "
            "Grey = outside the ranking cutoff or withdrawn."
        )
        if len(selected_ids) % 3 != 0:
            sizes = " / ".join(str(s) for s in flight_sizes if s)
            total = sum(flight_sizes)
            st.info(
                f"Provisional flighting: {total} selected players is not "
                f"divisible by 3; flights are split {sizes}. Higher flights receive "
                f"the extra player(s)."
            )
    else:
        if show_withdrawn:
            cutoff_ids, _, cutoff_limit = selected_by_ranking(
                eligible_df, ranking_label, player_selection, draw_limit)
            cutoff_count = len(cutoff_ids)
            cutoff_after = None
        else:
            cutoff_ids, cutoff_after, cutoff_count, cutoff_limit = selection_cutoff(
                display_df, ranking_label, player_selection, draw_limit,
                sort_choice=sort_choice, ascending=ascending,
            )
        if cutoff_ids:
            order_word = "lowest" if selection_mode == "asc" else "highest"
            st.caption(
                f"Provisional cutoff: {cutoff_count} of {cutoff_limit} by ranking points "
                f"({order_word} first). Shaded rows are currently in; the cutoff is temporary."
            )

    base_order = ["#", "Player Name"]
    if "New" in display_df.columns:
        base_order.append("New")
    base_order.append("Status")
    if "Gender" in display_df.columns:
        base_order.append("Gender")
    base_order += ["WTN"]
    if ranking_label in display_df.columns:
        base_order.append(ranking_label)
    base_order += ["Profile Updated", "UTR", "UTR Updated",
                   "Hometown", "USTA Profile", "UTR Profile"]

    render_results_table(display_df, base_order, ranking_label,
                         cutoff_ids, cutoff_after,
                         flight_ids=flight_map if show_flights else None)

    if on_correct is not None:
        st.divider()
        st.subheader("Report Wrong Mapping")
        player_map = {}
        for _, row in df.iterrows():
            label = f"{row['Player Name']} (USTA {row['USTA ID']}) — UTR {row['UTR ID']}"
            player_map[label] = {"usta_id": str(row["USTA ID"]),
                                 "utr_id": str(row["UTR ID"])}
        if player_map:
            col_sel, col_id, col_btn = st.columns([2, 1, 1])
            selected_label = col_sel.selectbox("Select player", options=list(player_map.keys()),
                                               key=f"{key_prefix}_fix_player",
                                               label_visibility="collapsed")
            current_utr = player_map[selected_label]["utr_id"]
            correct_utr = col_id.text_input(
                "Correct UTR ID", placeholder="e.g. 5354648",
                value="" if current_utr == "N/A" else current_utr,
                key=f"{key_prefix}_fix_utr",
            )
            if col_btn.button("Apply Correction", type="primary", use_container_width=True,
                              key=f"{key_prefix}_apply_fix"):
                new_utr = correct_utr.strip()
                if not new_utr.isdigit():
                    st.error("Please enter a valid numeric UTR ID.")
                else:
                    on_correct(player_map[selected_label]["usta_id"], new_utr)

    if out_path:
        st.info(f"Report saved to `{out_path}`")


def render_event_result(res, item):
    """Render one result in the shared panel; correction re-runs by type."""
    def _correct(usta_id, new_utr):
        save_mapping(usta_id, new_utr, match_method="manual_correct", confidence=1.0)
        try:
            UTRScraper().get_player_profile(new_utr)
        except Exception:
            pass
        with st.spinner("Updating mapping and re-running..."):
            if item.get("kind") == "division":
                new_res = run_division(item["tid"], item.get("division", ""),
                                       progress=lambda m: None)
            else:
                new_res = run_event(item["tid"], item.get("event") or {},
                                    progress=lambda m: None)
        st.session_state._finder_runs[item["key"]] = new_res
        st.rerun()

    def _refresh():
        ids = set(res["df"]["USTA ID"].astype(str))
        with st.spinner("Refreshing event..."):
            if item.get("kind") == "division":
                new_res = run_division(
                    item["tid"], item.get("division", ""),
                    progress=lambda m: None, force_refresh_ids=ids)
            else:
                new_res = run_event(
                    item["tid"], item.get("event") or {},
                    progress=lambda m: None, force_refresh_ids=ids)
        st.session_state._finder_runs[item["key"]] = new_res
        st.rerun()

    def _reload():
        with st.spinner("Refreshing player list..."):
            if item.get("kind") == "division":
                new_res = run_division(item["tid"], item.get("division", ""),
                                       progress=lambda m: None)
            else:
                new_res = run_event(item["tid"], item.get("event") or {},
                                    progress=lambda m: None)
        st.session_state._finder_runs[item["key"]] = new_res
        st.rerun()

    event_id = ((item.get("event") or {}).get("id")
                or res.get("event_id"))
    event_label = ((item.get("event") or {}).get("label")
                   or res.get("event_label")
                   or item.get("label"))
    render_result_view(
        res, item["tid"], event_id, event_label,
        key_prefix=f"finder_{item['key_slug']}",
        on_refresh=_refresh, on_correct=_correct, on_reload=_reload,
    )


def render_result_view(res, tournament_id, event_id, event_label, key_prefix,
                       on_refresh=None, on_correct=None, on_reload=None):
    """Shared result layout: player list plus the draw view for a specific event."""
    show_draw = bool(event_id and tournament_id)

    if on_reload:
        if st.button("⟳ Refresh list", key=f"{key_prefix}_reload_list"):
            on_reload()
            st.rerun()

    if tournament_id and not event_id:
        st.caption("Draw view needs a specific division/event. Results for "
                   "**All divisions** don't map to one draw.")

    labels = ["Player list", "Draw"] if show_draw else ["Player list"]
    view = st.radio(
        "Result view", labels, horizontal=True,
        key=f"{key_prefix}_result_view", label_visibility="collapsed",
    ) if show_draw else "Player list"

    if view == "Draw":
        render_draw_for_event(tournament_id, event_id,
                              event_label or "Event", key_prefix)
    else:
        render_results_panel(
            res["df"], res.get("fname", "report.tsv"),
            res.get("ranking_label", "Rank Pts"),
            key_prefix=key_prefix, out_path=res.get("out_path"),
            on_refresh=on_refresh, on_correct=on_correct,
            player_selection=res.get("player_selection"),
            draw_limit=res.get("draw_limit"),
            flighted=res.get("flighted", False),
        )
