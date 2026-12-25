"""bin/ask.py visuals: validate, store and post an ask with attached files, and the edit that keeps the image.

Discord REST is stubbed (ask.discord, ask.discord_multipart); no network, no real channel.
"""
import importlib.util
import json
import os
import pathlib

import pytest

REPO = pathlib.Path(os.path.abspath(__file__)).parent.parent
_spec = importlib.util.spec_from_file_location("ask_visuals", REPO / "bin" / "ask.py")
ask = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ask)

MB = 1024 * 1024
# ui is buttons: reactions would add PUT calls to the stub's record.
SPEC = {"channel": "main", "title": "Approve the deck?", "problem": "Which?",
        "options": [{"label": "Yes"}, {"label": "No"}], "recommendation": 0,
        "ui": "buttons", "mention": [], "on_answer": {"type": "buzz", "shard": "main"}}


class Discord:
    def __init__(self):
        self.calls = []

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return 200, {"id": "m1"}


class Multipart:
    def __init__(self):
        self.calls = []

    def __call__(self, method, path, payload=None, files=None):
        self.calls.append((method, path, payload, files))
        return 200, {"id": "m1"}


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A fake workspace: ROOT, the workspace and the ask dir all point under tmp_path."""
    root = tmp_path.resolve()
    monkeypatch.setenv("KARAKOS_HOME", str(root))
    monkeypatch.setattr(ask, "ROOT", root)
    monkeypatch.setattr(ask, "ASK_DIR", root.joinpath("state", "asks"))
    monkeypatch.setattr(ask, "LOG", root.joinpath("logs", "ask.jsonl"))
    monkeypatch.setattr(ask.time, "sleep", lambda s: None)
    monkeypatch.setattr(ask, "channel_id", lambda c: "C1")
    return root


@pytest.fixture
def d(ws, monkeypatch):
    fake, multi = Discord(), Multipart()
    monkeypatch.setattr(ask, "discord", fake)
    monkeypatch.setattr(ask, "discord_multipart", multi)
    fake.multi = multi
    return fake


def deck(root):
    """A png and a pdf inside the workspace, under agents/main/ like the deck files."""
    base = root.joinpath("agents", "main", "projects", "deck")
    base.mkdir(parents=True)
    png, pdf = base / "p-01.png", base / "deck.pdf"
    png.write_bytes(b"\x89PNG fake-bytes")
    pdf.write_bytes(b"%PDF-1.4 fake")
    return png, pdf


def spec_with(*paths, **extra):
    return {**SPEC, "visuals": [{"path": str(p)} for p in paths], **extra}


def validated(spec):
    """validate() as post() runs it, then the visuals it resolves (None when the spec has none)."""
    ask.validate(spec)
    return ask.visuals_from_spec(spec)


# ---- 1. validate ------------------------------------------------------------

def test_validate_accepts_png_and_pdf_under_agents_main(ws):
    png, pdf = deck(ws)
    out = validated(spec_with(png, pdf))
    assert [v["kind"] for v in out] == ["image", "pdf"]
    assert out[0]["src"] == str(png) and out[0]["caption"] == ""


def test_validate_without_visuals_has_no_key(ws):
    assert validated(dict(SPEC)) is None


def test_validate_rejects_five_entries(ws):
    png, _ = deck(ws)
    with pytest.raises(ask.SpecError, match="visuals must be a list of 1-4 entries"):
        validated(spec_with(*[png] * 5))


def test_validate_rejects_two_pdfs(ws):
    _, pdf = deck(ws)
    with pytest.raises(ask.SpecError, match="visuals: at most one pdf"):
        validated(spec_with(pdf, pdf))


def test_validate_rejects_exe(ws):
    exe = ws / "tool.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(ask.SpecError, match="png, jpg, jpeg, webp, gif or pdf only"):
        validated(spec_with(exe))


def test_validate_rejects_missing_file(ws):
    with pytest.raises(ask.SpecError, match="file not found"):
        validated(spec_with(ws / "agents" / "nope.png"))


def test_validate_rejects_symlink_outside_workspace(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.png"
    outside.write_bytes(b"png")
    link = ws / "link.png"
    os.symlink(outside, link)
    with pytest.raises(ask.SpecError, match="must be inside the workspace"):
        validated(spec_with(link))


def test_validate_rejects_secrets_and_env_names(ws):
    (ws / "secrets").mkdir()
    s = ws / "secrets" / "key.png"
    s.write_bytes(b"png")
    with pytest.raises(ask.SpecError, match="that path is not allowed"):
        validated(spec_with(s))
    e = ws / "agents" / ".env.local.png"
    e.parent.mkdir(parents=True)
    e.write_bytes(b"png")
    with pytest.raises(ask.SpecError, match="that path is not allowed"):
        validated(spec_with(e))
    bare = ws / "agents" / ".env.local"          # the name as is: no image or pdf extension
    bare.write_bytes(b"x")
    with pytest.raises(ask.SpecError, match="png, jpg, jpeg, webp, gif or pdf only"):
        validated(spec_with(bare))


def test_validate_rejects_caption_of_101_characters(ws):
    png, _ = deck(ws)
    with pytest.raises(ask.SpecError, match="at most 100 characters"):
        validated({**SPEC, "visuals": [{"path": str(png), "caption": "x" * 101}]})


def test_validate_caption_of_100_is_fine(ws):
    png, _ = deck(ws)
    out = validated({**SPEC, "visuals": [{"path": str(png), "caption": "x" * 100}]})
    assert out[0]["caption"] == "x" * 100


def test_validate_rejects_total_over_9_mib_by_one_byte(ws):
    base = ws / "agents"
    base.mkdir()
    a, b = base / "a.png", base / "b.png"
    a.write_bytes(b"")
    b.write_bytes(b"")
    os.truncate(a, 9 * MB)
    os.truncate(b, 1)
    assert validated(spec_with(a))                              # 9 MiB exactly is fine
    with pytest.raises(ask.SpecError, match="over 9 MiB in total"):
        validated(spec_with(a, b))
    os.truncate(a, 9 * MB + 1)
    with pytest.raises(ask.SpecError, match="over 9 MiB in total"):
        validated(spec_with(a))


# ---- 2. post ----------------------------------------------------------------

def test_post_with_visuals_uploads_stored_copies(d, ws):
    png, pdf = deck(ws)
    saved = ask.post(spec_with(png, pdf))
    assert d.calls == []                                   # no plain discord post
    assert len(d.multi.calls) == 1
    method, path, payload, files = d.multi.calls[0]
    assert method == "POST" and path == "/channels/C1/messages"
    assert [f["name"] for f in files] == ["p-01.png", "deck.pdf"]
    assert [f["mime"] for f in files] == ["image/png", "application/pdf"]
    assert files[0]["data"] == png.read_bytes() and files[1]["data"] == pdf.read_bytes()
    assert payload["attachments"] == [{"id": 0, "filename": "p-01.png"}, {"id": 1, "filename": "deck.pdf"}]
    assert payload["embeds"][0]["image"] == {"url": "attachment://p-01.png"}
    assert payload["components"]                           # buttons stay
    assert payload["allowed_mentions"] == {"users": []}
    saved_file = json.loads((ws / "state" / "asks" / f"{saved['id']}.json").read_text())
    assert [v["stored"] for v in saved_file["visuals"]] == [f"{saved['id']}/visual-0.png", f"{saved['id']}/visual-1.pdf"]
    assert all("src" not in v for v in saved_file["visuals"])
    assert str(ws) not in json.dumps(saved_file)           # no absolute path anywhere in the ask file
    assert (ws / "state" / "asks" / saved["id"] / "visual-0.png").read_bytes() == png.read_bytes()
    assert (ws / "state" / "asks" / saved["id"] / "visual-1.pdf").read_bytes() == pdf.read_bytes()
    assert [v["name"] for v in saved_file["visuals"]] == ["p-01.png", "deck.pdf"]


def test_post_without_visuals_uses_plain_api(d, ws):
    ask.post(dict(SPEC))
    assert len(d.calls) == 1 and d.calls[0][1] == "/channels/C1/messages"
    assert d.multi.calls == []
    assert "attachments" not in d.calls[0][2]
    assert "image" not in d.calls[0][2]["embeds"][0]


def test_stored_layout_is_ask_id_and_visual_n(d, ws):
    png, _ = deck(ws)
    saved = ask.post(spec_with(png))
    folder = ws / "state" / "asks" / saved["id"]
    assert saved["visuals"][0]["stored"] == f"{saved['id']}/visual-0.png"
    assert sorted(p.name for p in folder.iterdir()) == ["visual-0.png"]
    assert (folder / "visual-0.png").read_bytes() == png.read_bytes()


def test_two_sources_with_one_basename_get_distinct_names(d, ws):
    a, b = ws / "agents" / "main" / "a", ws / "agents" / "main" / "b"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    (a / "p.png").write_bytes(b"\x89PNG first")
    (b / "p.png").write_bytes(b"\x89PNG second")
    saved = ask.post(spec_with(a / "p.png", b / "p.png"))
    assert [v["name"] for v in saved["visuals"]] == ["p.png", "1-p.png"]
    assert [f["name"] for f in d.multi.calls[0][3]] == ["p.png", "1-p.png"]
    assert [v["stored"] for v in saved["visuals"]] == [f"{saved['id']}/visual-0.png", f"{saved['id']}/visual-1.png"]


def test_embed_image_is_the_first_image_attachment(d, ws):
    png, pdf = deck(ws)
    saved = ask.post(spec_with(pdf, png))                   # the pdf comes first; the image is the picture
    payload = d.multi.calls[0][2]
    assert payload["embeds"][0]["image"] == {"url": "attachment://p-01.png"}
    assert saved["embed"]["image"] == {"url": "attachment://p-01.png"}


def test_post_prints_visual_count_to_stderr(ws, d, tmp_path, capsys, monkeypatch):
    png, pdf = deck(ws)
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec_with(png, pdf)))
    monkeypatch.setattr(ask, "discord_url", lambda a: "")
    assert ask.main(["post", "--spec", str(spec_file)]) == 0
    assert "visuals: 2" in capsys.readouterr().err


# ---- 3. edits keep the image -------------------------------------------------

def test_edit_keeps_image_and_sends_no_attachments(d, ws):
    png, pdf = deck(ws)
    saved = ask.post(spec_with(png, pdf))
    d.calls.clear()
    saved["status"] = "answered"
    saved["answer"] = {"label": "Yes", "by": "1001"}
    ask.render(saved)                                       # the closing edit
    ask.edit_open(saved)                                    # the stored open form, re-rendered
    assert len(d.calls) == 2
    for method, path, payload in d.calls:
        assert method == "PATCH"
        assert payload["embeds"][0]["image"] == {"url": "attachment://p-01.png"}
        assert "attachments" not in payload
    assert "image" in saved["embed"]                        # the stored embed itself is unchanged
