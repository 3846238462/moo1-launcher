"""M2 config-generator tests.

Run:  python3 -m unittest discover -s tests -v   (from the project root)

Golden files in tests/golden/ pin the generated dosbox-staging config
byte-for-byte. The staging-parse test is opt-in: set DOSBOX_STAGING_BIN
to a dosbox-staging binary to run it (it validates every non-autoexec
key against the real emulator; the autoexec body is replaced with a
bare `exit` so the game itself never boots).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import launcher  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden"
GAME_DIR = Path(os.environ.get("MOO1_GAME_DIR", "/nonexistent/moo1-game"))
HAVE_REAL = (GAME_DIR / "ORION.EXE").exists() and (GAME_DIR / "STARMAP.EXE").exists()
STAGING_BIN = os.environ.get("DOSBOX_STAGING_BIN", "")

FOLDER = Path("/games/Master of Orion")
CAPS = Path("/home/tester/Pictures/MasterOfOrion")


class TestGolden(unittest.TestCase):
    def test_golden_max_fullscreen(self):
        got = launcher.generate_config(
            launcher.Settings(cycles="max", fullscreen=True), FOLDER, CAPS)
        want = (GOLDEN / "dosbox-max-fullscreen.conf").read_text()
        self.assertEqual(got, want)

    def test_golden_fixed_windowed(self):
        got = launcher.generate_config(
            launcher.Settings(cycles="fixed 60000", fullscreen=False), FOLDER, CAPS)
        want = (GOLDEN / "dosbox-fixed60000-windowed.conf").read_text()
        self.assertEqual(got, want)

    def test_deterministic(self):
        s = launcher.Settings(cycles="max", fullscreen=True)
        self.assertEqual(launcher.generate_config(s, FOLDER, CAPS),
                         launcher.generate_config(s, FOLDER, CAPS))

    def test_write_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "dosbox-moo1.conf"
            out = launcher.write_config(
                launcher.Settings(cycles="max", fullscreen=True), FOLDER, p, CAPS)
            self.assertEqual(out, p)
            self.assertEqual(p.read_text(),
                             (GOLDEN / "dosbox-max-fullscreen.conf").read_text())


class TestCyclesTranslation(unittest.TestCase):
    def test_max(self):
        self.assertEqual(launcher.staging_cycles("max"), "max")

    def test_fixed_prefix_stripped(self):
        self.assertEqual(launcher.staging_cycles("fixed 60000"), "60000")

    def test_bare_number_passthrough(self):
        self.assertEqual(launcher.staging_cycles("45000"), "45000")

    def test_auto_and_empty(self):
        self.assertEqual(launcher.staging_cycles("auto"), "auto")
        self.assertEqual(launcher.staging_cycles(""), "max")
        self.assertEqual(launcher.staging_cycles("fixed"), "60000")


class TestConfigNameResolution(unittest.TestCase):
    """M1 flagged ORION.CFG vs CONFIG.MOO. Evidence (binaries + GOG
    payload) says the game reads CONFIG.MOO; these tests pin that."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _folder(self, *names):
        d = self.tmp / "game"; d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / n).write_bytes(b"x")
        return d

    @unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
    def test_real_decomp_folder_is_match_with_config_moo(self):
        # The real game folder has CONFIG.MOO and no ORION.CFG; after the
        # M2 resolution it must verify as a full MATCH.
        v = launcher.verify_folder(GAME_DIR)
        self.assertEqual(v.status, launcher.Status.MATCH, v.summary)

    def test_supporting_file_constant(self):
        self.assertEqual(launcher.SUPPORTING_FILES, ("CONFIG.MOO",))

    @unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
    def test_orion_cfg_alone_does_not_satisfy_completeness(self):
        import shutil as sh
        d = self.tmp / "game"; d.mkdir()
        sh.copyfile(GAME_DIR / "ORION.EXE", d / "ORION.EXE")
        sh.copyfile(GAME_DIR / "STARMAP.EXE", d / "STARMAP.EXE")
        (d / "ORION.CFG").write_bytes(b"phantom\n")
        v = launcher.verify_folder(d)
        self.assertEqual(v.status, launcher.Status.INCOMPLETE)
        self.assertEqual(v.incomplete, ["CONFIG.MOO"])


@unittest.skipUnless(STAGING_BIN and Path(STAGING_BIN).exists(),
                     "DOSBOX_STAGING_BIN not set to a staging binary")
class TestStagingParsesConfig(unittest.TestCase):
    def test_generated_config_has_no_config_warnings(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            conf = launcher.generate_config(
                launcher.Settings(cycles="max", fullscreen=True),
                GAME_DIR, td / "caps")
            # Replace only the autoexec body: key parsing is what is
            # under test; actually booting the game is out of scope here.
            head = conf.split("[autoexec]")[0]
            conf_path = td / "test.conf"
            conf_path.write_text(head + "[autoexec]\nexit\n")
            env = dict(os.environ, SDL_VIDEODRIVER="dummy",
                       SDL_AUDIODRIVER="dummy", HOME=str(td))
            r = subprocess.run([STAGING_BIN, "-conf", str(conf_path)],
                               capture_output=True, text=True, env=env, timeout=60)
            out = r.stdout + r.stderr
            self.assertEqual(r.returncode, 0,
                             f"staging exited nonzero:\n{out}")
            # Specific complaint phrases only: staging's log also has
            # benign "CONFIG: Loaded ..." lines on a clean run.
            for bad in ("Deprecated setting", "Unknown setting",
                        "deprecated but still accepted", "Invalid value",
                        "unknown property", "Unknown property"):
                self.assertNotIn(bad, out,
                                 f"staging complained ({bad}):\n{out}")


if __name__ == "__main__":
    unittest.main()
