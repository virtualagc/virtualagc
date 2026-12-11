#!/usr/bin/env python3
"""Build ONE PDF of DPS screen captures from examples/flights/oi30_screens.py's output.

    oi30_screens_pdf.py OUT.pdf  LABEL=DIR [LABEL=DIR ...]  [--build OI30] [--sw PASS] [--mf GNC]

Each LABEL=DIR is a context (the major mode the captures were taken in, e.g. OPS101=~/x/shots); DIR holds LABEL.json and the PNGs.
One PDF page per screenshot, the page exactly the screenshot's pixel size plus a caption strip (1 pixel = 1 point; PNGs are embedded
lossless, never resampled).  The caption, outside the picture:

    OI30_PASS_GNC_SPEC_050_001            <- build, software, major function, SPEC/DISP, number, sequence
    OPS101 | page title as the screen shows it | key sequence SPEC 5 0 PRO

The same number seen in several contexts gets a screenshot per DISTINCT layout (the screen text with every digit blanked, and the
clock removed, is the signature): _001, _002, ...  A page whose layout is identical in two modes appears once, with the modes listed.
SPEC or DISP is a guess: the DEU has one key for both, and a page that carries item numbers with entry fields is called a SPEC,
one that has none a DISP.  The key sequence in the caption is exact.
"""
import json
import os
import re
import sys

from PIL import Image
from reportlab.pdfgen import canvas

CAP = 46


def signature(text):
    text = "\n".join(l for l in text.splitlines() if "ILLEGAL ENTRY" not in l and "FLEX" not in l and "BCE BYP" not in l)   # the status row, which a message replaces      # a refused earlier number's message is not the layout
    t = re.sub(r"(\d+/)?\d\d:\d\d:\d\d(\.\d+)?", "", text)
    t = re.sub(r"[0-9]", "#", t)
    return "\n".join(l.rstrip() for l in t.splitlines() if l.strip())


def kind_of(text):
    body = "\n".join(text.splitlines()[1:])
    return "SPEC" if re.search(r"_{2,}|\bITEM\b|^\s*\d{1,2}\s+\S", body, re.M) and "_" in body else "DISP"


def title_of(text):
    for l in text.splitlines():
        if l.strip():
            return re.sub(r"\s+", " ", l.strip())
    return ""


def main():
    args = [a for a in sys.argv[1:]]
    opt = {"--build": "OI30", "--sw": "PASS", "--mf": "GNC"}
    for k in list(opt):
        if k in args:
            i = args.index(k)
            opt[k] = args[i + 1]
            del args[i:i + 2]
    out, ctxs = args[0], [a.split("=", 1) for a in args[1:]]
    pages = {}
    skipped = {}
    clean = set()           # (mode, number) with a capture that carries no stale message: a dirty one of the same page is dropped
    for label, d in ctxs:
        d = os.path.expanduser(d)
        jp0 = [q for q in (os.path.join(d, label + ".json"), os.path.join(d, label + "c.json")) if os.path.exists(q)][0]
        for rec in json.load(open(jp0)):
            if rec.get("kind") == "SPEC" and not rec.get("illegal") and rec.get("png") and "ILLEGAL ENTRY" not in rec["text"]:
                clean.add((label, rec["num"]))
    for label, d in ctxs:
        d = os.path.expanduser(d)
        jp = [q for q in (os.path.join(d, label + ".json"), os.path.join(d, label + "c.json")) if os.path.exists(q)][0]   # LABEL.json, or a re-capture's LABELc.json
        for rec in json.load(open(jp)):
            if rec.get("kind") != "SPEC" or rec.get("illegal") or not rec.get("png"):
                continue
            if "ILLEGAL ENTRY" in rec["text"] and (label, rec["num"]) in clean:
                continue
            if "NO CFMT BKGD" in rec["text"]:      # PASS has no format background for the page: not the screen, a build defect
                skipped.setdefault(rec["num"], []).append(label)
                continue
            sig = signature(rec["text"])
            ent = pages.setdefault(rec["num"], [])
            for e in ent:
                if e["sig"] == sig:
                    e["modes"].append(label)
                    if "ILLEGAL ENTRY" in e["rec"]["text"] and "ILLEGAL ENTRY" not in rec["text"]:
                        e["rec"], e["png"] = rec, os.path.join(d, rec["png"])      # the capture without a stale message
                    break
            else:
                ent.append(dict(sig=sig, modes=[label], rec=rec, png=os.path.join(d, rec["png"])))
    c = None
    n = 0
    for num in sorted(pages):
        for seq, e in enumerate(pages[num], 1):
            im = Image.open(e["png"])
            w, h = im.size
            if c is None:
                c = canvas.Canvas(out, pagesize=(w, h + CAP))
                c.setTitle("%s %s %s DPS screen captures" % (opt["--build"], opt["--sw"], opt["--mf"]))
            c.setPageSize((w, h + CAP))
            kind = kind_of(e["rec"]["text"])
            cap = "%s_%s_%s_%s_%03d_%03d" % (opt["--build"], opt["--sw"], opt["--mf"], kind, num, seq)
            c.setFont("Helvetica-Bold", 14)
            c.drawString(8, h + CAP - 18, cap)
            c.setFont("Helvetica", 9)
            c.drawString(8, h + CAP - 34, "%s | %s | keys: SPEC %s PRO" % (",".join(e["modes"]), title_of(e["rec"]["text"])[:70],
                                                                         " ".join(str(num))))
            c.drawImage(e["png"], 0, 0, width=w, height=h)      # embedded as is (PNG: lossless Flate)
            c.showPage()
            n += 1
    if c is None:
        raise SystemExit("no pages")
    c.save()
    print("%d screenshots -> %s" % (n, out))
    for k in sorted(skipped):
        print("  skipped SPEC %d (NO CFMT BKGD) in %s" % (k, ",".join(skipped[k])))


if __name__ == "__main__":
    main()
