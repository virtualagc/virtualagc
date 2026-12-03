#!/usr/bin/env python3
"""Write down every fault message the displays show, with the whole frame it appeared in.

    python3 faultwatch.py <port-base> [--out FILE] [--words SAT,EDIT,FAULT]

Run the simulation with NSTS_ANNOUNCE_ROWS=all (pilot_sts081_ben.py --faultwatch does both) and MEDS2 announces every frame of every display.  This joins that
multicast (screenwatch.py's way) and, whenever a frame's text holds one of the words and the matching line is new, appends a time stamp, the display's name and the
WHOLE frame to FILE (default faults.txt): the fault line alone does not say what the display showed, or the GMT beside it, when it happened.
"""
import argparse, socket, struct, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("port_base", type=int)
ap.add_argument("--out", default="faults.txt")
ap.add_argument("--words", default="SAT,EDIT,FAULT,TAC,RESID")
a = ap.parse_args()
words = [w for w in a.words.split(",") if w]
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
if not sys.platform.startswith("linux") and hasattr(socket, "SO_REUSEPORT"):
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
s.bind(("", a.port_base + 91))
s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4s4s", socket.inet_aton("239.255.1.1"), socket.inet_aton("127.0.0.1")))
s.settimeout(1.0)
seen = set()
while True:
    try:
        data, _ = s.recvfrom(65535)
    except socket.timeout:
        continue
    name, _, body = data.decode("utf-8", "replace").partition("\n")
    new = [ln.strip() for ln in body.split("\n") if ln.strip() and any(w in ln for w in words) and ln.strip() not in seen]
    if not new:
        continue
    seen.update(new)
    with open(a.out, "a") as f:
        f.write("=== %s  wall %s  new: %s\n" % (name, time.strftime("%H:%M:%S"), " | ".join(new)))
        for ln in body.split("\n"):
            if ln.strip():
                f.write("   %s\n" % ln.rstrip())
