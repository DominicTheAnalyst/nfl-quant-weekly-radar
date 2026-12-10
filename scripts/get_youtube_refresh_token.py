#!/usr/bin/env python3
"""
One-time local helper (run inside Google Antigravity terminal) to authorize
your faceless YouTube channel under dominictheanalyst@gmail.com and print
YOUTUBE_REFRESH_TOKEN for GitHub Actions secrets.
"""

import http.server
import json
import os
import urllib.parse
import urllib.request
import webbrowser

SCOPES = "https://www.googleapis.com/auth/youtube.upload"
PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}/callback"


def main() -> None:
    client_id = input("Paste Desktop OAuth Client ID (dominictheanalyst@gmail.com project): ").strip()
    client_secret = input("Paste Desktop OAuth Client Secret: ").strip()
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
    print(f"\nOpening browser (sign in as dominictheanalyst@gmail.com):\n{auth_url}\n")
    webbrowser.open(auth_url)

    code_holder = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            code_holder["code"] = qs.get("code", [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"YouTube OAuth complete! Return to Google Antigravity terminal.")

        def log_message(self, *args):
            return

    with http.server.HTTPServer(("localhost", PORT), Handler) as httpd:
        httpd.handle_request()

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode(
            {
                "code": code_holder["code"],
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
    print("\n=== SAVE THESE 3 GITHUB REPO SECRETS ===")
    print(f"YOUTUBE_CLIENT_ID={client_id}")
    print(f"YOUTUBE_CLIENT_SECRET={client_secret}")
    print(f"YOUTUBE_REFRESH_TOKEN={tokens.get('refresh_token', '')}")


if __name__ == "__main__":
    main()
