#!/usr/bin/env python3
"""
Standalone 60-second 16:9 (1920x1080) Evergreen "Hub Video" Generator for DominicTheAnalyst.

Renders:
  1. Six 1920x1080 landscape presentation slides via headless Chrome/Chromium
     (NEVER invokes msedge.exe) with a pure-Pillow fallback (`--no-chrome`),
     compositing assets/actor1_excel_preview.png and high-res crops of
     assets/actor2_bet_card_preview.png.
  2. Voiceover audio via Gemini TTS (`Charon`) defaulting to free-tier `GEMINI_API_KEY`
     with an optional local-only override `HUB_VIDEO_GEMINI_API_KEY` (never used in
     GitHub Actions and never logged or committed), cleaned via pitch-preserving
     `atempo` + static-gain `clean_pcm_audio()` (never `ffmpeg loudnorm`).
  3. Syllable-weighted DP midpoint silence-valley synced MP4 exported to
     `reports/hub_video_nfl_quant_explainer.mp4` (gitignored via `reports/*.mp4`).
  4. Ready-to-upload metadata markdown exported to
     `reports/hub_video_upload_metadata.md` with SEO title, top-2-line clickable
     Actor #2 / Actor #1 / GitHub ledger links, chapter timestamps, and pinned comment.

Does NOT auto-upload to YouTube. Inspect the rendered MP4 before manual upload.
"""

from __future__ import annotations

import argparse
from array import array
import base64
import html
import io
import json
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

from PIL import Image, ImageDraw

from render_and_upload_short import (
    PLAYLIST_TITLE,
    TTS_SAMPLE_RATE,
    USER_AGENT,
    _resolve_ffmpeg,
    apply_tempo_to_pcm,
    clean_pcm_audio,
    compute_n_scene_durations,
    detect_silence_valleys,
    ensure_playlist_and_add_video,
    fit_font,
    load_font,
    tts_pronunciation_text,
)

HUB_WIDTH = 1920
HUB_HEIGHT = 1080
HUB_DEFAULT_DURATION = 58.0
HUB_VIDEO_TITLE = "Run Free Zero-Key NFL Props, Stadium Weather & SGP Excel Models in 10 Seconds"

ACTOR2_HUB_URL = (
    "https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks"
    "?utm_source=youtube&utm_medium=hub_video&utm_campaign=nfl_quant"
)
ACTOR1_HUB_URL = (
    "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator"
    "?utm_source=youtube&utm_medium=hub_video&utm_campaign=nfl_quant"
)
GITHUB_LEDGER_URL = "https://github.com/DominicTheAnalyst/nfl-quant-weekly-radar"

HUB_ALLOWED_NUMBERS = {
    0.0, 0.08, 0.32, 1.0, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 10.0, 12.0, 15.0, 62.7, 100.0, 40000.0,
}

HUB_DEFAULT_TAGS = [
    "NFL betting model",
    "NFL player props",
    "Same Game Parlay",
    "Student-t Copula",
    "NFL weather model",
    "Excel sports betting",
    "Apify",
    "nflverse",
    "FTN charting",
]

# 4 valid >=10s YouTube chapter groups mapped onto the 6 synced scenes
HUB_CHAPTER_GROUPS = [
    ("Intro & Actor #2: Zero-Key Primetime Props", (0, 1)),
    ("Same-Book Student-t (df=5) Copula SGP", (2,)),
    ("Actor #1: 6-Tab Excel & NOAA Stadium Wind", (3,)),
    ("Free 3-Step Launch, Tuesday Audit & Links", (4, 5)),
]


def _esc(val: object) -> str:
    return html.escape(str(val if val is not None else ""))


def resolve_hub_tts_key() -> tuple[str, str]:
    """
    Resolve TTS API key in memory only (never logged or persisted).
    Priority: local-only HUB_VIDEO_GEMINI_API_KEY -> default free-tier GEMINI_API_KEY -> none.
    """
    override = os.environ.get("HUB_VIDEO_GEMINI_API_KEY", "").strip()
    if override:
        return override, "HUB_VIDEO_GEMINI_API_KEY"
    free_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if free_key:
        return free_key, "GEMINI_API_KEY"
    return "", "none"


def build_hub_narration_segments() -> list[str]:
    """Return fact-locked 6-beat evergreen narration (~162 words -> ~55-59s at 1.10x tempo)."""
    return [
        (
            "Run both NFL quant engines free in 10 seconds—zero API keys, zero code, "
            "and live multi-book sportsbook math."
        ),
        (
            "First is Actor 2, our zero-key Primetime Props API. Click Start to scan 4 major sportsbooks "
            "with nflverse snap counts, FTN first-read usage, Bayesian shrinkage, and Composite Conviction scores."
        ),
        (
            "Inside the dark-mode bet card, 40,000 antithetic Student-t Copula draws price 2- and 3-leg "
            "same-game parlays on a single real sportsbook using dynamic correlation haircuts instead of naive math."
        ),
        (
            "Second is Actor 1, the 6-tab Excel workbook. It combines keyless NOAA wind—where 15 mph wind "
            "hits the Under at 62.7 percent—with 2.5x sharp Pinnacle fair odds and live Quarter-Kelly formulas."
        ),
        (
            "Every locked pick archives before kickoff in our public GitHub ledger and grades every Tuesday "
            "with alpha 0.08 Brier calibration. Tap either link below, click Start free, and download your model."
        ),
        (
            "All 3 clickable links—Actor 2, Actor 1 Excel, and the public Tuesday ledger—"
            "sit right in the top 2 lines of the description below."
        ),
    ]


def verify_hub_narration_segments(segments: object) -> tuple[bool, str]:
    """Validate 6-beat count, word count range, numeric whitelist, and clickable CTA presence."""
    if not isinstance(segments, list) or len(segments) != 6:
        return False, "segment count != 6"
    if not all(isinstance(s, str) and s.strip() for s in segments):
        return False, "empty or non-string segment"

    joined = " ".join(s.strip() for s in segments)
    wc = len(joined.split())
    if wc < 120 or wc > 195:
        return False, f"word count out of range ({wc})"

    unwrapped = re.sub(r"(?<=\d),(?=\d{3}\b)", "", joined)
    for tok in re.findall(r"\d+(?:\.\d+)?", unwrapped):
        num = float(tok)
        if not any(abs(num - a) <= 1e-6 for a in HUB_ALLOWED_NUMBERS):
            return False, f"unverified number '{tok}'"

    lower = joined.lower()
    for required in ("actor 2", "actor 1", "tuesday", "description"):
        if required not in lower:
            return False, f"missing required reference '{required}'"
    return True, "ok"


def _find_chrome_browser() -> str | None:
    """Locate Chrome/Chromium ONLY (NEVER invoke msedge.exe on Windows)."""
    for name in ("chrome", "google-chrome", "chromium", "chromium-browser"):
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

    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def _b64_png_uri(png_path: Path) -> str:
    raw = png_path.read_bytes()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _prepare_preview_crops(assets_dir: Path, tmp_dir: Path) -> dict[str, Path]:
    """Prepare full Actor #1 PNG plus high-res top/bottom zoom crops of Actor #2 Bet Card."""
    actor1_path = assets_dir / "actor1_excel_preview.png"
    actor2_path = assets_dir / "actor2_bet_card_preview.png"
    if not actor1_path.exists():
        raise FileNotFoundError(f"Missing Actor #1 preview PNG: {actor1_path}")
    if not actor2_path.exists():
        raise FileNotFoundError(f"Missing Actor #2 preview PNG: {actor2_path}")

    props_crop_path = tmp_dir / "actor2_props_crop.png"
    sgp_audit_crop_path = tmp_dir / "actor2_sgp_audit_crop.png"

    with Image.open(actor2_path) as im2:
        rgb2 = im2.convert("RGB")
        w2, h2 = rgb2.size
        top_cut = min(h2, int(round(h2 * 0.616)))  # ~901 of 1462: clean dark gap below Top-5 Props Grid
        bot_start = max(0, int(round(h2 * 0.612)))  # ~895 of 1462: clean dark gap above Copula SGP panel
        rgb2.crop((0, 0, w2, top_cut)).save(props_crop_path, format="PNG", optimize=True)
        rgb2.crop((0, bot_start, w2, h2)).save(sgp_audit_crop_path, format="PNG", optimize=True)

    return {
        "actor1_full": actor1_path,
        "actor2_full": actor2_path,
        "actor2_props": props_crop_path,
        "actor2_sgp_audit": sgp_audit_crop_path,
    }


def _slide_shell_html(step_num: int, total_steps: int, eyebrow: str, body_html: str) -> str:
    pct = int(round(100.0 * step_num / max(1, total_steps)))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 1920px;
    height: 1080px;
    overflow: hidden;
    background: radial-gradient(circle at 18% 15%, #162447 0%, #0B132B 58%, #070D1F 100%);
    color: #F8FAFC;
    font-family: "Segoe UI", "DejaVu Sans", Arial, sans-serif;
  }}
  .top-track {{
    width: 1920px;
    height: 10px;
    background: #1C2541;
  }}
  .top-bar {{
    width: {pct}%;
    height: 10px;
    background: linear-gradient(90deg, #00D4AA 0%, #00F5C4 100%);
  }}
  .frame {{
    width: 1920px;
    height: 1070px;
    padding: 44px 68px 40px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .hdr {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 22px;
  }}
  .eyebrow {{
    color: #00F5C4;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }}
  .step-pill {{
    background: #142240;
    border: 2px solid #2E4570;
    color: #CBD5E1;
    border-radius: 999px;
    padding: 8px 22px;
    font-size: 20px;
    font-weight: 700;
  }}
  .hero-title {{
    font-size: 66px;
    line-height: 1.08;
    font-weight: 900;
    letter-spacing: -0.02em;
    color: #FFFFFF;
  }}
  .accent {{ color: #00F5C4; }}
  .gold {{ color: #FFD166; }}
  .hero-sub {{
    margin-top: 14px;
    font-size: 27px;
    color: #A9BCD0;
    font-weight: 500;
  }}
  .split-2 {{
    display: grid;
    grid-template-columns: 1.05fr 1fr;
    gap: 34px;
    margin-top: 26px;
    flex: 1;
    min-height: 0;
  }}
  .demo-layout {{
    display: grid;
    grid-template-columns: 1.72fr 1fr;
    gap: 34px;
    flex: 1;
    min-height: 0;
    align-items: stretch;
  }}
  .panel {{
    background: rgba(20, 34, 64, 0.86);
    border: 2px solid #30476E;
    border-radius: 22px;
    padding: 24px 26px;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }}
  .panel-hi {{
    border-color: #00D4AA;
    box-shadow: 0 18px 46px rgba(0, 0, 0, 0.38);
  }}
  .shot-wrap {{
    flex: 1;
    min-height: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    background: #0A1022;
    border-radius: 14px;
    padding: 12px;
    border: 1px solid #263A60;
    overflow: hidden;
  }}
  .shot-wrap img {{
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
    border-radius: 10px;
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.45);
  }}
  .panel-cap {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 14px;
  }}
  .tag {{
    display: inline-block;
    background: #103537;
    border: 2px solid #00D4AA;
    color: #4CE8C8;
    font-size: 18px;
    font-weight: 800;
    padding: 5px 14px;
    border-radius: 999px;
    letter-spacing: 0.04em;
  }}
  .tag-gold {{
    background: #382D16;
    border-color: #FFD166;
    color: #FFD166;
  }}
  .rail-title {{
    font-size: 38px;
    font-weight: 850;
    line-height: 1.16;
    margin-bottom: 18px;
    color: #FFFFFF;
  }}
  .kpi-list {{
    display: flex;
    flex-direction: column;
    gap: 16px;
    flex: 1;
    justify-content: center;
  }}
  .kpi-item {{
    background: #111930;
    border: 2px solid #2A3F66;
    border-left: 6px solid #00D4AA;
    border-radius: 14px;
    padding: 16px 20px;
  }}
  .kpi-item.gold-l {{ border-left-color: #FFD166; }}
  .kpi-item h4 {{
    font-size: 24px;
    font-weight: 800;
    color: #FFFFFF;
    margin-bottom: 4px;
  }}
  .kpi-item p {{
    font-size: 20px;
    color: #B6C7DC;
    line-height: 1.3;
  }}
  .badges-row {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 20px;
    margin-top: 22px;
  }}
  .trust-badge {{
    background: #103537;
    border: 2px solid #00D4AA;
    border-radius: 16px;
    padding: 16px 22px;
    text-align: center;
    font-size: 23px;
    font-weight: 800;
    color: #E6FFFA;
  }}
  .steps-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 28px;
    margin-top: 24px;
    flex: 1;
  }}
  .step-card {{
    background: #162240;
    border: 2px solid #35507D;
    border-radius: 22px;
    padding: 30px 28px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .step-num {{
    width: 64px;
    height: 64px;
    border-radius: 16px;
    background: #00F5C4;
    color: #0B132B;
    font-size: 34px;
    font-weight: 900;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 18px;
  }}
  .step-card h3 {{
    font-size: 34px;
    font-weight: 850;
    margin-bottom: 12px;
    color: #FFFFFF;
  }}
  .step-card p {{
    font-size: 23px;
    line-height: 1.4;
    color: #C2D2E6;
  }}
  .audit-strip {{
    margin-top: 24px;
    background: #103537;
    border: 3px solid #00F5C4;
    border-radius: 20px;
    padding: 22px 30px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .audit-strip .left h3 {{
    font-size: 29px;
    font-weight: 850;
    color: #00F5C4;
  }}
  .audit-strip .left p {{
    font-size: 21px;
    color: #E2E8F0;
    margin-top: 4px;
  }}
  .cta-top {{
    background: linear-gradient(135deg, #103537 0%, #162447 100%);
    border: 4px solid #00F5C4;
    border-radius: 28px;
    padding: 40px 48px;
    margin-top: 8px;
  }}
  .cta-links {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 24px;
    margin-top: 28px;
  }}
  .link-box {{
    background: #0D1730;
    border: 2px solid #00D4AA;
    border-radius: 18px;
    padding: 22px 24px;
  }}
  .link-box .num {{
    color: #FFD166;
    font-size: 19px;
    font-weight: 800;
    letter-spacing: 0.06em;
  }}
  .link-box h4 {{
    color: #FFFFFF;
    font-size: 27px;
    font-weight: 850;
    margin: 8px 0 6px;
  }}
  .link-box p {{
    color: #9FB4CE;
    font-size: 19px;
  }}
  .end-safe-note {{
    margin-top: 34px;
    text-align: center;
    font-size: 24px;
    font-weight: 700;
    color: #4CE8C8;
  }}
  .foot {{
    margin-top: 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 18px;
    color: #7A8AA6;
  }}
</style>
</head>
<body>
  <div class="top-track"><div class="top-bar"></div></div>
  <div class="frame">
    <div>
      <div class="hdr">
        <div class="eyebrow">{_esc(eyebrow)}</div>
        <div class="step-pill">PART {step_num} OF {total_steps} &bull; @dominictheanalyst</div>
      </div>
    </div>
    {body_html}
    <div class="foot">
      <span>Paper-tracked quantitative analytics for educational and research purposes only.</span>
      <span>apify.com/dominic_the_analyst &bull; github.com/DominicTheAnalyst</span>
    </div>
  </div>
</body>
</html>
"""


def build_hub_scene_html_list(crops: dict[str, Path]) -> list[str]:
    uri_a1 = _b64_png_uri(crops["actor1_full"])
    uri_a2_props = _b64_png_uri(crops["actor2_props"])
    uri_a2_sgp = _b64_png_uri(crops["actor2_sgp_audit"])

    s1 = _slide_shell_html(
        1, 6, "DOMINIC THE ANALYST • NFL QUANT TOOLKIT",
        f"""
        <div>
          <div class="hero-title">Run Both NFL Quant Engines <span class="accent">Free in 10 Seconds</span></div>
          <div class="hero-sub">Zero API keys required for Primetime Props &bull; Live NOAA Weather &bull; Formula-Driven 6-Tab Excel</div>
        </div>
        <div class="split-2">
          <div class="panel panel-hi">
            <div class="panel-cap">
              <span class="tag">ACTOR #2 • ZERO-KEY PRIMETIME PROPS &amp; SGP</span>
              <span class="tag tag-gold">TOP-5 + COPULA SGP</span>
            </div>
            <div class="shot-wrap"><img src="{uri_a2_props}" alt="Actor 2 Preview" /></div>
          </div>
          <div class="panel panel-hi">
            <div class="panel-cap">
              <span class="tag">ACTOR #1 • 6-TAB EXCEL &amp; WEATHER ENGINE</span>
              <span class="tag tag-gold">LIVE FORMULAS (.XLSX)</span>
            </div>
            <div class="shot-wrap"><img src="{uri_a1}" alt="Actor 1 Excel Preview" /></div>
          </div>
        </div>
        <div class="badges-row">
          <div class="trust-badge">$0 API KEYS NEEDED TO START</div>
          <div class="trust-badge">LIVE NOAA + NFLVERSE + FTN</div>
          <div class="trust-badge">PUBLIC TUESDAY GITHUB AUDIT</div>
        </div>
        """,
    )

    s2 = _slide_shell_html(
        2, 6, "ACTOR #2 • ZERO-KEY PRIMETIME PROPS, HIT RATES & FTN USAGE",
        f"""
        <div class="demo-layout">
          <div class="panel panel-hi">
            <div class="panel-cap">
              <span class="tag">NFL_Primetime_Bet_Card.html (TOP-5 PROPS)</span>
              <span class="tag tag-gold">4-BOOK LIVE SNAPSHOT</span>
            </div>
            <div class="shot-wrap"><img src="{uri_a2_props}" alt="Actor 2 Props Grid" /></div>
          </div>
          <div class="panel">
            <div class="rail-title">Zero-Key <span class="accent">Primetime Props</span> Engine</div>
            <div class="kpi-list">
              <div class="kpi-item">
                <h4>4 Major US Sportsbooks</h4>
                <p>FanDuel, DraftKings, BetMGM &amp; Caesars scanned pre-kickoff with best-book line shopping.</p>
              </div>
              <div class="kpi-item">
                <h4>Zero-Target Snap-Count Filter</h4>
                <p>Left-joins nflverse snap counts so 0-target active games count honestly (40%+ L5 snap floor).</p>
              </div>
              <div class="kpi-item gold-l">
                <h4>FTN 1st/2nd Read &amp; Box Rates</h4>
                <p>Combines FTN charting, L5/L10 hit rates, and vs-similar-defense splits.</p>
              </div>
              <div class="kpi-item">
                <h4>Bayesian Shrinkage &amp; Conviction</h4>
                <p>Shrinks model cover probabilities toward no-vig consensus and ranks 0-100 Conviction.</p>
              </div>
            </div>
          </div>
        </div>
        """,
    )

    s3 = _slide_shell_html(
        3, 6, "ACTOR #2 • SAME-BOOK STUDENT-T (DF=5) COPULA SGP",
        f"""
        <div class="demo-layout">
          <div class="panel panel-hi">
            <div class="panel-cap">
              <span class="tag">SAME-BOOK STUDENT-T COPULA &amp; BRIER AUDIT</span>
              <span class="tag tag-gold">40,000 ANTITHETIC DRAWS</span>
            </div>
            <div class="shot-wrap"><img src="{uri_a2_sgp}" alt="Actor 2 Copula SGP" /></div>
          </div>
          <div class="panel">
            <div class="rail-title">Correlated <span class="accent">Same-Book SGP</span> Pricing</div>
            <div class="kpi-list">
              <div class="kpi-item">
                <h4>40,000 Antithetic Student-t Draws</h4>
                <p>Heavy-tailed df=5 copula captures QB/WR and game-script correlation accurately.</p>
              </div>
              <div class="kpi-item gold-l">
                <h4>One Real Sportsbook Per Ticket</h4>
                <p>Only prices 2- and 3-leg SGPs on a single sportsbook carrying every leg.</p>
              </div>
              <div class="kpi-item">
                <h4>Dynamic Correlation Haircut</h4>
                <p>Correlation-proportional 2%-20% shading replaces fake independent parlay math.</p>
              </div>
              <div class="kpi-item">
                <h4>Dark-Mode HTML + MCP API</h4>
                <p>Download clean HTML Bet Cards or query live JSON directly from AI agents.</p>
              </div>
            </div>
          </div>
        </div>
        """,
    )

    s4 = _slide_shell_html(
        4, 6, "ACTOR #1 • 6-TAB EXCEL (.XLSX), NOAA WIND & 3-BOOK EV",
        f"""
        <div class="demo-layout">
          <div class="panel panel-hi">
            <div class="panel-cap">
              <span class="tag">NFL_3Book_Quant_Workbook_v2.xlsx</span>
              <span class="tag tag-gold">LIVE FORMULA CELLS</span>
            </div>
            <div class="shot-wrap"><img src="{uri_a1}" alt="Actor 1 Excel Workbook" /></div>
          </div>
          <div class="panel">
            <div class="rail-title">Full-Slate <span class="accent">6-Tab Excel</span> Simulator</div>
            <div class="kpi-list">
              <div class="kpi-item gold-l">
                <h4>Keyless NOAA Stadium Wind</h4>
                <p>15+ mph outdoor wind hits the Under at 62.7% (-0.32 pts per mph above 12 mph).</p>
              </div>
              <div class="kpi-item">
                <h4>2.5x Sharp Pinnacle Fair Odds</h4>
                <p>Compares FanDuel, DraftKings &amp; BetMGM directly against Pinnacle-weighted fair probability.</p>
              </div>
              <div class="kpi-item">
                <h4>Editable Live Excel Formulas</h4>
                <p>Edit blue decimal-odds input cells to recalculate Net EV% and Quarter-Kelly live.</p>
              </div>
              <div class="kpi-item">
                <h4>6 Complete Analytical Tabs</h4>
                <p>Executive Summary, 3-Book Board, SGP Auditor, NFLverse Stats, Weather &amp; Setup Guide.</p>
              </div>
            </div>
          </div>
        </div>
        """,
    )

    s5 = _slide_shell_html(
        5, 6, "PUBLIC TUESDAY AUDIT • 3-STEP 10-SECOND FREE LAUNCH",
        """
        <div>
          <div class="hero-title">How to Run Both Models <span class="accent">Right Now</span></div>
          <div class="hero-sub">Every locked pick is archived before kickoff and graded every Tuesday against official nflverse box scores</div>
        </div>
        <div class="steps-grid">
          <div class="step-card">
            <div>
              <div class="step-num">1</div>
              <h3>Open Top-2 Links Below</h3>
              <p>Click Actor #2 for Zero-Key Primetime Props &amp; SGP, or Actor #1 for the Full-Slate 6-Tab Excel model.</p>
            </div>
            <span class="tag">CLICKABLE IN DESCRIPTION</span>
          </div>
          <div class="step-card">
            <div>
              <div class="step-num">2</div>
              <h3>Click Start (Free Tier)</h3>
              <p>Use Apify's free monthly platform credit with default settings—zero Odds API key required for Actor #2.</p>
            </div>
            <span class="tag tag-gold">RUNS IN ~10 SECONDS</span>
          </div>
          <div class="step-card">
            <div>
              <div class="step-num">3</div>
              <h3>Download Card or .XLSX</h3>
              <p>Save your Dark-Mode Bet Card HTML, 6-Tab formula Excel workbook, or connect via MCP server.</p>
            </div>
            <span class="tag">EXCEL + HTML + JSON/MCP</span>
          </div>
        </div>
        <div class="audit-strip">
          <div class="left">
            <h3>100% PUBLIC TUESDAY UNIT LEDGER &amp; SELF-CALIBRATION</h3>
            <p>Graded at official multi-book Avg Odds with snap-count void rules &amp; bounded alpha=0.08 Brier updates.</p>
          </div>
          <span class="tag tag-gold">GITHUB.COM/DOMINICTHEANALYST</span>
        </div>
        """,
    )

    s6 = _slide_shell_html(
        6, 6, "CLICKABLE LINKS RIGHT BELOW THIS VIDEO",
        """
        <div class="cta-top">
          <div class="hero-title" style="font-size:56px;">All 3 Clickable Links Are in the <span class="accent">Top 2 Lines Below</span></div>
          <div class="hero-sub" style="margin-top:10px;">Bookmark this video whenever you tap in from a Weather, Primetime, or Tuesday Audit Short</div>
          <div class="cta-links">
            <div class="link-box">
              <div class="num">LINK #1 • ZERO-KEY API</div>
              <h4>Actor #2: Primetime Props &amp; SGP</h4>
              <p>Top-5 Conviction Cards + 40k Student-t Same-Book Copula SGP</p>
            </div>
            <div class="link-box">
              <div class="num">LINK #2 • 6-TAB EXCEL (.XLSX)</div>
              <h4>Actor #1: Weather &amp; 3-Book EV</h4>
              <p>NOAA Wind Adjustments, 2.5x Pinnacle Fair Odds &amp; Quarter-Kelly</p>
            </div>
            <div class="link-box">
              <div class="num">LINK #3 • PUBLIC LEDGER</div>
              <h4>GitHub Tuesday Audit</h4>
              <p>Immutable Pre-Kickoff Picks, Unit P&amp;L &amp; Bounded Brier Weights</p>
            </div>
          </div>
        </div>
        <div class="end-safe-note">Subscribe to @dominictheanalyst for Weekly NOAA Wind, Primetime 5-Pick Locks &amp; Tuesday Audits</div>
        <div style="height: 240px;"></div>
        """,
    )

    return [s1, s2, s3, s4, s5, s6]


def _render_html_slide_chrome(browser: str, html_text: str, out_png: Path) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp).resolve()
        profile_dir = tmp_dir / "chrome_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        html_path = tmp_dir / "slide.html"
        raw_png = tmp_dir / "raw.png"
        html_path.write_text(html_text, encoding="utf-8")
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
            f"--window-size={HUB_WIDTH},{HUB_HEIGHT}",
            f"--screenshot={raw_png}",
            html_path.as_uri(),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        if not raw_png.exists():
            raise RuntimeError(f"Headless Chrome did not create screenshot at {raw_png}")
        with Image.open(raw_png) as im:
            rgb = im.convert("RGB")
            if rgb.size != (HUB_WIDTH, HUB_HEIGHT):
                rgb = rgb.resize((HUB_WIDTH, HUB_HEIGHT), Image.Resampling.LANCZOS)
            out_png.parent.mkdir(parents=True, exist_ok=True)
            rgb.save(out_png, format="PNG", optimize=True)


def _paste_fitted_image(canvas: Image.Image, img_path: Path, box: tuple[int, int, int, int]) -> None:
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    with Image.open(img_path) as src:
        rgb = src.convert("RGB")
        scale = min(bw / float(rgb.width), bh / float(rgb.height))
        nw = max(1, int(round(rgb.width * scale)))
        nh = max(1, int(round(rgb.height * scale)))
        resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
        px = x1 + (bw - nw) // 2
        py = y1 + (bh - nh) // 2
        canvas.paste(resized, (px, py))


def render_hub_scenes_pillow(crops: dict[str, Path], out_dir: Path) -> list[Path]:
    """Pure-Pillow 1920x1080 fallback renderer when Chrome is unavailable or --no-chrome is set."""
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("DOMINIC THE ANALYST • NFL QUANT TOOLKIT", "Run Both NFL Quant Engines Free in 10 Seconds", "Zero API Keys • Live NOAA + nflverse • Public Tuesday Audit", [crops["actor2_props"], crops["actor1_full"]]),
        ("ACTOR #2 • ZERO-KEY PRIMETIME PROPS", "4-Book Snapshot + FTN Usage & Conviction", "FanDuel • DraftKings • BetMGM • Caesars • 40%+ Snap Filter", [crops["actor2_props"]]),
        ("ACTOR #2 • SAME-BOOK COPULA SGP", "40,000 Antithetic Student-t (df=5) Draws", "Single Real Sportsbook • 2%-20% Correlation Haircut • MCP API", [crops["actor2_sgp_audit"]]),
        ("ACTOR #1 • 6-TAB EXCEL & WEATHER ENGINE", "Live NOAA Wind + 2.5x Pinnacle Fair Odds", "15+ mph Wind = 62.7% Under • Editable Quarter-Kelly Formulas", [crops["actor1_full"]]),
        ("PUBLIC TUESDAY AUDIT • 3-STEP LAUNCH", "Click Links -> Start Free -> Download Model", "Archived Pre-Kickoff • Graded Tuesdays • alpha=0.08 Brier Calibration", []),
        ("CLICKABLE LINKS IN TOP 2 LINES BELOW", "Actor #2 • Actor #1 Excel • GitHub Ledger", "Bookmark this video whenever you tap in from a Short • @dominictheanalyst", []),
    ]
    paths: list[Path] = []
    for idx, (eyebrow, title, sub, imgs) in enumerate(specs, start=1):
        im = Image.new("RGB", (HUB_WIDTH, HUB_HEIGHT), "#0B132B")
        draw = ImageDraw.Draw(im)
        draw.rectangle([(0, 0), (HUB_WIDTH, 10)], fill="#1C2541")
        draw.rectangle([(0, 0), (int(round(HUB_WIDTH * idx / 6.0)), 10)], fill="#00F5C4")

        draw.text((72, 48), eyebrow, fill="#00F5C4", font=fit_font(draw, eyebrow, 1500, 26, 16, bold=True))
        draw.text((72, 92), title, fill="#FFFFFF", font=fit_font(draw, title, 1776, 58, 28, bold=True))
        draw.text((72, 168), sub, fill="#A9BCD0", font=fit_font(draw, sub, 1776, 28, 16, bold=False))

        if len(imgs) == 2:
            draw.rounded_rectangle([(72, 232), (936, 972)], radius=20, fill="#142240", outline="#00D4AA", width=3)
            draw.rounded_rectangle([(984, 232), (1848, 972)], radius=20, fill="#142240", outline="#00D4AA", width=3)
            _paste_fitted_image(im, imgs[0], (92, 252, 916, 952))
            _paste_fitted_image(im, imgs[1], (1004, 252, 1828, 952))
        elif len(imgs) == 1:
            draw.rounded_rectangle([(72, 232), (1260, 972)], radius=20, fill="#142240", outline="#00D4AA", width=3)
            _paste_fitted_image(im, imgs[0], (92, 252, 1240, 952))
            draw.rounded_rectangle([(1296, 232), (1848, 972)], radius=20, fill="#162240", outline="#30476E", width=3)
            draw.text((1330, 280), f"PART {idx} OF 6", fill="#FFD166", font=load_font(26, bold=True))
            draw.text((1330, 340), "Verified Quantitative Pipeline", fill="#FFFFFF", font=fit_font(draw, "Verified Quantitative Pipeline", 480, 32, 18, bold=True))
            draw.text((1330, 410), "Zero API keys needed on Actor #2", fill="#4CE8C8", font=fit_font(draw, "Zero API keys needed on Actor #2", 480, 24, 15, bold=False))
        else:
            draw.rounded_rectangle([(72, 240), (1848, 690)], radius=24, fill="#103537", outline="#00F5C4", width=4)
            draw.text((120, 310), "1. Actor #2: Zero-Key Primetime Props & Copula SGP", fill="#FFFFFF", font=load_font(38, bold=True))
            draw.text((120, 410), "2. Actor #1: 6-Tab Formula Excel & NOAA Wind Model", fill="#FFFFFF", font=load_font(38, bold=True))
            draw.text((120, 510), "3. Public GitHub Tuesday Unit Audit & Brier Ledger", fill="#FFD166", font=load_font(38, bold=True))

        draw.text((72, 1020), "Paper-tracked quantitative analytics for educational purposes only.", fill="#7A8AA6", font=load_font(20, bold=False))
        out_p = out_dir / f"hub_scene_{idx}.png"
        im.save(out_p, format="PNG", optimize=True)
        paths.append(out_p)
    return paths


def render_hub_scenes(assets_dir: Path, out_dir: Path, use_chrome: bool = True) -> tuple[list[Path], str]:
    """Render all 6 1920x1080 Hub Video scene PNGs (headless Chrome first, Pillow fallback)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        crops = _prepare_preview_crops(assets_dir, Path(tmp))
        browser = _find_chrome_browser() if use_chrome else None
        if browser:
            try:
                html_slides = build_hub_scene_html_list(crops)
                paths: list[Path] = []
                for idx, slide_html in enumerate(html_slides, start=1):
                    out_p = out_dir / f"hub_scene_{idx}.png"
                    _render_html_slide_chrome(browser, slide_html, out_p)
                    paths.append(out_p)
                return paths, "chrome"
            except Exception as exc:
                print(f"[Warn] Headless Chrome render failed ({exc}); falling back to Pillow.")
        return render_hub_scenes_pillow(crops, out_dir), "pillow"


def _extract_pcm_from_inline_audio(inline_data: dict) -> tuple[bytes, int]:
    """Decode base64 inlineData audio into raw 16-bit mono PCM bytes and sample rate."""
    raw_bytes = base64.b64decode(inline_data["data"])
    mime = str(inline_data.get("mimeType") or "").lower()
    if "wav" in mime or raw_bytes[:4] == b"RIFF":
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            return wf.readframes(wf.getnframes()), (wf.getframerate() or TTS_SAMPLE_RATE)
    rate_match = re.search(r"rate=(\d+)", mime)
    sample_rate = int(rate_match.group(1)) if rate_match else TTS_SAMPLE_RATE
    return raw_bytes, sample_rate


def synthesize_hub_tts(
    narration: str,
    wav_path: Path,
    tempo: float = 1.10,
    voice: str = "Charon",
    tts_model: str = "gemini-3.8-flash-tts",
) -> tuple[bool, str]:
    """Synthesize Hub Video TTS using HUB_VIDEO_GEMINI_API_KEY (optional local override) or free-tier GEMINI_API_KEY."""
    api_key, key_source = resolve_hub_tts_key()
    if not api_key:
        return False, key_source

    spoken = tts_pronunciation_text(narration)
    body = {
        "contents": [{"role": "user", "parts": [{"text": spoken}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    data_bytes = json.dumps(body).encode("utf-8")

    model_candidates: list[str] = []
    for m in (tts_model, "gemini-2.5-flash-tts", "gemini-2.5-flash-preview-tts", "gemini-3.8-flash-lite-tts"):
        if m and m not in model_candidates:
            model_candidates.append(m)

    is_vertex_express = api_key.startswith("AQ.")
    endpoints: list[tuple[str, str]] = []
    for m in model_candidates:
        endpoints.append((m, f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"))
    if is_vertex_express:
        for m in model_candidates:
            endpoints.append((m, f"https://aiplatform.googleapis.com/v1beta1/publishers/google/models/{m}:generateContent"))
            endpoints.append((m, f"https://aiplatform.googleapis.com/v1/publishers/google/models/{m}:generateContent"))

    last_err = "unknown error"
    for model_name, url in endpoints:
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=data_bytes,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": USER_AGENT,
                    "x-goog-api-key": api_key,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))
                parts = resp_data["candidates"][0]["content"]["parts"]
                audio_part = next((p["inlineData"] for p in parts if isinstance(p, dict) and "inlineData" in p), None)
                if not audio_part:
                    last_err = f"{model_name}: response missing inlineData audio"
                    break
                raw_pcm, pcm_rate = _extract_pcm_from_inline_audio(audio_part)
                sped_pcm = apply_tempo_to_pcm(raw_pcm, tempo=tempo, sample_rate=pcm_rate)
                cleaned_pcm = clean_pcm_audio(sped_pcm, sample_rate=pcm_rate)
                wav_path.parent.mkdir(parents=True, exist_ok=True)
                with wave.open(str(wav_path), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(pcm_rate)
                    wf.writeframes(cleaned_pcm)
                print(f"[TTS] Synthesized Hub Video voiceover via {model_name} ({key_source}).")
                return True, key_source
            except urllib.error.HTTPError as exc:
                err_snippet = ""
                try:
                    err_snippet = exc.read().decode("utf-8", errors="replace").replace("\n", " ")[:180]
                except Exception:
                    pass
                last_err = f"{model_name} HTTP {exc.code}: {err_snippet}"
                if exc.code in (429, 503) and attempt == 0:
                    time.sleep(3)
                    continue
                if exc.code in (400, 403, 404):
                    break  # Try next endpoint/model candidate
                print(f"[Info] Hub TTS skipped ({last_err} via {key_source}); building clean silent 16:9 MP4.")
                return False, key_source
            except Exception as exc:
                last_err = f"{model_name}: {exc}"
                print(f"[Info] Hub TTS skipped ({last_err} via {key_source}); building clean silent 16:9 MP4.")
                return False, key_source
    print(f"[Info] Hub TTS skipped ({last_err} via {key_source}); building clean silent 16:9 MP4.")
    return False, key_source


def prepare_reused_audio_wav(src_path: Path, dst_wav: Path) -> Path:
    """Copy a WAV or extract 24kHz mono 16-bit PCM WAV from an existing MP4 without calling TTS."""
    src = Path(src_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio source not found for --reuse-audio: {src}")
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".wav":
        if src.resolve() != dst_wav.resolve():
            shutil.copyfile(src, dst_wav)
        return dst_wav
    ffmpeg_bin = _resolve_ffmpeg()
    subprocess.run(
        [
            ffmpeg_bin, "-y",
            "-i", str(src.resolve()),
            "-vn",
            "-ac", "1",
            "-ar", str(TTS_SAMPLE_RATE),
            "-c:a", "pcm_s16le",
            str(dst_wav.resolve()),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return dst_wav


def compute_guided_scene_durations(
    wav_path: Path,
    cut_targets: list[float],
    n_scenes: int = 6,
    min_ms: int = 140,
    max_snap_sec: float = 2.5,
) -> list[float]:
    """
    Snap each target boundary timestamp strictly to the nearest monotonic >= min_ms
    silence valley midpoint in wav_path so cuts land cleanly at true end-of-sentence pauses.
    """
    expected_cuts = n_scenes - 1
    if len(cut_targets) != expected_cuts:
        raise ValueError(f"Expected {expected_cuts} cut targets for {n_scenes} scenes, got {len(cut_targets)}")

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or TTS_SAMPLE_RATE
        raw = wf.readframes(wf.getnframes())
    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    total_dur = len(samples) / float(rate)

    valleys, _, _ = detect_silence_valleys(samples, rate, min_ms=min_ms)
    valley_mids = [v[3] for v in valleys]

    min_scene = 1.0
    boundaries = [0.0]
    for idx, target in enumerate(cut_targets):
        rem_scenes = n_scenes - (idx + 1)
        lo_bound = boundaries[-1] + min_scene
        hi_bound = total_dur - rem_scenes * min_scene
        eligible = [ct for ct in valley_mids if lo_bound <= ct <= hi_bound and abs(ct - target) <= max_snap_sec]
        if eligible:
            chosen = min(eligible, key=lambda ct: abs(ct - target))
        else:
            chosen = max(lo_bound, min(hi_bound, float(target)))
        boundaries.append(round(chosen, 3))
    boundaries.append(round(total_dur, 3))

    return [round(boundaries[i + 1] - boundaries[i], 3) for i in range(n_scenes)]


def build_valid_youtube_chapters(durations: list[float]) -> list[tuple[int, str, float]]:
    """
    Group the 6 scene durations into valid YouTube chapters where every chapter
    has duration >= 10.0s (both float and rounded integer MM:SS delta).
    Returns [(start_sec_int, title, chapter_dur_sec), ...].
    """
    total_dur = sum(durations)
    starts: list[float] = [0.0]
    for d in durations:
        starts.append(starts[-1] + d)

    raw_chapters: list[tuple[int, str]] = []
    if len(durations) == 6:
        for title, idxs in HUB_CHAPTER_GROUPS:
            sec_int = 0 if idxs[0] == 0 else int(round(starts[idxs[0]]))
            raw_chapters.append((sec_int, title))
    else:
        for idx, st in enumerate(starts[:-1]):
            raw_chapters.append((0 if idx == 0 else int(round(st)), f"Section {idx + 1}"))

    # Enforce YouTube's strict >=10s per chapter rule by merging any <10s chapter cleanly
    merged: list[tuple[int, str]] = [raw_chapters[0]]
    for sec_int, title in raw_chapters[1:]:
        if (sec_int - merged[-1][0]) >= 10 and (total_dur - sec_int) >= 10.0:
            merged.append((sec_int, title))

    result: list[tuple[int, str, float]] = []
    for i, (st_sec, title) in enumerate(merged):
        end_t = float(merged[i + 1][0]) if i + 1 < len(merged) else total_dur
        result.append((st_sec, title, round(end_t - float(st_sec), 2)))
    return result


def build_16x9_mp4(
    scene_paths: list[Path],
    segments: list[str],
    wav_path: Path | None,
    mp4_path: Path,
    default_duration: float = HUB_DEFAULT_DURATION,
    cut_targets: list[float] | None = None,
) -> list[float]:
    ffmpeg_bin = _resolve_ffmpeg()
    has_audio = bool(wav_path and wav_path.exists())
    if has_audio and wav_path and cut_targets:
        durations = compute_guided_scene_durations(wav_path, cut_targets, n_scenes=len(scene_paths))
    else:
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
            f"[{idx}:v]scale=2880:1620,"
            f"zoompan=z='1+0.025*min(1,on/{frames})':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={HUB_WIDTH}x{HUB_HEIGHT}:fps={fps},"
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
    filter_parts.append(f"color=c=0x1C2541:s={HUB_WIDTH}x10:r={fps}[track]")
    filter_parts.append(f"color=c=0x00F5C4:s={HUB_WIDTH}x10:r={fps}[bar]")
    filter_parts.append("[vcat][track]overlay=x=0:y=0:shortest=1[vtr]")
    filter_parts.append(
        f"[vtr][bar]overlay=x='-{HUB_WIDTH}+{HUB_WIDTH}*min(1,t/{total_dur:.3f})':y=0:shortest=1,format=yuv420p[vout]"
    )

    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map", "[vout]",
            "-map", f"{audio_idx}:a",
            "-t", f"{total_dur:.3f}",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-r", str(fps),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-shortest",
            "-movflags", "+faststart",
            str(mp4_path),
        ]
    )
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return durations


def _fmt_mmss(sec: float) -> str:
    whole = max(0, int(round(sec)))
    return f"{whole // 60}:{whole % 60:02d}"


def write_hub_upload_metadata(out_md: Path, durations: list[float], segments: list[str]) -> str:
    """Export SEO title, top-2-line clickable links, valid >=10s chapters, and pinned-comment copy."""
    chapters = build_valid_youtube_chapters(durations)
    chapter_lines = [f"{_fmt_mmss(st_sec)} {title}" for st_sec, title, _ in chapters]
    tags_csv = ", ".join(HUB_DEFAULT_TAGS)

    total_sec = sum(durations)
    md = f"""# 16:9 Hub Video Upload Metadata (Manual Inspection & Opt-In Upload)

> Inspect `reports/hub_video_nfl_quant_explainer.mp4` locally before uploading (`--upload-youtube` is strictly opt-in).

## SEO Video Title (`{len(HUB_VIDEO_TITLE)}` / 100 chars)

```text
{HUB_VIDEO_TITLE}
```

## YouTube Description (Top-2-Line Clickable Links Above the Fold)

```text
Actor #2 (Free Zero-Key Primetime Props, FTN Usage & Copula SGP): {ACTOR2_HUB_URL}
Actor #1 (6-Tab NFL Weather, 3-Book EV & Kelly Excel Model): {ACTOR1_HUB_URL}
Public Tuesday Unit Audit & Calibration Ledger (GitHub): {GITHUB_LEDGER_URL}

If you tapped in from a Weather, Primetime 5-Pick, or Tuesday Unit Audit Short, here is how to run both production NFL quantitative engines yourself in ~10 seconds on Apify's free tier (zero Odds API key required for Actor #2).

Chapters ({total_sec:.1f}s total):
{chr(10).join(chapter_lines)}

What's Inside:
- Actor #2: 4-book pre-kickoff snapshot (FanDuel, DraftKings, BetMGM, Caesars), zero-target nflverse snap-count denominator, FTN 1st/2nd-read usage, Bayesian shrinkage, Composite Conviction ranking, and 40,000-draw Same-Book Student-t (df=5) Copula SGP with Dark-Mode Bet Card HTML + MCP API.
- Actor #1: Full-slate 6-tab formula-driven Excel (.xlsx) workbook combining keyless NOAA hourly stadium wind (>=15 mph hits Under at 62.7%, -0.32 pts/mph above 12 mph), 2.5x sharp Pinnacle fair probability, and editable Quarter-Kelly staking.
- Public Audit: Immutable pre-kickoff pick locks graded every Tuesday against official nflverse box scores with bounded alpha=0.08 Brier calibration.

Disclaimer: Paper-tracked quantitative analytics for educational and research purposes only. Verify live sportsbook pricing before wagering.

#NFLBetting #NFLProps #SameGameParlay #SportsBettingModel #NFLAnalytics #ExcelModel #nflverse
```

## Pinned Comment Copy (Paste & Pin Immediately After Upload)

```text
All 3 clickable tools from the video:
1) Zero-Key Primetime Props, FTN Usage & Same-Book Copula SGP (Actor #2): {ACTOR2_HUB_URL}
2) Full-Slate 6-Tab Formula Excel & NOAA Stadium Wind Model (Actor #1): {ACTOR1_HUB_URL}
3) Public Tuesday Unit Ledger & Brier Calibration Weights (GitHub): {GITHUB_LEDGER_URL}

Which slate or market do you want added to the weekly Shorts next—TNF, SNF, MNF, or Sunday weather traps? Drop it below.
```

## YouTube Studio Upload & Funnel Checklist

- **Resolution / Runtime:** `1920x1080` (16:9 landscape, `30 fps`, `{total_sec:.1f}s`)
- **Category:** `Sports (17)`
- **Altered / Synthetic Content Disclosure:** Check **Yes** (AI voiceover)
- **Tags:** `{tags_csv}`
- **Shorts Related-Video Funnel:** After publishing, open YouTube Studio -> Shorts and set this video as the **Related video** on every Weather, Primetime, and Tuesday Audit Short, and pin it as your Channel Trailer.

## Fact-Locked Narration Script ({len(" ".join(segments).split())} Words)

{chr(10).join(f"{i}. {seg}" for i, seg in enumerate(segments, start=1))}
"""
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md, encoding="utf-8")
    return md


def parse_hub_metadata_for_upload(metadata_md: Path) -> dict:
    """Extract Title, Description, Tags, and Category ID from hub_video_upload_metadata.md."""
    txt = metadata_md.read_text(encoding="utf-8")
    code_blocks = re.findall(r"```text\r?\n(.*?)\r?\n```", txt, flags=re.DOTALL)
    title = code_blocks[0].strip() if len(code_blocks) >= 1 and code_blocks[0].strip() else HUB_VIDEO_TITLE
    description = code_blocks[1].strip() if len(code_blocks) >= 2 else ""

    tags_match = re.search(r"-\s+\*\*Tags:\*\*\s+`([^`]+)`", txt)
    tags = [t.strip() for t in tags_match.group(1).split(",") if t.strip()] if tags_match else list(HUB_DEFAULT_TAGS)

    cat_match = re.search(r"-\s+\*\*Category:\*\*\s+`[^`]*\((\d+)\)`", txt)
    category_id = cat_match.group(1) if cat_match else "17"
    return {
        "title": title[:100],
        "description": description,
        "tags": tags,
        "category_id": category_id,
    }


def upload_hub_video_youtube(
    mp4_path: Path,
    metadata_md: Path,
    privacy: str = "public",
) -> str | None:
    """
    Opt-in YouTube Data API v3 upload reusing the exact OAuth refresh-token flow
    from render_and_upload_short.py. Never wired into GitHub Actions workflows.
    """
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("[Skip] YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN not set; skipping Hub Video upload.")
        return None
    if not mp4_path.exists():
        raise FileNotFoundError(f"Hub Video MP4 not found for upload: {mp4_path}")
    if not metadata_md.exists():
        raise FileNotFoundError(f"Hub Video metadata markdown not found for upload: {metadata_md}")

    meta = parse_hub_metadata_for_upload(metadata_md)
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

    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": meta["category_id"],
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }
    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        data=json.dumps(body).encode("utf-8"),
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
    with urllib.request.urlopen(put_req, timeout=180) as resp:
        yt = json.loads(resp.read().decode("utf-8"))
    video_id = str(yt["id"])
    print(f"[Uploaded YouTube Hub Video] https://youtu.be/{video_id}")
    ensure_playlist_and_add_video(access_token, video_id, playlist_title=PLAYLIST_TITLE)
    return video_id


def run_hub_video_pipeline(
    assets_dir: Path,
    scenes_dir: Path,
    out_mp4: Path,
    out_metadata: Path,
    dry_run_video: bool = False,
    use_chrome: bool = True,
    tempo: float = 1.10,
    voice: str = "Charon",
    tts_model: str = "gemini-3.8-flash-tts",
    reuse_audio: Path | None = None,
    cut_targets: list[float] | None = None,
) -> dict:
    segments = build_hub_narration_segments()
    ok, reason = verify_hub_narration_segments(segments)
    if not ok:
        raise ValueError(f"Hub narration failed verification: {reason}")

    scene_paths, renderer = render_hub_scenes(assets_dir=assets_dir, out_dir=scenes_dir, use_chrome=use_chrome)
    wav_path = out_mp4.parent / "hub_video_audio.wav"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_audio_dir:
        active_wav: Path | None = None
        if reuse_audio is not None:
            tmp_wav = Path(tmp_audio_dir) / "reused_audio.wav"
            prepare_reused_audio_wav(reuse_audio, tmp_wav)
            active_wav = tmp_wav
            has_tts, key_source = True, f"reused:{reuse_audio.name}"
        elif dry_run_video:
            has_tts, key_source = False, "dry-run"
        else:
            has_tts, key_source = synthesize_hub_tts(
                " ".join(segments),
                wav_path,
                tempo=tempo,
                voice=voice,
                tts_model=tts_model,
            )
            active_wav = wav_path if has_tts else None

        durations = build_16x9_mp4(
            scene_paths=scene_paths,
            segments=segments,
            wav_path=active_wav,
            mp4_path=out_mp4,
            default_duration=HUB_DEFAULT_DURATION,
            cut_targets=cut_targets,
        )
    write_hub_upload_metadata(out_metadata, durations, segments)
    return {
        "renderer": renderer,
        "has_tts": has_tts,
        "key_source": key_source,
        "scene_paths": scene_paths,
        "durations": durations,
        "chapters": build_valid_youtube_chapters(durations),
        "total_duration": round(sum(durations), 3),
        "out_mp4": out_mp4,
        "out_metadata": out_metadata,
    }


def _parse_cut_targets(raw: str) -> list[float] | None:
    s = (raw or "").strip()
    if not s:
        return None
    return [float(tok.strip()) for tok in s.split(",") if tok.strip()]


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Render 60-second 1920x1080 NFL Quant Hub Video (opt-in upload).")
    parser.add_argument("--dry-run-video", action="store_true", help="Render silent 16:9 MP4 without TTS API calls.")
    parser.add_argument("--no-chrome", action="store_true", help="Use pure-Pillow fallback instead of headless Chrome.")
    parser.add_argument("--tempo", type=float, default=1.10, help="Pitch-preserving TTS tempo multiplier (default 1.10).")
    parser.add_argument("--voice", default="Charon", help="Gemini TTS prebuilt voice name (default Charon).")
    parser.add_argument("--tts-model", default="gemini-3.8-flash-tts", help="Gemini TTS model name.")
    parser.add_argument("--reuse-audio", default="", help="Optional existing WAV or MP4 audio source to remux with 0 TTS calls.")
    parser.add_argument("--cut-targets", default="", help="Optional comma-separated cut target timestamps in seconds (e.g. '7.1,18.0,28.0,39.8,46.5').")
    parser.add_argument("--upload-youtube", action="store_true", help="Opt-in upload to YouTube using YOUTUBE_* OAuth env vars.")
    parser.add_argument("--upload-only", action="store_true", help="Skip re-rendering and upload existing MP4 + metadata (requires --upload-youtube).")
    parser.add_argument("--privacy", choices=["public", "unlisted"], default="public", help="YouTube privacy status when --upload-youtube is set.")
    parser.add_argument("--assets-dir", default=str(repo_root / "assets"), help="Directory containing Actor #1 & #2 preview PNGs.")
    parser.add_argument("--scenes-dir", default=str(repo_root / "reports"), help="Directory for rendered 1920x1080 scene PNGs.")
    parser.add_argument("--out-mp4", default=str(repo_root / "reports" / "hub_video_nfl_quant_explainer.mp4"), help="Output MP4 path.")
    parser.add_argument("--out-metadata", default=str(repo_root / "reports" / "hub_video_upload_metadata.md"), help="Output upload metadata markdown path.")
    args = parser.parse_args()

    out_mp4 = Path(args.out_mp4)
    out_metadata = Path(args.out_metadata)

    if not args.upload_only:
        res = run_hub_video_pipeline(
            assets_dir=Path(args.assets_dir),
            scenes_dir=Path(args.scenes_dir),
            out_mp4=out_mp4,
            out_metadata=out_metadata,
            dry_run_video=args.dry_run_video,
            use_chrome=not args.no_chrome,
            tempo=args.tempo,
            voice=args.voice,
            tts_model=args.tts_model,
            reuse_audio=Path(args.reuse_audio) if args.reuse_audio.strip() else None,
            cut_targets=_parse_cut_targets(args.cut_targets),
        )
        print(
            f"[OK] Rendered 1920x1080 Hub Video ({res['renderer']}, tts={res['has_tts']} via {res['key_source']}): "
            f"{res['out_mp4']} ({res['out_mp4'].stat().st_size:,} bytes, total={res['total_duration']:.2f}s, "
            f"durations={res['durations']})"
        )
        print(f"[OK] Wrote upload metadata: {res['out_metadata']} (chapters={res['chapters']})")

    if args.upload_youtube:
        upload_hub_video_youtube(out_mp4, out_metadata, privacy=args.privacy)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
