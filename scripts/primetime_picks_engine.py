#!/usr/bin/env python3
"""
Dynamic Spotlight NFL Schedule, 3-Stage Rolling Line-Movement Tracker,
Multi-Source Injury/Usage/Matchup Scorer & 40,000-Draw Antithetic Student-t Copula SGP Engine.

$0.00 runtime cost on public GitHub Actions + free-tier The Odds API (500 credits/mo)
+ keyless nflverse / ESPN / NOAA weather APIs + unbilled Gemini Flash Free Tier.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta, timezone
import gzip
import io
import itertools
import json
import math
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

from generate_weekly_radar import (
    ACTOR_URL,
    CHANNEL_CTA_BEAT,
    NFL_TEAM_NAMES,
    OUTDOOR_STADIUMS,
    TASK_BASE,
    USER_AGENT,
    fetch_nws_wind,
    http_get_text,
    team_nickname,
    verify_shorts_cta,
    verify_zero_preamble_hook,
)

ODDS_API_BASE = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl"
NWS_USER_AGENT = "DominicTheAnalyst-PrimetimeEngine/1.0 (dominictheanalyst@gmail.com)"
ESPN_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BOOK_KEYS = {
    "fanduel": "FanDuel",
    "draftkings": "DraftKings",
    "betmgm": "BetMGM",
    "williamhill_us": "Caesars",
    "caesars": "Caesars",
}

CORE_MARKETS = [
    "spreads",
    "totals",
    "player_pass_yds",
    "player_rush_yds",
    "player_reception_yds",
    "player_receptions",
]
ALT_MARKETS = [
    "player_pass_yds_alternate",
    "player_rush_yds_alternate",
    "player_reception_yds_alternate",
]
MIN_OPEN_REMAINING = 140
MIN_RESERVE_LOCK_ONLY = 60

FULL_TEAM_NAMES = {
    "ARI": "Arizona Cardinals",
    "ATL": "Atlanta Falcons",
    "BAL": "Baltimore Ravens",
    "BUF": "Buffalo Bills",
    "CAR": "Carolina Panthers",
    "CHI": "Chicago Bears",
    "CIN": "Cincinnati Bengals",
    "CLE": "Cleveland Browns",
    "DAL": "Dallas Cowboys",
    "DEN": "Denver Broncos",
    "DET": "Detroit Lions",
    "GB": "Green Bay Packers",
    "HOU": "Houston Texans",
    "IND": "Indianapolis Colts",
    "JAX": "Jacksonville Jaguars",
    "KC": "Kansas City Chiefs",
    "LA": "Los Angeles Rams",
    "LAR": "Los Angeles Rams",
    "LAC": "Los Angeles Chargers",
    "LV": "Las Vegas Raiders",
    "MIA": "Miami Dolphins",
    "MIN": "Minnesota Vikings",
    "NE": "New England Patriots",
    "NO": "New Orleans Saints",
    "NYG": "New York Giants",
    "NYJ": "New York Jets",
    "PHI": "Philadelphia Eagles",
    "PIT": "Pittsburgh Steelers",
    "SEA": "Seattle Seahawks",
    "SF": "San Francisco 49ers",
    "TB": "Tampa Bay Buccaneers",
    "TEN": "Tennessee Titans",
    "WAS": "Washington Commanders",
    "WSH": "Washington Commanders",
}

TEAM_NAME_TO_ABBR = {v.lower(): ("LA" if k == "LAR" else ("WAS" if k == "WSH" else k)) for k, v in FULL_TEAM_NAMES.items()}

OUT_STATUSES = {"out", "doubtful", "inactive", "ir", "injured reserve", "pup", "suspended", "did not participate"}

MARKET_TO_STAT = {
    "player_pass_yds": "passing_yards",
    "player_pass_yds_alternate": "passing_yards",
    "player_rush_yds": "rushing_yards",
    "player_rush_yds_alternate": "rushing_yards",
    "player_reception_yds": "receiving_yards",
    "player_reception_yds_alternate": "receiving_yards",
    "player_receptions": "receptions",
}

MARKET_LABELS = {
    "spreads": "Spread",
    "totals": "Game Total",
    "player_pass_yds": "Pass Yds",
    "player_pass_yds_alternate": "Alt Pass Yds",
    "player_rush_yds": "Rush Yds",
    "player_rush_yds_alternate": "Alt Rush Yds",
    "player_reception_yds": "Rec Yds",
    "player_reception_yds_alternate": "Alt Rec Yds",
    "player_receptions": "Receptions",
}

DISCRETE_COUNT_MARKETS = {
    "player_receptions",
    "player_pass_completions",
    "player_pass_tds",
    "player_rush_attempts",
}


# ---------------------------------------------------------------------------
# Basic numeric, odds, and timezone helpers
# ---------------------------------------------------------------------------

def _safe_float(val: object, default: float | None = None) -> float | None:
    s = str(val or "").strip()
    if not s or s.upper() in ("NA", "NAN", "NONE", "NULL"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def _safe_int(val: object, default: int | None = None) -> int | None:
    f = _safe_float(val, None)
    return int(round(f)) if f is not None else default


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def american_to_implied(odds: int | float) -> float:
    o = float(odds)
    if o > 0:
        return 100.0 / (o + 100.0)
    if o < 0:
        return (-o) / ((-o) + 100.0)
    return 0.5


def american_to_decimal(odds: int | float) -> float:
    o = float(odds)
    if o > 0:
        return 1.0 + (o / 100.0)
    if o < 0:
        return 1.0 + (100.0 / (-o))
    return 2.0


def implied_to_american(prob: float) -> int:
    p = clamp(prob, 0.01, 0.99)
    if p >= 0.5:
        return int(round(-100.0 * p / (1.0 - p)))
    return int(round(100.0 * (1.0 - p) / p))


def decimal_to_american(dec: float) -> int:
    d = max(1.01, float(dec))
    if d >= 2.0:
        return int(round((d - 1.0) * 100.0))
    return int(round(-100.0 / (d - 1.0)))


def format_american(odds: int) -> str:
    return f"+{odds}" if odds > 0 else f"{odds}"


def normalize_player_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", "", (name or "").lower()).strip()
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> datetime:
    d = datetime(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    day = 1 + offset + 7 * (n - 1)
    return datetime(year, month, day)


def eastern_to_utc(gameday: str, gametime: str) -> datetime:
    """Convert YYYY-MM-DD and HH:MM explicitly in America/New_York to UTC."""
    gt = (gametime or "13:00").strip()
    if len(gt) == 4 and ":" in gt:
        gt = "0" + gt
    local_naive = datetime.strptime(f"{gameday.strip()} {gt[:5]}", "%Y-%m-%d %H:%M")
    try:
        return local_naive.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    except ZoneInfoNotFoundError:
        year = local_naive.year
        dst_start = _nth_weekday_of_month(year, 3, 6, 2).replace(hour=2, minute=0)
        dst_end = _nth_weekday_of_month(year, 11, 6, 1).replace(hour=2, minute=0)
        offset_hours = 4 if (dst_start <= local_naive < dst_end) else 5
        return (local_naive + timedelta(hours=offset_hours)).replace(tzinfo=timezone.utc)


def _canonical_abbr(abbr: str) -> str:
    a = (abbr or "").strip().upper()
    if a == "LAR":
        return "LA"
    if a == "WSH":
        return "WAS"
    return a


# ---------------------------------------------------------------------------
# Spotlight Schedule Detection (games.csv)
# ---------------------------------------------------------------------------

def fetch_games_csv(offline_demo: bool = False) -> list[dict]:
    if offline_demo:
        now = datetime.now(timezone.utc)
        gd = (now + timedelta(hours=18)).strftime("%Y-%m-%d")
        return [
            {
                "game_id": "2026_14_MIN_NE",
                "season": "2026",
                "game_type": "REG",
                "week": "14",
                "gameday": gd,
                "weekday": "Thursday",
                "gametime": "20:15",
                "away_team": "MIN",
                "home_team": "NE",
                "location": "Home",
                "spread_line": "-4.5",
                "total_line": "39.5",
                "away_score": "",
                "home_score": "",
                "away_rest": "4",
                "home_rest": "4",
                "surface": "fieldturf",
                "roof": "outdoors",
            }
        ]
    for attempt in range(2):
        try:
            text = http_get_text("https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv")
            return list(csv.DictReader(io.StringIO(text)))
        except Exception:
            if attempt == 0:
                time.sleep(1.5)
    return []


def compute_team_win_pcts(games: list[dict], season: int) -> dict[tuple[int, str], float]:
    """Compute pre-week win percentage for each (week, team) in the season."""
    records: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])  # [wins, games]
    by_week: dict[int, list[dict]] = defaultdict(list)
    for g in games:
        if _safe_int(g.get("season")) == season:
            w = _safe_int(g.get("week"), 0) or 0
            by_week[w].append(g)

    win_pct_by_week: dict[tuple[int, str], float] = {}
    for w in sorted(by_week):
        for g in by_week[w]:
            for side in ("away_team", "home_team"):
                t = _canonical_abbr(g.get(side, ""))
                wins, gp = records[t]
                win_pct_by_week[(w, t)] = (wins / gp) if gp > 0 else 0.500
        for g in by_week[w]:
            a_sc = _safe_float(g.get("away_score"))
            h_sc = _safe_float(g.get("home_score"))
            if a_sc is None or h_sc is None:
                continue
            away = _canonical_abbr(g.get("away_team", ""))
            home = _canonical_abbr(g.get("home_team", ""))
            records[away][1] += 1.0
            records[home][1] += 1.0
            if a_sc > h_sc:
                records[away][0] += 1.0
            elif h_sc > a_sc:
                records[home][0] += 1.0
            else:
                records[away][0] += 0.5
                records[home][0] += 0.5
    return win_pct_by_week


def detect_spotlight_games(games: list[dict]) -> list[dict]:
    """
    Identify all Spotlight NFL games from nflverse games.csv:
    - All postseason games (game_type != "REG")
    - All non-Sunday REG games (Tue, Wed, Thu, Fri, Sat, Mon)
    - All Sunday International / neutral-site / early (<11:30 AM ET) standalone games
    - All Sunday Night Football (>= 7:30 PM ET)
    - #1 Sunday 4:00-4:45 PM ET Game of the Week per (season, week)
      ranked by (away_win_pct + home_win_pct) * 10 - abs(spread_line)
    """
    seasons = sorted({_safe_int(g.get("season"), 0) for g in games if _safe_int(g.get("season"))})
    win_pcts: dict[tuple[int, int, str], float] = {}
    for s in seasons:
        wp_map = compute_team_win_pcts(games, s)
        for (w, t), pct in wp_map.items():
            win_pcts[(s, w, t)] = pct

    gotw_candidates: dict[tuple[int, int], list[tuple[float, dict]]] = defaultdict(list)
    spotlights: dict[str, dict] = {}

    for g in games:
        game_id = (g.get("game_id") or "").strip()
        gameday = (g.get("gameday") or "").strip()
        gametime = (g.get("gametime") or "13:00").strip()
        if len(gametime) == 4 and ":" in gametime:
            gametime = "0" + gametime
        if not game_id or not gameday:
            continue

        season = _safe_int(g.get("season"), 0) or 0
        week = _safe_int(g.get("week"), 0) or 0
        game_type = (g.get("game_type") or "REG").strip().upper()
        weekday = (g.get("weekday") or "").strip()
        if not weekday:
            weekday = datetime.strptime(gameday, "%Y-%m-%d").strftime("%A")
        location = (g.get("location") or "Home").strip()
        away = _canonical_abbr(g.get("away_team", ""))
        home = _canonical_abbr(g.get("home_team", ""))
        spread_line = _safe_float(g.get("spread_line"), 0.0) or 0.0

        try:
            kickoff_utc = eastern_to_utc(gameday, gametime)
        except ValueError:
            continue

        enriched = dict(g)
        enriched["away_team"] = away
        enriched["home_team"] = home
        enriched["gametime_norm"] = gametime[:5]
        enriched["weekday_norm"] = weekday
        enriched["kickoff_utc"] = kickoff_utc.isoformat()

        if game_type != "REG":
            enriched["spotlight_reason"] = f"Postseason ({game_type})"
            spotlights[game_id] = enriched
            continue

        if weekday.lower() != "sunday":
            if weekday.lower() == "thursday":
                reason = "Thursday Night Football"
            elif weekday.lower() == "monday":
                reason = "Monday Night Football"
            else:
                reason = f"{weekday} Standalone"
            enriched["spotlight_reason"] = reason
            spotlights[game_id] = enriched
            continue

        if location.lower() == "neutral" or gametime[:5] < "11:30":
            enriched["spotlight_reason"] = "Sunday International / Early Standalone"
            spotlights[game_id] = enriched
            continue

        if gametime[:5] >= "19:30":
            enriched["spotlight_reason"] = "Sunday Night Football"
            spotlights[game_id] = enriched
            continue

        if "16:00" <= gametime[:5] <= "16:45":
            away_wp = win_pcts.get((season, week, away), 0.5)
            home_wp = win_pcts.get((season, week, home), 0.5)
            gotw_score = (away_wp + home_wp) * 10.0 - abs(spread_line)
            gotw_candidates[(season, week)].append((gotw_score, enriched))

    for key, cands in gotw_candidates.items():
        cands.sort(key=lambda item: item[0], reverse=True)
        score, winner = cands[0]
        winner["spotlight_reason"] = "Sunday Game of the Week"
        winner["gotw_score"] = round(score, 3)
        spotlights[winner["game_id"]] = winner

    return sorted(spotlights.values(), key=lambda x: x["kickoff_utc"])


def determine_checkpoint(kickoff_utc: datetime, now_utc: datetime) -> str | None:
    mins = (kickoff_utc - now_utc).total_seconds() / 60.0
    if 5.0 <= mins <= 115.0:
        return "lock"
    if 210.0 <= mins <= 480.0:
        return "mid"
    if 840.0 <= mins <= 1560.0:
        return "open"
    return None


# ---------------------------------------------------------------------------
# The Odds API v4 Client + Budget State Guardrails
# ---------------------------------------------------------------------------

def load_budget_state(data_dir: Path) -> dict:
    p = data_dir / "odds_budget_state.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"requests_remaining": 500, "requests_used": 0, "updated_at_utc": None}


def save_budget_state(data_dir: Path, remaining: int, used: int | None = None) -> None:
    p = data_dir / "odds_budget_state.json"
    prev = load_budget_state(data_dir)
    payload = {
        "requests_remaining": int(remaining),
        "requests_used": int(used) if used is not None else int(prev.get("requests_used", 0)),
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def select_markets_for_checkpoint(checkpoint: str, requests_remaining: int) -> list[str]:
    """
    Auto-throttle markets based on remaining monthly free-tier Odds API credits:
    - remaining < 60 and checkpoint != 'lock': [] (skip; reserve strictly for lock)
    - remaining >= 140: Core + Alternates (9 markets)
    - remaining < 140 and checkpoint == 'open': ['spreads', 'totals'] (2 credits)
    - otherwise: Core 6 markets
    """
    if requests_remaining < MIN_RESERVE_LOCK_ONLY and checkpoint != "lock":
        return []
    if requests_remaining >= MIN_OPEN_REMAINING:
        return CORE_MARKETS + ALT_MARKETS
    if checkpoint == "open":
        return ["spreads", "totals"]
    return list(CORE_MARKETS)


def _http_get_json_with_headers(url: str, timeout: int = 25) -> tuple[dict | list, dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        body = json.loads(resp.read().decode("utf-8"))
        return body, headers


def find_odds_event_id(api_key: str, away_abbr: str, home_abbr: str, kickoff_utc: datetime) -> str | None:
    """0-credit call to list active NFL events and match team names + kickoff time."""
    url = f"{ODDS_API_BASE}/events?apiKey={urllib.parse.quote(api_key)}"
    events, _ = _http_get_json_with_headers(url)
    away_full = FULL_TEAM_NAMES.get(_canonical_abbr(away_abbr), "").lower()
    home_full = FULL_TEAM_NAMES.get(_canonical_abbr(home_abbr), "").lower()

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_away = str(ev.get("away_team", "")).lower()
        ev_home = str(ev.get("home_team", "")).lower()
        if ev_away == away_full and ev_home == home_full:
            ct = str(ev.get("commence_time", ""))
            try:
                ev_dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
                if abs((ev_dt - kickoff_utc).total_seconds()) <= 12 * 3600:
                    return str(ev.get("id"))
            except Exception:
                return str(ev.get("id"))
    return None


def attach_devigged_probs(quotes: list[dict]) -> list[dict]:
    """Attach consensus de-vigged implied probability to each normalized quote."""
    by_key: dict[tuple, dict] = {}
    for q in quotes:
        mkt = q["market"]
        ent = q["entity"]
        side = q["side"]
        line = round(float(q["line"]), 2)
        if mkt == "spreads":
            by_key[(mkt, line, side)] = q
        else:
            by_key[(mkt, ent, side, line)] = q

    for q in quotes:
        mkt = q["market"]
        ent = q["entity"]
        side = q["side"]
        line = round(float(q["line"]), 2)
        avg_imp = float(q["avg_implied_prob"])
        opp = None
        if mkt == "spreads":
            opp_side = "Away" if side == "Home" else "Home"
            opp = by_key.get((mkt, round(-line, 2), opp_side))
        elif side in ("Over", "Under"):
            opp_side = "Under" if side == "Over" else "Over"
            opp = by_key.get((mkt, ent, opp_side, line))

        if opp is not None:
            opp_imp = float(opp["avg_implied_prob"])
            denom = avg_imp + opp_imp
            devig = (avg_imp / denom) if denom > 0 else avg_imp
        else:
            devig = clamp(avg_imp / 1.045, 0.01, 0.99)
        q["devig_implied_prob"] = round(devig, 5)
    return quotes


def normalize_odds_quotes(event_payload: dict, away_abbr: str, home_abbr: str) -> list[dict]:
    """
    Extract strictly real posted quotes across FanDuel, DraftKings, BetMGM, and Caesars.
    Aggregates per (market, entity, side, line) into avg_american_odds & best_book.
    """
    away_abbr = _canonical_abbr(away_abbr)
    home_abbr = _canonical_abbr(home_abbr)
    grouped: dict[tuple[str, str, str, float], list[tuple[str, int]]] = defaultdict(list)

    for bk in event_payload.get("bookmakers", []):
        bk_key = str(bk.get("key", "")).lower()
        bk_title = str(bk.get("title", "")).lower()
        book_name = BOOK_KEYS.get(bk_key)
        if not book_name and "caesar" in bk_title:
            book_name = "Caesars"
        if not book_name:
            continue

        for mkt in bk.get("markets", []):
            mkt_key = str(mkt.get("key", "")).strip()
            for out in mkt.get("outcomes", []):
                price = _safe_int(out.get("price"))
                point = _safe_float(out.get("point"))
                if price is None or point is None:
                    continue
                out_name = str(out.get("name", "")).strip()
                desc = str(out.get("description", "")).strip()

                if mkt_key == "spreads":
                    abbr = TEAM_NAME_TO_ABBR.get(out_name.lower(), out_name)
                    entity = abbr
                    side = "Home" if abbr == home_abbr else "Away"
                    grouped[(mkt_key, entity, side, float(point))].append((book_name, price))
                elif mkt_key == "totals":
                    side = out_name.title()
                    if side not in ("Over", "Under"):
                        continue
                    grouped[(mkt_key, f"{away_abbr}@{home_abbr}", side, float(point))].append((book_name, price))
                else:
                    if not desc:
                        continue
                    side = out_name.title()
                    if side not in ("Over", "Under"):
                        continue
                    grouped[(mkt_key, desc, side, float(point))].append((book_name, price))

    quotes: list[dict] = []
    for (mkt_key, entity, side, line), book_prices in grouped.items():
        # Deduplicate per book if needed
        by_book: dict[str, int] = {}
        for bname, pr in book_prices:
            if bname not in by_book or pr > by_book[bname]:
                by_book[bname] = pr
        if not by_book:
            continue

        implied_list = [american_to_implied(pr) for pr in by_book.values()]
        avg_imp = sum(implied_list) / len(implied_list)
        avg_odds = implied_to_american(avg_imp)
        best_book, best_odds = max(by_book.items(), key=lambda kv: kv[1])

        quotes.append(
            {
                "market": mkt_key,
                "entity": entity,
                "side": side,
                "line": round(line, 2),
                "books": by_book,
                "book_count": len(by_book),
                "avg_implied_prob": round(avg_imp, 5),
                "avg_american_odds": int(avg_odds),
                "best_book": best_book,
                "best_american_odds": int(best_odds),
            }
        )
    return attach_devigged_probs(quotes)


def fetch_event_odds_live(
    api_key: str,
    event_id: str,
    markets: list[str],
    data_dir: Path,
) -> tuple[dict | None, int | None]:
    """Query per-event Odds API v4 with graceful fallback if alt markets aren't posted yet."""
    if not markets:
        return None, None
    attempts = [markets]
    core_only = [m for m in markets if m in CORE_MARKETS]
    if core_only and core_only != markets:
        attempts.append(core_only)
    basic = [m for m in markets if m in ("spreads", "totals")]
    if basic and basic not in attempts:
        attempts.append(basic)

    last_remaining: int | None = None
    for mkt_list in attempts:
        mkt_str = ",".join(mkt_list)
        url = (
            f"{ODDS_API_BASE}/events/{urllib.parse.quote(event_id)}/odds"
            f"?apiKey={urllib.parse.quote(api_key)}&regions=us&oddsFormat=american&markets={mkt_str}"
        )
        try:
            payload, headers = _http_get_json_with_headers(url)
            rem = _safe_int(headers.get("x-requests-remaining"))
            used = _safe_int(headers.get("x-requests-used"))
            if rem is not None:
                last_remaining = rem
                save_budget_state(data_dir, rem, used)
            return payload if isinstance(payload, dict) else None, last_remaining
        except urllib.error.HTTPError as exc:
            if exc.code == 422:
                # Market not supported/available for this event yet; try narrower list
                continue
            raise
    return None, last_remaining


# ---------------------------------------------------------------------------
# Live Injuries & News (nflverse + ESPN)
# ---------------------------------------------------------------------------

def fetch_injuries_and_news(season: int, week: int, away_abbr: str, home_abbr: str, offline_demo: bool = False) -> dict:
    out_players: dict[str, dict] = {}
    questionable_players: dict[str, dict] = {}
    news_headlines: list[str] = []
    target_teams = {_canonical_abbr(away_abbr), _canonical_abbr(home_abbr)}

    if offline_demo:
        return {
            "out_players": {},
            "questionable_players": {},
            "news_headlines": [f"{team_nickname(away_abbr)} at {team_nickname(home_abbr)} offline demo mode"],
        }

    # 1. nflverse injuries CSV
    try:
        inj_url = f"https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{season}.csv"
        csv_text = http_get_text(inj_url, ua=ESPN_BROWSER_UA, timeout=20)
        for row in csv.DictReader(io.StringIO(csv_text)):
            tm = _canonical_abbr(row.get("team", ""))
            rw = _safe_int(row.get("week"))
            if tm not in target_teams or rw != week:
                continue
            name = (row.get("full_name") or "").strip()
            status = (row.get("report_status") or row.get("practice_status") or "").strip()
            if not name or not status:
                continue
            norm = normalize_player_name(name)
            rec = {
                "name": name,
                "team": tm,
                "position": (row.get("position") or "").strip().upper(),
                "status": status,
                "injury": (row.get("report_primary_injury") or "").strip(),
                "source": "nflverse",
            }
            if status.lower() in OUT_STATUSES:
                out_players[norm] = rec
            elif "questionable" in status.lower():
                questionable_players[norm] = rec
    except Exception:
        pass

    # 2. ESPN keyless injuries JSON (more up-to-the-minute on game day!)
    try:
        req = urllib.request.Request(
            "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries",
            headers={"User-Agent": ESPN_BROWSER_UA, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            espn_inj = json.loads(resp.read().decode("utf-8"))
        for team_blk in espn_inj.get("injuries", []):
            disp = str(team_blk.get("displayName", "")).lower()
            tm = TEAM_NAME_TO_ABBR.get(disp)
            if tm not in target_teams:
                continue
            for item in team_blk.get("injuries", []):
                ath = item.get("athlete", {})
                name = str(ath.get("displayName", "")).strip()
                pos = str((ath.get("position") or {}).get("abbreviation", "")).strip().upper()
                status = str(item.get("status", "")).strip()
                if not name or not status:
                    continue
                norm = normalize_player_name(name)
                rec = {
                    "name": name,
                    "team": tm,
                    "position": pos,
                    "status": status,
                    "injury": str((item.get("details") or {}).get("type", "")).strip(),
                    "source": "espn",
                }
                if status.lower() in OUT_STATUSES:
                    out_players[norm] = rec
                elif "questionable" in status.lower() and norm not in out_players:
                    questionable_players[norm] = rec
    except Exception:
        pass

    # 3. ESPN keyless news JSON (?limit=25)
    try:
        req = urllib.request.Request(
            "https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?limit=25",
            headers={"User-Agent": ESPN_BROWSER_UA, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            news_json = json.loads(resp.read().decode("utf-8"))
        nick_away = team_nickname(away_abbr).lower()
        nick_home = team_nickname(home_abbr).lower()
        for art in news_json.get("articles", []):
            hl = str(art.get("headline", "")).strip()
            desc = str(art.get("description", "")).strip()
            blob = f"{hl} {desc}".lower()
            if nick_away in blob or nick_home in blob:
                news_headlines.append(hl)
            # Also catch late-breaking "inactive" / "ruled out" alerts for out_players check
    except Exception:
        pass

    return {
        "out_players": out_players,
        "questionable_players": questionable_players,
        "news_headlines": news_headlines[:5],
    }


# ---------------------------------------------------------------------------
# Real nflverse Feature Data Loaders (Weekly Stats, Snaps, FTN, PFR, PBP)
# ---------------------------------------------------------------------------

def _stream_csv_rows(url: str, gz: bool = False) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        if gz:
            with gzip.GzipFile(fileobj=resp) as gz_f:
                wrapper = io.TextIOWrapper(gz_f, encoding="utf-8", errors="replace")
                return list(csv.DictReader(wrapper))
        wrapper = io.TextIOWrapper(resp, encoding="utf-8", errors="replace")
        return list(csv.DictReader(wrapper))


def left_join_snap_counts_to_player_games(
    player_games: dict[str, list[dict]],
    snap_rows: list[dict],
    target_teams: set[str],
    season: int,
    week: int,
) -> tuple[dict[str, list[dict]], dict[str, list[float]]]:
    """
    Left-join nflverse snap_counts (offense_snaps >= 1) onto weekly player_games so
    active games with 0 targets/carries are recorded as 0 instead of skipped.
    """
    existing_idx: dict[tuple[str, int, int], dict] = {}
    for norm_n, rows in player_games.items():
        for r in rows:
            existing_idx[(norm_n, int(r["season"]), int(r["week"]))] = r

    player_snaps: dict[str, list[float]] = defaultdict(list)
    sorted_snaps = sorted(
        snap_rows,
        key=lambda r: (_safe_int(r.get("season"), 0) or 0, _safe_int(r.get("week"), 0) or 0),
    )
    for r in sorted_snaps:
        s_val = _safe_int(r.get("season"), season) or season
        w_val = _safe_int(r.get("week"), 0) or 0
        if s_val > season or (s_val == season and w_val >= week):
            continue
        tm = _canonical_abbr(r.get("team", ""))
        opp = _canonical_abbr(r.get("opponent", ""))
        off_snaps = _safe_int(r.get("offense_snaps"), 0) or 0
        if off_snaps < 1:
            continue
        pname = (r.get("player") or "").strip()
        if not pname:
            continue
        norm_n = normalize_player_name(pname)
        off_pct = _safe_float(r.get("offense_pct"), 0.0) or 0.0

        if s_val == season and tm in target_teams:
            player_snaps[norm_n].append(off_pct)

        key = (norm_n, s_val, w_val)
        if key in existing_idx:
            existing_idx[key]["offense_snaps"] = off_snaps
            existing_idx[key]["offense_pct"] = off_pct
        elif tm in target_teams or norm_n in player_games:
            zero_row = {
                "season": s_val,
                "week": w_val,
                "game_id": (r.get("game_id") or "").strip(),
                "player_id": "",
                "player_name": pname,
                "position": (r.get("position") or "").strip().upper(),
                "team": tm,
                "opponent": opp,
                "passing_yards": 0.0,
                "rushing_yards": 0.0,
                "receiving_yards": 0.0,
                "receptions": 0.0,
                "targets": 0.0,
                "carries": 0.0,
                "attempts": 0.0,
                "target_share": 0.0,
                "offense_snaps": off_snaps,
                "offense_pct": off_pct,
            }
            player_games.setdefault(norm_n, []).append(zero_row)
            existing_idx[key] = zero_row

    for k in player_games:
        player_games[k].sort(key=lambda x: (x["season"], x["week"]))

    return player_games, dict(player_snaps)


def load_player_history(season: int, week: int, target_teams: set[str], offline_demo: bool = False) -> dict:
    """
    Load historical weekly player stats, snap counts, FTN charting, PFR defense stats,
    and PBP defense tiers from open-source nflverse releases.
    """
    if offline_demo:
        return {
            "player_games": {},
            "player_snaps": {},
            "team_qb1": {},
            "team_l1_qb": {},
            "ftn_usage": {},
            "team_box_rate": {},
            "def_tiers": {},
            "pfr_def": {},
        }

    seasons_to_load = [season] if week >= 11 else [season - 1, season]
    player_games: dict[str, list[dict]] = defaultdict(list)
    player_id_to_norm: dict[str, str] = {}
    qb_attempts: dict[tuple[str, str], float] = defaultdict(float)
    qb_week_attempts: dict[tuple[str, int, str], float] = defaultdict(float)
    all_snap_rows: list[dict] = []

    for s in seasons_to_load:
        urls = [
            f"https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{s}.csv",
            f"https://github.com/nflverse/nflverse-data/releases/download/player_stats/player_stats_{s}.csv",
        ]
        rows: list[dict] = []
        for u in urls:
            try:
                rows = _stream_csv_rows(u)
                if rows:
                    break
            except Exception:
                continue
        for r in rows:
            s_val = _safe_int(r.get("season"), s) or s
            w_val = _safe_int(r.get("week"), 0) or 0
            if s_val == season and w_val >= week:
                continue
            pname = (r.get("player_display_name") or r.get("player_name") or "").strip()
            if not pname:
                continue
            tm = _canonical_abbr(r.get("team") or r.get("recent_team") or "")
            opp = _canonical_abbr(r.get("opponent_team") or "")
            pos = (r.get("position") or "").strip().upper()
            atts = _safe_float(r.get("attempts"), 0.0) or 0.0
            rec = {
                "season": s_val,
                "week": w_val,
                "game_id": (r.get("game_id") or "").strip(),
                "player_id": (r.get("player_id") or "").strip(),
                "player_name": pname,
                "position": pos,
                "team": tm,
                "opponent": opp,
                "passing_yards": _safe_float(r.get("passing_yards"), 0.0) or 0.0,
                "rushing_yards": _safe_float(r.get("rushing_yards"), 0.0) or 0.0,
                "receiving_yards": _safe_float(r.get("receiving_yards"), 0.0) or 0.0,
                "receptions": _safe_float(r.get("receptions"), 0.0) or 0.0,
                "targets": _safe_float(r.get("targets"), 0.0) or 0.0,
                "carries": _safe_float(r.get("carries"), 0.0) or 0.0,
                "attempts": atts,
                "target_share": _safe_float(r.get("target_share"), 0.0) or 0.0,
            }
            norm_n = normalize_player_name(pname)
            if rec["player_id"]:
                player_id_to_norm[rec["player_id"]] = norm_n
            if s_val == season and pos == "QB" and atts > 0 and tm:
                qb_attempts[(tm, norm_n)] += atts
                qb_week_attempts[(tm, w_val, norm_n)] += atts
            player_games[norm_n].append(rec)

        try:
            all_snap_rows.extend(
                _stream_csv_rows(
                    f"https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_{s}.csv"
                )
            )
        except Exception:
            pass

    team_qb1: dict[str, str] = {}
    best_qb_atts: dict[str, float] = {}
    for (tm, norm_n), tot_atts in qb_attempts.items():
        if tot_atts > best_qb_atts.get(tm, -1.0):
            best_qb_atts[tm] = tot_atts
            team_qb1[tm] = norm_n

    team_l1_max_wk: dict[str, int] = {}
    for tm, w_val, _ in qb_week_attempts:
        if w_val > team_l1_max_wk.get(tm, -1):
            team_l1_max_wk[tm] = w_val
    team_l1_qb: dict[str, str] = {}
    best_l1_atts: dict[str, float] = {}
    for (tm, w_val, norm_n), w_atts in qb_week_attempts.items():
        if w_val == team_l1_max_wk.get(tm) and w_atts > best_l1_atts.get(tm, -1.0):
            best_l1_atts[tm] = w_atts
            team_l1_qb[tm] = norm_n

    player_games_joined, player_snaps = left_join_snap_counts_to_player_games(
        dict(player_games), all_snap_rows, target_teams, season, week
    )

    # PBP (stream current season for def tiers + FTN play join)
    def_pass_epa: dict[str, list[float]] = defaultdict(list)
    def_rush_epa: dict[str, list[float]] = defaultdict(list)
    def_pass_yds_game: dict[tuple[str, str], float] = defaultdict(float)
    def_rush_yds_game: dict[tuple[str, str], float] = defaultdict(float)
    pbp_play_lookup: dict[tuple[str, str], dict] = {}
    pbp_scramble_rates: dict[str, list[int]] = defaultdict(list)

    try:
        pbp_url = f"https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_{season}.csv.gz"
        req = urllib.request.Request(pbp_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=45) as resp:
            with gzip.GzipFile(fileobj=resp) as gz_f:
                reader = csv.DictReader(io.TextIOWrapper(gz_f, encoding="utf-8", errors="replace"))
                for r in reader:
                    w_val = _safe_int(r.get("week"), 0) or 0
                    if w_val >= week:
                        continue
                    defteam = _canonical_abbr(r.get("defteam", ""))
                    posteam = _canonical_abbr(r.get("posteam", ""))
                    gid = (r.get("game_id") or "").strip()
                    pid = (r.get("play_id") or "").strip()
                    epa = _safe_float(r.get("epa"))
                    yds = _safe_float(r.get("yards_gained"), 0.0) or 0.0
                    is_pass = r.get("pass_attempt") == "1"
                    is_rush = r.get("rush_attempt") == "1"

                    if defteam and epa is not None:
                        if is_pass:
                            def_pass_epa[defteam].append(epa)
                            def_pass_yds_game[(defteam, gid)] += yds
                        elif is_rush:
                            def_rush_epa[defteam].append(epa)
                            def_rush_yds_game[(defteam, gid)] += yds

                    if posteam in target_teams or defteam in target_teams:
                        if is_pass and r.get("passer_player_name"):
                            pbp_scramble_rates[posteam].append(1 if r.get("qb_scramble") == "1" else 0)
                        pbp_play_lookup[(gid, pid)] = {
                            "posteam": posteam,
                            "defteam": defteam,
                            "receiver": (r.get("receiver_player_name") or "").strip(),
                            "receiver_id": (r.get("receiver_player_id") or "").strip(),
                            "passer": (r.get("passer_player_name") or "").strip(),
                            "rusher": (r.get("rusher_player_name") or "").strip(),
                            "is_pass": is_pass,
                            "is_rush": is_rush,
                        }
    except Exception:
        pass

    # Rank teams into Top-10 / Mid-12 / Bottom-10 defense tiers (lower EPA allowed = tougher defense)
    def _rank_tiers(epa_map: dict[str, list[float]]) -> dict[str, str]:
        means = [(tm, sum(vals) / len(vals)) for tm, vals in epa_map.items() if vals]
        means.sort(key=lambda kv: kv[1])  # lowest EPA allowed first = Top-10 toughest
        tiers: dict[str, str] = {}
        n = len(means)
        for idx, (tm, _) in enumerate(means):
            if idx < max(1, n // 3):
                tiers[tm] = "Top-10"
            elif idx < max(2, (2 * n) // 3):
                tiers[tm] = "Mid-12"
            else:
                tiers[tm] = "Bottom-10"
        return tiers

    def_tiers = {
        "pass": _rank_tiers(def_pass_epa),
        "rush": _rank_tiers(def_rush_epa),
        "pass_epa_mean": {tm: round(sum(v) / len(v), 4) for tm, v in def_pass_epa.items() if v},
        "rush_epa_mean": {tm: round(sum(v) / len(v), 4) for tm, v in def_rush_epa.items() if v},
    }

    # FTN charting (1st/2nd read share, QB out of pocket, stacked box rate)
    ftn_pass_reads: dict[str, list[int]] = defaultdict(list)  # [is_read_1_or_2]
    ftn_oop: dict[str, list[int]] = defaultdict(list)
    team_box: dict[str, list[int]] = defaultdict(list)
    try:
        ftn_rows = _stream_csv_rows(
            f"https://github.com/nflverse/nflverse-data/releases/download/ftn_charting/ftn_charting_{season}.csv"
        )
        for r in ftn_rows:
            w_val = _safe_int(r.get("week"), 0) or 0
            if w_val >= week:
                continue
            gid = (r.get("nflverse_game_id") or "").strip()
            pid = (r.get("nflverse_play_id") or "").strip()
            pbp_meta = pbp_play_lookup.get((gid, pid))
            if not pbp_meta:
                continue
            read_t = (r.get("read_thrown") or "").strip().upper()
            oop = (r.get("is_qb_out_of_pocket") or "").strip().upper() == "TRUE"
            box = _safe_int(r.get("n_defense_box"), 0) or 0

            if pbp_meta["is_pass"]:
                posteam = pbp_meta["posteam"]
                ftn_oop[posteam].append(1 if oop else 0)
                rec_id = pbp_meta.get("receiver_id", "")
                rec_norm = player_id_to_norm.get(rec_id) or (
                    normalize_player_name(pbp_meta["receiver"]) if pbp_meta["receiver"] else ""
                )
                if rec_norm and read_t in {"1", "2", "3", "3+", "CHK", "DES"}:
                    ftn_pass_reads[rec_norm].append(1 if read_t in {"1", "2"} else 0)
            if pbp_meta["is_rush"] and box > 0:
                team_box[pbp_meta["defteam"]].append(1 if box >= 8 else 0)
    except Exception:
        pass

    # Fallback if current-week/season FTN lags
    for tm, scrambles in pbp_scramble_rates.items():
        if tm not in ftn_oop and scrambles:
            ftn_oop[tm] = scrambles

    ftn_usage = {
        "player_first2_read_rate": {
            k: round(sum(v) / len(v), 3) for k, v in ftn_pass_reads.items() if len(v) >= 5
        },
        "team_oop_rate": {k: round(sum(v) / len(v), 3) for k, v in ftn_oop.items() if v},
        "team_stacked_box_rate": {k: round(sum(v) / len(v), 3) for k, v in team_box.items() if v},
    }

    # PFR Advanced Defense stats
    pfr_def: dict[str, dict] = {}
    try:
        pfr_rows = _stream_csv_rows(
            f"https://github.com/nflverse/nflverse-data/releases/download/pfr_advstats/advstats_week_def_{season}.csv"
        )
        agg: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for r in pfr_rows:
            w_val = _safe_int(r.get("week"), 0) or 0
            if w_val >= week:
                continue
            tm = _canonical_abbr(r.get("team", ""))
            if tm not in target_teams:
                continue
            tgts = _safe_float(r.get("def_targets"), 0.0) or 0.0
            tkls = _safe_float(r.get("def_tackles_combined"), 0.0) or 0.0
            if tgts > 0:
                for col in ("def_completion_pct", "def_yards_allowed_per_tgt", "def_passer_rating_allowed"):
                    val = _safe_float(r.get(col))
                    if val is not None:
                        if col == "def_completion_pct" and val <= 1.0:
                            val *= 100.0
                        agg[tm][col].append(val)
            if tkls > 0:
                val = _safe_float(r.get("def_missed_tackle_pct"))
                if val is not None:
                    if val <= 1.0:
                        val *= 100.0
                    agg[tm]["def_missed_tackle_pct"].append(val)
        for tm, cols in agg.items():
            pfr_def[tm] = {
                "cmp_pct_allowed": round(sum(cols["def_completion_pct"]) / max(1, len(cols["def_completion_pct"])), 1)
                if cols["def_completion_pct"]
                else 64.0,
                "yds_per_tgt": round(sum(cols["def_yards_allowed_per_tgt"]) / max(1, len(cols["def_yards_allowed_per_tgt"])), 2)
                if cols["def_yards_allowed_per_tgt"]
                else 7.2,
                "passer_rating_allowed": round(sum(cols["def_passer_rating_allowed"]) / max(1, len(cols["def_passer_rating_allowed"])), 1)
                if cols["def_passer_rating_allowed"]
                else 90.0,
                "missed_tackle_pct": round(sum(cols["def_missed_tackle_pct"]) / max(1, len(cols["def_missed_tackle_pct"])), 1)
                if cols["def_missed_tackle_pct"]
                else 9.5,
            }
    except Exception:
        pass

    return {
        "player_games": player_games_joined,
        "player_snaps": player_snaps,
        "team_qb1": team_qb1,
        "team_l1_qb": team_l1_qb,
        "ftn_usage": ftn_usage,
        "def_tiers": def_tiers,
        "pfr_def": pfr_def,
    }


def fetch_kickoff_weather(home_abbr: str, kickoff_utc: datetime, offline_demo: bool = False) -> dict:
    home = _canonical_abbr(home_abbr)
    if home not in OUTDOOR_STADIUMS:
        return {
            "venue": f"{home} Dome / Controlled Roof",
            "is_indoor": True,
            "wind_mph": 0.0,
            "temp_f": 70,
            "forecast": "Indoor / Dome",
            "wind_adj_pts": 0.0,
        }
    venue, lat, lon = OUTDOOR_STADIUMS[home]
    if offline_demo:
        return {
            "venue": venue,
            "is_indoor": False,
            "wind_mph": 4.0,
            "temp_f": 34,
            "forecast": "Clear",
            "wind_adj_pts": 0.0,
        }
    try:
        pts = json.loads(http_get_text(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", ua=NWS_USER_AGENT))
        fc = json.loads(http_get_text(pts["properties"]["forecastHourly"], ua=NWS_USER_AGENT))
        periods = fc["properties"]["periods"]
        best_p = periods[0]
        best_diff = float("inf")
        for p in periods:
            try:
                p_dt = datetime.fromisoformat(str(p["startTime"]))
                diff = abs((p_dt - kickoff_utc).total_seconds())
                if diff < best_diff:
                    best_diff = diff
                    best_p = p
            except Exception:
                continue
        raw_wind = str(best_p.get("windSpeed", "6 mph"))
        nums = [float(tok) for tok in raw_wind.replace("to", " ").split() if tok.replace(".", "", 1).isdigit()]
        wind_mph = max(nums) if nums else 6.0
        temp_f = int(best_p.get("temperature", 45))
        short_fc = str(best_p.get("shortForecast", "Clear"))[:28]
        wind_adj = round(-0.3197 * max(0.0, wind_mph - 12.0), 2)
        if abs(wind_adj) < 0.005:
            wind_adj = 0.0
        return {
            "venue": venue,
            "is_indoor": False,
            "wind_mph": wind_mph,
            "temp_f": temp_f,
            "forecast": short_fc,
            "wind_adj_pts": wind_adj,
        }
    except Exception:
        nws = fetch_nws_wind(lat, lon)
        if nws:
            wind_mph, temp_f, short_fc = nws
            wind_adj = round(-0.3197 * max(0.0, wind_mph - 12.0), 2)
            return {
                "venue": venue,
                "is_indoor": False,
                "wind_mph": wind_mph,
                "temp_f": temp_f,
                "forecast": short_fc,
                "wind_adj_pts": 0.0 if abs(wind_adj) < 0.005 else wind_adj,
            }
        return {
            "venue": venue,
            "is_indoor": False,
            "wind_mph": 0.0,
            "temp_f": 45,
            "forecast": "NWS Unavailable",
            "wind_adj_pts": 0.0,
        }


# ---------------------------------------------------------------------------
# Candidate Scoring, Line-Movement Tracking & Injury Redistribution
# ---------------------------------------------------------------------------

def compute_injury_share_boosts(
    player_games: dict[str, list[dict]],
    out_players: dict[str, dict],
    team_abbr: str,
    team_qb1: dict[str, str] | None = None,
) -> dict[str, float]:
    """
    When an active-rotation skill teammate (WR/TE/RB, >=10% target/carry share) is OUT,
    redistribute 70% of vacated share proportionally across remaining healthy teammates.
    Starting QB1 absence is NEVER treated as a positive target/carry redistribution.
    """
    boosts: dict[str, float] = {}
    team_abbr = _canonical_abbr(team_abbr)
    qb1_norm = (team_qb1 or {}).get(team_abbr, "")

    team_players: list[tuple[str, str, float, float]] = []
    for norm_name, rows in player_games.items():
        recent = [r for r in rows if r["team"] == team_abbr][-5:]
        if not recent:
            continue
        pos = recent[-1]["position"]
        avg_tgt_share = sum(r["target_share"] for r in recent) / len(recent)
        avg_carries = sum(r["carries"] for r in recent) / len(recent)
        team_players.append((norm_name, pos, avg_tgt_share, avg_carries))

    # Passing/receiving share redistribution (WR/TE/RB only; exclude QB1)
    vacated_tgt = sum(
        ts
        for nm, pos, ts, _ in team_players
        if nm in out_players and pos != "QB" and nm != qb1_norm and ts >= 0.10
    )
    healthy_rec = [
        (nm, ts)
        for nm, pos, ts, _ in team_players
        if nm not in out_players and pos in ("WR", "TE", "RB") and ts > 0.03
    ]
    rec_pool = sum(ts for _, ts in healthy_rec)
    if vacated_tgt > 0 and rec_pool > 0:
        for nm, ts in healthy_rec:
            boost = min(0.12, (0.70 * vacated_tgt) * (ts / rec_pool))
            boosts[nm] = round(boosts.get(nm, 0.0) + boost, 4)

    # Rush share redistribution (RB)
    vacated_car = sum(car for nm, pos, _, car in team_players if nm in out_players and pos == "RB" and car >= 6.0)
    healthy_rb = [(nm, car) for nm, pos, _, car in team_players if nm not in out_players and pos == "RB" and car >= 2.0]
    rb_pool = sum(car for _, car in healthy_rb)
    if vacated_car > 0 and rb_pool > 0:
        for nm, car in healthy_rb:
            boost = min(0.12, 0.012 * (0.70 * vacated_car) * (car / rb_pool))
            boosts[nm] = round(boosts.get(nm, 0.0) + boost, 4)

    return boosts


def _team_recent_games(all_games: list[dict], team_abbr: str, season: int, week: int) -> list[dict]:
    t = _canonical_abbr(team_abbr)
    rows = []
    for g in all_games:
        gs = _safe_int(g.get("season"), 0) or 0
        gw = _safe_int(g.get("week"), 0) or 0
        if gs > season or (gs == season and gw >= week) or gs < season - 1:
            continue
        if _safe_float(g.get("away_score")) is None or _safe_float(g.get("home_score")) is None:
            continue
        if _canonical_abbr(g.get("away_team", "")) == t or _canonical_abbr(g.get("home_team", "")) == t:
            rows.append(g)
    rows.sort(key=lambda r: (_safe_int(r.get("season"), 0) or 0, _safe_int(r.get("week"), 0) or 0))
    return rows


def classify_qb1_out_status(
    team_qb1: dict[str, str],
    team_l1_qb: dict[str, str],
    out_players: dict[str, dict],
) -> tuple[set[str], set[str]]:
    """
    Distinguish newly-OUT QB1s (started team's L1 completed game) from already-priced
    backup QBs (QB1 already missed L1).
    """
    newly_out_qb_teams: set[str] = set()
    backup_active_teams: set[str] = set()
    for tm, qb1_norm in (team_qb1 or {}).items():
        if qb1_norm in out_players:
            l1_qb = (team_l1_qb or {}).get(tm, "")
            if l1_qb and l1_qb != qb1_norm:
                backup_active_teams.add(tm)
            else:
                newly_out_qb_teams.add(tm)
    return newly_out_qb_teams, backup_active_teams


def discrete_count_cdf(counts: list[float], line: float, side: str) -> float:
    """
    Non-negative Negative-Binomial count CDF (zero probability mass below 0).
    Returns P(X <= floor(line)) for Under and 1 - P(X <= floor(line)) for Over.
    """
    if not counts:
        return 0.5
    n = len(counts)
    mu = max(0.05, sum(counts) / n)
    sample_var = (sum((x - mu) ** 2 for x in counts) / (n - 1)) if n >= 2 else (mu * 1.15)
    var = max(mu * 1.15, sample_var)
    r = (mu * mu) / max(1e-6, var - mu)
    p = clamp(r / (r + mu), 1e-6, 1.0 - 1e-6)

    k_max = int(math.floor(float(line)))
    if k_max < 0:
        p_under = 0.0
    else:
        lg_r = math.lgamma(r)
        log_p = math.log(p)
        log_1mp = math.log(1.0 - p)
        p_under = 0.0
        for k in range(0, k_max + 1):
            log_pmf = math.lgamma(k + r) - lg_r - math.lgamma(k + 1) + r * log_p + k * log_1mp
            p_under += math.exp(log_pmf)
        p_under = clamp(p_under, 0.0, 1.0)
    return p_under if side == "Under" else (1.0 - p_under)


def soft_saturate_ev(raw_ev_pct: float) -> float:
    """Smoothly saturate single-leg EV above 10% (asymptote ~14%) instead of a flat clip."""
    if raw_ev_pct <= 10.0:
        return raw_ev_pct
    return 10.0 + 4.0 * math.tanh((raw_ev_pct - 10.0) / 6.0)


def compute_conviction_score(cand: dict) -> float:
    """
    Composite bettor-utility conviction score (0..100):
      - 45% Win Likelihood & Hit Consistency (0.60*p + 0.25*L10 + 0.15*L5 + SimDef bonus)
      - 35% Actionable Best-Book EV (with +EV tier boost when ev > 0)
      - 20% Line Value & Movement (book-shopping edge + favorable open->lock movement + liquidity)
    """
    p = float(cand.get("model_prob", 0.50))
    l10 = float(cand.get("l10_pct", p * 100.0)) / 100.0
    l5 = float(cand.get("l5_pct", l10 * 100.0)) / 100.0
    hit_raw = 0.60 * p + 0.25 * l10 + 0.15 * l5

    sim_games = cand.get("sim_def_games")
    if sim_games is None:
        rec = str(cand.get("sim_def_record", "0/0"))
        try:
            sim_games = int(rec.split("/")[-1])
        except Exception:
            sim_games = 0
    else:
        sim_games = int(sim_games)
    sim_rate = float(cand.get("sim_def_pct", 0.0)) / 100.0
    if sim_games >= 2 and sim_rate >= 0.60:
        sim_bonus = 0.03 + 0.03 * min(1.0, (sim_rate - 0.60) / 0.40)
    else:
        sim_bonus = 0.0
    hit_norm = clamp((hit_raw + sim_bonus - 0.45) / 0.40, 0.0, 1.0)

    ev = float(cand.get("ev_pct", 0.0)) / 100.0
    ev_base = clamp((ev + 0.025) / 0.145, 0.0, 1.0)
    ev_norm = clamp(ev_base + (0.12 if ev > 0.0 else 0.0), 0.0, 1.0)

    is_alt = str(cand.get("market", "")).endswith("_alternate")
    avg_odds = int(cand.get("avg_american_odds", -110))
    best_odds = int(cand.get("best_american_odds", avg_odds))
    avg_dec = american_to_decimal(avg_odds)
    best_dec_raw = american_to_decimal(best_odds)
    eff_best_dec = min(best_dec_raw, avg_dec * 1.12) if is_alt else best_dec_raw
    shop_edge = max(0.0, eff_best_dec - avg_dec)
    shop_norm = clamp(shop_edge / 0.15, 0.0, 1.0)

    imp_now = float(cand.get("implied_prob", 0.50))
    imp_open = float(cand.get("open_implied_prob", imp_now))
    imp_move = imp_now - imp_open
    move_norm = clamp(0.50 + (imp_move / 0.06) * 0.50, 0.0, 1.0)
    liq_bonus = 0.08 if int(cand.get("book_count", len(cand.get("books", {})))) >= 3 else 0.0
    value_norm = clamp(0.55 * shop_norm + 0.45 * move_norm + liq_bonus, 0.0, 1.0)

    return round(100.0 * (0.45 * hit_norm + 0.35 * ev_norm + 0.20 * value_norm), 2)


def score_quote_candidate(
    quote: dict,
    game: dict,
    all_games: list[dict],
    history: dict,
    weather: dict,
    injuries: dict,
    prior_snapshots: list[dict],
    weights: dict[str, float],
) -> dict | None:
    """Score one real live quote using the 7 calibrated feature pillars + multi-snapshot CLV."""
    market = quote["market"]
    entity = quote["entity"]
    side = quote["side"]
    line = float(quote["line"])
    away = _canonical_abbr(game["away_team"])
    home = _canonical_abbr(game["home_team"])
    season = _safe_int(game.get("season"), 2026) or 2026
    week = _safe_int(game.get("week"), 1) or 1

    out_players = injuries.get("out_players", {})
    norm_entity = normalize_player_name(entity)
    if market.startswith("player_") and norm_entity in out_players:
        return None  # Automatically exclude Out / Doubtful / Inactive players

    # 1. Exact L5, L10, and Vs Similar Defense Tier hit rates
    l5_hits: list[float] = []
    l10_hits: list[float] = []
    sim_hits: list[float] = []
    last10_vals: list[float] = []
    is_discrete_count = False
    sim_tier_label = "Mid-12"
    player_team = ""
    opp_team = ""
    player_pos = ""

    def_tiers = history.get("def_tiers", {})
    ftn_usage = history.get("ftn_usage", {})
    pfr_def = history.get("pfr_def", {})
    team_qb1 = history.get("team_qb1", {})
    team_l1_qb = history.get("team_l1_qb", {})
    newly_out_qb_teams, backup_active_teams = classify_qb1_out_status(team_qb1, team_l1_qb, out_players)

    if market in ("spreads", "totals"):
        player_team = entity if market == "spreads" else home
        opp_team = home if player_team == away else away
        tier_map = def_tiers.get("pass", {})
        opp_tier = tier_map.get(opp_team, "Mid-12")
        sim_tier_label = opp_tier

        if market == "totals":
            away_recent = _team_recent_games(all_games, away, season, week)
            home_recent = _team_recent_games(all_games, home, season, week)
            l5_games = [(away, g) for g in away_recent[-5:]] + [(home, g) for g in home_recent[-5:]]
            l10_games = [(away, g) for g in away_recent[-10:]] + [(home, g) for g in home_recent[-10:]]
            for tm_ref, g in l10_games:
                total_pts = float(g["away_score"]) + float(g["home_score"])
                hit = 1.0 if (total_pts > line if side == "Over" else total_pts < line) else (0.5 if total_pts == line else 0.0)
                l10_hits.append(hit)
                opp_in_g = _canonical_abbr(g["away_team"] if _canonical_abbr(g["home_team"]) == tm_ref else g["home_team"])
                if tier_map.get(opp_in_g, "Mid-12") == opp_tier:
                    sim_hits.append(hit)
            for _, g in l5_games:
                total_pts = float(g["away_score"]) + float(g["home_score"])
                l5_hits.append(
                    1.0 if (total_pts > line if side == "Over" else total_pts < line) else (0.5 if total_pts == line else 0.0)
                )
        else:
            player_recent = _team_recent_games(all_games, player_team, season, week)
            opp_recent = _team_recent_games(all_games, opp_team, season, week)

            def _ats_hit(g: dict, target_tm: str, pts_line: float) -> float:
                a_sc = float(g["away_score"])
                h_sc = float(g["home_score"])
                is_home = _canonical_abbr(g.get("home_team", "")) == target_tm
                margin = (h_sc - a_sc) if is_home else (a_sc - h_sc)
                adj = margin + pts_line
                return 1.0 if adj > 0 else (0.5 if adj == 0 else 0.0)

            l5_pairs = [(player_team, g, line) for g in player_recent[-5:]] + [(opp_team, g, -line) for g in opp_recent[-5:]]
            l10_pairs = [(player_team, g, line) for g in player_recent[-10:]] + [(opp_team, g, -line) for g in opp_recent[-10:]]
            for tm_ref, g, eff_line in l10_pairs:
                hit = _ats_hit(g, tm_ref, eff_line)
                # For opp_recent, opponent failing to cover -line equals target side covering
                if tm_ref == opp_team:
                    hit = 1.0 - hit
                l10_hits.append(hit)
                opp_in_g = _canonical_abbr(g["away_team"] if _canonical_abbr(g["home_team"]) == tm_ref else g["home_team"])
                if tier_map.get(opp_in_g, "Mid-12") == opp_tier:
                    sim_hits.append(hit)
            for tm_ref, g, eff_line in l5_pairs:
                hit = _ats_hit(g, tm_ref, eff_line)
                if tm_ref == opp_team:
                    hit = 1.0 - hit
                l5_hits.append(hit)

        # Weather & smart QB1 OUT recency context
        usage_score = 0.50
        def_matchup_score = 0.50
        wind_adj = float(weather.get("wind_adj_pts", 0.0))
        open_tot_line = None
        if prior_snapshots:
            for q0 in prior_snapshots[0].get("quotes", []):
                if q0.get("market") == "totals":
                    open_tot_line = float(q0["line"])
                    break
        tot_already_dropped = open_tot_line is not None and (open_tot_line - line) >= 2.0
        newly_out_cnt = sum(1 for t in (away, home) if t in newly_out_qb_teams)
        backup_cnt = sum(1 for t in (away, home) if t in backup_active_teams)
        apply_tot_qb_pen = newly_out_cnt > 0 and not tot_already_dropped
        qb_total_pen = -1.5 * newly_out_cnt if apply_tot_qb_pen else 0.0

        if market == "totals":
            eff_delta = wind_adj + qb_total_pen
            if side == "Under":
                weather_score = clamp(0.50 + (-eff_delta) * 0.10, 0.25, 0.85)
            else:
                weather_score = clamp(0.50 - (-eff_delta) * 0.10, 0.15, 0.75)
        else:
            if player_team in newly_out_qb_teams:
                usage_score = 0.44
            elif opp_team in newly_out_qb_teams:
                usage_score = 0.56
            weather_score = 0.50

        if market == "totals" and apply_tot_qb_pen:
            qb_note = f" | New QB1 Out ({qb_total_pen:+.1f} pt)"
        elif backup_cnt > 0:
            qb_note = " | Backup QB Active"
        else:
            qb_note = ""
        context_note = f"{weather['venue']} {weather['wind_mph']:.0f}mph {weather['temp_f']}F | Opp {opp_tier} Def{qb_note}"
    else:
        stat_col = MARKET_TO_STAT.get(market, "receiving_yards")
        p_rows = history.get("player_games", {}).get(norm_entity, [])
        if not p_rows:
            return None  # Require real historical player stats rather than guessing
        recent_rows = [r for r in p_rows if r["team"] in (away, home)]
        if not recent_rows:
            recent_rows = p_rows
        player_team = recent_rows[-1]["team"]
        if player_team not in (away, home):
            return None
        opp_team = home if player_team == away else away
        player_pos = recent_rows[-1]["position"]

        qb_norms = set((team_qb1 or {}).values()) | set((team_l1_qb or {}).values())
        is_qb_player = (player_pos.upper() == "QB") or (norm_entity in qb_norms)
        if (
            market.replace("_alternate", "") == "player_rush_yds"
            and side == "Over"
            and line <= 2.5
            and is_qb_player
        ):
            return None  # Exclude pocket-QB kneel-down (-1 yd) rush-yard Overs

        snaps = history.get("player_snaps", {}).get(norm_entity, [])
        row_snaps = [float(r["offense_pct"]) for r in recent_rows[-5:] if r.get("offense_pct") is not None]
        snap_window = snaps[-5:] if snaps else row_snaps
        avg_snap = (sum(snap_window) / len(snap_window)) if snap_window else 0.65
        # Require >= 40% average offensive snap share over L5 (or primary QB starter)
        if snap_window and avg_snap < 0.40:
            recent_atts = sum(float(r.get("attempts", 0.0)) for r in recent_rows[-3:]) / max(1, len(recent_rows[-3:]))
            if not (player_pos == "QB" and recent_atts >= 15.0):
                return None

        is_rush = "rush" in market
        tier_key = "rush" if is_rush else "pass"
        tier_map = def_tiers.get(tier_key, {})
        sim_tier_label = tier_map.get(opp_team, "Mid-12")

        last10 = recent_rows[-10:]
        for r in last10:
            val = float(r.get(stat_col, 0.0))
            last10_vals.append(val)
            hit = 1.0 if (val > line if side == "Over" else val < line) else (0.5 if val == line else 0.0)
            l10_hits.append(hit)
            if tier_map.get(r["opponent"], "Mid-12") == sim_tier_label:
                sim_hits.append(hit)
        l5_hits = l10_hits[-5:]
        base_mkt = market.replace("_alternate", "")
        is_discrete_count = base_mkt in DISCRETE_COUNT_MARKETS or (
            line <= 8.5 and bool(last10_vals) and all(abs(v - round(v)) < 1e-6 for v in last10_vals)
        )

        # Usage & FTN charting
        avg_tgt_sh = sum(r["target_share"] for r in last10[-5:]) / max(1, len(last10[-5:]))
        first2_rate = ftn_usage.get("player_first2_read_rate", {}).get(norm_entity, 0.55)
        oop_rate = ftn_usage.get("team_oop_rate", {}).get(player_team, 0.14)
        box_rate = ftn_usage.get("team_stacked_box_rate", {}).get(opp_team, 0.22)
        inj_boosts = compute_injury_share_boosts(history.get("player_games", {}), out_players, player_team, team_qb1=team_qb1)
        inj_boost = inj_boosts.get(norm_entity, 0.0)

        if is_rush:
            base_usage = 0.45 + 0.20 * (avg_snap - 0.55) - 0.25 * (box_rate - 0.22) + inj_boost
            usage_score = clamp(base_usage if side == "Over" else (1.0 - base_usage), 0.20, 0.85)
        elif "pass" in market:
            base_usage = 0.48 + 0.18 * (oop_rate - 0.14) + 0.15 * (avg_snap - 0.80)
            usage_score = clamp(base_usage if side == "Over" else (1.0 - base_usage), 0.20, 0.85)
        else:
            base_usage = 0.46 + 0.35 * (avg_tgt_sh - 0.18) + 0.22 * (first2_rate - 0.50) + inj_boost
            usage_score = clamp(base_usage if side == "Over" else (1.0 - base_usage), 0.20, 0.85)

        # PFR Defender / Coverage Matchup + Positional EPA
        opp_pfr = pfr_def.get(opp_team, {})
        cmp_allowed = opp_pfr.get("cmp_pct_allowed", 64.0)
        ypt = opp_pfr.get("yds_per_tgt", 7.2)
        pr_allowed = opp_pfr.get("passer_rating_allowed", 90.0)
        miss_tkl = opp_pfr.get("missed_tackle_pct", 9.5)
        pass_epa = def_tiers.get("pass_epa_mean", {}).get(opp_team, 0.0)
        rush_epa = def_tiers.get("rush_epa_mean", {}).get(opp_team, 0.0)

        if is_rush:
            base_def = 0.50 + 0.80 * rush_epa + 0.015 * (miss_tkl - 9.5)
        else:
            base_def = 0.50 + 0.80 * pass_epa + 0.008 * (cmp_allowed - 64.0) + 0.04 * (ypt - 7.2) + 0.004 * (pr_allowed - 90.0)
        def_matchup_score = clamp(base_def if side == "Over" else (1.0 - base_def), 0.20, 0.85)

        wind_adj = float(weather.get("wind_adj_pts", 0.0))
        if "pass" in market or "rec" in market:
            delta_w = 0.05 * wind_adj
            weather_score = clamp(0.50 + (delta_w if side == "Over" else -delta_w), 0.25, 0.78)
        else:
            delta_w = -0.03 * wind_adj
            weather_score = clamp(0.50 + (delta_w if side == "Over" else -delta_w), 0.30, 0.75)

        if not is_rush and player_team in newly_out_qb_teams:
            qb_tag = " | New QB1 Out (-4%)"
        elif not is_rush and player_team in backup_active_teams:
            qb_tag = " | Backup QB Active"
        else:
            qb_tag = ""
        boost_tag = f" +{int(round(inj_boost * 100))}% InjShare" if inj_boost > 0.01 else ""
        if is_rush:
            context_note = f"Snap {int(round(avg_snap*100))}% | Box {int(round(box_rate*100))}% | MissTkl {miss_tkl:.1f}%{boost_tag}"
        elif "pass" in market:
            context_note = f"OffScript {int(round(oop_rate*100))}% | Def Cmp {cmp_allowed:.1f}% PR {pr_allowed:.0f}{qb_tag}"
        else:
            context_note = f"1st/2nd Read {int(round(first2_rate*100))}% | TgtSh {int(round(avg_tgt_sh*100))}% | {ypt:.1f} YPT{boost_tag}{qb_tag}"

    # Empirical Consistency Gate: reject contradictory cards (e.g. L5 0/5, L10 1/8)
    l10_raw_rate = (sum(l10_hits) / len(l10_hits)) if l10_hits else 0.0
    l5_raw_rate = (sum(l5_hits) / len(l5_hits)) if l5_hits else 0.0
    if not (l10_raw_rate >= 0.40 and (l5_raw_rate >= 0.40 or l10_raw_rate >= 0.50)):
        return None

    # Empirical-Bayes shrunk hit rates (raw percentages kept intact for card display)
    def _shrunk_rate(hits: list[float], prior_p: float) -> tuple[float, float, str]:
        if not hits:
            return prior_p, round(prior_p * 100.0, 1), "0/0"
        raw = sum(hits) / len(hits)
        wins = int(round(sum(hits)))
        shrunk = (sum(hits) + 2.0 * prior_p) / (len(hits) + 2.0)
        return shrunk, round(raw * 100.0, 1), f"{wins}/{len(hits)}"

    mkt_imp = float(quote["avg_implied_prob"])
    devig_imp = float(quote.get("devig_implied_prob") or clamp(mkt_imp / 1.045, 0.01, 0.99))
    l5_score, l5_pct, l5_rec = _shrunk_rate(l5_hits, devig_imp)
    l10_score, l10_pct, l10_rec = _shrunk_rate(l10_hits, devig_imp)
    sim_score, sim_pct, sim_rec = _shrunk_rate(sim_hits, l10_score)

    if is_discrete_count and last10_vals:
        nb_prob = discrete_count_cdf(last10_vals, line, side)
        lap_l10 = (sum(l10_hits) + 1.0) / (len(l10_hits) + 2.0)
        lap_l5 = (sum(l5_hits) + 1.0) / (len(l5_hits) + 2.0)
        emp_blend = 0.60 * lap_l10 + 0.40 * lap_l5
        count_blended = clamp(0.65 * nb_prob + 0.35 * emp_blend, 0.01, 0.99)
        l5_score = count_blended
        l10_score = count_blended

    # Multi-snapshot line-movement & consensus-vs-best-book score
    hist_points: list[dict] = []
    for snap in prior_snapshots:
        for q in snap.get("quotes", []):
            if (
                q.get("market") == market
                and q.get("entity") == entity
                and q.get("side") == side
                and abs(float(q.get("line", -9999)) - line) < 1e-6
            ):
                hist_points.append(
                    {
                        "checkpoint": snap.get("checkpoint", "open"),
                        "avg_american_odds": int(q["avg_american_odds"]),
                        "avg_implied_prob": float(q["avg_implied_prob"]),
                    }
                )
                break

    open_imp = hist_points[0]["avg_implied_prob"] if hist_points else mkt_imp
    open_odds = hist_points[0]["avg_american_odds"] if hist_points else int(quote["avg_american_odds"])
    imp_move = mkt_imp - open_imp  # positive = market steamed toward this side; negative = drifted cheaper
    best_imp = american_to_implied(quote["best_american_odds"])
    book_edge = max(0.0, mkt_imp - best_imp)
    # Sharp steam early confirms signal, while massive late steam that kills price reduces EV naturally
    line_move_score = clamp(0.50 + 0.45 * imp_move + 1.2 * book_edge, 0.25, 0.85)

    # Center contextual pillars around devig_imp so tail alt lines don't inflate toward 50%
    def _center_on_market(raw_signal: float) -> float:
        return clamp(devig_imp + 0.30 * (raw_signal - 0.50), 0.01, 0.95)

    feature_scores = {
        "l5_hit": round(l5_score, 4),
        "l10_hit": round(l10_score, 4),
        "sim_def_hit": round(sim_score, 4),
        "usage_ftn": round(_center_on_market(usage_score), 4),
        "def_matchup_pfr": round(_center_on_market(def_matchup_score), 4),
        "line_movement_clv": round(_center_on_market(line_move_score), 4),
        "weather_adj": round(_center_on_market(weather_score), 4),
    }

    weighted_raw = sum(weights.get(k, 0.0) * v for k, v in feature_scores.items())

    # Pre-shrinkage newly-OUT QB1 adjustments (0% extra haircut when backup already started L1)
    if market == "totals" and apply_tot_qb_pen:
        shift = 0.035 * newly_out_cnt
        weighted_raw = clamp(weighted_raw - shift if side == "Over" else weighted_raw + shift, 0.01, 0.95)
    elif market.startswith("player_") and "rush" not in market and player_team in newly_out_qb_teams:
        if side == "Over":
            weighted_raw = clamp(weighted_raw * 0.96, 0.01, 0.95)
        else:
            weighted_raw = clamp(1.0 - (1.0 - weighted_raw) * 0.96, 0.01, 0.95)

    # Bayesian market shrinkage: 35%/65% standard markets, 25%/75% alternate markets
    is_alt = market.endswith("_alternate")
    model_w = 0.25 if is_alt else 0.35
    model_prob = clamp(model_w * weighted_raw + (1.0 - model_w) * devig_imp, 0.01, 0.92)

    avg_dec = american_to_decimal(quote["avg_american_odds"])
    best_dec_raw = american_to_decimal(quote["best_american_odds"])
    eff_best_dec = min(best_dec_raw, avg_dec * 1.12) if is_alt else best_dec_raw
    raw_ev_pct = (model_prob * eff_best_dec - 1.0) * 100.0
    if raw_ev_pct > 10.0:
        ev_pct = soft_saturate_ev(raw_ev_pct)
        model_prob = clamp((1.0 + ev_pct / 100.0) / eff_best_dec, 0.01, 0.92)
    else:
        ev_pct = raw_ev_pct
    ev_vs_avg = soft_saturate_ev((model_prob * avg_dec - 1.0) * 100.0)
    best_ev_pct = ev_pct

    # Quarter-Kelly sizing (0.50u to 1.50u) using actionable best-book decimal odds
    b = eff_best_dec - 1.0
    full_kelly = max(0.0, (model_prob * b - (1.0 - model_prob)) / b) if b > 0 else 0.0
    quarter_kelly_units = clamp(round((0.25 * full_kelly * 25.0) * 20.0) / 20.0, 0.50, 1.50)

    if market == "spreads":
        pick_label = f"{entity} {line:+.1f} Spread"
    elif market == "totals":
        pick_label = f"Game Total {side} {line:g}"
    else:
        pick_label = f"{entity} {side} {line:g} {MARKET_LABELS.get(market, market)}"

    bc = int(quote.get("book_count", len(quote.get("books", {}))))
    book_word = "book" if bc == 1 else "books"
    trend_str = (
        f"Open {format_american(open_odds)} -> Now {format_american(quote['avg_american_odds'])}"
        if hist_points
        else f"Live {format_american(quote['avg_american_odds'])} ({bc} {book_word})"
    )

    cand = {
        "pick_id": f"{market}|{entity}|{side}|{line:g}",
        "market": market,
        "entity": entity,
        "team": player_team,
        "opponent": opp_team,
        "position": player_pos,
        "side": side,
        "line": line,
        "pick_label": pick_label,
        "units": round(quarter_kelly_units, 2),
        "avg_american_odds": int(quote["avg_american_odds"]),
        "best_book": quote["best_book"],
        "best_american_odds": int(quote["best_american_odds"]),
        "book_count": int(quote.get("book_count", len(quote.get("books", {})))),
        "books": quote["books"],
        "implied_prob": round(mkt_imp, 5),
        "model_prob": round(model_prob, 5),
        "ev_pct": round(ev_pct, 2),
        "best_ev_pct": round(best_ev_pct, 2),
        "ev_vs_avg": round(ev_vs_avg, 2),
        "l5_pct": l5_pct,
        "l5_record": l5_rec,
        "l10_pct": l10_pct,
        "l10_record": l10_rec,
        "sim_def_pct": sim_pct,
        "sim_def_record": sim_rec,
        "sim_def_games": len(sim_hits),
        "sim_def_tier": sim_tier_label,
        "context_note": context_note,
        "open_american_odds": int(open_odds),
        "open_implied_prob": round(open_imp, 5),
        "price_trend": trend_str,
        "feature_scores": feature_scores,
        "conviction_score": 0.0,
    }
    cand["conviction_score"] = compute_conviction_score(cand)
    return cand


def select_top_singles(scored_candidates: list[dict], top_n: int = 5) -> list[dict]:
    """
    Select top N distinct single bets ranked by composite bettor-utility conviction_score.
    Enforces hard guardrails:
      - Avg odds in [-135, +155]
      - Actionable EV >= -2.5% (never falls back to bad-price traps)
      - Main lines: model_prob >= 0.50; Alternate lines: model_prob >= 0.47 and l10_pct >= 60.0
      - Excludes QB player_rush_yds Overs when line <= 2.5 (kneel-down trap)
      - Tier 1: exact-line book_count >= 2 preferred; Tier 2: fills remaining slots from
        non-alternate main-line markets carried by >= 2 distinct books across staggered lines
      - At most 1 alternate-market leg
      - Diversification caps: <=2 same (team, mkt, side), <=3 same mkt, <=3 same-team player props
    """
    def _passes_hard_floors(c: dict) -> bool:
        odds = int(c["avg_american_odds"])
        if not (-135 <= odds <= 155):
            return False
        if float(c["ev_pct"]) < -2.5:
            return False
        mkt = str(c.get("market", ""))
        base_mkt = mkt.replace("_alternate", "")
        if (
            str(c.get("position", "")).upper() == "QB"
            and base_mkt == "player_rush_yds"
            and str(c.get("side", "")) == "Over"
            and float(c.get("line", 99.0)) <= 2.5
        ):
            return False
        is_alt = mkt.endswith("_alternate")
        p_shrunk = float(c["model_prob"])
        if is_alt:
            return p_shrunk >= 0.47 and float(c.get("l10_pct", 0.0)) >= 60.0
        return p_shrunk >= 0.50

    staggered_books: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for sc in scored_candidates:
        mkt_s = str(sc.get("market", ""))
        if mkt_s.endswith("_alternate"):
            continue
        staggered_books[
            (mkt_s, normalize_player_name(str(sc.get("entity", ""))), str(sc.get("side", "")))
        ].update((sc.get("books") or {}).keys())

    qualified = [c for c in scored_candidates if _passes_hard_floors(c)]
    if not qualified:
        return []

    tier1 = [c for c in qualified if int(c.get("book_count", len(c.get("books", {})))) >= 2]
    tier2 = [
        c
        for c in qualified
        if int(c.get("book_count", len(c.get("books", {})))) < 2
        and not str(c.get("market", "")).endswith("_alternate")
        and len(
            staggered_books[
                (str(c.get("market", "")), normalize_player_name(str(c.get("entity", ""))), str(c.get("side", "")))
            ]
        )
        >= 2
    ]
    tiers = [tier1, tier2] if (tier1 or tier2) else [qualified]

    selected: list[dict] = []
    seen_player_base_mkt: set[tuple[str, str]] = set()
    alt_count = 0
    team_mkt_side_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    mkt_counts: dict[str, int] = defaultdict(int)
    team_prop_counts: dict[str, int] = defaultdict(int)

    for tier_pool in tiers:
        if not tier_pool or len(selected) >= top_n:
            continue
        enriched: list[dict] = []
        for c in tier_pool:
            c_copy = dict(c)
            c_copy["conviction_score"] = compute_conviction_score(c_copy)
            enriched.append(c_copy)

        ordered = sorted(
            enriched,
            key=lambda c: (float(c["conviction_score"]), float(c["ev_pct"]), float(c["model_prob"])),
            reverse=True,
        )
        for c in ordered:
            is_alt = str(c.get("market", "")).endswith("_alternate")
            if is_alt and alt_count >= 1:
                continue
            base_mkt = c["market"].replace("_alternate", "")
            tm = str(c.get("team", ""))
            side = str(c.get("side", ""))
            key = (normalize_player_name(c["entity"]), base_mkt)
            if key in seen_player_base_mkt:
                continue
            if team_mkt_side_counts[(tm, base_mkt, side)] >= 2:
                continue
            if mkt_counts[base_mkt] >= 3:
                continue
            if c["market"].startswith("player_") and tm and team_prop_counts[tm] >= 3:
                continue

            seen_player_base_mkt.add(key)
            team_mkt_side_counts[(tm, base_mkt, side)] += 1
            mkt_counts[base_mkt] += 1
            if c["market"].startswith("player_") and tm:
                team_prop_counts[tm] += 1
            selected.append(c)
            if is_alt:
                alt_count += 1
            if len(selected) >= top_n:
                break
    return selected


# ---------------------------------------------------------------------------
# 40,000-Draw Antithetic Student-t Copula (df=5) + 15-22% Haircut SGP Builder
# ---------------------------------------------------------------------------

def student_t5_cdf(t: np.ndarray | float) -> np.ndarray | float:
    """Exact closed-form CDF of Student-t with df=5."""
    x = np.asarray(t, dtype=np.float64) / math.sqrt(5.0)
    u = 1.0 + x * x
    return 0.5 + (np.arctan(x) + x / u + (2.0 * x) / (3.0 * u * u)) / math.pi


def student_t5_ppf(p: float) -> float:
    """Machine-precision inverse CDF of Student-t(df=5) via bisection."""
    target = clamp(float(p), 1e-6, 1.0 - 1e-6)
    lo, hi = -40.0, 40.0
    for _ in range(55):
        mid = 0.5 * (lo + hi)
        if float(student_t5_cdf(mid)) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _pair_correlation(leg_a: dict, leg_b: dict, game_total_line: float = 44.0) -> float:
    """Domain-calibrated NFL same-game correlation between two legs."""
    ma = leg_a["market"].replace("_alternate", "")
    mb = leg_b["market"].replace("_alternate", "")
    ta, tb = leg_a.get("team", ""), leg_b.get("team", "")
    same_team = bool(ta and tb and ta == tb)
    sa = 1.0 if leg_a["side"] in ("Over", "Home", "Away") else -1.0
    sb = 1.0 if leg_b["side"] in ("Over", "Home", "Away") else -1.0

    # Flip sign for spread underdog vs favorite proxy
    if ma == "spreads":
        sa = 1.0 if float(leg_a["line"]) < 0 else -0.8
    if mb == "spreads":
        sb = 1.0 if float(leg_b["line"]) < 0 else -0.8

    base = 0.05
    pair = tuple(sorted((ma, mb)))
    if pair in (("player_pass_yds", "player_reception_yds"), ("player_pass_yds", "player_receptions")):
        base = 0.52 if same_team else 0.14
    elif pair in (
        ("player_reception_yds", "player_receptions"),
        ("player_reception_yds", "player_reception_yds"),
        ("player_receptions", "player_receptions"),
    ):
        if leg_a["entity"] == leg_b["entity"]:
            base = 0.72
        elif same_team:
            base = -0.12 if game_total_line < 41.5 else 0.06
        else:
            base = 0.12
    elif "totals" in pair and ("player_pass_yds" in pair or "player_reception_yds" in pair or "player_receptions" in pair):
        base = 0.38
    elif "totals" in pair and "player_rush_yds" in pair:
        base = 0.16
    elif pair == ("player_pass_yds", "player_rush_yds"):
        base = -0.18 if same_team else -0.05
    elif pair == ("player_rush_yds", "spreads"):
        base = 0.34 if same_team else -0.22
    elif pair == ("player_pass_yds", "spreads"):
        base = -0.12 if same_team else 0.18
    elif pair == ("player_pass_yds", "player_pass_yds"):
        base = 0.24
    elif pair == ("spreads", "totals"):
        base = 0.12

    rho = clamp(base * sa * sb, -0.75, 0.75)
    # Two Under legs from the same offense share common low-volume game-script correlation
    if (
        same_team
        and ma.startswith("player_")
        and mb.startswith("player_")
        and leg_a.get("side") == "Under"
        and leg_b.get("side") == "Under"
    ):
        rho = max(rho, 0.18)
    return rho


def build_correlation_matrix(legs: list[dict], game_total_line: float = 44.0) -> np.ndarray:
    k = len(legs)
    mat = np.eye(k, dtype=np.float64)
    for i in range(k):
        for j in range(i + 1, k):
            rho = _pair_correlation(legs[i], legs[j], game_total_line=game_total_line)
            mat[i, j] = rho
            mat[j, i] = rho
    # Ensure strict positive semi-definite
    vals, vecs = np.linalg.eigh(mat)
    vals = np.maximum(vals, 1e-4)
    psd = vecs @ np.diag(vals) @ vecs.T
    d = np.sqrt(np.diag(psd))
    corr = psd / np.outer(d, d)
    np.fill_diagonal(corr, 1.0)
    return corr


def student_t_copula_joint_prob(
    probs: list[float],
    corr_matrix: np.ndarray,
    df: int = 5,
    n_draws: int = 40000,
    seed: int = 42,
) -> float:
    """
    Estimate joint hit probability via n_draws antithetic Student-t Copula draws (df=5).
    Uses n_draws//2 normal vectors paired with their exact negated antithetic draws.
    """
    k = len(probs)
    if k == 0:
        return 0.0
    if k == 1:
        return float(probs[0])

    half = max(1, n_draws // 2)
    rng = np.random.default_rng(seed)
    chol = np.linalg.cholesky(corr_matrix)
    z_half = rng.standard_normal(size=(half, k)) @ chol.T
    z_all = np.vstack([z_half, -z_half])

    chi2_half = rng.chisquare(df=df, size=(half, 1))
    scale_half = np.sqrt(float(df) / chi2_half)
    scale_all = np.vstack([scale_half, scale_half])
    t_draws = z_all * scale_all

    thresholds = np.array([student_t5_ppf(p) for p in probs], dtype=np.float64)
    hits = np.all(t_draws <= thresholds[None, :], axis=1)
    return float(np.mean(hits))


def build_optimal_sgp_parlay(
    singles: list[dict],
    stake_units: float = 0.25,
    qb1_out_teams: set[str] | None = None,
    game_total_line: float = 44.0,
) -> dict | None:
    """
    Evaluate candidate 2-to-3 leg subsets of the Top 5 singles using 40,000 antithetic
    Student-t(df=5) Copula draws, priced on a single real sportsbook carrying all legs
    (fallback to Avg Book only when no single book carries all legs).
    Applies correlation-proportional shading: haircut = min(0.20, 0.02 + 0.36 * max(0, avg_positive_rho)).
    Enforces copula_hit_prob >= 0.18 and sgp_ev >= -3.5%, ranked by 0.55*hit_norm + 0.45*ev_norm.
    """
    if len(singles) < 2:
        return None

    qb1_out = qb1_out_teams or set()
    best_parlay: dict | None = None
    best_score = -1e9
    k_total = min(5, len(singles))
    preferred_books = ["FanDuel", "DraftKings", "BetMGM", "Caesars"]

    for r in range(2, min(3, k_total) + 1):
        for idxs in itertools.combinations(range(k_total), r):
            legs = [singles[i] for i in idxs]
            # Max 1 receiving leg (player_receptions / player_reception_yds) per (team, direction)
            rec_team_side_counts: dict[tuple[str, str], int] = defaultdict(int)
            for l in legs:
                bm = str(l.get("market", "")).replace("_alternate", "")
                if bm in ("player_reception_yds", "player_receptions"):
                    rec_team_side_counts[(str(l.get("team", "")), str(l.get("side", "")))] += 1
            if any(cnt > 1 for cnt in rec_team_side_counts.values()):
                continue

            if qb1_out:
                rec_over_counts: dict[str, int] = defaultdict(int)
                for l in legs:
                    bm = str(l.get("market", "")).replace("_alternate", "")
                    if bm in ("player_reception_yds", "player_receptions") and l.get("side") == "Over":
                        tm = str(l.get("team", ""))
                        if tm in qb1_out:
                            rec_over_counts[tm] += 1
                if any(cnt >= 2 for cnt in rec_over_counts.values()):
                    continue

            corr = build_correlation_matrix(legs, game_total_line=game_total_line)
            model_probs = [float(l["model_prob"]) for l in legs]

            # Find all real sportsbooks carrying all r legs
            extra_books = [
                bk for bk in (legs[0].get("books") or {}).keys() if bk not in preferred_books
            ]
            candidate_books = preferred_books + extra_books
            common_books = [
                bk for bk in candidate_books if all(bk in (l.get("books") or {}) for l in legs)
            ]

            if common_books:
                sgp_book = max(
                    common_books,
                    key=lambda bk: math.prod(american_to_decimal(int(l["books"][bk])) for l in legs),
                )
                mkt_probs = [american_to_implied(int(l["books"][sgp_book])) for l in legs]
                pricing_label = f"{sgp_book} SGP"
                leg_book_odds = [int(l["books"][sgp_book]) for l in legs]
            else:
                sgp_book = "Avg Book"
                mkt_probs = [float(l["implied_prob"]) for l in legs]
                pricing_label = "Est. Avg Book SGP"
                leg_book_odds = [int(l["avg_american_odds"]) for l in legs]

            joint_model = student_t_copula_joint_prob(model_probs, corr, df=5, n_draws=40000, seed=42 + r * 100 + sum(idxs))
            joint_mkt = student_t_copula_joint_prob(mkt_probs, corr, df=5, n_draws=40000, seed=1042 + r * 100 + sum(idxs))
            if joint_model < 0.18:
                continue

            pair_rhos = [float(corr[i, j]) for i in range(r) for j in range(i + 1, r)]
            avg_positive_rho = sum(max(0.0, rho) for rho in pair_rhos) / max(1, len(pair_rhos))
            haircut = min(0.20, 0.02 + 0.36 * max(0.0, avg_positive_rho))

            est_book_dec = max(1.10, (1.0 / max(1e-6, joint_mkt)) * (1.0 - haircut))
            est_book_odds = decimal_to_american(est_book_dec)
            est_ev_pct = (joint_model * est_book_dec - 1.0) * 100.0
            if est_ev_pct < -3.5:
                continue

            copula_hit_prob_norm = clamp((joint_model - 0.18) / 0.27, 0.0, 1.0)
            sgp_ev_norm = clamp(
                (est_ev_pct / 100.0 + 0.035) / 0.135 + (0.10 if est_ev_pct > 0.0 else 0.0),
                0.0,
                1.0,
            )
            rank_score = 0.55 * copula_hit_prob_norm + 0.45 * sgp_ev_norm

            if rank_score > best_score:
                best_score = rank_score
                best_parlay = {
                    "label": f"{r}-Leg {pricing_label}",
                    "sgp_book": sgp_book,
                    "leg_count": r,
                    "legs": [
                        {
                            "pick_id": l["pick_id"],
                            "pick_label": l["pick_label"],
                            "market": l["market"],
                            "entity": l["entity"],
                            "side": l["side"],
                            "line": l["line"],
                            "avg_american_odds": l["avg_american_odds"],
                            "book_american_odds": leg_book_odds[idx_l],
                        }
                        for idx_l, l in enumerate(legs)
                    ],
                    "units": round(stake_units, 2),
                    "copula_df": 5,
                    "copula_draws": 40000,
                    "copula_model_prob": round(joint_model, 5),
                    "copula_market_prob": round(joint_mkt, 5),
                    "haircut_pct": round(haircut * 100.0, 1),
                    "est_book_decimal": round(est_book_dec, 3),
                    "est_book_american_odds": int(est_book_odds),
                    "est_ev_pct": round(est_ev_pct, 2),
                    "pricing_label": pricing_label,
                    "sgp_rank_score": round(rank_score * 100.0, 2),
                }
    return best_parlay


# ---------------------------------------------------------------------------
# Zero-Hallucination 7-Beat Narration Generator & Verifier
# ---------------------------------------------------------------------------

PRIMETIME_COMMENT_CTA_BEAT = (
    "Screenshot this five-leg card—comment which leg sells, "
    "and tap the Related Video or channel profile link."
)


def select_primetime_hook_pick(payload: dict) -> dict | None:
    """Select the highest-EV verified single from the locked top-5 card (ties broken by conviction rank)."""
    singles = payload.get("singles") or []
    if not singles:
        return None
    return max(singles[:5], key=lambda s: float(s.get("ev_pct", -999.0)))


def hook_entity_label(pick: dict, payload: dict) -> str:
    """Format a clean spoken entity label for the Scene-1 hook."""
    mkt = str(pick.get("market", ""))
    if mkt == "spreads":
        return f"{team_nickname(str(pick.get('entity', '')))} spread"
    if mkt == "totals":
        away_nick = team_nickname(str(payload.get("away_team", "")))
        home_nick = team_nickname(str(payload.get("home_team", "")))
        return f"{away_nick} versus {home_nick} total"
    return str(pick.get("entity", "")).strip()


def build_primetime_cta_beat(payload: dict) -> str:
    """Build Beat-7 closing CTA preserving team nicknames, comment prompt, and Related Video / Profile link."""
    away_nick = team_nickname(str(payload.get("away_team", "")))
    home_nick = team_nickname(str(payload.get("home_team", "")))
    if away_nick and home_nick:
        return (
            f"Screenshot this {away_nick} versus {home_nick} card—comment which leg sells, "
            "and tap the Related Video or channel profile link."
        )
    return PRIMETIME_COMMENT_CTA_BEAT


def spoken_pick_label(pick_label: str) -> str:
    """Expand compact card abbreviations into natural spoken words for TTS only."""
    s = str(pick_label)
    replacements = [
        ("Alt Rec Yds", "receiving yards"),
        ("Rec Yds", "receiving yards"),
        ("Alt Rush Yds", "rushing yards"),
        ("Rush Yds", "rushing yards"),
        ("Alt Pass Yds", "passing yards"),
        ("Pass Yds", "passing yards"),
        ("Game Total", "game total"),
        ("Spread", "spread"),
    ]
    for old, new in replacements:
        s = s.replace(old, new)
    return s


def spotlight_slot_label(reason: str) -> str:
    r = (reason or "").strip()
    mapping = {
        "Thursday Night Football": "TNF",
        "Monday Night Football": "MNF",
        "Sunday Night Football": "SNF",
        "Sunday Game of the Week": "GOTW",
        "Sunday International / Early Standalone": "INTL",
        "Postseason (SB)": "Super Bowl",
        "Postseason (CON)": "Conference",
        "Postseason (DIV)": "Divisional",
        "Postseason (WC)": "Wild Card",
        "Saturday Standalone": "Saturday",
    }
    if r in mapping:
        return mapping[r]
    return r.split()[0] if r else "Primetime"


def build_primetime_fallback_segments(payload: dict) -> list[str]:
    away_nick = team_nickname(str(payload.get("away_team", "")))
    home_nick = team_nickname(str(payload.get("home_team", "")))
    singles = payload.get("singles") or []
    hook_pick = select_primetime_hook_pick(payload)

    if hook_pick and float(hook_pick.get("ev_pct", -999.0)) >= 0.5:
        ev_val = float(hook_pick["ev_pct"])
        ent_lbl = hook_entity_label(hook_pick, payload)
        beat1 = f"Books missed a +{ev_val:.1f}% edge on {ent_lbl} tonight — here's the full quant breakdown."
    elif hook_pick:
        win_pct_i = int(round(float(hook_pick["model_prob"]) * 100.0))
        ent_lbl = hook_entity_label(hook_pick, payload)
        beat1 = f"{win_pct_i}% model win rate on {ent_lbl} tonight — here's the full quant breakdown."
    else:
        beat1 = f"5 model edges locked for {away_nick} versus {home_nick} tonight — here's the full quant breakdown."

    beats = [beat1]
    for idx, s in enumerate(singles[:5], start=1):
        win_pct_i = int(round(float(s["model_prob"]) * 100.0))
        ev_val = float(s["ev_pct"])
        if ev_val >= 0.5:
            ev_phrase = (
                f"{int(round(ev_val))} percent edge"
                if ev_val >= 1.5
                else f"{ev_val:.1f} percent edge"
            )
            beats.append(
                f"{spoken_pick_label(s['pick_label'])}, {s['units']:.2f} units, {win_pct_i} percent win and {ev_phrase}."
            )
        else:
            beats.append(
                f"{spoken_pick_label(s['pick_label'])}, {s['units']:.2f} units, {win_pct_i} percent win on {s['best_book']}."
            )
    while len(beats) < 6:
        beats.append("Live lines scanned across four major US sportsbooks.")

    beats.append(build_primetime_cta_beat(payload))
    return beats


def build_primetime_allowed_numbers(payload: dict) -> set[float]:
    allowed = {
        0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 10.0, 12.0, 15.0,
        40000.0, 100.0,
    }
    if payload.get("week") is not None:
        allowed.add(float(payload["week"]))
    if payload.get("quote_count") is not None:
        allowed.add(float(payload["quote_count"]))
    wx = payload.get("weather", {})
    for k in ("wind_mph", "temp_f"):
        if wx.get(k) is not None:
            allowed.add(abs(float(wx[k])))
            allowed.add(round(abs(float(wx[k])), 1))
    if wx.get("wind_adj_pts") is not None:
        allowed.add(abs(float(wx["wind_adj_pts"])))

    for team_k in ("away_team", "home_team"):
        nick = team_nickname(str(payload.get(team_k, "")))
        for tok in re.findall(r"\d+(?:\.\d+)?", nick):
            allowed.add(float(tok))

    for s in payload.get("singles", []):
        for k in (
            "line", "units", "l5_pct", "l10_pct", "sim_def_pct", "ev_pct",
            "best_ev_pct", "ev_vs_avg", "conviction_score",
            "avg_american_odds", "best_american_odds", "open_american_odds",
        ):
            if s.get(k) is not None:
                val = abs(float(s[k]))
                allowed.add(val)
                allowed.add(round(val, 1))
                allowed.add(round(val, 0))
        for prob_k in ("implied_prob", "model_prob", "open_implied_prob"):
            if s.get(prob_k) is not None:
                pct = abs(float(s[prob_k]) * 100.0)
                allowed.add(round(pct, 1))
                allowed.add(round(pct, 0))
        for tok in re.findall(r"\d+(?:\.\d+)?", str(s.get("context_note", ""))):
            allowed.add(float(tok))

    parlay = payload.get("parlay")
    if parlay:
        for k in ("leg_count", "units", "haircut_pct", "est_book_american_odds", "est_ev_pct", "copula_draws", "copula_df"):
            if parlay.get(k) is not None:
                val = abs(float(parlay[k]))
                allowed.add(val)
                allowed.add(round(val, 1))
                allowed.add(round(val, 0))
        for leg in parlay.get("legs", []):
            if leg.get("book_american_odds") is not None:
                val = abs(float(leg["book_american_odds"]))
                allowed.add(val)
                allowed.add(round(val, 0))
        if parlay.get("copula_model_prob") is not None:
            pct = float(parlay["copula_model_prob"]) * 100.0
            allowed.add(round(pct, 1))
            allowed.add(round(pct, 0))
    return allowed


def verify_primetime_narration_segments(segments: object, payload: dict) -> tuple[bool, str]:
    if not isinstance(segments, list) or len(segments) != 7:
        return False, "segment count != 7"
    if not all(isinstance(s, str) and s.strip() for s in segments):
        return False, "empty or non-string segment"

    ok_hook, hook_reason = verify_zero_preamble_hook(segments[0])
    if not ok_hook:
        return False, hook_reason

    ok_cta, cta_reason = verify_shorts_cta(segments[6])
    if not ok_cta:
        return False, cta_reason

    joined = " ".join(s.strip() for s in segments)
    wc = len(joined.split())
    if wc < 45 or wc > 115:
        return False, f"word count out of range ({wc})"

    beat7_lower = segments[6].lower()
    if "screenshot" not in beat7_lower or "comment" not in beat7_lower:
        return False, "beat 7 missing screenshot/comment hook"

    unwrapped = re.sub(r"(?<=\d),(?=\d{3}\b)", "", joined)
    allowed = build_primetime_allowed_numbers(payload)
    for tok in re.findall(r"\d+(?:\.\d+)?", unwrapped):
        num = float(tok)
        if not any(abs(num - a) <= 1e-6 for a in allowed):
            return False, f"unverified number '{tok}'"

    lower_joined = joined.lower()
    for tk in ("away_team", "home_team"):
        nick = team_nickname(str(payload.get(tk, ""))).lower()
        if nick and nick not in lower_joined:
            return False, f"missing team nickname '{nick}'"

    for idx, s in enumerate(payload.get("singles", [])[:5], start=1):
        ent = str(s.get("entity", "")).strip()
        if s.get("market") in ("spreads", "totals"):
            continue
        last_name = ent.split()[-1].lower() if ent else ""
        if last_name and last_name not in lower_joined:
            return False, f"missing pick #{idx} entity '{ent}'"

    return True, "ok"


def maybe_gemini_primetime_script(payload: dict, fallback_segments: list[str]) -> tuple[list[str], str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or len(payload.get("singles", [])) < 5:
        return fallback_segments, "fallback"

    fact_bundle = {
        "week": payload["week"],
        "matchup_spoken": payload["matchup_spoken"],
        "slot_label": payload.get("slot_label") or spotlight_slot_label(str(payload.get("spotlight_reason", ""))),
        "quote_count": payload.get("quote_count"),
        "spotlight_reason": payload["spotlight_reason"],
        "weather": payload["weather"],
        "out_players_summary": payload.get("out_players_summary", []),
        "singles": [
            {
                "pick_label": s["pick_label"],
                "units": s["units"],
                "avg_american_odds": s["avg_american_odds"],
                "best_book": s["best_book"],
                "best_american_odds": s["best_american_odds"],
                "l5_pct": round(s["l5_pct"], 0),
                "l10_pct": round(s["l10_pct"], 0),
                "sim_def_pct": round(s["sim_def_pct"], 0),
                "model_prob_pct": int(round(float(s["model_prob"]) * 100.0)),
                "ev_pct": s["ev_pct"],
            }
            for s in payload["singles"][:5]
        ],
        "parlay": payload.get("parlay"),
    }
    cta_beat = build_primetime_cta_beat(payload)
    prompt = (
        "You are a sharp NFL quantitative betting analyst writing a fast-paced 7-beat YouTube Short voiceover "
        "(72-105 words total, ~28-36 seconds spoken, 7 natural conversational sentences mapped 1-to-1 to 7 visual cards). "
        'Return strict JSON: {"narration_segments": [b1, b2, b3, b4, b5, b6, b7]}.\n'
        "Rules:\n"
        "- Beat 1 (0.0s-1.5s ZERO-PREAMBLE HOOK): Start IMMEDIATELY on the highest +EV single edge (number in first 5 words; "
        "NEVER start with 'Here are', 'Welcome', or slow intros). When top ev_pct >= 0.5, format like: "
        "\"Books missed a +<ev_pct>% edge on <player> tonight — here's the full quant breakdown.\" "
        "When all ev_pct < 0.5, lead with '<model_prob_pct>% model win rate on <player> tonight — here's the full quant breakdown.'\n"
        "- Beats 2-6 (9-13 words EACH): Single #1 through Single #5 in exact order — use natural spoken stat names "
        "('receiving yards', 'rushing yards', 'passing yards', never 'Alt Rec Yds' or 'E V'), unit stake, and "
        "model_prob_pct win probability plus 'X percent edge' when ev_pct >= 0.5, or 'best line <best_book>' (NEVER speak negative EV) when ev_pct < 0.5.\n"
        f'- Beat 7 MUST be verbatim: "{cta_beat}" (NEVER say link in description or link in comments).\n'
        "- CRITICAL: Use ONLY numbers present in the verified JSON below (plus integers 1-7). Never invent stats.\n"
        f"Verified Facts JSON: {json.dumps(fact_bundle)}"
    )
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.65},
        }
    ).encode("utf-8")

    def _call(model_name: str) -> list[str] | None:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": USER_AGENT}, method="POST")
        with urllib.request.urlopen(req, timeout=25) as resp:
            rj = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(rj["candidates"][0]["content"]["parts"][0]["text"].strip())
        segs = parsed.get("narration_segments")
        ok, reason = verify_primetime_narration_segments(segs, payload)
        if ok:
            return [x.strip() for x in segs]
        print(f"[Warn] {model_name} primetime script rejected ({reason}).")
        return None

    for attempt in range(2):
        try:
            segs = _call("gemini-3.8-flash")
            if segs:
                return segs, "gemini-3.8-flash"
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt == 0:
                time.sleep(3)
                continue
            break
        except Exception:
            break

    try:
        segs = _call("gemini-2.5-flash")
        if segs:
            return segs, "gemini-2.5-flash"
    except Exception:
        pass
    return fallback_segments, "fallback"


# ---------------------------------------------------------------------------
# Snapshot Storage, Immutable Pre-Kickoff Ledger & CLI Orchestrator
# ---------------------------------------------------------------------------

def _demo_quotes_for_game(game: dict) -> list[dict]:
    away = _canonical_abbr(game["away_team"])
    home = _canonical_abbr(game["home_team"])
    return [
        {
            "market": "totals",
            "entity": f"{away}@{home}",
            "side": "Under",
            "line": 39.5,
            "books": {"FanDuel": -108, "DraftKings": -110, "BetMGM": -110, "Caesars": -105},
            "book_count": 4,
            "avg_implied_prob": 0.520,
            "avg_american_odds": -108,
            "best_book": "Caesars",
            "best_american_odds": -105,
        },
        {
            "market": "spreads",
            "entity": away,
            "side": "Away",
            "line": 4.5,
            "books": {"FanDuel": -110, "DraftKings": -108, "BetMGM": -110, "Caesars": -112},
            "book_count": 4,
            "avg_implied_prob": 0.524,
            "avg_american_odds": -110,
            "best_book": "DraftKings",
            "best_american_odds": -108,
        },
    ]


def write_snapshots_index(snaps_dir: Path, stamp_utc: str | None = None) -> dict:
    """Write lightweight data/line_snapshots/index.json manifest for zero-rate-limit discovery."""
    snaps_dir.mkdir(parents=True, exist_ok=True)
    games: list[dict] = []
    for p in sorted(snaps_dir.glob("*.json")):
        if p.name == "index.json":
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        snapshots = doc.get("snapshots") if isinstance(doc.get("snapshots"), list) else []
        latest = snapshots[-1] if snapshots else {}
        reason = str(doc.get("spotlight_reason") or "")
        games.append(
            {
                "game_id": str(doc.get("game_id") or p.stem),
                "file": p.name,
                "season": _safe_int(doc.get("season"), 0) or 0,
                "week": _safe_int(doc.get("week"), 0) or 0,
                "away_team": _canonical_abbr(str(doc.get("away_team") or "")),
                "home_team": _canonical_abbr(str(doc.get("home_team") or "")),
                "kickoff_utc": str(doc.get("kickoff_utc") or ""),
                "spotlight_reason": reason,
                "slot_label": spotlight_slot_label(reason),
                "latest_checkpoint": str(latest.get("checkpoint") or "") if latest else "",
                "latest_captured_at_utc": str(latest.get("captured_at_utc") or "") if latest else "",
                "snapshot_count": len(snapshots),
                "quote_count": int(latest.get("quote_count", len(latest.get("quotes", [])))) if latest else 0,
                "checkpoints": [str(s.get("checkpoint")) for s in snapshots if isinstance(s, dict) and s.get("checkpoint")],
            }
        )
    games.sort(key=lambda item: (item["kickoff_utc"], item["game_id"]))
    manifest = {
        "schema_version": "1.0",
        "generated_at_utc": stamp_utc or datetime.now(timezone.utc).isoformat(),
        "snapshot_count": len(games),
        "games": games,
    }
    (snaps_dir / "index.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def append_immutable_ledger_entry(data_dir: Path, entry: dict) -> bool:
    ledger_path = data_dir / "picks_ledger.json"
    if ledger_path.exists():
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    else:
        ledger = {"schema_version": "1.0", "entries": []}

    existing_ids = {e.get("game_id") for e in ledger.get("entries", [])}
    if entry["game_id"] in existing_ids:
        return False  # Immutable once locked!

    ledger["entries"].append(entry)
    ledger_path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    return True


def run_engine(
    mode: str = "auto",
    game_id_filter: str | None = None,
    offline_demo: bool = False,
    now_utc: datetime | None = None,
    base_dir: Path | None = None,
    custom_games: list[dict] | None = None,
    custom_quotes_by_game: dict[str, list[dict]] | None = None,
    custom_history: dict | None = None,
    custom_weather: dict | None = None,
    custom_injuries: dict | None = None,
) -> int:
    repo_root = base_dir or Path(__file__).resolve().parent.parent
    data_dir = repo_root / "data"
    snaps_dir = data_dir / "line_snapshots"
    reports_dir = repo_root / "reports"
    snaps_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    now = now_utc or datetime.now(timezone.utc)
    calibration = json.loads((data_dir / "live_calibration.json").read_text(encoding="utf-8"))
    weights = calibration["weights"]

    ledger_path = data_dir / "picks_ledger.json"
    locked_ids: set[str] = set()
    if ledger_path.exists():
        try:
            ledger_doc = json.loads(ledger_path.read_text(encoding="utf-8"))
            locked_ids = {str(e.get("game_id")) for e in ledger_doc.get("entries", []) if e.get("game_id")}
        except Exception:
            pass

    all_games = custom_games if custom_games is not None else fetch_games_csv(offline_demo=offline_demo)
    spotlights = detect_spotlight_games(all_games)
    yesterday_utc = (now - timedelta(days=1)).date()

    # Identify active games strictly by kickoff_utc > now (safe across UTC midnight rollover)
    targets: list[tuple[dict, str]] = []
    for g in spotlights:
        gid = g["game_id"]
        if game_id_filter and gid != game_id_filter:
            continue
        kickoff = datetime.fromisoformat(g["kickoff_utc"]).astimezone(timezone.utc)
        if mode == "auto":
            if kickoff <= now or kickoff.date() < yesterday_utc:
                continue
            if gid in locked_ids:
                continue
            ckpt = determine_checkpoint(kickoff, now)
            if not ckpt:
                continue
            if ckpt != "lock":
                snap_file = snaps_dir / f"{gid}.json"
                if snap_file.exists():
                    existing = json.loads(snap_file.read_text(encoding="utf-8"))
                    done_ckpts = {s.get("checkpoint") for s in existing.get("snapshots", [])}
                    if ckpt in done_ckpts:
                        continue
            targets.append((g, ckpt))
        else:
            ckpt = mode.replace("force_", "")
            if gid == game_id_filter or (kickoff >= now - timedelta(hours=3) and kickoff <= now + timedelta(days=5)):
                targets.append((g, ckpt))
                if not game_id_filter:
                    break

    if not targets:
        print("[Info] No Spotlight NFL game currently in an uncaptured open/mid/lock window ($0 Odds API credits spent).")
        payload_path = reports_dir / "primetime_short_payload.json"
        if payload_path.exists():
            # Mark skip_short_upload so scheduled workflow doesn't re-upload an old lock Short
            try:
                old = json.loads(payload_path.read_text(encoding="utf-8"))
                old["skip_short_upload"] = True
                old["skip_reason"] = "No Spotlight game entered lock window in this run."
                payload_path.write_text(json.dumps(old, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass
        return 0

    odds_api_key = os.environ.get("ODDS_API_KEY", "").strip()
    if not odds_api_key and not offline_demo and custom_quotes_by_game is None:
        print("[Warn] ODDS_API_KEY not set; cannot query live sportsbook quotes.")
        return 0

    locked_payload_written = False
    for g, ckpt in targets:
        gid = g["game_id"]
        away = _canonical_abbr(g["away_team"])
        home = _canonical_abbr(g["home_team"])
        season = _safe_int(g.get("season"), 2026) or 2026
        week = _safe_int(g.get("week"), 1) or 1
        kickoff = datetime.fromisoformat(g["kickoff_utc"])

        snap_file = snaps_dir / f"{gid}.json"
        snap_doc = (
            json.loads(snap_file.read_text(encoding="utf-8"))
            if snap_file.exists()
            else {
                "game_id": gid,
                "season": season,
                "week": week,
                "away_team": away,
                "home_team": home,
                "kickoff_utc": g["kickoff_utc"],
                "spotlight_reason": g["spotlight_reason"],
                "snapshots": [],
            }
        )

        budget = load_budget_state(data_dir)
        remaining = int(budget.get("requests_remaining", 500))
        markets = select_markets_for_checkpoint(ckpt, remaining)
        if not markets and not offline_demo and custom_quotes_by_game is None:
            print(f"[Throttle] {gid} ({ckpt}): remaining={remaining} < {MIN_RESERVE_LOCK_ONLY}; reserved for lock.")
            continue

        if custom_quotes_by_game is not None:
            quotes = custom_quotes_by_game.get(gid, [])
            event_id = "custom_event"
        elif offline_demo:
            quotes = _demo_quotes_for_game(g)
            event_id = "demo_event"
        else:
            event_id = snap_doc.get("odds_event_id") or find_odds_event_id(odds_api_key, away, home, kickoff)
            if not event_id:
                print(f"[Warn] {gid}: not found on active Odds API NFL events list yet.")
                continue
            snap_doc["odds_event_id"] = event_id
            raw_odds, new_rem = fetch_event_odds_live(odds_api_key, event_id, markets, data_dir)
            if not raw_odds:
                print(f"[Warn] {gid}: Odds API returned no quotes.")
                continue
            quotes = normalize_odds_quotes(raw_odds, away, home)
            if new_rem is not None:
                print(f"[OddsAPI] {gid} ({ckpt}): {len(quotes)} real quotes | x-requests-remaining={new_rem}")

        quotes = attach_devigged_probs(quotes)
        injuries = custom_injuries if custom_injuries is not None else fetch_injuries_and_news(season, week, away, home, offline_demo=offline_demo)
        weather = custom_weather if custom_weather is not None else fetch_kickoff_weather(home, kickoff, offline_demo=offline_demo)
        history = custom_history if custom_history is not None else load_player_history(season, week, {away, home}, offline_demo=offline_demo)

        qb1_out_teams = {
            tm for tm, qb_norm in history.get("team_qb1", {}).items() if qb_norm in injuries.get("out_players", {})
        }
        tot_lines = [float(q["line"]) for q in quotes if q.get("market") == "totals"]
        game_total_line = tot_lines[0] if tot_lines else (_safe_float(g.get("total_line"), 44.0) or 44.0)

        scored: list[dict] = []
        for q in quotes:
            cand = score_quote_candidate(
                q, g, all_games, history, weather, injuries, snap_doc["snapshots"], weights
            )
            if cand is not None:
                scored.append(cand)

        top_singles = select_top_singles(scored, top_n=5)
        parlay = build_optimal_sgp_parlay(
            top_singles,
            stake_units=calibration["kelly_sizing"]["parlay_units"],
            qb1_out_teams=qb1_out_teams,
            game_total_line=game_total_line,
        )

        snap_record = {
            "checkpoint": ckpt,
            "captured_at_utc": now.isoformat(),
            "markets_queried": markets,
            "quote_count": len(quotes),
            "quotes": quotes,
            "weather": weather,
            "out_players": sorted(v["name"] for v in injuries["out_players"].values()),
            "news_headlines": injuries["news_headlines"],
            "top_candidates": top_singles,
        }
        snap_doc["snapshots"].append(snap_record)
        snap_file.write_text(json.dumps(snap_doc, indent=2) + "\n", encoding="utf-8")
        write_snapshots_index(snaps_dir, stamp_utc=now.isoformat())
        print(f"[OK] Saved {ckpt} snapshot for {gid} ({len(quotes)} quotes, {len(scored)} scored candidates).")

        if ckpt == "lock":
            out_names = [f"{v['name']} ({v['team']} {v['position']})" for v in injuries["out_players"].values()]
            ledger_entry = {
                "game_id": gid,
                "season": season,
                "week": week,
                "away_team": away,
                "home_team": home,
                "matchup": f"{away} @ {home}",
                "matchup_nicknames": f"{team_nickname(away)} @ {team_nickname(home)}",
                "spotlight_reason": g["spotlight_reason"],
                "kickoff_utc": g["kickoff_utc"],
                "locked_at_utc": now.isoformat(),
                "weather": weather,
                "out_players": out_names,
                "singles": top_singles,
                "parlay": parlay,
                "graded": False,
                "graded_at_utc": None,
                "results": None,
            }
            appended = append_immutable_ledger_entry(data_dir, ledger_entry)
            print(f"[Ledger] {gid}: {'appended immutable lock entry' if appended else 'already locked (preserved immutable entry)'}.")

            short_payload = {
                "generated_at": now.strftime("%Y-%m-%d %H:%M UTC"),
                "game_id": gid,
                "season": season,
                "week": week,
                "away_team": away,
                "home_team": home,
                "matchup": f"{away} @ {home}",
                "matchup_nicknames": f"{team_nickname(away)} @ {team_nickname(home)}",
                "matchup_spoken": f"{team_nickname(away)} at {team_nickname(home)}",
                "spotlight_reason": g["spotlight_reason"],
                "slot_label": spotlight_slot_label(g["spotlight_reason"]),
                "quote_count": len(quotes),
                "skip_short_upload": False if len(top_singles) >= 5 else True,
                "skip_reason": "" if len(top_singles) >= 5 else f"Only {len(top_singles)} qualified single legs at lock.",
                "weather": weather,
                "out_players_summary": out_names[:4],
                "news_headlines": injuries["news_headlines"][:2],
                "singles": top_singles,
                "parlay": parlay,
                "cta_url": "apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator",
            }
            fallback_segs = build_primetime_fallback_segments(short_payload)
            segs, script_src = maybe_gemini_primetime_script(short_payload, fallback_segs)
            short_payload["script_source"] = script_src
            short_payload["narration_segments"] = segs
            short_payload["narration"] = " ".join(segs)
            (reports_dir / "primetime_short_payload.json").write_text(
                json.dumps(short_payload, indent=2) + "\n", encoding="utf-8"
            )
            locked_payload_written = True
            print(f"[OK] Wrote reports/primetime_short_payload.json (script_source={script_src}).")

    if not locked_payload_written:
        payload_path = reports_dir / "primetime_short_payload.json"
        if payload_path.exists():
            try:
                old = json.loads(payload_path.read_text(encoding="utf-8"))
                old["skip_short_upload"] = True
                old["skip_reason"] = "Non-lock checkpoint capture; Short renders only at lock."
                payload_path.write_text(json.dumps(old, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["auto", "force_open", "force_mid", "force_lock"], default="auto")
    parser.add_argument("--game-id", default="", help="Optional specific nflverse game_id to target")
    parser.add_argument("--offline-demo", action="store_true")
    args = parser.parse_args()
    return run_engine(mode=args.mode, game_id_filter=args.game_id.strip() or None, offline_demo=args.offline_demo)


if __name__ == "__main__":
    raise SystemExit(main())
