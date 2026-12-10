#!/usr/bin/env python3
"""Render the OI-30.17 DPS display formats from the flight source: static text where the cards put it, every data field as X's.

    oi30_menus.py [--src ~/workspace/PFS/OI301700] [--out DIR] [--only CG2011,CG0180]

The display formats are DFG decks carried as `C ` comment cards inside the CG/CS/CV/XG/XD*.hal compool sources (OI-30 has no
separate dfg decks).  This reads those cards and draws each page the way the PASS User's Guide does: CHAR text at its XC/YC
position, item-entry fields as the underscores the text carries, VPARM data fields as X's of the card's FMT width.  Written:

    OUT/oi30-menus.txt   every page as text
    OUT/oi30-menus.json  the catalog (file, header, module name, purpose, lines)
    OUT/oi30-menus.pdf   one page per display: an image of the screen AND its text (selectable), for a reader that needs text

What it does NOT do: the DEU's own header line (display ID, the DPS clock) is not in the cards; fields drawn at run-time positions
(YCR=, XCR=) and the highlighted/blinking attributes are not drawn; graphics (ADI, brackets, bars) are a marker only.  A page
that overlays several formats (e.g. background text shown only in one mode) is drawn with all of them, which can overprint.
"""
import argparse
import json
import os
import re
import sys

COLS, ROWS = 51, 26


def cards(path):
    out = []
    for line in open(path, errors="replace"):
        line = line.rstrip("\n")
        if not line.startswith("C ") or line.startswith("C/"):
            continue
        body = line[2:72]
        if re.match(r"\s*(\*/|\*@|\*\s|\*$|\*\*)", body) or body.strip().startswith("*"):
            continue
        body = re.sub(r"\*/.*?/\*", "", body)
        out.append(body.rstrip())
    return out


def statements(text):
    st, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth <= 0:
            if cur.strip() != "":
                st.append(cur.strip())
            cur = ""
            depth = 0
        else:
            cur += ch
    if cur.strip():
        st.append(cur.strip())
    return st


def render(path):
    cs = cards(path)
    # the cards run on across lines: a statement ends at its comma, so join the lines (CHAR text keeps its own spaces)
    text = "".join(c.ljust(0) + "\n" if False else c for c in cs)
    grid = {}
    x, y, lm = 1, 1, 1
    fmt = (7, 2)
    notes = []
    attr = "S"

    def put(s):
        nonlocal x
        for ch in s:
            if 1 <= x <= 80 and 1 <= y <= 30 and (ch != " " or (y, x) not in grid):
                grid[(y, x)] = ch
            x += 1

    for stmt in statements(text):
        s = stmt.strip()
        m = re.match(r"XC=(\d+)(A?)$", s)
        if m:
            if not m.group(2):
                x = lm = int(m.group(1))
            continue
        m = re.match(r"YC=(\d+)$", s)
        if m:
            y = int(m.group(1)); continue
        if s == "CARRTN":
            y += 1; x = lm; continue
        m = re.match(r"CHAR=\((.*)\)$", s, re.S)
        if m:
            put(m.group(1)); continue
        m = re.match(r"VPARM=\((.*)\)$", s, re.S)
        if m:
            a = m.group(1)
            f = re.search(r"FMT=(\d+)\.(\d+)", a)
            at = re.search(r"ATTR=(\w)", a)
            if f:
                fmt = (int(f.group(1)), int(f.group(2)))
            if at:
                attr = at.group(1)
            w, d = fmt
            if attr == "D" and (w, d) == (9, 0):
                put("XXX/XX:XX:XX")
            elif d > 0:
                put("X" * max(1, w - d - 1) + "." + "X" * d)
            else:
                put("X" * w)
            continue
        if s.startswith("SPCHAR"):
            put("|"); continue
        if re.match(r"(YCR|XCR|RTC|BLINK|BLINKR|RATE|AXIS|VARY|DMDUPD|HEADER|INCLUDE|STAT|ITEM|OPTION|UPDATE|STATIC|END|DYN|FLASH|"
                    r"PAGE|BRIGHT|DIM|OVERBRIGHT|NORMAL|BG|FG)\b", s) or "=" in s or s.isalpha():
            continue
    rows = []
    for yy in range(1, 31):
        line = "".join(grid.get((yy, xx), " ") for xx in range(1, 81)).rstrip()
        rows.append(line)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def meta(path):
    hdr = mod = ""
    purpose = []
    grab = False
    for line in open(path, errors="replace"):
        if line.startswith("C HEADER="):
            hdr = line[2:].split(",")[0].replace("HEADER=", "").strip()
        m = re.search(r"MODULE NAME:\s+(.*?)\s*,\d{6}", line)
        if m and not mod:
            mod = m.group(1).strip()
        if "PURPOSE:" in line:
            grab = True
        if grab:
            t = re.sub(r"^C \*/\s*|\s*,\d{6}\s*$", "", line.rstrip())
            t = re.sub(r"^C \*/?\s*", "", t)
            if t.strip().startswith(("INPUT", "OUTPUT", "REFERENCE", "ERROR", "CALL", "EXTERNAL", "LOCAL", "NOTES")):
                grab = False
            elif len(purpose) < 8 and t.strip():
                purpose.append(re.sub(r"^PURPOSE:\s*", "", t.strip()))
    return hdr, mod, purpose


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", default=os.path.expanduser("~/workspace/PFS/OI301700"))
    ap.add_argument("--out", default=".")
    ap.add_argument("--only")
    a = ap.parse_args()
    files = []
    for d in ("APPLSRC", "SSSRC"):
        p = os.path.join(a.src, d)
        for f in sorted(os.listdir(p)):
            if f.endswith(".hal") and re.match(r"(CG|CS|CV|CD|XG|XD|XS|XV)", f):
                if "CHAR=(" in open(os.path.join(p, f), errors="replace").read():
                    files.append(os.path.join(p, f))
    if a.only:
        want = set(a.only.split(","))
        files = [f for f in files if os.path.basename(f)[:-4] in want]
    cat = []
    for f in files:
        rows = render(f)
        hdr, mod, purpose = meta(f)
        cat.append(dict(file=os.path.basename(f), header=hdr, module=mod, purpose=purpose, lines=rows))
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "oi30-menus.txt"), "w") as fh:
        for c in cat:
            fh.write("=" * 60 + "\n%s  HEADER %s  %s\n" % (c["file"], c["header"], c["module"]) + "=" * 60 + "\n")
            fh.write("\n".join(c["lines"]) + "\n\n")
    json.dump(cat, open(os.path.join(a.out, "oi30-menus.json"), "w"), indent=1)
    print("%d displays -> %s" % (len(cat), a.out))
    try:
        pdf(cat, os.path.join(a.out, "oi30-menus.pdf"))
    except ImportError as e:
        print("no PDF (%s)" % e)


def pdf(cat, path):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(path, pagesize=letter)
    W, H = letter
    c.setTitle("OI-30.17 PASS display formats, rendered from the flight source (data fields shown as X)")
    c.setFont("Helvetica-Bold", 16)
    c.drawString(54, H - 90, "OI-30.17 PASS display formats")
    c.setFont("Helvetica", 11)
    for i, t in enumerate(("Rendered from the OI-30.17 flight-software source (the DFG format cards in the CG/CS/CV/XG/XD compools).",
                           "Static text at its screen position; every data field is drawn as X's of its FMT width; item-entry fields",
                           "are the underscores the text carries.  The DEU header line (display ID, DPS clock) is not in the cards.",
                           "Each page: the display's file, HEADER, module name and purpose, then the screen as an image and as text.")):
        c.drawString(54, H - 120 - 16 * i, t)
    c.showPage()
    for cc in cat:
        c.setFont("Helvetica-Bold", 12)
        c.drawString(40, H - 40, "%s   HEADER %s   %s" % (cc["file"], cc["header"], cc["module"]))
        c.setFont("Helvetica", 8)
        y = H - 56
        for p in cc["purpose"][:6]:
            c.drawString(40, y, p[:130]); y -= 10
        # the screen: a black panel, green monospace text
        top = y - 8
        ph = 26 * 11 + 16
        c.setFillColorRGB(0, 0, 0)
        c.rect(40, top - ph, 51 * 7.0 + 24, ph, fill=1, stroke=0)
        c.setFillColorRGB(0.35, 1.0, 0.35)
        c.setFont("Courier", 11.6)
        ty = top - 18
        for ln in cc["lines"][:26]:
            c.drawString(52, ty, ln[:60]); ty -= 11
        c.setFillColorRGB(0, 0, 0)
        # the same text again as a text block (extractable, uncolored)
        c.setFont("Courier", 7.2)
        ty = top - ph - 16
        c.drawString(40, ty, "TEXT OF THE SCREEN ABOVE:"); ty -= 9
        for ln in cc["lines"][:30]:
            c.drawString(40, ty, ln[:100]); ty -= 8
        c.showPage()
    c.save()


if __name__ == "__main__":
    sys.exit(main())
