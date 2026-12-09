#!/bin/bash
# Build an OI-30.17 mass-memory volume from SOURCE.  WORK IN PROGRESS: the volume
# IPLs and its OPS 9 transition loads, but OPS 9 does not yet run (see
# HANDOFF-MIR-STS81.md, "Phase 2", and CLAUDE_LOG.md).
#
#     tapebuild/build-oi30.sh [WORK]        default WORK=/tmp/claude-1000/tapebuild-oi30
#
# Produces $WORK/w/OI340700-v44boot.mmv (the name is link-and-cut.sh's; it is OI-30.17).
#
# What differs from build.sh, and why (every item is a stated rule, none a hand edit):
#   * ~/workspace/PFS/OI301700/CON80 is EMPTY, so tools/oi30_con80.py derives a CON80
#     from OI340600's (a reconstruction: there is no OI-30 image to check it against).
#   * no DASS csect tables for OI-30: NO_EXTSYMS=1 (derive.py, link-and-cut.sh).
#   * OI-30's #PFCMGPT is the FCMGPT csect: its source declares 1000 load-block words
#     and the unpinned link needs more, so the scratch source gets OI-34's 1029 and
#     MMB_GPT_SIZE=1093 tells the stamper (toolchain-patches/mmbstamp-gpt-size-env.patch).
#   * OI-30's FCMMGBOV cannot load an overlay load block in upper memory (hw >= 0x40000),
#     so LNK101_FIRSTFIT_LIMIT_HW=0x40000 places what no CON80 card places (the autocalled
#     csects) in the first hole below it (toolchain-patches/lnk101-oi30-placement.patch).
#   * stacks: with no csect table lnk101 sizes each stack from a call-chain estimate that
#     came out far too small (@0VG9OPS 108 hw against OI-34's 246; the OPS 9 process
#     overran it).  LNK101_STACK_FLOOR_JSON gives each stack at least the size OI-34's
#     flight image allocated (stack sizes only, taken from $PFS/mafgen at build time).
#   * objects: compilePASS --no-csects --sdl --release=OI301700 (no dfg decks in OI-30:
#     the display formats are already HAL/S).
# OBJ_REUSE=<tree> reuses that tree's objects/ and SDFLIB/ (skips the 40-minute compile).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
VA="$(cd "$HERE/../../.." && pwd)"
WORK=${1:-/tmp/claude-1000/tapebuild-oi30}
PFS=${PFS:-$HOME/workspace/PFS}
PASSREL=${PASSREL:-$VA/yaShuttle/Source Code/PASS.REL32V0}
ASM=${ASM:-$VA/ASM101S}
DPS=${DPS:-$HOME/donschmidt/nsts-sdl-dps}
TOOLS="$HERE/../tools"
die() { echo "FAILED: $*" >&2; exit 1; }
mkdir -p "$WORK" || die "cannot create $WORK"

echo "### 0. toolchain and dfg: build.sh's stages 0 and 0b, then the two OI-30 patches"
# build.sh's own stages 0/0b (clone, merge, tree check, pinned dfg): extracted, not copied
sed -n '/^FORK=/p;/^UPSTREAM=/p' "$HERE/build.sh" > "$WORK/.stage0.env"
{ sed -n '/^set -u/,/^mkdir -p "\$WORK"/p' "$HERE/build.sh" \
    | sed "s#^HERE=.*#HERE=$HERE#;s#^WORK=.*#WORK=$WORK#"
  sed -n '/^echo "### 0\. toolchain/,/^# -----.*$/p' "$HERE/build.sh" | sed '$d'
} > "$WORK/.stage0.sh"
bash "$WORK/.stage0.sh" "$WORK" || die "stage 0/0b"
SDL="$WORK/nsts-sdl-dps"
for p in mmbstamp-gpt-size-env lnk101-oi30-placement; do
  git -C "$SDL" apply --check "$HERE/toolchain-patches/$p.patch" 2>/dev/null \
    && git -C "$SDL" apply "$HERE/toolchain-patches/$p.patch" \
    || git -C "$SDL" apply --check -R "$HERE/toolchain-patches/$p.patch" 2>/dev/null \
    || die "toolchain patch $p neither applies nor is applied"
done
mkdir -p "$SDL/build/lib/runtime"

echo "### 1. source tree: PFS OI301700 + RUNASM/RUNMAC/ZCONASM, derived CON80"
T="$WORK/OI301700"
rm -rf "$T"; mkdir -p "$T"
for d in APPLSRC SSSRC MLIB80 INCL80; do cp -a "$PFS/OI301700/$d" "$T/$d" || die "copy $d"; done
for d in RUNASM RUNMAC ZCONASM; do cp -a "$PASSREL/$d" "$T/" || die "copy $d"; done
sed -i 's/ARRAY(1000) INTEGER INITIAL(1000#0)/ARRAY(1029) INTEGER INITIAL(1029#0)/' "$T/SSSRC/FCMGPT.hal"
grep -q "ARRAY(1029)" "$T/SSSRC/FCMGPT.hal" || die "FCMGPT patch"
python3 "$TOOLS/oi30_con80.py" "$PFS/OI340600/CON80" "$T/CON80" "$PFS/OI301700" > "$WORK/con80-derivation.log" 2>&1 \
  || die "oi30_con80.py"
tail -n 1 "$WORK/con80-derivation.log"

echo "### 2. objects: compilePASS --no-csects --sdl --release=OI301700"
export PATH="$WORK/bin:$PASSREL:$ASM:$PATH"
if [ -n "${OBJ_REUSE:-}" ]; then
  cp -a "$OBJ_REUSE/objects" "$T/objects"; cp -a "$OBJ_REUSE/SDFLIB" "$T/SDFLIB"
  echo "  reused $(ls "$T/objects" | wc -l) objects from $OBJ_REUSE (FCMGPT must match: 1029)"
else
  ( cd "$T" && prepareTEMPLIB --clear && prepareINCLIB --clear --include=INCL80 \
    && mkdir -p objects SDFLIB \
    && unbuffer compilePASS --no-csects --sdl --release=OI301700 ) > "$WORK/compile.log" 2>&1 \
    || die "compilePASS (see $WORK/compile.log)"
  echo "  $(ls "$T/objects" | wc -l) objects"
fi

echo "### 3. derived layers (no csect tables)"
W="$WORK/w"; mkdir -p "$W/bin"; cp "$WORK/bin/dfg" "$W/bin/dfg"
NO_EXTSYMS=1 PFS="$PFS" python3 "$HERE/derive.py" "$T" "$W" "$ASM/ASM101Sa" || die "derive.py"

echo "### 4-7. link, resolve, stamp, cut, splice"
ln -sfn "$T/lib/runtime/RUN"  "$SDL/build/lib/runtime/RUN"
ln -sfn "$T/lib/runtime/ZCON" "$SDL/build/lib/runtime/ZCON"
python3 - "$PFS" "$W/stack-floor.json" <<'PYEOF' || die "stack floor"
import json, glob, os, sys
fl = {}
for f in glob.glob(os.path.join(sys.argv[1], "mafgen", "csects-*.json")):
    for k, v in json.load(open(f)).items():
        if k.startswith("@") and "start" in v and "end" in v:
            fl[k] = max(fl.get(k, 0), v["end"] - v["start"] + 1)
json.dump(fl, open(sys.argv[2], "w"))
PYEOF
OI30_ILOADS=1 OI30_SDFLIB="$T/SDFLIB" NO_EXTSYMS=1 MMB_GPT_SIZE=1093 LNK101_FIRSTFIT_LIMIT_HW=0x40000 LNK101_STACK_FLOOR_JSON="$W/stack-floor.json" DPS="$DPS" \
  T="$T" S="$SDL/src" WORK="$W" IN="$HERE/inputs" TOOLS="$TOOLS" DFG="$WORK/dfg" \
  bash "$HERE/link-and-cut.sh" || die "link-and-cut.sh"
echo "### done -> $W/OI340700-v44boot.mmv"
