"""Screenshots of the real app without touching the live database: works on a snapshot copy of it.
Run: python3 shot.py main.png [planner.png]"""
import os, sqlite3, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import warehouse_core as wc, warehouse_manager as wm
real = wc.Config.default()
tmp = Path(tempfile.mkdtemp(prefix="wh-shot-"))
if (real.data / "warehouse.db").exists():
    src = sqlite3.connect(f"file:{real.data / 'warehouse.db'}?mode=ro", uri=True); dst = sqlite3.connect(tmp / "warehouse.db")
    src.backup(dst); src.close(); dst.close()
cfg = wc.Config(real.home, real.warehouse, tmp)
app = wm.make_app(); win = wm.Window(cfg); win.show()
t = time.monotonic()
while win.scan and time.monotonic() - t < 60: app.processEvents(); time.sleep(0.02)
for i in range(win.tree.topLevelItemCount()):
    if "Isaac" in win.tree.topLevelItem(i).text(0): win.tree.setCurrentItem(win.tree.topLevelItem(i))
app.processEvents(); win.grab().save(sys.argv[1]); print("saved", sys.argv[1])
if len(sys.argv) > 2:
    d = wm.Planner(win); d.show(); app.processEvents(); d.grab().save(sys.argv[2]); print("saved", sys.argv[2])
    p, free = win.plan(135)
    print("plan for 135 GB:", "enough" if p["enough"] else "NOT enough", "| free", wc.fmt(free), "| short", wc.fmt(p["short"]), "| frees", wc.fmt(p["frees"]),
          "| possible", wc.fmt(p["possible"]), "| time", wc.fmt_time(p["seconds"]), "| rate", wc.fmt(wc.measured_rate(win.store)) + "/s")
    for s in p["steps"]: print("   ", "instant" if s["instant"] else "archive", wc.fmt(s["item"].size), s["item"].name)
    d.close()
