#!/usr/bin/env python3
"""
Discord Forum Post Script
Create a thread in a Discord forum channel with optional message content.
"""

import json
import os
import sys
import argparse
import fnmatch
import importlib.util
import subprocess
from pathlib import Path

# The root above skills/, however this script was reached: .claude/skills is a directory link, so
# follow directory links, never the file's own link into the engine.
_ROOT = Path(os.path.realpath(os.path.dirname(os.path.abspath(__file__)))).parents[2]
_LIB_DIR = str(_ROOT / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402


def _load_claims_check():
    """Import bin/post-claims-check.py by path; None if it cannot be loaded.

    Tries the engine's bin (paths.core()), then the bin next to this script's
    checkout. Either way the checker is loaded from a file, not from sys.path.
    """
    for d in (_paths.core() / "bin", _ROOT / "bin"):
        f = d / "post-claims-check.py"
        if f.is_file():
            try:
                spec = importlib.util.spec_from_file_location("post_claims_check", f)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                return None
    return None


def _claims_problems(draft):
    """Problems for a draft; fails closed when the checker cannot load."""
    mod = _load_claims_check()
    if mod is None:
        return ["post-claims-check.py could not be loaded"]
    return mod.check(draft)


def get_discord_token():
    """Load Discord bot token from env var or karakos.json fallback."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if token:
        return token

    config_path = Path.home() / ".karakos" / "karakos.json"
    if config_path.exists():
        try:
            with open(config_path) as f:
                config = json.load(f)
            return config['channels']['discord']['token']
        except (KeyError, json.JSONDecodeError):
            pass

    print("Error: DISCORD_BOT_TOKEN not set and karakos.json not found", file=sys.stderr)
    sys.exit(1)


def post_to_forum(channel_id, thread_name, message, token=None):
    """Create a forum thread with message content using Discord API."""

    # Outbound post filter (config/post-policy.yaml); fails open.
    try:
        sys.path.insert(0, str(_paths.core() / "bin" / "lib"))
        from post_audit import gate_post
        if not gate_post("skills.discord-forum-post.post-to-forum", channel_id,
                         f"{thread_name} | {message}",
                         kind=os.environ.get("POST_KIND"), origin=os.environ.get("POST_ORIGIN")):
            print("Suppressed by post policy (config/post-policy.yaml)", file=sys.stderr)
            sys.exit(0)
    except ImportError:
        pass

    if not token:
        token = get_discord_token()

    # Prepare the request payload
    payload = {
        "name": thread_name,
        "message": {
            "content": message
        }
    }

    # Use curl to make the API call
    cmd = [
        "curl", "-s", "-X", "POST",
        f"https://discord.com/api/v10/channels/{channel_id}/threads",
        "-H", f"Authorization: Bot {token}",
        "-H", "Content-Type: application/json",
        "-d", json.dumps(payload)
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        response = json.loads(result.stdout)

        # Check for error response
        if "code" in response and response.get("code") == 0:
            # Discord API error
            error_msg = response.get("message", "Unknown error")
            raise Exception(f"Discord API error: {error_msg}")

        return response

    except json.JSONDecodeError:
        print(f"Error parsing Discord API response", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f"Error calling Discord API: {e.stderr}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


def format_response(response):
    """Format the Discord API response for display."""
    if "id" in response:
        return f"""Thread created

Channel:   {response.get('parent_id', 'unknown')}
Name:      {response.get('name', 'unknown')}
Thread ID: {response.get('id', 'unknown')}
Message ID: {response.get('last_message_id', 'unknown')}"""
    else:
        return f"Error: {response}"


def main():
    parser = argparse.ArgumentParser(description="Post a thread to a Discord forum channel")
    parser.add_argument("--channel-id", required=True, help="Forum channel ID")
    parser.add_argument("--thread-name", required=True, help="Thread title")
    msg = parser.add_mutually_exclusive_group(required=True)
    msg.add_argument("--message", help="Message content")
    msg.add_argument("--message-file", help="Read message content from this file (keeps prose out of argv)")
    parser.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args()
    if args.message_file:
        with open(args.message_file) as f:
            args.message = f.read()

    # Reflection drafts, and any draft under CLAIMS_CHECK=1, must carry a
    # verified claims sidecar (NIENNA N-2026-11-01-070). Checked before any call.
    if os.environ.get("CLAIMS_CHECK") == "1" and not args.message_file:
        print("Not posted: CLAIMS_CHECK=1 needs --message-file", file=sys.stderr)
        sys.exit(2)
    if args.message_file and (fnmatch.fnmatch(Path(args.message_file).name, "reflection-*-discord.md")
                              or os.environ.get("CLAIMS_CHECK") == "1"):
        problems = _claims_problems(args.message_file)
        if problems:
            print("Not posted: claims check failed (bin/post-claims-check.py)", file=sys.stderr)
            for p in problems:
                print(f"  {p}", file=sys.stderr)
            sys.exit(2)

    # Create the forum thread
    response = post_to_forum(
        channel_id=args.channel_id,
        thread_name=args.thread_name,
        message=args.message
    )

    # Output
    if args.json:
        output = {
            "success": "id" in response,
            "thread_id": response.get("id"),
            "thread_name": response.get("name"),
            "message_id": response.get("last_message_id"),
            "channel_id": response.get("parent_id")
        }
        print(json.dumps(output, indent=2))
    else:
        print(format_response(response))


if __name__ == "__main__":
    main()
