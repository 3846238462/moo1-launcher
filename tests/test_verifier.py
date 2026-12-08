"""M1 verifier-core tests.

Run:  python3 -m unittest discover -s tests -v   (from the project root)

Uses the real v1.3 executables when MOO1_GAME_DIR points at a folder
containing them. Tests needing the real files skip cleanly otherwise.
"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import launcher  # noqa: E402

GAME_DIR = Path(os.environ.get("MOO1_GAME_DIR", "/nonexistent/moo1-game"))
REAL = GAME_DIR / "ORION.EXE"
HAVE_REAL = REAL.exists() and (GAME_DIR / "STARMAP.EXE").exists()


def make_folder(base: Path, *, orion=True, starmap=True, cfg=True) -> Path:
    d = base / "game"
    d.mkdir(parents=True, exist_ok=True)
    if orion:
        shutil.copyfile(GAME_DIR / "ORION.EXE", d / "ORION.EXE")
    if starmap:
        shutil.copyfile(GAME_DIR / "STARMAP.EXE", d / "STARMAP.EXE")
    if cfg:
        (d / "CONFIG.MOO").write_bytes(b"synthetic test config\n")
    return d


@unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
class TestVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fingerprints_match_scope(self):
        for name, want in launcher.FINGERPRINTS.items():
            got = hashlib.md5((GAME_DIR / name).read_bytes()).hexdigest()
            self.assertEqual(got, want, name)

    def test_exact_match(self):
        v = launcher.verify_folder(make_folder(self.tmp))
        self.assertEqual(v.status, launcher.Status.MATCH)
        self.assertIn("match the v1.3 fingerprints", v.summary)

    def test_truncated_orion_is_mismatch_naming_file(self):
        d = make_folder(self.tmp)
        p = d / "ORION.EXE"
        p.write_bytes(p.read_bytes()[:1000])
        v = launcher.verify_folder(d)
        self.assertEqual(v.status, launcher.Status.MISMATCH)
        self.assertEqual(v.mismatched, ["ORION.EXE"])
        self.assertIn("ORION.EXE", v.summary)

    def test_corrupted_starmap_is_mismatch(self):
        d = make_folder(self.tmp)
        p = d / "STARMAP.EXE"
        data = bytearray(p.read_bytes()); data[500] ^= 0xFF
        p.write_bytes(bytes(data))
        v = launcher.verify_folder(d)
        self.assertEqual(v.status, launcher.Status.MISMATCH)
        self.assertEqual(v.mismatched, ["STARMAP.EXE"])

    def test_missing_executable_is_missing_not_mismatch(self):
        v = launcher.verify_folder(make_folder(self.tmp, starmap=False))
        self.assertEqual(v.status, launcher.Status.MISSING)
        self.assertEqual(v.missing, ["STARMAP.EXE"])

    def test_missing_supporting_file_is_incomplete(self):
        v = launcher.verify_folder(make_folder(self.tmp, cfg=False))
        self.assertEqual(v.status, launcher.Status.INCOMPLETE)
        self.assertEqual(v.incomplete, ["CONFIG.MOO"])

    def test_mismatch_outranks_incomplete_but_details_keep_both(self):
        d = make_folder(self.tmp, cfg=False)
        p = d / "ORION.EXE"
        p.write_bytes(p.read_bytes()[:10])
        v = launcher.verify_folder(d)
        self.assertEqual(v.status, launcher.Status.MISMATCH)
        self.assertEqual(v.incomplete, ["CONFIG.MOO"])

    def test_empty_folder_reports_missing(self):
        d = self.tmp / "empty"; d.mkdir()
        v = launcher.verify_folder(d)
        self.assertEqual(v.status, launcher.Status.MISSING)
        self.assertEqual(sorted(v.missing), ["ORION.EXE", "STARMAP.EXE"])


@unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
class TestLocate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_find_at_root(self):
        d = make_folder(self.tmp)
        self.assertEqual(launcher.find_game_folder(self.tmp), d)

    def test_find_depth2(self):
        # make_folder appends "game": folder lands at tmp/a/game = depth 2
        d = make_folder(self.tmp / "a")
        self.assertEqual(launcher.find_game_folder(self.tmp), d)

    def test_depth3_not_found(self):
        # folder lands at tmp/a/b/game = depth 3, beyond the search bound
        make_folder(self.tmp / "a" / "b")
        self.assertIsNone(launcher.find_game_folder(self.tmp))

    def test_case_insensitive_names(self):
        d = self.tmp / "g"; d.mkdir()
        shutil.copyfile(GAME_DIR / "ORION.EXE", d / "orion.exe")
        self.assertEqual(launcher.find_game_folder(self.tmp), d)

    def test_no_exe_returns_none(self):
        self.assertIsNone(launcher.find_game_folder(self.tmp))


class TestSettingsAndCache(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_settings_roundtrip_and_defaults(self):
        p = self.tmp / "settings.ini"
        s = launcher.load_settings(p)
        self.assertEqual(s.cycles, "max")
        self.assertTrue(s.fullscreen)
        self.assertEqual(s.game_folder, "")
        s.game_folder = "/somewhere/MOO"
        launcher.save_settings(s, p)
        s2 = launcher.load_settings(p)
        self.assertEqual(s2.game_folder, "/somewhere/MOO")

    def test_settings_only_three_keys(self):
        p = self.tmp / "settings.ini"
        launcher.save_settings(launcher.Settings(game_folder="/x"), p)
        text = p.read_text()
        keys = [ln.split("=")[0].strip() for ln in text.splitlines()
                if "=" in ln and not ln.startswith("[")]
        self.assertEqual(sorted(keys), ["cycles", "fullscreen", "game_folder"])

    @unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
    def test_tripwire_cache_skips_rehash_and_detects_change(self):
        d = make_folder(self.tmp)
        cache_path = self.tmp / "verify-cache.json"
        calls = []
        orig = launcher.md5_file
        launcher.md5_file = lambda p: (calls.append(str(p)), orig(p))[1]
        try:
            v1 = launcher.verify_folder(d, cache_path=cache_path)
            n1 = len(calls)
            v2 = launcher.verify_folder(d, cache_path=cache_path)
            self.assertEqual(len(calls), n1, "unchanged size+mtime must not re-hash")
            self.assertEqual(v2.status, v1.status)
            # touch: change mtime -> must re-hash
            p = d / "ORION.EXE"
            st = p.stat(); os.utime(p, (st.st_atime, st.st_mtime + 5))
            launcher.verify_folder(d, cache_path=cache_path)
            self.assertGreater(len(calls), n1)
        finally:
            launcher.md5_file = orig


class TestReportCLI(unittest.TestCase):
    @unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
    def test_report_exit_codes(self):
        import subprocess
        script = Path(__file__).resolve().parent.parent / "src" / "launcher.py"
        with tempfile.TemporaryDirectory() as td:
            d = make_folder(Path(td))
            # HOME is redirected to the temp dir: --report reads
            # settings and writes a verification cache, and must
            # never touch the real user profile.
            env = dict(os.environ, HOME=td)
            r = subprocess.run([sys.executable, str(script), "--report",
                                "--game-folder", str(d)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("match the v1.3 fingerprints", r.stdout)
            (d / "STARMAP.EXE").unlink()
            r = subprocess.run([sys.executable, str(script), "--report",
                                "--game-folder", str(d)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("STARMAP.EXE", r.stdout)


if __name__ == "__main__":
    unittest.main()
