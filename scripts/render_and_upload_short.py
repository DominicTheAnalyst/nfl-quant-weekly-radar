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
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

from PIL import Image, ImageDraw, ImageFont

USER_AGENT = "DominicTheAnalyst-ShortsPipeline/2.2"
PLAYLIST_TITLE = "Applied Quant Lab: NFL Weather & EV"
SAFE_X_MIN = 76
SAFE_X_MAX = 920
SAFE_WIDTH = SAFE_X_MAX - SAFE_X_MIN  # 844 px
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


def render_scene(
    payload: dict,
    out_png: Path,
    active_card: int | None,
    cta_highlight: bool,
    progress: float,
) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)

    # Top progress bar
    draw.rectangle([(0, 0), (1080, 18)], fill="#1C2541")
    fill_x = max(1, min(1080, int(round(1080 * progress))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    # Safe-zone header (x = 76..920, y = 90..246)
    week = payload.get("week")
    eyebrow = f"DOMINIC THE ANALYST  •  WEEK {week} NFL QUANT" if week else "DOMINIC THE ANALYST  •  NFL QUANT"
    f_badge = fit_font(draw, eyebrow, SAFE_WIDTH, 26, 16, bold=True)
    draw.text((SAFE_X_MIN, 90), eyebrow, fill="#00D4AA", font=f_badge)

    headline = payload.get("headline", "WIND vs. COLD: NFL TOTALS CHECK")
    f_title = fit_font(draw, headline, SAFE_WIDTH, 48, 26, bold=True)
    draw.text((SAFE_X_MIN, 132), headline, fill="#FFFFFF", font=f_title)

    sub_text = payload.get("subhead", "1,184-Game Model: 15+ mph Wind Hits UNDER 62.7% (Cold Alone Doesn't)")
    f_sub_hdr = fit_font(draw, sub_text, SAFE_WIDTH, 24, 15, bold=False)
    draw.text((SAFE_X_MIN, 198), sub_text, fill="#A9BCD0", font=f_sub_hdr)

    draw.line([(SAFE_X_MIN, 244), (SAFE_X_MAX, 244)], fill="#243456", width=2)

    # 4 matchup cards inside safe zone (x = 76..920, y = 262..1310)
    inner_left = SAFE_X_MIN + 26
    inner_right = SAFE_X_MAX - 26
    inner_width = inner_right - inner_left  # 792 px

    y = 262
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
            [(SAFE_X_MIN, y), (SAFE_X_MAX, y + 244)],
            radius=22,
            fill=card_fill,
            outline=card_outline,
            width=outline_w,
        )

        matchup_label = f"#{idx}  {g.get('matchup_nicknames') or g['matchup']}"
        delta_label = f"Total {adj:.1f} pt" if adj < 0 else "0.0 pt"
        f_matchup = fit_font(draw, matchup_label, 520, 34, 22, bold=True)
        f_delta = fit_font(draw, delta_label, 240, 32, 20, bold=True)
        draw.text((inner_left, y + 22), matchup_label, fill=title_color, font=f_matchup)

        delta_bbox = draw.textbbox((0, 0), delta_label, font=f_delta)
        delta_w = delta_bbox[2] - delta_bbox[0]
        draw.text((inner_right - delta_w, y + 24), delta_label, fill=delta_color, font=f_delta)

        total_line = g.get("total_line")
        if total_line is not None:
            ou_label = f"Vegas O/U {float(total_line):.1f}"
            f_ou = fit_font(draw, ou_label, 240, 22, 16, bold=False)
            ou_bbox = draw.textbbox((0, 0), ou_label, font=f_ou)
            draw.text((inner_right - (ou_bbox[2] - ou_bbox[0]), y + 68), ou_label, fill=muted_color, font=f_ou)

        venue_max_w = 510 if total_line is not None else inner_width
        venue_text = str(g["venue"])
        f_venue = fit_font(draw, venue_text, venue_max_w, 26, 17, bold=False)
        draw.text((inner_left, y + 76), venue_text, fill=venue_color, font=f_venue)

        if g.get("is_indoor"):
            wx_str = "Indoor / Controlled Roof"
        else:
            wx_str = f"{wind_mph:.0f} mph Wind  •  {g['temp_f']}°F  •  {g.get('forecast', '')}"
        f_wx = fit_font(draw, wx_str, inner_width, 24, 16, bold=False)
        draw.text((inner_left, y + 120), wx_str, fill=wx_color, font=f_wx)

        sig_text = str(g["signal"])
        pill_bg, pill_outline, pill_fg = _pill_colors(sig_text, wind_mph, is_dimmed)
        f_sig = fit_font(draw, sig_text, inner_width - 28, 22, 14, bold=True)
        sig_bbox = draw.textbbox((0, 0), sig_text, font=f_sig)
        sig_h = sig_bbox[3] - sig_bbox[1]
        pill_top = y + 172
        pill_bot = y + 224
        draw.rounded_rectangle(
            [(inner_left, pill_top), (inner_right, pill_bot)],
            radius=14,
            fill=pill_bg,
            outline=pill_outline,
            width=2,
        )
        text_y = pill_top + max(6, ((pill_bot - pill_top) - sig_h) // 2 - sig_bbox[1])
        draw.text((inner_left + 16, text_y), sig_text, fill=pill_fg, font=f_sig)

        y += 268

    # Emerald CTA Banner inside safe zone (x = 76..920, y = 1344..1510)
    cta_fill = "#00F5C4" if cta_highlight else "#00D4AA"
    cta_outline = "#FFFFFF" if cta_highlight else "#00D4AA"
    cta_outline_w = 5 if cta_highlight else 2
    draw.rounded_rectangle(
        [(SAFE_X_MIN, 1344), (SAFE_X_MAX, 1510)],
        radius=22,
        fill=cta_fill,
        outline=cta_outline,
        width=cta_outline_w,
    )

    cta_line1 = "6-TAB EXCEL (.XLSX) + 3-BOOK SGP ENGINE"
    cta_line2 = "Link on @dominictheanalyst  •  apify.com/dominic_the_analyst"
    f_cta1 = fit_font(draw, cta_line1, inner_width, 28, 18, bold=True)
    f_cta2 = fit_font(draw, cta_line2, inner_width, 25, 16, bold=True)

    center_x = (SAFE_X_MIN + SAFE_X_MAX) // 2
    b1 = draw.textbbox((0, 0), cta_line1, font=f_cta1)
    b2 = draw.textbbox((0, 0), cta_line2, font=f_cta2)
    draw.text((center_x - (b1[2] - b1[0]) // 2, 1378), cta_line1, fill="#0B132B", font=f_cta1)
    draw.text((center_x - (b2[2] - b2[0]) // 2, 1432), cta_line2, fill="#0B132B", font=f_cta2)

    img.save(out_png)


def render_scenes(payload: dict, reports_dir: Path) -> list[Path]:
    specs = [
        (0, False, 0.25),
        (1, False, 0.50),
        (2, False, 0.75),
        (None, True, 1.00),
    ]
    paths: list[Path] = []
    for i, (active_card, cta_hl, prog) in enumerate(specs, start=1):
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


def maybe_synthesize_tts(narration: str, wav_path: Path) -> bool:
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
        cleaned_pcm = clean_pcm_audio(raw_pcm, sample_rate=TTS_SAMPLE_RATE)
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
    durations = compute_scene_durations(segments, wav_path if has_audio else None, default_duration)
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
