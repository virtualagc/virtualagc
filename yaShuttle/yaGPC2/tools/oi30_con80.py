#!/usr/bin/env python3
"""Derive a CON80 (link-control deck set) for OI-30.17 from OI-34.06's.

    oi30_con80.py OI340600/CON80 OUT_DIR [OI301700-source-root] [--keep-dr] [--keep-mfb]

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
* The GNC code moved to GPC UPPER memory (OI33.01, OI34.01) is NOT kept.
  OI-34's FCMMGBOV ignores overlay load blocks in upper memory ("LOAD BLOCKS
  WITH ADDRESSES IN UPPER MEMORY ARE IGNORED", OI33.01); OI-30's does not, so
  a load block there makes its MM/GTG BCE program carry a 19-bit #LBR address
  that no BCE can execute.  The cards OI33.01 deleted (MFB3 4200-4600,
  4850-6000) are not recoverable; MFB3's code and library INSERTs are put back
  in bank 4, below the displays, from the cards OI33.01 added (revision BO).
  --keep-mfb keeps OI-34's arrangement instead.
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

# (file, card): GNC3 #DGP8HYD, #DGKMRMS, #DGYEADT; GNC2 #DGKORMO (its change comment is tagged "OI3306", no dot, which TAG misses)
PLAIN_D_REMOTE = {("GNC3", 3098), ("GNC3", 3099), ("GNC3", 3100), ("GNC2", 3683)}
# Process descriptors (#E<NAME>) are named by a 16-bit field in the program's #D that SCHEDULE reads with the DSR in effect, so they
# must lie in sector 0 or 1.  OI-34's deck never names them (the DASS-pinned layout puts them there); with no pins the autocall
# waves left #EGEHRTL (PHASE04) and #EGEJORB (PHASE07) in sector 2, so GEH_RTLS_LFE never ran in OPS 6.  (file, anchor card, new card)
EVENT_INSERTS = (("GNC1", "INSERT  #PCDAP04", "         INSERT  #EGEHRTL"),
                 ("GNC8", "INSERT  #PCDAP07", "         INSERT  #EGEJORB"))
RE_HEADER = [
    "*" * 71,
    "* REVERSE-ENGINEERED CARD DECK -- NOT AN ORIGINAL OI-30.17 MEMBER.",
    "* The OI-30.17 CON80 library is not in the archive.  This member was",
    "* derived by tools/oi30_con80.py (yaGPC2) from the OI-34.06 deck:",
    "* cards whose change comments (OI32.xx and later) or whose sources",
    "* post-date OI-30.17 are dropped, and a few cards were added or",
    "* removed to meet link-time constraints the software relies on.",
    "* Each such deviation carries its own comment below.  The complete",
    "* list is DERIVATION.txt in this directory.",
    "*" * 71,
]
RE_COMMENT_EVENT = [
    "*" + "-" * 70,
    "* REVERSE-ENGINEERED CARD (not in any original OI-30.17 deck).",
    "* A process descriptor #E<NAME> is named by a 16-bit field in the",
    "* program's #D csect and read by SCHEDULE with the DSR in effect, so",
    "* it must lie in sector 0 or 1.  OI-34's deck never names it: its",
    "* DASS-pinned layout put it there.  With no pins OI-30.17's autocall",
    "* left it in sector 2, the field resolved to the wrong word and the",
    "* program was never dispatched (GEH_RTLS_LFE: RTLS navigation never",
    "* ran).  Placed in the OPS-dependent data overlay (bank 0), where the",
    "* program's @0 stack already sits.  Checked by oi30_dsr_audit.py.",
    "*" + "-" * 70,
]
RE_COMMENT_PLAIN_D = [
    "*" + "-" * 70,
    "* REVERSE-ENGINEERED CHANGE (not in any original OI-30.17 deck).",
    "* OI-34.06 places this #D in the REMOTE chain (sector 7) with a later",
    "* revision's card.  OI-30.17's compiler did not treat the program as",
    "* remote-#D: its code addresses the #D DSR-relative with no mask and",
    "* loads no DSR, so the #D must sit in the DSR sector (1) or sector 0.",
    "* Placed remote it read sector 1's low words (store-protect crash in",
    "* OPS 3).  The card is removed so the linker places it by first fit.",
    "*" + "-" * 70,
]
# Column 72 of a CON80 card is the continuation column: ANY comment line wider than 71 columns would swallow the card after it.
for _l in (RE_HEADER, RE_COMMENT_EVENT, RE_COMMENT_PLAIN_D):
    assert all(len(x) <= 71 for x in _l), _l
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


LIB_LITERALS = {3780, 3790, 3791, 3792, 3793}


def seq_of(line):
    m = SEQ.search(line.rstrip("\n"))
    return int(m.group(1)) if m else None


def reseat_mfb3(cards, srcfile, note):
    """Put the GNC MFB code and library INSERTs back in bank 4, before the
    displays (the cards OI33.01 deleted from 4850-6000 are gone, but the
    ones it added, revision BO, name the same modules)."""
    orig = open(srcfile, errors="replace").read().split("\n")
    block = []
    for l in orig:
        m = SEQ.search(l)
        if l.startswith("*") or not m:
            continue
        seq, rev = int(m.group(1)), m.group(2)
        if 6602 <= seq <= 8600 and (rev == "BO" or seq == 7089 or 8152 <= seq <= 8157):
            # BP's library INSERTs (SNCS, DATAN2...) are kept: left out, the
            # linker autocalls them and puts them after the last csect, in
            # upper memory, where OI-30 cannot load them
            block.append(l)
    block = [l.replace("BANK  9", "BANK  4").replace("$Y039001", "$Y034001") for l in block]
    # PCH03SRC defines the phase-3 patch spaces $Y030001 (bank 0), $Y032001,
    # $Y033001, $Y034001 and $Y037001; OI-34's deck inserts them for banks 0, 3,
    # 7 and 9 only.  Bank 4's closes the re-seated block (OI33.01 renamed it
    # $Y039001 when the block moved to bank 9); bank 2's goes beside bank 3's (a bank-2 card was not honoured: the
    # patch object PCH03TXT is linked whole, and what it defines that no card
    # places goes after the last csect).
    bank2 = ["         INSERT  $Y032001                                          MFB3 004841BD"]
    # the library INSERTs (SNCS...) and OVERLAY names stay as they were
    out = []
    done = False
    for l in cards:
        if not done and "MFB3DFB2" in l and l.lstrip().startswith("INCLUDE"):
            out.extend(block)
            done = True
            note("  MFB3: %d cards re-seated in bank 4 before the displays (OI33.01's, revision BO)" % len(block))
        out.append(l)
        if "$Y033001" in l and l.lstrip().startswith("INSERT"):
            out.extend(bank2)
    if not done:
        note("  MFB3: WARNING no MFB3DFB2 card, the code block was not re-seated")
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    keep_dr = "--keep-dr" in sys.argv
    keep_layout = "--keep-mfb" in sys.argv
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
            # the literal pools of the library routines whose code INSERTs are kept
            # (#LSNCS, #LDSNCS, #LEATAN2, #LVV5D3, #LDATAN2): without them the
            # routine's constant references point at nothing (SNCS then raised
            # a HAL/S error SVC in GMH_ACP's COS and the gyrocompass died)
            if f == "MFB3" and s in LIB_LITERALS:
                keep.append(l)
                continue
            # #D csects the OI-34 deck puts in the REMOTE chain (sector 7) with a later revision's cards (3098-3100, rev CU) that
            # OI-30.17's compiler did not treat as remote: its GP8HYD / GKMRMS / GYEADT address #D DSR-relative (LHI R1,#D with bit
            # 15 set, no `NHI R1,X'7FFF'`) and never load a DSR, so the #D has to sit in the DSR sector (1) or in sector 0.
            # Placed remote they read sector 1's low words instead (R2 = 1 for a table pointer, a store to 0x1B4, store protect).
            # tools/oi30_dsr_audit.py is the check that no other one is hiding.
            if (f, s) in PLAIN_D_REMOTE:
                n_drop_rev += 1
                note("  %-9s drop (OI-30.17's code is not remote-#D; placed by first fit in sector 0/1): %s" % (f, l.rstrip()[:90]))
                keep.extend(RE_COMMENT_PLAIN_D + ["*   REMOVED CARD: " + l[:50].strip()[:50]])
                continue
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
                if "CRTFMTCU" in body:
                    # A critical-format slot's POSITION is its identity
                    # (the CFIT index the displays are compiled against):
                    # keep the slot, as SPARE, so the formats after it do
                    # not move up one (ledger #374).
                    new = re.sub(r"#?[A-Z]?%s(?![A-Z0-9])" % re.escape(n), "SPARE", new)
                    continue
                new = re.sub(r",?#?[A-Z]?%s(?![A-Z0-9])" % re.escape(n), "", new)
            new = re.sub(r"\(,", "(", new)
            n_edit += 1
            note("  %-9s edit (no OI-30.17 source %s): %s" % (f, ",".join(hit), l.rstrip()[:70]))
            keep.append(new.rstrip().ljust(72) + l[72:])
        if f == "MFB3" and not keep_layout:
            keep = reseat_mfb3(keep, os.path.join(src, f), note)
        for ef, anchor, card in EVENT_INSERTS:
            if f == ef:
                at = [i for i, l in enumerate(keep) if anchor in l]
                assert len(at) == 1, (f, anchor)
                keep[at[0] + 1:at[0] + 1] = RE_COMMENT_EVENT + [card.ljust(len(keep[at[0]]) - 13) + f.ljust(4) + " 000000XE"]
                note("  %-9s add (process descriptor in bank 1, sector 1): %s" % (f, card.strip()))
        keep = RE_HEADER + keep
        open(os.path.join(out, f), "w").write("\n".join(keep) + "\n")
    for k in kept_layout:
        note("  kept (memory-layout change, OI-34 arrangement): " + k)
    note("cards dropped as post-OI-30.17: %d; INSERTs dropped: %d; lists edited: %d"
         % (n_drop_rev, n_drop_ins, n_edit))
    open(os.path.join(out, "DERIVATION.txt"), "w").write("\n".join(log) + "\n")


if __name__ == "__main__":
    main()
