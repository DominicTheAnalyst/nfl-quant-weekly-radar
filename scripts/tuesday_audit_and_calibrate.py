#!/usr/bin/env python3
"""
Tuesday Weekly Unit Audit, Bounded Self-Calibration (alpha=0.08) & Season Outlook Short.

1. Grades every ungraded completed game in data/picks_ledger.json against official
   nflverse games.csv, stats_player_week_{season}.csv, and snap_counts_{season}.csv.
2. Computes exact unit P&L at official Avg Book prices (WIN/LOSS/PUSH/VOID-DNP).
3. Runs bounded Bayesian Brier/CLV weight calibration on data/live_calibration.json.
4. Writes reports/season_unit_ledger.md and embeds the ledger into README.md.
5. Renders and publishes the 4-scene Tuesday Weekly Units & Season Outlook Short.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw

from generate_weekly_radar import (
    CHANNEL_CTA_BEAT,
    USER_AGENT,
    http_get_text,
    verify_shorts_cta,
    verify_zero_preamble_hook,
)
from primetime_picks_engine import (
    MARKET_TO_STAT,
    _canonical_abbr,
    _safe_float,
    _safe_int,
    _stream_csv_rows,
    american_to_decimal,
    clamp,
    fetch_games_csv,
    normalize_player_name,
)
from render_and_upload_short import (
    PLAYLIST_TITLE,
    SAFE_CTA_Y_MAX,
    SAFE_WIDTH,
    SAFE_X_MAX,
    SAFE_X_MIN,
    SAFE_Y_MAX,
    SAFE_Y_MIN,
    SHORTS_BG_HEX,
    SHORTS_HEIGHT,
    SHORTS_WIDTH,
    _draw_text_in_safe_bounds,
    ensure_playlist_and_add_video,
    fit_font,
    maybe_synthesize_tts,
)
from render_primetime_short import FOOTER_DISCLAIMER, build_n_scene_mp4

LEDGER_START_MARKER = "<!-- SEASON_LEDGER_START -->"
LEDGER_END_MARKER = "<!-- SEASON_LEDGER_END -->"


# ---------------------------------------------------------------------------
# Official nflverse Grading
# ---------------------------------------------------------------------------

def grade_single_pick(
    pick: dict,
    game_row: dict,
    player_stats_by_key: dict[tuple[int, int, str], dict],
    snaps_by_key: dict[tuple[int, int, str], float],
) -> dict:
    """Grade one locked single bet at official Avg Book American odds."""
    market = pick["market"]
    entity = pick["entity"]
    side = pick["side"]
    line = float(pick["line"])
    units = float(pick["units"])
    avg_odds = int(pick["avg_american_odds"])
    dec = american_to_decimal(avg_odds)
    season = _safe_int(game_row.get("season"), 0) or 0
    week = _safe_int(game_row.get("week"), 0) or 0

    a_sc = _safe_float(game_row.get("away_score"))
    h_sc = _safe_float(game_row.get("home_score"))
    if a_sc is None or h_sc is None:
        return {"pick_id": pick["pick_id"], "status": "PENDING", "actual": None, "pnl_units": 0.0}

    if market == "spreads":
        home = _canonical_abbr(game_row.get("home_team", ""))
        is_home = _canonical_abbr(entity) == home
        margin = (h_sc - a_sc) if is_home else (a_sc - h_sc)
        adj = margin + line
        if adj > 0:
            status, pnl = "WIN", units * (dec - 1.0)
        elif adj < 0:
            status, pnl = "LOSS", -units
        else:
            status, pnl = "PUSH", 0.0
        actual = round(margin, 1)
    elif market == "totals":
        tot = a_sc + h_sc
        if tot == line:
            status, pnl = "PUSH", 0.0
        elif (tot > line and side == "Over") or (tot < line and side == "Under"):
            status, pnl = "WIN", units * (dec - 1.0)
        else:
            status, pnl = "LOSS", -units
        actual = round(tot, 1)
    else:
        norm = normalize_player_name(entity)
        key = (season, week, norm)
        prow = player_stats_by_key.get(key)
        snap_pct = snaps_by_key.get(key)
        if prow is None or (snap_pct is not None and snap_pct <= 0.0):
            return {
                "pick_id": pick["pick_id"],
                "status": "VOID-DNP",
                "actual": 0.0,
                "pnl_units": 0.0,
            }
        stat_col = MARKET_TO_STAT.get(market, "receiving_yards")
        actual = float(prow.get(stat_col, 0.0))
        if actual == line:
            status, pnl = "PUSH", 0.0
        elif (actual > line and side == "Over") or (actual < line and side == "Under"):
            status, pnl = "WIN", units * (dec - 1.0)
        else:
            status, pnl = "LOSS", -units

    return {
        "pick_id": pick["pick_id"],
        "pick_label": pick["pick_label"],
        "units": units,
        "avg_american_odds": avg_odds,
        "status": status,
        "actual": actual,
        "pnl_units": round(pnl, 4),
    }


def grade_sgp_parlay(parlay: dict | None, single_results: list[dict]) -> dict | None:
    if not parlay:
        return None
    by_id = {r["pick_id"]: r for r in single_results}
    stake = float(parlay["units"])
    legs = parlay.get("legs", [])
    statuses: list[str] = []
    win_legs: list[dict] = []

    for leg in legs:
        res = by_id.get(leg["pick_id"], {})
        st = res.get("status", "PENDING")
        statuses.append(st)
        if st == "WIN":
            win_legs.append(leg)

    if any(st == "PENDING" for st in statuses):
        return {"status": "PENDING", "pnl_units": 0.0}
    if any(st == "LOSS" for st in statuses):
        return {"status": "LOSS", "pnl_units": round(-stake, 4)}
    if not win_legs:
        return {"status": "VOID", "pnl_units": 0.0}

    est_dec = float(parlay["est_book_decimal"])
    if len(win_legs) < len(legs):
        # Pro-rata odds adjustment if one or more legs pushed/voided
        full_prod = 1.0
        win_prod = 1.0
        for leg in legs:
            d = american_to_decimal(leg["avg_american_odds"])
            full_prod *= d
            if by_id.get(leg["pick_id"], {}).get("status") == "WIN":
                win_prod *= d
        est_dec = max(1.01, est_dec * (win_prod / max(1e-6, full_prod)))

    return {"status": "WIN", "pnl_units": round(stake * (est_dec - 1.0), 4)}


# ---------------------------------------------------------------------------
# Bounded (alpha=0.08) Bayesian Brier/CLV Calibration Updater
# ---------------------------------------------------------------------------

def _project_weights_simplex(weights: dict[str, float], min_w: float, max_w: float) -> dict[str, float]:
    """Project positive weights onto [min_w, max_w] summing to exactly 1.0."""
    keys = list(weights.keys())
    cur = {k: clamp(float(weights[k]), min_w, max_w) for k in keys}
    for _ in range(30):
        total = sum(cur.values())
        diff = 1.0 - total
        if abs(diff) < 1e-9:
            break
        adjustable = [k for k in keys if (cur[k] < max_w - 1e-9 if diff > 0 else cur[k] > min_w + 1e-9)]
        if not adjustable:
            break
        step = diff / len(adjustable)
        for k in adjustable:
            cur[k] = clamp(cur[k] + step, min_w, max_w)
    # Round to 4 decimals and fix residual on largest key
    rounded = {k: round(cur[k], 4) for k in keys}
    residual = round(1.0 - sum(rounded.values()), 4)
    best_k = max(keys, key=lambda k: rounded[k])
    rounded[best_k] = round(clamp(rounded[best_k] + residual, min_w, max_w), 4)
    return rounded


def update_calibration_weights(
    calibration: dict,
    graded_singles_with_features: list[tuple[dict, dict]],
    stamp_utc: str | None = None,
) -> dict:
    """
    Bounded (alpha = 0.08) Bayesian Brier/CLV weight update.
    graded_singles_with_features: list of (single_pick_dict, grade_result_dict).
    """
    alpha = float(calibration.get("alpha", 0.08))
    min_w = float(calibration.get("bounds", {}).get("min_weight", 0.03))
    max_w = float(calibration.get("bounds", {}).get("max_weight", 0.35))
    old_weights = dict(calibration["weights"])
    feature_keys = list(old_weights.keys())

    decided = [
        (p, r)
        for p, r in graded_singles_with_features
        if r.get("status") in ("WIN", "LOSS") and isinstance(p.get("feature_scores"), dict)
    ]
    if not decided:
        return calibration

    # Overall model Brier score
    model_briers = [
        (float(p["model_prob"]) - (1.0 if r["status"] == "WIN" else 0.0)) ** 2
        for p, r in decided
    ]
    overall_brier = sum(model_briers) / len(model_briers)

    # Feature-level Brier scores -> exponential likelihood skill
    skills: dict[str, float] = {}
    for fk in feature_keys:
        errs = []
        for p, r in decided:
            y = 1.0 if r["status"] == "WIN" else 0.0
            f_val = float(p["feature_scores"].get(fk, p["model_prob"]))
            errs.append((f_val - y) ** 2)
        mean_brier = sum(errs) / len(errs)
        skills[fk] = math.exp(-4.0 * mean_brier)

    skill_sum = sum(skills.values()) or 1.0
    blended = {
        fk: (1.0 - alpha) * float(old_weights[fk]) + alpha * (skills[fk] / skill_sum)
        for fk in feature_keys
    }
    new_weights = _project_weights_simplex(blended, min_w, max_w)

    updated = dict(calibration)
    updated["weights"] = new_weights
    history = list(updated.get("history", []))
    history.append(
        {
            "updated_at_utc": stamp_utc or datetime.now(timezone.utc).isoformat(),
            "sample_count": len(decided),
            "brier_score": round(overall_brier, 4),
            "weights": new_weights,
        }
    )
    updated["history"] = history[-30:]
    return updated


# ---------------------------------------------------------------------------
# Ledger Summary, Markdown & README Embedding
# ---------------------------------------------------------------------------

def summarize_ledger(ledger: dict) -> dict:
    entries = [e for e in ledger.get("entries", []) if e.get("graded") and e.get("results")]
    singles_pnl = 0.0
    singles_risked = 0.0
    sgp_pnl = 0.0
    sgp_risked = 0.0
    w = l = p = v = 0
    sgp_w = sgp_l = sgp_v = 0
    by_week: dict[tuple[int, int], dict] = defaultdict(lambda: {"pnl": 0.0, "risked": 0.0, "w": 0, "l": 0, "p": 0, "v": 0})
    brier_vals: list[float] = []

    for e in entries:
        season = int(e.get("season", 2026))
        week = int(e.get("week", 0))
        res = e["results"]
        s_map = {pk["pick_id"]: pk for pk in e.get("singles", [])}
        for sr in res.get("singles", []):
            st = sr.get("status")
            pnl = float(sr.get("pnl_units", 0.0))
            u = float(sr.get("units", 0.0))
            singles_pnl += pnl
            by_week[(season, week)]["pnl"] += pnl
            if st == "WIN":
                w += 1
                singles_risked += u
                by_week[(season, week)]["w"] += 1
                by_week[(season, week)]["risked"] += u
                pk = s_map.get(sr["pick_id"])
                if pk:
                    brier_vals.append((float(pk["model_prob"]) - 1.0) ** 2)
            elif st == "LOSS":
                l += 1
                singles_risked += u
                by_week[(season, week)]["l"] += 1
                by_week[(season, week)]["risked"] += u
                pk = s_map.get(sr["pick_id"])
                if pk:
                    brier_vals.append((float(pk["model_prob"]) - 0.0) ** 2)
            elif st == "PUSH":
                p += 1
                by_week[(season, week)]["p"] += 1
            elif st == "VOID-DNP":
                v += 1
                by_week[(season, week)]["v"] += 1

        pr = res.get("parlay")
        if pr:
            pst = pr.get("status")
            ppnl = float(pr.get("pnl_units", 0.0))
            pu = float((e.get("parlay") or {}).get("units", 0.25))
            sgp_pnl += ppnl
            by_week[(season, week)]["pnl"] += ppnl
            if pst == "WIN":
                sgp_w += 1
                sgp_risked += pu
                by_week[(season, week)]["risked"] += pu
            elif pst == "LOSS":
                sgp_l += 1
                sgp_risked += pu
                by_week[(season, week)]["risked"] += pu
            elif pst == "VOID":
                sgp_v += 1

    total_pnl = singles_pnl + sgp_pnl
    total_risked = singles_risked + sgp_risked
    roi = (total_pnl / total_risked * 100.0) if total_risked > 0 else 0.0
    brier = (sum(brier_vals) / len(brier_vals)) if brier_vals else 0.0

    weekly_rows = []
    for (s, wk), d in sorted(by_week.items()):
        w_roi = (d["pnl"] / d["risked"] * 100.0) if d["risked"] > 0 else 0.0
        weekly_rows.append(
            {
                "season": s,
                "week": wk,
                "record": f"{d['w']}-{d['l']}-{d['p']}",
                "voids": d["v"],
                "pnl_units": round(d["pnl"], 2),
                "risked_units": round(d["risked"], 2),
                "roi_pct": round(w_roi, 1),
            }
        )

    latest_week = weekly_rows[-1] if weekly_rows else None
    return {
        "graded_games": len(entries),
        "singles_record": f"{w}-{l}-{p}",
        "singles_voids": v,
        "singles_pnl": round(singles_pnl, 2),
        "sgp_record": f"{sgp_w}-{sgp_l}-{sgp_v}",
        "sgp_pnl": round(sgp_pnl, 2),
        "total_pnl": round(total_pnl, 2),
        "total_risked": round(total_risked, 2),
        "roi_pct": round(roi, 1),
        "brier_score": round(brier, 4),
        "weekly_rows": weekly_rows,
        "latest_week": latest_week,
    }


def render_ledger_markdown(summary: dict, calibration: dict, ledger: dict, stamp: str) -> str:
    w_rows = summary["weekly_rows"]
    week_lines = ["| Season | Week | Singles W-L-P | Voids | Risked | Net Units | ROI |", "| :--- | :--- | :--- | ---: | ---: | ---: | ---: |"]
    if w_rows:
        for wr in w_rows:
            week_lines.append(
                f"| {wr['season']} | W{wr['week']} | {wr['record']} | {wr['voids']} | {wr['risked_units']:.2f}u | `{wr['pnl_units']:+.2f}u` | `{wr['roi_pct']:+.1f}%` |"
            )
    else:
        week_lines.append("| — | — | 0-0-0 | 0 | 0.00u | `+0.00u` | `+0.0%` |")

    weights_lines = ["| Calibration Pillar | Live Weight |", "| :--- | ---: |"]
    for k, val in calibration["weights"].items():
        weights_lines.append(f"| `{k}` | `{val:.4f}` |")

    md = (
        f"# Season Paper-Tracked Unit Ledger & Self-Calibration\n\n"
        f"*Updated `{stamp}` via automated Tuesday NFLverse audit (`alpha = {calibration.get('alpha', 0.08)}`). Paper-tracked model units for educational analytics.*\n\n"
        f"- **Graded Spotlight Games:** `{summary['graded_games']}`\n"
        f"- **Cumulative Singles:** `{summary['singles_record']}` (`{summary['singles_voids']}` voids) -> **`{summary['singles_pnl']:+.2f}u`**\n"
        f"- **Cumulative Copula SGP:** `{summary['sgp_record']}` -> **`{summary['sgp_pnl']:+.2f}u`**\n"
        f"- **Total Cumulative P&L:** **`{summary['total_pnl']:+.2f}u`** on `{summary['total_risked']:.2f}u` risked (**`{summary['roi_pct']:+.1f}%` ROI**, Brier `{summary['brier_score']:.4f}`)\n\n"
        f"## Weekly Breakdown\n\n"
        + "\n".join(week_lines)
        + "\n\n## Live Calibrated Feature Weights\n\n"
        + "\n".join(weights_lines)
        + "\n"
    )
    return md


def embed_ledger_in_readme(readme_path: Path, summary: dict) -> None:
    block = (
        f"{LEDGER_START_MARKER}\n"
        "## Season Paper-Tracked Unit Ledger (Live Tuesday Audit)\n\n"
        f"*Paper-tracked model units for educational analytics — graded at official multi-book `Avg Odds`.*\n\n"
        f"| Graded Games | Singles Record | Singles Units | Copula SGP | Total Net Units | ROI | Brier |\n"
        f"| ---: | :--- | ---: | ---: | ---: | ---: | ---: |\n"
        f"| {summary['graded_games']} | {summary['singles_record']} | `{summary['singles_pnl']:+.2f}u` | `{summary['sgp_pnl']:+.2f}u` | **`{summary['total_pnl']:+.2f}u`** | `{summary['roi_pct']:+.1f}%` | `{summary['brier_score']:.4f}` |\n\n"
        "Full weekly breakdown & calibration weights: [reports/season_unit_ledger.md](reports/season_unit_ledger.md)\n"
        f"{LEDGER_END_MARKER}"
    )
    if not readme_path.exists():
        readme_path.write_text(block + "\n", encoding="utf-8")
        return
    txt = readme_path.read_text(encoding="utf-8")
    if LEDGER_START_MARKER in txt and LEDGER_END_MARKER in txt:
        pattern = re.escape(LEDGER_START_MARKER) + r".*?" + re.escape(LEDGER_END_MARKER)
        new_txt = re.sub(pattern, block, txt, flags=re.DOTALL)
    else:
        new_txt = txt.rstrip() + "\n\n" + block + "\n"
    readme_path.write_text(new_txt, encoding="utf-8")


# ---------------------------------------------------------------------------
# Tuesday Audit Short Narration, Rendering & YouTube Upload
# ---------------------------------------------------------------------------

def build_audit_fallback_segments(summary: dict, calibration: dict) -> list[str]:
    lw = summary.get("latest_week") or {"week": 0, "record": "0-0-0", "pnl_units": 0.0, "roi_pct": 0.0}
    top_feat = max(calibration["weights"].items(), key=lambda kv: kv[1])
    return [
        f"{lw['record']} ({lw['pnl_units']:+.2f}u) verified last week — here's the audited Tuesday ledger.",
        (
            f"Across {summary['graded_games']} graded primetime games, singles stand at {summary['singles_record']} "
            f"for {summary['singles_pnl']:+.2f} units while Copula SGPs sit at {summary['sgp_pnl']:+.2f} units."
        ),
        (
            f"Cumulative season P and L sits at {summary['total_pnl']:+.2f} units with a {summary['brier_score']:.3f} "
            f"Brier score, with {top_feat[0]} leading calibration at {top_feat[1]*100:.1f} percent weight."
        ),
        CHANNEL_CTA_BEAT,
    ]


def verify_audit_narration_segments(segments: object, summary: dict, calibration: dict) -> tuple[bool, str]:
    if not isinstance(segments, list) or len(segments) != 4:
        return False, "segment count != 4"
    if not all(isinstance(s, str) and s.strip() for s in segments):
        return False, "empty segment"
    ok_hook, hook_reason = verify_zero_preamble_hook(segments[0])
    if not ok_hook:
        return False, hook_reason
    ok_cta, cta_reason = verify_shorts_cta(segments[3])
    if not ok_cta:
        return False, cta_reason
    joined = " ".join(s.strip() for s in segments)
    wc = len(joined.split())
    if wc < 25 or wc > 140:
        return False, f"word count out of range ({wc})"
    allowed = {
        0.0, 1.0, 2.0, 3.0, 4.0, 6.0,
        float(summary["graded_games"]),
        abs(float(summary["singles_pnl"])),
        abs(float(summary["sgp_pnl"])),
        abs(float(summary["total_pnl"])),
        abs(float(summary["roi_pct"])),
        float(summary["brier_score"]),
        round(float(summary["brier_score"]), 3),
    }
    lw = summary.get("latest_week")
    if lw:
        allowed.update({float(lw["week"]), abs(float(lw["pnl_units"])), abs(float(lw["roi_pct"]))})
        for tok in re.findall(r"\d+", str(lw["record"])):
            allowed.add(float(tok))
    for rec in (summary["singles_record"], summary["sgp_record"]):
        for tok in re.findall(r"\d+", rec):
            allowed.add(float(tok))
    for fk, w_val in calibration["weights"].items():
        allowed.add(round(float(w_val) * 100.0, 1))
        allowed.add(round(float(w_val) * 100.0, 0))
        for tok in re.findall(r"\d+", str(fk)):
            allowed.add(float(tok))

    unwrapped = re.sub(r"(?<=\d),(?=\d{3}\b)", "", joined)
    for tok in re.findall(r"\d+(?:\.\d+)?", unwrapped):
        num = float(tok)
        if not any(abs(num - a) <= 1e-6 for a in allowed):
            return False, f"unverified number '{tok}'"
    return True, "ok"


def render_audit_hook_scene(payload: dict, out_png: Path) -> dict[str, tuple[int, int, int, int]]:
    """
    Render Tuesday Audit Scene 1 (0.0s-1.5s) leading with the verified record and unit P&L
    strictly inside YouTube Shorts safe bounds (x=72..888, y=210..1400).
    Returns exact bounding boxes for automated safe-zone tests.
    """
    summary = payload["summary"]
    weights = payload["weights"]
    lw = summary.get("latest_week") or {"week": 0, "record": "0-0-0", "pnl_units": 0.0, "roi_pct": 0.0}

    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")
    draw.rectangle([(0, 0), (int(round(SHORTS_WIDTH * 0.25)), 18)], fill="#00D4AA")

    bounds: dict[str, tuple[int, int, int, int]] = {}
    inner_l = SAFE_X_MIN + 26
    inner_r = SAFE_X_MAX - 26
    inner_w = inner_r - inner_l
    cx = (SAFE_X_MIN + SAFE_X_MAX) // 2

    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {lw['week']} TUESDAY AUDIT"
    f_eye = fit_font(draw, eyebrow, SAFE_WIDTH, 24, 15, bold=True)
    bounds["eyebrow"] = _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 212, eyebrow, "#00D4AA", f_eye)

    is_pos = float(lw["pnl_units"]) >= 0.0
    hero_bg = "#103537" if is_pos else "#3B1826"
    hero_out = "#00F5C4" if is_pos else "#FF6B6B"
    stat_col = "#00F5C4" if is_pos else "#FF8585"
    pill_bg = "#0B2427" if is_pos else "#24101C"

    # Hero Verified P&L Block (x=72..888, y=248..608; hero text y>=268 >= 220)
    hero_box = (SAFE_X_MIN, 248, SAFE_X_MAX, 608)
    draw.rounded_rectangle([(hero_box[0], hero_box[1]), (hero_box[2], hero_box[3])], radius=24, fill=hero_bg, outline=hero_out, width=5)
    bounds["hero_box"] = hero_box

    primary_stat = f"{lw['record']}  ({lw['pnl_units']:+.2f}u)"
    f_stat = fit_font(draw, primary_stat, inner_w, 76, 36, bold=True)
    bounds["primary_stat"] = _draw_text_in_safe_bounds(draw, inner_l, 268, primary_stat, stat_col, f_stat, min_y=220, max_y=600)

    sub_lbl = "VERIFIED LAST WEEK  •  AUDITED TUESDAY LEDGER"
    f_sub = fit_font(draw, sub_lbl, inner_w, 28, 16, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 372, sub_lbl, "#FFD166", f_sub, min_y=220, max_y=600)

    pill_box = (inner_l, 434, inner_r, 508)
    draw.rounded_rectangle([(pill_box[0], pill_box[1]), (pill_box[2], pill_box[3])], radius=16, fill=pill_bg, outline=hero_out, width=3)
    bounds["signal_pill"] = pill_box
    roi_txt = f"WEEK {lw['week']} ROI: {lw['roi_pct']:+.1f}%  •  AVG BOOK ODDS"
    f_roi = fit_font(draw, roi_txt, inner_w - 28, 25, 14, bold=True)
    rb = draw.textbbox((0, 0), roi_txt, font=f_roi)
    ry = pill_box[1] + max(6, ((pill_box[3] - pill_box[1]) - (rb[3] - rb[1])) // 2 - rb[1])
    _draw_text_in_safe_bounds(draw, cx - (rb[2] - rb[0]) // 2, ry, roi_txt, "#FFFFFF", f_roi, min_y=pill_box[1], max_y=pill_box[3])

    prov_txt = "Official nflverse Box Scores  •  Snap-Count Void Rules"
    _draw_text_in_safe_bounds(draw, inner_l, 538, prov_txt, "#D8E2DC", fit_font(draw, prov_txt, inner_w, 22, 14, bold=False), min_y=220, max_y=600)

    # Cumulative Season Card (x=72..888, y=636..956)
    s_box = (SAFE_X_MIN, 636, SAFE_X_MAX, 956)
    draw.rounded_rectangle([(s_box[0], s_box[1]), (s_box[2], s_box[3])], radius=22, fill="#1C2541", outline="#3A506B", width=3)
    bounds["season_card"] = s_box
    _draw_text_in_safe_bounds(draw, inner_l, 662, "CUMULATIVE SEASON UNITS", "#00D4AA", fit_font(draw, "CUMULATIVE SEASON UNITS", inner_w, 24, 15, bold=True))
    tot_line = f"Total {summary['total_pnl']:+.2f}u  •  ROI {summary['roi_pct']:+.1f}%"
    _draw_text_in_safe_bounds(draw, inner_l, 712, tot_line, "#FFFFFF", fit_font(draw, tot_line, inner_w, 38, 22, bold=True))
    split_line = f"Singles {summary['singles_record']} ({summary['singles_pnl']:+.2f}u)  |  SGP {summary['sgp_record']} ({summary['sgp_pnl']:+.2f}u)"
    _draw_text_in_safe_bounds(draw, inner_l, 784, split_line, "#D8E2DC", fit_font(draw, split_line, inner_w, 24, 14, bold=False))
    brier_line = f"Brier Score: {summary['brier_score']:.4f}  •  Bounded alpha=0.08 Calibration"
    _draw_text_in_safe_bounds(draw, inner_l, 856, brier_line, "#A9BCD0", fit_font(draw, brier_line, inner_w, 22, 14, bold=False))

    # Calibration Pillars Card (x=72..888, y=984..1210)
    c_box = (SAFE_X_MIN, 984, SAFE_X_MAX, 1210)
    draw.rounded_rectangle([(c_box[0], c_box[1]), (c_box[2], c_box[3])], radius=22, fill="#16203A", outline="#3A506B", width=2)
    bounds["calibration_card"] = c_box
    _draw_text_in_safe_bounds(draw, inner_l, 1010, "TOP CALIBRATED PILLARS (BOUNDS 3%-35%)", "#FFD166", fit_font(draw, "TOP CALIBRATED PILLARS (BOUNDS 3%-35%)", inner_w, 22, 14, bold=True))
    top3 = sorted(weights.items(), key=lambda x: -x[1])[:3]
    p_line = "  |  ".join(f"{k}: {v*100:.1f}%" for k, v in top3)
    _draw_text_in_safe_bounds(draw, inner_l, 1066, p_line, "#FFFFFF", fit_font(draw, p_line, inner_w, 26, 15, bold=True))
    sub_p = "Immutable pre-kickoff GitHub ledger audited every Tuesday"
    _draw_text_in_safe_bounds(draw, inner_l, 1130, sub_p, "#A9BCD0", fit_font(draw, sub_p, inner_w, 21, 14, bold=False))

    # Funnel CTA Strip (x=72..888, y=1238..1364 <= 1380)
    cta_box = (SAFE_X_MIN, 1238, SAFE_X_MAX, 1364)
    draw.rounded_rectangle([(cta_box[0], cta_box[1]), (cta_box[2], cta_box[3])], radius=20, fill="#00D4AA", outline="#00F5C4", width=3)
    bounds["cta_banner"] = cta_box
    c1 = "TAP RELATED VIDEO BELOW FOR FREE MODELS"
    c2 = "Or Channel Profile Link  •  @dominictheanalyst"
    f1 = fit_font(draw, c1, inner_w, 25, 16, bold=True)
    f2 = fit_font(draw, c2, inner_w, 22, 14, bold=True)
    b1, b2 = draw.textbbox((0, 0), c1, font=f1), draw.textbbox((0, 0), c2, font=f2)
    _draw_text_in_safe_bounds(draw, cx - (b1[2] - b1[0]) // 2, 1262, c1, "#0B132B", f1, min_y=cta_box[1], max_y=cta_box[3])
    _draw_text_in_safe_bounds(draw, cx - (b2[2] - b2[0]) // 2, 1310, c2, "#0B132B", f2, min_y=cta_box[1], max_y=cta_box[3])

    f_foot = fit_font(draw, FOOTER_DISCLAIMER, SAFE_WIDTH, 16, 12, bold=False)
    bf = draw.textbbox((0, 0), FOOTER_DISCLAIMER, font=f_foot)
    bounds["footer"] = _draw_text_in_safe_bounds(
        draw, cx - (bf[2] - bf[0]) // 2, 1378, FOOTER_DISCLAIMER, "#7A8AA6", f_foot, min_y=SAFE_Y_MIN, max_y=SAFE_Y_MAX
    )

    img.save(out_png)
    return bounds


def render_audit_scenes(payload: dict, reports_dir: Path) -> list[Path]:
    summary = payload["summary"]
    weights = payload["weights"]
    lw = summary.get("latest_week") or {"week": 0, "record": "0-0-0", "pnl_units": 0.0, "roi_pct": 0.0}
    paths: list[Path] = []

    p1 = reports_dir / "tuesday_audit_scene_1.png"
    render_audit_hook_scene(payload, p1)
    paths.append(p1)

    inner_l = SAFE_X_MIN + 26
    inner_r = SAFE_X_MAX - 26
    inner_w = inner_r - inner_l
    cx = (SAFE_X_MIN + SAFE_X_MAX) // 2

    for idx in range(2, 5):
        img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
        draw = ImageDraw.Draw(img)
        draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")
        draw.rectangle([(0, 0), (int(round(SHORTS_WIDTH * idx / 4.0)), 18)], fill="#00D4AA")

        eyebrow = "DOMINIC THE ANALYST  •  TUESDAY UNIT AUDIT"
        _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 212, eyebrow, "#00D4AA", fit_font(draw, eyebrow, SAFE_WIDTH, 22, 14, bold=True))
        title = "WEEKLY P&L & MODEL CALIBRATION"
        _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 244, title, "#FFFFFF", fit_font(draw, title, SAFE_WIDTH, 38, 22, bold=True))
        draw.line([(SAFE_X_MIN, 304), (SAFE_X_MAX, 304)], fill="#243456", width=2)

        cards = [
            (
                f"LATEST WEEK (W{lw['week']})",
                f"{lw['pnl_units']:+.2f}u  •  {lw['record']}  ({lw['roi_pct']:+.1f}% ROI)",
                "Graded strictly against official nflverse stats & Avg Book prices.",
            ),
            (
                "CUMULATIVE SEASON UNITS",
                f"Total {summary['total_pnl']:+.2f}u  |  Singles {summary['singles_pnl']:+.2f}u  |  SGP {summary['sgp_pnl']:+.2f}u",
                f"Singles {summary['singles_record']}  •  Copula SGP {summary['sgp_record']}  •  ROI {summary['roi_pct']:+.1f}%",
            ),
            (
                f"SELF-CALIBRATION (BRIER {summary['brier_score']:.3f})",
                "Top Weighted Pillars: " + " | ".join(f"{k}: {v*100:.1f}%" for k, v in sorted(weights.items(), key=lambda x: -x[1])[:3]),
                "Bounded alpha=0.08 Bayesian update keeps weights in [3%, 35%].",
            ),
        ]
        y = 324
        card_h = 286
        card_stride = 304
        for c_i, (hdr, main_line, sub_line) in enumerate(cards):
            active = idx - 1 == c_i
            fill = "#223154" if active else "#1C2541"
            outline = "#00D4AA" if active else "#3A506B"
            draw.rounded_rectangle([(SAFE_X_MIN, y), (SAFE_X_MAX, y + card_h)], radius=20, fill=fill, outline=outline, width=4 if active else 2)
            draw.text((inner_l, y + 24), hdr, fill="#00D4AA", font=fit_font(draw, hdr, inner_w, 24, 15, bold=True))
            draw.text((inner_l, y + 86), main_line, fill="#FFFFFF", font=fit_font(draw, main_line, inner_w, 32, 17, bold=True))
            draw.text((inner_l, y + 188), sub_line, fill="#A9BCD0", font=fit_font(draw, sub_line, inner_w, 22, 14, bold=False))
            y += card_stride

        cta_fill = "#00F5C4" if idx == 4 else "#00D4AA"
        draw.rounded_rectangle([(SAFE_X_MIN, 1244), (SAFE_X_MAX, 1370)], radius=20, fill=cta_fill, outline="#FFFFFF" if idx == 4 else "#00D4AA", width=4 if idx == 4 else 2)
        c1 = "TAP RELATED VIDEO BELOW FOR FREE MODELS"
        c2 = "Or Channel Profile Link  •  @dominictheanalyst"
        f1 = fit_font(draw, c1, inner_w, 25, 16, bold=True)
        f2 = fit_font(draw, c2, inner_w, 22, 14, bold=True)
        b1, b2 = draw.textbbox((0, 0), c1, font=f1), draw.textbbox((0, 0), c2, font=f2)
        draw.text((cx - (b1[2] - b1[0]) // 2, 1268), c1, fill="#0B132B", font=f1)
        draw.text((cx - (b2[2] - b2[0]) // 2, 1316), c2, fill="#0B132B", font=f2)

        f_foot = fit_font(draw, FOOTER_DISCLAIMER, SAFE_WIDTH, 16, 12, bold=False)
        bf = draw.textbbox((0, 0), FOOTER_DISCLAIMER, font=f_foot)
        _draw_text_in_safe_bounds(draw, cx - (bf[2] - bf[0]) // 2, 1378, FOOTER_DISCLAIMER, "#7A8AA6", f_foot)

        out_p = reports_dir / f"tuesday_audit_scene_{idx}.png"
        img.save(out_p)
        paths.append(out_p)
    return paths


def upload_audit_youtube(mp4_path: Path, summary: dict) -> None:
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[Skip] YouTube secrets not set; skipping Tuesday audit Short upload.")
        return

    token_req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(token_req, timeout=20) as resp:
        access_token = json.loads(resp.read().decode("utf-8"))["access_token"]

    metadata = {
        "snippet": {
            "title": f"NFL Quant Tuesday Audit: {summary['total_pnl']:+.2f}u Season P&L #NFLBetting #Shorts"[:100],
            "description": (
                "Weekly paper-tracked NFL model audit & Bayesian Brier self-calibration.\n"
                "Paper-tracked model units for educational analytics.\n\n"
                "Verified Season Unit Audit & Primetime Props/SGP API (Zero-Key):\n"
                "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks\n\n"
                "Full-Slate 6-Tab Excel (.xlsx) 3-Book Odds EV & Weather Simulator:\n"
                "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator"
            ),
            "tags": ["NFL betting", "sports betting model", "ROI audit", "Shorts"],
            "categoryId": "17",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }
    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        data=json.dumps(metadata).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(mp4_path.stat().st_size),
        },
        method="POST",
    )
    with urllib.request.urlopen(init_req, timeout=30) as resp:
        upload_url = resp.headers["Location"]

    video_bytes = mp4_path.read_bytes()
    put_req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "video/mp4",
            "Content-Length": str(len(video_bytes)),
        },
        method="PUT",
    )
    with urllib.request.urlopen(put_req, timeout=120) as resp:
        yt = json.loads(resp.read().decode("utf-8"))
    vid = yt["id"]
    print(f"[Uploaded Tuesday Audit Short] https://youtube.com/shorts/{vid}")
    ensure_playlist_and_add_video(access_token, vid, playlist_title=PLAYLIST_TITLE)


# ---------------------------------------------------------------------------
# Main Tuesday Audit Runner
# ---------------------------------------------------------------------------

def run_tuesday_audit(dry_run_video: bool = False, offline_demo: bool = False) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    data_dir = repo_root / "data"
    reports_dir = repo_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    ledger_path = data_dir / "picks_ledger.json"
    cal_path = data_dir / "live_calibration.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    calibration = json.loads(cal_path.read_text(encoding="utf-8"))

    ungraded = [e for e in ledger.get("entries", []) if not e.get("graded")]
    newly_graded_pairs: list[tuple[dict, dict]] = []

    if ungraded and not offline_demo:
        games = fetch_games_csv(offline_demo=False)
        games_by_id = {g["game_id"]: g for g in games if g.get("game_id")}
        seasons_needed = sorted({int(e.get("season", 2026)) for e in ungraded})

        player_stats_by_key: dict[tuple[int, int, str], dict] = {}
        snaps_by_key: dict[tuple[int, int, str], float] = {}
        for s in seasons_needed:
            for u in (
                f"https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{s}.csv",
                f"https://github.com/nflverse/nflverse-data/releases/download/player_stats/player_stats_{s}.csv",
            ):
                try:
                    for r in _stream_csv_rows(u):
                        w_val = _safe_int(r.get("week"), 0) or 0
                        pname = (r.get("player_display_name") or r.get("player_name") or "").strip()
                        if not pname:
                            continue
                        player_stats_by_key[(s, w_val, normalize_player_name(pname))] = {
                            "passing_yards": _safe_float(r.get("passing_yards"), 0.0) or 0.0,
                            "rushing_yards": _safe_float(r.get("rushing_yards"), 0.0) or 0.0,
                            "receiving_yards": _safe_float(r.get("receiving_yards"), 0.0) or 0.0,
                            "receptions": _safe_float(r.get("receptions"), 0.0) or 0.0,
                        }
                    break
                except Exception:
                    continue
            try:
                for r in _stream_csv_rows(
                    f"https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_{s}.csv"
                ):
                    w_val = _safe_int(r.get("week"), 0) or 0
                    pname = (r.get("player") or "").strip()
                    pct = _safe_float(r.get("offense_pct"))
                    if pname and pct is not None:
                        snaps_by_key[(s, w_val, normalize_player_name(pname))] = pct
            except Exception:
                pass

        for entry in ledger.get("entries", []):
            if entry.get("graded"):
                continue
            g_row = games_by_id.get(entry["game_id"])
            if not g_row or _safe_float(g_row.get("away_score")) is None or _safe_float(g_row.get("home_score")) is None:
                continue
            s_results = [
                grade_single_pick(pk, g_row, player_stats_by_key, snaps_by_key)
                for pk in entry.get("singles", [])
            ]
            if any(sr["status"] == "PENDING" for sr in s_results):
                continue
            p_res = grade_sgp_parlay(entry.get("parlay"), s_results)
            entry["graded"] = True
            entry["graded_at_utc"] = datetime.now(timezone.utc).isoformat()
            entry["results"] = {"singles": s_results, "parlay": p_res}
            for pk, sr in zip(entry.get("singles", []), s_results):
                newly_graded_pairs.append((pk, sr))

        if newly_graded_pairs:
            calibration = update_calibration_weights(calibration, newly_graded_pairs)
            ledger_path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
            cal_path.write_text(json.dumps(calibration, indent=2) + "\n", encoding="utf-8")

    summary = summarize_ledger(ledger)
    ledger_md = render_ledger_markdown(summary, calibration, ledger, stamp)
    (reports_dir / "season_unit_ledger.md").write_text(ledger_md, encoding="utf-8")
    embed_ledger_in_readme(repo_root / "README.md", summary)

    skip_upload = summary["graded_games"] == 0
    segs = build_audit_fallback_segments(summary, calibration)
    ok, _ = verify_audit_narration_segments(segs, summary, calibration)
    if not ok:
        segs = build_audit_fallback_segments(summary, calibration)

    audit_payload = {
        "generated_at": stamp,
        "skip_short_upload": skip_upload,
        "skip_reason": "No completed graded games in picks_ledger.json yet." if skip_upload else "",
        "summary": summary,
        "weights": calibration["weights"],
        "narration_segments": segs,
        "narration": " ".join(segs),
    }
    (reports_dir / "tuesday_audit_short_payload.json").write_text(
        json.dumps(audit_payload, indent=2) + "\n", encoding="utf-8"
    )

    if not skip_upload:
        scene_paths = render_audit_scenes(audit_payload, reports_dir)
        wav_path = reports_dir / "latest_tuesday_audit_audio.wav"
        mp4_path = reports_dir / "latest_tuesday_audit_short.mp4"
        has_tts = False if dry_run_video else maybe_synthesize_tts(audit_payload["narration"], wav_path)
        build_n_scene_mp4(scene_paths, segs, wav_path if has_tts else None, mp4_path, default_duration=24.0)
        print(f"[OK] Rendered Tuesday Audit Short: {mp4_path}")
        if not dry_run_video:
            upload_audit_youtube(mp4_path, summary)
    else:
        print("[OK] Updated season_unit_ledger.md & README.md (0 graded games yet; Short skipped).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run-video", action="store_true")
    parser.add_argument("--offline-demo", action="store_true")
    args = parser.parse_args()
    return run_tuesday_audit(dry_run_video=args.dry_run_video, offline_demo=args.offline_demo)


if __name__ == "__main__":
    raise SystemExit(main())
