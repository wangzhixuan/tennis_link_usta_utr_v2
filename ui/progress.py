import re

import streamlit as st

_STEP_RE = re.compile(r"^\[(\d+)/(\d+)\]")


def start_progress(status, initial_text="Starting..."):
    """Create a progress bar and a log callback that also advances the bar.

    The pipeline logs per-player lines like "[3/48] Player Name"; those drive
    the bar. Other messages are still written to the status panel.
    """
    bar = st.progress(0.0, text=initial_text)

    def log(message):
        text = str(message)
        status.write(text)
        match = _STEP_RE.match(text.strip())
        if match:
            done, total = int(match.group(1)), int(match.group(2))
            if total > 0:
                bar.progress(min(1.0, done / total),
                             text=f"{done}/{total} players")

    return bar, log


def finish_progress(bar, text="Done"):
    bar.progress(1.0, text=text)
