#!/usr/bin/env python3
"""Turn a plain-text email body into minimal HTML so every mail client reflows it.

Line breaks should not be hardcoded except after paragraphs. A text/plain-only
message is shown as fixed lines by some clients, so a plain-text send can read
as chopped up even when the source has no hard wraps. Send both parts:

    bin/gog-send-guard-amos.sh send --account agent@example.com --to X \
      --subject S --body-file body.txt \
      --body-html "$(bin/text-to-email-html.py body.txt)"

Rules: blank line = paragraph break; consecutive lines starting "- " or
"1. " become a list; any other single newline inside a paragraph is joined
with a space (it was a wrap, not a break); a short one-line block with no
end punctuation becomes a bold heading; a block of only short lines (a
sign-off) keeps its line breaks; *word* becomes <em>word</em>.
"""
import html
import re
import sys


def inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", s)
    return re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', s)


def convert(text: str) -> str:
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l.rstrip() for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        bullets = all(re.match(r"\s*-\s+", l) for l in lines)
        numbered = all(re.match(r"\s*\d+\.\s+", l) for l in lines)
        if bullets or numbered:
            tag = "ul" if bullets else "ol"
            marker = re.compile(r"^\s*(-|\d+\.)\s+")
            items = "".join("<li>" + inline(marker.sub("", l)) + "</li>" for l in lines)
            out.append(f"<{tag}>{items}</{tag}>")
        elif len(lines) == 1 and len(lines[0]) < 60 and not re.search(r"[.,:;!?]$", lines[0]):
            out.append(f"<p><strong>{inline(lines[0].strip())}</strong></p>")  # a short heading line
        elif len(lines) > 1 and all(len(l) < 40 for l in lines):
            out.append("<p>" + "<br>".join(inline(l.strip()) for l in lines) + "</p>")  # sign-off / address block
        else:
            out.append(f"<p>{inline(' '.join(l.strip() for l in lines))}</p>")
    return ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;'
            'line-height:1.5">' + "\n".join(out) + "</div>")


if __name__ == "__main__":
    src = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else sys.stdin.read()
    sys.stdout.write(convert(src))
