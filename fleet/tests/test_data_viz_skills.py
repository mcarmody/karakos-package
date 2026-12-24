#!/usr/bin/env python3
"""Tests for skills/_viz_common, the shared style module the data-viz skills
were built on.

This file used to cover sparkline-render, discord-chart and
small-multiples-render as well. All three skills were removed as unused, so their
CLI/module tests went with them. skills/_viz_common was not removed and is still
covered below.
"""

import os
import sys
import unittest
from pathlib import Path

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent

# Ensure workspace root is importable so `from skills._viz_common...` works.
sys.path.insert(0, str(WORKSPACE))


# ═════════════════════════════════════════════════════════════════════════════
# _viz_common / style
# ═════════════════════════════════════════════════════════════════════════════

class TestVizCommonStyle(unittest.TestCase):
    def setUp(self):
        from skills._viz_common import style  # noqa: PLC0415
        self.style = style

    def test_spark_chars_length(self):
        self.assertEqual(len(self.style.SPARK_CHARS), 8)

    def test_spark_chars_range(self):
        # Verify U+2581 through U+2588.
        for i, ch in enumerate(self.style.SPARK_CHARS):
            self.assertEqual(ord(ch), 0x2581 + i)

    def test_constants_present(self):
        self.assertTrue(hasattr(self.style, "BG_COLOR"))
        self.assertTrue(hasattr(self.style, "FG_COLOR"))
        self.assertTrue(hasattr(self.style, "ACCENT_COLOR"))
        self.assertTrue(hasattr(self.style, "MOBILE_WIDTH_PX"))
        self.assertTrue(hasattr(self.style, "MOBILE_HEIGHT_PX"))
        self.assertTrue(hasattr(self.style, "MOBILE_DPI"))


if __name__ == "__main__":
    unittest.main()
