"""M3 assembly tests: save backup, lock, launch command, full flow.

Run:  python3 -m unittest discover -s tests -v   (from the project root)

The emulator is never launched here: run_launch takes an injectable
runner, and these tests use a fake that records its arguments.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import launcher  # noqa: E402

GAME_DIR = Path(os.environ.get("MOO1_GAME_DIR", "/nonexistent/moo1-game"))
HAVE_REAL = all((GAME_DIR / f).exists()
                for f in ("ORION.EXE", "STARMAP.EXE", "CONFIG.MOO"))


def game_copy(base: Path) -> Path:
    d = base / "game"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(GAME_DIR / "ORION.EXE", d / "ORION.EXE")
    shutil.copyfile(GAME_DIR / "STARMAP.EXE", d / "STARMAP.EXE")
    shutil.copyfile(GAME_DIR / "CONFIG.MOO", d / "CONFIG.MOO")
    return d


def bare_folder(base: Path) -> Path:
    """An empty stand-in game folder. Backup logic only ever looks at
    SAVE*.GAM files, so these tests need no real game executables and
    run on any machine."""
    d = base / "game"
    d.mkdir(parents=True, exist_ok=True)
    return d


def put_save(folder: Path, name="SAVE1.GAM", size=50_000):
    p = folder / name
    p.write_bytes(b"S" * size)
    return p


class TmpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestBackup(TmpBase):
    def test_snapshot_contains_valid_saves_only(self):
        d = bare_folder(self.tmp)
        put_save(d, "SAVE1.GAM")
        put_save(d, "SAVE7.GAM")
        put_save(d, "SAVE2.GAM", size=0)          # crashed write
        put_save(d, "SAVE3.GAM", size=100)        # implausibly small
        (d / "NOTES.TXT").write_bytes(b"x" * 5000)
        out = launcher.snapshot_saves(d, backup_dir=self.tmp / "bk",
                                      now=datetime(2026, 12, 8, 3, 0, 0))
        self.assertIsNotNone(out)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(sorted(z.namelist()), ["SAVE1.GAM", "SAVE7.GAM"])

    def test_no_saves_no_zip(self):
        d = bare_folder(self.tmp)
        out = launcher.snapshot_saves(d, backup_dir=self.tmp / "bk")
        self.assertIsNone(out)
        self.assertFalse((self.tmp / "bk").exists())

    def test_rotation_keeps_newest_five(self):
        d = bare_folder(self.tmp)
        put_save(d)
        bk = self.tmp / "bk"
        made = []
        for i in range(7):
            made.append(launcher.snapshot_saves(
                d, backup_dir=bk, now=datetime(2026, 12, 8, 3, 0, i)))
        zips = sorted(bk.glob("saves-*.zip"))
        self.assertEqual(len(zips), 5)
        self.assertEqual(zips, made[-5:])

    def test_case_insensitive_save_names(self):
        d = bare_folder(self.tmp)
        put_save(d, "save4.gam")
        out = launcher.snapshot_saves(d, backup_dir=self.tmp / "bk")
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.namelist(), ["save4.gam"])


class TestLock(TmpBase):
    def test_acquire_release_reacquire(self):
        lock = self.tmp / "l.lock"
        self.assertTrue(launcher.acquire_lock(lock))
        self.assertFalse(launcher.acquire_lock(lock))  # held by live pid (us)
        launcher.release_lock(lock)
        self.assertTrue(launcher.acquire_lock(lock))
        launcher.release_lock(lock)

    def test_lock_contention_across_processes(self):
        # The property the whole guard rests on, tested across a
        # real process boundary: while a child process holds the
        # flock we are refused; when the child is killed - releasing
        # nothing, cleaning up nothing - the kernel frees the lock
        # and we succeed.
        lock = self.tmp / "l.lock"
        child = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time;"
             "sys.path.insert(0, sys.argv[1]);"
             "import launcher;"
             "ok = launcher.acquire_lock(sys.argv[2]);"
             "print('ACQUIRED' if ok else 'REFUSED', flush=True);"
             "time.sleep(30)",
             str(Path(launcher.__file__).resolve().parent), str(lock)],
            stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ACQUIRED")
            self.assertFalse(launcher.acquire_lock(lock))
        finally:
            child.kill()
            child.wait()
        self.assertTrue(launcher.acquire_lock(lock))
        launcher.release_lock(lock)

    def test_leftover_lock_file_does_not_block(self):
        # A lock file left behind by a dead holder carries no flock,
        # so its contents (even a dead pid) must not block us: the
        # kernel lock, not the file, is the guard.
        lock = self.tmp / "l.lock"
        lock.write_text("999999")
        self.assertTrue(launcher.acquire_lock(lock))
        launcher.release_lock(lock)
        self.assertTrue(lock.exists(), "lock file is persistent by design")


class TestLaunchCommand(TmpBase):
    def test_no_grant_inside_home(self):
        folder = Path.home() / "Games" / "MOO"
        cmd = launcher.build_launch_command(folder, Path("/tmp/c.conf"))
        self.assertEqual(cmd, ["flatpak", "run", launcher.FLATPAK_ID,
                               "-conf", "/tmp/c.conf"])
        self.assertFalse(launcher.needs_filesystem_grant(folder))

    def test_grant_outside_home(self):
        folder = Path("/mnt/games/MOO")
        self.assertTrue(launcher.needs_filesystem_grant(folder))
        cmd = launcher.build_launch_command(folder, Path("/tmp/c.conf"))
        self.assertIn("--filesystem=/mnt/games/MOO", cmd)
        self.assertLess(cmd.index("--filesystem=/mnt/games/MOO"),
                        cmd.index(launcher.FLATPAK_ID))


@unittest.skipUnless(HAVE_REAL, "real v1.3 executables not available")
class TestRunLaunchFlow(TmpBase):
    def _paths(self):
        return dict(cache_path=self.tmp / "cache.json",
                    backup_dir=self.tmp / "bk",
                    lock_path=self.tmp / "l.lock",
                    conf_path=self.tmp / "gen.conf",
                    settings_path=self.tmp / "settings.ini")

    def test_happy_path_pre_and_post_snapshots(self):
        d = game_copy(self.tmp)
        put_save(d, "SAVE1.GAM")
        calls = []

        def fake_runner(cmd):
            calls.append(cmd)
            put_save(d, "SAVE2.GAM")  # the "session" creates a new save
            return 0

        s = launcher.Settings(game_folder=str(d))
        code = launcher.run_launch(s, runner=fake_runner,
                                   process_check=lambda: False,
                                   **self._paths())
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ["flatpak", "run"])
        zips = sorted((self.tmp / "bk").glob("saves-*.zip"))
        self.assertEqual(len(zips), 2, "pre-launch and post-exit snapshots")
        with zipfile.ZipFile(zips[0]) as z:
            self.assertEqual(z.namelist(), ["SAVE1.GAM"])
        with zipfile.ZipFile(zips[1]) as z:
            self.assertEqual(sorted(z.namelist()), ["SAVE1.GAM", "SAVE2.GAM"])
        self.assertTrue((self.tmp / "gen.conf").exists())
        # The lock file persists by design (it is never unlinked);
        # what matters is that the flock is released, which a fresh
        # acquire proves.
        self.assertTrue(launcher.acquire_lock(self.tmp / "l.lock"),
                        "lock released after launch")
        launcher.release_lock(self.tmp / "l.lock")

    def test_refuses_second_launch_when_emulator_running(self):
        d = game_copy(self.tmp)
        s = launcher.Settings(game_folder=str(d))
        code = launcher.run_launch(s, runner=lambda c: 0,
                                   process_check=lambda: True,
                                   **self._paths())
        self.assertEqual(code, 3)

    def test_missing_never_launches(self):
        d = self.tmp / "empty"; d.mkdir()
        called = []
        s = launcher.Settings(game_folder=str(self.tmp))
        code = launcher.run_launch(
            s, runner=lambda c: called.append(c) or 0,
            folder_picker=lambda: str(d), process_check=lambda: False,
            **self._paths())
        self.assertEqual(code, 2)
        self.assertEqual(called, [])

    def test_mismatch_confirmer_declines(self):
        d = game_copy(self.tmp)
        p = d / "ORION.EXE"
        p.write_bytes(p.read_bytes()[:100])  # corrupt -> mismatch
        called = []
        s = launcher.Settings(game_folder=str(d))
        code = launcher.run_launch(
            s, runner=lambda c: called.append(c) or 0,
            confirmer=lambda v: False, process_check=lambda: False,
            **self._paths())
        self.assertEqual(code, 0)
        self.assertEqual(called, [])

    def test_mismatch_confirmer_accepts_launches(self):
        d = game_copy(self.tmp)
        p = d / "ORION.EXE"
        p.write_bytes(p.read_bytes()[:100])
        called = []
        s = launcher.Settings(game_folder=str(d))
        code = launcher.run_launch(
            s, runner=lambda c: called.append(c) or 0,
            confirmer=lambda v: True, process_check=lambda: False,
            **self._paths())
        self.assertEqual(code, 0)
        self.assertEqual(len(called), 1)

    def test_first_run_picker_saves_settings(self):
        d = game_copy(self.tmp)
        s = launcher.Settings(game_folder="")
        code = launcher.run_launch(
            s, runner=lambda c: 0, folder_picker=lambda: str(self.tmp),
            process_check=lambda: False, **self._paths())
        self.assertEqual(code, 0)
        s2 = launcher.load_settings(self.tmp / "settings.ini")
        self.assertEqual(s2.game_folder, str(d))

    def test_emulator_exit_code_passes_through(self):
        d = game_copy(self.tmp)
        s = launcher.Settings(game_folder=str(d))
        code = launcher.run_launch(s, runner=lambda c: 7,
                                   process_check=lambda: False,
                                   **self._paths())
        self.assertEqual(code, 7)


class TestDialogFallback(TmpBase):
    """GUI-dialog edge: kdialog preferred, zenity next, terminal last.

    Stub executables on a PATH containing nothing else decide which
    tools are 'installed', so these tests are deterministic on any
    machine (the real /usr/bin is never consulted).
    """

    def _stub(self, name, body):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        p = bin_dir / name
        p.write_text(body)
        p.chmod(0o755)
        return bin_dir

    def _path_env(self, *bin_dirs):
        empty = self.tmp / "empty"
        empty.mkdir(exist_ok=True)
        return {"PATH": ":".join(str(d) for d in (*bin_dirs, empty))}

    def test_kdialog_preferred_when_both_present(self):
        marker = self.tmp / "zenity-ran"
        kd = self._stub("kdialog", "#!/bin/sh\necho /kde/game\nexit 0\n")
        zn = self._stub("zenity",
                        f'#!/bin/sh\n: > "{marker}"\nexit 0\n')
        with unittest.mock.patch.dict(os.environ, self._path_env(kd, zn)):
            self.assertEqual(launcher.choose_game_folder(), "/kde/game")
        self.assertFalse(marker.exists(), "zenity must not run at all")

    def test_broken_kdialog_falls_through_to_zenity(self):
        # The stub's interpreter does not exist, so exec fails with
        # OSError before the tool can run: that is "tool unusable",
        # not "user cancelled", and must fall through to zenity.
        kd = self._stub("kdialog", "#!/nonexistent/moo-interp\nexit 0\n")
        zn = self._stub("zenity", "#!/bin/sh\necho /zen/game\nexit 0\n")
        with unittest.mock.patch.dict(os.environ, self._path_env(kd, zn)):
            self.assertEqual(launcher.choose_game_folder(), "/zen/game")

    def test_cancel_does_not_open_second_dialog(self):
        marker = self.tmp / "zenity-ran"
        kd = self._stub("kdialog", "#!/bin/sh\nexit 1\n")  # user cancelled
        zn = self._stub("zenity",
                        f'#!/bin/sh\n: > "{marker}"\nexit 0\n')
        with unittest.mock.patch.dict(os.environ, self._path_env(kd, zn)):
            self.assertIsNone(launcher.choose_game_folder())
        self.assertFalse(marker.exists(),
                         "a cancellation is a decision, not a failure")

    def test_zenity_accept_and_decline(self):
        verdict = launcher.Verdict(status=launcher.Status.MISMATCH,
                                   folder=Path("/x"))
        zn = self._stub("zenity", "#!/bin/sh\nexit 0\n")
        with unittest.mock.patch.dict(os.environ, self._path_env(zn)):
            self.assertTrue(launcher.confirm_launch_anyway(verdict))
        zn2 = self._stub("zenity", "#!/bin/sh\nexit 1\n")
        with unittest.mock.patch.dict(os.environ, self._path_env(zn2)):
            self.assertFalse(launcher.confirm_launch_anyway(verdict))

    def test_no_gui_tools_terminal_fallback(self):
        with unittest.mock.patch.dict(os.environ, self._path_env()):
            with unittest.mock.patch("builtins.input", return_value=""):
                self.assertIsNone(launcher.choose_game_folder())
            with unittest.mock.patch("builtins.input",
                                     return_value="/term/game"):
                self.assertEqual(launcher.choose_game_folder(),
                                 "/term/game")


if __name__ == "__main__":
    unittest.main()
