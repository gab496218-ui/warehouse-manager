"""Longer sandbox recording of the real app for the presentation: search, archive, pause, resume, recover.
Frames + their timestamps -> footage-long/ (frame index chosen by time when rendering, so playback is real speed).
Run: python3 footage_long.py"""
import json, os, shutil, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import warehouse_core as wc, warehouse_manager as wm
from test_core import MAN

OUT = Path(__file__).with_name("footage-long")
shutil.rmtree(OUT, ignore_errors=True); OUT.mkdir()
tmp = Path(tempfile.mkdtemp(prefix="demo-"))
cfg = wc.Config(tmp / "home", tmp / "hdd", tmp / "data", sandbox=True, volume_bytes=48 << 20, sync_bytes=4 << 20)
sa = cfg.home / ".local/share/Steam/steamapps"
for appid, name, mb in [(101, "Starfall Racers", 160), (102, "Hollow Depths", 25), (103, "Pixel Farm Story", 12),
                        (104, "Iron Tide Tactics", 18), (105, "Neon Alley", 30)]:
    g = sa / "common" / name
    g.mkdir(parents=True)
    (g / "data.pak").write_bytes(os.urandom(mb << 20))
    (sa / f"appmanifest_{appid}.acf").write_text(MAN % (appid, name, name, mb << 20))
cfg.warehouse.mkdir()
wc.running = lambda what: False
app = wm.make_app(); win = wm.Window(cfg); win.resize(1280, 800); win.show()
win.ask = lambda *a, **k: True
win.tell = lambda *a, **k: None
times, t0 = [], None
def grab():
    global t0
    t0 = t0 or time.monotonic()
    win.grab().save(str(OUT / f"f{len(times):04d}.png")); times.append(time.monotonic() - t0)
def run(sec, until=None):
    t = time.monotonic()
    while time.monotonic() - t < sec or (until and not until()):
        app.processEvents(); time.sleep(1 / 30); grab()
        assert time.monotonic() - t < 180
while win.scan: app.processEvents(); time.sleep(0.02)
run(1.2)
for i in range(1, 5):                      # type a search
    win.search.setText("star"[:i]); run(0.22)
run(0.8)
win.select("steam:101"); run(1.0)
win.search.setText(""); win.select("steam:101"); run(0.6)
win.do_archive()
run(0.1, lambda: win.job is None or win.t_bar.value() > 350)
if win.job:
    win.toggle_pause(); run(1.6); win.toggle_pause()
run(0.2, lambda: not win.job)
win.select("steam:101"); run(1.5)
win.seg.button(2).click(); run(1.3)          # "In warehouse" tab
win.seg.button(0).click(); win.select("steam:101"); run(0.6)
win.do_recover(); run(0.2, lambda: not win.job)
win.select("steam:101"); run(1.8)
(OUT / "times.json").write_text(json.dumps(times))
shutil.rmtree(tmp)
print("frames", len(times), "seconds", round(times[-1], 1))
