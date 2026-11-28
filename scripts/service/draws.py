"""Fetch and normalize USTA published draws (requires a PlayTennis sign-in)."""
import datetime
import json
import logging
import time
import urllib.parse

import requests
from playwright.sync_api import sync_playwright

from scripts.service.db import (get_mapping, get_utr_player_profile,
                                get_usta_player_profile, get_event_draw,
                                save_event_draw)
from scripts.service.matcher import PlayerMatcher
from scripts.service.usta_scraper import HEADERS, TOURNAMENT_ENDPOINT
from scripts.service.utr_scraper import PLAYWRIGHT_USER_DIR, UTRScraper

logger = logging.getLogger(__name__)

DRAW_ENDPOINT = "https://prd-usta-kube-tournamentdesk-public-api.clubspark.pro/"
TOURNAMENT_META_QUERY = """
query T($id: UUID!) {
  publishedTournament(id: $id) {
    id name selectionsPublished
    organisation { name urlSegment }
  }
}
"""
DRAW_QUERY = """
query TournamentPublicEventData($eventId: ID!, $tournamentId: ID!) {
  tournamentPublicEventData(eventId: $eventId, tournamentId: $tournamentId)
}
"""


class DrawAuthError(Exception):
    """The persistent browser session is not signed in to PlayTennis."""


def tournament_meta(tournament_id):
    """Public tournament name/slug/published flag."""
    resp = requests.post(
        TOURNAMENT_ENDPOINT,
        json={"query": TOURNAMENT_META_QUERY,
              "variables": {"id": str(tournament_id).lower()}},
        headers=HEADERS, timeout=20,
    )
    resp.raise_for_status()
    data = resp.json().get("data", {}).get("publishedTournament") or {}
    org = data.get("organisation") or {}
    return {
        "id": data.get("id") or str(tournament_id).upper(),
        "name": data.get("name") or "Unknown tournament",
        "slug": org.get("urlSegment") or "usta",
        "selections_published": bool(data.get("selectionsPublished")),
    }


def _playtennis_urls(meta, tournament_id):
    guid = str(tournament_id)
    draw_path = (f"/Competitions/{meta['slug']}/Tournaments/draws/{guid}")
    draw_url = "https://playtennis.usta.com" + draw_path
    signin_url = ("https://playtennis.usta.com/Account/SignIn?returnUrl="
                  + urllib.parse.quote(draw_path, safe=""))
    return draw_url, signin_url


def fetch_event_draw(tournament_id, event_id, headless=True, force=False):
    """
    Fetch one event's published draw. Uses the local DB cache unless force=True.
    Raises DrawAuthError if PlayTennis is not signed in and no cache exists.
    Returns a normalized dict: {tournament, event, draws}.
    """
    if not force:
        cached = get_event_draw(tournament_id, event_id)
        if cached:
            draw = cached["draw"]
            apply_utr_ratings(draw)
            draw["cached_at"] = cached["updated_at"]
            return draw

    meta = tournament_meta(tournament_id)
    draw_url, signin_url = _playtennis_urls(meta, tournament_id)

    with sync_playwright() as p:
        with p.chromium.launch_persistent_context(
                PLAYWRIGHT_USER_DIR, headless=headless) as context:
            page = context.pages[0] if context.pages else context.new_page()
            token_holder = {"value": None}

            def on_request(req):
                if "clubspark.pro" in req.url:
                    auth = req.headers.get("authorization")
                    if auth:
                        token_holder["value"] = auth

            page.on("request", on_request)
            # SignIn refreshes the PlayTennis session token when already logged in.
            page.goto(signin_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(3500)
            if not token_holder["value"]:
                page.goto(draw_url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(3500)
            token = token_holder["value"]

            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = token
            resp = page.request.post(
                DRAW_ENDPOINT,
                data=json.dumps({"query": DRAW_QUERY,
                                 "variables": {"eventId": str(event_id),
                                               "tournamentId": str(tournament_id)}}),
                headers=headers,
            )
            if resp.status in (401, 403):
                raise DrawAuthError("Sign in to PlayTennis to view draws.")
            try:
                payload = resp.json()
            except Exception as exc:
                raise RuntimeError(f"Draw response was not JSON: {exc}") from exc
            event_data = ((payload.get("data") or {})
                          .get("tournamentPublicEventData"))
            if not event_data:
                errors = payload.get("errors") or []
                if any(e.get("extensions", {}).get("code") == "UNAUTHENTICATED"
                       for e in errors):
                    raise DrawAuthError("Sign in to PlayTennis to view draws.")
                raise RuntimeError(
                    f"Draw data unavailable: {errors[0].get('message') if errors else 'empty response'}"
                )

    normalized = normalize_draw(event_data, meta, tournament_id, event_id)
    save_event_draw(tournament_id, event_id, normalized)
    return normalized


def signin_playtennis(tournament_id, headless=False, timeout_ms=180000):
    """Open a visible PlayTennis sign-in browser and wait until it authenticates."""
    meta = tournament_meta(tournament_id)
    _, signin_url = _playtennis_urls(meta, tournament_id)
    token = {"value": None}
    with sync_playwright() as p:
        with p.chromium.launch_persistent_context(
                PLAYWRIGHT_USER_DIR, headless=headless) as context:
            page = context.pages[0] if context.pages else context.new_page()

            def on_request(req):
                if "clubspark.pro" in req.url:
                    auth = req.headers.get("authorization")
                    if auth:
                        token["value"] = auth

            page.on("request", on_request)
            page.goto(signin_url, wait_until="domcontentloaded", timeout=90000)
            deadline = time.time() + timeout_ms / 1000.0
            while time.time() < deadline:
                if token["value"]:
                    return True
                try:
                    if page.query_selector("text=SIGN OUT"):
                        return True
                except Exception:
                    pass
                page.wait_for_timeout(1000)
    return bool(token["value"])


def _participant_info(participant):
    person = participant.get("person") or {}
    usta_id = None
    for oid in person.get("personOtherIds") or []:
        if str(oid.get("uniqueOrganisationName") or "").upper() == "USTA":
            usta_id = str(oid.get("personId"))
            break
    addresses = person.get("addresses") or []
    address = addresses[0] if addresses else {}
    name = participant.get("participantName")
    if not name:
        name = " ".join(p for p in (person.get("standardGivenName"),
                                    person.get("standardFamilyName")) if p)

    wtn = None
    for r in (participant.get("ratings") or {}).get("SINGLES") or []:
        if str(r.get("scaleName") or "").upper() == "WTN":
            wtn = (r.get("scaleValue") or {}).get("wtnRating")
            break
    try:
        wtn = float(wtn) if wtn is not None else None
    except (TypeError, ValueError):
        wtn = None

    utr_id = None
    utr = None
    if usta_id:
        mapping = get_mapping(usta_id)
        if mapping:
            utr_id = str(mapping.get("utr_id"))
            profile = get_utr_player_profile(utr_id)
            if profile:
                utr = profile.get("utr_singles")
                if wtn is None:
                    wtn = profile.get("wtn_singles")
    if wtn is None and usta_id:
        profile = get_usta_player_profile(usta_id)
        if profile:
            wtn = profile.get("wtn_singles")
    try:
        utr = float(utr) if utr is not None else None
    except (TypeError, ValueError):
        utr = None

    return {
        "participant_id": participant.get("participantId"),
        "name": name or "Unknown",
        "usta_id": usta_id,
        "city": address.get("city"),
        "state": address.get("state"),
        "wtn": wtn,
        "utr": utr,
        "utr_id": utr_id,
    }


def _round_name(match, round_number):
    name = match.get("roundName") or match.get("abbreviatedRoundName")
    if name:
        return name
    names = {1: "Final", 2: "Semifinals", 3: "Quarterfinals", 4: "R16",
             5: "R32", 6: "R64"}
    return names.get(round_number, f"Round {round_number}")


def _normalize_match(match, participants):
    sides = []
    raw_sides = match.get("sides") or []
    for side_number in (1, 2):
        raw = next((s for s in raw_sides if s.get("sideNumber") == side_number), None)
        pid = (raw or {}).get("participantId")
        info = participants.get(pid) if pid else None
        if info:
            sides.append({**info,
                          "side": side_number,
                          "seed": (raw or {}).get("seedValue"),
                          "entry_status": ((raw or {}).get("participant") or {})
                          .get("entryStatus")})
        else:
            other_has_player = any(
                s.get("participantId") for s in raw_sides if s is not raw
            )
            label = "Bye" if other_has_player else "TBD"
            sides.append({"side": side_number, "participant_id": None,
                          "name": label, "usta_id": None, "city": None,
                          "state": None, "wtn": None, "utr": None,
                          "utr_id": None, "seed": None, "entry_status": None})

    score = match.get("score") or {}
    schedule = match.get("schedule") or {}
    return {
        "match_id": match.get("matchUpId") or match.get("_id"),
        "position": match.get("roundPosition"),
        "round_number": match.get("roundNumber"),
        "round_name": _round_name(match, match.get("roundNumber") or 0),
        "status": match.get("matchUpStatus"),
        "winner_side": match.get("winningSide"),
        "score_side1": score.get("scoreStringSide1"),
        "score_side2": score.get("scoreStringSide2"),
        "schedule": {
            "date": schedule.get("scheduledDate"),
            "time": schedule.get("scheduledTime"),
            "venue": schedule.get("venueAbbreviation") or schedule.get("venueName"),
        },
        "sides": sides,
    }


def _normalize_structure(structure, participants):
    rounds = {}
    for round_key, matches in (structure.get("roundMatchUps") or {}).items():
        try:
            round_number = int(round_key)
        except (TypeError, ValueError):
            continue
        norm_matches = [_normalize_match(m, participants) for m in matches]
        norm_matches.sort(key=lambda m: (m.get("position") is None,
                                         m.get("position") or 0))
        name = norm_matches[0]["round_name"] if norm_matches else _round_name({}, round_number)
        rounds[round_number] = {"number": round_number, "name": name,
                                "matches": norm_matches}
    return {
        "structure_id": structure.get("structureId"),
        "name": structure.get("structureName") or "Main",
        "stage": structure.get("stage"),
        "completed": bool(structure.get("structureCompleted")),
        "rounds": [rounds[k] for k in sorted(rounds)],
    }


def normalize_draw(event_data, meta, tournament_id, event_id):
    """Turn the USTA TournamentPublicEventData payload into a UI-friendly structure."""
    participants = {}
    for p in event_data.get("participants") or []:
        info = _participant_info(p)
        if info["participant_id"]:
            participants[info["participant_id"]] = info

    draws = []
    for draw in (event_data.get("eventData") or {}).get("drawsData") or []:
        structures = [_normalize_structure(s, participants)
                      for s in draw.get("structures") or []]
        draws.append({
            "id": draw.get("drawId"),
            "name": draw.get("drawName") or "Draw",
            "type": draw.get("drawType"),
            "updated_at": draw.get("updatedAt"),
            "completed": bool(draw.get("drawCompleted")),
            "structures": structures,
        })

    event_info = (event_data.get("eventData") or {}).get("eventInfo") or {}
    return {
        "tournament": {
            "id": str(tournament_id),
            "name": meta.get("name"),
            "slug": meta.get("slug"),
            "selections_published": meta.get("selections_published"),
        },
        "event": {
            "id": str(event_id),
            "name": event_info.get("eventName") or "Event",
            "type": event_info.get("eventType"),
            "gender": event_info.get("gender"),
            "start_date": event_info.get("startDate"),
            "end_date": event_info.get("endDate"),
        },
        "draws": draws,
    }


def _as_utc(value):
    """Parse an ISO timestamp into a naive UTC datetime, or None."""
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def apply_utr_ratings(draw_data):
    """Refresh WTN/UTR fields on an already-normalized draw from the local cache."""
    updated = 0
    usta_cache, utr_cache = {}, {}
    for draw in draw_data.get("draws") or []:
        draw_updated = _as_utc(draw.get("updated_at"))
        for structure in draw.get("structures") or []:
            for rnd in structure.get("rounds") or []:
                for match in rnd.get("matches") or []:
                    for side in match.get("sides") or []:
                        usta_id = side.get("usta_id")
                        if not usta_id:
                            continue
                        if usta_id not in usta_cache:
                            usta_cache[usta_id] = get_usta_player_profile(usta_id)
                        usta_profile = usta_cache[usta_id]
                        profile_wtn = ((usta_profile or {}).get("wtn_singles"))
                        if profile_wtn is not None:
                            profile_ts = _as_utc(usta_profile.get("last_updated"))
                            newer_than_draw = (
                                draw_updated is None
                                or (profile_ts is not None and profile_ts > draw_updated)
                            )
                            if side.get("wtn") is None or newer_than_draw:
                                side["wtn"] = profile_wtn
                        mapping = get_mapping(usta_id)
                        if not mapping:
                            continue
                        utr_id = str(mapping.get("utr_id"))
                        if utr_id not in utr_cache:
                            utr_cache[utr_id] = get_utr_player_profile(utr_id)
                        profile = utr_cache[utr_id]
                        if not profile:
                            continue
                        if side.get("utr_id") != utr_id:
                            side["utr_id"] = utr_id
                            updated += 1
                        if profile.get("utr_singles") is not None:
                            side["utr"] = profile.get("utr_singles")
    return updated


def draw_players(draw_data):
    """Unique players (with USTA IDs) from a normalized draw, for UTR matching."""
    players = {}
    for draw in draw_data.get("draws") or []:
        for structure in draw.get("structures") or []:
            for rnd in structure.get("rounds") or []:
                for match in rnd.get("matches") or []:
                    for side in match.get("sides") or []:
                        uid = side.get("usta_id")
                        if uid and uid not in players:
                            players[uid] = {
                                "usta_id": uid,
                                "name": side.get("name"),
                                "city": side.get("city"),
                                "state": side.get("state"),
                                "wtn_singles": side.get("wtn"),
                            }
    return list(players.values())


def missing_utr_players(draw_data):
    """Players in the draw that do not yet have a cached UTR rating."""
    players = draw_players(draw_data)
    with_utr = set()
    for draw in draw_data.get("draws") or []:
        for structure in draw.get("structures") or []:
            for rnd in structure.get("rounds") or []:
                for match in rnd.get("matches") or []:
                    for side in match.get("sides") or []:
                        if side.get("usta_id") and side.get("utr") is not None:
                            with_utr.add(side["usta_id"])
    return [p for p in players if p["usta_id"] not in with_utr]


def fetch_missing_utrs(draw_data, progress=None):
    """Try to match draw players that have no cached UTR. Returns (updated, skipped, rate_limited)."""
    players = draw_players(draw_data)
    missing = missing_utr_players(draw_data)
    if not missing:
        return 0, 0, False

    utr = UTRScraper()
    matcher = PlayerMatcher(utr)
    updated = 0
    skipped = 0
    rate_limited = False
    for i, player in enumerate(missing):
        if UTRScraper.is_rate_limited():
            rate_limited = True
            skipped += len(missing) - i
            break
        if progress:
            progress(f"[{i+1}/{len(missing)}] {player['name']}")
        try:
            res = matcher.find_utr_profile(player, players, cache_only=False)
        except Exception as exc:
            logger.warning(f"UTR match failed for {player['name']}: {exc}")
            res = None
        if res:
            updated += 1
    apply_utr_ratings(draw_data)
    return updated, skipped, rate_limited
