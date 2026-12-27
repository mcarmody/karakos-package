"""sheet.py OUT COLS NAME...: a contact sheet from renders/."""
import sys
from pathlib import Path
from PIL import Image
R = Path(__file__).parent / "renders"; out, cols, names = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
ims = [Image.open(R / f"{n}.png").convert("RGB") for n in names]; w = max(i.width for i in ims) + 24
rows = [ims[i:i + cols] for i in range(0, len(ims), cols)]; im = Image.new("RGB", (w * cols + 24, sum(max(i.height for i in r) + 24 for r in rows) + 24), "#8c8479"); y = 24
for r in rows:
    for c, i in enumerate(r): im.paste(i, (24 + c * w, y))
    y += max(i.height for i in r) + 24
im.save(out)
