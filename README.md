# moo-launcher

A one-click launcher for **your own GOG copy** of the 1993 original
(Master of Orion, v1.3) — click the icon and play: the launcher
verifies your copy, protects your save games, generates a tuned
emulator config, and starts the game fullscreen — sharp,
aspect-correct, with sound configured to match the game.

**Platform: Linux only** (tested on Bazzite/KDE). The launcher drives
the dosbox-staging emulator through Flatpak and uses ordinary Linux
desktop pieces (the standard XDG default folders, a `.desktop`
entry, and GUI prompts via `kdialog` or `zenity`, with a terminal
fallback), so there is no Windows or macOS version. The verification and
save-backup core is plain Python and would port; the launch layer
would not, unchanged.

Ships **no game code and no game assets** — you supply your own copy
of the game. Not affiliated with Wargaming or GOG.

## You need

- Your own copy of the game, e.g. [Master of Orion 1+2 on GOG](https://www.gog.com/en/game/master_of_orion_1_2)
  (the launcher looks for the DOS game files — `ORION.EXE` and friends —
  not the Windows installer; if all you have is the installer, extract
  or install it somewhere first and point the launcher at the result)
- Python 3.10 or newer (preinstalled on most Linux desktops)
- The dosbox-staging emulator, as a Flatpak:
  `flatpak install flathub io.github.dosbox-staging`
  (The generated config's key spellings target dosbox-staging
  0.83.x; a later version should still work, but may log warnings
  about renamed settings.)

## Install

Open a terminal in the folder you extracted (or cloned) this project
into, and copy-paste:

```sh
flatpak install flathub io.github.dosbox-staging
chmod +x install.sh
./install.sh
```

The first line installs the emulator — skip it if you already have
it. The `chmod` line matters: downloads often lose the file's
"executable" flag, and without it the script refuses to run. Run it
in a terminal rather than by double-clicking — on many desktops a
double-click just opens the script in a text editor, which looks
exactly like nothing happened.

The installer copies `launcher.py` to `~/.local/opt/moo-launcher/` and
a desktop entry to `~/.local/share/applications/`, and tells you
plainly if the emulator Flatpak is missing. No build step, no root.

## Uninstall

From the same folder you installed from, in a terminal:

```sh
chmod +x uninstall.sh
./uninstall.sh
```

This removes the launcher program, its desktop entry, and its
settings — and nothing else. **Your save backups are kept** (they may
be the only copies of your games) and their location is printed; add
`--purge` to remove them too:

```sh
./uninstall.sh --purge
```

By hand, the same removal is:

```sh
rm -rf ~/.local/opt/moo-launcher
rm -f  ~/.local/share/applications/moo-launcher.desktop
rm -rf ~/.config/moo-launcher
rm -rf ~/.local/share/moo-launcher   # only if you also want the save backups gone
```

To remove just your save games (without removing the game): open
your game folder and delete them by hand. They are the files named
`SAVE1.GAM`, `SAVE2.GAM`, and so on — one per save slot, up to
`SAVE7.GAM`. The launcher itself never deletes these; they are part
of your game copy. Deleting the whole game folder removes them along
with everything else.

The uninstaller removes only the launcher's own folders above —
anything you stored inside them yourself would be removed too, so
keep personal files elsewhere. Your game folder and your
screenshots are not touched. To also remove the emulator itself:
`flatpak uninstall io.github.dosbox-staging`.

## First run

Launch **MOO1 Launcher** from your application menu. The first run
asks you to pick the folder your game copy is in — it searches two
levels deep from wherever you point it, so a nested GOG layout is
fine. Your choice is remembered; later launches are one click.

## What happens on every launch

1. **Verification.** Both game executables are checked against the
   published v1.3 fingerprints (below): a full MD5 hash on first run,
   then a tripwire over the file's size, timestamps, and inode that
   re-hashes only if one of them changes. A mismatch warns and offers "launch anyway": a fingerprint
   mismatch never blocks your own game. (A copy whose executables are
   missing entirely cannot launch, and is reported as such.) A missing
   `CONFIG.MOO` is reported as an incomplete copy.
2. **Save snapshot.** Your `SAVE*.GAM` files are zipped to a
   timestamped backup under `~/.local/share/moo-launcher/backups/`
   *before* the game starts — so the state of your saves before the
   session is preserved even if the session goes badly.
3. **Config generation.** A dosbox-staging config is generated fresh:
   fullscreen with aspect maintained (pillarboxed, never stretched),
   the sharp shader with integer scaling, and Sound Blaster 16 at
   port 220 / IRQ 7 / DMA 1 / HDMA 5 — the values the game's own
   configuration must also carry (see Troubleshooting), so the game
   doesn't boot silent.
4. **Launch.** The game starts via `flatpak run
   io.github.dosbox-staging`. A second launch is refused while one is
   already running (the launcher's own lock, plus a best-effort check
   for an emulator started outside the launcher). If your game folder lives outside your home
   directory, a per-run Flatpak `--filesystem` grant is passed for
   exactly that folder — nothing broader, nothing permanent.
5. **Exit snapshot.** When the game quits, your saves are snapshotted
   again. The newest 5 backups are kept and older ones are deleted,
   so copy out any snapshot you want to keep forever. Saves that are
   empty or under 1 KB — the stub a crashed write leaves behind — are
   skipped, so they never enter the rotation.

Restoring a backup is manual for now: unzip a snapshot over your game
folder.

## The fingerprints

Documented by the companion
[moo1-harness](https://github.com/3846238462/moo1-harness) project,
which rebuilt both executables byte-for-byte from reconstructed
sources and published their hashes:

- `ORION.EXE` — MD5 `b3d04fca9a7714bd92178b98c0119bc0`
- `STARMAP.EXE` — MD5 `fb27ca6143eb9eee185b6a89b24b3b7a`

A "match" means your executables hashed byte-identical to that
verified v1.3 build on the run that hashed them — no more, no less.
Later launches re-hash whenever a file's size or timestamps change.
Other legitimate builds may differ and will still launch (with the
warning above).

## Settings

`~/.config/moo-launcher/settings.ini` — three keys, hand-editable:

- **`game_folder`** — where your copy lives
- **`cycles`** — emulator speed: `max` (default) or `fixed 60000`
- **`fullscreen`** — `true` (default) or `false` for windowed play

## Command line

- `~/.local/opt/moo-launcher/launcher.py --report` — print the
  verification verdict and the config path a launch would use; no
  GUI, no launch. (`--report` never writes the config file; it is
  generated fresh at each launch.)
- `~/.local/opt/moo-launcher/launcher.py --checklist` — a first-run
  sound / mouse / scaling checklist, with the fix for each "no."

## Troubleshooting

- **Game won't start, installer mentioned the emulator:** install the
  Flatpak (`flatpak install flathub io.github.dosbox-staging`).
- **No folder picker or prompt appeared:** the launcher asks through
  `kdialog` (KDE) or `zenity` when one is installed, and falls back
  to prompting in the terminal when neither is — so if a menu launch
  seems to do nothing on a desktop without either tool, run the
  launcher from a terminal once to pick your game folder.
- **No sound or music:** the game's own `CONFIG.MOO` (written by the
  game's `INSTALL.EXE`) must say Sound Blaster 16, port 220, IRQ 7,
  DMA 1 — the launcher pins the emulator to the same values, and the
  game only plays sound when both sides agree.
- **Mouse too fast / game feels rushed:** set `cycles = fixed 60000`
  in the settings file.
- **Picture looks stretched:** it shouldn't be — the launcher sets
  aspect correction on. If your display still stretches it, check the
  monitor's own aspect setting.
- **Verification warns about a mismatch:** your copy differs from the
  fingerprinted v1.3 build (a different release, a patch, or a
  modified file). You can launch anyway; the warning is information,
  not a lock.

## License

MIT. The game itself remains © its respective owners; this project
contains none of it.
