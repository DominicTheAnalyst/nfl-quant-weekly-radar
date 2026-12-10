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
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import wave

from PIL import Image, ImageDraw, ImageFont

USER_AGENT = "DominicTheAnalyst-ShortsPipeline/2.1"
PLAYLIST_TITLE = "Applied Quant Lab: NFL Weather & EV"


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def render_frame(payload: dict, out_png: Path) -> None:
    img = Image.new("RGB", (1080, 1920), "#0B132B")
    draw = ImageDraw.Draw(img)

    # Top accent bar
    draw.rectangle([(0, 0), (1080, 26)], fill="#00D4AA")
    f_badge = load_font(30, bold=True)
    f_title = load_font(56, bold=True)
    f_sub = load_font(28, bold=False)
    f_card_h = load_font(44, bold=True)
    f_card_b = load_font(32, bold=False)
    f_cta = load_font(32, bold=True)

    draw.text((72, 90), "DOMINIC THE ANALYST  |  NFL QUANT", fill="#00D4AA", font=f_badge)
    draw.text((72, 150), payload["headline"], fill="#FFFFFF", font=f_title)
    draw.text((72, 232), "NOAA Hourly Kickoff Wind + 2021-2025 Ridge Model", fill="#A9BCD0", font=f_sub)

    y = 330
    for idx, g in enumerate(payload["top_games"][:4], start=1):
        draw.rounded_rectangle([(64, y), (1016, y + 290)], radius=24, fill="#1C2541", outline="#3A506B", width=3)
        badge_color = "#FF6B6B" if g["wind_mph"] >= 15 else ("#FFD166" if g["wind_mph"] > 12 else "#00D4AA")
        draw.text((104, y + 34), f"#{idx}  {g['matchup']}", fill="#FFFFFF", font=f_card_h)
        draw.text((740, y + 38), f"{g['wind_adj_pts']:+.2f} pts", fill=badge_color, font=f_card_h)
        wx_str = "Indoor / Dome" if g["wind_mph"] == 0 else f"{g['wind_mph']:.0f} mph Wind  |  {g['temp_f']}F"
        draw.text((104, y + 112), f"{g['venue']}", fill="#D8E2DC", font=f_card_b)
        draw.text((104, y + 166), wx_str, fill="#A9BCD0", font=f_card_b)
        draw.text((104, y + 220), g["signal"], fill=badge_color, font=f_sub)
        y += 326

    draw.rounded_rectangle([(64, 1670), (1016, 1835)], radius=22, fill="#00D4AA")
    draw.text((96, 1702), "6-TAB EXCEL (.XLSX) + 3-BOOK SGP ENGINE:", fill="#0B132B", font=f_sub)
    draw.text((96, 1752), payload["cta_url"], fill="#0B132B", font=f_cta)
    img.save(out_png)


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


def build_mp4(png_path: Path, wav_path: Path | None, mp4_path: Path, duration_sec: int = 18) -> None:
    if wav_path and wav_path.exists():
        cmd = [
            "ffmpeg", "-y",
            "-loop", "1", "-i", str(png_path),
            "-i", str(wav_path),
            "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart",
            str(mp4_path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-loop", "1", "-i", str(png_path),
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t", str(duration_sec),
            "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart",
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

    png_path = reports_dir / "latest_short_frame.png"
    wav_path = reports_dir / "latest_short_audio.wav"
    mp4_path = reports_dir / "latest_nfl_weather_short.mp4"

    render_frame(payload, png_path)
    has_tts = False if args.dry_run_video else maybe_synthesize_tts(payload["narration"], wav_path)
    build_mp4(png_path, wav_path if has_tts else None, mp4_path, duration_sec=6 if args.dry_run_video else 24)
    print(f"[OK] Rendered 1080x1920 vertical Short: {mp4_path} ({mp4_path.stat().st_size:,} bytes)")

    if not args.dry_run_video:
        maybe_upload_youtube(mp4_path, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
