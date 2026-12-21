#!/usr/bin/env python3
"""Write down every fault message the displays show, with the whole frame it appeared in.

    python3 faultwatch.py <port-base> [--out FILE] [--words SAT,EDIT,FAULT] [--lastline] [--page "FAULT SUMM"]

--lastline logs every distinct fault line whatever it says; --page logs every distinct frame holding a string.  Every run now also writes each new
fault line to the displays' own logs (meds*.log, 'FAULT LINE'), so this tool is for the WHOLE frame around a fault.

Run the simulation with NSTS_ANNOUNCE_ROWS=all (pilot_sts081_ben.py --faultwatch does both) and MEDS2 announces every frame of every display.  This joins that
multicast (screenwatch.py's way) and, whenever a frame's text holds one of the words and the matching line is new, appends a time stamp, the display's name and the
WHOLE frame to FILE (default faults.txt): the fault line alone does not say what the display showed, or the GMT beside it, when it happened.
"""
import argparse, re, socket, struct, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("port_base", type=int)
ap.add_argument("--out", default="faults.txt")
ap.add_argument("--lastline", action="store_true", help="watch only the display's last text line (the fault line): every distinct fault message, whatever it says")
ap.add_argument("--page", help="log every distinct frame whose text holds this string (e.g. \"FAULT SUMM\")")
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
    if a.page:
        if a.page not in body or body in seen:
            continue
        new = ["page " + a.page]
        seen.add(body)
        seen.discard(None)
    elif a.lastline:
        # any line shaped like a fault line: NAME ... hh:mm:ss, with the queue count ( n) after it when more are waiting behind it
        rows = [ln.strip() for ln in body.split("\n") if re.search(r"\d\d:\d\d:\d\d(\(\s*\d+\))?$", ln.strip())]
        new = [r for r in rows if r not in seen]
    else:
        new = [ln.strip() for ln in body.split("\n") if ln.strip() and any(w in ln for w in words) and ln.strip() not in seen]
    if not new:
        continue
    seen.update(new)
    with open(a.out, "a") as f:
        f.write("=== %s  wall %s  new: %s\n" % (name, time.strftime("%H:%M:%S"), " | ".join(new)))
        for ln in body.split("\n"):
            if ln.strip():
                f.write("   %s\n" % ln.rstrip())
