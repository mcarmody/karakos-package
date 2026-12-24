"""The parts of bin/setup-server.py, the local web server behind the setup pages.

    app.py     routes, page session, start address, lifetime
    store.py   the draft answers and their field checks
    claude.py  `claude setup-token` in a pseudo-terminal
    google.py  the Google sign-in (OAuth with PKCE)
    install.py running setup.sh and reporting it as events
"""
import sys
from pathlib import Path

# The rest of lib/ is imported by plain module name, as everywhere else.
_LIB = str(Path(__file__).resolve().parent.parent)
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)
