#!/usr/bin/env python3
"""
Headless preview renderer for DominicTheAnalyst Apify Actors.

Exports two publication-ready preview PNGs into `assets/` at $0.00 cost:
  1. `assets/actor1_excel_preview.png`
     Composite preview of Actor #1 (`Executive_Summary` + `3Book_Validation_Board`)
     matching the 6-tab Excel workbook palette, live formulas, and KPI cards.
  2. `assets/actor2_bet_card_preview.png`
     Clean render of Actor #2 (`NFL_Primetime_Bet_Card.html`) dark-mode Bet Card
     with Top-5 Composite Conviction props, FTN usage pills, Same-Book Student-t
     Copula SGP, and Tuesday Brier calibration audit panel.

Uses an auto-detected local Chromium/Edge binary in headless mode (`--headless=new`)
with Pillow post-processing (crisp 2x supersampled downscale + auto-crop), and
includes a pure-Pillow fallback when no headless browser binary is installed.

Usage:
  python scripts/render_actor_previews.py
  python scripts/render_actor_previews.py --out-dir assets
  python scripts/render_actor_previews.py --bet-card-html path/to/NFL_Primetime_Bet_Card.html
"""

from __future__ import annotations

import argparse
import html
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFont


ACTOR1_URL = "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator"
ACTOR2_URL = "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks"
YOUTUBE_URL = "https://www.youtube.com/@dominictheanalyst"


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""))


def _find_headless_browser() -> str | None:
    """Locate a standard Chromium/Chrome/Edge binary without any user-specific paths."""
    for name in ("chrome", "google-chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(name)
        if found:
            return found

    candidates: list[Path] = []
    pf = os.environ.get("PROGRAMFILES")
    pf_x86 = os.environ.get("PROGRAMFILES(X86)")
    if pf:
        candidates.append(Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe")
    if pf_x86:
        candidates.append(Path(pf_x86) / "Google" / "Chrome" / "Application" / "chrome.exe")
    for unix_path in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        candidates.append(Path(unix_path))
    if pf_x86:
        candidates.append(Path(pf_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    if pf:
        candidates.append(Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe")

    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def _autocrop_and_save(
    raw_png: Path,
    out_png: Path,
    bg_rgb: tuple[int, int, int],
    target_width: int,
    pad_px: int = 24,
    tolerance: int = 8,
) -> tuple[int, int]:
    """Trim trailing uniform background margins and downscale crisply to target_width."""
    with Image.open(raw_png) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        bg_im = Image.new("RGB", (w, h), bg_rgb)
        diff = ImageChops.difference(rgb, bg_im).convert("L")
        mask = diff.point(lambda v: 255 if v > tolerance else 0)
        bbox = mask.getbbox()

        if not bbox:
            cropped = rgb
        else:
            min_x, min_y, max_x, max_y = bbox
            scale_pad = int(round(pad_px * (w / float(target_width))))
            left = max(0, min_x - scale_pad)
            top = max(0, min_y - scale_pad)
            right = min(w, max_x + scale_pad)
            bottom = min(h, max_y + scale_pad)
            cropped = rgb.crop((left, top, right, bottom))

        cw, ch = cropped.size
        if cw > target_width:
            new_h = max(1, int(round(ch * (target_width / float(cw)))))
            final_im = cropped.resize((target_width, new_h), Image.Resampling.LANCZOS)
        else:
            final_im = cropped

        out_png.parent.mkdir(parents=True, exist_ok=True)
        final_im.save(out_png, format="PNG", optimize=True)
        return final_im.size


def _render_html_with_browser(
    browser: str,
    html_text: str,
    out_png: Path,
    bg_rgb: tuple[int, int, int],
    viewport_w: int,
    viewport_h: int,
    target_width: int,
    pad_px: int = 24,
) -> tuple[int, int]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp).resolve()
        profile_dir = tmp_dir / "browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        html_path = tmp_dir / "preview.html"
        raw_png = tmp_dir / "raw.png"
        html_path.write_text(html_text, encoding="utf-8")
        file_uri = html_path.as_uri()
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-first-run",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-crash-reporter",
            "--hide-scrollbars",
            "--force-device-scale-factor=2",
            f"--user-data-dir={profile_dir}",
            f"--window-size={viewport_w},{viewport_h}",
            f"--screenshot={raw_png}",
            file_uri,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        if not raw_png.exists():
            raise RuntimeError(f"Headless browser did not produce screenshot at {raw_png}")
        return _autocrop_and_save(raw_png, out_png, bg_rgb=bg_rgb, target_width=target_width, pad_px=pad_px)


# ---------------------------------------------------------------------------
# Actor #1: 6-Tab Excel Engine Preview (Executive_Summary + 3Book_Validation_Board)
# ---------------------------------------------------------------------------

def _actor1_sample_rows() -> list[dict[str, Any]]:
    raw_rows = [
        {
            "matchup": "NYG @ SEA",
            "market": "Game Total",
            "selection": "NYG @ SEA Under 40.5",
            "short_lbl": "NYG@SEA U40.5",
            "line": 40.5,
            "proj": 38.7,
            "model_prob": 0.555,
            "fd": 1.909,
            "dk": 1.917,
            "mgm": 1.893,
            "pin": 1.905,
            "fair_prob": 0.512,
        },
        {
            "matchup": "MIN @ NE",
            "market": "Player REC_YDS",
            "selection": "Hunter Henry (NE) Over 29.5 REC",
            "short_lbl": "H. Henry O29.5",
            "line": 29.5,
            "proj": 33.8,
            "model_prob": 0.548,
            "fd": 1.926,
            "dk": 1.885,
            "mgm": 1.909,
            "pin": 1.915,
            "fair_prob": 0.509,
        },
        {
            "matchup": "MIN @ NE",
            "market": "Player RUSH_YDS",
            "selection": "Aaron Jones (MIN) Over 58.5 RUSH",
            "short_lbl": "A. Jones O58.5",
            "line": 58.5,
            "proj": 64.1,
            "model_prob": 0.542,
            "fd": 1.901,
            "dk": 1.935,
            "mgm": 1.909,
            "pin": 1.918,
            "fair_prob": 0.506,
        },
        {
            "matchup": "BUF @ GB",
            "market": "Player PASS_YDS",
            "selection": "Josh Allen (BUF) Over 245.5 PASS",
            "short_lbl": "J. Allen O245.5",
            "line": 245.5,
            "proj": 259.4,
            "model_prob": 0.536,
            "fd": 1.909,
            "dk": 1.917,
            "mgm": 1.926,
            "pin": 1.910,
            "fair_prob": 0.505,
        },
        {
            "matchup": "TEN @ DET",
            "market": "Player REC_YDS",
            "selection": "Amon-Ra St. Brown (DET) Over 72.5",
            "short_lbl": "St. Brown O72.5",
            "line": 72.5,
            "proj": 77.6,
            "model_prob": 0.531,
            "fd": 1.926,
            "dk": 1.909,
            "mgm": 1.893,
            "pin": 1.912,
            "fair_prob": 0.504,
        },
        {
            "matchup": "KC @ CIN",
            "market": "Game Total",
            "selection": "KC @ CIN Over 48.5",
            "short_lbl": "KC@CIN O48.5",
            "line": 48.5,
            "proj": 49.8,
            "model_prob": 0.525,
            "fd": 1.909,
            "dk": 1.926,
            "mgm": 1.901,
            "pin": 1.915,
            "fair_prob": 0.502,
        },
    ]

    computed: list[dict[str, Any]] = []
    for r in raw_rows:
        retail_map = {"FanDuel": r["fd"], "DraftKings": r["dk"], "BetMGM": r["mgm"]}
        best_book = max(retail_map, key=lambda k: retail_map[k])
        best_dec = retail_map[best_book]
        p = r["model_prob"]
        # Exact Excel formulas from Actor #1 3Book_Validation_Board:
        # Net_EV_Pct = F*L - 1
        net_ev = p * best_dec - 1.0
        # Quarter_Kelly_Pct = MIN(0.05, MAX(0, 0.25 * ((L-1)*F - (1-F)) / MAX(L-1, 0.01)))
        q_kelly = min(0.05, max(0.0, 0.25 * ((best_dec - 1.0) * p - (1.0 - p)) / max(best_dec - 1.0, 0.01)))
        status = "APPROVED" if net_ev > 0.015 else ("PENDING" if net_ev > 0.0 else "PASS")
        computed.append(
            {
                **r,
                "best_book": best_book,
                "best_dec": best_dec,
                "net_ev": net_ev,
                "q_kelly": q_kelly,
                "status": status,
            }
        )
    return computed


def _build_exec_bar_chart_svg(rows: list[dict[str, Any]]) -> str:
    w, h = 500, 232
    pad_l, pad_r, pad_t, pad_b = 42, 16, 36, 44
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    y_min, y_max = 0.45, 0.60

    def _y(val: float) -> float:
        frac = (max(y_min, min(y_max, val)) - y_min) / (y_max - y_min)
        return pad_t + plot_h * (1.0 - frac)

    grid_svg: list[str] = []
    for tick in (0.45, 0.50, 0.55, 0.60):
        yy = _y(tick)
        grid_svg.append(
            f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#E2E8F0" stroke-width="1"/>'
            f'<text x="{pad_l - 6}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="9.5" fill="#4A5568">{tick*100:.0f}%</text>'
        )

    n = len(rows)
    grp_w = plot_w / max(1, n)
    bar_w = min(20.0, grp_w * 0.32)
    bars_svg: list[str] = []
    for idx, r in enumerate(rows):
        cx = pad_l + grp_w * (idx + 0.5)
        y_mod = _y(r["model_prob"])
        y_fair = _y(r["fair_prob"])
        y_base = _y(y_min)
        x1 = cx - bar_w - 2
        x2 = cx + 2
        bars_svg.append(
            f'<rect x="{x1:.1f}" y="{y_mod:.1f}" width="{bar_w:.1f}" height="{y_base - y_mod:.1f}" rx="2" fill="#1B365D"/>'
            f'<text x="{x1 + bar_w/2:.1f}" y="{y_mod - 4:.1f}" text-anchor="middle" font-size="8.5" font-weight="700" fill="#1B365D">{r["model_prob"]*100:.1f}%</text>'
            f'<rect x="{x2:.1f}" y="{y_fair:.1f}" width="{bar_w:.1f}" height="{y_base - y_fair:.1f}" rx="2" fill="#60A5FA"/>'
            f'<text x="{x2 + bar_w/2:.1f}" y="{y_fair - 4:.1f}" text-anchor="middle" font-size="8.5" fill="#2B6CB0">{r["fair_prob"]*100:.1f}%</text>'
            f'<text x="{cx:.1f}" y="{y_base + 14:.1f}" text-anchor="middle" font-size="8.5" fill="#2D3748">{_esc(r["short_lbl"])}</text>'
        )

    return f"""
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="100%" height="{h}">
      <rect x="0" y="0" width="{w}" height="{h}" rx="4" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1"/>
      <text x="{w/2:.1f}" y="18" text-anchor="middle" font-size="11.5" font-weight="700" fill="#1B365D">Model Cover % vs Market Fair % (Top Ranked Plays)</text>
      <rect x="{w - 210}" y="22" width="9" height="9" rx="1.5" fill="#1B365D"/>
      <text x="{w - 197}" y="30" font-size="9" fill="#1A202C">Model Cover %</text>
      <rect x="{w - 112}" y="22" width="9" height="9" rx="1.5" fill="#60A5FA"/>
      <text x="{w - 99}" y="30" font-size="9" fill="#1A202C">Market Fair %</text>
      {''.join(grid_svg)}
      <line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="#94A3B8" stroke-width="1"/>
      <line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{w - pad_r}" y2="{pad_t + plot_h}" stroke="#94A3B8" stroke-width="1"/>
      {''.join(bars_svg)}
    </svg>
    """


def build_actor1_excel_preview_html() -> str:
    rows = _actor1_sample_rows()
    peak_ev = max(r["net_ev"] for r in rows)
    avg_mod = sum(r["model_prob"] for r in rows) / len(rows)
    avg_fair = sum(r["fair_prob"] for r in rows) / len(rows)
    avg_ev = sum(r["net_ev"] for r in rows) / len(rows)
    avg_best_dec = sum(r["best_dec"] for r in rows) / len(rows)
    avg_kelly = sum(r["q_kelly"] for r in rows) / len(rows)

    exec_rows_html: list[str] = []
    for idx, r in enumerate(rows):
        zebra = ' class="zebra"' if idx % 2 == 1 else ""
        exec_rows_html.append(
            f"<tr{zebra}>"
            f'<td class="rn">{10 + idx}</td>'
            f'<td class="al">{_esc(r["selection"])}</td>'
            f'<td class="al">{_esc(r["best_book"])}</td>'
            f'<td class="ar">{r["model_prob"]*100:.1f}%</td>'
            f'<td class="ar">{r["fair_prob"]*100:.1f}%</td>'
            f'<td class="ar ev-pos">{r["net_ev"]*100:+.1f}%</td>'
            "</tr>"
        )

    board_rows_html: list[str] = []
    for idx, r in enumerate(rows):
        zebra = ' class="zebra"' if idx % 2 == 1 else ""
        st_cls = "st-ok" if r["status"] == "APPROVED" else "st-pend"
        board_rows_html.append(
            f"<tr{zebra}>"
            f'<td class="rn">{5 + idx}</td>'
            f'<td class="al bold">{_esc(r["matchup"])}</td>'
            f'<td class="al">{_esc(r["market"])}</td>'
            f'<td class="al">{_esc(r["selection"])}</td>'
            f'<td class="ar">{r["line"]:.1f}</td>'
            f'<td class="ar">{r["proj"]:.1f}</td>'
            f'<td class="ar">{r["model_prob"]*100:.1f}%</td>'
            f'<td class="ar inp">{r["fd"]:.3f}</td>'
            f'<td class="ar inp">{r["dk"]:.3f}</td>'
            f'<td class="ar inp">{r["mgm"]:.3f}</td>'
            f'<td class="ar inp sharp">{r["pin"]:.3f}</td>'
            f'<td class="ar bold">{r["best_dec"]:.3f}</td>'
            f'<td class="al">{_esc(r["best_book"])}</td>'
            f'<td class="ar">{r["fair_prob"]*100:.1f}%</td>'
            f'<td class="ar bold ev-pos">{r["net_ev"]*100:+.1f}%</td>'
            f'<td class="ar">{r["q_kelly"]*100:.2f}%</td>'
            f'<td class="ac {st_cls}">{_esc(r["status"])}</td>'
            "</tr>"
        )

    chart_svg = _build_exec_bar_chart_svg(rows)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Actor #1 — 6-Tab Excel Workbook Preview</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: Calibri, "Segoe UI", Arial, sans-serif;
    background: #E8EEF5;
    color: #1A202C;
    padding: 18px;
  }}
  .excel-win {{
    max-width: 1244px;
    margin: 0 auto;
    background: #FFFFFF;
    border: 1px solid #94A3B8;
    border-radius: 8px;
    overflow: hidden;
    box-shadow: 0 10px 28px rgba(15, 23, 42, 0.16);
  }}
  .titlebar {{
    background: #1B365D;
    color: #FFFFFF;
    padding: 9px 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12.5px;
  }}
  .titlebar .brand {{
    display: flex;
    align-items: center;
    gap: 9px;
    font-weight: 700;
  }}
  .xls-badge {{
    background: #107C41;
    color: #FFFFFF;
    font-weight: 800;
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 4px;
    letter-spacing: 0.04em;
  }}
  .titlebar .meta {{
    font-size: 11px;
    color: #CBD5E1;
  }}
  .formula-bar {{
    background: #F8FAFC;
    border-bottom: 1px solid #CBD5E1;
    display: flex;
    align-items: center;
    font-size: 12px;
    height: 28px;
  }}
  .name-box {{
    width: 68px;
    text-align: center;
    font-weight: 700;
    color: #1B365D;
    border-right: 1px solid #CBD5E1;
    line-height: 28px;
  }}
  .fx-label {{
    padding: 0 10px;
    color: #64748B;
    font-style: italic;
    font-weight: 700;
    border-right: 1px solid #CBD5E1;
    line-height: 28px;
  }}
  .fx-formula {{
    padding: 0 12px;
    font-family: Consolas, "Courier New", monospace;
    color: #0F172A;
    font-size: 11.5px;
    flex: 1;
  }}
  .fx-hint {{
    padding-right: 12px;
    font-size: 11px;
    color: #475569;
  }}
  .sheet-section {{
    padding: 12px 14px 10px;
  }}
  .sheet-divider {{
    background: #F1F5F9;
    border-top: 2px solid #1B365D;
    border-bottom: 1px solid #CBD5E1;
    padding: 5px 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 11.5px;
    font-weight: 700;
    color: #1B365D;
  }}
  .sheet-divider span.pill {{
    background: #EDF2F7;
    border: 1px solid #93C5FD;
    color: #1E40AF;
    font-weight: 600;
    font-size: 10.5px;
    padding: 1px 8px;
    border-radius: 999px;
  }}
  .banner {{
    background: #1B365D;
    color: #FFFFFF;
    padding: 7px 12px;
    font-size: 14px;
    font-weight: 700;
  }}
  .subbanner {{
    background: #2C5282;
    color: #E2E8F0;
    padding: 4px 12px;
    font-size: 10.5px;
    font-style: italic;
    margin-bottom: 10px;
  }}
  .kpi-row {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-bottom: 12px;
  }}
  .kpi-card {{
    border: 1px solid #CBD5E1;
    border-radius: 3px;
    overflow: hidden;
    text-align: center;
  }}
  .kpi-lbl {{
    background: #1B365D;
    color: #FFFFFF;
    font-size: 9.5px;
    font-weight: 700;
    letter-spacing: 0.05em;
    padding: 4px 6px;
  }}
  .kpi-val {{
    background: #F4F7FA;
    color: #1B365D;
    font-size: 18px;
    font-weight: 800;
    padding: 6px 6px 2px;
  }}
  .kpi-sub {{
    background: #F4F7FA;
    color: #4A5568;
    font-size: 9.5px;
    padding: 0 6px 5px;
  }}
  .exec-grid {{
    display: grid;
    grid-template-columns: 1.28fr 1fr;
    gap: 14px;
    align-items: start;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 10.5px;
  }}
  tr.col-letters th {{
    background: #E2E8F0;
    color: #475569;
    font-weight: 700;
    font-size: 9.5px;
    text-align: center;
    border: 1px solid #CBD5E1;
    padding: 2px 4px;
  }}
  tr.hdr th {{
    background: #1B365D;
    color: #FFFFFF;
    font-weight: 700;
    border: 1px solid #334155;
    padding: 5px 6px;
    white-space: nowrap;
  }}
  td {{
    border: 1px solid #D9D9D9;
    padding: 4.5px 6px;
    white-space: nowrap;
  }}
  td.rn {{
    background: #F1F5F9;
    color: #64748B;
    text-align: center;
    font-size: 9.5px;
    width: 24px;
    font-weight: 600;
  }}
  tr.zebra td:not(.rn):not(.inp):not(.st-ok):not(.st-pend) {{
    background: #F4F7FA;
  }}
  td.inp {{
    background: #EDF2F7;
    color: #1E3A8A;
    font-variant-numeric: tabular-nums;
  }}
  td.sharp {{
    font-weight: 700;
    color: #1D4ED8;
  }}
  td.al {{ text-align: left; }}
  td.ar {{ text-align: right; font-variant-numeric: tabular-nums; }}
  td.ac {{ text-align: center; }}
  td.bold {{ font-weight: 700; }}
  td.ev-pos {{ color: #0F5132; font-weight: 700; }}
  td.st-ok {{
    background: #D1E7DD;
    color: #0F5132;
    font-weight: 700;
  }}
  td.st-pend {{
    background: #FFF3CD;
    color: #664D03;
    font-weight: 700;
  }}
  tr.tot td {{
    font-weight: 700;
    border-top: 1.5px solid #1B365D;
    border-bottom: 3px double #1B365D;
    background: #F8FAFC;
  }}
  .tabs-bar {{
    background: #E2E8F0;
    border-top: 1px solid #94A3B8;
    padding: 0 12px;
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    height: 30px;
  }}
  .tabs {{
    display: flex;
    gap: 3px;
    align-items: flex-end;
  }}
  .tab {{
    font-size: 10.5px;
    padding: 5px 11px 4px;
    background: #F1F5F9;
    color: #475569;
    border: 1px solid #CBD5E1;
    border-bottom: none;
    border-radius: 4px 4px 0 0;
  }}
  .tab.active {{
    background: #FFFFFF;
    color: #1B365D;
    font-weight: 700;
    border-top: 2.5px solid #107C41;
  }}
  .tab.active2 {{
    background: #FFFFFF;
    color: #1B365D;
    font-weight: 700;
    border-top: 2.5px solid #2563EB;
  }}
  .tabs-note {{
    font-size: 10px;
    color: #475569;
    padding-bottom: 6px;
  }}
</style>
</head>
<body>
<div class="excel-win">
  <div class="titlebar">
    <div class="brand">
      <span class="xls-badge">XLSX</span>
      <span>NFL_3Book_Quant_Workbook_v2.xlsx &mdash; 6-Tab Formula-Driven NFL Quant Engine (DominicTheAnalyst)</span>
    </div>
    <div class="meta">v2.1 Calibrated &bull; 2024&ndash;2025 OOS Brier 0.25022 &bull; Live NOAA Weather</div>
  </div>
  <div class="formula-bar">
    <div class="name-box">O5</div>
    <div class="fx-label">fx</div>
    <div class="fx-formula">=F5*L5-1 &nbsp;&nbsp;|&nbsp;&nbsp; Best Retail (L5): =IF(COUNT(G5:I5)&gt;0,MAX(G5:I5),K5) &nbsp;&nbsp;|&nbsp;&nbsp; Qtr-Kelly (P5): =MIN(0.05,MAX(0,0.25*((L5-1)*F5-(1-F5))/MAX(L5-1,0.01)))</div>
    <div class="fx-hint">Live Excel Formulas</div>
  </div>

  <!-- PANEL 1: Executive_Summary -->
  <div class="sheet-section">
    <div class="banner">TAB 1 &bull; Executive_Summary &mdash; NFL Multi-Book Quant, Live NWS Weather &amp; Student-t Copula Dashboard (v2.1)</div>
    <div class="subbanner">FanDuel, DraftKings, BetMGM &amp; 2.5x Sharp Pinnacle vs Open-Source nflverse EPA &amp; Keyless NOAA api.weather.gov Stadium Forecasts</div>

    <div class="kpi-row">
      <div class="kpi-card">
        <div class="kpi-lbl">MARKETS AUDITED</div>
        <div class="kpi-val">42</div>
        <div class="kpi-sub">Game &amp; Prop Markets</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-lbl">PEAK SINGLE-BET EV</div>
        <div class="kpi-val">{peak_ev*100:+.1f}%</div>
        <div class="kpi-sub">Best Retail Edge vs Model</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-lbl">TOTAL SLATE STAKED</div>
        <div class="kpi-val">$200.00</div>
        <div class="kpi-sub">All-In Barbell Outlay</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-lbl">EXPECTED SLATE NET</div>
        <div class="kpi-val">+$14.82</div>
        <div class="kpi-sub">Student-t Portfolio EV</div>
      </div>
    </div>

    <div class="exec-grid">
      <div>
        <table>
          <tr class="col-letters">
            <th></th><th>A</th><th>B</th><th>C</th><th>D</th><th>E</th>
          </tr>
          <tr class="hdr">
            <th></th>
            <th class="al">Play_Selection</th>
            <th class="al">Best_Retail_Book</th>
            <th class="ar">Model_Cover_%</th>
            <th class="ar">Market_Fair_%</th>
            <th class="ar">Net_EV_%</th>
          </tr>
          {''.join(exec_rows_html)}
          <tr class="tot">
            <td class="rn">16</td>
            <td class="al">Top-6 Cohort Average</td>
            <td class="al"></td>
            <td class="ar">{avg_mod*100:.1f}%</td>
            <td class="ar">{avg_fair*100:.1f}%</td>
            <td class="ar ev-pos">{avg_ev*100:+.1f}%</td>
          </tr>
        </table>
      </div>
      <div>
        {chart_svg}
      </div>
    </div>
  </div>

  <!-- PANEL 2: 3Book_Validation_Board -->
  <div class="sheet-divider">
    <span>TAB 2 &bull; 3Book_Validation_Board &mdash; Multi-Book &amp; Sharp-Weighted Validation Matrix (Season 2026)</span>
    <span class="pill">Blue Cells (Cols G&ndash;J) = Interactive Decimal Odds Inputs &bull; Recalculates EV &amp; Kelly Live</span>
  </div>
  <div class="sheet-section" style="padding-top:8px;">
    <table style="font-size:9.8px;">
      <tr class="col-letters">
        <th></th><th>A</th><th>B</th><th>C</th><th>D</th><th>E</th><th>F</th><th>G</th><th>H</th><th>I</th><th>J</th><th>L</th><th>M</th><th>N</th><th>O</th><th>P</th><th>Q</th>
      </tr>
      <tr class="hdr">
        <th></th>
        <th class="al">Matchup</th>
        <th class="al">Market_Type</th>
        <th class="al">Selection</th>
        <th class="ar">Line</th>
        <th class="ar">Wx_Proj</th>
        <th class="ar">Model_%</th>
        <th class="ar">FanDuel</th>
        <th class="ar">DraftKings</th>
        <th class="ar">BetMGM</th>
        <th class="ar">Pinnacle*</th>
        <th class="ar">Best_Dec</th>
        <th class="al">Best_Book</th>
        <th class="ar">Fair_%</th>
        <th class="ar">Net_EV_%</th>
        <th class="ar">Qtr_Kelly</th>
        <th class="ac">Status</th>
      </tr>
      {''.join(board_rows_html)}
      <tr class="tot">
        <td class="rn">11</td>
        <td class="al" colspan="5">Board Averages / Peak Edge (Live Excel Formulas)</td>
        <td class="ar">{avg_mod*100:.1f}%</td>
        <td class="ar" colspan="4" style="color:#475569;font-weight:600;text-align:center;">*Pinnacle weighted 2.5x in no-vig fair prob</td>
        <td class="ar">{avg_best_dec:.3f}</td>
        <td class="al"></td>
        <td class="ar">{avg_fair*100:.1f}%</td>
        <td class="ar ev-pos">{peak_ev*100:+.1f}%</td>
        <td class="ar">{avg_kelly*100:.2f}%</td>
        <td class="ac"></td>
      </tr>
    </table>
  </div>

  <!-- Bottom 6-Tab Bar -->
  <div class="tabs-bar">
    <div class="tabs">
      <div class="tab active">Executive_Summary</div>
      <div class="tab active2">3Book_Validation_Board</div>
      <div class="tab">Recommended_Slips_SGPs</div>
      <div class="tab">NFLVerse_Team_Player</div>
      <div class="tab">Weather_AI_Scouting</div>
      <div class="tab">Sources_Setup_Guide</div>
    </div>
    <div class="tabs-note">apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator</div>
  </div>
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Actor #2: Dark-Mode NFL_Primetime_Bet_Card.html Preview
# ---------------------------------------------------------------------------

def _pct_bar(label: str, record: str, pct: float, bar_color: str = "#00D4AA") -> str:
    clamped = max(0.0, min(100.0, float(pct)))
    return (
        f'<div class="bar-row">'
        f'<span class="bar-lbl">{_esc(label)}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{clamped:.0f}%;background:{bar_color};"></div></div>'
        f'<span class="bar-val">{_esc(record)} ({clamped:.0f}%)</span>'
        f"</div>"
    )


def build_actor2_bet_card_html() -> str:
    """Self-contained replica of Actor #2 NFL_Primetime_Bet_Card.html with verified MIN @ NE TNF data."""
    singles = [
        {
            "pick_label": "Hunter Henry Over 24.5 Alt Rec Yds",
            "conviction_score": 87.5,
            "value_badge": "51% Win \u2022 +13.6% EV",
            "best_book": "FanDuel",
            "best_odds": "+124",
            "avg_odds": "+105",
            "units": 1.00,
            "l5_record": "5/5", "l5_pct": 100.0,
            "l10_record": "10/10", "l10_pct": 100.0,
            "sim_def_tier": "Top-10", "sim_def_record": "4/4", "sim_def_pct": 100.0,
            "pills": ["Snap 83%", "FTN 1st/2nd Read 69%", "TgtSh 21%"],
            "trend": "Live +105 (3 books) \u2022 1st/2nd Read 69% | TgtSh 21% | 6.6 YPT",
        },
        {
            "pick_label": "Jordan Mason Over 1.5 Rec Yds",
            "conviction_score": 86.6,
            "value_badge": "57% Win \u2022 +13.1% EV",
            "best_book": "FanDuel",
            "best_odds": "-102",
            "avg_odds": "-111",
            "units": 1.00,
            "l5_record": "5/5", "l5_pct": 100.0,
            "l10_record": "5/5", "l10_pct": 100.0,
            "sim_def_tier": "Bottom-10", "sim_def_record": "2/2", "sim_def_pct": 100.0,
            "pills": ["Snap 49%", "FTN 1st/2nd Read 55%", "TgtSh 3%"],
            "trend": "Live -111 (3 books) \u2022 1st/2nd Read 55% | TgtSh 3% | 8.3 YPT",
        },
        {
            "pick_label": "Aaron Jones Over 37.5 Rush Yds",
            "conviction_score": 81.5,
            "value_badge": "58% Win \u2022 +11.0% EV",
            "best_book": "DraftKings",
            "best_odds": "-109",
            "avg_odds": "-112",
            "units": 1.00,
            "l5_record": "5/5", "l5_pct": 100.0,
            "l10_record": "10/10", "l10_pct": 100.0,
            "sim_def_tier": "Mid-12", "sim_def_record": "6/6", "sim_def_pct": 100.0,
            "pills": ["Snap 65%", "Opp Box 19%", "MissTkl 11.2%"],
            "trend": "Live -112 (2 books) \u2022 Snap 65% | Box 19% | MissTkl 11.2%",
        },
        {
            "pick_label": "Rhamondre Stevenson Under 19.5 Rec Yds",
            "conviction_score": 80.7,
            "value_badge": "59% Win \u2022 +10.3% EV",
            "best_book": "FanDuel",
            "best_odds": "-113",
            "avg_odds": "-114",
            "units": 1.00,
            "l5_record": "5/5", "l5_pct": 100.0,
            "l10_record": "10/10", "l10_pct": 100.0,
            "sim_def_tier": "Top-10", "sim_def_record": "4/4", "sim_def_pct": 100.0,
            "pills": ["Snap 67%", "FTN 1st/2nd Read 52%", "TgtSh 10%"],
            "trend": "Live -114 (2 books) \u2022 1st/2nd Read 52% | TgtSh 10% | 6.6 YPT",
        },
        {
            "pick_label": "Jordan Addison Over 3.5 Receptions",
            "conviction_score": 75.2,
            "value_badge": "50% Win \u2022 +10.5% EV",
            "best_book": "BetMGM",
            "best_odds": "+120",
            "avg_odds": "+109",
            "units": 1.00,
            "l5_record": "4/5", "l5_pct": 80.0,
            "l10_record": "8/10", "l10_pct": 80.0,
            "sim_def_tier": "Bottom-10", "sim_def_record": "4/4", "sim_def_pct": 100.0,
            "pills": ["Snap 82%", "FTN 1st/2nd Read 64%", "TgtSh 18%"],
            "trend": "Live +109 (3 books) \u2022 1st/2nd Read 64% | TgtSh 18% | 8.3 YPT",
        },
    ]

    cards_html: list[str] = []
    for idx, s in enumerate(singles, start=1):
        pills_html = "".join(f'<span class="pill">{_esc(p)}</span>' for p in s["pills"])
        cards_html.append(
            f"""
            <div class="prop-card">
              <div class="prop-top">
                <div>
                  <span class="rank-chip">#{idx}</span>
                  <span class="pick-title">{_esc(s['pick_label'])}</span>
                </div>
                <span class="conv-chip">Conviction {s['conviction_score']:.1f}</span>
              </div>
              <div class="prop-meta">
                <span class="badge-ev">{_esc(s['value_badge'])}</span>
                <span class="odds-chip">{_esc(s['best_book'])} {_esc(s['best_odds'])} (Avg {_esc(s['avg_odds'])})</span>
                <span class="units-chip">{s['units']:.2f}u</span>
              </div>
              <div class="bars">
                {_pct_bar("L5", s['l5_record'], s['l5_pct'], "#00D4AA")}
                {_pct_bar("L10", s['l10_record'], s['l10_pct'], "#38BDF8")}
                {_pct_bar(f"Vs {s['sim_def_tier']}", s['sim_def_record'], s['sim_def_pct'], "#FFB703")}
              </div>
              <div class="pills">{pills_html}</div>
              <div class="trend-line">{_esc(s['trend'])}</div>
            </div>
            """
        )

    live_weights = [
        ("l5_hit", 22.0),
        ("l10_hit", 18.0),
        ("sim_def_hit", 18.0),
        ("usage_ftn", 16.0),
        ("def_matchup_pfr", 12.0),
        ("line_movement_clv", 8.0),
        ("weather_adj", 6.0),
    ]
    weights_chips = "".join(
        f'<span class="w-chip">{_esc(k)}: <strong>{v:.1f}%</strong></span>' for k, v in live_weights
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NFL Primetime Player Props &amp; Same-Book Copula SGP Bet Card</title>
<style>
  :root {{
    --bg: #0B132B;
    --panel: #131D38;
    --card: #1C2541;
    --border: #2C3E66;
    --teal: #00D4AA;
    --gold: #FFB703;
    --sky: #38BDF8;
    --text: #F1F5F9;
    --muted: #94A3B8;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
    padding: 20px;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  .hero {{
    background: linear-gradient(135deg, #131D38 0%, #1C2541 100%);
    border: 1px solid var(--border);
    border-top: 4px solid var(--teal);
    border-radius: 14px;
    padding: 18px 22px;
    margin-bottom: 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
  }}
  .eyebrow {{ color: var(--teal); font-size: 12px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }}
  .hero h1 {{ font-size: 24px; margin-top: 4px; }}
  .hero-sub {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
  .hero-links a {{
    display: inline-block; text-decoration: none; font-size: 12px; font-weight: 600;
    padding: 7px 12px; border-radius: 8px; margin-left: 8px;
    background: #243456; color: var(--text); border: 1px solid var(--border);
  }}
  .hero-links a.primary {{ background: var(--teal); color: #0B132B; border-color: var(--teal); }}
  .game-section {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px 20px;
    margin-bottom: 18px;
  }}
  .game-hdr {{ display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }}
  .slot-pill {{
    display: inline-block; background: rgba(0,212,170,0.14); color: var(--teal);
    border: 1px solid rgba(0,212,170,0.35); border-radius: 999px;
    font-size: 11px; font-weight: 700; padding: 3px 10px; margin-bottom: 6px;
  }}
  .game-hdr h2 {{ font-size: 20px; }}
  .wx-line {{ color: var(--muted); font-size: 13px; margin-top: 3px; }}
  .src-tag {{
    font-size: 11px; font-weight: 700; color: var(--sky);
    background: rgba(56,189,248,0.12); border: 1px solid rgba(56,189,248,0.3);
    padding: 4px 10px; border-radius: 6px;
  }}
  .inj-strip {{
    background: rgba(255,183,3,0.08); border-left: 3px solid var(--gold);
    padding: 8px 12px; border-radius: 6px; font-size: 12.5px; color: #E2E8F0; margin-bottom: 14px;
  }}
  .cards-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 13px; margin-bottom: 15px; }}
  .prop-card {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 13px 15px;
  }}
  .prop-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 8px; }}
  .rank-chip {{
    display: inline-block; background: var(--teal); color: #0B132B; font-weight: 800;
    font-size: 11.5px; padding: 2px 7px; border-radius: 6px; margin-right: 5px;
  }}
  .pick-title {{ font-weight: 700; font-size: 14px; }}
  .conv-chip {{
    font-size: 11px; font-weight: 700; color: var(--gold);
    background: rgba(255,183,3,0.12); border: 1px solid rgba(255,183,3,0.3);
    padding: 2px 7px; border-radius: 6px; white-space: nowrap;
  }}
  .prop-meta {{ display: flex; flex-wrap: wrap; gap: 5px; align-items: center; margin-bottom: 9px; font-size: 11.5px; }}
  .badge-ev {{ background: rgba(0,212,170,0.18); color: var(--teal); font-weight: 700; padding: 3px 8px; border-radius: 6px; }}
  .odds-chip {{ background: #101930; color: var(--text); padding: 3px 8px; border-radius: 6px; border: 1px solid var(--border); }}
  .units-chip {{ background: #243456; color: #FFFFFF; font-weight: 700; padding: 3px 7px; border-radius: 6px; }}
  .bars {{ margin: 8px 0 9px; }}
  .bar-row {{ display: grid; grid-template-columns: 78px 1fr 82px; align-items: center; gap: 7px; font-size: 11px; margin-bottom: 5px; }}
  .bar-lbl {{ color: var(--muted); font-weight: 600; white-space: nowrap; }}
  .bar-track {{ height: 7px; background: #0E172E; border-radius: 999px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 999px; }}
  .bar-val {{ text-align: right; color: #CBD5E1; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .pills {{ display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }}
  .pill {{ font-size: 10.5px; background: #101930; border: 1px solid #2A3B63; color: #CBD5E1; padding: 2px 8px; border-radius: 999px; }}
  .trend-line {{ font-size: 11px; color: var(--muted); border-top: 1px solid #243456; padding-top: 7px; }}
  .sgp-box {{
    background: linear-gradient(135deg, #172342 0%, #1C2B4D 100%);
    border: 1px solid var(--teal); border-radius: 12px; padding: 14px 18px; margin-bottom: 13px;
  }}
  .sgp-hdr {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 9px; }}
  .sgp-tag {{ font-size: 11px; font-weight: 800; color: var(--teal); letter-spacing: 0.06em; }}
  .sgp-hdr h3 {{ font-size: 17px; margin-top: 2px; }}
  .sgp-legs {{ list-style: none; margin-bottom: 9px; }}
  .sgp-legs li {{
    display: flex; justify-content: space-between; padding: 5px 0;
    border-bottom: 1px solid rgba(148,163,184,0.15); font-size: 13.5px;
  }}
  .leg-odds {{ color: var(--gold); font-weight: 700; }}
  .sgp-foot {{ display: flex; flex-wrap: wrap; gap: 16px; font-size: 12px; color: var(--muted); }}
  .brief-box {{ background: #0F1830; border: 1px solid var(--border); border-radius: 10px; padding: 11px 15px; }}
  .brief-lbl {{ font-size: 11px; font-weight: 700; color: var(--sky); letter-spacing: 0.05em; margin-bottom: 4px; }}
  .brief-box p {{ font-size: 12.8px; color: #E2E8F0; }}
  .audit-panel {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    padding: 16px 20px; margin-bottom: 12px;
  }}
  .audit-kpis {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin: 10px 0; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 9px 12px; }}
  .kpi-lbl {{ font-size: 10.5px; color: var(--muted); text-transform: uppercase; }}
  .kpi-val {{ font-size: 17px; font-weight: 800; color: var(--teal); margin-top: 3px; }}
  .weights-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }}
  .w-chip {{ font-size: 11.5px; background: #101930; border: 1px solid var(--border); padding: 3px 9px; border-radius: 6px; color: #CBD5E1; }}
  .footer {{ text-align: center; font-size: 11.5px; color: var(--muted); padding: 6px 0 2px; }}
  .footer a {{ color: var(--teal); text-decoration: none; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div>
      <div class="eyebrow">Dominic The Analyst &bull; NFL Player Props Hit Rate, FTN Usage &amp; SGP API</div>
      <h1>NFL Primetime Bet Card &amp; Same-Book Copula SGP</h1>
      <div class="hero-sub">Zero-Key Multi-Book Snapshot Feed &bull; Mode: top5_cards_and_sgp &bull; Feed: LIVE_GITHUB_RADAR</div>
    </div>
    <div class="hero-links">
      <a href="{YOUTUBE_URL}">YouTube Shorts (@dominictheanalyst)</a>
      <a class="primary" href="{ACTOR1_URL}">Full-Slate 6-Tab Excel Engine (Actor #1)</a>
    </div>
  </header>

  <section class="game-section">
    <div class="game-hdr">
      <div>
        <span class="slot-pill">TNF &bull; WEEK 14</span>
        <h2>MIN @ NE &mdash; Thursday Night Football</h2>
        <div class="wx-line">Gillette Stadium &bull; 38F &bull; 3 mph wind (Partly Cloudy) &bull; 468 Real Sportsbook Quotes Scanned</div>
      </div>
      <div class="src-tag">ZERO-KEY LIVE SNAPSHOT</div>
    </div>
    <div class="inj-strip"><strong>Injury Status:</strong> No major confirmed skill-position inactives flagged.</div>

    <div class="cards-grid">
      {''.join(cards_html)}
    </div>

    <div class="sgp-box">
      <div class="sgp-hdr">
        <div>
          <span class="sgp-tag">SAME-BOOK STUDENT-T (DF=5) COPULA SGP</span>
          <h3>2-Leg DraftKings SGP &mdash; +239</h3>
        </div>
        <span class="badge-ev">34% Win &bull; +13.8% EV</span>
      </div>
      <ul class="sgp-legs">
        <li><span>Jordan Mason Over 1.5 Rec Yds</span><span class="leg-odds">-112</span></li>
        <li><span>Aaron Jones Over 37.5 Rush Yds</span><span class="leg-odds">-109</span></li>
      </ul>
      <div class="sgp-foot">
        <span>40,000 Antithetic Draws</span>
        <span>Dynamic Haircut: 3.8%</span>
        <span>Stake: 0.25u</span>
      </div>
    </div>

    <div class="brief-box">
      <div class="brief-lbl">QUANT SCOUTING BRIEF (DETERMINISTIC_QUANT)</div>
      <p>Vikings at Patriots (TNF) at Gillette Stadium (38F, 3 mph wind): Top conviction anchor is Hunter Henry Over 24.5 Alt Rec Yds (51% model win, +13.6% EV on FanDuel, L10 10/10, conviction 87.5). Top correlated ticket is 2-Leg DraftKings SGP at +239 (34% Student-t Copula win, 3.8% haircut).</p>
    </div>
  </section>

  <section class="audit-panel">
    <div class="eyebrow">Verified Tuesday nflverse Unit Audit &amp; Bounded Brier Calibration (alpha=0.08)</div>
    <div class="audit-kpis">
      <div class="kpi"><div class="kpi-lbl">Graded Games</div><div class="kpi-val">0</div></div>
      <div class="kpi"><div class="kpi-lbl">Singles Record</div><div class="kpi-val">0-0-0</div></div>
      <div class="kpi"><div class="kpi-lbl">Copula SGP</div><div class="kpi-val">0-0-0</div></div>
      <div class="kpi"><div class="kpi-lbl">Total Net Units</div><div class="kpi-val">+0.00u</div></div>
      <div class="kpi"><div class="kpi-lbl">Audited ROI</div><div class="kpi-val">+0.0%</div></div>
      <div class="kpi"><div class="kpi-lbl">Brier Score</div><div class="kpi-val">0.0000</div></div>
    </div>
    <div class="weights-row">{weights_chips}</div>
  </section>

  <footer class="footer">
    Paper-tracked quantitative analytics for educational and research purposes only. Verify live sportsbook pricing before wagering.<br />
    API &amp; MCP: <a href="{ACTOR2_URL}">nfl-player-props-hit-rate-sgp-picks</a> &bull;
    Full-Slate Simulator: <a href="{ACTOR1_URL}">nfl-odds-prop-sgp-calculator</a>
  </footer>
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Pure-Pillow Fallback (for minimal Linux/CI containers without Chromium/Edge)
# ---------------------------------------------------------------------------

def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["segoeuib.ttf", "calibrib.ttf", "arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else ["segoeui.ttf", "calibri.ttf", "arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _pillow_fallback_actor1(out_png: Path) -> tuple[int, int]:
    w, h = 1280, 760
    im = Image.new("RGB", (w, h), (244, 247, 250))
    d = ImageDraw.Draw(im)
    f_title = _load_font(22, bold=True)
    f_hdr = _load_font(15, bold=True)
    f_body = _load_font(14, bold=False)

    d.rectangle([0, 0, w, 62], fill=(27, 54, 93))
    d.text((24, 18), "NFL 3-Book Quant Excel Engine (v2.1) — Executive_Summary & 3Book_Validation_Board", fill=(255, 255, 255), font=f_title)
    rows = _actor1_sample_rows()
    y = 90
    d.rectangle([24, y, w - 24, y + 36], fill=(44, 82, 130))
    d.text((36, y + 8), "Matchup | Selection | Model % | FanDuel | DraftKings | BetMGM | Pinnacle | Best Book | Net EV % | Status", fill=(255, 255, 255), font=f_hdr)
    y += 42
    for idx, r in enumerate(rows):
        bg = (255, 255, 255) if idx % 2 == 0 else (237, 242, 247)
        d.rectangle([24, y, w - 24, y + 40], fill=bg, outline=(203, 213, 225))
        line = (
            f"{r['matchup']}  |  {r['selection']}  |  {r['model_prob']*100:.1f}%  |  "
            f"FD {r['fd']:.3f}  DK {r['dk']:.3f}  MGM {r['mgm']:.3f}  Pin {r['pin']:.3f}  |  "
            f"{r['best_book']}  |  {r['net_ev']*100:+.1f}%  |  {r['status']}"
        )
        d.text((36, y + 11), line, fill=(26, 32, 44), font=f_body)
        y += 46

    out_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_png, format="PNG", optimize=True)
    return im.size


def _pillow_fallback_actor2(out_png: Path) -> tuple[int, int]:
    w, h = 1200, 760
    im = Image.new("RGB", (w, h), (11, 19, 43))
    d = ImageDraw.Draw(im)
    f_title = _load_font(22, bold=True)
    f_hdr = _load_font(15, bold=True)
    f_body = _load_font(14, bold=False)

    d.rectangle([0, 0, w, 66], fill=(19, 29, 56))
    d.rectangle([0, 0, w, 5], fill=(0, 212, 170))
    d.text((24, 20), "DominicTheAnalyst — NFL Primetime Bet Card & Same-Book Student-t Copula SGP (MIN @ NE TNF)", fill=(241, 245, 249), font=f_title)
    picks = [
        "#1 Hunter Henry Over 24.5 Alt Rec Yds  |  Conviction 87.5  |  51% Win • +13.6% EV  |  FanDuel +124  |  L10 10/10",
        "#2 Jordan Mason Over 1.5 Rec Yds  |  Conviction 86.6  |  57% Win • +13.1% EV  |  FanDuel -102  |  L5 5/5",
        "#3 Aaron Jones Over 37.5 Rush Yds  |  Conviction 81.5  |  58% Win • +11.0% EV  |  DraftKings -109  |  L10 10/10",
        "#4 Rhamondre Stevenson Under 19.5 Rec Yds  |  Conviction 80.7  |  59% Win • +10.3% EV  |  FanDuel -113  |  L10 10/10",
        "#5 Jordan Addison Over 3.5 Receptions  |  Conviction 75.2  |  50% Win • +10.5% EV  |  BetMGM +120  |  L10 8/10",
    ]
    y = 96
    for p in picks:
        d.rounded_rectangle([24, y, w - 24, y + 66], radius=10, fill=(28, 37, 65), outline=(44, 62, 102))
        d.text((40, y + 22), p, fill=(241, 245, 249), font=f_body)
        y += 80
    d.rounded_rectangle([24, y + 12, w - 24, y + 116], radius=10, fill=(23, 35, 66), outline=(0, 212, 170), width=2)
    d.text((40, y + 28), "SAME-BOOK STUDENT-T (DF=5) COPULA SGP: 2-Leg DraftKings SGP (+239 | 34% Win • +13.8% EV)", fill=(0, 212, 170), font=f_hdr)
    d.text((40, y + 62), "Legs: Jordan Mason Over 1.5 Rec Yds (-112) + Aaron Jones Over 37.5 Rush Yds (-109) | 40,000 Draws | 3.8% Haircut | 0.25u", fill=(226, 232, 240), font=f_body)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_png, format="PNG", optimize=True)
    return im.size


def export_previews(out_dir: Path, bet_card_html_path: Path | None = None) -> dict[str, tuple[Path, tuple[int, int]]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    actor1_png = out_dir / "actor1_excel_preview.png"
    actor2_png = out_dir / "actor2_bet_card_preview.png"

    browser = _find_headless_browser()
    actor1_html = build_actor1_excel_preview_html()
    actor2_html = (
        bet_card_html_path.read_text(encoding="utf-8")
        if bet_card_html_path and bet_card_html_path.exists()
        else build_actor2_bet_card_html()
    )

    if browser:
        size1 = _render_html_with_browser(
            browser=browser,
            html_text=actor1_html,
            out_png=actor1_png,
            bg_rgb=(232, 238, 245),
            viewport_w=1320,
            viewport_h=1200,
            target_width=1280,
            pad_px=20,
        )
        size2 = _render_html_with_browser(
            browser=browser,
            html_text=actor2_html,
            out_png=actor2_png,
            bg_rgb=(11, 19, 43),
            viewport_w=1200,
            viewport_h=1750,
            target_width=1200,
            pad_px=20,
        )
    else:
        size1 = _pillow_fallback_actor1(actor1_png)
        size2 = _pillow_fallback_actor2(actor2_png)

    return {
        "actor1": (actor1_png, size1),
        "actor2": (actor2_png, size2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export headless preview PNGs for Actor #1 and Actor #2.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "assets",
        help="Target output directory (default: assets/)",
    )
    parser.add_argument(
        "--bet-card-html",
        type=Path,
        default=None,
        help="Optional existing NFL_Primetime_Bet_Card.html to render directly for Actor #2.",
    )
    args = parser.parse_args()

    results = export_previews(args.out_dir, bet_card_html_path=args.bet_card_html)
    for key, (path, size) in results.items():
        kb = path.stat().st_size / 1024.0
        print(f"[OK] {key}: {path.name} ({size[0]}x{size[1]}, {kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
