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
from primetime_picks_engine import (
    hook_entity_label,
    select_primetime_hook_pick,
    spotlight_slot_label,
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
    TRAILING_SILENCE_SEC,
    TTS_SAMPLE_RATE,
    USER_AGENT,
    _draw_text_in_safe_bounds,
    _resolve_ffmpeg,
    apply_tempo_to_pcm,
    clean_pcm_audio,
    compute_n_scene_durations,
    detect_silence_valleys,
    ensure_playlist_and_add_video,
    estimate_syllables,
    expand_text_for_syllables,
    fit_font,
    tts_pronunciation_text,
)

FOOTER_DISCLAIMER = "Paper-tracked model units for educational analytics"
CARD_X_MIN = SAFE_X_MIN  # 72
CARD_X_MAX = SAFE_X_MAX  # 888
CARD_WIDTH = SAFE_WIDTH  # 816 px strictly clear of 192px right engagement column
CARD_Y_MIN = SAFE_Y_MIN  # 210
CARD_Y_MAX = SAFE_Y_MAX  # 1400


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
    draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")
    prog = float(step_idx) / float(max(1, total_steps))
    fill_x = max(1, min(SHORTS_WIDTH, int(round(SHORTS_WIDTH * prog))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    week = payload.get("week")
    reason = str(payload.get("spotlight_reason", "PRIMETIME QUANT")).upper()
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} {reason}" if week else f"DOMINIC THE ANALYST  •  {reason}"
    f_badge = fit_font(draw, eyebrow, CARD_WIDTH, 22, 14, bold=True)
    _draw_text_in_safe_bounds(draw, CARD_X_MIN, 212, eyebrow, "#00D4AA", f_badge)

    matchup = str(payload.get("matchup_nicknames") or payload.get("matchup", "NFL SPOTLIGHT"))
    f_title = fit_font(draw, matchup, CARD_WIDTH, 40, 24, bold=True)
    _draw_text_in_safe_bounds(draw, CARD_X_MIN, 242, matchup, "#FFFFFF", f_title)

    sub = f"Scene {step_idx} of {total_steps}  •  3-Stage Snapshot + 40k Student-t Copula"
    f_sub = fit_font(draw, sub, CARD_WIDTH, 20, 13, bold=False)
    _draw_text_in_safe_bounds(draw, CARD_X_MIN, 292, sub, "#A9BCD0", f_sub)
    draw.line([(CARD_X_MIN, 326), (CARD_X_MAX, 326)], fill="#243456", width=2)


def _draw_footer(draw: ImageDraw.ImageDraw, y_pos: int = 1378) -> tuple[int, int, int, int]:
    f_foot = fit_font(draw, FOOTER_DISCLAIMER, CARD_WIDTH, 16, 12, bold=False)
    bbox = draw.textbbox((0, 0), FOOTER_DISCLAIMER, font=f_foot)
    cx = (CARD_X_MIN + CARD_X_MAX) // 2
    return _draw_text_in_safe_bounds(
        draw, cx - (bbox[2] - bbox[0]) // 2, y_pos, FOOTER_DISCLAIMER, "#7A8AA6", f_foot, min_y=CARD_Y_MIN, max_y=CARD_Y_MAX
    )


def build_youtube_short_title(payload: dict) -> str:
    away_nick = team_nickname(str(payload.get("away_team", "")))
    home_nick = team_nickname(str(payload.get("home_team", "")))
    slot_label = str(payload.get("slot_label") or spotlight_slot_label(str(payload.get("spotlight_reason", ""))))
    return f"{away_nick} vs {home_nick} {slot_label}: Top 5 +EV Props & Parlay #NFLBetting #Shorts"[:100]


def render_cover_scene(payload: dict, out_png: Path) -> dict[str, tuple[int, int, int, int]]:
    """
    Render Primetime Scene 1 (0.0s-1.5s) highlighting the highest-contrast verified +EV edge
    strictly inside YouTube Shorts safe bounds (x=72..888, y=210..1400).
    Returns exact bounding boxes for automated safe-zone tests.
    """
    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")

    bounds: dict[str, tuple[int, int, int, int]] = {}
    inner_l = CARD_X_MIN + 26
    inner_r = CARD_X_MAX - 26
    inner_w = inner_r - inner_l
    cx = (CARD_X_MIN + CARD_X_MAX) // 2

    week = payload.get("week")
    slot_label = str(payload.get("slot_label") or spotlight_slot_label(str(payload.get("spotlight_reason", ""))))
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} {slot_label.upper()}" if week else f"DOMINIC THE ANALYST  •  {slot_label.upper()}"
    f_eye = fit_font(draw, eyebrow, CARD_WIDTH, 24, 15, bold=True)
    bounds["eyebrow"] = _draw_text_in_safe_bounds(draw, CARD_X_MIN, 212, eyebrow, "#00D4AA", f_eye)

    away_nick = team_nickname(str(payload.get("away_team", ""))).upper()
    home_nick = team_nickname(str(payload.get("home_team", ""))).upper()
    q_count = payload.get("quote_count")
    hook_pick = select_primetime_hook_pick(payload)

    # Hero Anomaly Callout Box (x=72..888, y=248..608; hero text y>=268 >= 220)
    hero_box = (CARD_X_MIN, 248, CARD_X_MAX, 608)
    draw.rounded_rectangle([(hero_box[0], hero_box[1]), (hero_box[2], hero_box[3])], radius=24, fill="#103537", outline="#00F5C4", width=5)
    bounds["hero_box"] = hero_box

    if hook_pick:
        ev_val = float(hook_pick.get("ev_pct", 0.0))
        win_pct = float(hook_pick.get("model_prob", 0.5)) * 100.0
        best_book = str(hook_pick.get("best_book", "Best Book"))
        best_odds = int(hook_pick.get("best_american_odds", -110))
        l10_rec = str(hook_pick.get("l10_record", ""))
        if ev_val >= 0.5:
            primary_stat = f"+{ev_val:.1f}% EDGE"
            sub_pill_txt = f"BOOKS MISSED IT  •  {best_book} {_format_odds(best_odds)}  •  L10 {l10_rec}"
        else:
            primary_stat = f"{win_pct:.0f}% WIN MODEL"
            sub_pill_txt = f"TOP CONVICTION  •  {best_book} {_format_odds(best_odds)}  •  L10 {l10_rec}"
        pick_line = str(hook_pick.get("pick_label") or hook_entity_label(hook_pick, payload)).upper()
    else:
        primary_stat = "TOP 5 +EV PROPS"
        pick_line = f"{away_nick} vs {home_nick}"
        sub_pill_txt = f"4-BOOK LIVE ODDS SCANNED  •  {slot_label.upper()}"

    f_stat = fit_font(draw, primary_stat, inner_w, 86, 44, bold=True)
    bounds["primary_stat"] = _draw_text_in_safe_bounds(draw, inner_l, 268, primary_stat, "#00F5C4", f_stat, min_y=220, max_y=600)

    f_pick = fit_font(draw, pick_line, inner_w, 36, 20, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 372, pick_line, "#FFFFFF", f_pick, min_y=220, max_y=600)

    pill_box = (inner_l, 434, inner_r, 508)
    draw.rounded_rectangle([(pill_box[0], pill_box[1]), (pill_box[2], pill_box[3])], radius=16, fill="#0B2427", outline="#FFD166", width=3)
    bounds["signal_pill"] = pill_box
    f_pill = fit_font(draw, sub_pill_txt, inner_w - 28, 25, 14, bold=True)
    pb = draw.textbbox((0, 0), sub_pill_txt, font=f_pill)
    py = pill_box[1] + max(6, ((pill_box[3] - pill_box[1]) - (pb[3] - pb[1])) // 2 - pb[1])
    _draw_text_in_safe_bounds(draw, cx - (pb[2] - pb[0]) // 2, py, sub_pill_txt, "#FFD166", f_pill, min_y=pill_box[1], max_y=pill_box[3])

    matchup_strip = (
        f"{away_nick} vs {home_nick}  •  {slot_label.upper()}  •  {int(q_count)} Lines Scanned"
        if q_count
        else f"{away_nick} vs {home_nick}  •  {slot_label.upper()}  •  4-Book Lock"
    )
    f_ms = fit_font(draw, matchup_strip, inner_w, 23, 14, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 536, matchup_strip, "#D8E2DC", f_ms, min_y=220, max_y=600)

    # Kickoff Weather & Key Injury Tag Card (x=72..888, y=636..976)
    wx_box = (CARD_X_MIN, 636, CARD_X_MAX, 976)
    wx = payload.get("weather", {})
    draw.rounded_rectangle([(wx_box[0], wx_box[1]), (wx_box[2], wx_box[3])], radius=24, fill="#1C2541", outline="#3A506B", width=3)
    bounds["weather_card"] = wx_box

    venue = str(wx.get("venue", "Stadium"))
    v_hdr = f"KICKOFF: {venue.upper()}"
    _draw_text_in_safe_bounds(draw, inner_l, 662, v_hdr, "#A9BCD0", fit_font(draw, v_hdr, inner_w, 22, 14, bold=True))

    if wx.get("is_indoor"):
        wx_tag = "Indoor Dome  •  0 mph Wind  •  0.0 pt Drag"
    else:
        wind_adj = float(wx.get("wind_adj_pts", 0.0))
        adj_str = f"{wind_adj:+.2f} pt Wind Adj" if wind_adj < 0 else "0.0 pt Wind Drag"
        wx_tag = f"{wx.get('wind_mph', 0):.0f} mph Wind  •  {wx.get('temp_f', 45)}°F  •  {adj_str}"
    _draw_text_in_safe_bounds(draw, inner_l, 704, wx_tag, "#FFFFFF", fit_font(draw, wx_tag, inner_w, 30, 17, bold=True))

    draw.line([(inner_l, 774), (inner_r, 774)], fill="#2A395B", width=2)

    out_list = payload.get("out_players_summary") or []
    _draw_text_in_safe_bounds(draw, inner_l, 796, "INJURY LOCK & USAGE SHIFT", "#FFD166", fit_font(draw, "INJURY LOCK & USAGE SHIFT", inner_w, 22, 14, bold=True))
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
    _draw_text_in_safe_bounds(draw, inner_l, 838, inj_tag, inj_col, fit_font(draw, inj_tag, inner_w, 30, 17, bold=True))
    _draw_text_in_safe_bounds(draw, inner_l, 898, inj_sub, "#D8E2DC", fit_font(draw, inj_sub, inner_w, 23, 15, bold=False))

    # Breakdown Preview Card (x=72..888, y=1004..1208)
    bd_box = (CARD_X_MIN, 1004, CARD_X_MAX, 1208)
    draw.rounded_rectangle([(bd_box[0], bd_box[1]), (bd_box[2], bd_box[3])], radius=24, fill="#223154", outline="#00D4AA", width=4)
    bounds["breakdown_card"] = bd_box
    b1 = "5 LOCKED SINGLES  •  0.25u COPULA SGP"
    b2 = "Full Quant Breakdown  •  40,000 Student-t Draws"
    _draw_text_in_safe_bounds(draw, inner_l, 1044, b1, "#FFFFFF", fit_font(draw, b1, inner_w, 30, 17, bold=True))
    _draw_text_in_safe_bounds(draw, inner_l, 1106, b2, "#4CE8C8", fit_font(draw, b2, inner_w, 24, 15, bold=False))

    # Funnel CTA Strip (x=72..888, y=1236..1362 <= 1380)
    cta_box = (CARD_X_MIN, 1236, CARD_X_MAX, 1362)
    draw.rounded_rectangle([(cta_box[0], cta_box[1]), (cta_box[2], cta_box[3])], radius=20, fill="#00D4AA", outline="#00F5C4", width=3)
    bounds["cta_banner"] = cta_box
    c1 = "TAP RELATED VIDEO BELOW FOR FREE MODELS"
    c2 = "Or Channel Profile Link  •  @dominictheanalyst"
    fc1 = fit_font(draw, c1, inner_w, 25, 16, bold=True)
    fc2 = fit_font(draw, c2, inner_w, 22, 14, bold=True)
    cb1 = draw.textbbox((0, 0), c1, font=fc1)
    cb2 = draw.textbbox((0, 0), c2, font=fc2)
    _draw_text_in_safe_bounds(draw, cx - (cb1[2] - cb1[0]) // 2, 1260, c1, "#0B132B", fc1, min_y=cta_box[1], max_y=cta_box[3])
    _draw_text_in_safe_bounds(draw, cx - (cb2[2] - cb2[0]) // 2, 1308, c2, "#0B132B", fc2, min_y=cta_box[1], max_y=cta_box[3])

    bounds["footer"] = _draw_footer(draw, y_pos=1378)
    img.save(out_png)
    return bounds


def render_single_pick_scene(payload: dict, pick: dict, pick_num: int, out_png: Path) -> None:
    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)
    _draw_header_and_progress(draw, payload, pick_num + 1, 7)

    inner_l = CARD_X_MIN + 26
    inner_r = CARD_X_MAX - 26
    inner_w = inner_r - inner_l

    # Main Pick Card (x = 72..888, y = 344..1366)
    draw.rounded_rectangle([(CARD_X_MIN, 344), (CARD_X_MAX, 1366)], radius=24, fill="#1C2541", outline="#00D4AA", width=4)

    # Top row: PICK #N badge + Unit Stake pill
    badge_txt = f"LOCKED SINGLE #{pick_num}"
    draw.text((inner_l, 372), badge_txt, fill="#00D4AA", font=fit_font(draw, badge_txt, 420, 26, 16, bold=True))

    unit_txt = f"{pick['units']:.2f}u STAKE"
    f_unit = fit_font(draw, unit_txt, 240, 24, 16, bold=True)
    ub = draw.textbbox((0, 0), unit_txt, font=f_unit)
    uw = (ub[2] - ub[0]) + 32
    draw.rounded_rectangle([(inner_r - uw, 364), (inner_r, 418)], radius=14, fill="#00D4AA")
    draw.text((inner_r - uw + 16, 374), unit_txt, fill="#0B132B", font=f_unit)

    # Pick Label
    pick_label = str(pick["pick_label"])
    draw.text((inner_l, 440), pick_label, fill="#FFFFFF", font=fit_font(draw, pick_label, inner_w, 40, 22, bold=True))

    # Avg Odds (Official) & Best Book Box
    draw.rounded_rectangle([(inner_l, 512), (inner_r, 624)], radius=16, fill="#111930", outline="#3A506B", width=2)
    avg_str = f"AVG ODDS (GRADED): {_format_odds(int(pick['avg_american_odds']))}"
    best_str = f"BEST BOOK: {pick['best_book']} {_format_odds(int(pick['best_american_odds']))}"
    draw.text((inner_l + 18, 530), avg_str, fill="#FFFFFF", font=fit_font(draw, avg_str, inner_w - 36, 28, 18, bold=True))
    draw.text((inner_l + 18, 574), best_str, fill="#4CE8C8", font=fit_font(draw, best_str, inner_w - 36, 25, 16, bold=True))

    # 3 Metric Tiles: L5, L10, Vs Sim. Def
    tile_gap = 16
    tile_w = (inner_w - 2 * tile_gap) // 3
    tiles = [
        ("L5 HIT RATE", f"{pick['l5_pct']:.0f}%", f"({pick['l5_record']})"),
        ("L10 HIT RATE", f"{pick['l10_pct']:.0f}%", f"({pick['l10_record']})"),
        (f"VS {pick.get('sim_def_tier', 'SIM')} DEF", f"{pick['sim_def_pct']:.0f}%", f"({pick['sim_def_record']})"),
    ]
    for idx, (t_lbl, t_val, t_rec) in enumerate(tiles):
        tx1 = inner_l + idx * (tile_w + tile_gap)
        tx2 = tx1 + tile_w
        draw.rounded_rectangle([(tx1, 648), (tx2, 814)], radius=16, fill="#223154", outline="#3A506B", width=2)
        draw.text((tx1 + 14, 664), t_lbl, fill="#A9BCD0", font=fit_font(draw, t_lbl, tile_w - 28, 18, 12, bold=True))
        draw.text((tx1 + 14, 706), t_val, fill="#FFFFFF", font=fit_font(draw, t_val, tile_w - 28, 42, 24, bold=True))
        draw.text((tx1 + 14, 768), t_rec, fill="#4CE8C8", font=fit_font(draw, t_rec, tile_w - 28, 20, 13, bold=False))

    # 1st-Read / Off-Script / Def Matchup context
    draw.rounded_rectangle([(inner_l, 838), (inner_r, 966)], radius=16, fill="#142240", outline="#2E4570", width=2)
    draw.text((inner_l + 18, 856), "USAGE • FTN CHARTING • DEF MATCHUP", fill="#FFD166", font=fit_font(draw, "USAGE • FTN CHARTING • DEF MATCHUP", inner_w - 36, 20, 13, bold=True))
    ctx = str(pick.get("context_note", ""))
    draw.text((inner_l + 18, 902), ctx, fill="#E6EEF8", font=fit_font(draw, ctx, inner_w - 36, 25, 15, bold=False))

    # Price Trend Open -> Lock
    draw.rounded_rectangle([(inner_l, 988), (inner_r, 1096)], radius=16, fill="#111930", outline="#3A506B", width=2)
    draw.text((inner_l + 18, 1004), "LINE MOVEMENT (OPEN -> LOCK)", fill="#A9BCD0", font=fit_font(draw, "LINE MOVEMENT (OPEN -> LOCK)", inner_w - 36, 18, 13, bold=True))
    trend = str(pick.get("price_trend", ""))
    draw.text((inner_l + 18, 1042), trend, fill="#FFFFFF", font=fit_font(draw, trend, inner_w - 36, 26, 16, bold=True))

    # Bottom Highlight: Win % + Positive EV or Best-Line Anchor Badge
    ev_val = float(pick["ev_pct"])
    bar_bg = "#103537" if ev_val >= -2.5 else "#3B1826"
    bar_out = "#00D4AA" if ev_val >= -2.5 else "#FF6B6B"
    bar_fg = "#4CE8C8" if ev_val >= -2.5 else "#FF8585"
    draw.rounded_rectangle([(inner_l, 1120), (inner_r, 1336)], radius=18, fill=bar_bg, outline=bar_out, width=3)
    m_pct = float(pick["model_prob"]) * 100.0
    i_pct = float(pick["implied_prob"]) * 100.0
    ev_line = format_pick_value_badge(float(pick["model_prob"]), ev_val, str(pick["best_book"]))
    draw.text((inner_l + 18, 1162), ev_line, fill=bar_fg, font=fit_font(draw, ev_line, inner_w - 36, 36, 20, bold=True))
    if ev_val >= 0.5:
        sub_ev = f"Model {m_pct:.1f}% vs Implied {i_pct:.1f}%  •  Best Book {pick['best_book']}"
    else:
        sub_ev = f"Model {m_pct:.1f}% vs Implied {i_pct:.1f}%  •  Conviction {float(pick.get('conviction_score', 0.0)):.0f}/100"
    draw.text((inner_l + 18, 1244), sub_ev, fill="#E6EEF8", font=fit_font(draw, sub_ev, inner_w - 36, 22, 14, bold=False))

    _draw_footer(draw, y_pos=1378)
    img.save(out_png)


def render_recap_and_sgp_scene(payload: dict, out_png: Path) -> None:
    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)
    _draw_header_and_progress(draw, payload, 7, 7)

    inner_l = CARD_X_MIN + 24
    inner_r = CARD_X_MAX - 24
    inner_w = inner_r - inner_l

    # 5 Singles Summary Box (y = 340..760)
    draw.rounded_rectangle([(CARD_X_MIN, 340), (CARD_X_MAX, 760)], radius=20, fill="#1C2541", outline="#3A506B", width=3)
    draw.text((inner_l, 360), "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", fill="#00D4AA", font=fit_font(draw, "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", inner_w, 23, 15, bold=True))
    y_s = 404
    for idx, s in enumerate(payload.get("singles", [])[:5], start=1):
        s_ev = float(s["ev_pct"])
        if s_ev >= 0.5:
            tag = f"{float(s['model_prob']):.0%} Win • +{s_ev:.1f}% EV"
        else:
            tag = f"{float(s['model_prob']):.0%} Win • {s['best_book']}"
        txt = f"#{idx} {s['pick_label']}  •  {s['units']:.2f}u @ {_format_odds(s['avg_american_odds'])} ({tag})"
        draw.text((inner_l, y_s), txt, fill="#FFFFFF", font=fit_font(draw, txt, inner_w, 22, 14, bold=False))
        y_s += 68

    # Optimal SGP Card (y = 782..1222)
    parlay = payload.get("parlay")
    draw.rounded_rectangle([(CARD_X_MIN, 782), (CARD_X_MAX, 1222)], radius=20, fill="#223154", outline="#00D4AA", width=4)
    if parlay:
        hdr = f"{parlay['units']:.2f}u  {parlay['pricing_label'].upper()} ({parlay['leg_count']} LEGS)"
        draw.text((inner_l, 804), hdr, fill="#4CE8C8", font=fit_font(draw, hdr, inner_w, 26, 16, bold=True))
        odds_line = f"Est. Odds {_format_odds(parlay['est_book_american_odds'])}  •  {parlay['haircut_pct']:.0f}% Corr. Haircut"
        draw.text((inner_l, 848), odds_line, fill="#FFFFFF", font=fit_font(draw, odds_line, inner_w, 24, 15, bold=True))
        y_l = 898
        for leg in parlay.get("legs", [])[:5]:
            leg_odds = int(leg.get("book_american_odds", leg["avg_american_odds"]))
            l_txt = f"• {leg['pick_label']} ({_format_odds(leg_odds)})"
            draw.text((inner_l, y_l), l_txt, fill="#D8E2DC", font=fit_font(draw, l_txt, inner_w, 22, 14, bold=False))
            y_l += 50
        sgp_book = str(parlay.get("sgp_book") or parlay.get("pricing_label", "Avg Book").replace(" SGP", ""))
        sgp_badge = format_sgp_value_badge(float(parlay["copula_model_prob"]), float(parlay["est_ev_pct"]), sgp_book)
        ev_sgp = f"40k Student-t(df=5)  |  {sgp_badge}"
        draw.text((inner_l, 1168), ev_sgp, fill="#FFD166", font=fit_font(draw, ev_sgp, inner_w, 22, 14, bold=True))
    else:
        draw.text((inner_l, 960), "No SGP cleared correlation/hit-rate filter tonight.", fill="#A9BCD0", font=fit_font(draw, "No SGP cleared correlation/hit-rate filter tonight.", inner_w, 24, 15, bold=False))

    # Emerald CTA Banner strictly inside safe zone (y = 1244..1370 <= 1380)
    draw.rounded_rectangle([(CARD_X_MIN, 1244), (CARD_X_MAX, 1370)], radius=20, fill="#00F5C4", outline="#FFFFFF", width=4)
    cta1 = "TAP RELATED VIDEO BELOW FOR FREE MODELS"
    cta2 = "Or Channel Profile Link  •  @dominictheanalyst"
    f_c1 = fit_font(draw, cta1, inner_w, 25, 16, bold=True)
    f_c2 = fit_font(draw, cta2, inner_w, 22, 14, bold=True)
    cx = (CARD_X_MIN + CARD_X_MAX) // 2
    b1 = draw.textbbox((0, 0), cta1, font=f_c1)
    b2 = draw.textbbox((0, 0), cta2, font=f_c2)
    draw.text((cx - (b1[2] - b1[0]) // 2, 1268), cta1, fill="#0B132B", font=f_c1)
    draw.text((cx - (b2[2] - b2[0]) // 2, 1316), cta2, fill="#0B132B", font=f_c2)

    _draw_footer(draw, y_pos=1378)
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


def synthesize_primetime_tts(narration: str, wav_path: Path, tempo: float = 1.14) -> bool:
    """Synthesize Charon TTS, apply pitch-preserving 1.14x tempo, clean PCM, and write WAV."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return False
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.8-flash-tts:generateContent?key={api_key}"
    )
    spoken = tts_pronunciation_text(narration)
    body = {
        "contents": [{"parts": [{"text": spoken}]}],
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
