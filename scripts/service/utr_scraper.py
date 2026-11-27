import re
import os
import json
import time
import logging
import requests
from typing import Optional
from scripts.service.config import UTR_USER, UTR_PASS, PLAYWRIGHT_USER_DIR
from scripts.service.db import save_utr_player_profile, get_utr_player_profile

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.utrsports.net/v2/search/players"
PROFILE_URL = "https://api.utrsports.net/v1/player/{utr_id}/profile"
SESSION_URL = "https://app.utrsports.net"

# When UTR returns 429 we stop calling it for this long (shared across the process).
RATE_LIMIT_COOLDOWN_SECONDS = int(os.getenv("UTR_RATE_LIMIT_COOLDOWN", "300"))


class UTRProfileNotFoundError(Exception):
    """Raised or used when a UTR profile ID does not exist on UTR Sports (e.g. HTTP 404)."""
    pass


class UTRScraper:
    # Process-wide cooldown: once UTR returns 429, stop calling it for a while.
    _rate_limited_until = 0.0
    # UTR sometimes serves rounded ratings (display like "5.xx") instead of decimals.
    _precision_degraded = False

    @classmethod
    def reset_rate_limit(cls):
        cls._rate_limited_until = 0.0

    @classmethod
    def is_precision_degraded(cls) -> bool:
        return cls._precision_degraded

    @classmethod
    def reset_precision_degraded(cls):
        cls._precision_degraded = False

    @classmethod
    def is_rate_limited(cls) -> bool:
        return time.time() < cls._rate_limited_until

    @classmethod
    def rate_limit_remaining(cls) -> int:
        return max(0, int(round(cls._rate_limited_until - time.time())))

    @classmethod
    def _mark_rate_limited(cls):
        cls._rate_limited_until = time.time() + RATE_LIMIT_COOLDOWN_SECONDS
        mins, secs = divmod(RATE_LIMIT_COOLDOWN_SECONDS, 60)
        logger.warning(
            f"UTR rate limit hit (429). Pausing all UTR requests for {mins} min {secs}s."
        )

    def __init__(self, email=UTR_USER, password=UTR_PASS, jwt=None):
        self.email = email
        self.password = password
        self.session = requests.Session()
        self.auth_token = None
        self._no_cred_warned = False
        self._jwt_cache = jwt
        self._match_cache = {}
        self.last_status_code: Optional[int] = None
        self.last_profile_not_found: bool = False
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })

    def login_if_needed(self) -> bool:
        if not self.email or not self.password:
            if not self._no_cred_warned:
                logger.warning("No UTR credentials provided.")
                self._no_cred_warned = True
            return False
        if self.auth_token:
            return True

        logger.info("Logging into UTR API...")
        login_payload = {"email": self.email, "password": self.password}
        try:
            resp = self.session.post(
                f"{SESSION_URL}/api/auth/login",
                json=login_payload, timeout=15
            )
            if resp.status_code == 200:
                data = resp.json()
                self.auth_token = data.get("accessToken") or data.get("token")
                if self.auth_token:
                    self.session.headers["Authorization"] = f"Bearer {self.auth_token}"
                    logger.info("UTR login successful.")
                    return True
            logger.warning(f"UTR login failed: {resp.status_code}")
            return False
        except Exception as e:
            logger.warning(f"UTR login error: {e}")
            return False

    def search_players(self, name: str, city: str = None, state: str = None) -> list:
        logger.info(f"Searching UTR for: {name}")

        candidates = self._api_search(name, city=city, state=state)
        if candidates:
            return candidates

        parts = name.split()
        if len(parts) > 2:
            broad = f"{parts[0]} {parts[-1]}"
            logger.info(f"Broadening search: {broad}")
            candidates = self._api_search(broad, city=city, state=state)

        return candidates or []

    def search_and_enrich(self, name: str, city: str = None, state: str = None) -> list:
        candidates = self.search_players(name, city=city, state=state)
        for c in candidates:
            utr_s = c.get("utr_singles")
            utr_d = c.get("utr_doubles")
            if utr_s is None or utr_s == 0.0:
                profile = self.get_player_profile(c["utr_id"])
                if profile:
                    c["utr_singles"] = profile.get("utr_singles")
                    c["utr_doubles"] = profile.get("utr_doubles")
                    c["name"] = profile.get("name") or c["name"]
        return candidates

    def _ensure_jwt(self):
        if not self._jwt_cache:
            self._jwt_cache = self._get_jwt()
        return self._jwt_cache

    def check_profile_exists(self, utr_id: str) -> bool:
        """Check whether a UTR profile ID exists on UTR Sports (returns False if 404)."""
        if not utr_id or utr_id in ("N/A", "None", ""):
            return False
        if self.is_rate_limited():
            return True  # don't invalidate mappings while rate-limited
        try:
            resp = self.session.get(PROFILE_URL.format(utr_id=utr_id), timeout=8)
            if resp.status_code == 429:
                self._mark_rate_limited()
                return True
            return resp.status_code != 404
        except Exception:
            return True  # Network errors shouldn't be confused with 404

    def get_player_profile(self, utr_id: str, fallback_no_jwt=True) -> Optional[dict]:
        self.last_status_code = None
        self.last_profile_not_found = False
        if self.is_rate_limited():
            logger.warning(
                f"UTR is rate-limited; skipping profile {utr_id} "
                f"(retry in {self.rate_limit_remaining()}s)"
            )
            self.last_status_code = 429
            return None
        jwt = self._ensure_jwt()

        if not utr_id or utr_id in ("N/A", "None", ""):
            self.last_profile_not_found = True
            return None

        def _fetch(use_jwt):
            headers = {}
            if use_jwt and jwt:
                headers["Cookie"] = f"jwt={jwt}"
            return self.session.get(PROFILE_URL.format(utr_id=utr_id), headers=headers, timeout=10)

        # Try with JWT first (precise ratings). On 429, enter cooldown and stop.
        try:
            resp = _fetch(use_jwt=True)
            using_fallback = False
        except Exception as e:
            logger.warning(f"UTR profile request failed for {utr_id}: {e}")
            return None

        self.last_status_code = resp.status_code
        if resp.status_code == 429:
            self._mark_rate_limited()
            return None
        if resp.status_code == 404:
            self.last_profile_not_found = True
            logger.warning(
                f"UTR profile ID {utr_id} does not exist (HTTP 404). "
                f"The user profile ID may have changed or been merged."
            )
            return None

        if resp.status_code != 200:
            logger.warning(f"UTR profile returned {resp.status_code} for {utr_id}")
            return None

        try:
            data = resp.json()
            if not data or not isinstance(data, dict) or data.get("error"):
                self.last_profile_not_found = True
                logger.warning(f"UTR profile for {utr_id} returned invalid/empty data.")
                return None

            loc = data.get("location") or {}
            result = {
                "utr_id": str(utr_id),
                "name": data.get("displayName"),
                "city": loc.get("cityName"),
                "state": loc.get("stateAbbr") or loc.get("stateName"),
                "utr_singles": data.get("singlesUtr"),
                "utr_doubles": data.get("doublesUtr"),
                "total_matches": data.get("totalResults"),
                "nationality": data.get("locationNationality"),
            }

            display = data.get("singlesUtrDisplay") or data.get("myUtrSinglesDisplay")
            precision_hidden = "xx" in str(display or "").lower()
            if precision_hidden:
                if not type(self)._precision_degraded:
                    type(self)._precision_degraded = True
                    logger.warning(
                        "UTR is returning rounded ratings (display like 5.xx); "
                        "keeping cached precise values where available."
                    )
            elif type(self)._precision_degraded:
                type(self)._precision_degraded = False

            def _precise(value):
                try:
                    f = float(value)
                    return f > 0 and f != int(f)
                except (TypeError, ValueError):
                    return False

            existing = get_utr_player_profile(str(utr_id))
            if precision_hidden:
                # The profile endpoint now rounds ratings ("5.xx"), but the search
                # endpoint still returns precise decimals. Look up this exact ID even
                # when a precise value is cached, so explicit refreshes can update it.
                try:
                    candidates = self.search_players(
                        result.get("name") or "",
                        city=result.get("city"), state=result.get("state"))
                    exact = next(
                        (c for c in candidates
                         if str(c.get("utr_id")) == str(utr_id)), None)
                    if exact:
                        if exact.get("utr_singles") is not None:
                            result["utr_singles"] = exact["utr_singles"]
                        if exact.get("utr_doubles") is not None:
                            result["utr_doubles"] = exact["utr_doubles"]
                        logger.info(
                            f"UTR profile for {result['name']} was rounded; using "
                            f"search rating S={result['utr_singles']} "
                            f"D={result['utr_doubles']}")
                except Exception as exc:
                    logger.debug(
                        f"UTR precise-rating search failed for {utr_id}: {exc}")

            if existing:
                if (_precise(existing.get("utr_singles"))
                        and not _precise(result["utr_singles"])):
                    result["utr_singles"] = existing["utr_singles"]
                if (_precise(existing.get("utr_doubles"))
                        and not _precise(result["utr_doubles"])):
                    result["utr_doubles"] = existing["utr_doubles"]

            save_utr_player_profile(
                utr_id=result["utr_id"], name=result["name"],
                city=result["city"], state=result["state"],
                utr_singles=result["utr_singles"],
                utr_doubles=result["utr_doubles"],
            )
            tag = " (no-JWT fallback)" if using_fallback else ""
            logger.info(f"UTR profile: {result['name']} S={result['utr_singles']} D={result['utr_doubles']}{tag}")
            return result
        except Exception as e:
            logger.warning(f"UTR profile parse error for {utr_id}: {e}")
            return None

    def get_latest_player_rating(
        self,
        utr_id: str,
        usta_player: dict = None,
        matcher = None,
        fallback_no_jwt: bool = True,
    ) -> Optional[dict]:
        """
        Fetch the latest UTR profile/rating for utr_id.
        If the profile returns 404 (user does not exist / ID changed) and usta_player + matcher
        are provided, automatically triggers re-matching to find the new UTR ID.
        """
        profile = self.get_player_profile(utr_id, fallback_no_jwt=fallback_no_jwt)
        if profile:
            return profile

        if self.last_profile_not_found and usta_player and matcher:
            logger.warning(
                f"UTR ID {utr_id} not found for player '{usta_player.get('name')}'. "
                f"Auto-triggering search for updated UTR ID..."
            )
            new_match = matcher.rematch_player(usta_player, exclude_utr_ids={str(utr_id)})
            if new_match and new_match.get("utr_id"):
                new_utr_id = str(new_match["utr_id"])
                logger.info(
                    f"Auto-discovered new UTR ID {new_utr_id} for '{usta_player.get('name')}'. "
                    f"Fetching latest rating..."
                )
                new_profile = self.get_player_profile(new_utr_id, fallback_no_jwt=fallback_no_jwt)
                if new_profile:
                    return new_profile
                return {
                    "utr_id": new_utr_id,
                    "name": new_match.get("name"),
                    "city": new_match.get("city"),
                    "state": new_match.get("state"),
                    "utr_singles": new_match.get("utr_singles"),
                    "utr_doubles": new_match.get("utr_doubles"),
                    "match_method": new_match.get("match_method"),
                    "confidence": new_match.get("confidence"),
                }

        return None

    def _api_search(self, name: str, city: str = None, state: str = None) -> list:
        if self.is_rate_limited():
            logger.warning(
                f"UTR is rate-limited; skipping search for '{name}' "
                f"(retry in {self.rate_limit_remaining()}s)"
            )
            return []
        params = {"query": name, "top": 10}
        jwt = self._ensure_jwt()
        headers = {"Cookie": f"jwt={jwt}"} if jwt else {}
        try:
            resp = self.session.get(SEARCH_URL, params=params, headers=headers, timeout=10)
            if resp.status_code in (401, 403) and headers:
                resp = self.session.get(SEARCH_URL, params=params, timeout=10)
            if resp.status_code == 429:
                self._mark_rate_limited()
                return []
            if resp.status_code != 200:
                return []

            data = resp.json()
            hits = data.get("hits", [])
            candidates = []

            for hit in hits:
                src = hit.get("source", {})
                pid = src.get("id")
                if pid is None:
                    continue

                display = src.get("displayName") or f"{src.get('firstName', '')} {src.get('lastName', '')}".strip()
                if not display:
                    continue

                loc = src.get("location") or {}
                city = loc.get("cityName") or (loc.get("display", "").split(",")[0].strip() if loc.get("display") else None)
                state = loc.get("stateName")

                singles = src.get("singlesUtr")
                doubles = src.get("doublesUtr")

                candidates.append({
                    "utr_id": str(pid),
                    "name": display,
                    "city": city,
                    "state": state,
                    "utr_singles": float(singles) if singles is not None else None,
                    "utr_doubles": float(doubles) if doubles is not None else None
                })

            logger.info(f"UTR API search found {len(candidates)} candidates.")
            return candidates
        except Exception as e:
            logger.debug(f"UTR API search error: {e}")
            return []

    def _get_jwt(self) -> Optional[str]:
        """Get JWT token from the persistent Playwright context cookie jar."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None
        try:
            with sync_playwright() as p:
                with p.chromium.launch_persistent_context(
                    PLAYWRIGHT_USER_DIR, headless=True
                ) as context:
                    cookies = context.cookies("https://api.utrsports.net")
                    for c in cookies:
                        if c["name"] == "jwt":
                            return c["value"]
        except Exception as e:
            logger.debug(f"JWT extraction error: {e}")
        return None

    @staticmethod
    def _utr_score_text(res: dict) -> Optional[str]:
        """Format a UTR result's per-set scores from the profile owner's perspective."""
        score = res.get("score") or {}
        is_winner = bool(res.get("isWinner"))
        sets = []
        for key in sorted(score.keys(), key=lambda k: int(k)):
            s = score.get(key) or {}
            w, l = s.get("winner"), s.get("loser")
            if (w is None and l is None) or (w == 0 and l == 0):
                continue
            owner, opp = (w, l) if is_winner else (l, w)
            sets.append(f"{owner}-{opp}")
        return " ".join(sets) if sets else None

    def get_player_match_history(self, utr_id: str) -> list:
        """
        Return every singles match in a player's UTR history (one entry per match/opponent),
        including date, score and outcome for cross-source match correlation.
        """
        cache_key = str(utr_id)
        if cache_key in self._match_cache:
            return self._match_cache[cache_key]
        if self.is_rate_limited():
            logger.warning(
                f"UTR is rate-limited; skipping match history for {utr_id} "
                f"(retry in {self.rate_limit_remaining()}s)"
            )
            return []
        jwt = self._ensure_jwt()
        if not jwt:
            logger.warning("No JWT available for UTR match history API.")
            return []

        logger.info(f"Fetching match history for UTR ID: {utr_id}")
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Cookie": f"jwt={jwt}",
        }
        try:
            resp = requests.get(
                f"https://api.utrsports.net/v4/player/{utr_id}/results?type=s",
                headers=headers, timeout=15
            )
            if resp.status_code == 429:
                self._mark_rate_limited()
                return []
            if resp.status_code != 200:
                logger.debug(f"UTR v4 results returned {resp.status_code}")
                return []

            data = resp.json()
            events = data.get("events", [])
            entries = []

            for ev in events:
                event_name = ev.get("name")
                match_results = ev.get("results", [])
                if not match_results:
                    for draw in ev.get("draws", []):
                        match_results.extend(draw.get("results", []))
                for res in match_results:
                    players = res.get("players") or {}
                    for side_key, player in players.items():
                        if not player or not player.get("id"):
                            continue
                        pid = str(player["id"])
                        if pid == utr_id:
                            continue
                        entries.append({
                            "opponent_utr_id": pid,
                            "opponent_name": f"{player.get('lastName', '')}, {player.get('firstName', '')}".strip(", "),
                            "opponent_first": player.get("firstName", ""),
                            "opponent_last": player.get("lastName", ""),
                            "singles_utr": player.get("singlesUtr"),
                            "gender": player.get("gender"),
                            "side": side_key,
                            "nationality": player.get("nationality"),
                            "date": res.get("date"),
                            "score": self._utr_score_text(res),
                            "win": res.get("isWinner"),
                            "outcome": res.get("outcome"),
                            "event": event_name,
                            "draw": (res.get("draw") or {}).get("name"),
                            "match_id": res.get("id"),
                        })

            logger.info(f"Found {len(entries)} match entries for UTR ID {utr_id}")
            self._match_cache[cache_key] = entries
            return entries
        except Exception as e:
            logger.debug(f"Match history error: {e}")
            return []

    def get_player_matches(self, utr_id: str) -> list:
        """Return a de-duplicated list of opponents (one entry per opponent)."""
        seen = set()
        unique = []
        for o in self.get_player_match_history(utr_id):
            if o["opponent_utr_id"] not in seen:
                seen.add(o["opponent_utr_id"])
                unique.append(o)
        return unique


if __name__ == "__main__":
    scraper = UTRScraper()
    res = scraper.search_players("Robert Jordan")
    print(f"Found {len(res)} results:")
    for r in res[:5]:
        print(f"  {r['name']:30s} | {r.get('city',''):15s} {r.get('state',''):2s} | UTR S: {r.get('utr_singles')} | ID: {r['utr_id']}")
