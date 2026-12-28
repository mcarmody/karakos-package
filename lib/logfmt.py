"""Log lines whose time carries its UTC offset.

Logs are written in the machine's local time while Discord and the message queue
use UTC; without an offset the two cannot be told apart in the file."""
import logging
import time


class OffsetFormatter(logging.Formatter):
    """`%(asctime)s` as `2026-12-28 00:46:24,123 -0800`."""

    def formatTime(self, record, datefmt=None):
        if datefmt:
            return super().formatTime(record, datefmt)
        t = time.localtime(record.created)
        return f"{time.strftime('%Y-%m-%d %H:%M:%S', t)},{int(record.msecs):03d} {time.strftime('%z', t)}"
