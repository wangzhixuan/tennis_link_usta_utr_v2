import re
import os
import csv
import math
import datetime
import difflib
import logging
from typing import Optional
from scripts.service.config import GOLDEN_MAPPING_PATH
from scripts.service.db import (get_mapping, save_mapping, save_utr_cache,
                        get_utr_player_profile, delete_mapping)
from scripts.service.utr_scraper import UTRScraper

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

STATE_ABBREV = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY"
}

NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}

# Empirical WTN -> UTR relationship. Refit on local mapped pairs whose WTN and UTR
# were profiled within 7 days of each other (n=1414):
#   UTR ≈ 15.3267 - 0.35825 * WTN, corr -0.921, residual sd ≈ 0.700
# WTN is lower-is-better, UTR higher-is-better. A Gaussian likelihood is used as a
# soft tie-breaker when ranking candidate pairs (never a hard reject).
WTN_UTR_INTERCEPT = 15.3267
WTN_UTR_SLOPE = -0.35825
WTN_UTR_RESID_SD = 0.70
# Rating compatibility is only a soft tie-breaker when ranking candidates. This
# threshold is used by the UI to draw the "plausible band" in the WTN<->UTR chart.
RATING_MIN_COMPATIBILITY = 0.05

# UTR's public endpoints are aggressively rate-limited. Avoid re-fetching profiles
# for every same-name candidate, and only deep-check the best few with match history.
MAX_CANDIDATE_PROFILE_FETCHES = 3
MAX_CIRCLE_CANDIDATES = 3


class PlayerMatcher:
    def __init__(self, utr_scraper: UTRScraper):
        self.utr_scraper = utr_scraper

    @staticmethod
    def load_golden_mapping() -> tuple[dict, dict]:
        """Load golden mapping CSV into lookup dicts: utr_by_usta and usta_by_utr."""
        utr_by_usta = {}
        usta_by_utr = {}
        path = GOLDEN_MAPPING_PATH
        if not os.path.exists(path):
            logger.debug(f"Golden mapping file not found: {path}")
            return utr_by_usta, usta_by_utr
        try:
            with open(path, "r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    usta_id = row.get("usta_id", "").strip()
                    utr_id = row.get("utr_id", "").strip()
                    if usta_id and utr_id:
                        utr_by_usta[usta_id] = utr_id
                        usta_by_utr[utr_id] = usta_id
            logger.info(f"Loaded {len(utr_by_usta)} golden mappings.")
        except Exception as e:
            logger.warning(f"Failed to load golden mapping: {e}")
        return utr_by_usta, usta_by_utr

    @staticmethod
    def _abbrev_state(state: str) -> str:
        s = state.strip().lower()
        if len(s) == 2:
            return s.upper()
        return STATE_ABBREV.get(s, s.upper())

    def normalize_name(self, name: str) -> str:
        if not name:
            return ""
        name = re.sub(r"[.,;:!?'\"]+", "", name).lower().strip()
        parts = name.split()
        parts = [p for p in parts if p not in NAME_SUFFIXES]
        if len(parts) > 2 and (len(parts[1]) <= 2 or parts[1].endswith(".")):
            parts.pop(1)
        return " ".join(parts).strip()

    def name_similarity(self, name1: str, name2: str) -> float:
        n1 = self.normalize_name(name1)
        n2 = self.normalize_name(name2)
        score = difflib.SequenceMatcher(None, n1, n2).ratio()
        # Also try reversed word order (handles "Last First" vs "First Last")
        parts = n1.split()
        if len(parts) == 2:
            rev = f"{parts[1]} {parts[0]}"
            score = max(score, difflib.SequenceMatcher(None, rev, n2).ratio())
        return score

    def location_score(self, city1, state1, city2, state2) -> float:
        if not state1 or not state2:
            return 0.5

        s1 = self._abbrev_state(state1)
        s2 = self._abbrev_state(state2)
        state_match = s1 == s2

        if not state_match:
            return 0.1 if city1 or city2 else 0.3

        if not city1 or not city2:
            return 0.8

        c1 = city1.strip().lower()
        c2 = city2.strip().lower()

        if c1 == c2:
            return 1.0

        city_sim = difflib.SequenceMatcher(None, c1, c2).ratio()
        if city_sim > 0.8:
            return 0.95

        return 0.75

    @staticmethod
    def rating_compatibility(wtn, utr) -> Optional[float]:
        """
        Likelihood (0..1) that a UTR rating is consistent with a WTN rating.

        Uses the empirical mapping UTR ≈ 16.845 - 0.3956*WTN with a Gaussian
        residual model. Returns None when either rating is missing/zero so the
        check is simply skipped rather than penalising unknown players.
        """
        try:
            wtn = float(wtn)
            utr = float(utr)
        except (TypeError, ValueError):
            return None
        if wtn <= 0 or utr <= 0:
            return None
        expected = WTN_UTR_INTERCEPT + WTN_UTR_SLOPE * wtn
        expected = max(1.0, min(16.5, expected))
        z = (utr - expected) / WTN_UTR_RESID_SD
        return math.exp(-0.5 * z * z)

    def find_utr_profile(
        self,
        usta_player: dict,
        tournament_players: list = None,
        no_cross_ref: bool = False,
        ignore_cache: bool = False,
        exclude_utr_ids: set = None,
        validate_cached: bool = False,
        cache_only: bool = False,
    ) -> Optional[dict]:
        """
        Finds the matching UTR profile for a given USTA player dict.
        
        Parameters:
        - usta_player: dict containing 'name', 'usta_id', 'city', 'state', etc.
        - tournament_players: list of dicts of other players in this tournament
                             (used for circle of competition heuristics)
        - no_cross_ref: whether to skip tournament opponent cross-referencing
        - ignore_cache: if True, skips local database cache to force re-search
        - exclude_utr_ids: set of UTR IDs to exclude (e.g. dead/changed 404 IDs)
        - validate_cached: if True, verifies cached UTR ID still exists on UTR Sports
        - cache_only: if True, use only the local cache and never call UTR (rate-limited mode)
        """
        usta_id = usta_player["usta_id"]
        usta_name = usta_player["name"]
        hometown_city = usta_player.get("city")
        hometown_state = usta_player.get("state")
        
        excluded = {str(x) for x in exclude_utr_ids} if exclude_utr_ids else set()

        # Level 1: Check local cache, but validate it before trusting it.
        # A cached mapping is ignored if its UTR rating is missing/0 or if the
        # WTN/UTR pair is implausible. Manual corrections stay authoritative.
        if not ignore_cache:
            cached_mapping = get_mapping(usta_id)
            if cached_mapping and str(cached_mapping.get("utr_id")) not in excluded:
                utr_id = str(cached_mapping["utr_id"])
                method = str(cached_mapping.get("match_method") or "").lower()
                cached_profile = get_utr_player_profile(utr_id)

                invalid_reason = None
                if method != "manual_correct" and cached_profile:
                    # Validity is based on identity (name), not on rating compatibility.
                    cached_name = cached_profile.get("name") or ""
                    name_sim = self.name_similarity(usta_name, cached_name)
                    cached_utr = cached_profile.get("utr_singles")
                    try:
                        cached_utr_f = float(cached_utr) if cached_utr is not None else None
                    except (TypeError, ValueError):
                        cached_utr_f = None

                    if name_sim < 0.75:
                        invalid_reason = (
                            f"cached profile name '{cached_name}' doesn't match "
                            f"(similarity {name_sim:.2f})"
                        )
                    elif (cached_utr_f is None or cached_utr_f <= 0) and name_sim < 0.9:
                        invalid_reason = f"cached UTR rating is missing/0 ({cached_utr})"

                if validate_cached and not self.utr_scraper.check_profile_exists(utr_id):
                    invalid_reason = "profile no longer exists (404)"

                if invalid_reason and method != "manual_correct":
                    logger.warning(
                        f"Ignoring cached mapping USTA {usta_id} -> UTR {utr_id}: "
                        f"{invalid_reason}. Re-matching..."
                    )
                    excluded.add(utr_id)
                    try:
                        delete_mapping(usta_id)
                    except Exception:
                        pass
                else:
                    logger.info(f"Cache HIT for USTA ID {usta_id} -> UTR ID {utr_id}")
                    return {
                        "utr_id": utr_id,
                        "confidence": cached_mapping["confidence"],
                        "match_method": "cached",
                        "source": "local_db",
                        "name": cached_profile.get("name") if cached_profile else None,
                        "city": cached_profile.get("city") if cached_profile else None,
                        "state": cached_profile.get("state") if cached_profile else None,
                        "utr_singles": cached_profile.get("utr_singles") if cached_profile else None,
                        "utr_doubles": cached_profile.get("utr_doubles") if cached_profile else None,
                    }

        if cache_only:
            logger.info(f"Cache-only mode (UTR rate-limited): no cached mapping for {usta_name}")
            return None

        # Level 2: Search UTR and Apply Name & Location matching
        candidates = self.utr_scraper.search_players(usta_name, city=hometown_city, state=hometown_state)
        if not candidates:
            # Try a broader search by splitting name if we have middle name/hyphen
            parts = usta_name.split()
            if len(parts) > 2:
                broad_name = f"{parts[0]} {parts[-1]}"
                logger.info(f"No exact name results. Trying broad search for: {broad_name}")
                candidates = self.utr_scraper.search_players(broad_name, city=hometown_city, state=hometown_state)
        
        if excluded and candidates:
            candidates = [c for c in candidates if str(c.get("utr_id")) not in excluded]

        if not candidates:
            logger.warning(f"No UTR candidates found for player: {usta_name}")
            return None

        # Most promising name+location candidates first so the profile-fetch budget
        # is spent on the likely matches.
        candidates.sort(
            key=lambda c: (
                self.name_similarity(usta_name, c.get("name") or "") * 0.6
                + self.location_score(hometown_city, hometown_state,
                                      c.get("city"), c.get("state")) * 0.4
            ),
            reverse=True,
        )

        scored_candidates = []
        profile_fetches = 0
        for cand in candidates:
            if str(cand.get("utr_id")) in excluded:
                continue

            # 1. Name match score
            name_sim = self.name_similarity(usta_name, cand["name"])
            if name_sim < 0.6:
                # Name is too different, skip this candidate
                continue

            # 2. Resolve a usable UTR rating. Search results often report 0.0 for
            # unrated players. Use the local profile cache first; only fetch a
            # limited number of candidate profiles to avoid burning the UTR quota.
            try:
                cand_utr_f = float(cand.get("utr_singles")) if cand.get("utr_singles") is not None else None
            except (TypeError, ValueError):
                cand_utr_f = None
            if cand_utr_f is None or cand_utr_f <= 0:
                cached_prof = get_utr_player_profile(str(cand["utr_id"]))
                if cached_prof and cached_prof.get("utr_singles") is not None:
                    prof = cached_prof
                elif name_sim >= 0.7 and profile_fetches < MAX_CANDIDATE_PROFILE_FETCHES:
                    profile_fetches += 1
                    try:
                        prof = self.utr_scraper.get_player_profile(cand["utr_id"])
                    except Exception:
                        prof = None
                else:
                    prof = None
                if prof:
                    cand["utr_singles"] = prof.get("utr_singles")
                    cand["utr_doubles"] = prof.get("utr_doubles")
                    cand["name"] = prof.get("name") or cand["name"]
                    cand["city"] = prof.get("city") or cand.get("city")
                    cand["state"] = prof.get("state") or cand.get("state")
                    try:
                        cand_utr_f = float(cand["utr_singles"]) if cand["utr_singles"] is not None else None
                    except (TypeError, ValueError):
                        cand_utr_f = None
            if cand_utr_f is None or cand_utr_f <= 0:
                logger.info(
                    f"Skipping {cand.get('name')} for {usta_name}: no usable UTR rating "
                    f"(got {cand.get('utr_singles')})"
                )
                continue

            # 3. Rating compatibility — used only as a soft tie-breaker (never a hard reject)
            rating_score = self.rating_compatibility(
                usta_player.get("wtn_singles"), cand_utr_f
            )

            # 4. Location match score
            loc_score = self.location_score(
                hometown_city, hometown_state,
                cand.get("city"), cand.get("state")
            )

            # Base confidence from name + location; ratings nudge it slightly so
            # that, between similar candidates, the more plausible WTN/UTR wins.
            confidence = (name_sim * 0.6) + (loc_score * 0.4)
            if rating_score is not None:
                confidence *= (0.9 + 0.1 * rating_score)

            scored_candidates.append({
                "candidate": cand,
                "base_confidence": confidence,
                "confidence": confidence,
                "rating_compatibility": rating_score,
                "match_method": "name_geo"
            })

        if not scored_candidates:
            logger.warning(f"No qualified candidates (by name similarity) for {usta_name}")
            return None

        scored_candidates.sort(key=lambda x: x["confidence"], reverse=True)

        # Level 3: Tournament Circle Heuristic (Deep Match History Verification)
        # Only run if we have candidates and have tournament_players to compare against
        if no_cross_ref:
            logger.info(f"Skipping cross-reference matching for {usta_name} (--no-cross-ref)")
        elif len(scored_candidates) > 1 or (scored_candidates and scored_candidates[0]["confidence"] < 0.9):
            if tournament_players:
                # Compile other players' names and USTA IDs in the tournament
                other_names = {self.normalize_name(p["name"]) for p in tournament_players if p["usta_id"] != usta_id}
                other_usta_ids = {p["usta_id"] for p in tournament_players if p["usta_id"] != usta_id}
                
                # Load golden mapping for known UTR_ID -> USTA_ID cross-reference
                utr_by_usta, usta_by_utr = self.load_golden_mapping()
                
                circle_candidates = scored_candidates[:MAX_CIRCLE_CANDIDATES]
                logger.info(f"Running Match History Circle heuristic for {usta_name} against {len(circle_candidates)} candidates...")
                for item in circle_candidates:
                    cand = item["candidate"]
                    matches = self.utr_scraper.get_player_matches(cand["utr_id"])
                    
                    circle_matches = 0
                    cross_ref_matches = 0
                    
                    for m in matches:
                        m_opp_normalized = self.normalize_name(m["opponent_name"])
                        opp_utr_id = m.get("opponent_utr_id")
                        
                        # Method A: Opponent name matches a tournament participant
                        if m_opp_normalized in other_names:
                            circle_matches += 1
                            logger.info(f"Circle match: {usta_name}'s candidate {cand['name']} played '{m['opponent_name']}' (in tournament)")
                        
                        # Method B: Opponent UTR ID is in golden mapping -> known USTA ID
                        # Check if that USTA ID is also in this tournament
                        if opp_utr_id and opp_utr_id in usta_by_utr:
                            known_usta_id = usta_by_utr[opp_utr_id]
                            if known_usta_id in other_usta_ids:
                                cross_ref_matches += 1
                                logger.info(f"Cross-ref MATCH! Opponent UTR {opp_utr_id} (USTA {known_usta_id}) is in same tournament!")
                    
                    total_boost = 0
                    if circle_matches > 0:
                        total_boost += 0.35 + (0.05 * circle_matches)
                    if cross_ref_matches > 0:
                        total_boost += 0.40 + (0.05 * cross_ref_matches)
                    
                    if total_boost > 0:
                        item["confidence"] = min(0.99, item["confidence"] + total_boost)
                        item["match_method"] = "match_history_circle"
                        logger.info(f"Boosted confidence to {item['confidence']:.2f} for {cand['name']} (circle={circle_matches}, xref={cross_ref_matches})")

        # Sort candidates by confidence score descending
        scored_candidates.sort(key=lambda x: x["confidence"], reverse=True)
        best_match = scored_candidates[0]
        
        # Save mapping if confidence is high enough (e.g., > 0.75)
        # If it's a very high match, mark as highly trusted.
        if best_match["confidence"] >= 0.75:
            cand = best_match["candidate"]
            save_mapping(
                usta_id=usta_id,
                utr_id=cand["utr_id"],
                match_method=best_match["match_method"],
                confidence=best_match["confidence"]
            )
            # Also update/save details to cache
            save_utr_cache(
                utr_id=cand["utr_id"],
                name=cand["name"],
                city=cand.get("city"),
                state=cand.get("state"),
                utr_singles=cand.get("utr_singles"),
                utr_doubles=cand.get("utr_doubles")
            )
            logger.info(f"Saved high-confidence match ({best_match['confidence']:.2f}): {usta_name} -> UTR ID {cand['utr_id']}")

        return {
            "utr_id": best_match["candidate"]["utr_id"],
            "name": best_match["candidate"]["name"],
            "city": best_match["candidate"].get("city"),
            "state": best_match["candidate"].get("state"),
            "utr_singles": best_match["candidate"].get("utr_singles"),
            "utr_doubles": best_match["candidate"].get("utr_doubles"),
            "confidence": best_match["confidence"],
            "match_method": best_match["match_method"],
            "source": "search"
        }

    def rematch_player(
        self,
        usta_player: dict,
        tournament_players: list = None,
        no_cross_ref: bool = False,
        exclude_utr_ids: set = None,
    ) -> Optional[dict]:
        """
        Forces a fresh search for a player's UTR profile, ignoring any cached mapping.
        Used when the previously mapped UTR ID no longer exists (e.g. merged, changed, or deleted).
        Excludes known dead/changed UTR IDs from candidate results.
        If a qualified match is found, updates player_mappings with the new UTR ID.
        """
        usta_id = usta_player.get("usta_id")
        excluded = set(str(x) for x in exclude_utr_ids) if exclude_utr_ids else set()
        old_mapping = get_mapping(usta_id) if usta_id else None
        if old_mapping and old_mapping.get("utr_id"):
            excluded.add(str(old_mapping["utr_id"]))

        logger.info(
            f"Auto re-matching player '{usta_player.get('name')}' (USTA ID: {usta_id}, "
            f"excluding dead UTR IDs: {excluded})..."
        )

        match = self.find_utr_profile(
            usta_player=usta_player,
            tournament_players=tournament_players,
            no_cross_ref=no_cross_ref,
            ignore_cache=True,
            exclude_utr_ids=excluded,
        )

        if match:
            logger.info(
                f"Successfully re-matched '{usta_player.get('name')}': new UTR ID {match['utr_id']} "
                f"(confidence={match['confidence']:.2f}, method={match['match_method']})"
            )
        else:
            logger.warning(f"Could not find a replacement UTR profile for '{usta_player.get('name')}'.")

        return match

    # ── Bootstrap: cross-source match correlation ──────────────────────────

    @staticmethod
    def _normalize_score(score) -> tuple:
        """
        Canonicalize a tennis score string into an order/orientation-insensitive key.
        '6-3 6-2' -> ((3,6),(2,6)); tiebreak brackets are ignored. Returns () if unusable.
        """
        if not score:
            return ()
        s = str(score).lower()
        s = re.sub(r"\[[^\]]*\]", " ", s)      # drop tiebreak brackets
        s = re.sub(r"[^0-9\-\s]", " ", s)
        sets = []
        for tok in s.split():
            m = re.match(r"(\d+)-(\d+)", tok)
            if m:
                sets.append(tuple(sorted((int(m.group(1)), int(m.group(2))))))
        return tuple(sorted(sets))

    @staticmethod
    def _match_date(value) -> Optional[datetime.date]:
        if not value:
            return None
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(value))
        if m:
            try:
                return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
        return None

    def pair_from_match_histories(
        self,
        usta_matches: list,
        utr_matches: list,
        usta_profile_by_id: dict = None,
        utr_profile_by_id: dict = None,
        name_threshold: float = 0.75,
        date_tolerance_days: int = 1,
        min_confidence: float = 0.85,
        require_name_match: bool = True,
    ) -> list:
        """
        Correlate a player's USTA match history with their UTR match history and emit
        confident (usta_id, utr_id) opponent pairs.

        A pair is only produced when the SAME physical match is found on both sides:
        matching match date (± tolerance) AND matching score, with a reasonable opponent
        name match. Opponent residence (city/state) is used to corroborate when available.
        """
        results = []
        for um in usta_matches:
            u_date = self._match_date(um.get("date"))
            u_score = self._normalize_score(um.get("score"))
            u_opp = um.get("opponent_usta_id")
            if not u_date or not u_score or not u_opp:
                continue

            for tm in utr_matches:
                t_opp = tm.get("opponent_utr_id")
                if not t_opp:
                    continue
                t_date = self._match_date(tm.get("date"))
                t_score = self._normalize_score(tm.get("score"))
                if not t_date or t_score != u_score:
                    continue
                if abs((u_date - t_date).days) > date_tolerance_days:
                    continue

                name_sim = self.name_similarity(
                    um.get("opponent_name") or "", tm.get("opponent_name") or ""
                )

                uc = (usta_profile_by_id or {}).get(str(u_opp), {}) if usta_profile_by_id else {}
                tc = (utr_profile_by_id or {}).get(str(t_opp), {}) if utr_profile_by_id else {}

                loc = None
                if uc or tc:
                    loc = self.location_score(
                        uc.get("city"), uc.get("state"), tc.get("city"), tc.get("state")
                    )

                rating_score = self.rating_compatibility(
                    uc.get("wtn_singles"), tc.get("utr_singles")
                )

                if require_name_match and name_sim < name_threshold and (loc is None or loc < 0.75):
                    continue

                # Date+score already prove the same physical match; name/residence
                # refine confidence, and ratings are a mild tie-breaker.
                if loc is not None:
                    confidence = 0.7 + 0.15 * min(name_sim, 1.0) + 0.15 * loc
                else:
                    confidence = 0.7 + 0.3 * min(name_sim, 1.0)
                if rating_score is not None:
                    confidence *= (0.9 + 0.1 * rating_score)

                if confidence < min_confidence:
                    continue

                results.append({
                    "usta_id": str(u_opp),
                    "utr_id": str(t_opp),
                    "name": um.get("opponent_name") or tm.get("opponent_name"),
                    "confidence": round(confidence, 3),
                    "name_similarity": round(name_sim, 3),
                    "location_score": loc,
                    "rating_compatibility": (round(rating_score, 3) if rating_score is not None else None),
                    "date": u_date.isoformat(),
                    "score": um.get("score"),
                    "event": um.get("event"),
                    "match_method": "match_history_date_score",
                })

        # Keep the best-scoring pair per USTA ID and per UTR ID (one-to-one).
        by_pair = {}
        for r in results:
            key = (r["usta_id"], r["utr_id"])
            if key not in by_pair or r["confidence"] > by_pair[key]["confidence"]:
                by_pair[key] = r

        by_usta = {}
        for r in by_pair.values():
            cur = by_usta.get(r["usta_id"])
            if cur is None or r["confidence"] > cur["confidence"]:
                by_usta[r["usta_id"]] = r

        by_utr = {}
        for r in by_usta.values():
            cur = by_utr.get(r["utr_id"])
            if cur is None or r["confidence"] > cur["confidence"]:
                by_utr[r["utr_id"]] = r

        return list(by_utr.values())
