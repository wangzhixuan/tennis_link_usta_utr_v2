# TennisLink — USTA/UTR Player Enrichment Tool

Pulls **USTA tournament draws**, enriches each player with their **WTN / ranking points**
(from USTA profiles) and their **UTR rating** (from UTR, matched by name, hometown, and
optional match history), then stores everything in a local SQLite database and shows it in
a Streamlit web app. Reports export to `data/tournaments/*.tsv`.

## What it does

- Downloads a tournament's draw/participant TSV from USTA TennisLink.
- Fetches each player's USTA profile (WTN, section, rankings, standings points).
- Matches players to UTR profiles via the **golden mapping CSV** first, then a
  name/location heuristic, with a `player_mappings` table that lets you correct bad
  matches (`manual_correct` rows are authoritative).
- **Auto-recovers changed UTR IDs**: if a stored UTR profile no longer exists (HTTP 404 —
  the ID changed, was merged, or removed), it searches for the player's new UTR ID,
  updates the mapping, and fetches the fresh rating automatically.
- **WTN↔UTR sanity check**: candidate UTR ratings are validated against the player's WTN
  using an empirical WTN→UTR mapping; implausible pairs (e.g. UTR 6.5 for WTN 34) are rejected.
- Caches everything in SQLite (`tennislink.db`) so re-runs are fast and offline-safe.

## Project layout

```
app.py                 Streamlit entry point: sidebar, navigation, tab routing
ui/                    Streamlit view modules
  state.py             Session-state defaults
  auth.py              USTA/UTR login checks + manual login browser
  guide.py             User Guide + WTN/UTR band chart
  players.py           Tournament Players layout, saved results, direct run
  finder.py            Tournament Finder search/run section
  results.py           Shared player-list/draw result layout
  draws.py             Draw viewer
  history.py           Previously checked events
  bootstrap.py         Mapping-DB bootstrap tab
  banners.py           UTR status banners
  theme.py             Streamlit dark-mode detection
main.py                CLI: single tournament run + TSV export
batch_fetch.py         Headless batch refresh of USTA + UTR caches
monitor.py             Progress monitor for batch_fetch
launch_batch.py        Detached launcher for batch_fetch
scripts/
  service/               Modules used by the web app / CLI runtime
    config.py            .env-driven configuration
    db.py                SQLite schema + cache accessors
    rankings.py          Shared ranking-list/division helpers
    matcher.py           USTA -> UTR matching heuristics + golden mapping loader
    usta_scraper.py      USTA TennisLink scraper (+ playhistory match API)
    utr_scraper.py       UTR API scraper (JWT-first, no-JWT fallback)
    bootstrap.py         Seed/expand the USTA<->UTR mapping DB from one known pair
    render.py            Results-table/draw HTML/formatting helpers
    tournament_finder.py USTA tournament search + event details
    event_runner.py      Full enrichment pipeline for one event (Streamlit-free)
    draws.py             Published-draw fetch/parse (PlayTennis auth) + WTN/UTR enrichment
  maintenance/           Debug / cleanup / one-time jobs (not imported by the app)
    check_zero_utr.py    Re-check players stuck at 0.00 UTR
    refresh_high_utr.py  Upgrade integer UTRs to precise decimals
    import_reports.py    Import existing data/tournaments/*.tsv into history
    merge_history.py     De-duplicate checked_events rows
tests/test_*.py          Standalone (script-style) tests, run directly
```

## Prerequisites

- **Python 3.10+** (3.11/3.12 recommended). Get it from python.org or your package
  manager. Check with `python --version`.
- **Git** (for cloning).
- Windows is the primary environment; macOS/Linux work but paths assume a `venv`.
- Live **USTA** and **UTR** accounts (free) — used for logins/session cookies.

## Installing from scratch (first run on a new machine)

```sh
# 1. Clone the repo
git clone <your-repo-url> TennisLink
cd TennisLink

# 2. Create and activate a virtual environment
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

# 3. Install Python packages
pip install -r requirements.txt

# 4. Install the Playwright Chromium browser (separate download)
python -m playwright install chromium
# (Linux only: also run)
# python -m playwright install-deps chromium

# 5. Configure environment
copy .env.example .env        # Windows
# cp .env.example .env        # macOS/Linux
```

`requirements.txt` covers only Python packages from PyPI. Playwright's browser binaries
(Chromium, ~150 MB) are platform-specific downloads, not Python packages, so `pip` cannot
install them — step 4 downloads the build matching your OS/CPU into Playwright's cache.
Always run step 4 with the **same interpreter/venv** you use to run the app.

### 6. Fill in `.env`

```ini
USTA_USER=your_usta_email
USTA_PASS=your_usta_password
UTR_USER=your_utr_email
UTR_PASS=your_utr_password
DB_PATH=tennislink.db
HEADLESS=true

# Optional: keep empty for defaults
PLAYWRIGHT_USER_DIR=            # default: ~/.tennislink/playwright_profile
GOLDEN_MAPPING_PATH=            # default: <parent>/Tennis/data/usta_to_utr_id_mapping.csv
```

- `PLAYWRIGHT_USER_DIR` is where USTA/UTR login cookies live. Leave it blank; a fresh
  profile is created the first time you log in.
- `GOLDEN_MAPPING_PATH` should point at your `usta_to_utr_id_mapping.csv` (a CSV with
  `usta_id,utr_id` columns). The matcher and batch fetch use it as the source of truth.
  If it's missing the tool still works — it just relies on heuristic matching.
- **Never commit `.env`** — it's in `.gitignore`.

### 7. Verify the install

The SQLite DB is created **automatically** on first import, so you can sanity-check now:

```sh
python -c "from scripts.service import db; db.init_db(); print('DB ready:', db.DB_PATH)"
```

## Running

### Web UI (recommended)

```sh
streamlit run app.py --server.port 8501
```

In the browser:

1. **Check Login Status** (sidebar) → log in to USTA/UTR once (the first time, log in manually —
   a browser window opens and stays logged in for later sessions).
2. Open the **🎾 Tournament Players** tab → **New events**. Use **Tournament link** to paste a
   tournament URL or GUID (e.g. `2506261054211502`), or **Search tournaments** to find one.
3. Pick a division (optional), then click **Run**.
   Detailed USTA profiles (WTN/rankings) are refreshed for the players in the selected
   event, except those already pulled earlier the same day (reused from cache); enable
   *Skip detailed profiles* to use cached values only.
4. Use **Report Wrong Mapping** to fix any bad USTA→UTR links.
5. **Refresh profiles** re-fetches USTA/UTR data only for players updated before today.
   **Refresh list** re-pulls the event and player list. Previously saved results load from disk
   first, so you can inspect them before refreshing.

The sidebar is limited to global items (login status and the mapping DB count); tournament
settings and run options live inside the **🎾 Tournament Players** tab.

The results table (and TSV/Excel export) includes each player's tournament **Status**
(`Accepted`, `Alternate`, or `Withdrawn`), derived from USTA's registration entry status.

The main area is split into three tabs: **📖 User Guide** (default), **🎾 Tournament Players**
(history, new events, and event results), and **🧩 Bootstrap Pairs** (auto-selected when the
mapping DB has fewer than `BOOTSTRAP_MIN_PLAYERS` players).

**🎾 Tournament Players** is laid out as:

1. **Previously checked events** — expandable history; **Select events to view** loads their saved
   results. Use **Refresh list** in Event Result to re-run an event.
2. **New events** — choose **Tournament link** (GUID/URL) or **Search tournaments** (Finder).
3. **Event Result** — one tab per event; each has **Player list** and a **Draw** view when the
   event is known. Saved TSVs load from disk first; **Refresh list** re-pulls the event,
   **Refresh profiles** forces USTA/UTR refreshes, and **Refresh draw** re-pulls the bracket.

### Tournament Finder

The **Tournament Finder** lives under **🎾 Tournament Players → New events → Search
tournaments**. It searches USTA junior tournaments around a ZIP, with a **configurable date
range** and a **separate radius for every level** (Level 1–7; Open/Closed separate). It runs one
USTA search per included level, merges and de-duplicates the results, and lists each tournament —
sorted by start date, then level, then distance — showing name, dates, level, entry deadline and
location without opening the row. Events are listed alphabetically.

Tournament rows use a distinct color per level, and a distance chip whose color goes from
**green (near) to red (far)** on a log-distance scale.

Each event under a tournament has a checkbox and a tooltip showing **Draw type**,
**Draw limit**, **Registrations closed**, plus **Surface** (when not "Outdoor Hard") and
**Player selection** (when not "Top-down by ranking"). Select any number of events and
click **Run selected**; each event goes through the full pipeline and appears in its own
results tab, using the same results panel as direct runs (pinned `#`, sort controls,
TSV/Excel downloads, **Refresh list**, **Refresh profiles**, and **Report Wrong Mapping**). For a
specific event the result view has a **Draw** selector; choose it and click **Show draw**.

Tournament links use PlayTennis's canonical
`/Competitions/<org-slug>/Tournaments/Overview/<GUID>` URL (uppercase GUID). If the organization
slug is unavailable, the button falls back to the USTA tournament search page as **Find on USTA**
instead of a broken 404 link.

For events whose selection is **Top-down by ranking** or **Bottom-up by ranking**, results
default to ranking-points order (descending or ascending, respectively) and show a
**provisional cutoff** at the draw limit: shaded rows are currently inside the cutoff, and a
dashed line marks the cutoff. This is temporary until USTA finalizes the draw.

For tournaments marked **“Flighted Draws”**, the provisionally selected players are split into
**3 flights by WTN ascending**: Flight 1 = lowest WTN (top flight), Flight 2 = middle,
Flight 3 = highest WTN. Rows are colored per flight, and players outside the ranking cutoff
(or withdrawn) are grey — so a very low-WTN player can still miss the cut. **Withdrawn players
are hidden by default** (use the “Show withdrawn” toggle to reveal them), excluded from flight
assignment/counts, and shown grey if revealed. Flighted results default to **WTN ascending**. If
the selected count isn’t divisible by 3, higher flights receive the extra player(s) and a
provisional note is shown above the table.

The search configuration (location, dates, per-level radii) is collapsed into a
**Search configuration** expander once results exist, keeping the page compact.

Search filters are limited to location + per-level radius for now (no age/gender/WTN).
Location is geocoded with OpenStreetMap Nominatim.

### Draw view

When a result's event is known, its **Event Result** tab gains a **Draw** view next to
**Player list**. Choose **Draw** and click **Show draw** to see each flight/round with player
names plus **WTN** from the USTA draw and **UTR** from the local cache. Byes/TBDs are handled,
winners are highlighted, and scores/schedules are shown. Player boxes are shaded by combined
strength **relative to the players in that event** (green = stronger: higher UTR / lower WTN).
All player boxes use the same grey outline.

USTA only exposes draws to a signed-in PlayTennis account, so the first use may show a **Sign in
to USTA / PlayTennis** button; that opens a browser using the persistent profile and waits for the
login. Fetched draws are cached in SQLite (`event_draws`), so later visits load them instantly;
**Refresh draw** forces a fresh pull. If UTR values are missing, the **Fetch missing UTRs** button
runs the normal matcher for the draw players (subject to UTR rate limits).

### CLI (single tournament)

```sh
python main.py 2506261054211502 -d "Boys 18"
```

Flags: `--division`, `--no-login`, `--no-profiles`, `--visible`,
`--no-precise-utr`, `--no-cross-ref`. Reports land in `data/tournaments/`.

### Batch cache refresh (background)

Prime/refresh the USTA + UTR caches for every mapping row:

```sh
python batch_fetch.py --usta --utr
python monitor.py        # in a second terminal to watch progress
```

`launch_batch.py` launches it detached from Windows Explorer / a terminal.

### Maintenance jobs (one-off / debug)

These are not imported by the app; run them from the repo root:

```sh
python -m scripts.maintenance.import_reports  [--dry-run]   # import existing TSVs into history
python -m scripts.maintenance.merge_history   [--dry-run]   # collapse duplicate history rows
python -m scripts.maintenance.check_zero_utr  [--dry-run]   # re-check players stuck at UTR 0.00
python -m scripts.maintenance.refresh_high_utr              # upgrade integer UTRs to decimals
```

## Bootstrapping the mapping DB (fresh clone)

The golden mapping CSV is **personal data and is not shared**, so a fresh clone starts with an
empty `player_mappings` table and matching is weak. The app detects this (fewer than
`BOOTSTRAP_MIN_PLAYERS` mappings) and shows a **Bootstrap mapping DB** panel. Give it **one
pair you already know** — a player's USTA ID and UTR ID — and it will:

1. Validate that both profiles exist and look like the same person.
2. Compare that player's match history on **both** sides, pairing the *same* physical match by
   **date + score + opponent name/residence**, and save the confident USTA↔UTR pairs.
3. Expand over a couple of layers to build a starter DB of ~`BOOTSTRAP_MAX_PLAYERS` players.

Both **USTA** and **UTR** must be logged in first (the panel shows the status and login buttons;
bootstrap is disabled until both are green). Match correlation only auto-saves high-confidence
pairs; everything is reviewable/correctable later via **Report Wrong Mapping**.

### Manual test on a scratch DB

Same engine from the CLI, without the UI. `--reset` wipes the target DB first so you start empty
(it refuses to wipe the default DB unless `--force`):

```sh
python -m scripts.service.bootstrap --usta <USTA_ID> --utr <UTR_ID> --db %TEMP%\bootstrap_test.db --reset --max-players 20
```

(`--max-players` includes the seed pair, so `20` collects the seed + up to 19 discovered pairs —
handy for a quick limited test. It also respects `--max-depth`.)

Relevant `.env` knobs: `BOOTSTRAP_MIN_PLAYERS` (default 10), `BOOTSTRAP_MAX_PLAYERS` (30),
`BOOTSTRAP_MAX_DEPTH` (2).

## Running the tests

The tests are plain scripts (no pytest needed):

```sh
python tests/test_setup_and_db.py            # config + SQLite schema/CRUD
python tests/test_usta_tournament_scraper.py # USTA GUID parsing, draws, division filtering
python tests/test_utr_scraper.py             # UTR search/profile/match parsing, login guard
python tests/test_matcher.py                 # name/location + match-history matching engine
python tests/test_cli_and_reporting.py       # CLI args, Excel formatting, full pipeline
python tests/test_usta_profile_rankings.py   # USTA profile/WTN/ranking fetch + persistence
python tests/test_utr_api_live.py            # live UTR API + response edge cases
python tests/test_utr_id_recovery.py         # auto-recovery when a UTR ID changes/disappears
python tests/test_bootstrap.py               # mapping bootstrap + date/score correlation
python tests/test_event_runner.py            # single-event pipeline + new-player detection
python tests/test_run_division.py            # division run + history merge
python tests/test_render_table.py            # results-table HTML, badges, ordering
python tests/test_tournament_finder.py       # Finder search merge + event tooltips
python tests/test_draws.py                   # published-draw parsing + bracket HTML
```

Note: tests use the project's SQLite DB and may recreate/clear it. Run them on a scratch
setup, or back up `tennislink.db` first.

## Notes & troubleshooting

- **UTR rate limits**: UTR's JWT-authenticated API can return HTTP 429. When that happens the
  app enters a process-wide cooldown and stops all UTR requests for
  `UTR_RATE_LIMIT_COOLDOWN` seconds (default 300), showing a notice instead of hammering the
  API. Affected players show `N/A` for UTR until the cooldown clears.
- **UTR rounded ratings**: UTR's profile endpoint sometimes serves whole-number ratings
  (display `5.xx`) even with a valid JWT. The app detects this, falls back to the search endpoint
  for precise decimals, keeps cached precise values instead of overwriting them, and only stores
  rounded values when no precise rating can be found.
- **Golden mapping is personal data**: mapping CSVs and everything under `data/`
  (tournament reports + SQLite DBs) are git-ignored on purpose. Share source code, not
  those files.
- **Fresh machine / slow UTR matching**: `tennislink.db` and the golden mapping CSV are
  personal and not committed. On a new machine the matcher starts from name/location
  heuristics and improves as matches are cached; UTR search is rate-limited, so a large first
  run can pause after a batch. Copying `tennislink.db` (and the golden CSV) from the old machine
  restores the cache instantly, or use the **Bootstrap Pairs** tab to seed new mappings.
- **Playwright browser missing** (`Executable doesn't exist at ...chrome-mac-x64/...`):
  `pip install -r requirements.txt` does not install browsers. Activate the venv and run:
  ```sh
  python -m playwright install chromium
  ```
  To see which interpreter and path are being used:
  ```sh
  python -c "import sys, playwright; print(sys.executable); print(playwright.__file__)"
  python -m playwright install --dry-run chromium
  python -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()"
  ```
  On Apple Silicon, `chrome-mac-x64` means Playwright wants the Intel build (usually an x64
  Python/Rosetta). Compare `uname -m` with
  `python -c "import platform; print(platform.machine())"`; use an arm64 venv or reinstall
  with `python -m playwright install --force chromium`. If Streamlit reports a different path
  than the one installed, launch it with the same venv: `./venv/bin/python -m streamlit run app.py`.
  The browser cache is `~/Library/Caches/ms-playwright` on macOS, `~/.cache/ms-playwright` on
  Linux, and `%LOCALAPPDATA%\ms-playwright` on Windows (override with `PLAYWRIGHT_BROWSERS_PATH`).
- **Playwright profile is per-machine**: on a new machine you log in once through the UI;
  the session is stored in `PLAYWRIGHT_USER_DIR` and reused afterward.