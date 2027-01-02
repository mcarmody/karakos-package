"""bin/read-page.py: four methods in order, a wall is never taken for the page, nothing is cut."""
import http.server
import importlib.util
import os
import threading
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("read_page", Path(os.path.abspath(__file__)).parent.parent / "bin" / "read-page.py")
rp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rp)

LONG = "The rink opens at noon and closes at nine. " * 40


def _run(answers, calls):
    def method(name):
        def go(url):
            calls.append(name)
            answer = answers[name]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return go
    return {name: method(name) for name in rp.METHODS}


def test_the_next_method_runs_only_when_the_one_before_failed():
    calls, lines = [], []
    answers = {"plain": rp.Failed("HTTP 403", 403), "headless": "the page", "window": "never asked", "archive": "never asked"}
    assert rp.read("https://x.test", run=_run(answers, calls), log=lines.append) == ("the page", 0)
    assert calls == ["plain", "headless"]
    assert lines == ["plain: failed: HTTP 403", "headless: read, 8 characters"]


def test_all_are_tried_before_it_gives_up_and_each_is_named():
    calls, lines = [], []
    answers = {"plain": rp.Failed("HTTP 403", 403), "headless": OSError("x"), "window": rp.Failed("HTTP 429", 429),
               "archive": rp.Failed("the archive has no copy")}
    assert rp.read("https://x.test", run=_run(answers, calls), log=lines.append) == (None, 1)
    assert calls == list(rp.METHODS)
    assert [line.split(":")[0] for line in lines] == list(rp.METHODS)


def test_two_no_such_page_answers_end_it_and_one_does_not():
    gone, calls = rp.Failed("HTTP 404", 404), []
    assert rp.read("u", run=_run({"plain": gone, "headless": gone, "window": "x", "archive": "x"}, calls), log=str) == (None, 4)
    assert calls == ["plain", "headless"]
    assert rp.read("u", run=_run({"plain": gone, "headless": "page", "window": "x", "archive": "x"}, []), log=str) == ("page", 0)


@pytest.mark.parametrize("status,text", [
    (403, LONG), (503, LONG), (200, ""), (200, "Loading"),
    (200, "Just a moment... " + "Checking the site connection. " * 20),
    (200, "Please complete the CAPTCHA to go on. " * 15),
    (200, "Access to this page has been denied. " * 15),
])
def test_a_refusal_a_wall_or_an_empty_shell_is_not_the_page(status, text):
    with pytest.raises(rp.Failed):
        rp.judge(status, text)


def test_a_long_page_that_mentions_a_captcha_is_still_the_page():
    text = LONG * 3 + " Our form has a CAPTCHA."
    assert rp.judge(200, text) == text


def test_links_keep_their_address_and_scripts_are_dropped():
    html = ('<html><head><title>Rates</title><script>var secret=1</script></head><body><p>See the '
            '<a href="/flyer.pdf">flyer</a></p><table><tr><td>Infant</td><td>$90</td></tr></table></body></html>')
    text = rp.html_text(html, "https://x.test/a/")
    assert "flyer <https://x.test/flyer.pdf>" in text and "secret" not in text
    assert text.startswith("Rates\n") and "Infant | $90" in text


def test_a_script_that_holds_markup_and_an_unclosed_link_do_not_spoil_the_text():
    html = ("<body><script>document.write('<p>no</p>')</script><svg><title>icon</title><a href='/n'>no</a></svg>"
            "<a href='/one'>One<a href='/two'>Two</a><p>End &amp; done</p></body>")
    text = rp.html_text(html, "https://x.test/")
    assert "no" not in text.replace("One", "") and "icon" not in text
    assert "One <https://x.test/one>" in text and "Two <https://x.test/two>" in text and "End & done" in text


def test_matches_give_line_numbers_and_context():
    assert rp.matches("a\nb\nRate: 5\nd\ne\nf\nrate 6", ["rate"], 1) == "2: b\n3: Rate: 5\n4: d\n--\n6: f\n7: rate 6"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.test/a", "/etc/passwd", "-o/tmp/x"])
def test_only_web_addresses(url):
    with pytest.raises(SystemExit) as stop:
        rp.main(["--", url])
    assert stop.value.code == 2


def test_a_real_page_comes_back_whole(tmp_path, monkeypatch, capsys):
    body = "<html><body>" + "".join(f"<p>Line {n} of the policy</p>" for n in range(20000)) + "</body></html>"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(rp, "on_the_pi", lambda: False)
    out = tmp_path / "page.txt"
    try:
        code = rp.main([f"http://127.0.0.1:{server.server_port}/", "-e", "line 19999 ", "-C", "0", "--out", str(out)])
    finally:
        server.shutdown()
    printed = capsys.readouterr().out.splitlines()
    assert code == 0 and printed == ["20000: Line 19999 of the policy", str(out)]
    assert "Line 0 of the policy" in out.read_text()


def test_an_archived_copy_opens_with_the_day_it_was_saved(monkeypatch):
    asked, lines = [], []
    rows = '[["timestamp","original"],["20260302111213","https://x.test/a.pdf"]]'
    monkeypatch.setattr(rp.subprocess, "run", lambda *a, **k: rp.subprocess.CompletedProcess(a, 0, rows, ""))
    monkeypatch.setattr(rp, "plain", lambda url, headers: asked.append((url, headers)) or LONG)
    text, code = rp.read("https://x.test/a.pdf", ("archive",), log=lines.append)
    assert code == 0 and text.startswith("[Archived copy, saved 2026-03-02.") and text.endswith(LONG)
    assert asked == [("https://web.archive.org/web/20260302111213id_/https://x.test/a.pdf", ())]
    assert lines[0].endswith(", saved 2026-03-02")
    monkeypatch.setattr(rp.subprocess, "run", lambda *a, **k: rp.subprocess.CompletedProcess(a, 0, "[]", ""))
    assert rp.read("https://x.test/a.pdf", ("archive",), log=lines.append) == (None, 1)
    assert lines[-1] == "archive: failed: the archive has no copy"


def test_a_busy_archive_is_asked_once_more_and_a_missing_page_is_not(monkeypatch):
    rows = '[["timestamp","original"],["20260302111213","https://x.test/a"]]'
    monkeypatch.setattr(rp.subprocess, "run", lambda *a, **k: rp.subprocess.CompletedProcess(a, 0, rows, ""))
    waits, answers = [], []
    monkeypatch.setattr(rp.time, "sleep", waits.append)

    def plain(url, headers):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(rp, "plain", plain)
    answers[:] = [rp.Failed("HTTP 503", 503), LONG]
    assert rp.archive("https://x.test/a").endswith(LONG) and waits == [rp.ARCHIVE_WAIT_S]
    answers[:] = [rp.Failed("HTTP 404", 404), LONG]
    with pytest.raises(rp.Failed):
        rp.archive("https://x.test/a")
    assert len(waits) == 1


def test_on_the_pi_the_desktop_reads_and_the_text_is_saved_here(tmp_path, monkeypatch, capsys):
    ran = []

    def run(argv, **kwargs):
        ran.append(argv)
        return rp.subprocess.CompletedProcess(argv, code, body, None)

    monkeypatch.setattr(rp, "on_the_pi", lambda: True)
    monkeypatch.setattr(rp, "read", lambda *a, **k: pytest.fail("no method may run on the Pi"))
    monkeypatch.setattr(rp.subprocess, "run", run)
    out, url = tmp_path / "page.txt", "https://x.test/a?b=1&c=$(id)"
    code, body = 0, "Rate: 5\nother\n".encode()
    assert rp.main([url, "-e", "rate", "-C", "0", "--out", str(out)]) == 0
    assert out.read_text() == "Rate: 5\nother\n" and capsys.readouterr().out == f"1: Rate: 5\n{out}\n"
    assert ran[0][-1].endswith("--out - -- 'https://x.test/a?b=1&c=$(id)'")
    code, body = 4, b""
    assert rp.main([url]) == 4


def test_links_in_an_archived_page_point_at_the_site_it_came_from():
    page = f"<html><body><a href='/dates.aspx'>Dates</a><p>{LONG}</p></body></html>".encode()
    saved = "https://web.archive.org/web/20261205000000id_/https://x.test/home"
    assert "Dates <https://x.test/dates.aspx>" in rp.page_text(200, "text/html", saved, page)
