"""Record the real Warehouse Manager window archiving a game, in a sandbox (fake home + fake drive folder),
as PNG frames for the intro video. Never touches the real drive or database.
Run: python3 footage.py   -> footage/f0000.png ... (30 fps)"""
import os, shutil, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import warehouse_core as wc, warehouse_manager as wm
from test_core import MAN

OUT = Path(__file__).with_name("footage")
shutil.rmtree(OUT, ignore_errors=True); OUT.mkdir()
tmp = Path(tempfile.mkdtemp(prefix="demo-"))
cfg = wc.Config(tmp / "home", tmp / "hdd", tmp / "data", sandbox=True, volume_bytes=24 << 20, sync_bytes=4 << 20)
sa = cfg.home / ".local/share/Steam/steamapps"
for appid, name, mb in [(101, "Starfall Racers", 60), (102, "Hollow Depths", 25), (103, "Pixel Farm Story", 12),
                        (104, "Iron Tide Tactics", 18)]:
    g = sa / "common" / name
    g.mkdir(parents=True)
    (g / "data.pak").write_bytes(os.urandom(mb << 20))                     # incompressible, like real game data
    (sa / f"appmanifest_{appid}.acf").write_text(MAN % (appid, name, name, mb << 20))
cfg.warehouse.mkdir()
wc.running = lambda what: False

app = wm.make_app(); win = wm.Window(cfg); win.resize(1280, 800); win.show()
win.ask = lambda *a, **k: True
win.tell = lambda *a, **k: None
n = 0
def grab():
    global n
    win.grab().save(str(OUT / f"f{n:04d}.png")); n += 1
def run(sec, until=None):
    t = time.monotonic()
    while time.monotonic() - t < sec or (until and not until()):
        app.processEvents(); time.sleep(1 / 30); grab()
        assert time.monotonic() - t < 120
while win.scan: app.processEvents(); time.sleep(0.02)      # list loaded before recording starts
win.select("steam:101"); run(0.8)
win.do_archive(); run(0.5, lambda: not win.job)
win.select("steam:101"); run(1.5)
assert win.selected().status() == "In warehouse only", win.selected().status()
shutil.rmtree(tmp)
print("frames", n)
