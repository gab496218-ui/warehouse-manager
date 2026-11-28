"""Self-checks for warehouse_core on throwaway sample files. Run: python3 test_core.py"""
import json
import hashlib, os, shutil, sqlite3, tempfile, threading
from pathlib import Path
import warehouse_core as wc

MAN = '"AppState"\n{\n\t"appid"\t\t"%s"\n\t"name"\t\t"%s"\n\t"installdir"\t\t"%s"\n\t"SizeOnDisk"\t\t"%d"\n\t"StateFlags"\t\t"4"\n}\n'


def make_samples(home: Path, scale: int = 1):
    """A fake home with a Steam game, a Proton runtime, a save, a Unity editor and an emulator device."""
    sa = home / ".local/share/Steam/steamapps"
    game = sa / "common/Sample Game"
    (game / "data").mkdir(parents=True)
    (game / "empty").mkdir()
    (game / "data/big.bin").write_bytes(os.urandom(700_000 * scale))
    (game / "data/text.txt").write_text("hello warehouse\n" * 20000 * scale)
    (game / "run.sh").write_text("#!/bin/sh\necho hi\n")
    os.chmod(game / "run.sh", 0o755)
    os.symlink("run.sh", game / "start")
    os.link(game / "data/text.txt", game / "data/text-hardlink.txt")
    for i in range(30):
        (game / f"data/f{i:02d}.dat").write_bytes(os.urandom(20_000 * scale))
    (sa / "appmanifest_111.acf").write_text(MAN % ("111", "Sample Game", "Sample Game", 1_500_000 * scale))
    (sa / "common/Proton 11.0").mkdir()
    (sa / "common/Proton 11.0/proton").write_text("x")
    (sa / "appmanifest_222.acf").write_text(MAN % ("222", "Proton 11.0", "Proton 11.0", 1))
    (sa / "compatdata/111/pfx").mkdir(parents=True)
    (sa / "compatdata/111/pfx/save.dat").write_text("my save")
    ed = home / "Unity/Hub/Editor/6000.0.1f1"
    ed.mkdir(parents=True)
    (ed / "Unity").write_bytes(os.urandom(300_000 * scale))
    avd = home / ".android/avd/test.avd"
    avd.mkdir(parents=True)
    (avd / "userdata.img").write_bytes(os.urandom(200_000 * scale))


def snapshot(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            out[rel] = ("l", os.readlink(p))
        elif p.is_dir():
            out[rel] = ("d", p.stat().st_mode & 0o7777)
        else:
            out[rel] = ("f", p.stat().st_mode & 0o7777, hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


class CancelAfter(threading.Event):
    """Reports 'cancelled' once it has been asked n times."""
    def __init__(self, n): super().__init__(); self.n = n
    def is_set(self): self.n -= 1; return self.n < 0


def fresh():
    tmp = Path(tempfile.mkdtemp(prefix="wh-test-"))
    cfg = wc.Config(tmp / "home", tmp / "hdd", tmp / "data", sandbox=True, volume_bytes=256 << 10, sync_bytes=64 << 10)
    cfg.home.mkdir(); cfg.warehouse.mkdir()
    make_samples(cfg.home)
    store = wc.Store(cfg)
    return tmp, cfg, store, {i.id: i for i in wc.detect(cfg, store)}


def expect_error(text, fn, *a, **k):
    try:
        fn(*a, **k)
    except wc.WarehouseError as e:
        assert text in str(e), f"wanted '{text}' in: {e}"
        return str(e)
    raise AssertionError(f"no error raised, wanted '{text}'")


def test_detect():
    tmp, cfg, store, items = fresh()
    assert items["steam:111"].kind == "Steam game" and items["steam:111"].movable
    assert items["steam:111"].entries == ["common/Sample Game", "appmanifest_111.acf"]
    assert not items["steam:222"].movable and "Other games need" in items["steam:222"].reason      # Proton
    assert "unity:6000.0.1f1" in items and "avd:test" in items
    assert not any("compatdata" in e for i in items.values() for e in i.entries)                    # saves never listed
    expect_error("Other games need", wc.archive, cfg, store, items["steam:222"])
    shutil.rmtree(tmp)


def test_round_trip():
    tmp, cfg, store, items = fresh()
    game = items["steam:111"]
    before = snapshot(game.base / "common/Sample Game")
    man = (game.base / "appmanifest_111.acf").read_text()
    wc.archive(cfg, store, game)
    game = {i.id: i for i in wc.detect(cfg, store)}["steam:111"]
    assert game.state == "archived" and game.nvolumes >= 3 and game.done_volumes == game.nvolumes
    assert game.status() == "In warehouse + still on SSD" and game.present()
    assert not list(cfg.store_dir.rglob("*.part"))
    wc.remove_original(cfg, store, game)
    assert not (game.base / "common/Sample Game").exists() and not (game.base / "appmanifest_111.acf").exists()
    assert (game.base / "compatdata/111/pfx/save.dat").read_text() == "my save"                    # save untouched
    game = {i.id: i for i in wc.detect(cfg, store)}["steam:111"]
    assert game.status() == "In warehouse only"
    expect_error("only copy", wc.delete_archive, cfg, store, game)
    msg = wc.restore(cfg, store, game)
    assert "marks it fully installed" in msg, msg                  # Steam check after recovering
    assert snapshot(game.base / "common/Sample Game") == before
    assert (game.base / "appmanifest_111.acf").read_text() == man
    assert not list(game.base.glob(".warehouse-restore-*"))
    game = {i.id: i for i in wc.detect(cfg, store)}["steam:111"]
    assert game.status() == "In warehouse + still on SSD"
    expect_error("already on the SSD", wc.restore, cfg, store, game)
    wc.remove_original(cfg, store, game)       # a recovered copy must still count as unchanged
    wc.restore(cfg, store, game)
    wc.delete_archive(cfg, store, game)
    assert not any(cfg.store_dir.iterdir()) and store.stats()["count"] == 0
    shutil.rmtree(tmp)


def test_damaged_archive_is_refused():
    tmp, cfg, store, items = fresh()
    game = items["steam:111"]
    wc.archive(cfg, store, game)
    wc.remove_original(cfg, store, game)
    vol = sorted(cfg.store_dir.rglob("vol-0001.tar.zst"))[0]
    data = bytearray(vol.read_bytes()); data[len(data) // 2] ^= 0xFF; vol.write_bytes(data)       # one flipped byte
    msg = expect_error("vol-0001", wc.restore, cfg, store, game)
    assert not game.present() and not list(game.base.glob(".warehouse-restore-*")), msg
    shutil.rmtree(tmp)


def test_cancel_then_resume():
    tmp, cfg, store, items = fresh()
    game = items["steam:111"]
    before = snapshot(game.base / "common/Sample Game")
    try:
        wc.archive(cfg, store, game, cancel=CancelAfter(60))
        raise AssertionError("was not cancelled")
    except wc.Cancelled:
        pass
    game = {i.id: i for i in wc.detect(cfg, store)}["steam:111"]
    assert game.state == "incomplete" and 0 < game.done_volumes < game.nvolumes, (game.done_volumes, game.nvolumes)
    assert not list(cfg.store_dir.rglob("*.part"))
    expect_error("not fully archived", wc.remove_original, cfg, store, game)
    first = sorted(cfg.store_dir.rglob("vol-0000.tar.zst"))[0]
    ino = first.stat().st_ino
    wc.archive(cfg, store, game)                                   # resume
    assert first.stat().st_ino == ino, "finished part was rewritten instead of reused"
    game = {i.id: i for i in wc.detect(cfg, store)}["steam:111"]
    wc.remove_original(cfg, store, game); wc.restore(cfg, store, game)
    assert snapshot(game.base / "common/Sample Game") == before
    shutil.rmtree(tmp)


def test_guards():
    tmp, cfg, store, items = fresh()
    game = items["steam:111"]
    wc.archive(cfg, store, game)
    with open(game.base / "common/Sample Game/data/text.txt", "a") as f:
        f.write("edited after archiving")
    expect_error("changed since it was archived", wc.remove_original, cfg, store, game)
    assert game.present()
    wc.delete_archive(cfg, store, game)
    wc.archive(cfg, store, game)
    wc.running = lambda what: True                                 # pretend Steam is open
    expect_error("Close Steam first", wc.remove_original, cfg, store, game)
    wc.running = lambda what: False
    wc.remove_original(cfg, store, game)

    class Tiny(wc.Config):
        def free_bytes(self, path): return 10 << 20
    tiny = Tiny(cfg.home, cfg.warehouse, cfg.data, sandbox=True)
    expect_error("Not enough room on the SSD", wc.restore, tiny, store, game)
    assert not game.present()

    unplugged = wc.Config(cfg.home, tmp / "not-mounted", cfg.data)  # a real config pointing at a plain folder
    (tmp / "not-mounted").mkdir()
    expect_error("not connected", wc.archive, unplugged, store, items["unity:6000.0.1f1"])
    expect_error("not connected", wc.restore, unplugged, store, game)
    assert not any((tmp / "not-mounted").iterdir()), "wrote into an unmounted folder"
    shutil.rmtree(tmp)


def test_custom_safety():
    tmp, cfg, store, items = fresh()
    h = cfg.home
    (h / "Downloads/big-video").mkdir(parents=True); (h / "Documents").mkdir(); (h / "proj/.git").mkdir(parents=True)
    (h / "unityproj/Assets").mkdir(parents=True); (h / "unityproj/ProjectSettings").mkdir()
    assert wc.check_custom(cfg, h / "Downloads/big-video") is None
    for bad in (h, Path("/usr/lib"), h / "Documents", h / ".local/share/Steam", h / "proj", h / "unityproj/Assets",
                h / ".local/share/Steam/steamapps/compatdata/111"):
        assert wc.check_custom(cfg, bad), f"{bad} was allowed"
    shutil.rmtree(tmp)


def test_check_warehouse():
    tmp, cfg, store, items = fresh()
    expect_error("nothing in the warehouse", wc.check_archives, cfg, store)
    wc.archive(cfg, store, items["steam:111"]); wc.archive(cfg, store, items["unity:6000.0.1f1"])
    assert "All 2 item(s)" in wc.check_archives(cfg, store)
    now = {i.id: i for i in wc.detect(cfg, store)}
    assert now["steam:111"].check_ok == 1 and now["steam:111"].checked_at > 0
    vol = sorted(cfg.store_dir.glob("steam_111-*/vol-0001.tar.zst"))[0]
    data = bytearray(vol.read_bytes()); data[len(data) // 2] ^= 0xFF; vol.write_bytes(data)       # one flipped byte
    msg = expect_error("1 of 2 item(s) failed", wc.check_archives, cfg, store)
    assert "Sample Game" in msg and "Unity" not in msg, msg
    now = {i.id: i for i in wc.detect(cfg, store)}
    assert now["steam:111"].status() == "Failed last check" and now["unity:6000.0.1f1"].check_ok == 1
    wc.delete_archive(cfg, store, now["steam:111"]); wc.archive(cfg, store, now["steam:111"])       # the advised fix
    assert "All 2 item(s)" in wc.check_archives(cfg, store)
    (sorted(cfg.store_dir.glob("unity_*/vol-0000.tar.zst"))[0]).unlink()                            # a missing part
    expect_error("could not be read", wc.check_archives, cfg, store)
    shutil.rmtree(tmp)


def test_planner():
    tmp, cfg, store, items = fresh()
    GB = 1 << 30
    def fake(name, size, **k):
        it = wc.Item(f"x:{name}", "Folder", name, cfg.home, ["."], size); it.__dict__.update(k); return it
    stuff = [fake("big", 40 * GB), fake("mid", 20 * GB), fake("small", 5 * GB),
             fake("done", 10 * GB, state="archived"), fake("runtime", 90 * GB, movable=False),
             fake("bad", 30 * GB, state="archived", check_ok=0)]
    p = wc.plan_space(stuff, need=100 * GB, free=100 * GB, rate=2e6)
    assert p["enough"] and not p["steps"] and p["short"] == 0                                    # already enough
    p = wc.plan_space(stuff, need=115 * GB, free=100 * GB, rate=2e6)
    assert [s["item"].name for s in p["steps"]] == ["done", "small"], [s["item"].name for s in p["steps"]]
    assert p["steps"][0]["instant"] and p["steps"][0]["seconds"] == 0 and p["enough"]            # archived copy first, no transfer
    p = wc.plan_space(stuff, need=150 * GB, free=100 * GB, rate=2e6)
    assert [s["item"].name for s in p["steps"]] == ["done", "big"] and p["frees"] == 50 * GB     # "mid" was dropped as unnecessary
    assert abs(p["seconds"] - 40 * GB / 2e6) < 1
    p = wc.plan_space(stuff, need=300 * GB, free=100 * GB, rate=2e6)
    assert not p["enough"] and p["possible"] == 75 * GB                                          # runtime and failed copy never count
    assert wc.measured_rate(store) == 2e6
    shutil.rmtree(tmp)


def test_unplugged_drive_not_counted():
    # a real (non-sandbox) config: an empty folder where the drive should be must never count as connected
    with tempfile.TemporaryDirectory() as d:
        cfg = wc.Config(Path(d) / "home", Path(d) / "mnt", Path(d) / "data")
        (Path(d) / "mnt").mkdir()
        assert not wc.drive_status(cfg)["mounted"]
        cfg.save()
        assert wc.drive_status(cfg)["mounted"]  # store folder present -> connected
        assert json.loads((cfg.data / "config.json").read_text())["warehouse"] == str(cfg.warehouse)


def test_size_limit():
    with tempfile.TemporaryDirectory() as d:
        cfg = wc.Config(Path(d) / "home", Path(d) / "hdd", Path(d) / "data", sandbox=True, limit=10_000_000)
        cfg.save()
        (cfg.store_dir / "x").mkdir()
        (cfg.store_dir / "x/v1.tar.zst").write_bytes(b"\0" * 4_000_000)
        st = wc.drive_status(cfg)
        assert st["total"] == 10_000_000 and st["used"] == 4_000_000 and st["free"] == 6_000_000, st
        assert wc.Config(cfg.home, cfg.warehouse, cfg.data).limit == 0
        cfg.data.joinpath("config.json").write_text('{"warehouse": "%s", "limit_gb": 0.01}' % cfg.warehouse)
        os.environ.pop("WAREHOUSE_SANDBOX", None)
        old = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "LOCALAPPDATA")}
        os.environ.update(XDG_DATA_HOME=d, LOCALAPPDATA=d)               # Linux and Windows settings folders
        (Path(d) / "warehouse-manager").mkdir(); shutil.copy(cfg.data / "config.json", Path(d) / "warehouse-manager")
        try:
            assert wc.Config.default().limit == 10_000_000
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_launchers():
    tmp, cfg, store, _ = fresh()
    games = Path(tmp) / "Games"
    for n in ("Epic One", "GOG Two", "Lutris Native", "Lutris Wine"):
        (games / n).mkdir(parents=True)
        (games / n / "game.bin").write_bytes(os.urandom(5000))
    (games / "Lutris Wine/drive_c").mkdir()
    h = cfg.home / ".config/heroic"
    (h / "legendaryConfig/legendary").mkdir(parents=True); (h / "gog_store").mkdir()
    (h / "legendaryConfig/legendary/installed.json").write_text(json.dumps({"Epic1": {"title": "Epic One", "install_path": str(games / "Epic One")}}))
    (h / "gog_store/installed.json").write_text(json.dumps({"installed": [{"appName": "777", "install_path": str(games / "GOG Two")}]}))
    db = cfg.home / ".local/share/lutris/pga.db"; db.parent.mkdir(parents=True)
    con = sqlite3.connect(db); con.execute("CREATE TABLE games(slug, name, directory, installed)")
    con.executemany("INSERT INTO games VALUES(?,?,?,1)", [("ln", "Lutris Native", str(games / "Lutris Native")),
                                                           ("lw", "Lutris Wine", str(games / "Lutris Wine"))])
    con.commit(); con.close()
    items = {i.id: i for i in wc.detect(cfg, store)}
    assert items["heroic:Epic1"].name == "Epic One" and items["heroic:Epic1"].movable and items["heroic:Epic1"].size == 5000
    assert items["heroic:777"].name == "GOG Two" and items["lutris:ln"].movable
    assert not items["lutris:lw"].movable and "Wine prefix" in items["lutris:lw"].reason
    g = items["heroic:Epic1"]                                   # outside home: still archivable and removable
    wc.archive(cfg, store, g); wc.remove_original(cfg, store, g)
    assert "steam:111" in {i.id for i in wc.detect(cfg, store)}  # other games stay listed after an archive
    assert not (games / "Epic One").exists()
    wc.restore(cfg, store, {i.id: i for i in wc.detect(cfg, store)}["heroic:Epic1"])
    assert (games / "Epic One/game.bin").stat().st_size == 5000
    shutil.rmtree(tmp)


def test_pause_and_weekly_check():
    tmp, cfg, store, items = fresh()
    ctl = wc.Control(); ctl.pause.set()
    t = threading.Thread(target=wc.archive, args=(cfg, store, items["steam:111"], None, ctl)); t.start()
    import time as _t; _t.sleep(0.6)
    assert t.is_alive() and store.q("SELECT state FROM items WHERE id='steam:111'")[0][0] != "archived"   # held by the pause
    ctl.pause.clear(); t.join(30)
    assert store.q("SELECT state FROM items WHERE id='steam:111'")[0][0] == "archived"
    assert wc.due_for_check(store) is None                        # just archived: not due
    store.q("UPDATE items SET archived_at=0, checked_at=NULL WHERE id='steam:111'")
    assert wc.due_for_check(store) == "steam:111"
    wc.check_archives(cfg, store, only=["steam:111"])
    assert wc.due_for_check(store) is None
    shutil.rmtree(tmp)


if __name__ == "__main__":
    wc.running = lambda what: False        # the real Steam may be open on this PC; tests set this themselves
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok  ", name)
    print("all core checks passed")
