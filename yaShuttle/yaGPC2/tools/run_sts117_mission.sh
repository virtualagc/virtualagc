#!/bin/bash
# Provenance: the script that flew the final STS-117 mission on OI-30 b31 (2026-12-12).  Its fly_return step used port base 49000, which collided with a
# nominal regression then running; the return was re-launched by hand on 48600 (see CLAUDE_LOG).  Needs: Xvfb displays :80 and :82, the b31 tape in ~/work/oi30.
# FINAL STS-117 MISSION on OI-30 b31: (A) ascent+OMS-2; (B) rendezvous -> docking -> undock -> 3-day coast -> deorbit -> Edwards landing
O=$HOME/work/oi30; F=/mnt/STORAGE/home/rburkey/git/virtualagc/yaShuttle/discretePanel/examples/flights
T=$O/b31/w/OI340700-v44boot.mmv; R=$O/fin117; mkdir -p $R
export FLY_OI30_BUILD=$O/b31/w/c80 NSTS_NO_AUDIO=1
cd $F/../..
# A: ascent and OMS-2 (display :80)
( DISPLAY=:80 python3 -u examples/flights/fly_sts134.py --flight examples/flights/sts117-flight.json --logs $R/asc --tape $T --to OMS2 --port-base 48000 --rate 3 --input virtual --crts 1 --size 384 > $R/asc.out 2>&1; echo "ASCENT DONE" >> $R/asc.out ) &
# B: rendezvous, docking
export DISPLAY=:82
python3 -u examples/flights/fly_rndz134.py --mission examples/flights/sts117-rndz.json --logs $R/rz --tape $T --to HOLD --port-base 48200 --rate 3 --input virtual --crts 1 > $R/rz.out 2>&1 || { echo "RZ FAILED" >> $R/rz.out; exit 1; }
python3 -u examples/flights/dock_autopilot.py --mission examples/flights/sts117-rndz.json --logs $R/rz --tape $T --from DOCK30 --to DOCK --port-base 48200 --rate 3 --input virtual --crts 1 > $R/dk.out 2>&1 || { echo "DK FAILED" >> $R/dk.out; exit 1; }
# fresh PASS boot at the undock date
python3 -u examples/flights/fly_rndz134.py --mission examples/flights/sts117-undockday-rndz.json --logs $R/base --tape $T --to UPLINK --port-base 48400 --rate 3 --input virtual --crts 1 > $R/base.out 2>&1 || { echo "BASE FAILED" >> $R/base.out; exit 1; }
cd /mnt/STORAGE/home/rburkey/git/virtualagc/yaShuttle/yaGPC2/tools
export FLY_DURATION=60000 RETURN_LAND_TIME=7200 FLY_LANDING_SITE=edw
W=$R/tail; rm -rf $W; mkdir -p $W/un
python3 undock_start.py $R/rz/sts134r-dock $W/un/sts134r-start --base $R/base/sts134r-uplink --gmt 2007-06-19T14:05:00 --targets $F/sts117-targets-undock.txt --keep-props --dry-kg 88750 > $R/tail-1.out 2>&1 || { echo "STEP1 FAILED" >> $R/tail-1.out; exit 1; }
cd $F
python3 -u fly_undock.py --mission sts117-rndz.json --targets $F/sts117-targets-undock.txt --tape $T --logs $W/un --port-base 48600 --rate 3 --from SEPCFG --to SEPX > $R/tail-2.out 2>&1 || { echo "STEP2 FAILED" >> $R/tail-2.out; exit 1; }
MASS3=$(python3 -c "import json;v=json.load(open('$W/un/sts134r-sepx/vehdyn.json'))['vehdyn'];print(88750+sum(v[16:21])-450.4)")
python3 -u make_return_start.py --sep3 $W/un/sts134r-sepx --out $W/rt --tape $T --targets $F/sts117-targets-undock.txt --utc 2007-06-22T14:40:00 --year 2007 --norad 25544 --mission sts117-rndz.json --sim-props --mass-kg $MASS3 --port-base 48800 --rate 3 > $R/tail-3.out 2>&1 || { echo "STEP3 FAILED" >> $R/tail-3.out; exit 1; }
python3 -u fly_return.py --mission ./sts117-rndz.json --targets $F/sts117-targets-undock.txt --tape $T --logs $W/rt --port-base 48700 --rate 3 --crts 1 --from ORBIT --to LAND > $R/tail-4.out 2>&1
echo "MISSION FINISHED" >> $R/tail-4.out
wait
