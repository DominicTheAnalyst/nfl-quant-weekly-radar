#!/usr/bin/env python3
"""
Renders a 1080x1920 vertical YouTube Short MP4 from reports/short_payload.json
using Pillow + ffmpeg, synthesizes free-tier Gemini 3.8 Flash TTS audio with
pure-Python PCM cleaning and exact 4-beat breath-pause synchronization,
and uploads to YouTube Data API v3 when YOUTUBE_REFRESH_TOKEN is configured.

Guaranteed $0.00 runtime cost on public GitHub Actions + unbilled AI Studio Free Tier.
"""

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
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

from PIL import Image, ImageDraw, ImageFont

USER_AGENT = "DominicTheAnalyst-ShortsPipeline/2.3"
PLAYLIST_TITLE = "Applied Quant Lab: NFL Weather & EV"
SHORTS_WIDTH = 1080
SHORTS_HEIGHT = 1920
SAFE_X_MIN = 72
SAFE_X_MAX = 888  # Full 192px right clearance for Shorts engagement column
SAFE_WIDTH = SAFE_X_MAX - SAFE_X_MIN  # 816 px
SAFE_Y_MIN = 210  # Clear of mobile Shorts top search/header UI
SAFE_Y_MAX = 1400  # Clear of bottom Related Video chip + title/caption bar
SAFE_CTA_Y_MAX = 1380  # Closing CTA banner must end <= 1380
SHORTS_BG_HEX = "#0B132B"
SHORTS_BG_RGB = (11, 19, 43)
TTS_SAMPLE_RATE = 24000
TRAILING_SILENCE_SEC = 0.20


def _resolve_ffmpeg() -> str:
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        return ffmpeg_bin
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise FileNotFoundError("ffmpeg executable not found on PATH or via imageio_ffmpeg") from exc


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    bold: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for size in range(start_size, min_size - 1, -1):
        font = load_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
    return load_font(min_size, bold=bold)


def _pill_colors(signal: str, wind_mph: float, is_dimmed: bool) -> tuple[str, str, str]:
    """Return (pill_bg, pill_outline, text_color) for a verdict pill."""
    if is_dimmed:
        return "#16203A", "#2A395B", "#6F81A0"
    if wind_mph >= 15.0 or signal.startswith("UNDER LEAN"):
        return "#3B1826", "#FF6B6B", "#FF8585"
    if wind_mph > 12.0 or signal.startswith("SLIGHT UNDER"):
        return "#382D16", "#FFD166", "#FFD166"
    if "COLD MYTH" in signal:
        return "#142E47", "#5BC0EB", "#7ED0F2"
    return "#103537", "#00D4AA", "#4CE8C8"


def _draw_text_in_safe_bounds(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    fill: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    min_y: int = SAFE_Y_MIN,
    max_y: int = SAFE_Y_MAX,
) -> tuple[int, int, int, int]:
    """Draw text ensuring its rendered bounding box stays strictly within [min_y, max_y]."""
    bx1, by1, bx2, by2 = draw.textbbox((x, y), text, font=font)
    dy = 0
    if by1 < min_y:
        dy += min_y - by1
    if by2 + dy > max_y:
        dy -= (by2 + dy) - max_y
    adj_y = y + dy
    draw.text((x, adj_y), text, fill=fill, font=font)
    b = draw.textbbox((x, adj_y), text, font=font)
    return (int(b[0]), int(b[1]), int(b[2]), int(b[3]))


def render_weather_hook_scene(payload: dict, out_png: Path) -> dict[str, tuple[int, int, int, int]]:
    """
    Render Scene 1 (0.0s-1.5s) as a high-contrast numeric anomaly Hero Card
    strictly inside YouTube Shorts safe bounds (x=72..888, y=210..1400).
    Returns exact bounding boxes for automated safe-zone verification.
    """
    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)

    # Top progress bar (strictly y=0..18, above y=24)
    draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")
    draw.rectangle([(0, 0), (int(round(SHORTS_WIDTH * 0.25)), 18)], fill="#00D4AA")

    bounds: dict[str, tuple[int, int, int, int]] = {}
    inner_l = SAFE_X_MIN + 26
    inner_r = SAFE_X_MAX - 26
    inner_w = inner_r - inner_l  # 764 px
    center_x = (SAFE_X_MIN + SAFE_X_MAX) // 2

    week = payload.get("week")
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} NFL WEATHER" if week else "DOMINIC THE ANALYST  •  NFL WEATHER"
    f_eye = fit_font(draw, eyebrow, SAFE_WIDTH, 24, 15, bold=True)
    bounds["eyebrow"] = _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 212, eyebrow, "#00D4AA", f_eye)

    games = payload.get("top_games") or []
    g0 = games[0] if games else {
        "matchup": "NFL SLATE",
        "matchup_nicknames": "NFL SLATE",
        "home_team": "NFL",
        "city": "Stadium",
        "venue": "Outdoor Stadium",
        "wind_mph": 0.0,
        "temp_f": 50,
        "wind_adj_pts": 0.0,
        "forecast": "Clear",
        "signal": "CLEAN AIR • No Weather Penalty (0.0 pt)",
    }
    wind_mph = float(g0.get("wind_mph", 0.0))
    temp_f = int(g0.get("temp_f", 50))
    adj = float(g0.get("wind_adj_pts", 0.0))
    city = str(g0.get("city") or g0.get("home_team") or "NFL").strip()

    if wind_mph >= 15.0:
        hero_bg, hero_out, stat_col = "#3B1826", "#FF6B6B", "#FF6B6B"
        pill_bg, pill_out, pill_col = "#24101C", "#FFD166", "#FFD166"
        primary_stat = f"{wind_mph:.0f} MPH WIND"
        city_line = f"IN {city.upper()}"
        pill_txt = f"62.7% UNDER SIGNAL  •  {adj:+.2f} PTS"
    elif wind_mph > 12.0:
        hero_bg, hero_out, stat_col = "#382D16", "#FFD166", "#FFD166"
        pill_bg, pill_out, pill_col = "#241D0E", "#FFD166", "#FFE399"
        primary_stat = f"{wind_mph:.0f} MPH WIND"
        city_line = f"IN {city.upper()}"
        pill_txt = f"ABOVE 12 MPH THRESHOLD  •  {adj:+.2f} PTS"
    elif not g0.get("is_indoor") and temp_f <= 38:
        hero_bg, hero_out, stat_col = "#142E47", "#5BC0EB", "#7ED0F2"
        pill_bg, pill_out, pill_col = "#0E2034", "#5BC0EB", "#B9E6FA"
        primary_stat = f"{temp_f}°F COLD MYTH"
        city_line = f"IN {city.upper()} ({wind_mph:.0f} MPH)"
        pill_txt = "0.0 PT WEATHER DRAG  •  CALM AIR"
    else:
        hero_bg, hero_out, stat_col = "#103537", "#00D4AA", "#00F5C4"
        pill_bg, pill_out, pill_col = "#0B2427", "#00D4AA", "#4CE8C8"
        primary_stat = f"{wind_mph:.0f} MPH WIND"
        city_line = f"IN {city.upper()}"
        pill_txt = "0.0 PT WEATHER DRAG  •  CLEAN AIR"

    # Hero Anomaly Box (x=72..888, y=248..616; hero text at y>=268 >= 220)
    hero_box = (SAFE_X_MIN, 248, SAFE_X_MAX, 616)
    draw.rounded_rectangle([(hero_box[0], hero_box[1]), (hero_box[2], hero_box[3])], radius=24, fill=hero_bg, outline=hero_out, width=5)
    bounds["hero_box"] = hero_box

    f_stat = fit_font(draw, primary_stat, inner_w, 84, 42, bold=True)
    bounds["primary_stat"] = _draw_text_in_safe_bounds(draw, inner_l, 268, primary_stat, stat_col, f_stat, min_y=220, max_y=610)

    f_city = fit_font(draw, city_line, inner_w, 52, 28, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 368, city_line, "#FFFFFF", f_city, min_y=220, max_y=610)

    pill_box = (inner_l, 448, inner_r, 526)
    draw.rounded_rectangle([(pill_box[0], pill_box[1]), (pill_box[2], pill_box[3])], radius=16, fill=pill_bg, outline=pill_out, width=3)
    bounds["signal_pill"] = pill_box
    f_pill = fit_font(draw, pill_txt, inner_w - 32, 30, 16, bold=True)
    pb = draw.textbbox((0, 0), pill_txt, font=f_pill)
    px = center_x - (pb[2] - pb[0]) // 2
    py = pill_box[1] + max(6, ((pill_box[3] - pill_box[1]) - (pb[3] - pb[1])) // 2 - pb[1])
    _draw_text_in_safe_bounds(draw, px, py, pill_txt, pill_col, f_pill, min_y=pill_box[1], max_y=pill_box[3])

    prov_txt = "1,184-Game Model (2021-2025)  •  15+ mph = 62.7% Under"
    f_prov = fit_font(draw, prov_txt, inner_w, 22, 14, bold=False)
    _draw_text_in_safe_bounds(draw, inner_l, 552, prov_txt, "#D8E2DC", f_prov, min_y=220, max_y=610)

    # Game #1 Matchup Card (x=72..888, y=644..912)
    m_box = (SAFE_X_MIN, 644, SAFE_X_MAX, 912)
    draw.rounded_rectangle([(m_box[0], m_box[1]), (m_box[2], m_box[3])], radius=22, fill="#1C2541", outline="#00D4AA", width=4)
    bounds["matchup_card"] = m_box

    m_lbl = f"#1  {g0.get('matchup_nicknames') or g0['matchup']}"
    f_m = fit_font(draw, m_lbl, 520, 34, 20, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 668, m_lbl, "#FFFFFF", f_m)

    total_line = g0.get("total_line")
    if total_line is not None:
        ou_lbl = f"Vegas O/U {float(total_line):.1f}"
        f_ou = fit_font(draw, ou_lbl, 220, 24, 15, bold=True)
        ob = draw.textbbox((0, 0), ou_lbl, font=f_ou)
        _draw_text_in_safe_bounds(draw, inner_r - (ob[2] - ob[0]), 674, ou_lbl, "#FFD166", f_ou)

    venue_txt = str(g0.get("venue", "Stadium"))
    f_ven = fit_font(draw, venue_txt, inner_w, 26, 16, bold=False)
    _draw_text_in_safe_bounds(draw, inner_l, 720, venue_txt, "#E6EEF8", f_ven)

    wx_str = (
        "Indoor / Controlled Roof"
        if g0.get("is_indoor")
        else f"{wind_mph:.0f} mph Wind  •  {temp_f}°F  •  {g0.get('forecast', '')}"
    )
    f_wx = fit_font(draw, wx_str, inner_w, 24, 15, bold=False)
    _draw_text_in_safe_bounds(draw, inner_l, 764, wx_str, "#A9BCD0", f_wx)

    sig_txt = str(g0.get("signal", ""))
    s_bg, s_out, s_fg = _pill_colors(sig_txt, wind_mph, False)
    draw.rounded_rectangle([(inner_l, 820), (inner_r, 882)], radius=14, fill=s_bg, outline=s_out, width=2)
    f_sig = fit_font(draw, sig_txt, inner_w - 28, 22, 14, bold=True)
    sb = draw.textbbox((0, 0), sig_txt, font=f_sig)
    sy = 820 + max(6, (62 - (sb[3] - sb[1])) // 2 - sb[1])
    _draw_text_in_safe_bounds(draw, inner_l + 16, sy, sig_txt, s_fg, f_sig)

    # Slate Preview Card: Games #2 & #3 (x=72..888, y=940..1218)
    sl_box = (SAFE_X_MIN, 940, SAFE_X_MAX, 1218)
    draw.rounded_rectangle([(sl_box[0], sl_box[1]), (sl_box[2], sl_box[3])], radius=22, fill="#16203A", outline="#3A506B", width=2)
    bounds["slate_preview"] = sl_box

    f_sl = fit_font(draw, "NEXT ON THIS SLATE", inner_w, 22, 14, bold=True)
    _draw_text_in_safe_bounds(draw, inner_l, 962, "NEXT ON THIS SLATE", "#00D4AA", f_sl)

    row_y = 1004
    for r_idx, gx in enumerate(games[1:3], start=2):
        gx_w = float(gx.get("wind_mph", 0.0))
        gx_a = float(gx.get("wind_adj_pts", 0.0))
        gx_d = f"{gx_a:+.2f} pt" if gx_a < 0 else "0.0 pt"
        line_main = f"#{r_idx}  {gx.get('matchup_nicknames') or gx['matchup']}  •  {gx_w:.0f} mph, {gx.get('temp_f', 50)}°F  •  {gx_d}"
        f_rm = fit_font(draw, line_main, inner_w, 24, 15, bold=True)
        _draw_text_in_safe_bounds(draw, inner_l, row_y, line_main, "#FFFFFF", f_rm)
        sub_s = f"{gx.get('venue', '')}  •  {gx.get('signal', '')}"
        f_rs = fit_font(draw, sub_s, inner_w, 19, 13, bold=False)
        _draw_text_in_safe_bounds(draw, inner_l, row_y + 38, sub_s, "#A9BCD0", f_rs)
        if r_idx == 2:
            draw.line([(inner_l, row_y + 82), (inner_r, row_y + 82)], fill="#243456", width=2)
        row_y += 98

    # Funnel CTA Strip (x=72..888, y=1244..1364 <= 1380)
    cta_box = (SAFE_X_MIN, 1244, SAFE_X_MAX, 1364)
    draw.rounded_rectangle([(cta_box[0], cta_box[1]), (cta_box[2], cta_box[3])], radius=20, fill="#00D4AA", outline="#00F5C4", width=3)
    bounds["cta_banner"] = cta_box
    cta1 = "TAP RELATED VIDEO BELOW FOR FREE 6-TAB EXCEL"
    cta2 = "Or Channel Profile Link  •  @dominictheanalyst"
    f_c1 = fit_font(draw, cta1, inner_w, 25, 16, bold=True)
    f_c2 = fit_font(draw, cta2, inner_w, 22, 14, bold=True)
    b1 = draw.textbbox((0, 0), cta1, font=f_c1)
    b2 = draw.textbbox((0, 0), cta2, font=f_c2)
    _draw_text_in_safe_bounds(draw, center_x - (b1[2] - b1[0]) // 2, 1266, cta1, "#0B132B", f_c1, min_y=cta_box[1], max_y=cta_box[3])
    _draw_text_in_safe_bounds(draw, center_x - (b2[2] - b2[0]) // 2, 1312, cta2, "#0B132B", f_c2, min_y=cta_box[1], max_y=cta_box[3])

    # Footer inside y <= 1400
    foot_txt = "Live NOAA hourly wind  •  Paper-tracked educational analytics"
    f_foot = fit_font(draw, foot_txt, SAFE_WIDTH, 16, 12, bold=False)
    fb = draw.textbbox((0, 0), foot_txt, font=f_foot)
    bounds["footer"] = _draw_text_in_safe_bounds(
        draw, center_x - (fb[2] - fb[0]) // 2, 1378, foot_txt, "#7A8AA6", f_foot, min_y=SAFE_Y_MIN, max_y=SAFE_Y_MAX
    )

    img.save(out_png)
    return bounds


def render_scene(
    payload: dict,
    out_png: Path,
    active_card: int | None,
    cta_highlight: bool,
    progress: float,
) -> None:
    img = Image.new("RGB", (SHORTS_WIDTH, SHORTS_HEIGHT), SHORTS_BG_HEX)
    draw = ImageDraw.Draw(img)

    # Top progress bar (y=0..18)
    draw.rectangle([(0, 0), (SHORTS_WIDTH, 18)], fill="#1C2541")
    fill_x = max(1, min(SHORTS_WIDTH, int(round(SHORTS_WIDTH * progress))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    # Safe-zone header (x = 72..888, y = 212..322)
    week = payload.get("week")
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} NFL QUANT" if week else "DOMINIC THE ANALYST  •  NFL QUANT"
    f_badge = fit_font(draw, eyebrow, SAFE_WIDTH, 22, 14, bold=True)
    _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 212, eyebrow, "#00D4AA", f_badge)

    headline = payload.get("headline", "WIND vs. COLD: NFL TOTALS CHECK")
    f_title = fit_font(draw, headline, SAFE_WIDTH, 38, 22, bold=True)
    _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 242, headline, "#FFFFFF", f_title)

    sub_text = payload.get("subhead", "1,184-Game Model: 15+ mph Wind Hits UNDER 62.7% (Cold Alone Doesn't)")
    f_sub_hdr = fit_font(draw, sub_text, SAFE_WIDTH, 20, 13, bold=False)
    _draw_text_in_safe_bounds(draw, SAFE_X_MIN, 290, sub_text, "#A9BCD0", f_sub_hdr)

    draw.line([(SAFE_X_MIN, 322), (SAFE_X_MAX, 322)], fill="#243456", width=2)

    # 4 compact matchup cards inside safe zone (x = 72..888, y = 336..1232)
    inner_left = SAFE_X_MIN + 24
    inner_right = SAFE_X_MAX - 24
    inner_width = inner_right - inner_left  # 768 px

    y = 336
    card_h = 212
    card_stride = 228
    for idx_0, g in enumerate(payload["top_games"][:4]):
        idx = idx_0 + 1
        is_active = active_card == idx_0
        is_dimmed = active_card is not None and active_card != idx_0

        if is_active:
            card_fill, card_outline, outline_w = "#223154", "#00D4AA", 5
            title_color, venue_color, wx_color, muted_color = "#FFFFFF", "#E6EEF8", "#C4D4E6", "#94A3B8"
        elif is_dimmed:
            card_fill, card_outline, outline_w = "#111930", "#222E4A", 2
            title_color, venue_color, wx_color, muted_color = "#7A8AA6", "#5C6D8A", "#5C6D8A", "#4B5B78"
        else:
            card_fill, card_outline, outline_w = "#1C2541", "#3A506B", 3
            title_color, venue_color, wx_color, muted_color = "#FFFFFF", "#D8E2DC", "#A9BCD0", "#94A3B8"

        wind_mph = float(g.get("wind_mph", 0.0))
        adj = float(g.get("wind_adj_pts", 0.0))
        if is_dimmed:
            delta_color = "#5C6D8A"
        elif adj < 0:
            delta_color = "#FF6B6B" if wind_mph >= 15.0 else "#FFD166"
        else:
            delta_color = muted_color

        draw.rounded_rectangle(
            [(SAFE_X_MIN, y), (SAFE_X_MAX, y + card_h)],
            radius=20,
            fill=card_fill,
            outline=card_outline,
            width=outline_w,
        )

        matchup_label = f"#{idx}  {g.get('matchup_nicknames') or g['matchup']}"
        delta_label = f"Total {adj:+.2f} pt" if adj < 0 else "0.0 pt"
        f_matchup = fit_font(draw, matchup_label, 500, 30, 19, bold=True)
        f_delta = fit_font(draw, delta_label, 240, 28, 18, bold=True)
        draw.text((inner_left, y + 16), matchup_label, fill=title_color, font=f_matchup)

        delta_bbox = draw.textbbox((0, 0), delta_label, font=f_delta)
        delta_w = delta_bbox[2] - delta_bbox[0]
        draw.text((inner_right - delta_w, y + 18), delta_label, fill=delta_color, font=f_delta)

        total_line = g.get("total_line")
        if total_line is not None:
            ou_label = f"Vegas O/U {float(total_line):.1f}"
            f_ou = fit_font(draw, ou_label, 220, 20, 14, bold=False)
            ou_bbox = draw.textbbox((0, 0), ou_label, font=f_ou)
            draw.text((inner_right - (ou_bbox[2] - ou_bbox[0]), y + 58), ou_label, fill=muted_color, font=f_ou)

        venue_max_w = 500 if total_line is not None else inner_width
        venue_text = str(g["venue"])
        f_venue = fit_font(draw, venue_text, venue_max_w, 22, 15, bold=False)
        draw.text((inner_left, y + 58), venue_text, fill=venue_color, font=f_venue)

        if g.get("is_indoor"):
            wx_str = "Indoor / Controlled Roof"
        else:
            wx_str = f"{wind_mph:.0f} mph Wind  •  {g['temp_f']}°F  •  {g.get('forecast', '')}"
        f_wx = fit_font(draw, wx_str, inner_width, 21, 14, bold=False)
        draw.text((inner_left, y + 96), wx_str, fill=wx_color, font=f_wx)

        sig_text = str(g["signal"])
        pill_bg, pill_outline, pill_fg = _pill_colors(sig_text, wind_mph, is_dimmed)
        f_sig = fit_font(draw, sig_text, inner_width - 28, 20, 13, bold=True)
        sig_bbox = draw.textbbox((0, 0), sig_text, font=f_sig)
        sig_h = sig_bbox[3] - sig_bbox[1]
        pill_top = y + 140
        pill_bot = y + 190
        draw.rounded_rectangle(
            [(inner_left, pill_top), (inner_right, pill_bot)],
            radius=12,
            fill=pill_bg,
            outline=pill_outline,
            width=2,
        )
        text_y = pill_top + max(5, ((pill_bot - pill_top) - sig_h) // 2 - sig_bbox[1])
        draw.text((inner_left + 14, text_y), sig_text, fill=pill_fg, font=f_sig)

        y += card_stride

    # Emerald CTA Banner strictly inside safe zone (x = 72..888, y = 1252..1372 <= 1380)
    cta_fill = "#00F5C4" if cta_highlight else "#00D4AA"
    cta_outline = "#FFFFFF" if cta_highlight else "#00D4AA"
    cta_outline_w = 5 if cta_highlight else 2
    draw.rounded_rectangle(
        [(SAFE_X_MIN, 1252), (SAFE_X_MAX, 1372)],
        radius=20,
        fill=cta_fill,
        outline=cta_outline,
        width=cta_outline_w,
    )

    cta_line1 = "TAP RELATED VIDEO BELOW FOR FREE 6-TAB EXCEL"
    cta_line2 = "Or Channel Profile Link  •  @dominictheanalyst"
    f_cta1 = fit_font(draw, cta_line1, inner_width, 25, 16, bold=True)
    f_cta2 = fit_font(draw, cta_line2, inner_width, 22, 14, bold=True)

    center_x = (SAFE_X_MIN + SAFE_X_MAX) // 2
    b1 = draw.textbbox((0, 0), cta_line1, font=f_cta1)
    b2 = draw.textbbox((0, 0), cta_line2, font=f_cta2)
    draw.text((center_x - (b1[2] - b1[0]) // 2, 1274), cta_line1, fill="#0B132B", font=f_cta1)
    draw.text((center_x - (b2[2] - b2[0]) // 2, 1320), cta_line2, fill="#0B132B", font=f_cta2)

    foot_txt = "Live NOAA hourly wind  •  Paper-tracked educational analytics"
    f_foot = fit_font(draw, foot_txt, SAFE_WIDTH, 15, 12, bold=False)
    fb = draw.textbbox((0, 0), foot_txt, font=f_foot)
    _draw_text_in_safe_bounds(draw, center_x - (fb[2] - fb[0]) // 2, 1380, foot_txt, "#7A8AA6", f_foot)

    img.save(out_png)


def render_scenes(payload: dict, reports_dir: Path) -> list[Path]:
    paths: list[Path] = []
    p1 = reports_dir / "scene_1.png"
    render_weather_hook_scene(payload, p1)
    paths.append(p1)

    specs = [
        (1, False, 0.50),
        (2, False, 0.75),
        (None, True, 1.00),
    ]
    for i, (active_card, cta_hl, prog) in enumerate(specs, start=2):
        out_png = reports_dir / f"scene_{i}.png"
        render_scene(payload, out_png, active_card=active_card, cta_highlight=cta_hl, progress=prog)
        paths.append(out_png)
    shutil.copyfile(paths[0], reports_dir / "latest_short_frame.png")
    return paths


def _compress_long_pauses(
    scaled: list[float],
    sample_rate: int,
    max_pause_sec: float = 0.360,
    target_pause_sec: float = 0.240,
    xfade_sec: float = 0.015,
) -> list[float]:
    """Compress internal low-RMS silent pauses longer than 360ms down to 240ms with a 15ms crossfade."""
    n = len(scaled)
    step = max(1, int(round(0.010 * sample_rate)))  # 10ms frames
    if n < step * 4:
        return scaled

    frame_rms: list[float] = []
    for idx in range(0, n, step):
        chunk = scaled[idx : min(n, idx + step)]
        frame_rms.append(math.sqrt(sum(x * x for x in chunk) / max(1, len(chunk))))

    voiced = sorted(r for r in frame_rms if r > 150.0)
    p90_rms = voiced[int(0.90 * (len(voiced) - 1))] if voiced else max(frame_rms, default=0.0)
    sil_thresh = max(250.0, 0.06 * p90_rms)

    voiced_indices = [i for i, r in enumerate(frame_rms) if r > sil_thresh]
    if len(voiced_indices) < 2:
        return scaled
    first_v, last_v = voiced_indices[0], voiced_indices[-1]
    if first_v >= last_v:
        return scaled

    max_pause_samples = int(round(max_pause_sec * sample_rate))
    target_len = int(round(target_pause_sec * sample_rate))
    xfade_len = min(target_len // 2, int(round(xfade_sec * sample_rate)))

    out: list[float] = []
    cursor = 0
    i = first_v
    while i <= last_v:
        if frame_rms[i] <= sil_thresh:
            j = i
            while j <= last_v and frame_rms[j] <= sil_thresh:
                j += 1
            s_idx = i * step
            e_idx = min(n, j * step)
            if (e_idx - s_idx) > max_pause_samples:
                if s_idx > cursor:
                    out.extend(scaled[cursor:s_idx])
                head_len = (target_len + xfade_len) // 2
                tail_len = target_len + xfade_len - head_len
                head = scaled[s_idx : s_idx + head_len]
                tail = scaled[e_idx - tail_len : e_idx]
                out.extend(head[: head_len - xfade_len])
                for k in range(xfade_len):
                    w = 0.5 * (1.0 - math.cos(math.pi * (k + 0.5) / max(1, xfade_len)))
                    out.append(head[head_len - xfade_len + k] * (1.0 - w) + tail[k] * w)
                out.extend(tail[xfade_len:])
                cursor = e_idx
            i = j
        else:
            i += 1

    if cursor < n:
        out.extend(scaled[cursor:n])
    return out


def clean_pcm_audio(pcm_bytes: bytes, sample_rate: int = TTS_SAMPLE_RATE) -> bytes:
    """Strip DC offset, trim trailing vocoder noise, normalize speech RMS to -16 dBFS, compress >360ms pauses to 240ms, cosine fade-out, and pad 200ms silence."""
    samples = array("h")
    samples.frombytes(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)])
    if not samples:
        return pcm_bytes

    n = len(samples)
    mean_dc = sum(samples) / n
    centered = [float(s) - mean_dc for s in samples]

    frame_len = max(1, int(round(0.020 * sample_rate)))  # 20ms frames
    voiced_frames: list[int] = []
    last_voiced_end = 0
    for start in range(0, n, frame_len):
        end = min(n, start + frame_len)
        chunk = centered[start:end]
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        if rms > 400.0:
            voiced_frames.append(start)
            last_voiced_end = end

    if not voiced_frames:
        return array("h", [0] * int(round(TRAILING_SILENCE_SEC * sample_rate))).tobytes()

    pad_after_speech = int(round(0.100 * sample_rate))  # 100ms after last voiced frame
    trimmed_len = min(n, last_voiced_end + pad_after_speech)
    trimmed = centered[:trimmed_len]

    # Constant scalar gain based on voiced speech RMS -> -16 dBFS, peak-capped at 29000
    voiced_sq = 0.0
    voiced_count = 0
    for start in voiced_frames:
        if start >= trimmed_len:
            break
        end = min(trimmed_len, start + frame_len)
        chunk = trimmed[start:end]
        voiced_sq += sum(x * x for x in chunk)
        voiced_count += len(chunk)

    speech_rms = math.sqrt(voiced_sq / max(1, voiced_count))
    target_rms = 32768.0 * (10.0 ** (-16.0 / 20.0))  # ~5193.5
    gain = (target_rms / speech_rms) if speech_rms > 1.0 else 1.0
    peak = max((abs(x) for x in trimmed), default=1.0)
    if peak * gain > 29000.0:
        gain = 29000.0 / peak

    scaled = [x * gain for x in trimmed]
    scaled = _compress_long_pauses(scaled, sample_rate=sample_rate)

    # Smooth 80ms cosine fade-out to exact 0
    fade_len = min(len(scaled), int(round(0.080 * sample_rate)))
    fade_start = len(scaled) - fade_len
    for k in range(fade_len):
        factor = 0.5 * (1.0 + math.cos(math.pi * (k + 1) / fade_len))
        scaled[fade_start + k] *= factor
    if fade_len > 0:
        scaled[-1] = 0.0

    out = array("h", (max(-32767, min(32767, int(round(x)))) for x in scaled))
    silence_pad = int(round(TRAILING_SILENCE_SEC * sample_rate))
    out.extend([0] * silence_pad)
    return out.tobytes()


def compute_scene_durations(
    segments: list[str],
    wav_path: Path | None,
    default_duration: float = 20.0,
) -> list[float]:
    """Compute 4 scene durations snapped to lowest-RMS 25ms breath pauses within +-1.4s of char ratios."""
    seg_texts = [s.strip() for s in segments[:4]]
    while len(seg_texts) < 4:
        seg_texts.append("channel")
    weights = [max(1, len(s)) for s in seg_texts]
    total_chars = float(sum(weights))

    if not (wav_path and wav_path.exists()):
        return [round(default_duration * (w / total_chars), 3) for w in weights]

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or TTS_SAMPLE_RATE
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    total_dur = len(samples) / float(rate)
    speech_dur = max(2.0, total_dur - TRAILING_SILENCE_SEC)

    win_samples = max(1, int(round(0.025 * rate)))  # 25ms RMS search window
    step_samples = max(1, win_samples // 2)
    search_rad = 1.4
    min_scene = 0.6

    boundaries = [0.0]
    cum_chars = 0.0
    for i in range(3):
        cum_chars += weights[i]
        target_t = speech_dur * (cum_chars / total_chars)
        low_t = max(boundaries[-1] + min_scene, target_t - search_rad)
        high_t = min(total_dur - (3 - i) * min_scene, target_t + search_rad)
        if low_t >= high_t:
            boundaries.append(round(low_t, 3))
            continue

        low_idx = max(0, int(round(low_t * rate)))
        high_idx = min(len(samples) - win_samples, int(round(high_t * rate)))
        best_t = target_t
        best_rms = float("inf")
        for idx in range(low_idx, max(low_idx + 1, high_idx + 1), step_samples):
            chunk = samples[idx : idx + win_samples]
            rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
            if rms < best_rms:
                best_rms = rms
                best_t = (idx + win_samples / 2.0) / float(rate)
        boundaries.append(round(best_t, 3))
    boundaries.append(round(total_dur, 3))

    return [round(boundaries[i + 1] - boundaries[i], 3) for i in range(4)]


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


def tts_pronunciation_text(text: str) -> str:
    """Expand compact sports/unit abbreviations for natural TTS speech while keeping payload text verbatim."""
    s = str(text or "")
    s = re.sub(r"([+-]?\d+(?:\.\d+)?)u\b", r"\1 units", s)
    s = re.sub(r"\bmph\b", "miles per hour", s, flags=re.IGNORECASE)
    s = re.sub(r"\bpts\b", "points", s, flags=re.IGNORECASE)
    s = s.replace("°F", " degrees")
    return s


def expand_text_for_syllables(text: str) -> str:
    """Expand numbers, decimals, symbols, units, and sports acronyms to true spoken syllable equivalents."""
    s = tts_pronunciation_text(text)
    s = re.sub(r"(?<!\w)-(\d)", r" minus \1", s)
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


def maybe_synthesize_tts(narration: str, wav_path: Path, tempo: float = 1.14) -> bool:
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
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}
            },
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


def build_mp4(
    scene_paths: list[Path],
    segments: list[str],
    wav_path: Path | None,
    mp4_path: Path,
    default_duration: float = 20.0,
) -> list[float]:
    ffmpeg_bin = _resolve_ffmpeg()
    has_audio = bool(wav_path and wav_path.exists())
    durations = compute_n_scene_durations(
        segments, wav_path if has_audio else None, n_scenes=len(scene_paths), default_duration=default_duration
    )
    total_dur = sum(durations)

    with tempfile.TemporaryDirectory() as tmpdir:
        concat_path = Path(tmpdir) / "scenes.txt"
        lines: list[str] = []
        for path, dur in zip(scene_paths, durations):
            escaped = str(path.resolve()).replace("\\", "/").replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
            lines.append(f"duration {dur:.3f}")
        last_escaped = str(scene_paths[-1].resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{last_escaped}'")
        concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        if has_audio and wav_path:
            cmd = [
                ffmpeg_bin, "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_path),
                "-i", str(wav_path),
                "-vf", "fps=30,format=yuv420p",
                "-c:v", "libx264", "-r", "30", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-shortest", "-movflags", "+faststart",
                str(mp4_path),
            ]
        else:
            cmd = [
                ffmpeg_bin, "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_path),
                "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-t", f"{total_dur:.3f}",
                "-vf", "fps=30,format=yuv420p",
                "-c:v", "libx264", "-r", "30", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-shortest", "-movflags", "+faststart",
                str(mp4_path),
            ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return durations


def ensure_playlist_and_add_video(
    access_token: str,
    video_id: str,
    playlist_title: str = PLAYLIST_TITLE,
) -> None:
    try:
        playlist_id = ""
        page_token = ""
        while not playlist_id:
            params = {"part": "snippet,status", "mine": "true", "maxResults": "50"}
            if page_token:
                params["pageToken"] = page_token
            list_url = "https://www.googleapis.com/youtube/v3/playlists?" + urllib.parse.urlencode(params)
            list_req = urllib.request.Request(
                list_url,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                method="GET",
            )
            with urllib.request.urlopen(list_req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("items", []):
                if item.get("snippet", {}).get("title", "").strip() == playlist_title:
                    playlist_id = item["id"]
                    break
            page_token = data.get("nextPageToken", "")
            if not page_token:
                break

        if not playlist_id:
            create_body = {
                "snippet": {
                    "title": playlist_title,
                    "description": (
                        "Automated weekly NOAA NFL stadium wind, weather total adjustments, "
                        "and 3-book EV & SGP Copula Shorts by DominicTheAnalyst."
                    ),
                    "defaultLanguage": "en",
                },
                "status": {"privacyStatus": "public"},
            }
            create_req = urllib.request.Request(
                "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
                data=json.dumps(create_body).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                },
                method="POST",
            )
            with urllib.request.urlopen(create_req, timeout=20) as resp:
                created = json.loads(resp.read().decode("utf-8"))
            playlist_id = created["id"]
            print(f"[Created YouTube Playlist] {playlist_title} (id={playlist_id})")
            time.sleep(3)

        insert_body = {
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        }
        insert_req = urllib.request.Request(
            "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
            data=json.dumps(insert_body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            method="POST",
        )
        with urllib.request.urlopen(insert_req, timeout=20) as resp:
            json.loads(resp.read().decode("utf-8"))
        print(f"[Added to YouTube Playlist] {playlist_title} -> https://www.youtube.com/playlist?list={playlist_id}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"[Warn] Playlist routing failed (HTTP {exc.code}: {err_body})")
    except Exception as exc:
        print(f"[Warn] Playlist routing failed ({exc})")


def maybe_upload_youtube(mp4_path: Path, payload: dict) -> None:
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[Skip] YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN not set yet.")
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

    top_matchup = payload["top_games"][0]["matchup"]
    metadata = {
        "snippet": {
            "title": f"NFL Stadium Wind & EV Check: {top_matchup} #NFLBetting #Shorts",
            "description": (
                "Automated NOAA stadium weather + 2021-2025 calibrated NFL model check.\n\n"
                "Generate your full 6-tab Excel (.xlsx) 3-Book Line Shopper & Student-t SGP "
                "Copula workbook on Apify Store:\n"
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
        "https://www.googleapis.com/upload/youtube/v3/videos"
        "?uploadType=resumable&part=snippet,status",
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
    print(f"[Uploaded YouTube Short] https://youtube.com/shorts/{yt['id']}")
    ensure_playlist_and_add_video(access_token, yt["id"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run-video", action="store_true", help="Render MP4 locally without YouTube upload.")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    reports_dir = repo_root / "reports"
    payload = json.loads((reports_dir / "short_payload.json").read_text(encoding="utf-8"))

    if payload.get("skip_short_upload"):
        print(f"[Skip] {payload.get('skip_reason', 'skip_short_upload=true')}")
        return 0

    wav_path = reports_dir / "latest_short_audio.wav"
    mp4_path = reports_dir / "latest_nfl_weather_short.mp4"

    scene_paths = render_scenes(payload, reports_dir)
    segments = payload.get("narration_segments") or [payload.get("narration", "")]
    has_tts = False if args.dry_run_video else maybe_synthesize_tts(payload["narration"], wav_path)
    durations = build_mp4(
        scene_paths,
        segments,
        wav_path if has_tts else None,
        mp4_path,
        default_duration=20.0,
    )
    print(
        f"[OK] Rendered 1080x1920 vertical Short: {mp4_path} "
        f"({mp4_path.stat().st_size:,} bytes, scene_durations={durations})"
    )

    if not args.dry_run_video:
        maybe_upload_youtube(mp4_path, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
