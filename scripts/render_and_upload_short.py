#!/usr/bin/env python3
"""
Renders a 1080x1920 vertical YouTube Short MP4 from reports/short_payload.json
using Pillow + ffmpeg, synthesizes free-tier Gemini 3.8 Flash TTS audio when
GEMINI_API_KEY is present (falling back to silent/ambient track if omitted),
and uploads to YouTube Data API v3 when YOUTUBE_REFRESH_TOKEN is configured.

Guaranteed $0.00 runtime cost on public GitHub Actions + unbilled AI Studio Free Tier.
"""

import argparse
import base64
import json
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

USER_AGENT = "DominicTheAnalyst-ShortsPipeline/2.1"
PLAYLIST_TITLE = "Applied Quant Lab: NFL Weather & EV"
SAFE_X_MIN = 76
SAFE_X_MAX = 920
SAFE_WIDTH = SAFE_X_MAX - SAFE_X_MIN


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


def render_scene(
    payload: dict,
    out_png: Path,
    active_card: int | None,
    cta_highlight: bool,
    progress: float,
) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)

    # Top progress bar across full canvas width
    draw.rectangle([(0, 0), (1080, 18)], fill="#1C2541")
    fill_x = max(1, min(1080, int(round(1080 * progress))))
    draw.rectangle([(0, 0), (fill_x, 18)], fill="#00D4AA")

    # Safe-zone header (x = 76..920, y = 90..250)
    badge_text = "DOMINIC THE ANALYST  |  NFL QUANT"
    f_badge = fit_font(draw, badge_text, SAFE_WIDTH, 28, 18, bold=True)
    draw.text((SAFE_X_MIN, 90), badge_text, fill="#00D4AA", font=f_badge)

    headline = payload["headline"]
    f_title = fit_font(draw, headline, SAFE_WIDTH, 52, 28, bold=True)
    draw.text((SAFE_X_MIN, 134), headline, fill="#FFFFFF", font=f_title)

    sub_text = "NOAA Hourly Kickoff Wind + 2021-2025 Ridge Model"
    f_sub_hdr = fit_font(draw, sub_text, SAFE_WIDTH, 26, 16, bold=False)
    draw.text((SAFE_X_MIN, 200), sub_text, fill="#A9BCD0", font=f_sub_hdr)

    draw.line([(SAFE_X_MIN, 246), (SAFE_X_MAX, 246)], fill="#243456", width=2)

    # 4 matchup cards inside safe zone (x = 76..920, y = 266..1314)
    inner_left = SAFE_X_MIN + 28
    inner_right = SAFE_X_MAX - 28
    inner_width = inner_right - inner_left  # 788 px

    y = 266
    for idx_0, g in enumerate(payload["top_games"][:4]):
        idx = idx_0 + 1
        is_active = active_card == idx_0
        is_dimmed = active_card is not None and active_card != idx_0

        if is_active:
            card_fill, card_outline, outline_w = "#223154", "#00D4AA", 5
            title_color, venue_color, wx_color = "#FFFFFF", "#E6EEF8", "#C4D4E6"
        elif is_dimmed:
            card_fill, card_outline, outline_w = "#111930", "#222E4A", 2
            title_color, venue_color, wx_color = "#7A8AA6", "#5C6D8A", "#5C6D8A"
        else:
            card_fill, card_outline, outline_w = "#1C2541", "#3A506B", 3
            title_color, venue_color, wx_color = "#FFFFFF", "#D8E2DC", "#A9BCD0"

        if is_dimmed:
            badge_color = "#4E627A"
        elif g["wind_mph"] >= 15:
            badge_color = "#FF6B6B"
        elif g["wind_mph"] > 12:
            badge_color = "#FFD166"
        elif g.get("signal") == "COLD KICKOFF WATCH":
            badge_color = "#5BC0EB"
        else:
            badge_color = "#00D4AA"

        draw.rounded_rectangle(
            [(SAFE_X_MIN, y), (SAFE_X_MAX, y + 244)],
            radius=22,
            fill=card_fill,
            outline=card_outline,
            width=outline_w,
        )

        matchup_label = f"#{idx}  {g['matchup']}"
        delta_label = f"{g['wind_adj_pts']:+.2f} pts"
        f_matchup = fit_font(draw, matchup_label, 480, 40, 24, bold=True)
        f_delta = fit_font(draw, delta_label, 270, 38, 22, bold=True)
        draw.text((inner_left, y + 24), matchup_label, fill=title_color, font=f_matchup)
        delta_bbox = draw.textbbox((0, 0), delta_label, font=f_delta)
        delta_w = delta_bbox[2] - delta_bbox[0]
        draw.text((inner_right - delta_w, y + 26), delta_label, fill=badge_color, font=f_delta)

        venue_text = str(g["venue"])
        f_venue = fit_font(draw, venue_text, inner_width, 28, 18, bold=False)
        draw.text((inner_left, y + 86), venue_text, fill=venue_color, font=f_venue)

        if g.get("is_indoor"):
            wx_str = "Indoor / Controlled Roof"
        else:
            wx_str = f"{g['wind_mph']:.0f} mph Wind  |  {g['temp_f']}F  |  {g.get('forecast', '')}"
        f_wx = fit_font(draw, wx_str, inner_width, 26, 16, bold=False)
        draw.text((inner_left, y + 132), wx_str, fill=wx_color, font=f_wx)

        sig_text = str(g["signal"])
        f_sig = fit_font(draw, sig_text, inner_width, 24, 16, bold=True)
        draw.text((inner_left, y + 182), sig_text, fill=badge_color, font=f_sig)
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
    f_cta2 = fit_font(draw, cta_line2, inner_width, 26, 16, bold=True)

    center_x = (SAFE_X_MIN + SAFE_X_MAX) // 2
    b1 = draw.textbbox((0, 0), cta_line1, font=f_cta1)
    b2 = draw.textbbox((0, 0), cta_line2, font=f_cta2)
    draw.text((center_x - (b1[2] - b1[0]) // 2, 1378), cta_line1, fill="#0B132B", font=f_cta1)
    draw.text((center_x - (b2[2] - b2[0]) // 2, 1432), cta_line2, fill="#0B132B", font=f_cta2)

    img.save(out_png)


def render_scenes(payload: dict, reports_dir: Path) -> list[Path]:
    specs = [
        (0, False, 0.20),
        (1, False, 0.40),
        (2, False, 0.60),
        (None, False, 0.80),
        (None, True, 1.00),
    ]
    paths: list[Path] = []
    for i, (active_card, cta_hl, prog) in enumerate(specs, start=1):
        out_png = reports_dir / f"scene_{i}.png"
        render_scene(payload, out_png, active_card=active_card, cta_highlight=cta_hl, progress=prog)
        paths.append(out_png)
    shutil.copyfile(paths[0], reports_dir / "latest_short_frame.png")
    return paths


def get_wav_duration(wav_path: Path) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
    return frames / float(rate) if rate else 20.0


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
        pcm_bytes = base64.b64decode(b64_pcm)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm_bytes)
        return True
    except Exception as exc:
        print(f"[Info] Free-tier TTS skipped ({exc}); building clean silent Short MP4.")
        return False


def build_mp4(
    scene_paths: list[Path],
    wav_path: Path | None,
    mp4_path: Path,
    default_duration: float = 20.0,
) -> None:
    ffmpeg_bin = _resolve_ffmpeg()
    has_audio = bool(wav_path and wav_path.exists())
    total_dur = get_wav_duration(wav_path) if has_audio and wav_path else default_duration
    weights = [0.24, 0.22, 0.20, 0.14, 0.20]
    durations = [round(total_dur * w, 3) for w in weights]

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
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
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

    wav_path = reports_dir / "latest_short_audio.wav"
    mp4_path = reports_dir / "latest_nfl_weather_short.mp4"

    scene_paths = render_scenes(payload, reports_dir)
    has_tts = False if args.dry_run_video else maybe_synthesize_tts(payload["narration"], wav_path)
    build_mp4(scene_paths, wav_path if has_tts else None, mp4_path, default_duration=20.0)
    print(f"[OK] Rendered 1080x1920 vertical Short: {mp4_path} ({mp4_path.stat().st_size:,} bytes)")

    if not args.dry_run_video:
        maybe_upload_youtube(mp4_path, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
