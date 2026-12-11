#!/usr/bin/env python3
"""
Renders the 7-scene 1080x1920 Primetime 5-Pick + 1-Parlay YouTube Short MP4
from reports/primetime_short_payload.json (mobile-safe x=76..920, y=90..1510).

Reuses clean_pcm_audio(), _resolve_ffmpeg(), maybe_synthesize_tts(),
and ensure_playlist_and_add_video() from render_and_upload_short.py.
"""

from __future__ import annotations

import argparse
from array import array
import base64
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import wave

from PIL import Image, ImageDraw

from generate_weekly_radar import team_nickname
from primetime_picks_engine import spotlight_slot_label
from render_and_upload_short import (
    PLAYLIST_TITLE,
    TRAILING_SILENCE_SEC,
    TTS_SAMPLE_RATE,
    USER_AGENT,
    _resolve_ffmpeg,
    clean_pcm_audio,
    ensure_playlist_and_add_video,
    fit_font,
)

FOOTER_DISCLAIMER = "Paper-tracked model units for educational analytics"
CARD_X_MIN = 84
CARD_X_MAX = 960
CARD_WIDTH = CARD_X_MAX - CARD_X_MIN  # 876 px centered inside safe margins
CARD_Y_MIN = 95
CARD_Y_MAX = 1505


def _format_odds(odds: int) -> str:
    return f"+{odds}" if odds > 0 else f"{odds}"


def format_pick_value_badge(model_prob: float, ev_pct: float, best_book: str) -> str:
    """Display '+EV' badge when ev >= +0.5%, else highlight win probability + Best Line book."""
    p_frac = float(model_prob)
    ev_val = float(ev_pct)
    if ev_val >= 0.5:
        return f"{p_frac:.0%} Win • +{ev_val:.1f}% EV"
    return f"{p_frac:.0%} Win • Best Line {best_book}"


def format_sgp_value_badge(copula_prob: float, est_ev_pct: float, sgp_book: str) -> str:
    """Display SGP '+EV' badge when est_ev >= +0.5%, else win probability + Best Line book."""
    p_frac = float(copula_prob)
    ev_val = float(est_ev_pct)
    if ev_val >= 0.5:
        return f"{p_frac:.0%} Win • +{ev_val:.1f}% EV"
    return f"{p_frac:.0%} Win • Best Line {sgp_book}"


def _draw_header_and_progress(draw: ImageDraw.ImageDraw, payload: dict, step_idx: int, total_steps: int) -> None:
    draw.rectangle([(0, 0), (1080, 18)], fill="#1C2541")
    prog = float(step_idx) / float(max(1, total_steps))
    fill_x = max(1, min(1080, int(round(1080 * prog))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    week = payload.get("week")
    reason = str(payload.get("spotlight_reason", "PRIMETIME QUANT")).upper()
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} {reason}" if week else f"DOMINIC THE ANALYST  •  {reason}"
    f_badge = fit_font(draw, eyebrow, CARD_WIDTH, 24, 15, bold=True)
    draw.text((CARD_X_MIN, CARD_Y_MIN), eyebrow, fill="#00D4AA", font=f_badge)

    matchup = str(payload.get("matchup_nicknames") or payload.get("matchup", "NFL SPOTLIGHT"))
    f_title = fit_font(draw, matchup, CARD_WIDTH, 46, 26, bold=True)
    draw.text((CARD_X_MIN, 134), matchup, fill="#FFFFFF", font=f_title)

    sub = f"Scene {step_idx} of {total_steps}  •  3-Stage Snapshot + 40k Student-t Copula"
    f_sub = fit_font(draw, sub, CARD_WIDTH, 22, 14, bold=False)
    draw.text((CARD_X_MIN, 194), sub, fill="#A9BCD0", font=f_sub)
    draw.line([(CARD_X_MIN, 236), (CARD_X_MAX, 236)], fill="#243456", width=2)


def _draw_footer(draw: ImageDraw.ImageDraw, y_pos: int = 1470) -> None:
    f_foot = fit_font(draw, FOOTER_DISCLAIMER, CARD_WIDTH, 20, 13, bold=False)
    bbox = draw.textbbox((0, 0), FOOTER_DISCLAIMER, font=f_foot)
    cx = (CARD_X_MIN + CARD_X_MAX) // 2
    draw.text((cx - (bbox[2] - bbox[0]) // 2, y_pos), FOOTER_DISCLAIMER, fill="#7A8AA6", font=f_foot)


def build_youtube_short_title(payload: dict) -> str:
    away_nick = team_nickname(str(payload.get("away_team", "")))
    home_nick = team_nickname(str(payload.get("home_team", "")))
    slot_label = str(payload.get("slot_label") or spotlight_slot_label(str(payload.get("spotlight_reason", ""))))
    return f"{away_nick} vs {home_nick} {slot_label}: Top 5 +EV Props & Parlay #NFLBetting #Shorts"[:100]


def render_cover_scene(payload: dict, out_png: Path) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (1080, 18)], fill="#1C2541")

    week = payload.get("week")
    slot_label = str(payload.get("slot_label") or spotlight_slot_label(str(payload.get("spotlight_reason", ""))))
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} {slot_label.upper()}" if week else f"DOMINIC THE ANALYST  •  {slot_label.upper()}"
    draw.text((CARD_X_MIN, 120), eyebrow, fill="#00D4AA", font=fit_font(draw, eyebrow, CARD_WIDTH, 26, 16, bold=True))

    away_nick = team_nickname(str(payload.get("away_team", ""))).upper()
    home_nick = team_nickname(str(payload.get("home_team", ""))).upper()
    matchup_big = f"{away_nick} vs {home_nick}"
    draw.text((CARD_X_MIN, 192), matchup_big, fill="#FFFFFF", font=fit_font(draw, matchup_big, CARD_WIDTH, 74, 34, bold=True))

    sub_hook = "TOP 5 +EV PROPS & SGP"
    draw.text((CARD_X_MIN, 316), sub_hook, fill="#00F5C4", font=fit_font(draw, sub_hook, CARD_WIDTH, 54, 28, bold=True))
    draw.line([(CARD_X_MIN, 416), (CARD_X_MAX, 416)], fill="#243456", width=3)

    # Live Quote Count Pill
    q_count = payload.get("quote_count")
    pill_text = (
        f"{int(q_count)} Sportsbook Lines Scanned • {slot_label}"
        if q_count
        else f"4-Book Live Odds Scanned • {slot_label}"
    )
    draw.rounded_rectangle([(CARD_X_MIN, 466), (CARD_X_MAX, 586)], radius=24, fill="#103537", outline="#00D4AA", width=3)
    f_pill = fit_font(draw, pill_text, CARD_WIDTH - 48, 32, 18, bold=True)
    pb = draw.textbbox((0, 0), pill_text, font=f_pill)
    cx = (CARD_X_MIN + CARD_X_MAX) // 2
    draw.text((cx - (pb[2] - pb[0]) // 2, 504), pill_text, fill="#4CE8C8", font=f_pill)

    # Clean Weather & Key Injury Tag Card (no dense 5-row table on Frame 0:00)
    inner_l = CARD_X_MIN + 32
    inner_w = CARD_WIDTH - 64
    wx = payload.get("weather", {})
    draw.rounded_rectangle([(CARD_X_MIN, 636), (CARD_X_MAX, 1080)], radius=26, fill="#1C2541", outline="#3A506B", width=3)

    venue = str(wx.get("venue", "Stadium"))
    draw.text((inner_l, 676), f"KICKOFF: {venue.upper()}", fill="#A9BCD0", font=fit_font(draw, f"KICKOFF: {venue.upper()}", inner_w, 24, 15, bold=True))

    if wx.get("is_indoor"):
        wx_tag = "Indoor Dome  •  0 mph Wind  •  0.0 pt Drag"
    else:
        wind_adj = float(wx.get("wind_adj_pts", 0.0))
        adj_str = f"{wind_adj:+.2f} pt Wind Adj" if wind_adj < 0 else "0.0 pt Wind Drag"
        wx_tag = f"{wx.get('wind_mph', 0):.0f} mph Wind  •  {wx.get('temp_f', 45)}°F  •  {adj_str}"
    draw.text((inner_l, 736), wx_tag, fill="#FFFFFF", font=fit_font(draw, wx_tag, inner_w, 34, 19, bold=True))

    draw.line([(inner_l, 822), (CARD_X_MAX - 32, 822)], fill="#2A395B", width=2)

    out_list = payload.get("out_players_summary") or []
    draw.text((inner_l, 856), "INJURY LOCK & USAGE SHIFT", fill="#FFD166", font=fit_font(draw, "INJURY LOCK & USAGE SHIFT", inner_w, 24, 15, bold=True))
    if out_list:
        names = [str(x).split(" (")[0] for x in out_list[:2]]
        extra = f" (+{len(out_list) - 2})" if len(out_list) > 2 else ""
        inj_tag = f"OUT: {', '.join(names)}{extra}"
        inj_sub = "Injury-adjusted usage & QB recency verified"
        inj_col = "#FF8585"
    else:
        inj_tag = "No Key Skill-Position Out Flags"
        inj_sub = "FanDuel • DraftKings • BetMGM • Caesars"
        inj_col = "#4CE8C8"
    draw.text((inner_l, 912), inj_tag, fill=inj_col, font=fit_font(draw, inj_tag, inner_w, 34, 19, bold=True))
    draw.text((inner_l, 984), inj_sub, fill="#D8E2DC", font=fit_font(draw, inj_sub, inner_w, 25, 16, bold=False))

    # Bottom Hook Pill
    draw.rounded_rectangle([(CARD_X_MIN, 1136), (CARD_X_MAX, 1324)], radius=26, fill="#223154", outline="#00D4AA", width=4)
    b1 = "5 LOCKED SINGLES  •  0.25u COPULA SGP"
    b2 = "40,000 Student-t Draws  •  Pre-Kickoff Lock"
    draw.text((inner_l, 1178), b1, fill="#FFFFFF", font=fit_font(draw, b1, inner_w, 33, 18, bold=True))
    draw.text((inner_l, 1244), b2, fill="#4CE8C8", font=fit_font(draw, b2, inner_w, 26, 16, bold=False))

    _draw_footer(draw, y_pos=1432)
    img.save(out_png)


def render_single_pick_scene(payload: dict, pick: dict, pick_num: int, out_png: Path) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)
    _draw_header_and_progress(draw, payload, pick_num + 1, 7)

    inner_l = CARD_X_MIN + 28
    inner_r = CARD_X_MAX - 28
    inner_w = inner_r - inner_l

    # Main Pick Card (x = 84..960, y = 262..1430)
    draw.rounded_rectangle([(CARD_X_MIN, 262), (CARD_X_MAX, 1430)], radius=26, fill="#1C2541", outline="#00D4AA", width=4)

    # Top row: PICK #N badge + Unit Stake pill
    badge_txt = f"LOCKED SINGLE #{pick_num}"
    draw.text((inner_l, 294), badge_txt, fill="#00D4AA", font=fit_font(draw, badge_txt, 450, 28, 18, bold=True))

    unit_txt = f"{pick['units']:.2f}u STAKE"
    f_unit = fit_font(draw, unit_txt, 260, 28, 18, bold=True)
    ub = draw.textbbox((0, 0), unit_txt, font=f_unit)
    uw = (ub[2] - ub[0]) + 36
    draw.rounded_rectangle([(inner_r - uw, 284), (inner_r, 342)], radius=16, fill="#00D4AA")
    draw.text((inner_r - uw + 18, 296), unit_txt, fill="#0B132B", font=f_unit)

    # Pick Label
    pick_label = str(pick["pick_label"])
    draw.text((inner_l, 372), pick_label, fill="#FFFFFF", font=fit_font(draw, pick_label, inner_w, 46, 24, bold=True))

    # Avg Odds (Official) & Best Book Box
    draw.rounded_rectangle([(inner_l, 464), (inner_r, 594)], radius=18, fill="#111930", outline="#3A506B", width=2)
    avg_str = f"AVG ODDS (GRADED): {_format_odds(int(pick['avg_american_odds']))}"
    best_str = f"BEST BOOK: {pick['best_book']} {_format_odds(int(pick['best_american_odds']))}"
    draw.text((inner_l + 20, 486), avg_str, fill="#FFFFFF", font=fit_font(draw, avg_str, inner_w - 40, 32, 20, bold=True))
    draw.text((inner_l + 20, 536), best_str, fill="#4CE8C8", font=fit_font(draw, best_str, inner_w - 40, 28, 18, bold=True))

    # 3 Metric Tiles: L5, L10, Vs Sim. Def
    tile_gap = 18
    tile_w = (inner_w - 2 * tile_gap) // 3
    tiles = [
        ("L5 HIT RATE", f"{pick['l5_pct']:.0f}%", f"({pick['l5_record']})"),
        ("L10 HIT RATE", f"{pick['l10_pct']:.0f}%", f"({pick['l10_record']})"),
        (f"VS {pick.get('sim_def_tier', 'SIM')} DEF", f"{pick['sim_def_pct']:.0f}%", f"({pick['sim_def_record']})"),
    ]
    for idx, (t_lbl, t_val, t_rec) in enumerate(tiles):
        tx1 = inner_l + idx * (tile_w + tile_gap)
        tx2 = tx1 + tile_w
        draw.rounded_rectangle([(tx1, 626), (tx2, 816)], radius=18, fill="#223154", outline="#3A506B", width=2)
        draw.text((tx1 + 16, 646), t_lbl, fill="#A9BCD0", font=fit_font(draw, t_lbl, tile_w - 32, 20, 13, bold=True))
        draw.text((tx1 + 16, 694), t_val, fill="#FFFFFF", font=fit_font(draw, t_val, tile_w - 32, 46, 26, bold=True))
        draw.text((tx1 + 16, 764), t_rec, fill="#4CE8C8", font=fit_font(draw, t_rec, tile_w - 32, 22, 14, bold=False))

    # 1st-Read / Off-Script / Def Matchup context
    draw.rounded_rectangle([(inner_l, 848), (inner_r, 994)], radius=18, fill="#142240", outline="#2E4570", width=2)
    draw.text((inner_l + 20, 870), "USAGE • FTN CHARTING • DEF MATCHUP", fill="#FFD166", font=fit_font(draw, "USAGE • FTN CHARTING • DEF MATCHUP", inner_w - 40, 22, 14, bold=True))
    ctx = str(pick.get("context_note", ""))
    draw.text((inner_l + 20, 922), ctx, fill="#E6EEF8", font=fit_font(draw, ctx, inner_w - 40, 28, 16, bold=False))

    # Price Trend Open -> Lock
    draw.rounded_rectangle([(inner_l, 1024), (inner_r, 1144)], radius=18, fill="#111930", outline="#3A506B", width=2)
    draw.text((inner_l + 20, 1042), "LINE MOVEMENT (OPEN -> LOCK)", fill="#A9BCD0", font=fit_font(draw, "LINE MOVEMENT (OPEN -> LOCK)", inner_w - 40, 20, 14, bold=True))
    trend = str(pick.get("price_trend", ""))
    draw.text((inner_l + 20, 1084), trend, fill="#FFFFFF", font=fit_font(draw, trend, inner_w - 40, 30, 18, bold=True))

    # Bottom Highlight: Win % + Positive EV or Best-Line Anchor Badge
    ev_val = float(pick["ev_pct"])
    bar_bg = "#103537" if ev_val >= -2.5 else "#3B1826"
    bar_out = "#00D4AA" if ev_val >= -2.5 else "#FF6B6B"
    bar_fg = "#4CE8C8" if ev_val >= -2.5 else "#FF8585"
    draw.rounded_rectangle([(inner_l, 1180), (inner_r, 1388)], radius=20, fill=bar_bg, outline=bar_out, width=3)
    m_pct = float(pick["model_prob"]) * 100.0
    i_pct = float(pick["implied_prob"]) * 100.0
    ev_line = format_pick_value_badge(float(pick["model_prob"]), ev_val, str(pick["best_book"]))
    draw.text((inner_l + 20, 1222), ev_line, fill=bar_fg, font=fit_font(draw, ev_line, inner_w - 40, 38, 20, bold=True))
    if ev_val >= 0.5:
        sub_ev = f"Model {m_pct:.1f}% vs Implied {i_pct:.1f}%  •  Best Book {pick['best_book']}"
    else:
        sub_ev = f"Model {m_pct:.1f}% vs Implied {i_pct:.1f}%  •  Conviction {float(pick.get('conviction_score', 0.0)):.0f}/100"
    draw.text((inner_l + 20, 1300), sub_ev, fill="#E6EEF8", font=fit_font(draw, sub_ev, inner_w - 40, 24, 15, bold=False))

    _draw_footer(draw)
    img.save(out_png)


def render_recap_and_sgp_scene(payload: dict, out_png: Path) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)
    _draw_header_and_progress(draw, payload, 7, 7)

    inner_l = CARD_X_MIN + 26
    inner_r = CARD_X_MAX - 26
    inner_w = inner_r - inner_l

    # 5 Singles Summary Box
    draw.rounded_rectangle([(CARD_X_MIN, 256), (CARD_X_MAX, 760)], radius=22, fill="#1C2541", outline="#3A506B", width=3)
    draw.text((inner_l, 282), "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", fill="#00D4AA", font=fit_font(draw, "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", inner_w, 25, 16, bold=True))
    y_s = 334
    for idx, s in enumerate(payload.get("singles", [])[:5], start=1):
        s_ev = float(s["ev_pct"])
        if s_ev >= 0.5:
            tag = f"{float(s['model_prob']):.0%} Win • +{s_ev:.1f}% EV"
        else:
            tag = f"{float(s['model_prob']):.0%} Win • {s['best_book']}"
        txt = f"#{idx} {s['pick_label']}  •  {s['units']:.2f}u @ {_format_odds(s['avg_american_odds'])} ({tag})"
        draw.text((inner_l, y_s), txt, fill="#FFFFFF", font=fit_font(draw, txt, inner_w, 24, 15, bold=False))
        y_s += 78

    # Optimal SGP Card
    parlay = payload.get("parlay")
    draw.rounded_rectangle([(CARD_X_MIN, 790), (CARD_X_MAX, 1270)], radius=22, fill="#223154", outline="#00D4AA", width=4)
    if parlay:
        hdr = f"{parlay['units']:.2f}u  {parlay['pricing_label'].upper()} ({parlay['leg_count']} LEGS)"
        draw.text((inner_l, 820), hdr, fill="#4CE8C8", font=fit_font(draw, hdr, inner_w, 28, 17, bold=True))
        odds_line = f"Est. Odds {_format_odds(parlay['est_book_american_odds'])}  •  {parlay['haircut_pct']:.0f}% Corr. Haircut"
        draw.text((inner_l, 870), odds_line, fill="#FFFFFF", font=fit_font(draw, odds_line, inner_w, 26, 16, bold=True))
        y_l = 930
        for leg in parlay.get("legs", [])[:5]:
            leg_odds = int(leg.get("book_american_odds", leg["avg_american_odds"]))
            l_txt = f"• {leg['pick_label']} ({_format_odds(leg_odds)})"
            draw.text((inner_l, y_l), l_txt, fill="#D8E2DC", font=fit_font(draw, l_txt, inner_w, 24, 15, bold=False))
            y_l += 54
        sgp_book = str(parlay.get("sgp_book") or parlay.get("pricing_label", "Avg Book").replace(" SGP", ""))
        sgp_badge = format_sgp_value_badge(float(parlay["copula_model_prob"]), float(parlay["est_ev_pct"]), sgp_book)
        ev_sgp = f"40k Student-t(df=5)  |  {sgp_badge}"
        draw.text((inner_l, 1214), ev_sgp, fill="#FFD166", font=fit_font(draw, ev_sgp, inner_w, 23, 14, bold=True))
    else:
        draw.text((inner_l, 960), "No SGP cleared correlation/hit-rate filter tonight.", fill="#A9BCD0", font=fit_font(draw, "No SGP cleared correlation/hit-rate filter tonight.", inner_w, 26, 16, bold=False))

    # Emerald CTA Banner inside safe zone
    draw.rounded_rectangle([(CARD_X_MIN, 1300), (CARD_X_MAX, 1456)], radius=22, fill="#00F5C4", outline="#FFFFFF", width=4)
    cta1 = "FULL 6-TAB EXCEL (.XLSX) + 3-BOOK SGP ENGINE"
    cta2 = "Tap tool link on @dominictheanalyst  •  apify.com/dominic_the_analyst"
    f_c1 = fit_font(draw, cta1, inner_w, 27, 17, bold=True)
    f_c2 = fit_font(draw, cta2, inner_w, 23, 14, bold=True)
    cx = (CARD_X_MIN + CARD_X_MAX) // 2
    b1 = draw.textbbox((0, 0), cta1, font=f_c1)
    b2 = draw.textbbox((0, 0), cta2, font=f_c2)
    draw.text((cx - (b1[2] - b1[0]) // 2, 1330), cta1, fill="#0B132B", font=f_c1)
    draw.text((cx - (b2[2] - b2[0]) // 2, 1384), cta2, fill="#0B132B", font=f_c2)

    _draw_footer(draw)
    img.save(out_png)


def render_primetime_scenes(payload: dict, reports_dir: Path) -> list[Path]:
    paths: list[Path] = []
    p1 = reports_dir / "primetime_scene_1.png"
    render_cover_scene(payload, p1)
    paths.append(p1)

    singles = payload.get("singles", [])[:5]
    for i in range(5):
        out_p = reports_dir / f"primetime_scene_{i + 2}.png"
        if i < len(singles):
            render_single_pick_scene(payload, singles[i], i + 1, out_p)
        else:
            render_cover_scene(payload, out_p)
        paths.append(out_p)

    p7 = reports_dir / "primetime_scene_7.png"
    render_recap_and_sgp_scene(payload, p7)
    paths.append(p7)
    return paths


_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen",
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _int_to_words(n: int) -> str:
    if n < 0:
        return "minus " + _int_to_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + _int_to_words(n % 100))
    if n < 1_000_000:
        return _int_to_words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + _int_to_words(n % 1000))
    return str(n)


def expand_text_for_syllables(text: str) -> str:
    """Expand numbers, decimals, symbols, and sports acronyms to true spoken syllable equivalents."""
    s = str(text or "")
    s = s.replace("+", " plus ").replace("%", " percent ").replace("—", " , ")
    for acro, spoken in (
        ("T.J.", "T J"), ("A.J.", "A J"), ("D.J.", "D J"), ("J.J.", "J J"), ("K.J.", "K J"),
        ("TNF", "T N F"), ("MNF", "M N F"), ("SNF", "S N F"), ("SGP", "S G P"),
        ("EV", "E V"), ("QB", "Q B"), ("L5", "L five"), ("L10", "L ten"),
    ):
        s = re.sub(rf"\b{re.escape(acro)}\b", spoken, s)

    def _repl_num(match: re.Match[str]) -> str:
        raw = match.group(0)
        if "." in raw:
            whole_s, frac_s = raw.split(".", 1)
            whole_w = _int_to_words(int(whole_s))
            frac_w = " ".join(_ONES[int(ch)] for ch in frac_s if ch.isdigit())
            return f"{whole_w} point {frac_w}"
        return _int_to_words(int(raw))

    return re.sub(r"\d+(?:\.\d+)?", _repl_num, s)


def estimate_syllables(text: str) -> int:
    expanded = expand_text_for_syllables(text).lower()
    total = 0
    for tok in re.findall(r"[a-z]+", expanded):
        if len(tok) == 1:
            total += 1
        else:
            groups = re.findall(r"[aeiouy]+", tok)
            cnt = len(groups)
            if tok.endswith("e") and cnt > 1 and not tok.endswith(("le", "ee")):
                cnt -= 1
            total += max(1, cnt)
    # Account for breath pauses on punctuation
    total += len(re.findall(r"[,.;:!?—]", str(text))) * 2
    return max(1, total)


def detect_silence_valleys(
    samples: array,
    rate: int,
    min_ms: int = 140,
    post_speech_pad: float = 0.12,
) -> tuple[list[tuple[float, float, float, float]], float, float]:
    """
    Scan 10ms RMS windows to find all >= min_ms low-RMS silence valleys.
    Snaps each cut_t to the exact midpoint of [start_t, end_t] (~120ms after speech ends
    and ~120ms before the next beat starts on compressed 240ms pauses).
    Returns ([(start_t, end_t, mean_rms, cut_t), ...], p90_rms, speech_end_t).
    """
    frame_len = max(1, int(round(0.010 * rate)))  # 10ms frames
    frame_rms: list[float] = []
    for idx in range(0, len(samples), frame_len):
        chunk = samples[idx : idx + frame_len]
        if not chunk:
            continue
        frame_rms.append(math.sqrt(sum(s * s for s in chunk) / len(chunk)))
    if not frame_rms:
        return [], 1000.0, len(samples) / float(rate)

    voiced = sorted(r for r in frame_rms if r > 150.0)
    p90_rms = voiced[int(0.90 * (len(voiced) - 1))] if voiced else max(frame_rms)
    thresh = max(250.0, 0.06 * p90_rms)

    last_voiced_idx = len(frame_rms) - 1
    while last_voiced_idx > 0 and frame_rms[last_voiced_idx] <= thresh:
        last_voiced_idx -= 1
    speech_end_t = min(len(samples) / float(rate), (last_voiced_idx + 1) * 0.010)

    min_frames = max(1, int(math.ceil(min_ms / 10.0)))
    valleys: list[tuple[float, float, float, float]] = []
    i = 0
    while i < len(frame_rms):
        if frame_rms[i] <= thresh:
            j = i
            while j < len(frame_rms) and frame_rms[j] <= thresh:
                j += 1
            start_t = i * 0.010
            end_t = j * 0.010
            if (j - i) >= min_frames and start_t >= 0.45 and end_t <= speech_end_t + 0.02:
                mean_rms = sum(frame_rms[i:j]) / (j - i)
                cut_t = 0.5 * (start_t + end_t)
                valleys.append((round(start_t, 3), round(end_t, 3), round(mean_rms, 1), round(cut_t, 3)))
            i = j
        else:
            i += 1
    return valleys, p90_rms, speech_end_t


def compute_n_scene_durations(
    segments: list[str],
    wav_path: Path | None,
    n_scenes: int = 7,
    default_duration: float = 30.0,
) -> list[float]:
    """
    Syllable-expanded global dynamic programming alignment over >= 140ms silence valleys,
    snapping each cut to the exact midpoint of its matched low-RMS valley (~120ms after
    speech ends and ~120ms before the next beat starts on 240ms compressed pauses).
    """
    seg_texts = [s.strip() for s in segments[:n_scenes]]
    while len(seg_texts) < n_scenes:
        seg_texts.append("channel")
    weights = [max(1, estimate_syllables(s)) for s in seg_texts]
    total_syl = float(sum(weights))

    if not (wav_path and wav_path.exists()):
        return [round(default_duration * (w / total_syl), 3) for w in weights]

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or TTS_SAMPLE_RATE
        raw = wf.readframes(wf.getnframes())

    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    total_dur = len(samples) / float(rate)

    valleys, p90_rms, speech_end_t = detect_silence_valleys(samples, rate, min_ms=140, post_speech_pad=0.12)
    speech_dur = max(float(n_scenes), min(speech_end_t, total_dur - TRAILING_SILENCE_SEC))

    num_cuts = n_scenes - 1
    targets: list[float] = []
    cum = 0.0
    for i in range(num_cuts):
        cum += weights[i]
        targets.append(speech_dur * (cum / total_syl))

    # Candidate list: real >=140ms silence valleys preferred; fallback only if a target has no valley within +-3.0s
    candidates: list[tuple[float, float, bool]] = [(v[3], v[2], True) for v in valleys]
    win_samples = max(1, int(round(0.025 * rate)))
    step_samples = max(1, win_samples // 2)
    for t in targets:
        if any(abs(c[0] - t) <= 3.0 for c in candidates) and len(candidates) >= num_cuts:
            continue
        lo_i = max(0, int(round(max(0.5, t - 1.8) * rate)))
        hi_i = min(len(samples) - win_samples, int(round(min(speech_dur - 0.5, t + 1.8) * rate)))
        best_t, best_rms = t, float("inf")
        for idx in range(lo_i, max(lo_i + 1, hi_i + 1), step_samples):
            chunk = samples[idx : idx + win_samples]
            rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
            if rms < best_rms:
                best_rms = rms
                best_t = min(speech_dur - 0.3, (idx / float(rate)) + 0.5 * (win_samples / float(rate)))
        candidates.append((round(best_t, 3), round(best_rms, 1), False))

    # Sort and deduplicate candidate timestamps within 50ms (prefer real silence valleys)
    candidates.sort(key=lambda x: x[0])
    dedup: list[tuple[float, float, bool]] = []
    for ct, rms, is_valley in candidates:
        if not dedup or (ct - dedup[-1][0]) >= 0.05:
            dedup.append((ct, rms, is_valley))
        elif (is_valley and not dedup[-1][2]) or (is_valley == dedup[-1][2] and rms < dedup[-1][1]):
            dedup[-1] = (ct, rms, is_valley)
    candidates = dedup

    min_scene = min(1.2, speech_dur / float(n_scenes + 1))
    m_cands = len(candidates)
    if m_cands < num_cuts:
        cuts = targets
    else:
        inf = 1e18
        dp = [[inf] * m_cands for _ in range(num_cuts)]
        parent = [[-1] * m_cands for _ in range(num_cuts)]

        def _cand_cost(t_idx: int, ct: float, rms: float, is_valley: bool) -> float:
            valley_bonus = 0.0 if is_valley else 25.0
            rms_pen = 8.0 * ((rms / max(1.0, p90_rms)) ** 2)
            return ((ct - targets[t_idx]) ** 2) + rms_pen + valley_bonus

        for j, (ct, rms, is_val) in enumerate(candidates):
            if ct >= min_scene and ct <= total_dur - num_cuts * min_scene:
                dp[0][j] = _cand_cost(0, ct, rms, is_val)
        for i in range(1, num_cuts):
            rem = num_cuts - i
            for j, (ct, rms, is_val) in enumerate(candidates):
                if ct > total_dur - rem * min_scene:
                    continue
                step_pen = _cand_cost(i, ct, rms, is_val)
                best_prev = inf
                best_p = -1
                for p in range(j):
                    if ct - candidates[p][0] >= min_scene and dp[i - 1][p] < best_prev:
                        best_prev = dp[i - 1][p]
                        best_p = p
                if best_p >= 0:
                    dp[i][j] = best_prev + step_pen
                    parent[i][j] = best_p

        last_j = min(range(m_cands), key=lambda j: dp[num_cuts - 1][j])
        if dp[num_cuts - 1][last_j] >= inf * 0.5:
            cuts = targets
        else:
            cuts_rev: list[float] = []
            cur = last_j
            for i in range(num_cuts - 1, -1, -1):
                cuts_rev.append(candidates[cur][0])
                cur = parent[i][cur]
            cuts = list(reversed(cuts_rev))

    boundaries = [0.0] + cuts + [round(total_dur, 3)]
    return [round(boundaries[i + 1] - boundaries[i], 3) for i in range(n_scenes)]


def build_n_scene_mp4(
    scene_paths: list[Path],
    segments: list[str],
    wav_path: Path | None,
    mp4_path: Path,
    default_duration: float = 26.0,
) -> list[float]:
    ffmpeg_bin = _resolve_ffmpeg()
    has_audio = bool(wav_path and wav_path.exists())
    durations = compute_n_scene_durations(
        segments, wav_path if has_audio else None, n_scenes=len(scene_paths), default_duration=default_duration
    )
    total_dur = max(1.0, sum(durations))
    fps = 30

    cmd: list[str] = [ffmpeg_bin, "-y"]
    filter_parts: list[str] = []
    concat_inputs: list[str] = []

    for idx, (path, dur) in enumerate(zip(scene_paths, durations)):
        cmd.extend(["-i", str(path.resolve())])
        frames = max(15, int(round(dur * fps)))
        filter_parts.append(
            f"[{idx}:v]scale=1620:2880,"
            f"zoompan=z='1+0.03*min(1,on/{frames})':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps={fps},"
            f"setsar=1[v{idx}]"
        )
        concat_inputs.append(f"[v{idx}]")

    audio_idx = len(scene_paths)
    if has_audio and wav_path:
        cmd.extend(["-i", str(wav_path.resolve())])
    else:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])

    n_scenes = len(scene_paths)
    filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_scenes}:v=1:a=0[vcat]")
    filter_parts.append(f"color=c=0x1C2541:s=1080x18:r={fps}[track]")
    filter_parts.append(f"color=c=0x00D4AA:s=1080x18:r={fps}[bar]")
    filter_parts.append("[vcat][track]overlay=x=0:y=0:shortest=1[vtr]")
    filter_parts.append(
        f"[vtr][bar]overlay=x='-1080+1080*min(1,t/{total_dur:.3f})':y=0:shortest=1,format=yuv420p[vout]"
    )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            f"{audio_idx}:a",
            "-t",
            f"{total_dur:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-r",
            str(fps),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            str(mp4_path),
        ]
    )
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return durations


def upload_primetime_youtube(mp4_path: Path, payload: dict) -> str | None:
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[Skip] YouTube secrets not set; skipping upload.")
        return None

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

    matchup = payload.get("matchup_nicknames") or payload.get("matchup", "NFL Primetime")
    title = build_youtube_short_title(payload)
    metadata = {
        "snippet": {
            "title": title,
            "description": (
                f"Locked pre-kickoff 5 Singles + 40,000-draw Student-t Copula SGP for {matchup}.\n"
                "Paper-tracked model units for educational analytics.\n\n"
                "Primetime Player Props Hit Rate, FTN Usage & SGP Picks API (Zero-Key + Dark-Mode Bet Card):\n"
                "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks\n\n"
                "Full-Slate 6-Tab Excel (.xlsx) 3-Book Odds EV & Weather Simulator:\n"
                "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator"
            ),
            "tags": ["NFL betting", "NFL props", "Same Game Parlay", "sports betting model", "Shorts"],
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
    print(f"[Uploaded YouTube Short] https://youtube.com/shorts/{vid}")
    ensure_playlist_and_add_video(access_token, vid, playlist_title=PLAYLIST_TITLE)
    return vid


def apply_tempo_to_pcm(pcm_bytes: bytes, tempo: float = 1.14, sample_rate: int = TTS_SAMPLE_RATE) -> bytes:
    """Apply pitch-preserving ffmpeg atempo filter to raw 16-bit mono PCM before cleaning/sync."""
    if abs(tempo - 1.0) < 1e-4 or not pcm_bytes:
        return pcm_bytes
    ffmpeg_bin = _resolve_ffmpeg()
    with tempfile.TemporaryDirectory() as tmpdir:
        in_wav = Path(tmpdir) / "raw.wav"
        out_wav = Path(tmpdir) / "tempo.wav"
        with wave.open(str(in_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)])
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-i", str(in_wav),
                "-af", f"atempo={tempo:.4f}",
                "-ar", str(sample_rate),
                "-ac", "1",
                "-c:a", "pcm_s16le",
                str(out_wav),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with wave.open(str(out_wav), "rb") as wf:
            return wf.readframes(wf.getnframes())


def synthesize_primetime_tts(narration: str, wav_path: Path, tempo: float = 1.14) -> bool:
    """Synthesize Charon TTS, apply pitch-preserving 1.14x tempo, clean PCM, and write WAV."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return False
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.8-flash-tts:generateContent?key={api_key}"
    )
    body = {
        "contents": [{"parts": [{"text": narration}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}},
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        b64_pcm = data["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
        raw_pcm = base64.b64decode(b64_pcm)
        sped_pcm = apply_tempo_to_pcm(raw_pcm, tempo=tempo, sample_rate=TTS_SAMPLE_RATE)
        cleaned_pcm = clean_pcm_audio(sped_pcm, sample_rate=TTS_SAMPLE_RATE)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TTS_SAMPLE_RATE)
            wf.writeframes(cleaned_pcm)
        return True
    except Exception as exc:
        print(f"[Info] Free-tier TTS skipped ({exc}); building clean silent Short MP4.")
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run-video", action="store_true")
    parser.add_argument("--payload", default="", help="Optional custom payload path")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    reports_dir = repo_root / "reports"
    payload_path = Path(args.payload) if args.payload else (reports_dir / "primetime_short_payload.json")
    if not payload_path.exists():
        print("[Skip] No primetime_short_payload.json found.")
        return 0

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    if payload.get("skip_short_upload"):
        print(f"[Skip] {payload.get('skip_reason', 'skip_short_upload=true')}")
        return 0

    scene_paths = render_primetime_scenes(payload, reports_dir)
    wav_path = reports_dir / "latest_primetime_audio.wav"
    mp4_path = reports_dir / "latest_primetime_short.mp4"
    segments = payload.get("narration_segments") or [payload.get("narration", "")]
    has_tts = False if args.dry_run_video else synthesize_primetime_tts(payload["narration"], wav_path, tempo=1.14)

    durations = build_n_scene_mp4(
        scene_paths, segments, wav_path if has_tts else None, mp4_path, default_duration=26.0
    )
    print(f"[OK] Rendered 7-scene Primetime Short: {mp4_path} ({mp4_path.stat().st_size:,} bytes, durations={durations})")
    if not args.dry_run_video:
        upload_primetime_youtube(mp4_path, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
