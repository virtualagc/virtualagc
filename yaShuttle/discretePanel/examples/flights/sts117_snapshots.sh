#!/bin/bash
# THE STS-117 (OI-30) SNAPSHOT SET: every capture the wizard starts from, flown on the tape tier that holds only the software it needs.
#
#   sts117_snapshots.sh TIERS WORK [STAGE ...]
#
#   TIERS  the directory package_mission.py's `tiers` wrote (S117-whole.mmv, S117-no136.mmv, OPS0.mmv) and oi30-addrmap.json
#          (oi30_addr.py --export BUILD/w/c80 TIERS/oi30-addrmap.json); the volumes are flight software: keep them out of the repository
#   WORK   where the runs go (one directory per stage; a stage whose DONE file exists is skipped, so a rerun resumes)
#   STAGE  ipl pre rz base un ret   (default: all, in that order)
#
#   ipl   IPL on the OPS 0 tier                         -> WORK/ipl      set IPL-eq-S117-ops09   (sts117-ipl)
#   pre   IPL, the uplinks and the IMU alignment, then the count, on the WHOLE tier
#                                                       -> WORK/pre      set ST6-prelaunch-S117  (sts117-imu, sts117-count; the abort scenarios start here)
#   rz    the ISS rendezvous and docking on the OPS 2 tier, from a fresh PASS boot at the rendezvous date
#                                                       -> WORK/rz       set ST4-rndz-dock-S117  (sts134r-uplink ... sts134r-dock30, sts134r-dock)
#   base  a fresh PASS boot at the undock date          -> WORK/base
#   un    undocking and the fly-around to the final separation
#                                                       -> WORK/un       set ST3-undock-S117     (sts134r-start ... sts134r-sep2x)
#   ret   the return state at the landing day, then the deorbit preparations, stopping at the OPS 301 request (RETURN_STOP_AT_OPS301)
#                                                       -> WORK/rt       set ST5-deorbit-prep-S117 (sts134r-orbit, sts134r-pre-ops301)
#
# Because every orbit stage starts from a fresh boot on the OPS 2 tier, no snapshot of it can hold OPS 1, 3 or 6 code: there is nothing to scrub (the
# STS-134 set scrubbed an ascent capture re-taped to the OPS 2 tier; this mission has none).  tools/package_mission.py's gate checks it all the same.
# Then: tools/package_mission.py ... snapshot-tiers; tools/snapshot_bundle.py release (it stamps each set with its tier and runs the same gate).
#
# Environment: DISPLAY (an Xvfb), each stage claims its own base from tools/portbase.py (a registry of eligible bases), NSTS_NO_AUDIO=1 is set here.
set -u
TIERS=${1:?tier directory}; WORK=${2:?work directory}; shift 2
STAGES=${*:-ipl pre rz base un ret}
F=$(cd "$(dirname "$0")" && pwd); P=$(cd "$F/../.." && pwd); T=$(cd "$P/../yaGPC2/tools" && pwd)
PB=${PORT_BASE:-41000}
export NSTS_NO_AUDIO=1 FLY_TACAN=1 YAGPC_ADTA_RELEASE=oi30 FLY_OI30_ADDRMAP=$(cd "$TIERS" && pwd)/oi30-addrmap.json
TIERS=$(cd "$TIERS" && pwd); mkdir -p "$WORK"; WORK=$(cd "$WORK" && pwd)
[ -s "$FLY_OI30_ADDRMAP" ] || { echo "no $FLY_OI30_ADDRMAP: oi30_addr.py --export BUILD/w/c80 $FLY_OI30_ADDRMAP" >&2; exit 2; }
cd "$P"

stage() {  # stage NAME COMMAND...   (skips a finished stage; the log is WORK/NAME.out)
  local n=$1; shift
  [ -e "$WORK/$n.DONE" ] && { echo "== $n: done already"; return 0; }
  local PBASE; PBASE=$(python3 "$T/portbase.py" claim "sts117-$n") || exit 1
  local args=(); local a; for a in "$@"; do args+=("${a//\{PB\}/$PBASE}"); done
  echo "== $n (port base $PBASE): ${args[*]}"; rm -rf "$WORK/$n"; mkdir -p "$WORK/$n"
  "${args[@]}" > "$WORK/$n.out" 2>&1 & local pid=$!; python3 "$T/portbase.py" attach "$PBASE" "$pid"
  if wait "$pid"; then python3 "$T/portbase.py" release "$PBASE"; touch "$WORK/$n.DONE"; echo "== $n: ok"
  else python3 "$T/portbase.py" release "$PBASE"; echo "== $n: FAILED (see $WORK/$n.out)"; exit 1; fi
}
want() { case " $STAGES " in *" $1 "*) return 0;; esac; return 1; }
FLY="python3 -u examples/flights"

want ipl && stage ipl $FLY/fly_sts134.py --flight examples/flights/sts117-flight.json --logs "$WORK/ipl" --tape "$TIERS/OPS0.mmv" \
    --to IPL --port-base {PB} --rate 3 --input virtual --crts 1 --size 384
want pre && stage pre $FLY/fly_sts134.py --flight examples/flights/sts117-flight.json --logs "$WORK/pre" --tape "$TIERS/S117-whole.mmv" \
    --to COUNT --port-base {PB} --rate 3 --input virtual --crts 1 --size 384
if want rz; then
  # ONE dock_autopilot run, as the wizard flies it (it adds --through-100: the card has no stop at 100 ft, ledger #414).  The old two-run form (fly_rndz134
  # --to HOLD, then dock_autopilot --from DOCK30) stopped at 100 ft and added ~12 min.
  stage rz $FLY/dock_autopilot.py --mission examples/flights/sts117-rndz.json --logs "$WORK/rz" --tape "$TIERS/S117-no136.mmv" --to DOCK \
      --port-base {PB} --rate 3 --input virtual --crts 1
fi
want base && stage base $FLY/fly_rndz134.py --mission examples/flights/sts117-undockday-rndz.json --logs "$WORK/base" --tape "$TIERS/S117-no136.mmv" \
    --to UPLINK --port-base {PB} --rate 3 --input virtual --crts 1
if want un; then
  stage un bash -c "mkdir -p '$WORK/un' && python3 '$T/undock_start.py' '$WORK/rz/sts134r-dock' '$WORK/un/sts134r-start' --base '$WORK/base/sts134r-uplink' \
      --gmt 2007-06-19T14:05:00 --targets '$F/sts117-targets-undock.txt' --keep-props --dry-kg 88750 && cd '$F' && python3 -u fly_undock.py \
      --mission sts117-rndz.json --targets '$F/sts117-targets-undock.txt' --tape '$TIERS/S117-no136.mmv' --logs '$WORK/un' --port-base {PB} \
      --rate 3 --from SEPCFG --to SEP2X"
fi
if want ret; then
  MASS3=88750
  # THE ORBIT ADJUST (Mission Report JSC-63978: 172/20:46:05, 54.3 s +X RCS, 14.8 ft/s, to 178.8 x 192.7 nmi "to enable an earlier Edwards landing"):
  # without it the deorbit burn leaves a circular 183 nmi orbit, needs 361 ft/s and 193 s (flown 295.6 ft/s, 153.6 s) -- 760 lb of OMS propellant
  # per engine too much at entry (ledger #401).  Impulsive at mid-burn (20:46:32 = 14935592 s of the year); RCS propellant m*(1-exp(-dv/Ve)),
  # 90 t, Isp 280 s: 326 lb from the aft tanks.
  OA_BURN=14935592,14.8,0,326
  [ -e "$WORK/un/sts134r-sep2x/vehdyn.json" ] && MASS3=$(python3 -c "import json;v=json.load(open('$WORK/un/sts134r-sep2x/vehdyn.json'))['vehdyn'];print(88750+sum(v[16:21])-450.4-147.9)")
  stage ret bash -c "cd '$F' && python3 -u make_return_start.py --sep3 '$WORK/un/sts134r-sep2x' --out '$WORK/rt' --tape '$TIERS/S117-no136.mmv' \
      --targets '$F/sts117-targets-undock.txt' --utc 2007-06-22T14:40:00 --year 2007 --norad 25544 --mission sts117-rndz.json --sim-props --mass-kg $MASS3 --burn $OA_BURN --oms-lb $(python3 -c "import json;print(json.load(open('$F/sts117-rndz.json'))['return_oms_lb'])") \
      --port-base {PB} --rate 3 && FLY_DURATION=60000 RETURN_LAND_TIME=7200 FLY_LANDING_SITE=edw RETURN_STOP_AT_OPS301=1 python3 -u fly_return.py --mission ./sts117-rndz.json \
      --targets '$F/sts117-targets-undock.txt' --tape '$TIERS/S117-no136.mmv' --logs '$WORK/rt' --port-base {PB} --rate 3 --crts 1 \
      --from ORBIT --to LAND"
fi
echo "stages finished: $STAGES"
