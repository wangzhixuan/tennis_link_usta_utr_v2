import math

import pandas as pd
import streamlit as st

from scripts.service.db import get_connection
from scripts.service.matcher import (WTN_UTR_INTERCEPT, WTN_UTR_SLOPE,
                                     WTN_UTR_RESID_SD, RATING_MIN_COMPATIBILITY)


def render_user_guide():
    """Default main content shown before any tournament has been run."""
    st.subheader("How to use TennisLink")
    st.markdown(
        """
TennisLink pulls a **USTA tournament draw** and enriches each player with their
**WTN / ranking points** and **UTR rating**, then shows the combined table.

1. **Check logins** (sidebar → *Login Status* → **Check Login Status**). Log in to both
   **USTA** and **UTR**; both are required for complete data and for bootstrapping.
2. **Open the 🎾 Tournament Players tab** → **New events**. Use **Tournament link** to paste a
   USTA TennisLink tournament **URL or GUID** (e.g. `2506261054211502`), or **Search tournaments**
   to find one by location/date/level.
3. **Pick a division** (optional) — the dropdown fills from the tournament's events
   (e.g. `Boys 18`). Leave it on *All divisions* for everyone.
4. **Run** — click **Run** in that tab. USTA profiles and UTR ratings are fetched and cached locally.
5. **Read the table** — `WTN` is the USTA World Tennis Number; the ranking column shows points
   in the selected list; `UTR` is the matched Universal Tennis Rating, with a link to each profile.
6. **Refresh list / Refresh profiles** — saved results load from disk first. **Refresh list**
   re-pulls the event/players; **Refresh profiles** re-fetches only players profiled before today.
7. **Report Wrong Mapping** — fix an incorrect USTA→UTR link; your correction is authoritative.
8. **Download** — export the results as **TSV** or **Excel** from the toolbar.
9. **Event Result** — each event gets a tab with **Player list** and, when available, **Draw**.
   Choose **Draw** and click **Show draw** to see the bracket with WTN/UTR. Draws need a
   PlayTennis sign-in; use the sign-in button if prompted.

> **Fresh install?** If the mapping DB is nearly empty, a **Bootstrap mapping DB** panel appears
> above. Enter one USTA↔UTR pair you already know and TennisLink will cross-check match histories
> (date + score + opponent) to build a starter mapping DB.
"""
    )

    st.divider()
    render_rating_band_chart()


def render_rating_band_chart():
    """Plot the plausible WTN <-> UTR band used to reject implausible matches."""
    st.subheader("WTN ↔ UTR match band")
    st.caption(
        f"Empirical mapping: UTR ≈ {WTN_UTR_INTERCEPT:.2f} "
        f"{WTN_UTR_SLOPE:+.4f} × WTN (residual sd ≈ {WTN_UTR_RESID_SD:.2f}), "
        f"fit on local mapped pairs whose WTN and UTR were profiled within 7 days. "
        f"Shaded = plausible band; it is a soft tie-breaker when ranking candidates."
    )

    wtn_vals = list(range(1, 41))
    expected = [max(1.0, min(16.5, WTN_UTR_INTERCEPT + WTN_UTR_SLOPE * w)) for w in wtn_vals]
    z_limit = math.sqrt(-2.0 * math.log(RATING_MIN_COMPATIBILITY))
    half = z_limit * WTN_UTR_RESID_SD
    band = pd.DataFrame({
        "WTN": wtn_vals,
        "expected": expected,
        "lower": [max(1.0, e - half) for e in expected],
        "upper": [min(16.5, e + half) for e in expected],
    })

    sample = None
    try:
        conn = get_connection()
        rows = conn.execute(
            """
            SELECT u.wtn_singles AS wtn, r.utr_singles AS utr
            FROM player_mappings m
            JOIN usta_player_profiles u ON u.usta_id = m.usta_id
            JOIN utr_player_profiles r ON r.utr_id = m.utr_id
            WHERE u.wtn_singles IS NOT NULL AND u.wtn_singles > 0
              AND r.utr_singles IS NOT NULL AND r.utr_singles > 0
              AND u.last_updated IS NOT NULL AND r.last_updated IS NOT NULL
              AND ABS(julianday(u.last_updated) - julianday(r.last_updated)) <= 7
            """
        ).fetchall()
        conn.close()
        if rows:
            sample = pd.DataFrame([dict(r) for r in rows])
    except Exception:
        sample = None

    try:
        import altair as alt
        x_scale = alt.Scale(domain=[1, 40])
        y_scale = alt.Scale(domain=[0, 17])
        x_enc = alt.X("WTN:Q", title="WTN (lower is better)", scale=x_scale)
        area = alt.Chart(band).mark_area(opacity=0.15, color="#4C78A8").encode(
            x=x_enc,
            y=alt.Y("lower:Q", title="UTR (higher is better)", scale=y_scale),
            y2="upper:Q",
        )
        line = alt.Chart(band).mark_line(color="#4C78A8", strokeWidth=2).encode(
            x=x_enc, y=alt.Y("expected:Q", scale=y_scale),
        )
        layers = [area, line]
        if sample is not None and not sample.empty:
            layers.append(
                alt.Chart(sample).mark_circle(size=18, opacity=0.3, color="#F58518").encode(
                    x=alt.X("wtn:Q", scale=x_scale),
                    y=alt.Y("utr:Q", scale=y_scale),
                    tooltip=[alt.Tooltip("wtn:Q", title="WTN"), alt.Tooltip("utr:Q", title="UTR")],
                )
            )
        st.altair_chart(alt.layer(*layers).properties(height=360), use_container_width=True)
        if sample is not None and not sample.empty:
            st.caption(f"Orange dots: {len(sample)} local mapped pairs (WTN vs UTR), profiled within 7 days.")
    except Exception:
        st.line_chart(band.set_index("WTN")[["lower", "expected", "upper"]])
        if sample is not None and not sample.empty:
            st.scatter_chart(sample, x="wtn", y="utr")
