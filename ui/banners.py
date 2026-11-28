import streamlit as st

from scripts.service.render import format_duration
from scripts.service.utr_scraper import UTRScraper


@st.fragment(run_every=1)
def render_utr_rate_limit_banner():
    """Live UTR status banner (429 cooldown or rounded-rating degradation)."""
    if UTRScraper.is_rate_limited():
        remaining = UTRScraper.rate_limit_remaining()
        st.warning(
            "**UTR API rate limit active.** All UTR API queries are halted for "
            f"**{format_duration(remaining)}**. Cached UTR data is still shown where available.",
            icon="⏸️",
        )
        return
    if UTRScraper.is_precision_degraded():
        st.warning(
            "**UTR's profile endpoint is returning rounded ratings** (`5.xx`). "
            "The app falls back to the search endpoint for precise decimals and "
            "keeps cached precise values. If a value still shows `x.00`, "
            "refresh profiles or retry later.",
            icon="⚠️",
        )
