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
import json
import math
import os
from pathlib import Path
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
    SAFE_WIDTH,
    SAFE_X_MAX,
    SAFE_X_MIN,
    TRAILING_SILENCE_SEC,
    TTS_SAMPLE_RATE,
    _resolve_ffmpeg,
    clean_pcm_audio,
    ensure_playlist_and_add_video,
    fit_font,
    maybe_synthesize_tts,
)

FOOTER_DISCLAIMER = "Paper-tracked model units for educational analytics"
SAFE_Y_MAX = 1510


def _format_odds(odds: int) -> str:
    return f"+{odds}" if odds > 0 else f"{odds}"


def _draw_header_and_progress(draw: ImageDraw.ImageDraw, payload: dict, step_idx: int, total_steps: int) -> None:
    draw.rectangle([(0, 0), (1080, 18)], fill="#1C2541")
    prog = float(step_idx) / float(max(1, total_steps))
    fill_x = max(1, min(1080, int(round(1080 * prog))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    week = payload.get("week")
    reason = str(payload.get("spotlight_reason", "PRIMETIME QUANT")).upper()
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} {reason}" if week else f"DOMINIC THE ANALYST  •  {reason}"
    f_badge = fit_font(draw, eyebrow, SAFE_WIDTH, 24, 15, bold=True)
    draw.text((SAFE_X_MIN, 90), eyebrow, fill="#00D4AA", font=f_badge)

    matchup = str(payload.get("matchup_nicknames") or payload.get("matchup", "NFL SPOTLIGHT"))
    f_title = fit_font(draw, matchup, SAFE_WIDTH, 46, 26, bold=True)
    draw.text((SAFE_X_MIN, 130), matchup, fill="#FFFFFF", font=f_title)

    sub = f"Scene {step_idx} of {total_steps}  •  3-Stage Snapshot + 40k Student-t Copula"
    f_sub = fit_font(draw, sub, SAFE_WIDTH, 22, 14, bold=False)
    draw.text((SAFE_X_MIN, 192), sub, fill="#A9BCD0", font=f_sub)
    draw.line([(SAFE_X_MIN, 234), (SAFE_X_MAX, 234)], fill="#243456", width=2)


def _draw_footer(draw: ImageDraw.ImageDraw, y_pos: int = 1474) -> None:
    f_foot = fit_font(draw, FOOTER_DISCLAIMER, SAFE_WIDTH, 20, 13, bold=False)
    bbox = draw.textbbox((0, 0), FOOTER_DISCLAIMER, font=f_foot)
    cx = (SAFE_X_MIN + SAFE_X_MAX) // 2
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
    draw.text((SAFE_X_MIN, 120), eyebrow, fill="#00D4AA", font=fit_font(draw, eyebrow, SAFE_WIDTH, 26, 16, bold=True))

    away_nick = team_nickname(str(payload.get("away_team", ""))).upper()
    home_nick = team_nickname(str(payload.get("home_team", ""))).upper()
    matchup_big = f"{away_nick} vs {home_nick}"
    draw.text((SAFE_X_MIN, 192), matchup_big, fill="#FFFFFF", font=fit_font(draw, matchup_big, SAFE_WIDTH, 74, 34, bold=True))

    sub_hook = "TOP 5 +EV PROPS & SGP"
    draw.text((SAFE_X_MIN, 316), sub_hook, fill="#00F5C4", font=fit_font(draw, sub_hook, SAFE_WIDTH, 54, 28, bold=True))
    draw.line([(SAFE_X_MIN, 416), (SAFE_X_MAX, 416)], fill="#243456", width=3)

    # Live Quote Count Pill
    q_count = payload.get("quote_count")
    pill_text = (
        f"{int(q_count)} Sportsbook Lines Scanned • {slot_label}"
        if q_count
        else f"4-Book Live Odds Scanned • {slot_label}"
    )
    draw.rounded_rectangle([(SAFE_X_MIN, 466), (SAFE_X_MAX, 586)], radius=24, fill="#103537", outline="#00D4AA", width=3)
    f_pill = fit_font(draw, pill_text, SAFE_WIDTH - 48, 32, 18, bold=True)
    pb = draw.textbbox((0, 0), pill_text, font=f_pill)
    cx = (SAFE_X_MIN + SAFE_X_MAX) // 2
    draw.text((cx - (pb[2] - pb[0]) // 2, 504), pill_text, fill="#4CE8C8", font=f_pill)

    # Clean Weather & Key Injury Tag Card (no dense 5-row table on Frame 0:00)
    inner_l = SAFE_X_MIN + 32
    inner_w = SAFE_WIDTH - 64
    wx = payload.get("weather", {})
    draw.rounded_rectangle([(SAFE_X_MIN, 636), (SAFE_X_MAX, 1080)], radius=26, fill="#1C2541", outline="#3A506B", width=3)

    venue = str(wx.get("venue", "Stadium"))
    draw.text((inner_l, 676), f"KICKOFF: {venue.upper()}", fill="#A9BCD0", font=fit_font(draw, f"KICKOFF: {venue.upper()}", inner_w, 24, 15, bold=True))

    if wx.get("is_indoor"):
        wx_tag = "Indoor Dome  •  0 mph Wind  •  0.0 pt Drag"
    else:
        wind_adj = float(wx.get("wind_adj_pts", 0.0))
        adj_str = f"{wind_adj:+.2f} pt Wind Adj" if wind_adj < 0 else "0.0 pt Wind Drag"
        wx_tag = f"{wx.get('wind_mph', 0):.0f} mph Wind  •  {wx.get('temp_f', 45)}°F  •  {adj_str}"
    draw.text((inner_l, 736), wx_tag, fill="#FFFFFF", font=fit_font(draw, wx_tag, inner_w, 34, 19, bold=True))

    draw.line([(inner_l, 822), (SAFE_X_MAX - 32, 822)], fill="#2A395B", width=2)

    out_list = payload.get("out_players_summary") or []
    draw.text((inner_l, 856), "INJURY LOCK & USAGE SHIFT", fill="#FFD166", font=fit_font(draw, "INJURY LOCK & USAGE SHIFT", inner_w, 24, 15, bold=True))
    if out_list:
        names = [str(x).split(" (")[0] for x in out_list[:2]]
        extra = f" (+{len(out_list) - 2})" if len(out_list) > 2 else ""
        inj_tag = f"OUT: {', '.join(names)}{extra}"
        inj_sub = "70% vacated target/carry share redistributed"
        inj_col = "#FF8585"
    else:
        inj_tag = "No Key Skill-Position Out Flags"
        inj_sub = "FanDuel • DraftKings • BetMGM • Caesars"
        inj_col = "#4CE8C8"
    draw.text((inner_l, 912), inj_tag, fill=inj_col, font=fit_font(draw, inj_tag, inner_w, 34, 19, bold=True))
    draw.text((inner_l, 984), inj_sub, fill="#D8E2DC", font=fit_font(draw, inj_sub, inner_w, 25, 16, bold=False))

    # Bottom Hook Pill
    draw.rounded_rectangle([(SAFE_X_MIN, 1136), (SAFE_X_MAX, 1324)], radius=26, fill="#223154", outline="#00D4AA", width=4)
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

    inner_l = SAFE_X_MIN + 28
    inner_r = SAFE_X_MAX - 28
    inner_w = inner_r - inner_l

    # Main Pick Card (y = 262..1430)
    draw.rounded_rectangle([(SAFE_X_MIN, 262), (SAFE_X_MAX, 1430)], radius=26, fill="#1C2541", outline="#00D4AA", width=4)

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

    # Bottom Highlight: Model Hit % vs Implied % | +EV %
    ev_val = float(pick["ev_pct"])
    bar_bg = "#103537" if ev_val >= 0 else "#3B1826"
    bar_out = "#00D4AA" if ev_val >= 0 else "#FF6B6B"
    bar_fg = "#4CE8C8" if ev_val >= 0 else "#FF8585"
    draw.rounded_rectangle([(inner_l, 1180), (inner_r, 1388)], radius=20, fill=bar_bg, outline=bar_out, width=3)
    m_pct = float(pick["model_prob"]) * 100.0
    i_pct = float(pick["implied_prob"]) * 100.0
    ev_line = f"Model {m_pct:.1f}% vs Implied {i_pct:.1f}%  |  {ev_val:+.1f}% EV"
    draw.text((inner_l + 20, 1226), ev_line, fill=bar_fg, font=fit_font(draw, ev_line, inner_w - 40, 34, 19, bold=True))
    sub_ev = f"Best-Book Edge: {float(pick.get('best_ev_pct', ev_val)):+.1f}% EV on {pick['best_book']}"
    draw.text((inner_l + 20, 1300), sub_ev, fill="#E6EEF8", font=fit_font(draw, sub_ev, inner_w - 40, 24, 15, bold=False))

    _draw_footer(draw)
    img.save(out_png)


def render_recap_and_sgp_scene(payload: dict, out_png: Path) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)
    _draw_header_and_progress(draw, payload, 7, 7)

    inner_l = SAFE_X_MIN + 26
    inner_r = SAFE_X_MAX - 26
    inner_w = inner_r - inner_l

    # 5 Singles Summary Box
    draw.rounded_rectangle([(SAFE_X_MIN, 256), (SAFE_X_MAX, 760)], radius=22, fill="#1C2541", outline="#3A506B", width=3)
    draw.text((inner_l, 282), "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", fill="#00D4AA", font=fit_font(draw, "ALL 5 LOCKED SINGLES (AVG BOOK PRICE)", inner_w, 25, 16, bold=True))
    y_s = 334
    for idx, s in enumerate(payload.get("singles", [])[:5], start=1):
        txt = f"#{idx} {s['pick_label']}  •  {s['units']:.2f}u @ {_format_odds(s['avg_american_odds'])} ({s['ev_pct']:+.1f}% EV)"
        draw.text((inner_l, y_s), txt, fill="#FFFFFF", font=fit_font(draw, txt, inner_w, 24, 15, bold=False))
        y_s += 78

    # Optimal SGP Card
    parlay = payload.get("parlay")
    draw.rounded_rectangle([(SAFE_X_MIN, 790), (SAFE_X_MAX, 1270)], radius=22, fill="#223154", outline="#00D4AA", width=4)
    if parlay:
        hdr = f"{parlay['units']:.2f}u  {parlay['pricing_label'].upper()} ({parlay['leg_count']} LEGS)"
        draw.text((inner_l, 820), hdr, fill="#4CE8C8", font=fit_font(draw, hdr, inner_w, 28, 17, bold=True))
        odds_line = f"Est. Odds {_format_odds(parlay['est_book_american_odds'])}  •  Copula Hit {parlay['copula_model_prob']*100:.1f}%  •  {parlay['haircut_pct']:.0f}% Haircut"
        draw.text((inner_l, 870), odds_line, fill="#FFFFFF", font=fit_font(draw, odds_line, inner_w, 26, 16, bold=True))
        y_l = 930
        for leg in parlay.get("legs", [])[:5]:
            l_txt = f"• {leg['pick_label']} ({_format_odds(leg['avg_american_odds'])})"
            draw.text((inner_l, y_l), l_txt, fill="#D8E2DC", font=fit_font(draw, l_txt, inner_w, 24, 15, bold=False))
            y_l += 54
        ev_sgp = f"40,000 Antithetic Student-t(df=5) Draws  |  Est. {parlay['est_ev_pct']:+.1f}% EV"
        draw.text((inner_l, 1214), ev_sgp, fill="#FFD166", font=fit_font(draw, ev_sgp, inner_w, 23, 14, bold=True))
    else:
        draw.text((inner_l, 960), "No SGP cleared minimum joint hit-rate threshold tonight.", fill="#A9BCD0", font=fit_font(draw, "No SGP cleared minimum joint hit-rate threshold tonight.", inner_w, 26, 16, bold=False))

    # Emerald CTA Banner inside safe zone
    draw.rounded_rectangle([(SAFE_X_MIN, 1300), (SAFE_X_MAX, 1456)], radius=22, fill="#00F5C4", outline="#FFFFFF", width=4)
    cta1 = "FULL 6-TAB EXCEL (.XLSX) + 3-BOOK SGP ENGINE"
    cta2 = "Tap tool link on @dominictheanalyst  •  apify.com/dominic_the_analyst"
    f_c1 = fit_font(draw, cta1, inner_w, 27, 17, bold=True)
    f_c2 = fit_font(draw, cta2, inner_w, 23, 14, bold=True)
    cx = (SAFE_X_MIN + SAFE_X_MAX) // 2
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


def compute_n_scene_durations(
    segments: list[str],
    wav_path: Path | None,
    n_scenes: int = 7,
    default_duration: float = 42.0,
) -> list[float]:
    """Snap N-1 scene boundaries to lowest-RMS 25ms breath pauses within +-1.2s of char ratios."""
    seg_texts = [s.strip() for s in segments[:n_scenes]]
    while len(seg_texts) < n_scenes:
        seg_texts.append("channel")
    weights = [max(1, len(s)) for s in seg_texts]
    total_chars = float(sum(weights))

    if not (wav_path and wav_path.exists()):
        return [round(default_duration * (w / total_chars), 3) for w in weights]

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or TTS_SAMPLE_RATE
        raw = wf.readframes(wf.getnframes())

    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    total_dur = len(samples) / float(rate)
    speech_dur = max(float(n_scenes), total_dur - TRAILING_SILENCE_SEC)

    win_samples = max(1, int(round(0.025 * rate)))
    step_samples = max(1, win_samples // 2)
    search_rad = 1.2
    min_scene = 0.6

    boundaries = [0.0]
    cum_chars = 0.0
    for i in range(n_scenes - 1):
        cum_chars += weights[i]
        target_t = speech_dur * (cum_chars / total_chars)
        low_t = max(boundaries[-1] + min_scene, target_t - search_rad)
        high_t = min(total_dur - (n_scenes - 1 - i) * min_scene, target_t + search_rad)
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
                "6-Tab Excel (.xlsx) 3-Book Line Shopper & SGP Engine on Apify Store:\n"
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
    has_tts = False if args.dry_run_video else maybe_synthesize_tts(payload["narration"], wav_path)

    durations = build_n_scene_mp4(
        scene_paths, segments, wav_path if has_tts else None, mp4_path, default_duration=26.0
    )
    print(f"[OK] Rendered 7-scene Primetime Short: {mp4_path} ({mp4_path.stat().st_size:,} bytes, durations={durations})")
    if not args.dry_run_video:
        upload_primetime_youtube(mp4_path, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
