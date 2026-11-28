"""Drive the real window in a sandbox (fake home, fake HDD, no display needed). Run: python3 test_gui.py [screenshot.png]"""
import os, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import warehouse_core as wc, warehouse_manager as wm
from test_core import make_samples, snapshot

tmp = Path(tempfile.mkdtemp(prefix="wh-gui-"))
cfg = wc.Config(tmp / "home", tmp / "hdd", tmp / "data", sandbox=True, volume_bytes=256 << 10, sync_bytes=64 << 10)
cfg.home.mkdir(); cfg.warehouse.mkdir(); make_samples(cfg.home)
wc.running = lambda what: False
app = wm.make_app(); win = wm.Window(cfg); win.show()
asked = []
win.ask = lambda title, text, *a, **k: asked.append(title) or True
win.tell = lambda text, problem=False: asked.append(("PROBLEM " if problem else "") + text[:60])
def idle():
    t = time.monotonic()
    while win.job or win.scan:
        app.processEvents(); time.sleep(0.01); assert time.monotonic() - t < 60
idle()
game = cfg.home / ".local/share/Steam/steamapps/common/Sample Game"; before = snapshot(game)
assert not win.b_reconnect.isVisible(), "reconnect button shown while the drive is fine"
win.select("steam:222"); assert not win.b_archive.isEnabled() and "can't be moved" in win.detail.text()      # Proton
win.select("steam:111"); assert win.b_archive.isEnabled() and not win.b_recover.isEnabled()
win.do_archive(); idle()                         # archive, then the follow-up question removes the SSD copy
win.select("steam:111"); assert win.selected().status() == "In warehouse only" and not game.exists(), win.selected().status()
assert win.b_recover.isEnabled() and not win.b_archive.isEnabled() and win.s_items.text() == "1"
win.seg.button(2).click(); app.processEvents()
shown = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount()) if not win.tree.topLevelItem(i).isHidden()]
assert shown == ["Sample Game"], shown           # "In warehouse" tab
win.seg.button(0).click(); win.search.setText("unity"); app.processEvents()
shown = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount()) if not win.tree.topLevelItem(i).isHidden()]
assert shown == ["Unity 6000.0.1f1"], shown      # search
win.search.setText("")
# check the warehouse: intact, then with a flipped byte
asked.clear(); win.do_check(); idle()
assert any("All 1 item(s)" in a for a in asked if isinstance(a, str)), asked
win.select("steam:111"); assert "last checked" in win.detail.text() and "intact" in win.detail.text(), win.detail.text()
vol = sorted(cfg.store_dir.glob("steam_111-*/vol-0000.tar.zst"))[0]; good = vol.read_bytes()
data = bytearray(good); data[len(data) // 2] ^= 0xFF; vol.write_bytes(data)
asked.clear(); win.do_check(); idle()
assert any(a.startswith("PROBLEM 1 of 1 item(s) failed") for a in asked if isinstance(a, str)), asked
win.select("steam:111"); assert win.selected().status() == "Failed last check" and "failed its check" in win.detail.text()
vol.write_bytes(good); asked.clear(); win.do_check(); idle()
win.select("steam:111"); assert win.selected().status() == "In warehouse only"
# planner: asks for a little more than is free, so something has to move; and the dialog builds
free = wc.shutil.disk_usage(cfg.home).free
p, _ = win.plan((free + 250_000) / (1 << 30))
assert p["enough"] and len(p["steps"]) == 1 and p["steps"][0]["item"].size >= 250_000, [(s["item"].name, s["item"].size) for s in p["steps"]]
p, _ = win.plan((free + 10 * (1 << 30)) / (1 << 30)); assert not p["enough"]
d = wm.Planner(win); d.spin.setValue(4000); app.processEvents()
assert "Not enough" in d.verdict.text() and d.go.text().startswith("Archive "), (d.verdict.text(), d.go.text())
d.close()
if len(sys.argv) > 1: win.grab().save(sys.argv[1])
win.do_recover(); idle()
assert snapshot(game) == before
win.select("steam:111"); assert win.selected().status() == "In warehouse + still on SSD"
assert not any(a.startswith("PROBLEM") for a in asked if isinstance(a, str)), asked
# pause / resume during a transfer
win.select("unity:6000.0.1f1"); win.do_archive()
win.toggle_pause(); assert win.b_pause.text() == "Resume" and "Paused" in win.t_info.text()
t0 = time.monotonic()
while time.monotonic() - t0 < 0.5: app.processEvents(); time.sleep(0.01)
assert win.job is not None, "finished while paused"
win.toggle_pause(); idle(); assert win.b_pause.text() == "Pause" and not win.b_pause.isEnabled()
win.select("unity:6000.0.1f1"); assert win.selected().state == "archived"
# weekly check runs by itself for the item checked longest ago
win.store.q("UPDATE items SET checked_at=1 WHERE id='steam:111'"); win.last_auto = 0
win.auto_check(True); assert win.job is not None and "Weekly check of Sample Game" in win.t_label.text(); idle()
assert win.store.q("SELECT checked_at > 1, check_ok FROM items WHERE id='steam:111'")[0] == (1, 1)
assert any("Weekly check: Sample Game" in a for a in asked if isinstance(a, str)), asked
win.auto_check(True); assert win.job is None                                # at most once an hour
print("gui checks passed:", len(asked), "dialogs answered")
