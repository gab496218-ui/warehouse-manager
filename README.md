<p align="center"><img src="icon.svg" width="120" alt="Warehouse Manager icon"></p>
<h1 align="center">Warehouse Manager</h1>
<p align="center"><b>Half-dead hard drives, back to work.</b><br>
Park Steam games and big apps on a second drive (a hard drive, an old SSD, even a failing one), free up your main SSD, and bring them back when you want to play.</p>

<p align="center"><img src="docs/screenshot.png" width="800" alt="Warehouse Manager window"></p>

Videos: [2-minute presentation](docs/presentation.mp4) · [16-second intro](docs/intro.mp4)

## What it does

- Finds your **Steam games** (including extra Steam libraries), **Epic and GOG games from Heroic**, **Lutris games**, **Unity editors**, **Android emulator images**, **AppImages**, and any folder you add.
- **Archive**: packs an item into compressed parts on the warehouse drive, then **reads every part back from the drive** and checks it against SHA-256 checksums. Only after that does it offer to remove the SSD copy, and it asks first.
- **Recover**: brings an item back to the SSD, checking every file, with the exact permissions and timestamps it had. For Steam games it then checks Steam's install record and tells you if Steam needs a restart or a file check.
- **Make room**: tell it how many GB you need (for a new game) and it plans the smallest set of moves.
- **Check the warehouse**: rereads everything from the drive to catch damage early.
- **Weekly check, automatically**: once an hour at most, it rereads the one item checked longest ago, so everything gets checked about weekly without keeping a weak drive busy.
- **You choose the size**: cap how many GB the warehouse may use on its drive (first run, or *Warehouse size…* later).
- One transfer at a time. **Pause**, resume or cancel any time; an interrupted archive continues from the last finished part.
- **Tray icon**: close the window during a transfer and it keeps going in the background, with a notification when it's done or if the drive drops out.
- Refuses to move things you can't get back: game saves, Proton and Wine prefixes, system folders, git repositories and personal projects.

## The honest part

This is **not a repair tool**. Nothing can fix a failing drive. What it does is get safe use out of a drive that still half works:
slow, sequential, verified storage for things you can always reinstall or re-download.

It was built for a 4 TB drive that failed S.M.A.R.T. and froze every few minutes. That drive now holds 1.5 TB of checked archives.
A copy that verified today can still be lost tomorrow if the drive dies, so **only park things you could download again**.

## Download

Get the latest from the **Releases** page:

- **Linux**: `WarehouseManager-x86_64.AppImage`. Make it executable (`chmod +x`) and double-click.
- **Windows**: `WarehouseManager.exe`. Double-click. Windows may warn that it's from an unknown publisher (it isn't code-signed).

## Install from source (Linux)

Needs Python 3.10+ and PySide6. On Python older than 3.14 also `pip install backports.zstd`.

```sh
# Arch / CachyOS:   sudo pacman -S pyside6
# Fedora:           sudo dnf install python3-pyside6
# Ubuntu / Debian:  pip install --user PySide6 backports.zstd
git clone <this repo> warehouse-manager
cd warehouse-manager
./install.sh
```

Open **Warehouse Manager** from your app menu. On first run it asks you to pick a folder on your second drive and how many GB it may use there.

### From source on Windows

Install Python 3.10+ from python.org, then in the downloaded folder: `pip install PySide6 backports.zstd` and `python warehouse_manager.py`.

Windows limits: the Reconnect button is Linux-only, and Windows may answer the read-back check from its file cache,
so on Windows "verified" proves the copy was written correctly but is weaker proof that the drive itself returned it.

### Optional: the Reconnect button (Linux)

Failing drives sometimes drop off the bus. If the drive is in `/etc/fstab` (mounted by `UUID=`), the app can unplug and replug it in software:

```sh
sudo install -m755 warehouse-reconnect /usr/local/sbin/warehouse-reconnect
```

Tip for very slow drives: add `nofail,x-systemd.device-timeout=3min,x-systemd.mount-timeout=10min` to the fstab options, so a slow mount doesn't block booting or get killed halfway.

## Tests

```sh
python3 test_core.py                          # engine: round trip, damaged archives, cancel/resume, safety rules
QT_QPA_PLATFORM=offscreen python3 test_gui.py # the real window in a sandbox
```

Everything runs locally. No account, no network, no telemetry.

## License

MIT
