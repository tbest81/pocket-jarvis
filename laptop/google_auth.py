import os
import sys
import json
import base64
import hashlib
import secrets
import webbrowser
import urllib.parse
import urllib.request
import urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler

DATA = os.path.join(os.path.expanduser("~"), "jarvis-data")
ENV_FILE = os.path.join(DATA, "laptop.env")
OUT = os.path.join(DATA, "google_token.json")
PORT = 8899
REDIRECT = "http://127.0.0.1:%d/callback" % PORT
SCOPES = ("https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send "
          "https://www.googleapis.com/auth/calendar.readonly")


def cfg(name):
    try:
        with open(ENV_FILE, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip()
    except FileNotFoundError:
        pass
    return ""


class CB(BaseHTTPRequestHandler):
    result = {}

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        CB.result = {k: v[0] for k, v in q.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<html><body style='font-family:sans-serif'>Jarvis is connected to Google. You can close this tab.</body></html>")

    def log_message(self, *args):
        pass


def api_get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def main():
    cid = cfg("GOOGLE_CLIENT_ID")
    secret = cfg("GOOGLE_CLIENT_SECRET")
    if not cid or not secret:
        print("GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET is missing in laptop.env")
        sys.exit(1)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(12)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPES,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})
    srv = HTTPServer(("127.0.0.1", PORT), CB)
    srv.timeout = 240
    print("Opening the browser. Sign in and allow access...")
    webbrowser.open(url)
    srv.handle_request()
    srv.server_close()
    res = CB.result
    if res.get("state") != state or "code" not in res:
        print("Authorization failed:", res.get("error", "no code"))
        sys.exit(1)
    data = urllib.parse.urlencode({
        "client_id": cid, "client_secret": secret, "code": res["code"], "code_verifier": verifier,
        "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            tok = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        print("Token error:", e.read().decode()[:300])
        sys.exit(1)
    if "refresh_token" not in tok:
        print("No refresh token returned. Remove Jarvis at myaccount.google.com/permissions and run again.")
        sys.exit(1)
    os.makedirs(DATA, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"client_id": cid, "client_secret": secret, "refresh_token": tok["refresh_token"],
                   "scope": tok.get("scope", "")}, f)
    prof = api_get("https://gmail.googleapis.com/gmail/v1/users/me/profile", tok["access_token"])
    print("Gmail OK:", prof.get("emailAddress"), "-", prof.get("messagesTotal"), "messages")
    api_get("https://www.googleapis.com/calendar/v3/users/me/calendarList?maxResults=1", tok["access_token"])
    print("Calendar OK")
    print("Saved token file. It expires in 7 days while the app is in Testing mode.")


main()
