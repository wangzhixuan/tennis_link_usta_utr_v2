import streamlit as st


def is_dark():
    try:
        theme = getattr(st.context, "theme", None)
        theme_type = getattr(theme, "type", None)
        if theme_type is None and theme is not None:
            try:
                theme_type = theme.get("type")
            except Exception:
                pass
        if theme_type:
            return str(theme_type).lower() == "dark"
    except Exception:
        pass
    try:
        return str(st.get_option("theme.base") or "").lower() == "dark"
    except Exception:
        return False
