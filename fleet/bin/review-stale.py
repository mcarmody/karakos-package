#!/usr/bin/env python3
"""review-stale.py: find pending reviews whose source document changed after sending.

Scans inbox/<principal>/*.review.json with status "pending" and a "source" field. Prints one line per
stale review and exits 1:  STALE <id> <inbox file> source=<path> sent=<requested/revised>
A source this host cannot read prints MISSING ... sent_copy=unchanged|changed|absent instead (still
exit 1): it cannot be re-sent from that path. Find where it moved, or leave it if sent_copy=unchanged.
Exits 0 silently when none. Legacy sidecars without "source" are skipped.
NIENNA N-2026-10-06-126: a spec was edited after the principal was sent it for review.
Fix with: bin/review-request.sh <source> --id <ID> --note <what-changed.md>
"""
import argparse, hashlib, json, os, pathlib, socket, subprocess, sys

WS = pathlib.Path(os.path.abspath(__file__)).parent.parent
_LIB_DIR = str(pathlib.Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import hosts as _hosts  # noqa: E402
import principals as _principals  # noqa: E402

_PIDS = _principals.principal_discord_ids()
_PRIMARY_ACCOUNT = ((_principals.principal_for(_PIDS[0]) or {}).get("account") or "principal") if _PIDS else "principal"


def sync_from_pi(ws: pathlib.Path = WS):
    """Refresh local sidecars from the Pi, the review queue's source of truth (the principal decides
    there). No-op on the Pi itself and when REVIEW_REQUEST_NO_SEND is set. Never raises."""
    if os.environ.get("REVIEW_REQUEST_NO_SEND") or socket.gethostname() == _hosts.hostname("pi"):
        return
    inbox = pathlib.Path(ws) / "inbox" / _PRIMARY_ACCOUNT
    try:
        inbox.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["rsync", "-q", "-t", f"pi:{inbox}/*.review.json", f"{inbox}/"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            print(f"review-stale: refresh from Pi failed (rc={r.returncode}): {r.stderr.strip()}",
                  file=sys.stderr)
    except Exception as e:
        print(f"review-stale: refresh from Pi failed: {e}", file=sys.stderr)


def _sent_copy(inbox: pathlib.Path, m: dict, sc: pathlib.Path) -> str:
    """'unchanged' when the copy the principal was sent still hashes to source_sha256, so no newer
    version is known; 'changed' or 'absent' otherwise."""
    copy = inbox / (m.get("file") or sc.name[: -len(".review.json")])
    try:
        return "unchanged" if hashlib.sha256(copy.read_bytes()).hexdigest() == m.get("source_sha256") else "changed"
    except OSError:
        return "absent"


def find_stale(inbox: pathlib.Path, ws: pathlib.Path = WS):
    out = []
    for sc in sorted(inbox.glob("*.review.json")):
        try:
            m = json.loads(sc.read_text())
        except Exception:
            continue
        if m.get("status") != "pending" or not m.get("source"):
            continue
        src = pathlib.Path(m["source"])
        if not src.is_absolute():
            src = ws / src
        try:
            cur = hashlib.sha256(src.read_bytes()).hexdigest()
        except OSError:
            cur = None
        if cur != m.get("source_sha256"):
            sent = m.get("revised") or m.get("requested") or "?"
            head = f"{m.get('id') or '-'} {m.get('file') or sc.name} source={m['source']} sent={sent}"
            if cur is None:
                # The source is gone from this host (deleted, moved, or it lives on the other
                # host). There is nothing to re-send from it, so say so instead of STALE.
                out.append(f"MISSING {head} sent_copy={_sent_copy(inbox, m, sc)}")
            else:
                out.append(f"STALE {head}")
    return out


def selftest():
    """Negative control for verify-gates.sh: a changed source MUST read as STALE and a missing one
    as MISSING (exit 1 both); an unchanged one, a decided review and a legacy sidecar must not."""
    import tempfile
    fails = []
    with tempfile.TemporaryDirectory() as d:
        ws = pathlib.Path(d); inbox = ws / "inbox"; inbox.mkdir()
        doc = ws / "doc.md"; doc.write_text("v1\n")
        h = hashlib.sha256(doc.read_bytes()).hexdigest()

        def sidecar(name, **m):
            (inbox / f"{name}.review.json").write_text(json.dumps(m))

        def run():
            return find_stale(inbox, ws)

        sidecar("a", id="A", status="pending", source="doc.md", source_sha256=h)
        sidecar("legacy", id="L", status="pending")
        sidecar("done", id="D", status="approved", source="doc.md", source_sha256="0" * 64)
        if run():
            fails.append(f"clean tree flagged: {run()}")
        doc.write_text("v2\n")
        if [l.split()[:2] for l in run()] != [["STALE", "A"]]:
            fails.append(f"edited source not flagged STALE exactly once: {run()}")
        doc.unlink()
        if [l.split()[:2] for l in run()] != [["MISSING", "A"]]:
            fails.append(f"missing source not flagged MISSING: {run()}")
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["--inbox", str(inbox), "--workspace", str(ws), "--no-sync"])
        if rc != 1:
            fails.append("main() did not exit 1 on a stale review")
    for f in fails:
        print(f"selftest FAIL: {f}", file=sys.stderr)
    if not fails:
        print("review-stale selftest: ok")
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--inbox", default=str(WS / "inbox" / _PRIMARY_ACCOUNT))
    ap.add_argument("--workspace", default=str(WS), help="root for relative source paths")
    ap.add_argument("--no-sync", action="store_true", help="skip refreshing sidecars from the Pi")
    ap.add_argument("--sync-only", action="store_true", help="only refresh sidecars from the Pi")
    ap.add_argument("--selftest", action="store_true", help="run the negative control and exit")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.no_sync:
        sync_from_pi(pathlib.Path(a.workspace))
    if a.sync_only:
        return 0
    lines = find_stale(pathlib.Path(a.inbox), pathlib.Path(a.workspace))
    for line in lines:
        print(line)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
