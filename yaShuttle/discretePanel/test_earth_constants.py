#!/usr/bin/env python3
"""The Earth portview draws must be the Earth vehdyn flies over.  vehdyn.c (the truth: positions, heights, ground contact) and
PASS (CGNCOM.hal:109) use one equatorial radius, 20,925,741.4698 ft; portview's EARTH_A drew WGS-84's 95 ft smaller from
2026-12-12 to 2026-12-15, which put every ground 95 ft off the truth and the Orbiter 95 ft in the air or underground."""
import os, re, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
src = open(os.path.join(here, "..", "yaGPC2", "src", "vehdyn.c")).read()
feet = {m for m in re.findall(r"(\d{8}\.\d+)\s*\*\s*0\.3048", src)}
assert feet == {"20925741.4698"}, "vehdyn.c uses these equatorial radii (ft): %s" % sorted(feet)
land = open(os.path.join(here, "..", "yaGPC2", "src", "landaids.c")).read()
lf = {m for m in re.findall(r"(2092\d{4}\.\d+)", land)}
assert not (lf - {"20925741.4698"}), "landaids.c uses %s" % sorted(lf)
pv = open(os.path.join(here, "portview.py")).read()
m = re.search(r"^EARTH_A = ([\d.]+) \* 0\.3048", pv, re.M)
assert m and m.group(1) == "20925741.4698", "portview.py EARTH_A is not vehdyn's"
print("PASS: portview, vehdyn and landaids share one Earth (a = 20925741.4698 ft)")
