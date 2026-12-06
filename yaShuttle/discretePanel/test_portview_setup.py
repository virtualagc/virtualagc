#!/usr/bin/env python3
"""Tests of portview.py --setup (portview/setup_assets.py): a folder source, a web source (a local server), the checks and the skips."""
import hashlib
import http.server
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import unittest

import py7zr

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("setup_assets", os.path.join(HERE, "portview", "setup_assets.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

ESSENTIAL = ("hipparcos.npy", "de440s.bsp", "watermask.png")


def optional_missing(here):
    return [] if os.path.exists(os.path.join(here, "portview", "cache", "milkyway_8k.npy")) else ["the Milky Way"]


HOOKS = {"essential": ESSENTIAL, "optional_missing": optional_missing}


def make_archive(path, files):
    stage = tempfile.mkdtemp()
    try:
        for rel, data in files.items():
            p = os.path.join(stage, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(data)
        with py7zr.SevenZipFile(path, "w") as z:
            for rel in files:
                z.write(os.path.join(stage, rel), rel)
    finally:
        shutil.rmtree(stage)


def make_set(folder, with_manifest=True, bad_sha=False):
    os.makedirs(folder, exist_ok=True)
    arch = {
        "portview-essential.7z": {"portview/cache/hipparcos.npy": b"h", "portview/cache/de440s.bsp": b"d", "textures/watermask.png": b"w"},
        "portview-optional.7z": {"portview/cache/milkyway_8k.npy": b"m"},
        "portview-bm500-05.7z": {"portview/cache/bm500/raw/world.200405.3x21600x21600.A1.jpg": b"j" * 100},
        "portview-bm500-01.7z": {"portview/cache/bm500/raw/world.200401.3x21600x21600.A1.jpg": b"k" * 100},
    }
    man = {}
    for name, files in arch.items():
        make_archive(os.path.join(folder, name), files)
        path = os.path.join(folder, name)
        man[name] = {"bytes": sum(len(v) for v in files.values()), "archiveBytes": os.path.getsize(path),
                     "sha256": "0" * 64 if (bad_sha and name.endswith("05.7z")) else hashlib.sha256(open(path, "rb").read()).hexdigest()}
    if with_manifest:
        json.dump(man, open(os.path.join(folder, S.MANIFEST), "w"))


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.here = os.path.join(self.tmp, "here")
        os.makedirs(self.here)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_setup(self, *args):
        return S.main(list(args) + ["--no-convert", "--yes"], self.here, HOOKS)

    def test_months(self):
        self.assertEqual(S.parse_months("1, 5"), [1, 5])
        self.assertEqual(S.parse_months("all"), list(range(1, 13)))
        self.assertEqual(S.parse_months("none"), [])
        with self.assertRaises(SystemExit):
            S.parse_months("13")
        with self.assertRaises(SystemExit):
            S.parse_months("x")

    def test_folder_source_installs_what_is_missing_and_keeps_the_archives(self):
        src = os.path.join(self.tmp, "dl")
        make_set(src)
        self.assertEqual(self.run_setup(src), 0)
        cache = os.path.join(self.here, "portview", "cache")
        for f in ("hipparcos.npy", "de440s.bsp", "milkyway_8k.npy"):
            self.assertTrue(os.path.exists(os.path.join(cache, f)), f)
        self.assertTrue(os.path.exists(os.path.join(self.here, "textures", "watermask.png")))
        self.assertTrue(S.month_installed(self.here, 5) and S.month_installed(self.here, 1))
        self.assertTrue(os.path.exists(os.path.join(src, "portview-essential.7z")), "a user's own archive is never deleted")

    def test_months_option_limits_the_500m_months(self):
        src = os.path.join(self.tmp, "dl")
        make_set(src)
        self.assertEqual(self.run_setup(src, "--months", "5"), 0)
        self.assertTrue(S.month_installed(self.here, 5))
        self.assertFalse(S.month_installed(self.here, 1))

    def test_second_run_has_nothing_to_do(self):
        src = os.path.join(self.tmp, "dl")
        make_set(src)
        self.run_setup(src)
        os.unlink(os.path.join(self.here, "portview", "cache", "hipparcos.npy"))
        self.assertEqual(self.run_setup(src), 0)
        self.assertTrue(os.path.exists(os.path.join(self.here, "portview", "cache", "hipparcos.npy")), "only the missing archive is unpacked again")

    def test_web_source_fetches_checks_and_deletes(self):
        src = os.path.join(self.tmp, "www")
        make_set(src)
        handler = lambda *a, **k: Quiet(*a, directory=src, **k)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = "127.0.0.1:%d/" % srv.server_address[1]
            base = "http://" + url
            self.assertEqual(S.main([base, "--months", "5", "--no-convert", "--yes"], self.here, HOOKS), 0)
        finally:
            srv.shutdown()
        self.assertTrue(S.month_installed(self.here, 5))
        self.assertFalse(S.month_installed(self.here, 1), "months are fetched only when named")
        self.assertFalse(os.path.exists(os.path.join(self.here, "portview-downloads")), "fetched archives are deleted after unpacking")

    def test_wrong_checksum_is_refused(self):
        src = os.path.join(self.tmp, "www")
        make_set(src, bad_sha=True)
        handler = lambda *a, **k: Quiet(*a, directory=src, **k)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            rc = S.main(["http://127.0.0.1:%d/" % srv.server_address[1], "--months", "5", "--no-convert", "--yes"], self.here, HOOKS)
        finally:
            srv.shutdown()
        self.assertEqual(rc, 1)
        self.assertFalse(S.month_installed(self.here, 5))

    def test_a_name_outside_portview_and_textures_is_refused(self):
        src = os.path.join(self.tmp, "dl")
        os.makedirs(src)
        make_archive(os.path.join(src, "portview-essential.7z"), {"evil/x.txt": b"x"})
        with self.assertRaises(SystemExit):
            self.run_setup(src)
        self.assertFalse(os.path.exists(os.path.join(self.here, "evil")))

    def test_addresses_get_a_scheme_and_folders_stay(self):
        self.assertEqual(S.normalise_source("ibiblio.org/apollo/Downloads"), ("url", "https://ibiblio.org/apollo/Downloads/"))
        self.assertEqual(S.normalise_source("http://x.org/a/"), ("url", "http://x.org/a/"))
        self.assertEqual(S.normalise_source(self.tmp), ("dir", self.tmp))

    def test_no_archives_anywhere_says_so(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        self.assertEqual(self.run_setup(empty), 1)


if __name__ == "__main__":
    unittest.main()
