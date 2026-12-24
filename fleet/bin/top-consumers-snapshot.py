#!/usr/bin/env python3
"""top-consumers-snapshot.py — top 10 processes by swap, RSS and CPU.

Written for the dashboard's System page. Run from cron every ten minutes,
writing data/top-consumers.json; the dashboard reads that file rather
than shelling out per request, so a page load costs nothing.

Two things it does that `ps` alone does not:

  * swap per process, from /proc/<pid>/status VmSwap. `ps` has no swap column,
    and on a memory-constrained box swap is the number that matters: swap spread
    across the agent fleet is what makes a host feel wedged.
  * CPU sampled over a real interval. `ps %cpu` is an average over the
    process's whole lifetime, so an 8-hour-old daemon that spun hard once
    reads busy forever and a process eating a core right now reads quiet.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
OUT = _paths.data() / "top-consumers.json"
SAMPLE_SECONDS = 3.0
TOP_N = 10
CLK = os.sysconf("SC_CLK_TCK")


def cmdline(pid):
    try:
        raw = (Path("/proc") / pid / "cmdline").read_bytes()
    except OSError:
        return None
    text = raw.replace(b"\0", b" ").decode(errors="replace").strip()
    if text:
        return text
    try:  # kernel threads have an empty cmdline
        return "[" + (Path("/proc") / pid / "comm").read_text().strip() + "]"
    except OSError:
        return None


def label(cmd):
    """A name a person can scan. Full argv is unreadable in a table and the
    interesting part of an agent process is which agent it is."""
    cmd = re.sub(r"--system-prompt-file \S*/agents/([\w-]+)/\S*", r"[\1]", cmd)
    cmd = re.sub(r"--agent ([\w-]+)", r"[\1]", cmd)
    # Every absolute path down to its basename. Full paths are all prefix here
    # (~/.karakos/workspace/... on every one) and the prefix is the
    # part that pushes the distinguishing tail out of the column.
    cmd = re.sub(r"(?<![\w=])/\S*/([^/\s]+)", r"\1", cmd)
    cmd = re.sub(r"\s+", " ", cmd).strip()
    return cmd[:90]


def sample():
    procs = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        cmd = cmdline(pid)
        if not cmd:
            continue
        swap_kb = rss_kb = 0
        try:
            for line in (Path("/proc") / pid / "status").read_text().splitlines():
                if line.startswith("VmSwap:"):
                    swap_kb = int(line.split()[1])
                elif line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
        except (OSError, ValueError, IndexError):
            continue
        try:
            fields = (Path("/proc") / pid / "stat").read_text().rsplit(") ", 1)[1].split()
            jiffies = int(fields[11]) + int(fields[12])
        except (OSError, ValueError, IndexError):
            continue
        procs[pid] = {
            "pid": int(pid),
            "cmd": label(cmd),
            "swap_mb": round(swap_kb / 1024, 1),
            "rss_mb": round(rss_kb / 1024, 1),
            "_j0": jiffies,
        }
    return procs


def main():
    procs = sample()
    time.sleep(SAMPLE_SECONDS)
    for pid, p in list(procs.items()):
        try:
            fields = (Path("/proc") / pid / "stat").read_text().rsplit(") ", 1)[1].split()
            delta = int(fields[11]) + int(fields[12]) - p["_j0"]
        except (OSError, ValueError, IndexError):
            delta = 0  # exited mid-sample; it is not a live consumer
        p["cpu_pct"] = round(delta / CLK / SAMPLE_SECONDS * 100, 1)
        del p["_j0"]

    rows = list(procs.values())
    top = lambda key: sorted(rows, key=lambda r: -r[key])[:TOP_N]

    with open("/proc/meminfo") as fh:
        mem = {}
        for line in fh:
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0])

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": os.uname().nodename,
        "sample_seconds": SAMPLE_SECONDS,
        "totals": {
            "swap_used_mb": round((mem["SwapTotal"] - mem["SwapFree"]) / 1024),
            "swap_total_mb": round(mem["SwapTotal"] / 1024),
            "mem_used_mb": round((mem["MemTotal"] - mem["MemAvailable"]) / 1024),
            "mem_total_mb": round(mem["MemTotal"] / 1024),
            "load1": os.getloadavg()[0],
            "cpus": os.cpu_count(),
            "process_count": len(rows),
            "swapped_process_mb": round(sum(r["swap_mb"] for r in rows)),
        },
        "swap": top("swap_mb"),
        "rss": top("rss_mb"),
        "cpu": top("cpu_pct"),
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    tmp.replace(OUT)  # atomic: the dashboard never reads a half-written file
    return payload


if __name__ == "__main__":
    p = main()
    if "--quiet" not in sys.argv:
        print(f"{OUT}: {p['totals']['process_count']} processes, "
              f"{p['totals']['swapped_process_mb']} MB swapped, load {p['totals']['load1']}")
