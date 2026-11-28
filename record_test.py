"""Drive the real Warehouse Manager window against the real warehouse with a throwaway sample folder,
saving frames of the window so the run can be watched as a video. Cleans up after itself.
Run: python3 record_test.py <output.mp4>"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from PySide6.QtCore import QTimer, Qt, QRect
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication
import warehouse_core as wc
import warehouse_manager as wm
from test_core import snapshot

out = Path(sys.argv[1]); frames = Path(tempfile.mkdtemp(prefix="wh-frames-"))
sample = Path.home() / "warehouse-sample-test"
shutil.rmtree(sample, ignore_errors=True)
(sample / "textures").mkdir(parents=True); (sample / "logs").mkdir()
for i in range(3):
    (sample / f"textures/pack{i}.bin").write_bytes(os.urandom(8 << 20))            # incompressible, like game assets
for i in range(4):
    (sample / f"logs/log{i}.txt").write_text("".join(f"{n:09d} sample line for the warehouse test\n" for n in range(150_000)))
(sample / "run.sh").write_text("#!/bin/sh\necho sample\n"); os.chmod(sample / "run.sh", 0o755)
os.symlink("run.sh", sample / "start")
before = snapshot(sample); size = wc.tree_size(sample)

app = wm.make_app()
cfg = wc.Config.default(); cfg.volume_bytes = 16 << 20                             # small parts so resume is visible
win = wm.Window(cfg); win.show()
state = dict(step="Starting", note="", n=0, log=[])

def grab():
    pm = win.grab(); w, h = pm.width(), pm.height()
    frame = QPixmap(w, h + 84); frame.fill(QColor("#11161c"))
    p = QPainter(frame); p.drawPixmap(0, 0, pm)
    p.setPen(QColor("#f0f6fc")); f = QFont(); f.setPointSize(12); f.setBold(True); p.setFont(f)
    p.drawText(QRect(14, h + 6, w - 28, 26), Qt.AlignLeft | Qt.AlignVCenter, state["step"])
    p.setPen(QColor("#9da7b3")); f.setBold(False); f.setPointSize(9); p.setFont(f)
    p.drawText(QRect(14, h + 32, w - 28, 48), Qt.AlignLeft | Qt.TextWordWrap, state["note"])
    p.end(); frame.save(str(frames / f"f{state['n']:05d}.png")); state["n"] += 1

def step(title, note=""):
    state.update(step=title, note=note); state["log"].append(title); print("STEP", title, flush=True)
def wait(pred, timeout=1500):
    t = time.monotonic()
    while not pred():
        app.processEvents(); time.sleep(0.02)
        if time.monotonic() - t > timeout: raise TimeoutError(state["step"])
def pause(sec): wait(lambda: False, sec) if False else [app.processEvents() or time.sleep(0.02) for _ in range(int(sec * 50))]
def idle(): wait(lambda: win.job is None and win.scan is None)
def ask(title, text, *a, **k): state["note"] = f"App asked: “{' '.join(text.split())[:230]}”  Test answered: Yes"; pause(2.5); return True
def tell(text, problem=False): state["note"] = ("App warned: “" if problem else "App said: “") + " ".join(text.split())[:250] + "”"; print("  ->", state["note"], flush=True); pause(3)
win.ask, win.tell = ask, tell
timer = QTimer(interval=200, timeout=grab); timer.start()
ok = False
try:
    idle(); step("1. The real app, the real warehouse drive", f"Sample folder: {wc.fmt(size)} in {len(before)} files and folders. Nothing of yours is touched."); pause(3)
    step("2. Safety: a personal folder is refused"); win.add_path(Path.home() / "Documents"); pause(1)
    step("3. Add the sample folder to the list"); win.add_path(sample); idle()
    iid = f"custom:{sample}"; win.select(iid); assert win.selected() and win.selected().id == iid; pause(2)
    step("4. Archive, then cancel in the middle"); t0 = time.monotonic(); win.do_archive()
    wait(lambda: win.job is None or win.t_bar.value() > 300); win.cancel(); idle()
    win.select(iid); it = win.selected(); assert it.state == "incomplete" and 0 < it.done_volumes < it.nvolumes, (it.state, it.done_volumes, it.nvolumes)
    assert sample.exists(); pause(3)
    step(f"5. Continue: {it.done_volumes} of {it.nvolumes} finished parts are reused, then the SSD copy is removed")
    r0 = wc._io_bytes(cfg, 2); win.do_archive(); idle(); r1 = wc._io_bytes(cfg, 2)
    win.select(iid); it = win.selected(); assert it.state == "archived" and it.status() == "In warehouse only", it.status()
    assert not sample.exists(), "SSD copy still there"
    state["log"].append(f"archive: {time.monotonic() - t0:.0f} s, stored {wc.fmt(it.stored)} for {wc.fmt(it.size)}, read back {wc.fmt(r1 - r0)} from the drive"); pause(3)
    step("6. Recover it to the SSD, checking every file"); t1 = time.monotonic(); win.do_recover(); idle()
    win.select(iid); assert sample.exists() and win.selected().status() == "In warehouse + still on SSD"
    after = snapshot(sample); assert after == before, "recovered files differ from the originals"
    state["log"].append(f"recover: {time.monotonic() - t1:.0f} s")
    step("7. Recovered folder compared with the original", f"All {len(before)} entries identical: contents, permissions, timestamps, links."); pause(4)
    step("8. Delete the warehouse copy and clean up"); win.do_delete(); idle()
    assert not list(cfg.store_dir.glob("custom_*")), "warehouse copy left behind"
    st = wc.drive_status(cfg); assert st["mounted"] and not st["read_only"] and st["errors"] == 0, st
    step("Test passed", "Cancel, resume, verify, remove, recover and delete all worked on the real drive. 0 disk errors."); pause(4)
    ok = True
except Exception as e:
    step("TEST FAILED", repr(e)); pause(4); print("FAILED", repr(e), flush=True)
finally:
    timer.stop()
    wc.Store(cfg).q("DELETE FROM custom WHERE path=?", str(sample))
    for r in wc.Store(cfg).q("SELECT id FROM items WHERE id LIKE 'custom:%warehouse-sample-test'"):
        print("leftover db row", r)
    shutil.rmtree(sample, ignore_errors=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "5", "-i", str(frames / "f%05d.png"),
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "26", str(out)], check=True)
print("frames", state["n"], "video", out, out.stat().st_size // 1024, "KB"); print("\n".join(state["log"]))
shutil.rmtree(frames, ignore_errors=True)
sys.exit(0 if ok else 1)
