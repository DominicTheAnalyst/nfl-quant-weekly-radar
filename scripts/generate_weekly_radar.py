#!/usr/bin/env python3
"""
Automated $0.00 Weekly NFL Stadium Weather & Model Radar Generator.
Runs on public GitHub Actions (DominicTheAnalyst/nfl-quant-weekly-radar):
1. Pulls open-source nflverse NFL schedule & game metadata (CC-BY 4.0)
2. Queries keyless US National Weather Service (api.weather.gov) stadium forecasts
3. Applies v2.1 calibrated outdoor wind slope (-0.3197 pts per mph > 12 mph;
   62.65% historical outdoor wind >=15 mph Under hit rate, 2021-2025)
4. Generates fact-locked, zero-hallucination 4-beat Short narration via free-tier
   Google AI Studio (GEMINI_API_KEY; deterministic fallback if unset or audited out)
5. Writes SEO-indexed README.md, reports/latest_nfl_weather_ev_radar.md,
   reports/social_digest.md, and reports/short_payload.json (for YouTube Shorts).
"""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

ACTOR_URL = (
    "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator"
    "?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant"
)
ACTOR2_URL = (
    "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks"
    "?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant"
)
TASK_BASE = "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples"
ACTOR2_TASK_BASE = "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples"
USER_AGENT = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)
NWS_USER_AGENT = "DominicTheAnalyst-NFLWeatherRadar/2.1 (dominictheanalyst@gmail.com)"

NFL_TEAM_NAMES = {
    "ARI": "Cardinals",
    "ATL": "Falcons",
    "BAL": "Ravens",
    "BUF": "Bills",
    "CAR": "Panthers",
    "CHI": "Bears",
    "CIN": "Bengals",
    "CLE": "Browns",
    "DAL": "Cowboys",
    "DEN": "Broncos",
    "DET": "Lions",
    "GB": "Packers",
    "HOU": "Texans",
    "IND": "Colts",
    "JAX": "Jaguars",
    "KC": "Chiefs",
    "LA": "Rams",
    "LAR": "Rams",
    "LAC": "Chargers",
    "LV": "Raiders",
    "MIA": "Dolphins",
    "MIN": "Vikings",
    "NE": "Patriots",
    "NO": "Saints",
    "NYG": "Giants",
    "NYJ": "Jets",
    "PHI": "Eagles",
    "PIT": "Steelers",
    "SEA": "Seahawks",
    "SF": "49ers",
    "TB": "Buccaneers",
    "TEN": "Titans",
    "WAS": "Commanders",
    "WSH": "Commanders",
}

# Outdoor NFL Stadium coordinates (domes/closed roofs omitted from wind total penalty)
OUTDOOR_STADIUMS = {
    "BUF": ("Highmark Stadium", 42.7738, -78.7870),
    "CHI": ("Soldier Field", 41.8623, -87.6167),
    "CLE": ("Huntington Bank Field", 41.5061, -81.6995),
    "GB": ("Lambeau Field", 44.5013, -88.0622),
    "KC": ("GEHA Field at Arrowhead", 39.0489, -94.4839),
    "NE": ("Gillette Stadium", 42.0909, -71.2643),
    "NYG": ("MetLife Stadium", 40.8128, -74.0742),
    "NYJ": ("MetLife Stadium", 40.8128, -74.0742),
    "PHI": ("Lincoln Financial Field", 39.9008, -75.1675),
    "PIT": ("Acrisure Stadium", 40.4468, -80.0158),
    "BAL": ("M&T Bank Stadium", 39.2780, -76.6227),
    "CIN": ("Paycor Stadium", 39.0955, -84.5161),
    "DEN": ("Empower Field at Mile High", 39.7439, -105.0201),
    "SEA": ("Lumen Field", 47.5952, -122.3316),
    "SF": ("Levi's Stadium", 37.4033, -121.9694),
    "TB": ("Raymond James Stadium", 27.9759, -82.5033),
    "MIA": ("Hard Rock Stadium", 25.9580, -80.2389),
    "JAX": ("EverBank Stadium", 30.3239, -81.6373),
    "CAR": ("Bank of America Stadium", 35.2258, -80.8528),
    "TEN": ("Nissan Stadium", 36.1665, -86.7713),
    "WAS": ("Northwest Stadium", 38.9076, -76.8645),
}

NFL_TEAM_CITIES = {
    "ARI": "Arizona",
    "ATL": "Atlanta",
    "BAL": "Baltimore",
    "BUF": "Buffalo",
    "CAR": "Charlotte",
    "CHI": "Chicago",
    "CIN": "Cincinnati",
    "CLE": "Cleveland",
    "DAL": "Dallas",
    "DEN": "Denver",
    "DET": "Detroit",
    "GB": "Green Bay",
    "HOU": "Houston",
    "IND": "Indianapolis",
    "JAX": "Jacksonville",
    "KC": "Kansas City",
    "LA": "Los Angeles",
    "LAR": "Los Angeles",
    "LAC": "Los Angeles",
    "LV": "Las Vegas",
    "MIA": "Miami",
    "MIN": "Minneapolis",
    "NE": "Foxborough",
    "NO": "New Orleans",
    "NYG": "New York",
    "NYJ": "New York",
    "PHI": "Philadelphia",
    "PIT": "Pittsburgh",
    "SEA": "Seattle",
    "SF": "San Francisco",
    "TB": "Tampa",
    "TEN": "Nashville",
    "WAS": "Washington",
    "WSH": "Washington",
}

VERIFIED_BASE_NUMBERS = {0.0, 6.0, 12.0, 15.0, 62.65, 62.7, 63.0, 1184.0}
CHANNEL_CTA_BEAT = (
    "Run the free six-tab Excel and prop models yourself—"
    "tap the Related Video below or my Dominic The Analyst channel profile link."
)
BANNED_HOOK_PREAMBLES = (
    "here are",
    "here is",
    "welcome",
    "today we",
    "in this video",
    "let's look",
    "let's check",
    "check out",
    "hey guys",
    "what's up",
    "this week's",
    "tuesday model",
    "wind kills",
    "cold weather alone",
    "clean weather across",
    "good morning",
    "breaking down",
)
BANNED_CTA_PHRASES = (
    "link in description",
    "link in the description",
    "link in comments",
    "link in the comments",
    "links in description",
    "links in the description",
    "links in comments",
    "links in the comments",
)


def team_nickname(abbr: str) -> str:
    return NFL_TEAM_NAMES.get(abbr.strip().upper(), abbr.strip().upper())


def team_city(abbr: str) -> str:
    return NFL_TEAM_CITIES.get(abbr.strip().upper(), abbr.strip().upper())


def verify_zero_preamble_hook(beat1: str) -> tuple[bool, str]:
    """Enforce zero slow preamble and a verified numeric anomaly within the first 6 words (0.0s-1.5s)."""
    text = str(beat1 or "").strip()
    if not text:
        return False, "empty beat 1 hook"
    lower = text.lower()
    for prefix in BANNED_HOOK_PREAMBLES:
        if lower.startswith(prefix):
            return False, f"banned slow preamble '{prefix}'"
    first_six = " ".join(text.split()[:6])
    if not re.search(r"\d", first_six):
        return False, "beat 1 missing numeric anomaly in first 6 words"
    return True, "ok"


def verify_shorts_cta(beat_last: str) -> tuple[bool, str]:
    """Ensure Shorts closing CTA directs viewers to Related Video / Channel Profile (never unclickable description/comment links)."""
    lower = str(beat_last or "").strip().lower()
    if not lower:
        return False, "empty closing CTA"
    for bad in BANNED_CTA_PHRASES:
        if bad in lower:
            return False, f"unclickable Shorts CTA phrase '{bad}'"
    if "related video" not in lower and "channel profile" not in lower:
        return False, "closing CTA missing Related Video / channel profile reference"
    return True, "ok"


def _safe_int(val: object) -> int | None:
    s = str(val or "").strip()
    if not s or s.upper() == "NA":
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _safe_float(val: object) -> float | None:
    s = str(val or "").strip()
    if not s or s.upper() == "NA":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def http_get_text(url: str, ua: str = USER_AGENT, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_nws_wind(lat: float, lon: float) -> tuple[float, int, str] | None:
    for attempt in range(2):
        try:
            pts = json.loads(
                http_get_text(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", ua=NWS_USER_AGENT)
            )
            hourly_url = pts["properties"]["forecastHourly"]
            fc = json.loads(http_get_text(hourly_url, ua=NWS_USER_AGENT))
            p0 = fc["properties"]["periods"][0]
            raw_wind = str(p0.get("windSpeed", "8 mph"))
            nums = [float(tok) for tok in raw_wind.replace("to", " ").split() if tok.isdigit()]
            wind_mph = max(nums) if nums else 8.0
            temp_f = int(p0.get("temperature", 45))
            short_fc = str(p0.get("shortForecast", "Clear"))[:28]
            return wind_mph, temp_f, short_fc
        except Exception:
            if attempt == 0:
                time.sleep(1.5)
    return None


def fetch_upcoming_games(offline_demo: bool = False) -> list[dict]:
    if offline_demo:
        return [
            {
                "away_team": "NYG",
                "home_team": "SEA",
                "week": "15",
                "gameday": "Upcoming Slate",
                "total_line": "43.5",
                "spread_line": "-6.5",
                "away_rest": "7",
                "home_rest": "7",
                "div_game": "0",
                "surface": "fieldturf",
            },
            {
                "away_team": "BUF",
                "home_team": "GB",
                "week": "15",
                "gameday": "Upcoming Slate",
                "total_line": "48.5",
                "spread_line": "2.5",
                "away_rest": "7",
                "home_rest": "10",
                "div_game": "0",
                "surface": "grass",
            },
            {
                "away_team": "MIN",
                "home_team": "NE",
                "week": "15",
                "gameday": "Upcoming Slate",
                "total_line": "41.5",
                "spread_line": "3.0",
                "away_rest": "7",
                "home_rest": "7",
                "div_game": "0",
                "surface": "fieldturf",
            },
            {
                "away_team": "DET",
                "home_team": "CHI",
                "week": "15",
                "gameday": "Upcoming Slate",
                "total_line": "46.5",
                "spread_line": "4.5",
                "away_rest": "7",
                "home_rest": "7",
                "div_game": "1",
                "surface": "grass",
            },
        ]

    for attempt in range(2):
        try:
            csv_text = http_get_text(
                "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
            )
            reader = csv.DictReader(io.StringIO(csv_text))
            today = datetime.now(timezone.utc).date()
            horizon = today + timedelta(days=9)
            upcoming = []
            for row in reader:
                gdate_str = (row.get("gameday") or "").strip()
                if not gdate_str:
                    continue
                try:
                    gdate = datetime.strptime(gdate_str, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if today <= gdate <= horizon:
                    upcoming.append(row)
            return upcoming[:16]
        except Exception:
            if attempt == 0:
                time.sleep(1.5)
    return []


def format_spoken_points(abs_pts: float) -> str:
    rounded = round(abs_pts, 1)
    if abs(rounded - 1.0) < 1e-9:
        return "one full point"
    return f"{rounded:.1f} points"


def _describe_beat_game(idx: int, g: dict) -> str:
    matchup = g["matchup_spoken"]
    venue = g["venue"]
    wind_mph = float(g["wind_mph"])
    temp_f = int(g["temp_f"])
    adj = float(g["wind_adj_pts"])
    total_line = g.get("total_line")
    rest_diff = g.get("rest_diff", 0)
    city = str(g.get("city") or team_city(str(g.get("home_team", ""))))

    total_phrase = f" on a {total_line:.1f} Vegas total" if total_line is not None else ""
    if idx == 0:
        if wind_mph >= 15.0:
            return (
                f"{wind_mph:.0f} mph wind in {city} just triggered our 62.7% Under signal "
                f"({adj:+.2f} pts) for {matchup}."
            )
        if adj < 0:
            return (
                f"{wind_mph:.0f} mph wind in {city} just cut {adj:+.2f} pts off {matchup} "
                "above our 12 mph threshold."
            )
        if not g.get("is_indoor") and temp_f <= 38:
            return (
                f"{temp_f}°F in {city} with just {wind_mph:.0f} mph wind means 0.0 pts "
                f"of weather drag on {matchup}."
            )
        return (
            f"{wind_mph:.0f} mph wind in {city} leaves 0.0 pts of weather drag "
            f"on {matchup} at {venue}."
        )

    if adj < 0:
        return (
            f"Next, {matchup} at {venue} hits {wind_mph:.0f} mile-per-hour wind at {temp_f} degrees, "
            f"trimming {format_spoken_points(abs(adj))} from the projected total."
        )
    if not g.get("is_indoor") and temp_f <= 38:
        rest_note = f" with a {abs(rest_diff)}-day rest gap" if abs(rest_diff) >= 2 else ""
        if idx == 1:
            return (
                f"Meanwhile, {matchup} at {venue} is a classic cold myth at "
                f"{temp_f} degrees with {wind_mph:.0f} mile-per-hour wind{rest_note}, zero weather penalty."
            )
        return (
            f"And don't let the {temp_f}-degree forecast fool you on {matchup} at {venue}: "
            f"calm {wind_mph:.0f} mile-per-hour air{rest_note} means no weather discount."
        )
    if g.get("is_indoor"):
        return (
            f"{'Meanwhile, ' if idx == 1 else 'And '}{matchup} plays indoors at {venue}{total_phrase} "
            "with zero weather drag."
        )
    return (
        f"{'Meanwhile, ' if idx == 1 else 'And '}{matchup} at {venue} has clean {temp_f}-degree air "
        f"and {wind_mph:.0f} mile-per-hour wind{total_phrase}."
    )


def build_fallback_segments(top_games: list[dict]) -> list[str]:
    beats = [_describe_beat_game(i, top_games[i]) for i in range(min(3, len(top_games)))]
    while len(beats) < 3:
        beats.append("Check all sixteen matchups inside this week's weather model.")
    beats.append(CHANNEL_CTA_BEAT)
    return beats


def build_allowed_numbers(top_games: list[dict]) -> set[float]:
    allowed = set(VERIFIED_BASE_NUMBERS)
    for g in top_games[:3]:
        for key in ("week", "wind_mph", "temp_f", "total_line", "away_rest", "home_rest"):
            val = g.get(key)
            if val is not None:
                allowed.add(float(val))
        if g.get("spread_line") is not None:
            allowed.add(abs(float(g["spread_line"])))
        if g.get("rest_diff") is not None:
            allowed.add(float(abs(int(g["rest_diff"]))))
        abs_pts = abs(float(g.get("wind_adj_pts", 0.0)))
        allowed.add(abs_pts)
        allowed.add(round(abs_pts, 1))
        allowed.add(round(abs_pts, 2))
        for team_key in ("away_team", "home_team"):
            nick = team_nickname(str(g.get(team_key, "")))
            for tok in re.findall(r"\d+(?:\.\d+)?", nick):
                allowed.add(float(tok))
    return allowed


def _number_in_whitelist(val: float, allowed: set[float]) -> bool:
    return any(abs(val - a) <= 1e-9 for a in allowed)


def verify_narration_segments(segments: object, top_games: list[dict]) -> tuple[bool, str]:
    if not isinstance(segments, list) or len(segments) != 4:
        return False, "segment count != 4"
    if not all(isinstance(s, str) and s.strip() for s in segments):
        return False, "empty or non-string segment"

    ok_hook, hook_reason = verify_zero_preamble_hook(segments[0])
    if not ok_hook:
        return False, hook_reason

    ok_cta, cta_reason = verify_shorts_cta(segments[3])
    if not ok_cta:
        return False, cta_reason

    joined = " ".join(s.strip() for s in segments)
    word_count = len(joined.split())
    if word_count < 25 or word_count > 125:
        return False, f"word count out of range ({word_count})"

    unwrapped = re.sub(r"(?<=\d),(?=\d{3}\b)", "", joined)
    allowed = build_allowed_numbers(top_games)
    for tok in re.findall(r"\d+(?:\.\d+)?", unwrapped):
        num = float(tok)
        if not _number_in_whitelist(num, allowed):
            return False, f"unverified number '{tok}'"

    lower_joined = joined.lower()
    for g in top_games[:3]:
        away_nick = team_nickname(str(g.get("away_team", ""))).lower()
        home_nick = team_nickname(str(g.get("home_team", ""))).lower()
        if away_nick and away_nick not in lower_joined:
            return False, f"missing nickname '{away_nick}'"
        if home_nick and home_nick not in lower_joined:
            return False, f"missing nickname '{home_nick}'"

    return True, "ok"


def maybe_gemini_script(top_games: list[dict], fallback_segments: list[str]) -> tuple[list[str], str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or len(top_games) < 3:
        return fallback_segments, "fallback"

    fact_games = [
        {
            "matchup_nicknames": g["matchup_spoken"],
            "city": g.get("city") or team_city(str(g.get("home_team", ""))),
            "venue": g["venue"],
            "week": g["week"],
            "wind_mph": g["wind_mph"],
            "temp_f": g["temp_f"],
            "forecast": g["forecast"],
            "wind_adj_pts": g["wind_adj_pts"],
            "total_line": g["total_line"],
            "rest_diff": g["rest_diff"],
            "div_game": g["div_game"],
        }
        for g in top_games[:3]
    ]
    prompt = (
        "You are a sharp NFL quantitative betting analyst writing a 4-beat YouTube Short voiceover "
        "(55-75 words total, 4 crisp spoken sentences). Return strict JSON: "
        '{"narration_segments": [seg1, seg2, seg3, seg4]}.\n'
        "Rules:\n"
        "- Beat 1 (0.0s-1.5s ZERO-PREAMBLE HOOK): Start IMMEDIATELY on the highest-contrast verified number for Game 1 "
        "(number MUST appear in the first 5 words; NEVER start with 'Here are', 'Welcome', 'Wind kills', or slow intros). "
        "When Game 1 wind_mph >= 15, open like: '<wind_mph> mph wind in <city> just triggered our 62.7% Under signal (<wind_adj_pts> pts) for <matchup_nicknames>.'\n"
        "- Beat 2: Game 2 (contrast high wind vs. cold-myth trap or Vegas total).\n"
        "- Beat 3: Game 3 (highlight wind, cold myth, divisional matchup, or rest-day mismatch if notable).\n"
        f'- Beat 4 MUST be verbatim: "{CHANNEL_CTA_BEAT}" (NEVER say link in description or link in comments).\n'
        "- NEVER use raw 2-3 letter tickers (always use full team nicknames from matchup_nicknames).\n"
        "- CRITICAL: Use ONLY numbers present in the verified JSON facts below or these verified backtest "
        "constants: 1184 games, 62.7% (or 63%) Under rate at 15+ mph wind, 12 mph wind threshold, 6-tab Excel.\n"
        f"Verified top 3 games JSON: {json.dumps(fact_games)}"
    )
    payload_bytes = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
        }
    ).encode("utf-8")

    def _call_model(model_name: str) -> list[str] | None:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url,
            data=payload_bytes,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            resp_json = json.loads(resp.read().decode("utf-8"))
        raw_text = resp_json["candidates"][0]["content"]["parts"][0]["text"].strip()
        parsed = json.loads(raw_text)
        segments = parsed.get("narration_segments")
        ok, reason = verify_narration_segments(segments, top_games)
        if ok:
            return [s.strip() for s in segments]
        print(f"[Warn] {model_name} script rejected ({reason}).")
        return None

    # Primary: gemini-3.8-flash (retry once after 3s on HTTP 429/503)
    for attempt in range(2):
        try:
            segs = _call_model("gemini-3.8-flash")
            if segs:
                return segs, "gemini-3.8-flash"
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt == 0:
                print(f"[Warn] gemini-3.8-flash HTTP {exc.code}; retrying once in 3s...")
                time.sleep(3)
                continue
            print(f"[Warn] gemini-3.8-flash failed (HTTP Error {exc.code}: {exc.reason}).")
            break
        except Exception as exc:
            print(f"[Warn] gemini-3.8-flash failed ({exc}).")
            break

    # Secondary: gemini-2.5-flash (same zero-hallucination verification gate)
    try:
        segs = _call_model("gemini-2.5-flash")
        if segs:
            return segs, "gemini-2.5-flash"
    except Exception as exc:
        print(f"[Warn] gemini-2.5-flash failed ({exc}); using deterministic fallback.")

    return fallback_segments, "fallback"


def maybe_gemini_summary(rows: list[dict]) -> str:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    top = rows[:3]
    fallback = (
        f"Top outdoor weather signal: **{top[0]['matchup']}** at {top[0]['venue']} "
        f"({top[0]['wind_mph']:.0f} mph wind, {top[0]['temp_f']}F, {top[0]['wind_adj_pts']:+.2f} pt "
        f"calibrated v2.1 total adjustment). Run the full 6-tab Excel SGP & 3-book line shopper on Apify Store."
    )
    if not api_key:
        return fallback
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.8-flash:generateContent?key={api_key}"
    )
    prompt = (
        "Write a crisp 2-sentence quantitative NFL betting weather briefing summarizing these "
        f"top 3 stadium wind adjustments (no hype, cite exact mph and point deltas): {json.dumps(top)}"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            return text or fallback
    except Exception:
        return fallback


def _verdict_pill(is_indoor: bool, wind_mph: float, temp_f: int, total_line: float | None) -> str:
    if wind_mph >= 15.0:
        return "UNDER LEAN • 62.7% Hist. Under (15+ mph)"
    if wind_mph > 12.0:
        return "SLIGHT UNDER DRAG • -0.32 pts/mph > 12"
    if not is_indoor and temp_f <= 38:
        return "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty"
    if is_indoor:
        if total_line is not None and total_line >= 47.0:
            return "DOME TRACK • Clean Passing Environment"
        return "INDOOR DOME • Zero Weather Drag (0.0 pt)"
    return "CLEAN AIR • No Weather Penalty (0.0 pt)"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline-demo", action="store_true")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    reports_dir = repo_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    actor1_task_links_md = "\n".join(
        [
            f"- [NFL Stadium Weather & Wind Totals Excel Model]({TASK_BASE}/nfl-stadium-weather-wind-totals-excel)",
            f"- [Compare FanDuel & DraftKings NFL Odds vs Sharp Pinnacle]({TASK_BASE}/compare-fanduel-draftkings-pinnacle-nfl-odds)",
            f"- [NFL Same Game Parlay (SGP) Student-t Copula Auditor]({TASK_BASE}/nfl-same-game-parlay-sgp-correlation-auditor)",
            f"- [Illinois $0.50 Sportsbook Wager Fee Bet-Sizing Calculator]({TASK_BASE}/illinois-nfl-50-cent-wager-fee-stake-optimizer)",
            f"- [Automated Discord NFL +EV Props & Excel Alert Bot]({TASK_BASE}/automated-discord-nfl-ev-props-alert-bot)",
            f"- [NFL Player Prop Target-Share & Bayesian Shrinkage Sheet]({TASK_BASE}/nfl-injury-target-share-prop-calculator)",
            f"- [NFL Kelly Criterion & Mean-CVaR Bankroll Excel Sheet]({TASK_BASE}/nfl-kelly-cvar-bankroll-bet-sizing-sheet)",
            f"- [MCP AI Agent NFL Odds, Weather & Prop EV Tool]({TASK_BASE}/mcp-ai-agent-nfl-betting-odds-tool)",
        ]
    )
    actor2_task_links_md = "\n".join(
        [
            f"- [Thursday Night Football (TNF) Top 5 Props & SGP]({ACTOR2_TASK_BASE}/thursday-night-football-tnf-player-props-sgp)",
            f"- [Sunday Night Football (SNF) Hit Rate Props & SGP]({ACTOR2_TASK_BASE}/sunday-night-football-snf-player-props-picks)",
            f"- [Monday Night Football (MNF) Top 5 Props & Bet Card]({ACTOR2_TASK_BASE}/monday-night-football-mnf-props-bet-card)",
            f"- [NFL WR/TE Receiving Props & FTN 1st-Read Usage API]({ACTOR2_TASK_BASE}/nfl-wr-te-receiving-yards-ftn-first-read-props)",
            f"- [NFL RB Rushing Yards & Stacked Box Hit-Rate Finder]({ACTOR2_TASK_BASE}/nfl-rb-rushing-yards-stacked-box-props-finder)",
            f"- [FanDuel & DraftKings Same-Book Copula SGP Builder]({ACTOR2_TASK_BASE}/fanduel-draftkings-same-book-copula-sgp-builder)",
            f"- [NFL Verified Season Unit Track Record & Brier Audit]({ACTOR2_TASK_BASE}/nfl-verified-season-unit-ledger-brier-audit)",
            f"- [Query NFL Player Props & FTN Usage via MCP Agent]({ACTOR2_TASK_BASE}/mcp-ai-agent-nfl-player-props-hit-rate-api)",
        ]
    )
    previews_md = (
        "## Live Apify Actor Previews\n\n"
        "### Actor #1 — 6-Tab Excel Engine (`Executive_Summary` & `3Book_Validation_Board`)\n\n"
        "![Actor #1 Executive Summary and 3-Book Validation Board Preview](assets/actor1_excel_preview.png)\n\n"
        "### Actor #2 — Dark-Mode Primetime Bet Card & Same-Book Copula SGP (`NFL_Primetime_Bet_Card.html`)\n\n"
        "![Actor #2 Dark-Mode Primetime Bet Card Preview](assets/actor2_bet_card_preview.png)"
    )

    games = fetch_upcoming_games(offline_demo=args.offline_demo)
    if not games:
        offseason_md = (
            "# NFL Weekly Stadium Weather, 3-Book EV & SGP Copula Radar\n\n"
            f"*Last checked via GitHub Actions (`{stamp}`): no upcoming NFL slate within 9 days.*\n\n"
            "**Run Both Production NFL Quant & MCP Actors on Apify Store:**\n"
            f"- **Actor #1 (6-Tab Excel & Full-Slate Weather Engine):** [NFL Prop EV, 3-Book Odds & SGP Calculator Excel]({ACTOR_URL})\n"
            f"- **Actor #2 (Zero-Key Primetime Props, FTN Usage & MCP API):** [NFL Player Props Hit Rate, FTN Usage & SGP Picks API]({ACTOR2_URL})\n\n"
            f"{previews_md}\n\n"
            "## Direct Use-Case Presets (16 Live Apify & MCP Tasks)\n\n"
            "### Actor #1: Full-Slate Weather, 3-Book EV & 6-Tab Excel (8 Tasks)\n\n"
            f"{actor1_task_links_md}\n\n"
            "### Actor #2: Zero-Key Primetime Props, FTN Usage & Same-Book SGP (8 Tasks)\n\n"
            f"{actor2_task_links_md}\n"
        )
        (repo_root / "README.md").write_text(offseason_md, encoding="utf-8")
        (reports_dir / "latest_nfl_weather_ev_radar.md").write_text(offseason_md, encoding="utf-8")
        ledger_path = repo_root / "data" / "picks_ledger.json"
        if ledger_path.exists():
            try:
                from tuesday_audit_and_calibrate import embed_ledger_in_readme, summarize_ledger

                ledger_data = json.loads(ledger_path.read_text(encoding="utf-8"))
                embed_ledger_in_readme(repo_root / "README.md", summarize_ledger(ledger_data))
            except Exception:
                pass
        (reports_dir / "social_digest.md").write_text(
            f"# Ready-to-Share Quant Digest ({stamp})\n\nNo upcoming NFL games scheduled in the next 9 days.\n\n{ACTOR_URL}\n",
            encoding="utf-8",
        )
        (reports_dir / "short_payload.json").write_text(
            json.dumps(
                {
                    "generated_at": stamp,
                    "skip_short_upload": True,
                    "skip_reason": "No real NFL games scheduled in the next 9 days.",
                    "top_games": [],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print("[OK] No real NFL games in next 9 days; wrote skip_short_upload=true.")
        return 0

    evaluated = []
    nws_missing = False
    for idx, g in enumerate(games):
        home = (g.get("home_team") or "CHI").strip()
        away = (g.get("away_team") or "DET").strip()
        matchup = f"{away} @ {home}"
        matchup_nicknames = f"{team_nickname(away)} @ {team_nickname(home)}"
        matchup_spoken = f"{team_nickname(away)} at {team_nickname(home)}"

        week = _safe_int(g.get("week"))
        total_line = _safe_float(g.get("total_line"))
        spread_line = _safe_float(g.get("spread_line"))
        away_rest = _safe_int(g.get("away_rest"))
        home_rest = _safe_int(g.get("home_rest"))
        rest_diff = (home_rest - away_rest) if (home_rest is not None and away_rest is not None) else 0
        div_game = _safe_int(g.get("div_game")) == 1
        surface = (g.get("surface") or "").strip()

        if home in OUTDOOR_STADIUMS:
            venue, lat, lon = OUTDOOR_STADIUMS[home]
            is_indoor = False
            if args.offline_demo:
                demo_winds = [16.0, 5.0, 2.0, 6.0]
                demo_temps = [55, 35, 35, 42]
                wind_mph = demo_winds[idx % len(demo_winds)]
                temp_f = demo_temps[idx % len(demo_temps)]
                cond = "Chance Light Rain" if wind_mph >= 15 else "Partly Cloudy"
            else:
                nws = fetch_nws_wind(lat, lon)
                if nws is None:
                    nws_missing = True
                    wind_mph, temp_f, cond = 0.0, 50, "NWS Unavailable"
                else:
                    wind_mph, temp_f, cond = nws
            excess_wind = max(0.0, wind_mph - 12.0)
            wind_adj_pts = round(-0.3197 * excess_wind, 2)
            wind_adj_pts = 0.0 if abs(wind_adj_pts) < 0.005 else wind_adj_pts
            signal = (
                "NWS Forecast Unavailable"
                if cond == "NWS Unavailable"
                else _verdict_pill(is_indoor, wind_mph, temp_f, total_line)
            )
        else:
            venue = f"{home} Dome / Controlled Roof"
            is_indoor = True
            wind_mph, temp_f, cond = 0.0, 70, "Indoor / Dome"
            wind_adj_pts = 0.0
            signal = _verdict_pill(is_indoor, wind_mph, temp_f, total_line)

        evaluated.append(
            {
                "away_team": away,
                "home_team": home,
                "matchup": matchup,
                "matchup_nicknames": matchup_nicknames,
                "matchup_spoken": matchup_spoken,
                "week": week,
                "gameday": (g.get("gameday") or "Upcoming").strip(),
                "city": team_city(home),
                "venue": venue,
                "is_indoor": is_indoor,
                "wind_mph": wind_mph,
                "temp_f": temp_f,
                "forecast": cond,
                "wind_adj_pts": wind_adj_pts,
                "total_line": total_line,
                "spread_line": spread_line,
                "away_rest": away_rest,
                "home_rest": home_rest,
                "rest_diff": rest_diff,
                "div_game": div_game,
                "surface": surface,
                "signal": signal,
            }
        )

    evaluated.sort(
        key=lambda r: (
            r["wind_adj_pts"],
            -int(r["wind_mph"] >= 12),
            r["temp_f"],
            -r["wind_mph"],
        )
    )
    brief = maybe_gemini_summary(evaluated)

    table_lines = [
        "| Matchup | Venue | NOAA Wind & Temp | v2.1 Total Delta | Quantitative Signal |",
        "| :--- | :--- | :--- | ---: | :--- |",
    ]
    for r in evaluated:
        if r["is_indoor"]:
            wx = "Dome (70F)"
        elif r["forecast"] == "NWS Unavailable":
            wx = "NWS Unavailable"
        else:
            wx = f"{r['wind_mph']:.0f} mph, {r['temp_f']}F ({r['forecast']})"
        table_lines.append(
            f"| **{r['matchup']}** | {r['venue']} | {wx} | `{r['wind_adj_pts']:+.2f} pts` | {r['signal']} |"
        )
    table_md = "\n".join(table_lines)

    report_md = f"""# NFL Weekly Stadium Weather, 3-Book EV & SGP Copula Radar

*Auto-updated via GitHub Actions (`{stamp}`) using open-source `nflverse` data and live keyless NOAA `api.weather.gov` stadium forecasts.*

**Run Both Production NFL Quant & MCP Actors on Apify Store:**
- **Actor #1 (6-Tab Excel & Full-Slate Weather Engine):** [NFL Prop EV, 3-Book Odds & SGP Calculator Excel]({ACTOR_URL})
- **Actor #2 (Zero-Key Primetime Props, FTN Usage & MCP API):** [NFL Player Props Hit Rate, FTN Usage & SGP Picks API]({ACTOR2_URL})

{previews_md}

## Executive Weather & Calibration Briefing

{brief}

## Live NFL Stadium Wind & v2.1 Total Adjustments

Fitted out-of-sample across 1,184 historical `nflverse` games (2021-2025 Weeks 4+): every 1 mph of outdoor wind above `12 mph` compresses scoring by **`-0.32 pts`**, and outdoor games with **`>=15 mph`** kickoff wind hit the **Under at `62.65%` (`52-31`)**.

{table_md}

## Direct Use-Case Presets (16 Live Apify & MCP Tasks)

### Actor #1: Full-Slate Weather, 3-Book EV & 6-Tab Excel (8 Tasks)

{actor1_task_links_md}

### Actor #2: Zero-Key Primetime Props, FTN Usage & Same-Book SGP (8 Tasks)

{actor2_task_links_md}
"""

    (repo_root / "README.md").write_text(report_md, encoding="utf-8")
    (reports_dir / "latest_nfl_weather_ev_radar.md").write_text(report_md, encoding="utf-8")

    ledger_path = repo_root / "data" / "picks_ledger.json"
    if ledger_path.exists():
        try:
            from tuesday_audit_and_calibrate import embed_ledger_in_readme, summarize_ledger

            ledger_data = json.loads(ledger_path.read_text(encoding="utf-8"))
            embed_ledger_in_readme(repo_root / "README.md", summarize_ledger(ledger_data))
        except Exception:
            pass

    social_md = f"""# Ready-to-Share Quant Digest ({stamp})

{brief}

Top 3 stadium weather checks right now:
1. {evaluated[0]['matchup']} ({evaluated[0]['venue']}): {evaluated[0]['wind_mph']:.0f} mph -> {evaluated[0]['wind_adj_pts']:+.2f} pts
2. {evaluated[1]['matchup']} ({evaluated[1]['venue']}): {evaluated[1]['wind_mph']:.0f} mph -> {evaluated[1]['wind_adj_pts']:+.2f} pts
3. {evaluated[2]['matchup']} ({evaluated[2]['venue']}): {evaluated[2]['wind_mph']:.0f} mph -> {evaluated[2]['wind_adj_pts']:+.2f} pts

Generate your own 6-tab formula-driven Excel (.xlsx) model comparing FanDuel, DraftKings, BetMGM & Pinnacle with Student-t SGP copula audits:
{ACTOR_URL}
"""
    (reports_dir / "social_digest.md").write_text(social_md, encoding="utf-8")

    top_four = evaluated[:4]
    slate_week = next((g["week"] for g in evaluated if g.get("week") is not None), None)
    top0 = evaluated[0]
    if top0["wind_mph"] >= 15.0:
        headline = f"{top0['wind_mph']:.0f} MPH WIND IN {top0['city'].upper()}"
    elif not top0["is_indoor"] and top0["temp_f"] <= 38:
        headline = f"{top0['temp_f']}°F COLD MYTH IN {top0['city'].upper()}"
    else:
        headline = f"WEEK {slate_week} NFL WEATHER RADAR" if slate_week else "NFL WEATHER RADAR"

    if nws_missing and not args.offline_demo:
        short_payload = {
            "generated_at": stamp,
            "week": slate_week,
            "skip_short_upload": True,
            "skip_reason": "Live NOAA api.weather.gov forecast unavailable for one or more outdoor stadiums.",
            "top_games": top_four,
        }
        (reports_dir / "short_payload.json").write_text(
            json.dumps(short_payload, indent=2), encoding="utf-8"
        )
        print("[Warn] NWS forecast unavailable for an outdoor game; wrote skip_short_upload=true.")
        return 0

    fallback_segments = build_fallback_segments(evaluated[:3])
    segments, script_source = maybe_gemini_script(evaluated[:3], fallback_segments)

    short_payload = {
        "generated_at": stamp,
        "week": slate_week,
        "skip_short_upload": False,
        "headline": headline,
        "subhead": "1,184-Game Model: 15+ mph Wind Hits UNDER 62.7% (Cold Alone Doesn't)",
        "script_source": script_source,
        "narration_segments": segments,
        "narration": " ".join(segments),
        "top_games": top_four,
        "cta_url": "apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator",
    }
    (reports_dir / "short_payload.json").write_text(
        json.dumps(short_payload, indent=2), encoding="utf-8"
    )
    print(
        f"[OK] Generated README.md, weekly radar, social digest, and short_payload.json "
        f"({len(evaluated)} games, script_source={script_source})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
