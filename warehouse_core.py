"""Warehouse Manager core: find movable items, archive them to a second drive (HDD or SSD), verify, restore.

Standard library only, no network. The GUI is warehouse_manager.py.

An archived item is a folder on the HDD holding ordinary tar.zst volumes (about 1 GiB of source data
each). One volume is one big sequential file, which is what this drive handles best, and it is the
unit of resume: a volume counts only after it was read back from the drive and matched.
"""
from __future__ import annotations

try:
    import compression.zstd as zstd     # Python 3.14+
except ImportError:                     # older Python: pip install backports.zstd (same API)
    from backports import zstd
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

WIN = os.name == "nt"

VOLUME_BYTES = 1 << 30   # source bytes per volume
SYNC_BYTES = 32 << 20    # flush to the drive this often, so progress is real and cancel is quick
CHUNK = 1 << 20
ZSTD_LEVEL = 10          # the CPU is ~100x faster than this drive: spend CPU to write fewer bytes
MARGIN = 1 << 30         # free space to leave on either drive


class WarehouseError(Exception):
    """Something the user must be told. The message is shown as written."""


class VerifyError(WarehouseError):
    """Data read back from the drive did not match what was stored."""


class CachedRead(VerifyError):
    """The read-back was served from memory, so it says nothing about the drive."""


class Cancelled(Exception):
    pass


class Control(threading.Event):
    """Cancel flag (the Event itself) plus a pause flag that transfers wait on between writes."""
    def __init__(self):
        super().__init__()
        self.pause = threading.Event()


def _gate(cancel: threading.Event):
    """Raise if cancelled; block here while paused."""
    pause = getattr(cancel, "pause", None)
    while pause is not None and pause.is_set() and not cancel.is_set():
        time.sleep(0.2)
    if cancel.is_set():
        raise Cancelled()


@dataclass
class Config:
    home: Path
    warehouse: Path | None          # folder on the slow drive (None until chosen)
    data: Path                      # database folder, on the SSD
    sandbox: bool = False           # test mode: the "HDD" is a plain folder
    limit: int = 0                  # most bytes the warehouse may take on its drive (0 = no limit)
    volume_bytes: int = VOLUME_BYTES
    sync_bytes: int = SYNC_BYTES

    @classmethod
    def default(cls) -> "Config":
        sb = os.environ.get("WAREHOUSE_SANDBOX")
        if sb:
            p = Path(sb)
            return cls(p / "home", p / "hdd", p / "data", sandbox=True, volume_bytes=256 << 10, sync_bytes=64 << 10)
        home = Path.home()
        data = (Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) if WIN
                else Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))) / "warehouse-manager"
        try:
            conf = json.loads((data / "config.json").read_text())
        except (OSError, ValueError):
            conf = {}
        wh = os.environ.get("WAREHOUSE_DIR") or conf.get("warehouse")
        return cls(home, Path(wh) if wh else None, data, limit=int(conf.get("limit_gb", 0) * 1e9))

    def save(self) -> None:
        """Remember the warehouse folder and create its store; the store folder is what marks the drive as present."""
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "config.json").write_text(json.dumps({"warehouse": str(self.warehouse), "limit_gb": self.limit / 1e9}, indent=1))

    @property
    def store_dir(self) -> Path:
        return self.warehouse / "warehouse"

    def free_bytes(self, path: Path) -> int:
        while not path.exists():
            path = path.parent
        return shutil.disk_usage(path).free


# ---------------------------------------------------------------- drive state

def drive_status(cfg: Config) -> dict:
    """What can be known about the warehouse drive without root."""
    st = dict(mounted=False, device=None, read_only=False, errors=0, tuned=None, total=0, used=0, free=0)
    mp = str(cfg.warehouse)
    if cfg.sandbox:
        st["mounted"] = cfg.warehouse.is_dir()
    elif WIN:
        st["mounted"] = cfg.store_dir.is_dir()
    else:
        best = ""
        with open("/proc/self/mountinfo") as f:          # the mount holding the warehouse folder (longest prefix)
            for line in f:
                p = line.split()
                m = p[4].encode().decode("unicode_escape")
                if (mp == m or mp.startswith(m.rstrip("/") + "/")) and len(m) >= len(best):
                    best, st["device"] = m, os.path.basename(p[p.index("-") + 2])
        # the store folder only exists on the drive itself: if the drive is gone, an empty mount point never counts
        st["mounted"] = cfg.store_dir.is_dir()
    if not st["mounted"]:
        return st
    try:
        if WIN:
            u = shutil.disk_usage(mp)
            st.update(total=u.total, free=u.free, used=u.used)
        else:
            v = os.statvfs(mp)
            st.update(total=v.f_blocks * v.f_frsize, free=v.f_bavail * v.f_frsize,
                      used=(v.f_blocks - v.f_bfree) * v.f_frsize, read_only=bool(v.f_flag & os.ST_RDONLY))
    except OSError:
        st["mounted"] = False
        return st
    if cfg.limit:                     # the user's size limit: report the warehouse as a drive of that size
        stored = sum(f.stat().st_size for f in cfg.store_dir.glob("*/*") if f.is_file())
        st.update(total=cfg.limit, used=stored, free=max(0, min(st["free"], cfg.limit - stored)))
    dev = st["device"]
    if dev:
        for d in Path("/sys/fs/btrfs").glob(f"*/devices/{dev}"):
            fs = d.parent.parent
            for es in fs.glob("devinfo/*/error_stats"):
                st["errors"] += sum(int(x.split()[1]) for x in es.read_text().splitlines() if x.strip())
            try:
                disk = Path(f"/sys/class/block/{dev}").resolve().parent.name
                st["tuned"] = (int(Path(f"/sys/block/{disk}/queue/max_sectors_kb").read_text()) >= 32767
                               and int((fs / "bdi/read_ahead_kb").read_text()) >= 16384)
            except (OSError, ValueError):
                pass
    return st


def check_drive(cfg: Config, baseline_errors: int | None = None) -> dict:
    """Raise unless the warehouse is connected, writable and has logged no new errors."""
    st = drive_status(cfg)
    if not st["mounted"]:
        raise WarehouseError(f"The warehouse drive is not connected (nothing is mounted at {cfg.warehouse}).")
    if st["read_only"]:
        raise WarehouseError("The warehouse drive has switched to read-only. Linux does that after disk errors. "
                             "Nothing more can be written until it is remounted or the PC is restarted.")
    if baseline_errors is not None and st["errors"] > baseline_errors:
        raise WarehouseError(f"The drive reported {st['errors'] - baseline_errors} new error(s) during this transfer, "
                             "so it is not being counted as successful.")
    return st


def _io_bytes(cfg: Config, field_index: int) -> int | None:
    """Bytes read (field 2) or written (field 6) by the warehouse partition since boot, or None in a sandbox."""
    dev = drive_status(cfg)["device"]
    try:
        return int(Path(f"/sys/class/block/{dev}/stat").read_text().split()[field_index]) * 512 if dev else None
    except (OSError, ValueError, IndexError):
        return None


def running(what: str) -> bool:
    """Is the program that owns this kind of item running? Matched on process name."""
    pat = {"steam": r"^steam$|^steamwebhelper$", "unity": r"^Unity$|^unityhub", "emulator": r"^qemu-system|^emulator",
           "heroic": r"^heroic", "lutris": r"^lutris"}.get(what)
    if not pat:
        return False
    if WIN:
        import subprocess
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        names = (line.split('","')[0].strip('"').removesuffix(".exe") for line in out.splitlines())
        return any(re.search(pat, n, re.I) for n in names)
    for c in Path("/proc").glob("[0-9]*/comm"):
        try:
            if re.search(pat, c.read_text().strip()):
                return True
        except OSError:
            pass
    return False


# ---------------------------------------------------------------- items

@dataclass
class Item:
    id: str
    kind: str
    name: str
    base: Path                       # entries are relative to this folder
    entries: list[str]
    size: int = 0
    movable: bool = True
    reason: str = ""                 # why it cannot be moved, and what to do instead
    close_first: str = ""            # program that must be closed before the SSD copy is removed or restored
    state: str = ""                  # "", "incomplete", "archived"   (from the database)
    original_removed: bool = False
    stored: int = 0                  # compressed bytes on the HDD
    nvolumes: int = 0
    done_volumes: int = 0
    checked_at: float = 0.0          # last time the warehouse copy was reread and compared
    check_ok: int | None = None      # 1 intact, 0 failed, None never checked

    def present(self) -> bool:
        return all(os.path.lexists(self.base / e) for e in self.entries)

    def status(self) -> str:
        if not self.movable:
            return "Can't be moved"
        if self.state == "incomplete":
            return f"Archive incomplete ({self.done_volumes} of {self.nvolumes} parts)"
        if self.state == "archived":
            if self.check_ok == 0:
                return "Failed last check"
            return "In warehouse only" if self.original_removed else "In warehouse + still on SSD"
        return "On SSD"


NOT_MOVABLE = [  # shown in the app: what is deliberately never touched, why, and the supported alternative
    ("System packages (/usr, installed with pacman)",
     "The package manager tracks every file, and shared libraries are used by other programs.",
     "Remove with: sudo pacman -Rns <package>   and reinstall later with: sudo pacman -S <package>"),
    ("Flatpak apps and runtimes (/var/lib/flatpak)",
     "Flatpak manages these files and several apps share one runtime.",
     "Remove with: flatpak uninstall <app>   Your app data in ~/.var stays. Reinstall later with flatpak install."),
    ("Proton and Steam Linux Runtime",
     "Other games need them to start.",
     "Uninstall them inside Steam if you really want the space. Steam downloads them again by itself."),
    ("Game saves and Proton prefixes (steamapps/compatdata, userdata)",
     "Saves cannot be downloaded again, and this drive is unreliable.",
     "They stay on the SSD. Steam Cloud keeps a second copy for games that support it."),
    ("Personal projects and documents (git repositories, Unity projects, Documents, Pictures)",
     "They are not replaceable, and this drive can fail without warning.",
     "Keep them on the SSD and back them up somewhere healthy."),
]

_KV = re.compile(r'^\s*"(\w+)"\s+"(.*)"\s*$', re.M)


def tree_size(path: Path) -> int:
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size if stat.S_ISREG(st.st_mode) else 0
    total = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                total += tree_size(Path(e.path)) if e.is_dir(follow_symlinks=False) else (
                    e.stat(follow_symlinks=False).st_size if e.is_file(follow_symlinks=False) else 0)
    except OSError:
        pass
    return total


def _steam(cfg: Config) -> list[Item]:
    libs = set()
    roots = [cfg.home / r for r in (".var/app/com.valvesoftware.Steam/.local/share/Steam", ".local/share/Steam", ".steam/steam")]
    if WIN:
        roots.append(Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam")
    for root in roots:
        sa = root / "steamapps"
        if not sa.is_dir():
            continue
        libs.add(sa.resolve())
        vdf = sa / "libraryfolders.vdf"
        if vdf.is_file():
            for k, v in _KV.findall(vdf.read_text(errors="replace")):
                if k == "path" and (Path(v) / "steamapps").is_dir():
                    libs.add((Path(v) / "steamapps").resolve())
    out = []
    for sa in sorted(libs):
        if _on_warehouse(cfg, sa):                          # a library on the warehouse drive is not the SSD
            continue
        for man in sorted(sa.glob("appmanifest_*.acf")):
            kv = dict(_KV.findall(man.read_text(errors="replace")))
            appid, inst = kv.get("appid"), kv.get("installdir")
            if not appid or not inst or not (sa / "common" / inst).is_dir():
                continue
            entries = [f"common/{inst}", man.name]      # game files + the manifest Steam uses to know it is installed
            if (sa / "workshop/content" / appid).is_dir():
                entries.append(f"workshop/content/{appid}")
            if (sa / f"workshop/appworkshop_{appid}.acf").is_file():
                entries.append(f"workshop/appworkshop_{appid}.acf")
            it = Item(f"steam:{appid}", "Steam game", kv.get("name") or inst, sa, entries,
                      int(kv.get("SizeOnDisk") or 0), close_first="steam")
            if re.match(r"Proton|Steam Linux Runtime|Steamworks Common", it.name):
                it.kind, it.movable = "Steam runtime", False
                it.reason = NOT_MOVABLE[2][1] + " " + NOT_MOVABLE[2][2]
            out.append(it)
    return out


def _on_warehouse(cfg: Config, path: Path) -> bool:
    if cfg.sandbox:                                      # sandbox: one disk for everything, so compare folders
        return path.resolve().is_relative_to(cfg.warehouse.resolve())
    try:
        return cfg.warehouse is not None and cfg.store_dir.exists() and path.stat().st_dev == cfg.store_dir.stat().st_dev
    except OSError:
        return False


def _launchers(cfg: Config) -> list[Item]:
    """Games installed through Heroic (Epic, GOG) and Lutris."""
    out, home = [], cfg.home
    heroic = [home / ".config/heroic", home / ".var/app/com.heroicgameslauncher.hgl/config/heroic"]
    if WIN:
        heroic.append(Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "heroic")
    def add(iid, kind, name, path, close):
        p = Path(path)
        if p.is_dir() and p.parent != p and not _on_warehouse(cfg, p):
            out.append(Item(iid, kind, name, p.parent, [p.name], close_first=close))
    for h in heroic:
        try:
            for app, g in json.loads((h / "legendaryConfig/legendary/installed.json").read_text()).items():
                add(f"heroic:{app}", "Epic game (Heroic)", g.get("title") or app, g.get("install_path", ""), "heroic")
        except (OSError, ValueError, AttributeError):
            pass
        try:
            for g in json.loads((h / "gog_store/installed.json").read_text()).get("installed", []):
                add(f"heroic:{g['appName']}", "GOG game (Heroic)", Path(g["install_path"]).name, g["install_path"], "heroic")
        except (OSError, ValueError, KeyError, AttributeError):
            pass
    db = home / ".local/share/lutris/pga.db"
    if db.is_file():
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = con.execute("SELECT slug, name, directory FROM games WHERE installed=1 AND directory != ''").fetchall()
            con.close()
        except sqlite3.Error:
            rows = []
        for slug, name, d in rows:
            n = len(out)
            add(f"lutris:{slug}", "Lutris game", name, d, "lutris")
            if len(out) > n and (Path(d) / "drive_c").is_dir():
                out[-1].movable = False
                out[-1].reason = ("This folder is a whole Wine prefix, and Wine prefixes hold game saves and settings. "
                                  "Saves cannot be downloaded again, so it stays on the SSD.")
    return out


def _folders(cfg: Config) -> list[Item]:
    out = []
    ed = cfg.home / "Unity/Hub/Editor"
    for d in sorted(ed.glob("*")) if ed.is_dir() else []:
        if d.is_dir():
            out.append(Item(f"unity:{d.name}", "Unity editor", f"Unity {d.name}", ed, [d.name], close_first="unity"))
    si = cfg.home / "Android/Sdk/system-images"
    for d in sorted(si.glob("*/*/*")) if si.is_dir() else []:
        rel = str(d.relative_to(si))
        out.append(Item(f"sysimg:{rel}", "Android system image", f"Android image {rel}", si, [rel], close_first="emulator"))
    avd = cfg.home / ".android/avd"
    for d in sorted(avd.glob("*.avd")) if avd.is_dir() else []:
        out.append(Item(f"avd:{d.stem}", "Android emulator device", f"Emulator device {d.stem}", avd, [d.name], close_first="emulator"))
    for folder in ("Applications", "Downloads", "."):
        for f in sorted((cfg.home / folder).glob("*.AppImage")):
            out.append(Item(f"appimage:{f.name}", "Portable app (AppImage)", f.stem, f.parent, [f.name]))
    return out


def check_custom(cfg: Config, path: Path) -> str | None:
    """Why this folder or file must not go to the warehouse, or None if it may."""
    home = cfg.home.resolve()
    if path.is_symlink():
        return "That is a link, not the real folder."
    p = path.resolve()
    if not p.exists():
        return "That path does not exist."
    if p == home or not p.is_relative_to(home):
        return "Only things inside your home folder can be archived. System files and package-managed files stay where they are."
    rel = p.relative_to(home)
    if rel.parts[0].startswith(".") or rel.parts[0] == "AppData":
        return "Hidden folders hold application settings and data. Moving them can break the apps that use them."
    if rel.parts[0] in ("Documents", "Pictures", "Desktop", "Music", "Templates", "Public"):
        return "That folder holds personal files. This drive is unreliable, so only replaceable things belong on it."
    if "compatdata" in rel.parts or "userdata" in rel.parts:
        return "That is where game saves live. Saves cannot be downloaded again."
    for q in (p, *p.parents):
        if q == home.parent:
            break
        if (q / ".git").exists() or ((q / "Assets").is_dir() and (q / "ProjectSettings").is_dir()):
            return "That looks like a personal project (a git repository or a Unity project). Projects are not replaceable."
    if p.is_dir() and any(p.rglob(".git")):
        return "There is a git repository inside that folder. Projects are not replaceable."
    return None


def detect(cfg: Config, store: "Store") -> list[Item]:
    found = {it.id: it for it in _steam(cfg) + _launchers(cfg) + _folders(cfg)}
    for (path,) in store.q("SELECT path FROM custom"):
        p = Path(path)
        found[f"custom:{path}"] = Item(f"custom:{path}", "Folder" if p.is_dir() else "File", p.name, p.parent, [p.name])
    for r in store.q("SELECT id, kind, name, base, entries, size, state, original_removed, stored, nvolumes, volumes, "
                     "checked_at, check_ok FROM items"):
        it = found.get(r[0])
        if it is None:          # archived and no longer on the SSD
            it = found[r[0]] = Item(r[0], r[1], r[2], Path(r[3]), json.loads(r[4]))
            it.close_first = {"steam": "steam", "unity": "unity", "sysimg": "emulator", "avd": "emulator",
                              "heroic": "heroic", "lutris": "lutris"}.get(r[0].split(":")[0], "")
        it.size, it.state, it.original_removed, it.stored = r[5], r[6], bool(r[7]), r[8]
        it.nvolumes, it.done_volumes = r[9], len(json.loads(r[10]))
        it.checked_at, it.check_ok = r[11] or 0.0, r[12]
    for it in found.values():
        if not it.state and not it.size:
            it.size = sum(tree_size(it.base / e) for e in it.entries)
    return sorted(found.values(), key=lambda i: i.name.lower())


# ---------------------------------------------------------------- database (lives on the SSD)

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY, kind TEXT, name TEXT, base TEXT, entries TEXT, size INTEGER,
  nfiles INTEGER, stored INTEGER DEFAULT 0, state TEXT, original_removed INTEGER DEFAULT 0, nvolumes INTEGER,
  volumes TEXT DEFAULT '[]', restored INTEGER DEFAULT 0, archived_at REAL, seconds REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS files(item TEXT, path TEXT, kind TEXT, size INTEGER, mtime INTEGER, sha TEXT DEFAULT '',
  volume INTEGER, PRIMARY KEY(item, path));
CREATE TABLE IF NOT EXISTS custom(path TEXT PRIMARY KEY);
"""


class Store:
    def __init__(self, cfg: Config):
        cfg.data.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cfg.data / "warehouse.db", check_same_thread=False, isolation_level=None)
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(items)")}
        for col in ("checked_at REAL", "check_ok INTEGER"):          # added after the first release
            if col.split()[0] not in have:
                self.db.execute(f"ALTER TABLE items ADD COLUMN {col}")

    def q(self, sql: str, *args) -> list:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    @contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("BEGIN")
            try:
                yield self.db
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def stats(self) -> dict:
        n, size, stored, freed = self.q("SELECT COUNT(*), COALESCE(SUM(size),0), COALESCE(SUM(stored),0), "
                                        "COALESCE(SUM(CASE WHEN original_removed THEN size ELSE 0 END),0) "
                                        "FROM items WHERE state='archived'")[0]
        return dict(count=n, size=size, stored=stored, freed=freed)


# ---------------------------------------------------------------- transfer plumbing

class Progress:
    """Counts source bytes handled and reports at most four times a second."""

    def __init__(self, cb, cfg: Config, total: int, done: int = 0, name: str = ""):
        self.cb, self.cfg, self.total, self.done, self.name = cb, cfg, max(total, 1), done, name
        self.phase, self.last, self.hist = "", 0.0, deque()
        self.io0 = None

    def add(self, n: int):
        self.done += n
        now = time.monotonic()
        if now - self.last >= 0.25:
            self.emit(now)

    def emit(self, now: float | None = None):
        now = now or time.monotonic()
        self.last = now
        io = (_io_bytes(self.cfg, 2) or 0) + (_io_bytes(self.cfg, 6) or 0)
        self.hist.append((now, self.done, io))
        while len(self.hist) > 2 and now - self.hist[0][0] > 60:
            self.hist.popleft()
        t0, d0, i0 = self.hist[0]
        dt = max(now - t0, 1e-6)
        rate = (self.done - d0) / dt
        if self.cb:
            self.cb(dict(name=self.name, phase=self.phase, done=self.done, total=self.total, rate=rate,
                         drive_rate=(io - i0) / dt if io else None,
                         eta=(self.total - self.done) / rate if rate > 0 else None))


class _HashReader:
    """File reader that hashes what passes through, counts it, and honours cancel."""

    def __init__(self, f, prog: Progress | None, cancel: threading.Event):
        self.f, self.prog, self.cancel, self.sha = f, prog, cancel, hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        _gate(self.cancel)
        b = self.f.read(n)
        self.sha.update(b)
        if self.prog and b:
            self.prog.add(len(b))
        return b

    def readable(self): return True
    def seekable(self): return False
    def close(self): pass


class _HashWriter:
    """Writer that hashes the bytes going to the drive and flushes them out regularly."""

    def __init__(self, raw, sync_bytes: int, cancel: threading.Event):
        self.raw, self.sync_bytes, self.cancel = raw, sync_bytes, cancel
        self.sha, self.n, self.pending = hashlib.sha256(), 0, 0

    def write(self, b) -> int:
        _gate(self.cancel)
        mv = memoryview(b)
        while mv:
            mv = mv[self.raw.write(mv):]
        self.sha.update(b)
        self.n += len(b)
        self.pending += len(b)
        if self.pending >= self.sync_bytes:
            os.fsync(self.raw.fileno())
            self.pending = 0
        return len(b)

    def flush(self): pass
    def close(self): pass


def scan(item: Item) -> list[tuple[str, str, int, int]]:
    """Every file, folder and link in the item as (path relative to base, kind, size, mtime_ns), parents first."""
    out = []

    def walk(rel: str):
        st = os.lstat(item.base / rel)
        if stat.S_ISDIR(st.st_mode):
            out.append((rel, "d", 0, 0))
            for name in sorted(os.listdir(item.base / rel)):
                walk(f"{rel}/{name}")
        elif stat.S_ISREG(st.st_mode):
            out.append((rel, "f", st.st_size, st.st_mtime_ns))
        elif stat.S_ISLNK(st.st_mode):
            out.append((rel, "l", 0, 0))
        # sockets, pipes and devices are runtime leftovers: not archived

    for e in item.entries:
        walk(e)
    return out


def _diff(store: Store, item: Item) -> str | None:
    """How the item on the SSD differs from what was archived, or None if it is unchanged."""
    try:
        now = {p: (k, s, m) for p, k, s, m in scan(item)}
    except OSError as e:
        return f"it could not be read ({e.strerror})"
    then = {p: (k, s, m) for p, k, s, m in store.q("SELECT path, kind, size, mtime FROM files WHERE item=?", item.id)}
    if now.keys() != then.keys():
        extra, gone = len(now.keys() - then.keys()), len(then.keys() - now.keys())
        return f"{extra} new and {gone} missing file(s)"
    changed = sum(1 for p in now if now[p] != then[p])
    return f"{changed} changed file(s)" if changed else None


def _safe(item_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", item_id)[:80] + "-" + hashlib.sha1(item_id.encode()).hexdigest()[:8]


def _fsync_dir(path: Path):
    if WIN:                    # Windows can't open a folder for fsync; NTFS journals the folder entries itself
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- archive

def archive(cfg: Config, store: Store, item: Item, progress=None, cancel: threading.Event | None = None) -> str:
    """Copy the item to the warehouse and verify it. The SSD copy is left alone. Resumes an interrupted run."""
    cancel = cancel or threading.Event()
    if not item.movable:
        raise WarehouseError(item.reason)
    if not item.present():
        raise WarehouseError(f"{item.name} is not on the SSD.")
    errors0 = check_drive(cfg)["errors"]
    started = time.time()
    row = store.q("SELECT state FROM items WHERE id=?", item.id)
    if row and row[0][0] == "archived":
        raise WarehouseError(f"{item.name} is already in the warehouse.")
    if row and _diff(store, item):           # changed since the interrupted run: its volumes no longer match
        delete_archive(cfg, store, item, force=True)
        row = None
    if not row:
        files, vol, in_vol = [], 0, 0
        for path, kind, size, mtime in scan(item):
            if kind == "f" and in_vol and in_vol + size > cfg.volume_bytes:
                vol, in_vol = vol + 1, 0
            in_vol += size
            files.append((item.id, path, kind, size, mtime, vol))
        total = sum(f[3] for f in files)
        with store.tx() as db:
            db.execute("INSERT INTO items(id, kind, name, base, entries, size, nfiles, state, nvolumes) VALUES(?,?,?,?,?,?,?,?,?)",
                       (item.id, item.kind, item.name, str(item.base), json.dumps(item.entries), total, len(files), "incomplete", vol + 1))
            db.executemany("INSERT INTO files(item, path, kind, size, mtime, volume) VALUES(?,?,?,?,?,?)", files)
    total, nvol, vols = store.q("SELECT size, nvolumes, volumes FROM items WHERE id=?", item.id)[0]
    vols = json.loads(vols)
    left = total - sum(v["src"] for v in vols)
    if drive_status(cfg)["free"] < left + MARGIN:
        raise WarehouseError(f"Not enough room in the warehouse: {fmt(left)} still to store, {fmt(drive_status(cfg)['free'])} free.")
    dest = cfg.store_dir / _safe(item.id)
    dest.mkdir(parents=True, exist_ok=True)
    for stale in dest.glob("*.part"):
        stale.unlink()
    prog = Progress(progress, cfg, 2 * total, 2 * sum(v["src"] for v in vols), item.name)   # copy + read-back
    try:
        for v in range(len(vols), nvol):
            members = store.q("SELECT path, kind, size FROM files WHERE item=? AND volume=? ORDER BY rowid", item.id, v)
            prog.phase = f"Copying part {v + 1} of {nvol}"
            name, stored, sha, hashes = _write_volume(cfg, item.base, dest, v, members, prog, cancel)
            prog.phase = f"Verifying part {v + 1} of {nvol}"
            _read_volume(cfg, dest / name, sha, {p: hashes.get(p, "") for p, _, _ in members}, prog, cancel, from_drive=True)
            check_drive(cfg, errors0)
            vols.append(dict(file=name, stored=stored, sha=sha, src=sum(s for _, _, s in members)))
            with store.tx() as db:
                db.executemany("UPDATE files SET sha=? WHERE item=? AND path=?", [(h, item.id, p) for p, h in hashes.items()])
                db.execute("UPDATE items SET volumes=?, stored=? WHERE id=?", (json.dumps(vols), sum(x["stored"] for x in vols), item.id))
        (dest / "item.json").write_text(json.dumps(dict(id=item.id, name=item.name, kind=item.kind, base=str(item.base),
                                                        entries=item.entries, volumes=vols), indent=1))
        _fsync_dir(dest)
    except OSError as e:
        raise WarehouseError(f"The transfer stopped: {e.strerror or e}. "
                             f"{'The drive is no longer connected.' if not drive_status(cfg)['mounted'] else 'Finished parts are kept; you can try again.'}") from e
    store.q("UPDATE items SET state='archived', archived_at=?, seconds=seconds+?, checked_at=?, check_ok=1 WHERE id=?",
            time.time(), time.time() - started, time.time(), item.id)
    prog.emit()
    return f"{item.name} is in the warehouse and every part was read back from the drive and matched."


def _write_volume(cfg, base: Path, dest: Path, v: int, members, prog: Progress, cancel) -> tuple[str, int, str, dict]:
    name = f"vol-{v:04d}.tar.zst"
    part = dest / (name + ".part")
    hashes = {}
    try:
        with open(part, "wb", buffering=0) as raw:
            hw = _HashWriter(raw, cfg.sync_bytes, cancel)
            with zstd.ZstdFile(hw, "wb", level=ZSTD_LEVEL) as zf, \
                    tarfile.open(fileobj=zf, mode="w|", format=tarfile.PAX_FORMAT, bufsize=CHUNK) as tar:
                for path, kind, size in members:
                    ti = tar.gettarinfo(str(base / path), arcname=path)
                    if kind != "f":
                        tar.addfile(ti)
                        continue
                    ti.type, ti.linkname = tarfile.REGTYPE, ""     # hard links are stored as full files
                    if os.lstat(base / path).st_size != size:
                        raise WarehouseError(f"{path} changed while it was being archived. Close the program that uses it and try again.")
                    ti.size = size
                    with open(base / path, "rb") as f:
                        hr = _HashReader(f, prog, cancel)
                        tar.addfile(ti, hr)
                    hashes[path] = hr.sha.hexdigest()
            os.fsync(raw.fileno())
        os.replace(part, dest / name)
        _fsync_dir(dest)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return name, hw.n, hw.sha.hexdigest(), hashes


def _read_volume(cfg, path: Path, sha: str, expect: dict, prog: Progress, cancel, from_drive=False, extract_to: Path | None = None, mtimes: dict | None = None):
    """Read one volume back, check the volume hash and every file hash, and optionally write the files out."""
    before = _io_bytes(cfg, 2) if from_drive else None
    fd = os.open(path, os.O_RDONLY)
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)    # drop it from memory so the read hits the drive
    # shortcut: on Windows the read-back may come from the file cache, so it can't prove the drive returned it
    seen, dirs = {}, []
    try:
        with os.fdopen(fd, "rb", buffering=0) as raw:
            hr = _HashReader(raw, None, cancel)
            with zstd.ZstdFile(hr, "rb") as zf, tarfile.open(fileobj=zf, mode="r|", bufsize=CHUNK) as tar:
                for m in tar:
                    if m.name.startswith("/") or ".." in m.name.split("/"):
                        raise VerifyError(f"{path.name} contains an unsafe path.")
                    out = extract_to / m.name if extract_to else None
                    if out:
                        out.parent.mkdir(parents=True, exist_ok=True)
                    if m.isdir():
                        seen[m.name] = ""
                        if out:
                            out.mkdir(exist_ok=True)
                            dirs.append((out, m))
                    elif m.issym():
                        seen[m.name] = ""
                        if out:
                            if os.path.lexists(out):
                                out.unlink()
                            os.symlink(m.linkname, out)
                    elif m.isreg():
                        h, src = hashlib.sha256(), tar.extractfile(m)
                        w = open(out, "wb") if out else None
                        try:
                            while b := src.read(CHUNK):
                                _gate(cancel)
                                h.update(b)
                                if w:
                                    w.write(b)
                                prog.add(len(b))
                        finally:
                            if w:
                                w.close()
                        seen[m.name] = h.hexdigest()
                        if out:
                            os.chmod(out, m.mode & 0o7777)
                            os.utime(out, ns=(mtimes[m.name], mtimes[m.name]))   # exact: tar only keeps a rounded time
            while hr.read(CHUNK):
                pass                                          # hash the rest of the file
    except (zstd.ZstdError, tarfile.TarError, EOFError) as e:
        raise VerifyError(f"{path.name} in the warehouse is damaged and cannot be read ({e}).") from e
    for out, m in dirs:                                       # after the files, so read-only folders work
        os.chmod(out, m.mode & 0o7777)
        os.utime(out, (m.mtime, m.mtime))
    if hr.sha.hexdigest() != sha:
        raise VerifyError(f"{path.name} does not match what was written to the drive.")
    if seen != expect:
        bad = [p for p in expect if seen.get(p) != expect[p]]
        raise VerifyError(f"{path.name}: {len(bad) or len(seen.keys() ^ expect.keys())} file(s) do not match the original.")
    if before is not None and (_io_bytes(cfg, 2) or 0) - before < path.stat().st_size * 0.9:
        raise CachedRead(f"{path.name}: the check read from memory instead of the drive, so it proves nothing. Try again.")


# ---------------------------------------------------------------- remove the SSD copy, restore, delete

def remove_original(cfg: Config, store: Store, item: Item) -> str:
    """Delete the SSD copy of an archived item, only if the warehouse copy is complete and the SSD copy is unchanged."""
    row = store.q("SELECT state, volumes FROM items WHERE id=?", item.id)
    if not row or row[0][0] != "archived":
        raise WarehouseError(f"{item.name} is not fully archived, so its SSD copy stays.")
    check_drive(cfg)
    dest = cfg.store_dir / _safe(item.id)
    for v in json.loads(row[0][1]):
        f = dest / v["file"]
        if not f.is_file() or f.stat().st_size != v["stored"]:
            raise WarehouseError(f"The warehouse copy is incomplete ({v['file']} is missing or the wrong size). The SSD copy stays.")
    if item.close_first and running(item.close_first):
        raise WarehouseError(f"Close {item.close_first.capitalize()} first, then try again.")
    if d := _diff(store, item):
        raise WarehouseError(f"{item.name} changed since it was archived ({d}). Delete the warehouse copy and archive it again.")
    home, base = cfg.home.resolve(), item.base.resolve()
    detected = not item.id.startswith("custom:")
    for e in item.entries:
        p = item.base / e
        r = p.resolve()
        inside = (r.is_relative_to(home) and r != home) or (detected and r.is_relative_to(base) and r != base)
        if p.is_symlink() or not inside:
            raise WarehouseError(f"Refusing to delete {p}: it is not a plain path inside your home folder or its game library.")
    for e in item.entries:
        p = item.base / e
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    store.q("UPDATE items SET original_removed=1 WHERE id=?", item.id)
    return f"Removed {item.name} from the SSD. It now exists only in the warehouse."


def restore(cfg: Config, store: Store, item: Item, progress=None, cancel: threading.Event | None = None) -> str:
    """Bring an archived item back to its original place on the SSD, checking every file on the way."""
    cancel = cancel or threading.Event()
    row = store.q("SELECT state, size, volumes, restored FROM items WHERE id=?", item.id)
    if not row or row[0][0] != "archived":
        raise WarehouseError(f"{item.name} is not in the warehouse.")
    _, size, vols, restored = row[0]
    vols = json.loads(vols)
    if item.present():
        raise WarehouseError(f"{item.name} is already on the SSD.")
    if any(os.path.lexists(item.base / e) for e in item.entries):
        raise WarehouseError(f"Part of {item.name} already exists in {item.base}. Move it away first.")
    errors0 = check_drive(cfg)["errors"]
    tmp = item.base / f".warehouse-restore-{_safe(item.id)}"
    if not tmp.exists():
        restored = 0
    need = size - sum(v["src"] for v in vols[:restored])
    free = cfg.free_bytes(item.base)
    if free < need + MARGIN:
        raise WarehouseError(f"Not enough room on the SSD: {item.name} needs {fmt(need)} plus {fmt(MARGIN)} spare, "
                             f"and only {fmt(free)} is free.")
    if item.close_first and running(item.close_first):
        raise WarehouseError(f"Close {item.close_first.capitalize()} first, then try again.")
    dest = cfg.store_dir / _safe(item.id)
    prog = Progress(progress, cfg, size, sum(v["src"] for v in vols[:restored]), item.name)
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        for i in range(restored, len(vols)):
            prog.phase = f"Recovering part {i + 1} of {len(vols)}"
            rows = store.q("SELECT path, sha, mtime FROM files WHERE item=? AND volume=?", item.id, i)
            _read_volume(cfg, dest / vols[i]["file"], vols[i]["sha"], {p: h for p, h, _ in rows}, prog, cancel,
                         extract_to=tmp, mtimes={p: m for p, _, m in rows})
            check_drive(cfg, errors0)
            store.q("UPDATE items SET restored=? WHERE id=?", i + 1, item.id)
        for e in item.entries:
            (item.base / e).parent.mkdir(parents=True, exist_ok=True)
            os.rename(tmp / e, item.base / e)
        shutil.rmtree(tmp)
    except VerifyError:
        shutil.rmtree(tmp, ignore_errors=True)      # a damaged archive cannot be finished later
        store.q("UPDATE items SET restored=0, checked_at=?, check_ok=0 WHERE id=?", time.time(), item.id)
        raise
    except OSError as e:
        raise WarehouseError(f"The recovery stopped: {e.strerror or e}. "
                             f"{'The drive is no longer connected.' if not drive_status(cfg)['mounted'] else 'What was recovered so far is kept; you can try again.'}") from e
    store.q("UPDATE items SET original_removed=0, restored=0 WHERE id=?", item.id)
    prog.emit()
    return f"{item.name} is back on the SSD and every file matched its original." + steam_check(item)


def steam_check(item: Item) -> str:
    """For a Steam game: is it back the way Steam recognises an installed game (manifest + folder, 'fully installed')?"""
    if not item.id.startswith("steam:"):
        return ""
    appid = item.id.split(":", 1)[1]
    man = item.base / f"appmanifest_{appid}.acf"
    kv = dict(_KV.findall(man.read_text(errors="replace"))) if man.is_file() else {}
    if kv.get("appid") != appid or not (item.base / "common" / kv.get("installdir", "")).is_dir() or not kv.get("installdir"):
        return (" Warning: Steam's install record for it is missing or does not match the game folder, "
                "so Steam may offer to download it again. Use Steam's 'Verify integrity of game files' if so.")
    ok = kv.get("StateFlags") == "4"
    return (" Steam's install record is back and marks it fully installed." if ok else
            f" Steam's install record is back, but marks it as state {kv.get('StateFlags')} (not 'fully installed').") + \
           (" Steam is open: restart Steam so it notices the game." if running("steam") else " Steam will list it as installed next time it starts.")


def delete_archive(cfg: Config, store: Store, item: Item, force: bool = False) -> str:
    """Delete the warehouse copy. Refuses when it is the only copy unless force is given."""
    row = store.q("SELECT state, original_removed FROM items WHERE id=?", item.id)
    if not row:
        raise WarehouseError(f"{item.name} is not in the warehouse.")
    if row[0][1] and not force:
        raise WarehouseError(f"The warehouse holds the only copy of {item.name}.")
    check_drive(cfg)
    try:
        shutil.rmtree(cfg.store_dir / _safe(item.id), ignore_errors=False)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise WarehouseError(f"Could not delete the warehouse copy: {e.strerror or e}.") from e
    with store.tx() as db:
        db.execute("DELETE FROM files WHERE item=?", (item.id,))
        db.execute("DELETE FROM items WHERE id=?", (item.id,))
    return f"Deleted the warehouse copy of {item.name}."


# ---------------------------------------------------------------- check the warehouse, plan free space

def check_archives(cfg: Config, store: Store, progress=None, cancel: threading.Event | None = None, only: list[str] | None = None) -> str:
    """Reread every archived item from the drive and compare it with the saved checksums. The result is saved per item."""
    cancel = cancel or threading.Event()
    rows = store.q("SELECT id, name, size, volumes FROM items WHERE state='archived' ORDER BY name")
    if only is not None:
        rows = [r for r in rows if r[0] in only]
    if not rows:
        raise WarehouseError("There is nothing in the warehouse to check.")
    errors0 = check_drive(cfg)["errors"]
    prog = Progress(progress, cfg, sum(r[2] for r in rows))
    failed = []
    for n, (iid, name, _size, vols) in enumerate(rows, 1):
        prog.name, why = name, None
        dest = cfg.store_dir / _safe(iid)
        try:
            for i, v in enumerate(json.loads(vols)):
                prog.phase = f"Checking item {n} of {len(rows)}, part {i + 1}"
                expect = dict(store.q("SELECT path, sha FROM files WHERE item=? AND volume=?", iid, i))
                _read_volume(cfg, dest / v["file"], v["sha"], expect, prog, cancel, from_drive=True)
        except CachedRead:
            raise                                    # says nothing about this item either way: stop, record nothing
        except VerifyError as e:
            why = str(e)
        except OSError as e:
            st = drive_status(cfg)
            if not st["mounted"] or st["read_only"]:
                raise WarehouseError(f"The check stopped at {name} because the drive stopped answering. "
                                     "Results for the items before it are kept.") from e
            why = f"it could not be read ({e.strerror or e})."
        store.q("UPDATE items SET checked_at=?, check_ok=? WHERE id=?", time.time(), 0 if why else 1, iid)
        if why:
            failed.append(f"{name}: {why}")
    prog.emit()
    if failed:
        raise WarehouseError(f"{len(failed)} of {len(rows)} item(s) failed the check:\n\n" + "\n".join(failed) +
                             "\n\nIf a failed item is still on the SSD, delete its warehouse copy and archive it again. "
                             "If the warehouse held the only copy, it has to be downloaded or reinstalled.")
    new = drive_status(cfg)["errors"] - errors0
    return (f"All {len(rows)} item(s) in the warehouse were reread from the drive and match their checksums."
            + (f" The drive logged {new} error(s) while reading, which is a warning sign." if new > 0 else ""))


def due_for_check(store: Store, days: float = 7) -> str | None:
    """The archived item checked longest ago, if that was more than `days` ago (never checked counts from archiving)."""
    r = store.q("SELECT id FROM items WHERE state='archived' AND COALESCE(checked_at, archived_at, 0) < ? "
                "ORDER BY COALESCE(checked_at, archived_at, 0) LIMIT 1", time.time() - days * 86400)
    return r[0][0] if r else None


def measured_rate(store: Store) -> float:
    """Source bytes per second for a whole archive (copy plus read-back), from past runs. A cautious guess before the first."""
    size, secs = store.q("SELECT COALESCE(SUM(size),0), COALESCE(SUM(seconds),0) FROM items WHERE state='archived' AND seconds > 30")[0]
    return size / secs if secs else 2e6


def plan_space(items: list[Item], need: int, free: int, rate: float) -> dict:
    """Which items to take off the SSD so that `need` bytes are free.

    Items that are already in the warehouse come first: removing their SSD copy needs no transfer.
    Then as little as possible of what still has to be archived. Returns whether that is enough."""
    short = need - free
    instant = sorted((i for i in items if i.movable and i.state == "archived" and i.check_ok != 0 and i.present()), key=lambda i: -i.size)
    movable = sorted((i for i in items if i.movable and i.state != "archived" and i.size > 0 and i.present()), key=lambda i: -i.size)
    possible = sum(i.size for i in instant + movable)
    if short <= 0:
        return dict(short=0, steps=[], frees=0, seconds=0, enough=True, possible=possible)
    picks, freed = [], 0
    for it in instant:                               # free: only the SSD copy has to go
        if freed < short:
            picks.append(it)
            freed += it.size
    left = list(movable)
    while freed < short and left:                    # transfer time is what hurts here, so move as little as will do:
        fits = [i for i in left if i.size >= short - freed]
        it = min(fits, key=lambda i: i.size) if fits else left[0]      # the smallest item that finishes the job, else the largest
        left.remove(it)
        picks.append(it)
        freed += it.size
    steps = [dict(item=it, instant=it.state == "archived", seconds=0 if it.state == "archived" else it.size / rate) for it in picks]
    return dict(short=short, steps=steps, frees=freed, seconds=sum(s["seconds"] for s in steps), enough=freed >= short, possible=possible)


def fmt(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"
