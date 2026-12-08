"""M3 install dry-run tests: install.sh under a fake $HOME.

Run:  python3 -m unittest discover -s tests -v   (from the project root)

A stub `flatpak` on PATH simulates the emulator being present or not;
install.sh must place files identically in both cases and only change
what it reports about the emulator.
"""
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestInstall(unittest.TestCase):
    def _run_install(self, fake_home: Path, with_emulator: bool):
        bin_dir = fake_home / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        # Always stub flatpak: relying on the machine's real flatpak
        # would make the "without emulator" case fail on any machine
        # where the emulator app happens to be installed.
        stub = bin_dir / "flatpak"
        info_exit = 0 if with_emulator else 1
        stub.write_text("#!/bin/sh\n"
                        f"if [ \"$1\" = \"info\" ]; then exit {info_exit}; fi\n"
                        "exit 0\n")
        stub.chmod(0o755)
        pybin = Path(sys.executable).parent
        env = {"HOME": str(fake_home),
               "PATH": f"{bin_dir}:{pybin}:/usr/bin:/bin"}
        return subprocess.run(["sh", str(ROOT / "install.sh")],
                              capture_output=True, text=True, env=env)

    def test_install_with_emulator(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            r = self._run_install(home, with_emulator=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Emulator found", r.stdout)
            self._check_layout(home)

    def test_install_without_emulator_still_installs(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            r = self._run_install(home, with_emulator=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("not installed yet", r.stdout)
            self.assertIn("flatpak install flathub io.github.dosbox-staging",
                          r.stdout)
            self._check_layout(home)

    def _check_layout(self, home: Path):
        script = home / ".local" / "opt" / "moo-launcher" / "launcher.py"
        self.assertTrue(script.exists())
        self.assertTrue(script.stat().st_mode & stat.S_IXUSR,
                        "installed launcher.py must be executable")
        self.assertEqual(script.read_bytes(),
                         (ROOT / "src" / "launcher.py").read_bytes())
        desk = home / ".local" / "share" / "applications" / "moo-launcher.desktop"
        self.assertTrue(desk.exists())
        text = desk.read_text()
        self.assertIn(f"Exec={script}", text)
        self.assertNotIn("@OPTDIR@", text)


class TestUninstall(unittest.TestCase):
    def _setup_installed_home(self, home: Path) -> Path:
        t = TestInstall()
        r = t._run_install(home, with_emulator=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        config = home / ".config" / "moo-launcher"
        config.mkdir(parents=True, exist_ok=True)
        (config / "settings.ini").write_text("[moo]\n")
        backups = home / ".local" / "share" / "moo-launcher" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "saves-20260101-000000.zip").write_bytes(b"PK\x03\x04")
        return backups

    def _run_uninstall(self, home: Path, *args):
        pybin = Path(sys.executable).parent
        env = {"HOME": str(home), "PATH": f"{pybin}:/usr/bin:/bin"}
        return subprocess.run(["sh", str(ROOT / "uninstall.sh"), *args],
                              capture_output=True, text=True, env=env)

    def test_uninstall_keeps_backups_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            backups = self._setup_installed_home(home)
            r = self._run_uninstall(home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((home / ".local" / "opt" / "moo-launcher").exists())
            self.assertFalse((home / ".local" / "share" / "applications"
                              / "moo-launcher.desktop").exists())
            self.assertFalse((home / ".config" / "moo-launcher").exists())
            self.assertTrue((backups / "saves-20260101-000000.zip").exists(),
                            "backups are the user's games; kept unless --purge")
            self.assertIn("Kept:", r.stdout)

    def test_uninstall_purge_removes_backups(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            self._setup_installed_home(home)
            r = self._run_uninstall(home, "--purge")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((home / ".local" / "share"
                              / "moo-launcher").exists())


if __name__ == "__main__":
    unittest.main()
