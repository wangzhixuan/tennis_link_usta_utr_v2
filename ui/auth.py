import streamlit as st


def ensure_login_checked():
    if not st.session_state.get("_login_checked"):
        st.session_state._usta_login = check_usta_login()
        st.session_state._utr_login = check_utr_login()
        st.session_state._login_checked = True


def check_usta_login() -> bool:
    """Check if the persistent Playwright context has a valid www.usta.com session."""
    from playwright.sync_api import sync_playwright
    from scripts.service.utr_scraper import PLAYWRIGHT_USER_DIR
    try:
        with sync_playwright() as p:
            with p.chromium.launch_persistent_context(PLAYWRIGHT_USER_DIR, headless=True) as context:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto("https://www.usta.com/en/home/play/player-search/profile.html#?uaid=2019015217&tab=results",
                           wait_until="domcontentloaded", timeout=15000)
                page.wait_for_timeout(3000)
                sign_in = page.query_selector("text=SIGN IN")
                return sign_in is None or not sign_in.is_visible()
    except Exception:
        return False


def check_utr_login() -> bool:
    """Check if the persistent Playwright context has a valid UTR JWT."""
    from playwright.sync_api import sync_playwright
    from scripts.service.utr_scraper import PLAYWRIGHT_USER_DIR
    try:
        with sync_playwright() as p:
            with p.chromium.launch_persistent_context(PLAYWRIGHT_USER_DIR, headless=True) as context:
                cookies = context.cookies("https://api.utrsports.net")
                return any(c["name"] == "jwt" for c in cookies)
    except Exception:
        return False


def open_login_browser(service: str):
    """Open a headed browser for manual login to USTA or UTR."""
    from playwright.sync_api import sync_playwright
    from scripts.service.utr_scraper import PLAYWRIGHT_USER_DIR
    url = "https://www.usta.com/en/home/play/player-search/profile.html#?uaid=2019015217" if service == "USTA" \
        else "https://app.utrsports.net/login"
    with sync_playwright() as p:
        with p.chromium.launch_persistent_context(PLAYWRIGHT_USER_DIR, headless=False) as context:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            st.info(f"{service} browser opened. Complete login and close the window.")
            try:
                page.wait_for_event("close", timeout=120000)
            except Exception:
                pass
            st.success(f"{service} login attempt completed. Check status again.")
