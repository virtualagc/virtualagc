#!/usr/bin/env python3
"""Derive a CON80 (link-control deck set) for OI-30.17 from OI-34.06's.

    oi30_con80.py OI340600/CON80 OUT_DIR [OI301700-source-root] [--keep-dr] [--strict]

OI301700/CON80 is empty in PFS: the OI-30.17 recovery brought back HAL/S and
AP-101S sources only.  OI-34.06's CON80 is the same layout four releases on,
and it carries its own change history, which is what makes a derivation
possible rather than a guess:

* every change is a comment card `*@ CR=..,A=(seqs);  text  OIyy.zz  FILE
  NNNNNN rr` giving the release (OIyy.zz) and the sequence numbers it added
  (A=) or changed (C=).  OI-30.17 predates OI32.xx, so a card named in the
  A= list of a comment tagged OI32.xx or later (and the comment itself) did
  not exist in OI-30.17 and is dropped.  C= and D= lists are NOT reversed:
  the text a card had before is not recorded anywhere we have.
* Memory-layout changes (the GNC code moved to GPC upper memory, OI33.01 and
  OI34.01, with the cards they deleted) are KEPT unless --strict: what they
  deleted is not recoverable, so reversing only their additions would build a
  layout that never existed.  The modules are the same; the addresses are
  ours either way.
* OI-34.06 sources that OI-30.17 has no file for (APPLSRC 34, SSSRC 3, ...:
  `only_in_34`) cannot be linked, so a card that INSERTs one is dropped; a
  card that merely names one in a LIBRARY or CRTFMTCU list has the name
  removed from the list.

Everything this does is printed, and written to OUT_DIR/DERIVATION.txt, so
that a link failure can be traced to a rule.  The result is a RECONSTRUCTION:
there is no OI-30.17 memory image to compare it with (the DASS dumps are
OI-34), so what can be checked is self-consistency -- unresolved references,
phase sizes, the fixed addresses the FCOS and the I-load areas need.

Nothing here is flight software; the rules are.  The output is flight-software
build control and stays out of the repository.
"""
import os
import re
import sys

CUT = (32, 0)          # first release tag that is NOT in OI-30.17 (no OI31.xx exists)
TAG = re.compile(r"OI(\d\d)\.(\d\d)")
SEQ = re.compile(r"\s(\d{6})([A-Z0-9]{2})\s*$")


def expand(lst):
    out = set()
    for part in lst.split(","):
        part = part.strip()
        m = re.match(r"^(\d+)-(\d+)$", part)
        if m:
            out.update(range(int(m.group(1)), int(m.group(2)) + 1))
        elif part.isdigit():
            out.add(int(part))
    return out


def seq_of(line):
    m = SEQ.search(line.rstrip("\n"))
    return int(m.group(1)) if m else None


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    keep_dr = "--keep-dr" in sys.argv
    keep_layout = "--strict" not in sys.argv
    kept_layout = []
    src, out = args[0], args[1]
    root30 = args[2] if len(args) > 2 else os.path.expanduser("~/workspace/PFS/OI301700")
    root34 = os.path.join(os.path.dirname(src.rstrip("/")))
    os.makedirs(out, exist_ok=True)

    def names(root):
        s = set()
        for d in ("APPLSRC", "SSSRC", "MLIB80"):
            p = os.path.join(root, d)
            if os.path.isdir(p):
                s |= {os.path.splitext(f)[0] for f in os.listdir(p) if not f.startswith(".")}
        return s

    only34 = names(root34) - names(root30)
    only34 = {n for n in only34 if n and n not in ("temp", "tempAsmLogs")}
    log = []

    def note(msg):
        log.append(msg)
        print(msg)

    note("OI-34.06 sources with no OI-30.17 file: %d" % len(only34))
    n_drop_rev = n_drop_ins = n_edit = 0
    for f in sorted(os.listdir(src)):
        lines = open(os.path.join(src, f), errors="replace").read().split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        # 1. A= lists of post-OI-30.17 change comments, by sequence number
        gone = set()
        deleted = []          # D= lists of post-OI-30.17 changes: cards we cannot restore
        i = 0
        while i < len(lines):
            if not lines[i].startswith("*@"):
                i += 1
                continue
            # a change is the run of comment cards carrying one revision code
            # (the last two characters of columns 73-80)
            def rev(l):
                mm = SEQ.search(l)
                return mm.group(2) if mm else None
            j = i + 1
            while j < len(lines) and lines[j].startswith("*@") and rev(lines[j]) == rev(lines[i]):
                j += 1
            # one change may span several comment cards: the A= list on the
            # first, the release tag on the last
            block = " ".join(l[:72] for l in lines[i:j])
            i = j
            m = TAG.search(block)
            if not m or (int(m.group(1)), int(m.group(2))) < CUT:
                continue
            if keep_dr and re.search(r"\bDR\s*=", block):
                continue
            if keep_layout and re.search(r"MFB|UPPER MEMORY|CSASAT REMOTED|SCALING COEFF|DECOUPLE BUILD", block):
                # a memory-layout change: the cards it deleted (D=) are not
                # recoverable, so undoing only its additions would leave a
                # layout that never existed.  Keep OI-34's, which holds the
                # same modules; its addresses are ours either way.
                kept_layout.append("%s: %s" % (f, block[:60].strip()))
                continue
            for a in re.finditer(r"\bA=\(([^)]*)\)|\bA=(\d+)", block):
                gone |= expand(a.group(1) or a.group(2))
            for d in re.finditer(r"\bD=\(([^)]*)\)|\bD=(\d+)", block):
                deleted.append("%s: %s (OI%s.%s) D=%s" % (f, block[:50].strip(), m.group(1), m.group(2),
                                                          d.group(1) or d.group(2)))
        for d in deleted:
            note("  UNRECOVERABLE (cards deleted after OI-30.17): " + d)
        keep = []
        for l in lines:
            s = seq_of(l)
            if s is not None and s in gone:
                n_drop_rev += 1
                note("  %-9s drop (added after OI-30.17): %s" % (f, l.rstrip()[:90]))
                continue
            keep.append(l)
        lines = keep
        # 2. cards naming a source OI-30.17 does not have
        keep = []
        for l in lines:
            if l.startswith("*"):
                keep.append(l)
                continue
            body = l[:72]
            hit = [n for n in only34
                   if re.search(r"(?<![A-Z0-9])#?[A-Z]?%s(?![A-Z0-9])" % re.escape(n), body)]
            if not hit:
                keep.append(l)
                continue
            if re.match(r"\s*INSERT\s", body):
                n_drop_ins += 1
                note("  %-9s drop (no OI-30.17 source %s): %s" % (f, hit[0], l.rstrip()[:90]))
                continue
            new = body
            for n in hit:
                new = re.sub(r",?#?[A-Z]?%s(?![A-Z0-9])" % re.escape(n), "", new)
            new = re.sub(r"\(,", "(", new)
            n_edit += 1
            note("  %-9s edit (no OI-30.17 source %s): %s" % (f, ",".join(hit), l.rstrip()[:70]))
            keep.append(new.rstrip().ljust(72) + l[72:])
        open(os.path.join(out, f), "w").write("\n".join(keep) + "\n")
    for k in kept_layout:
        note("  kept (memory-layout change, OI-34 arrangement): " + k)
    note("cards dropped as post-OI-30.17: %d; INSERTs dropped: %d; lists edited: %d"
         % (n_drop_rev, n_drop_ins, n_edit))
    open(os.path.join(out, "DERIVATION.txt"), "w").write("\n".join(log) + "\n")


if __name__ == "__main__":
    main()
