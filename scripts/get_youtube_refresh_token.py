#!/usr/bin/env python3
"""
One-time local helper (run inside Google Antigravity terminal) to authorize
your faceless YouTube channel under dominictheanalyst@gmail.com and store or print
YOUTUBE_REFRESH_TOKEN for GitHub Actions secrets.
"""

import argparse
import http.server
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser

SCOPES = "https://www.googleapis.com/auth/youtube"
PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}/callback"


def _resolve_gh() -> str:
    gh_bin = shutil.which("gh")
    if gh_bin:
        return gh_bin
    win_default = r"C:\Program Files\GitHub CLI\gh.exe"
    if os.path.exists(win_default):
        return win_default
    raise FileNotFoundError("GitHub CLI ('gh') not found on PATH.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Authorize YouTube Data API v3 OAuth and optionally save GitHub Actions secrets."
    )
    parser.add_argument(
        "--gh-repo",
        default="",
        help="Optional owner/repo to save YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and YOUTUBE_REFRESH_TOKEN via gh secret set without printing secrets.",
    )
    args = parser.parse_args()

    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip() or input(
        "Paste Desktop OAuth Client ID (dominictheanalyst@gmail.com project): "
    ).strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip() or input(
        "Paste Desktop OAuth Client Secret: "
    ).strip()
    if not client_id or not client_secret:
        raise RuntimeError("YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET must be non-empty.")

    auth_url = (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        + urllib.parse.urlencode(
            {
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "scope": SCOPES,
                "access_type": "offline",
                "prompt": "consent",
            }
        )
    )
    if args.gh_repo:
        print("Opening browser for YouTube OAuth consent (sign in as dominictheanalyst@gmail.com)...", flush=True)
    else:
        print(f"\nOpening browser (sign in as dominictheanalyst@gmail.com):\n{auth_url}\n", flush=True)
    webbrowser.open(auth_url)

    code_holder: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("error"):
                code_holder["error"] = qs["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"YouTube OAuth authorization failed or was denied.")
                return
            code_holder["code"] = qs.get("code", [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"YouTube OAuth complete! You can close this tab and return to Antigravity.")

        def log_message(self, *args):
            return

    with http.server.HTTPServer(("localhost", PORT), Handler) as httpd:
        while "code" not in code_holder and "error" not in code_holder:
            httpd.handle_request()

    if code_holder.get("error"):
        raise RuntimeError(f"OAuth authorization error: {code_holder['error']}")
    code = code_holder.get("code", "").strip()
    if not code:
        raise RuntimeError("OAuth callback did not include an authorization code.")

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode(
            {
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": REDIRECT_URI,
                "grant_type": "authorization_code",
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        tokens = json.loads(resp.read().decode("utf-8"))

    refresh_token = str(tokens.get("refresh_token", "")).strip()
    if not refresh_token:
        raise RuntimeError("Google token response did not contain a refresh_token.")

    if args.gh_repo:
        gh_bin = _resolve_gh()
        for name, val in (
            ("YOUTUBE_CLIENT_ID", client_id),
            ("YOUTUBE_CLIENT_SECRET", client_secret),
            ("YOUTUBE_REFRESH_TOKEN", refresh_token),
        ):
            subprocess.run(
                [gh_bin, "secret", "set", name, "-R", args.gh_repo],
                input=val,
                text=True,
                check=True,
            )
        print(
            f"[OK] Saved YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and YOUTUBE_REFRESH_TOKEN to {args.gh_repo} (no local token files created)."
        )
    else:
        print("\n=== SAVE THESE 3 GITHUB REPO SECRETS ===")
        print(f"YOUTUBE_CLIENT_ID={client_id}")
        print(f"YOUTUBE_CLIENT_SECRET={client_secret}")
        print(f"YOUTUBE_REFRESH_TOKEN={refresh_token}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
