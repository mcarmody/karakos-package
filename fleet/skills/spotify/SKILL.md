---
name: spotify
description: "Control Spotify playback on Connect devices such as the Denon, and search music. Use to play, pause, skip, set volume or find a song."
metadata:
  emoji: "🎵"
---

# Spotify Control

Control Spotify playback across any Spotify Connect device on the household account. The Pi acts as a remote control — it sends commands, it doesn't stream audio.

## MCP Tool: `spotify`

| Action | Description | Value param |
|---|---|---|
| status | Current playback state | — |
| play | Start/resume playback | Optional: Spotify URI |
| pause | Pause playback | — |
| skip | Skip to next track | — |
| previous | Go to previous track | — |
| volume | Set volume | 0-100 |
| queue | View queue or add track | Optional: Spotify URI |
| search | Search for music | Query string |
| devices | List active devices | — |
| transfer | Move playback to device | Device name |
| history | Recently played tracks | — |
| top | Top artists or tracks | "artists" or "tracks" |
| shuffle | Toggle shuffle | true/false |
| repeat | Set repeat mode | track/context/off |
| setup | One-time auth flow | — |

## Setup

1. The principal creates a Spotify Developer App at https://developer.spotify.com/dashboard
2. Set redirect URI to `http://127.0.0.1:8888/callback`
3. Add `SPOTIFY_CLIENT_ID=<client_id>` to `.env`
4. `spotify.py auth-url` prints an authorize link
5. Open it in any browser, approve; the redirect to 127.0.0.1:8888 fails
6. Paste that failed page's full URL into `spotify.py auth-code '<url>'`

Use `auth-url`/`auth-code`, not `setup`. `setup` binds a callback server on
the Pi's own 127.0.0.1:8888, so it only completes if the browser is running
on the Pi — it never is. The PKCE verifier is held in `pending-auth.json`
(mode 600) between the two steps and deleted on success.

## Playing on the Denon

A Denon AVR exposes a `Spotify` source, which is Spotify Connect
via HEOS. It only appears in `spotify.py devices` once the AVR has been
signed into the Spotify account through the HEOS app — that is a one-time
phone step, not something the Web API can do. After that:
`spotify.py transfer 'Denon'` then `spotify.py play`.

## Notes

- Requires Spotify Premium on the account
- Device must have Spotify running (can't wake sleeping clients)
- Search returns max 10 results per page (Feb 2026 API change)
- No audio streaming — controls playback on Spotify Connect devices
- Tokens are stored in the skill directory (mode 600, gitignored, written on first auth)
- No external Python dependencies — uses stdlib urllib
