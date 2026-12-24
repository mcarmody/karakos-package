# Setup pages

The browser half of the installer: plain HTML, CSS and JavaScript, with no build step and no
packages. `bin/setup-server.py` serves this folder on 127.0.0.1 and answers the API the pages use.

| File | Holds |
|---|---|
| `index.html`, `js/app.js` | the frame: step list, page flow, review, installation, finish |
| `js/sections.js` | the layout of each section and the example beside it |
| `js/fields.js` | one field of the schema, by type |
| `js/signin.js` | Claude, Google and Discord sign-in, and the connection tests |
| `js/store.js` | answers, saves, and which steps are ready |
| `js/api.js` | requests, and the one place that reads reply shapes |
| `google.html` | where Google's sign-in ends: `google.html?result=ok` or `google.html?result=failed` |
| `style.css`, `mark.svg`, `fonts/` | the look. Source Sans 3 is under the Open Font License (`fonts/OFL.txt`) |
| `dev/` | a mock server, the real server with stand-ins (`real-server.py`) and a browser walk. The setup server does not serve this folder |

Labels, help texts, order and defaults come from `GET /api/schema`. A section or field the code
does not know is still drawn, from the schema alone.

## Rules

- The Content-Security-Policy allows this origin and images from `https://cdn.discordapp.com`. So: no inline
  script, no `style` attribute, no `data:` address, and nothing loaded from elsewhere.
- Values go into the page as text, never as markup.
- A secret lives in its input until it is saved. After that the page knows only that it is set.
- Session storage holds which steps were visited, test results and Discord names. It holds no answers.

## Work on the pages

```bash
python3 wizard/dev/mock-server.py --fast
python3 wizard/dev/walk.py /tmp/shots
python3 wizard/dev/walk.py /tmp/shots --dark
python3 wizard/dev/walk.py /tmp/shots --width 390 --height 844
```

`walk.py OUT_DIR --server real` runs the same walk against `lib/setup_server/`, with stand-ins for
Discord, Google, `claude`, the connection tests and `setup.sh`. Use it after a change to the server.

The mock prints an address to open; its opening comment lists the values it refuses. `walk.py` needs Playwright with
Chromium. It goes through every page as a person would, saves a picture of each, and fails on low
contrast, clipped text, small targets, sideways scrolling, a script error or a blocked resource.
