#!/usr/bin/env python3
"""Spotify MCP tool — playback control, search, and listening history.

Uses Spotify Web API with Authorization Code + PKCE flow.
Requires Spotify Premium on the account owner.

Setup:
  1. Create app at https://developer.spotify.com/dashboard
  2. Set redirect URI to http://127.0.0.1:8888/callback
  3. Add SPOTIFY_CLIENT_ID to .env
  4. Run: python3 spotify.py setup
  5. Complete browser auth flow
"""

import argparse
import fcntl
import hashlib
import http.server
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# The script is reached at skills/, core/skills/ (PR #1462) or .claude/skills/ (a link to
# core/skills). Follow directory links only, never the file's own link into the engine, then
# step out of core/: a run rooted there finds no .env and no tokens.
_ROOT = Path(os.path.realpath(os.path.dirname(os.path.abspath(__file__)))).parents[2]
if _ROOT.name == "core" and (_ROOT.parent / ".git").exists():
    _ROOT = _ROOT.parent
WORKSPACE = os.environ.get("WORKSPACE", str(_ROOT))
CONFIG_DIR = Path(WORKSPACE) / "skills" / "spotify" / "scripts"
TOKENS_FILE = CONFIG_DIR / "tokens.json"
REDIRECT_URI = "http://127.0.0.1:8888/callback"

SCOPES = " ".join([
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "user-read-recently-played",
    "user-top-read",
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-public",
    "playlist-modify-private",
    "user-library-read",
    "user-library-modify",
])

API_BASE = "https://api.spotify.com/v1"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

# ---------------------------------------------------------------------------
# Token management
# ---------------------------------------------------------------------------

PENDING_FILE = CONFIG_DIR / "pending-auth.json"


def get_client_id():
    """SPOTIFY_CLIENT_ID from the environment, falling back to the workspace
    .env. The MCP server exports it; a bare CLI run (or a cron job) does not,
    which is why the file fallback exists."""
    cid = os.environ.get("SPOTIFY_CLIENT_ID", "")
    if cid:
        return cid
    env = Path(WORKSPACE) / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line.startswith("SPOTIFY_CLIENT_ID="):
                return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def load_tokens():
    if not TOKENS_FILE.exists():
        return None
    with open(TOKENS_FILE) as f:
        return json.load(f)


def save_tokens(tokens):
    """Write the file whole, then swap it in: a reader never sees half of it."""
    tokens["saved_at"] = time.time()
    fd, tmp = tempfile.mkstemp(dir=TOKENS_FILE.parent, prefix=".tokens-")  # mode 600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(tokens, f, indent=2)
        os.replace(tmp, TOKENS_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def refresh_access_token(tokens):
    """Refresh the access token using the refresh token."""
    client_id = get_client_id()
    if not client_id:
        return None

    data = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": client_id,
    }).encode()

    req = urllib.request.Request(TOKEN_URL, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded",
    })

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
        tokens["access_token"] = result["access_token"]
        tokens["expires_at"] = time.time() + result.get("expires_in", 3600)
        # Refresh token may or may not be rotated
        if "refresh_token" in result:
            tokens["refresh_token"] = result["refresh_token"]
        save_tokens(tokens)
        return tokens
    except Exception as e:
        return None


def _expiring(tokens):
    return time.time() >= tokens.get("expires_at", 0) - 60


def get_valid_token():
    """Return a valid access token, refreshing if needed."""
    tokens = load_tokens()
    if not tokens:
        return None

    # Refresh if expiring within 60 seconds. Spotify may replace the refresh token when it is
    # used, so two programs must not use the same one at once: the second waits, then reads
    # what the first saved.
    if _expiring(tokens):
        with open(TOKENS_FILE.with_name(".tokens.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            tokens = load_tokens()
            if tokens and _expiring(tokens):
                tokens = refresh_access_token(tokens)
        if not tokens:
            return None

    return tokens["access_token"]


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def api_get(path, params=None):
    token = get_valid_token()
    if not token:
        return {"error": "Not authenticated. Run 'spotify.py setup' first."}

    url = f"{API_BASE}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
            # 204 No Content (nothing playing) has an empty body — json.loads
            # on it raised "Expecting value", which read like broken auth.
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode() if e.fp else ""
        try:
            err = json.loads(body)
            return {"error": err.get("error", {}).get("message", str(e)), "status": e.code}
        except (json.JSONDecodeError, AttributeError):
            return {"error": str(e), "status": e.code}
    except Exception as e:
        return {"error": str(e)}


def api_put(path, body=None, params=None):
    token = get_valid_token()
    if not token:
        return {"error": "Not authenticated. Run 'spotify.py setup' first."}

    url = f"{API_BASE}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    data = json.dumps(body).encode() if body else b""
    req = urllib.request.Request(url, data=data, method="PUT", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {"ok": True}
    except urllib.error.HTTPError as e:
        body_str = e.read().decode() if e.fp else ""
        try:
            err = json.loads(body_str)
            return {"error": err.get("error", {}).get("message", str(e)), "status": e.code}
        except (json.JSONDecodeError, AttributeError):
            return {"error": str(e), "status": e.code}
    except Exception as e:
        return {"error": str(e)}


def api_post(path, body=None, params=None):
    token = get_valid_token()
    if not token:
        return {"error": "Not authenticated. Run 'spotify.py setup' first."}

    url = f"{API_BASE}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    data = json.dumps(body).encode() if body else b""
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {"ok": True}
    except urllib.error.HTTPError as e:
        body_str = e.read().decode() if e.fp else ""
        try:
            err = json.loads(body_str)
            return {"error": err.get("error", {}).get("message", str(e)), "status": e.code}
        except (json.JSONDecodeError, AttributeError):
            return {"error": str(e), "status": e.code}
    except Exception as e:
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Device resolution
# ---------------------------------------------------------------------------

def resolve_device(name_or_id):
    """Resolve a friendly device name to a device ID. Returns (id, name) or (None, error)."""
    if not name_or_id:
        return None, None

    result = api_get("/me/player/devices")
    if "error" in result:
        return None, result["error"]

    devices = result.get("devices", [])
    if not devices:
        return None, "No active Spotify devices found"

    # Exact ID match
    for d in devices:
        if d["id"] == name_or_id:
            return d["id"], d["name"]

    # Case-insensitive name match
    lower = name_or_id.lower()
    for d in devices:
        if d["name"].lower() == lower:
            return d["id"], d["name"]

    # Substring match
    for d in devices:
        if lower in d["name"].lower():
            return d["id"], d["name"]

    available = ", ".join(d["name"] for d in devices)
    return None, f"Device '{name_or_id}' not found. Available: {available}"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def format_track(item):
    """Format a track object into a readable string."""
    if not item:
        return "Nothing"
    name = item.get("name", "Unknown")
    artists = ", ".join(a["name"] for a in item.get("artists", []))
    album = item.get("album", {}).get("name", "")
    duration_ms = item.get("duration_ms", 0)
    mins, secs = divmod(duration_ms // 1000, 60)
    parts = [f"{name} — {artists}"]
    if album:
        parts.append(f"Album: {album}")
    parts.append(f"Duration: {mins}:{secs:02d}")
    return "\n".join(parts)


def ms_to_mmss(ms):
    mins, secs = divmod(ms // 1000, 60)
    return f"{mins}:{secs:02d}"


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def cmd_status():
    result = api_get("/me/player")
    if "error" in result:
        return json.dumps(result, indent=2)
    if not result:
        return "No active playback session."

    track = result.get("item", {})
    device = result.get("device", {})
    progress = result.get("progress_ms", 0)
    duration = track.get("duration_ms", 0)
    is_playing = result.get("is_playing", False)

    lines = []
    lines.append(f"{'Playing' if is_playing else 'Paused'}: {track.get('name', '?')}")
    lines.append(f"Artist: {', '.join(a['name'] for a in track.get('artists', []))}")
    album = track.get("album", {}).get("name", "")
    if album:
        lines.append(f"Album: {album}")
    lines.append(f"Progress: {ms_to_mmss(progress)} / {ms_to_mmss(duration)}")
    lines.append(f"Device: {device.get('name', '?')} ({device.get('type', '?')})")
    lines.append(f"Volume: {device.get('volume_percent', '?')}%")
    lines.append(f"Shuffle: {'on' if result.get('shuffle_state') else 'off'}")
    lines.append(f"Repeat: {result.get('repeat_state', 'off')}")
    return "\n".join(lines)


def cmd_play(uri=None, device=None):
    params = {}
    body = {}

    if device:
        dev_id, dev_name = resolve_device(device)
        if dev_id is None and dev_name:
            return dev_name  # error message
        if dev_id:
            params["device_id"] = dev_id

    if uri:
        # If it looks like a track URI, play it directly
        if "track" in uri:
            body["uris"] = [uri]
        else:
            # Album, playlist, artist context
            body["context_uri"] = uri

    result = api_put("/me/player/play", body=body or None, params=params or None)
    if "error" in result:
        return result["error"]
    dev_msg = f" on {dev_name}" if device and dev_id else ""
    return f"Playback started{dev_msg}."


def cmd_pause():
    result = api_put("/me/player/pause")
    if "error" in result:
        return result["error"]
    return "Playback paused."


def cmd_skip():
    result = api_post("/me/player/next")
    if "error" in result:
        return result["error"]
    return "Skipped to next track."


def cmd_previous():
    result = api_post("/me/player/previous")
    if "error" in result:
        return result["error"]
    return "Skipped to previous track."


def cmd_volume(level):
    try:
        vol = int(level)
    except (TypeError, ValueError):
        return "Volume must be a number 0-100."
    vol = max(0, min(100, vol))
    result = api_put("/me/player/volume", params={"volume_percent": vol})
    if "error" in result:
        return result["error"]
    return f"Volume set to {vol}%."


def cmd_queue(uri):
    if not uri:
        # Show current queue
        result = api_get("/me/player/queue")
        if "error" in result:
            return json.dumps(result, indent=2)
        current = result.get("currently_playing")
        queue = result.get("queue", [])
        lines = []
        if current:
            lines.append(f"Now: {current.get('name', '?')} — {', '.join(a['name'] for a in current.get('artists', []))}")
        if queue:
            lines.append(f"\nUp next ({len(queue)} tracks):")
            for i, t in enumerate(queue[:10], 1):
                lines.append(f"  {i}. {t.get('name', '?')} — {', '.join(a['name'] for a in t.get('artists', []))}")
            if len(queue) > 10:
                lines.append(f"  ... and {len(queue) - 10} more")
        else:
            lines.append("Queue is empty.")
        return "\n".join(lines)

    result = api_post("/me/player/queue", params={"uri": uri})
    if "error" in result:
        return result["error"]
    return f"Added to queue: {uri}"


def cmd_search(query, search_type="track"):
    valid_types = {"track", "artist", "album", "playlist"}
    if search_type not in valid_types:
        search_type = "track"

    result = api_get("/search", params={
        "q": query,
        "type": search_type,
        "limit": 10,
    })
    if "error" in result:
        return json.dumps(result, indent=2)

    key = f"{search_type}s"
    # Spotify's search API returns null entries in items (notably for filtered playlists).
    items = [item for item in (result.get(key) or {}).get("items", []) if item]
    if not items:
        return f"No {search_type}s found for '{query}'."

    lines = [f"Search results for '{query}' ({search_type}s):"]
    for i, item in enumerate(items, 1):
        if search_type == "track":
            artists = ", ".join(a["name"] for a in (item.get("artists") or []) if a)
            lines.append(f"  {i}. {item['name']} — {artists}")
            lines.append(f"     URI: {item['uri']}")
        elif search_type == "artist":
            lines.append(f"  {i}. {item['name']}")
            lines.append(f"     URI: {item['uri']}")
        elif search_type == "album":
            artists = ", ".join(a["name"] for a in (item.get("artists") or []) if a)
            lines.append(f"  {i}. {item['name']} — {artists}")
            lines.append(f"     URI: {item['uri']}")
        elif search_type == "playlist":
            owner = (item.get("owner") or {}).get("display_name") or "?"
            lines.append(f"  {i}. {item['name']} (by {owner})")
            lines.append(f"     URI: {item['uri']}")

    return "\n".join(lines)


def cmd_devices():
    result = api_get("/me/player/devices")
    if "error" in result:
        return json.dumps(result, indent=2)

    devices = result.get("devices", [])
    if not devices:
        return "No active Spotify devices found."

    lines = ["Active devices:"]
    for d in devices:
        active = " (active)" if d.get("is_active") else ""
        lines.append(f"  {d['name']} — {d['type']}, volume {d.get('volume_percent', '?')}%{active}")
        lines.append(f"    ID: {d['id']}")
    return "\n".join(lines)


def cmd_transfer(device):
    if not device:
        return "Specify a device name or ID."
    dev_id, dev_name = resolve_device(device)
    if dev_id is None:
        return dev_name  # error message

    result = api_put("/me/player", body={"device_ids": [dev_id]})
    if "error" in result:
        return result["error"]
    return f"Playback transferred to {dev_name}."


def cmd_history():
    result = api_get("/me/player/recently-played", params={"limit": 20})
    if "error" in result:
        return json.dumps(result, indent=2)
    # api_get returns {} for an empty body (204 or blank 200). A real reply always
    # carries "items", so a missing key means no answer, not an empty history.
    if "items" not in result:
        return json.dumps({"error": "empty reply from /me/player/recently-played; history unknown"}, indent=2)

    items = result["items"]
    if not items:
        return "No recently played tracks."

    lines = ["Recently played:"]
    for item in items:
        track = item.get("track", {})
        artists = ", ".join(a["name"] for a in track.get("artists", []))
        played_at = item.get("played_at", "")[:16].replace("T", " ")
        lines.append(f"  {played_at}  {track.get('name', '?')} — {artists}")
    return "\n".join(lines)


def cmd_top(top_type="tracks", time_range="medium_term"):
    valid_types = {"artists", "tracks"}
    if top_type not in valid_types:
        top_type = "tracks"

    valid_ranges = {"short_term", "medium_term", "long_term"}
    if time_range not in valid_ranges:
        time_range = "medium_term"

    result = api_get(f"/me/top/{top_type}", params={
        "limit": 20,
        "time_range": time_range,
    })
    if "error" in result:
        return json.dumps(result, indent=2)

    items = result.get("items", [])
    if not items:
        return f"No top {top_type} data available."

    range_labels = {"short_term": "last 4 weeks", "medium_term": "last 6 months", "long_term": "all time"}
    lines = [f"Top {top_type} ({range_labels.get(time_range, time_range)}):"]
    for i, item in enumerate(items, 1):
        if top_type == "tracks":
            artists = ", ".join(a["name"] for a in item.get("artists", []))
            lines.append(f"  {i}. {item['name']} — {artists}")
        else:
            genres = ", ".join(item.get("genres", [])[:3])
            genre_str = f" ({genres})" if genres else ""
            lines.append(f"  {i}. {item['name']}{genre_str}")
    return "\n".join(lines)


def cmd_shuffle(state):
    if state is None:
        return "Specify 'true' or 'false'."
    val = str(state).lower() in ("true", "1", "on", "yes")
    result = api_put("/me/player/shuffle", params={"state": str(val).lower()})
    if "error" in result:
        return result["error"]
    return f"Shuffle {'enabled' if val else 'disabled'}."


def cmd_repeat(state):
    valid = {"track", "context", "off"}
    if state not in valid:
        return f"Repeat state must be one of: {', '.join(valid)}"
    result = api_put("/me/player/repeat", params={"state": state})
    if "error" in result:
        return result["error"]
    return f"Repeat set to {state}."


# ---------------------------------------------------------------------------
# Setup — PKCE auth flow
# ---------------------------------------------------------------------------

def cmd_setup():
    """Interactive one-time auth setup."""
    client_id = get_client_id()
    if not client_id:
        return ("SPOTIFY_CLIENT_ID not found in environment.\n"
                "1. Go to https://developer.spotify.com/dashboard\n"
                "2. Create an app with redirect URI: http://127.0.0.1:8888/callback\n"
                "3. Add SPOTIFY_CLIENT_ID=<your_client_id> to .env")

    # Generate PKCE challenge
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = hashlib.sha256(code_verifier.encode()).digest()
    import base64
    code_challenge = base64.urlsafe_b64encode(code_challenge).rstrip(b"=").decode()

    auth_params = urllib.parse.urlencode({
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    })

    auth_url = f"{AUTH_URL}?{auth_params}"

    # Capture the auth code via local HTTP server
    auth_code = [None]
    server_error = [None]

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)

            if "code" in params:
                auth_code[0] = params["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h1>Spotify auth complete!</h1><p>You can close this tab.</p>")
            elif "error" in params:
                server_error[0] = params["error"][0]
                self.send_response(400)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(f"<h1>Auth error: {params['error'][0]}</h1>".encode())
            else:
                self.send_response(400)
                self.end_headers()

        def log_message(self, *args):
            pass  # Suppress access logs

    server = http.server.HTTPServer(("127.0.0.1", 8888), CallbackHandler)
    server.timeout = 120

    print(f"Open this URL in a browser to authorize Spotify:\n\n{auth_url}\n")
    print("Waiting for callback on http://127.0.0.1:8888/callback ...")

    # Handle one request
    server.handle_request()
    server.server_close()

    if server_error[0]:
        return f"Auth failed: {server_error[0]}"
    if not auth_code[0]:
        return "No auth code received. Timed out or cancelled."

    # Exchange code for tokens
    data = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": auth_code[0],
        "redirect_uri": REDIRECT_URI,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }).encode()

    req = urllib.request.Request(TOKEN_URL, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded",
    })

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            tokens = json.loads(resp.read())
    except Exception as e:
        return f"Token exchange failed: {e}"

    if "access_token" not in tokens:
        return f"Token exchange returned unexpected response: {json.dumps(tokens)}"

    tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600)
    save_tokens(tokens)
    return "Spotify authenticated successfully! Tokens saved."


def _pkce_pair():
    import base64
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def cmd_auth_url():
    """Step 1 of the browser-free auth flow.

    cmd_setup() binds a callback server on the Pi's localhost:8888, which only
    works if the browser is ALSO on the Pi. It may be on another device.
    So: print the authorize URL, stash the PKCE verifier,
    and let the redirect fail in that browser. The code is in the address bar of
    that failed page, and cmd_auth_code() takes it from there.
    """
    client_id = get_client_id()
    if not client_id:
        return ("SPOTIFY_CLIENT_ID not found.\n"
                "1. https://developer.spotify.com/dashboard -> Create app\n"
                "2. Redirect URI: http://127.0.0.1:8888/callback\n"
                "3. Add SPOTIFY_CLIENT_ID=<client_id> to the workspace .env")

    verifier, challenge = _pkce_pair()
    PENDING_FILE.write_text(json.dumps({
        "code_verifier": verifier,
        "client_id": client_id,
        "created_at": time.time(),
    }))
    PENDING_FILE.chmod(0o600)

    params = urllib.parse.urlencode({
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    })
    return (f"{AUTH_URL}?{params}\n\n"
            "Open that, approve, and the browser will fail to load a "
            "loopback page. Copy that failed page's full URL back — the "
            "?code= in it is what completes this.")


def cmd_auth_code(value):
    """Step 2: exchange the pasted code (or the whole redirect URL) for tokens."""
    if not value:
        return "Pass the code, or the whole http://127.0.0.1:8888/callback?code=... URL."
    if not PENDING_FILE.exists():
        return "No pending auth. Run 'auth-url' first."

    pending = json.loads(PENDING_FILE.read_text())

    code = value.strip()
    if "code=" in code:
        parsed = urllib.parse.urlparse(code)
        qs = urllib.parse.parse_qs(parsed.query)
        if "error" in qs:
            return f"Authorization was denied: {qs['error'][0]}"
        if "code" not in qs:
            return "That URL has no ?code= in it."
        code = qs["code"][0]

    data = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": pending["client_id"],
        "code_verifier": pending["code_verifier"],
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            tokens = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        return f"Token exchange failed ({e.code}): {body}"
    except Exception as e:
        return f"Token exchange failed: {e}"

    if "access_token" not in tokens:
        return f"Token exchange returned no access_token: {json.dumps(tokens)}"

    tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600)
    save_tokens(tokens)
    PENDING_FILE.unlink(missing_ok=True)
    return "Spotify authenticated. Tokens saved."


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Spotify MCP tool")
    parser.add_argument("action", help="Action to perform")
    parser.add_argument("value", nargs="?", help="Value for action")
    parser.add_argument("--device", help="Target device name")
    parser.add_argument("--type", dest="search_type", help="Search type: track, artist, album, playlist")
    parser.add_argument("--range", dest="time_range", help="Time range: short_term, medium_term, long_term")
    args = parser.parse_args()

    action = args.action

    if action == "setup":
        print(cmd_setup())
    elif action == "auth-url":
        print(cmd_auth_url())
    elif action == "auth-code":
        print(cmd_auth_code(args.value))
    elif action == "status":
        print(cmd_status())
    elif action == "play":
        print(cmd_play(uri=args.value, device=args.device))
    elif action == "pause":
        print(cmd_pause())
    elif action == "skip":
        print(cmd_skip())
    elif action == "previous":
        print(cmd_previous())
    elif action == "volume":
        print(cmd_volume(args.value))
    elif action == "queue":
        print(cmd_queue(args.value))
    elif action == "search":
        print(cmd_search(args.value or "", args.search_type or "track"))
    elif action == "devices":
        print(cmd_devices())
    elif action == "transfer":
        print(cmd_transfer(args.value or args.device))
    elif action == "history":
        print(cmd_history())
    elif action == "top":
        print(cmd_top(args.value or "tracks", args.time_range or "medium_term"))
    elif action == "shuffle":
        print(cmd_shuffle(args.value))
    elif action == "repeat":
        print(cmd_repeat(args.value))
    else:
        print(f"Unknown action: {action}")
        print("Actions: setup, auth-url, auth-code, status, play, pause, skip,")
        print("         previous, volume, queue,")
        print("         search, devices, transfer, history, top, shuffle, repeat")
        sys.exit(1)


if __name__ == "__main__":
    main()
