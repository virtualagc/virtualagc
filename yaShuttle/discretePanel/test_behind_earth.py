#!/usr/bin/env python3
"""behind_earth() must use the Earth's ellipsoid, not a sphere of its polar radius: from 16 km over Edwards a far object 1 degree below the
true horizon is behind the Earth (it showed through the ground before), and one 1 degree above it is not."""
import math
import numpy as np
import portview as P


def check():
    lat, lon, h = math.radians(34.9), math.radians(-117.9), 16000.0
    eye = P.geodetic_ef(lat, lon, h)
    up = np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)])
    north = np.array([-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)])
    # the horizon's dip from the ellipsoid's radius under the eye (the local one is about 6371 km)
    Rl = float(np.linalg.norm(P.geodetic_ef(lat, lon, 0.0)))
    dip = math.acos(Rl / (Rl + h))
    for off, want in ((-1.0, True), (1.0, False)):
        el = -dip + math.radians(off)
        u = north * math.cos(el) + up * math.sin(el)
        far = eye + u * 2.0e6
        got = P.behind_earth(eye, far)
        assert got == want, (off, got, want)
    print("behind_earth ok")


if __name__ == "__main__":
    check()
