#!/usr/bin/env python3
"""fetch_naip_ee.py against a fake M2M server: login, dataset search, scene search (paged), the choice of the newest year that covers the box,
download-options / request / the file itself.  No network, no credentials."""
import http.server, json, os, subprocess, sys, tempfile, threading, zipfile, io

HERE = os.path.dirname(os.path.abspath(__file__))
BOX = None


def scene(name, date, w, s, e, n):
    return {"entityId": "E_" + name, "displayId": name, "temporalCoverage": {"startDate": date + " 00:00:00"},
            "spatialBounds": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}}


SCENES = [scene("n_1_nw_18_1_20060918", "2006-09-18", -76.95, 34.80, -76.85, 34.95),      # 2006 covers the cached box with its east neighbour:
          scene("n_2_ne_18_1_20061014", "2006-10-14", -76.86, 34.80, -76.75, 34.95),      # together west to east
          scene("n_3_sw_18_1_20040601", "2004-06-01", -76.95, 34.80, -76.75, 34.95)]      # a single 2004 tile also covers it, but it is older


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, data):
        b = json.dumps({"errorCode": None, "errorMessage": None, "data": data}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("x.tif", b"tiff")
        self.send_response(200); self.end_headers(); self.wfile.write(buf.getvalue())

    def do_POST(self):
        n = self.path.rsplit("/", 1)[-1]
        p = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
        if n == "login-token":
            return self.reply("KEY" if p == {"username": "u", "token": "t"} else None)
        assert self.headers.get("X-Auth-Token") == "KEY"
        if n == "dataset-search":
            return self.reply([{"datasetAlias": "naip", "collectionName": "NAIP"}])
        if n == "scene-search":
            assert p["sceneFilter"]["acquisitionFilter"] == {"start": "1990-01-01", "end": "2007-06-01"}
            st = p["startingNumber"] - 1
            return self.reply({"totalHits": len(SCENES), "results": SCENES[st:st + 2]})            # two per page: exercises the paging
        if n == "download-options":
            return self.reply([{"id": "P_" + e, "entityId": e, "productName": "Full Resolution GeoTIFF zip", "available": True} for e in p["entityIds"]]
                              + [{"id": "Q_" + e, "entityId": e, "productName": "Thumbnail", "available": True} for e in p["entityIds"]])
        if n == "download-request":
            assert all(d["productId"].startswith("P_") for d in p["downloads"])
            return self.reply({"availableDownloads": [{"entityId": d["entityId"], "url": "http://127.0.0.1:%d/f" % self.server.server_port} for d in p["downloads"]],
                               "preparingDownloads": []})
        if n == "logout":
            return self.reply(True)
        self.send_response(404); self.end_headers()


def check(ok, what):
    print(("ok    " if ok else "FAIL  ") + what)
    if not ok:
        global bad
        bad = True


bad = False
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, USGS_USERNAME="u", USGS_TOKEN="t", USGS_M2M_URL="http://127.0.0.1:%d/" % srv.server_port)
with tempfile.TemporaryDirectory() as d:
    r = subprocess.run([sys.executable, os.path.join(HERE, "fetch_naip_ee.py"), "nkt", "--dry-run", "--dest", d], env=env, capture_output=True, text=True)
    check(r.returncode == 0, "dry run exits 0: " + r.stderr[-200:])
    check("2006:  2 scene(s) <-- chosen" in r.stdout, "the newest covering year (2006, two tiles) is chosen, not the older single tile")
    check("t" not in [l for l in r.stdout.split() if l == "t"] and "KEY" not in r.stdout, "no secrets in the output")
    check([f for f in os.listdir(d) if f.endswith(".ZIP")] == [] and os.path.exists(os.path.join(d, "naip-nkt-chosen.txt")), "a dry run downloads nothing, but writes the chosen names")
    r = subprocess.run([sys.executable, os.path.join(HERE, "fetch_naip_ee.py"), "nkt", "--dest", d], env=env, capture_output=True, text=True)
    got = sorted(f for f in os.listdir(d) if f.endswith(".ZIP"))
    check(got == ["n_1_nw_18_1_20060918.ZIP", "n_2_ne_18_1_20061014.ZIP"], "downloads the two chosen scenes as <displayId>.ZIP: %s %s" % (got, r.stderr[-200:]))
    r = subprocess.run([sys.executable, os.path.join(HERE, "fetch_naip_ee.py"), "nkt", "--dest", d], env=env, capture_output=True, text=True)
    check(r.stdout.count("have ") == 2, "a second run skips files already there")
    r = subprocess.run([sys.executable, os.path.join(HERE, "fetch_naip_ee.py"), "nkt", "--dry-run"], env=dict(env, USGS_TOKEN="wrong"), capture_output=True, text=True)
    check(r.returncode != 0 and "wrong" not in r.stdout + r.stderr, "a failed login stops, without echoing the token")
print("ALL PASSED" if not bad else "FAILED")
sys.exit(1 if bad else 0)
