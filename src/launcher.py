#!/usr/bin/env python3
"""MOO1 modern launcher — single-file, stdlib only.

Locate and verify a GOG copy of the game, snapshot its saves,
generate a dosbox-staging config, and launch — one click.
Ships no game code or assets; verifies your own GOG copy.
"""
import argparse
import configparser
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

FINGERPRINTS = {
    "ORION.EXE": "b3d04fca9a7714bd92178b98c0119bc0",
    "STARMAP.EXE": "fb27ca6143eb9eee185b6a89b24b3b7a",
}
# Supporting files required alongside the executables to launch.
# CONFIG.MOO is the game's own hardware-configuration file, written by
# INSTALL.EXE and read by both executables (both binaries reference
# CONFIG.MOO by name; no binary references ORION.CFG, and GOG's install
# payload ships CONFIG.MOO).
SUPPORTING_FILES = ("CONFIG.MOO",)
MAX_SEARCH_DEPTH = 2

CONFIG_DIR = Path.home() / ".config" / "moo-launcher"
DEFAULT_SETTINGS_PATH = CONFIG_DIR / "settings.ini"
DEFAULT_CACHE_PATH = CONFIG_DIR / "verify-cache.json"
GENERATED_CONFIG_PATH = CONFIG_DIR / "dosbox-moo1.conf"
DEFAULT_CAPTURES_DIR = Path.home() / "Pictures" / "MasterOfOrion"


class Status(Enum):
    MATCH = "match"
    MISMATCH = "mismatch"
    MISSING = "missing"
    INCOMPLETE = "incomplete"


@dataclass
class Verdict:
    status: Status
    folder: Path
    missing: list = field(default_factory=list)      # executables absent
    mismatched: list = field(default_factory=list)   # executables present, wrong MD5
    incomplete: list = field(default_factory=list)   # supporting files absent
    hashes: dict = field(default_factory=dict)       # name -> md5 (present files)

    @property
    def summary(self) -> str:
        if self.status is Status.MATCH:
            return "Both executables match the v1.3 fingerprints."
        if self.status is Status.MISSING:
            return ("Files missing: " + ", ".join(self.missing) +
                    ". This folder does not hold a complete copy of the game.")
        if self.status is Status.MISMATCH:
            s = ("Different version or changed files: " +
                 ", ".join(self.mismatched) +
                 " do not match the v1.3 fingerprints.")
            if self.incomplete:
                s += " Also missing supporting files: " + ", ".join(self.incomplete) + "."
            return s
        return ("Incomplete install: missing supporting files: " +
                ", ".join(self.incomplete) + ".")


def md5_file(path: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_named(folder: Path, name: str):
    """Case-insensitive direct-child lookup."""
    if not folder.is_dir():
        return None
    try:
        children = list(folder.iterdir())
    except OSError:
        return None
    for child in children:
        if child.is_file() and child.name.upper() == name:
            return child
    return None


def find_game_folder(root: Path, max_depth: int = MAX_SEARCH_DEPTH):
    """Return the folder holding ORION.EXE, searching root at depth 0..max_depth."""
    root = Path(root)
    if not root.is_dir():
        return None
    frontier = [root]
    for _depth in range(max_depth + 1):
        nxt = []
        for d in frontier:
            if _find_named(d, "ORION.EXE") is not None:
                return d
            try:
                nxt.extend(sorted(p for p in d.iterdir() if p.is_dir()))
            except OSError:
                pass
        frontier = nxt
    return None


# --- verification with size+mtime+ctime+inode tripwire cache ---

def _load_cache(cache_path: Path) -> dict:
    try:
        data = json.loads(Path(cache_path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_cache(cache_path: Path, cache: dict) -> None:
    try:
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        Path(cache_path).write_text(json.dumps(cache, indent=1, sort_keys=True))
    except OSError:
        pass  # cache is an optimisation; never fail a verification over it


def verify_folder(folder: Path, cache_path=None) -> Verdict:
    folder = Path(folder)
    cache = _load_cache(cache_path) if cache_path else {}
    key = str(folder.resolve()) if folder.exists() else str(folder)
    entry = cache.get(key, {})
    if not isinstance(entry, dict):
        entry = {}
    missing, mismatched, hashes = [], [], {}
    dirty = False
    for name, want in FINGERPRINTS.items():
        p = _find_named(folder, name)
        if p is None:
            missing.append(name)
            continue
        st = p.stat()
        # ctime and inode join size+mtime in the tripwire: unlike
        # mtime, ctime cannot be reset by a userland tool, so a
        # same-size replacement with a forged mtime still re-hashes.
        sig = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
               "ctime_ns": st.st_ctime_ns, "ino": st.st_ino}
        cached = entry.get(name)
        if not isinstance(cached, dict):
            cached = None
        if cached and cached.get("sig") == sig and "md5" in cached:
            digest = cached["md5"]
        else:
            digest = md5_file(p)
            entry[name] = {"sig": sig, "md5": digest}
            dirty = True
        hashes[name] = digest
        if digest != want:
            mismatched.append(name)
    incomplete = [n for n in SUPPORTING_FILES if _find_named(folder, n) is None]
    if cache_path and dirty:
        cache[key] = entry
        _save_cache(cache_path, cache)
    if missing:
        status = Status.MISSING
    elif mismatched:
        status = Status.MISMATCH
    elif incomplete:
        status = Status.INCOMPLETE
    else:
        status = Status.MATCH
    return Verdict(status, folder, missing, mismatched, incomplete, hashes)


# --- settings: exactly three keys (scope ceiling) ---

@dataclass
class Settings:
    game_folder: str = ""
    cycles: str = "max"
    fullscreen: bool = True


def load_settings(path=DEFAULT_SETTINGS_PATH) -> Settings:
    s = Settings()
    cp = configparser.ConfigParser(interpolation=None)
    try:
        if Path(path).exists():
            cp.read(path)
            if cp.has_section("launcher"):
                sec = cp["launcher"]
                s.game_folder = sec.get("game_folder", s.game_folder)
                s.cycles = sec.get("cycles", s.cycles)
                s.fullscreen = sec.getboolean("fullscreen", s.fullscreen)
    except (configparser.Error, ValueError):
        return Settings()  # a hand-edited typo falls back to defaults, never a crash
    return s


def save_settings(s: Settings, path=DEFAULT_SETTINGS_PATH) -> None:
    cp = configparser.ConfigParser(interpolation=None)
    cp["launcher"] = {
        "game_folder": s.game_folder,
        "cycles": s.cycles,
        "fullscreen": "true" if s.fullscreen else "false",
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        cp.write(f)


# --- M2: dosbox-staging config generator ---
# Template pinned to dosbox-staging 0.83.x. Every key name was verified
# against the 0.83.1 binary's own generated default config and by a live
# parse run (the pre-0.82 spellings viewport_resolution / glshader /
# cycles are logged as deprecated by 0.83.1). Output is deterministic:
# fixed section and key order, no timestamps.

def staging_cycles(raw: str) -> str:
    """Translate the settings cycles value to staging's cpu_cycles value.

    Settings spellings: "max", "auto", a bare number ("60000"), or the
    classic-DOSBox form "fixed 60000" — staging wants the bare number.
    """
    v = (raw or "max").strip().lower()
    if v.startswith("fixed"):
        v = v[len("fixed"):].strip() or "60000"
    # Whitelist: the value lands on a config line of its own, so
    # anything that is not a known spelling becomes the default.
    if v in ("max", "auto") or v.isdigit():
        return v
    return "max"


def _config_safe(path) -> bool:
    """True if a path can be embedded in the generated config: paths
    are written inside double quotes, so a quote or a line break in
    the path itself cannot be represented safely."""
    s = str(path)
    return '"' not in s and "\n" not in s and "\r" not in s


def generate_config(settings: Settings, game_folder, captures_dir=None) -> str:
    """Return the dosbox-staging config text for one launch."""
    folder = Path(game_folder)
    caps = Path(captures_dir) if captures_dir else DEFAULT_CAPTURES_DIR
    lines = [
        "# moo-launcher generated config (dosbox-staging 0.83.x).",
        "# Regenerated on every launch - do not edit.",
        "# Key spellings verified against dosbox-staging 0.83.1.",
        "",
        "[sdl]",
        f"fullscreen = {'true' if settings.fullscreen else 'false'}",
        "",
        "[render]",
        "viewport = fit",
        "aspect = on",
        "shader = sharp",
        "integer_scaling = vertical",
        "",
        "[cpu]",
        "core = dynamic",
        f"cpu_cycles = {staging_cycles(settings.cycles)}",
        "cpu_cycles_protected = auto",
        "",
        "[sblaster]",
        "sbtype = sb16",
        "sbbase = 220",
        "irq = 7",
        "dma = 1",
        "hdma = 5",
        "",
        "[capture]",
        f"capture_dir = {caps}",
        "",
        "[autoexec]",
        f'mount c "{folder}"',
        "c:",
        "ORION",
        "exit",
        "",
    ]
    return "\n".join(lines)


def write_config(settings: Settings, game_folder, path=GENERATED_CONFIG_PATH,
                 captures_dir=None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(generate_config(settings, game_folder, captures_dir))
    return path


# --- M3: save backup, single-instance guard, launch assembly ---

DATA_DIR = Path.home() / ".local" / "share" / "moo-launcher"
DEFAULT_BACKUP_DIR = DATA_DIR / "backups"
DEFAULT_LOCK_PATH = CONFIG_DIR / "launcher.lock"
SAVE_KEEP = 5
# A real SAVE*.GAM is a full game-state dump (tens of KB). A crashed
# session leaves a zero-byte or truncated stub; anything under 1 KB is
# implausibly small and must never enter the rotation.
MIN_SAVE_BYTES = 1024
SNAPSHOT_PATTERN = re.compile(r"saves-\d{8}-\d{6}\.zip")
FLATPAK_ID = "io.github.dosbox-staging"


def collect_saves(game_folder) -> list:
    """Valid save files in the game folder (slots 1-7, SAVE*.GAM)."""
    folder = Path(game_folder)
    if not folder.is_dir():
        return []
    out = []
    for child in sorted(folder.iterdir()):
        if (child.is_file() and not child.is_symlink()
                and child.name.upper().startswith("SAVE")
                and child.suffix.upper() == ".GAM"
                and child.stat().st_size >= MIN_SAVE_BYTES):
            out.append(child)
    return out


def snapshot_saves(game_folder, backup_dir=DEFAULT_BACKUP_DIR,
                   keep=SAVE_KEEP, now=None) -> Path | None:
    """Zip the current saves into backup_dir; rotate to the newest `keep`.

    Returns the zip path, or None when there are no valid saves to keep.
    """
    saves = collect_saves(game_folder)
    if not saves:
        return None
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    # Bump by seconds on collision so lexical order stays chronological
    # (the rotation sorts by filename).
    moment = now or datetime.now()
    dest = backup_dir / f"saves-{moment:%Y%m%d-%H%M%S}.zip"
    while dest.exists():
        moment += timedelta(seconds=1)
        dest = backup_dir / f"saves-{moment:%Y%m%d-%H%M%S}.zip"
    # Write to a .part file and rename, so an interrupted write can
    # never leave a partial archive inside the rotation.
    tmp_dest = dest.with_name(dest.name + ".part")
    with zipfile.ZipFile(tmp_dest, "w", zipfile.ZIP_DEFLATED) as z:
        for s in saves:
            z.write(s, arcname=s.name)
    os.replace(tmp_dest, dest)
    # Prune only files matching the exact snapshot naming pattern -
    # anything else a user drops in the folder is not ours to delete.
    zips = sorted(p for p in backup_dir.glob("saves-*.zip")
                  if SNAPSHOT_PATTERN.fullmatch(p.name))
    for old in zips[:-keep] if keep > 0 else zips:
        try:
            old.unlink()
        except OSError:
            pass  # a failed prune must not abort the launch
    return dest


# --- single-instance guard (kernel-held flock) ---
#
# The lock is an flock held on a persistent file for the whole
# launch. The kernel releases it when the holder exits - however it
# exits - so there is no stale-lock takeover, no unlink/recreate
# race, and no PID-reuse question. The file is never deleted and
# never written to; its contents are meaningless, which also means
# a lock path that happens to be a symlink cannot be used to
# truncate whatever it points at.

_LOCK_FDS = {}


def acquire_lock(lock_path=DEFAULT_LOCK_PATH) -> bool:
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return False
    _LOCK_FDS[lock_path] = fd
    return True


def release_lock(lock_path=DEFAULT_LOCK_PATH) -> None:
    fd = _LOCK_FDS.pop(Path(lock_path), None)
    if fd is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    os.close(fd)


def emulator_running() -> bool:
    """True if a dosbox-staging process is already up (any launcher)."""
    try:
        r = subprocess.run(["pgrep", "-fc", FLATPAK_ID],
                           capture_output=True, text=True)
        return int(r.stdout.strip() or "0") > 0
    except (OSError, ValueError):
        return False


def needs_filesystem_grant(game_folder, home=None) -> bool:
    """The emulator Flatpak can see $HOME by default; anything outside
    needs the per-run --filesystem grant for exactly that folder."""
    home = Path(home) if home else Path.home()
    folder = Path(game_folder)
    try:
        folder.resolve().relative_to(home.resolve())
        return False
    except ValueError:
        return True


def build_launch_command(game_folder, conf_path) -> list:
    cmd = ["flatpak", "run"]
    if needs_filesystem_grant(game_folder):
        cmd.append(f"--filesystem={Path(game_folder).resolve()}")
    cmd += [FLATPAK_ID, "-conf", str(conf_path)]
    return cmd


# --- human-decision edge: GUI dialog when present, terminal otherwise ---
#
# kdialog (KDE) is preferred; zenity covers other desktops. A tool
# that is installed but cannot start falls through to the next one;
# a tool that runs and is cancelled does NOT fall through - the user
# said no. With no working GUI tool, prompts fall back to the
# terminal, where a closed stdin (EOF) reads as "cancel" rather
# than crashing.

_FAILED = object()  # sentinel: the dialog tool could not run at all


def _dialog_run(argv):
    """Run a dialog tool; None when it cannot even be started."""
    try:
        return subprocess.run(argv, capture_output=True, text=True)
    except OSError:
        return None


def pick_folder_kdialog():
    r = _dialog_run(["kdialog", "--getexistingdirectory", str(Path.home()),
                     "--title", "Choose the folder your game copy is in"])
    if r is None:
        return _FAILED
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def pick_folder_zenity():
    r = _dialog_run(["zenity", "--file-selection", "--directory",
                     "--title", "Choose the folder your game copy is in"])
    if r is None:
        return _FAILED
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def warn_continue_kdialog(message):
    r = _dialog_run(["kdialog", "--warningcontinuecancel", message,
                     "--title", "MOO1 Launcher"])
    if r is None:
        return _FAILED
    return r.returncode == 0


def warn_continue_zenity(message):
    r = _dialog_run(["zenity", "--question", "--title", "MOO1 Launcher",
                     "--text", message, "--ok-label", "Launch anyway",
                     "--cancel-label", "Cancel"])
    if r is None:
        return _FAILED
    return r.returncode == 0


_FOLDER_PICKERS = (("kdialog", pick_folder_kdialog),
                   ("zenity", pick_folder_zenity))
_WARNERS = (("kdialog", warn_continue_kdialog),
            ("zenity", warn_continue_zenity))


def _gui_first(impls, *args):
    """The first installed GUI tool that actually runs decides.
    Returns its result, or _FAILED when none could run."""
    for name, fn in impls:
        if shutil.which(name):
            result = fn(*args)
            if result is not _FAILED:
                return result
    return _FAILED


def pick_folder_terminal() -> str | None:
    try:
        out = input("Path to the folder your game copy is in "
                    "(blank to cancel): ").strip()
    except EOFError:
        return None
    return out or None


def warn_continue_terminal(message: str) -> bool:
    print(message)
    try:
        ans = input("Launch anyway? [y/N] ").strip().lower()
    except EOFError:
        return False
    return ans in ("y", "yes")


def choose_game_folder() -> str | None:
    picked = _gui_first(_FOLDER_PICKERS)
    return pick_folder_terminal() if picked is _FAILED else picked


def confirm_launch_anyway(verdict: Verdict) -> bool:
    msg = verdict.summary + "\n\nLaunch anyway?"
    ok = _gui_first(_WARNERS, msg)
    return warn_continue_terminal(msg) if ok is _FAILED else ok


# --- the assembled one-click flow ---

def run_launch(settings: Settings, *, runner=None, confirmer=None,
               folder_picker=None, process_check=None,
               cache_path=DEFAULT_CACHE_PATH, backup_dir=DEFAULT_BACKUP_DIR,
               lock_path=DEFAULT_LOCK_PATH,
               conf_path=GENERATED_CONFIG_PATH,
               settings_path=DEFAULT_SETTINGS_PATH) -> int:
    """Locate -> verify -> snapshot -> configure -> launch -> snapshot.

    All side-effecting edges are injectable so the whole flow is
    testable headlessly; the defaults are the real thing.
    """
    runner = runner if runner is not None else subprocess.call
    process_check = process_check if process_check is not None else emulator_running

    root = settings.game_folder
    folder = find_game_folder(Path(root)) if root else None
    fresh_pick = False
    if folder is None:
        picker = folder_picker if folder_picker is not None else choose_game_folder
        picked = picker()
        if not picked:
            print("No game folder chosen; nothing to launch.")
            return 2
        folder = find_game_folder(Path(picked))
        if folder is None:
            print(f"No ORION.EXE found in {picked} (searched depth "
                  f"{MAX_SEARCH_DEPTH}). Nothing to launch.")
            return 2
        fresh_pick = True

    # Anchor everything - verification, the config's mount line, and
    # the Flatpak grant - to one absolute path, however the folder
    # was spelled on entry.
    folder = folder.resolve()
    if not (_config_safe(folder) and _config_safe(DEFAULT_CAPTURES_DIR)):
        print("A path the launcher needs (the game folder, or the "
              "captures folder under your home) contains a character "
              "- a double quote or a line break - that the emulator "
              "config cannot represent. Rename or move the folder, "
              "then try again.")
        return 2
    if fresh_pick:
        # Persist only a path that passed validation, in its
        # resolved form, so the next launch starts from exactly the
        # same absolute folder.
        settings.game_folder = str(folder)
        save_settings(settings, settings_path)

    v = verify_folder(folder, cache_path=cache_path)
    if v.status is Status.MISSING:
        print(v.summary)
        return 2
    if v.status in (Status.MISMATCH, Status.INCOMPLETE):
        ok = (confirmer if confirmer is not None
              else confirm_launch_anyway)(v)
        if not ok:
            print("Launch cancelled.")
            return 0

    if process_check() or not acquire_lock(lock_path):
        print("The game appears to be already running; refusing a "
              "second launch so save files are not copied mid-write.")
        return 3
    try:
        snapshot_saves(folder, backup_dir=backup_dir)
        conf = write_config(settings, folder, path=conf_path)
        try:
            code = runner(build_launch_command(folder, conf))
        except OSError as e:
            print(f"Could not start the emulator: {e}\n"
                  "Is Flatpak installed, with the dosbox-staging app? "
                  "See the README's Install section.")
            return 4
        snapshot_saves(folder, backup_dir=backup_dir)
        return int(code or 0)
    finally:
        release_lock(lock_path)


def cmd_checklist() -> int:
    """First-run checklist (text prompts): sound, mouse, scaling."""
    print("First-run checklist — answer after one short play session.\n")
    checks = [
        ("Did you hear music and sound effects?",
         "Sound: check the emulator Sound Blaster settings match the "
         "game's own configuration. Run INSTALL.EXE in the game folder "
         "and set the sound card to Sound Blaster 16, port 220, IRQ 7, "
         "DMA 1 (that is what CONFIG.MOO must hold)."),
        ("Did the mouse move at a comfortable speed?",
         "Mouse: if it felt frantic, edit ~/.config/moo-launcher/"
         "settings.ini and set 'cycles = fixed 60000', then relaunch."),
        ("Did the picture fill the screen height without stretching?",
         "Scaling: the generated config uses viewport=fit with integer "
         "scaling and the sharp shader. If it still looks wrong, note "
         "your display resolution before changing anything."),
    ]
    all_ok = True
    for question, fix in checks:
        try:
            ans = input(question + " [y/n] ").strip().lower()
        except EOFError:
            ans = "n"
        if ans not in ("y", "yes"):
            all_ok = False
            print("  -> " + fix)
    print("\nAll good — enjoy the game." if all_ok else
          "\nWork through the notes above; each fix is a one-liner.")
    return 0 if all_ok else 1


# --- CLI ---

def cmd_report(args) -> int:
    settings = load_settings()
    root = args.game_folder or settings.game_folder
    if not root:
        print("No game folder set yet. Run the launcher once to pick the "
              "game folder, or pass --game-folder.")
        return 2
    folder = find_game_folder(Path(root))
    if folder is None:
        print(f"No ORION.EXE found in {root} (searched depth "
              f"{MAX_SEARCH_DEPTH}). Files missing: ORION.EXE, STARMAP.EXE.")
        return 2
    folder = folder.resolve()
    v = verify_folder(folder, cache_path=DEFAULT_CACHE_PATH)
    print(f"Game folder: {folder}")
    for name, want in FINGERPRINTS.items():
        got = v.hashes.get(name)
        if got is None:
            print(f"  {name}: missing")
        else:
            print(f"  {name}: {got} ({'match' if got == want else 'DIFFERENT'})")
    for name in SUPPORTING_FILES:
        print(f"  {name}: {'present' if name not in v.incomplete else 'missing'}")
    print(v.summary)
    # Report mode never writes the config: the file belongs to the
    # launch path, and rewriting it here could change what a
    # concurrent launch mounts.
    print(f"Config (generated at launch): {GENERATED_CONFIG_PATH}")
    return 0 if v.status is Status.MATCH else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="MOO1 launcher")
    ap.add_argument("--report", action="store_true",
                    help="print the verification verdict and exit (no GUI, no launch)")
    ap.add_argument("--checklist", action="store_true",
                    help="run the first-run sound/mouse/scaling checklist")
    ap.add_argument("--game-folder", default=None,
                    help="folder to search for the game (overrides settings)")
    args = ap.parse_args(argv)
    if args.report:
        return cmd_report(args)
    if args.checklist:
        return cmd_checklist()
    settings = load_settings()
    if args.game_folder:
        settings.game_folder = args.game_folder
    return run_launch(settings)


if __name__ == "__main__":
    sys.exit(main())
