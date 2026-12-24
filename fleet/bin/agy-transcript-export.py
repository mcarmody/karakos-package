#!/usr/bin/env python3
"""agy-transcript-export.py — export one agy conversation as a Claude-shaped transcript.

Usage: agy-transcript-export.py --conversation ID --agent NAME [--cwd PATH] [--projects-dir DIR] [--dry-run]
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))

from agy_transcript_export import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
