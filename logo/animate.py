"""Warehouse Manager intro: a dying hard drive flatlines, gets a jolt, morphs into the app, the real app archives
a game, and an end card with the real result. With synthesized sound.
-> logo-intro.mp4 (1920x1080) and logo-intro-vertical.mp4 (1080x1920), 60 fps, 16 s.
Run: python3 footage.py (once, for the app clip), then python3 animate.py   (needs rsvg-convert, ffmpeg, numpy)"""
import base64, math, os, subprocess, tempfile, wave, pathlib
import numpy as np

HERE = pathlib.Path(__file__).parent
FPS, DUR = 60, 16.0
RACK = ("M16 36 H48 V180 A8 8 0 0 0 56 188 H104 A8 8 0 0 0 112 180 V100 H144 V180 A8 8 0 0 0 152 188 "
        "H200 A8 8 0 0 0 208 180 V36 H240 V180 A40 40 0 0 1 200 220 H56 A40 40 0 0 1 16 180 Z")
CRATE = "M48 124 H112 V180 A8 8 0 0 1 104 188 H56 A8 8 0 0 1 48 180 Z"
RED, GREEN, BLUE, INK, GREY, LIGHT = "#ff453a", "#30d158", "#2f62d8", "#1d1d1f", "#86868b", "#f5f5f7"
FOOT = sorted((HERE / "footage").glob("f*.png"))
FOOT_B64 = [base64.b64encode(p.read_bytes()).decode() for p in FOOT]
T_FOOT, FOOT_FPS = 9.0, 19            # app clip starts at 9.0 s

def clamp(x): return max(0.0, min(1.0, x))
def seg(t, a, b): return clamp((t - a) / (b - a))
def out_expo(x): return 1 if x >= 1 else 1 - 2 ** (-10 * x)
def in_expo(x): return 0 if x <= 0 else 2 ** (10 * x - 10)
def in_out(x): return x * x * (3 - 2 * x)
def mix(a, b, x): return a + (b - a) * x
def bounce(x): return 1 if x >= 1 else 1 - math.exp(-4 * x) * abs(math.cos(x * x * 9))
def hexmix(a, b, x):
    ca, cb = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(mix(p, q, x)):02x}" for p, q in zip(ca, cb))

def ecg(beats, x0=560, x1=1360):
    d = f"M{x0} 0"
    for x, a in beats:
        d += f" L{x - 24} 0 L{x - 12} {-a * .25} L{x - 4} 0 L{x + 4} {-a} L{x + 14} {a * .55} L{x + 22} 0"
    return d + f" L{x1} 0"
DYING_BEATS = [(680, 110), (860, 60), (1040, 18)]
ALIVE_BEATS = [(640, 120), (780, 120), (920, 120), (1060, 120), (1200, 120)]
DYING, ALIVE = ecg(DYING_BEATS), ecg(ALIVE_BEATS)
def red_reveal(t): return out_expo(seg(t, 0.5, 2.3)) * 800
def green_reveal(t): return out_expo(seg(t, 2.9, 3.9)) * 800

def text(x, y, lines, size, fill, weight=600, op=1.0, dy=0.0, blur=0.0, mono=False, fid="", gap=1.18):
    if op <= 0.001:
        return ""
    lines = [lines] if isinstance(lines, str) else lines
    fam = "SF Mono, monospace" if mono else "SF Pro Display"
    f = f'filter="url(#{fid})"' if fid and blur > 0.02 else ""
    defs = f'<defs><filter id="{fid}"><feGaussianBlur stdDeviation="{blur * 10:.2f}"/></filter></defs>' if f else ""
    spans = "".join(f'<tspan x="{x}" y="{y + i * size * gap:.1f}">{s}</tspan>' for i, s in enumerate(lines))
    return (f'{defs}<g opacity="{op:.3f}" transform="translate(0 {dy:.2f})" {f}><text font-family="{fam}" font-size="{size}" '
            f'font-weight="{weight}" fill="{fill}" text-anchor="middle" letter-spacing="-0.5">{spans}</text></g>')

def icon(cx, cy, size, rise=1.0, crate=1.0, a_crate=1.0, sheen=0.0, shadow=True, uid="i"):
    sx = -260 + 780 * in_out(sheen)
    return f'''<defs><filter id="sh{uid}" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="28"/></filter>
 <clipPath id="tc{uid}"><rect width="256" height="256" rx="56"/></clipPath>
 <linearGradient id="gl{uid}" gradientUnits="userSpaceOnUse" x1="{sx}" y1="0" x2="{sx + 120}" y2="120">
  <stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".28"/>
  <stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
<g transform="translate({cx:.2f} {cy:.2f}) scale({size / 256:.4f}) translate(-128 -128)">
 {f'<rect x="20" y="44" width="216" height="216" rx="56" fill="{BLUE}" opacity=".35" filter="url(#sh{uid})"/>' if shadow else ''}
 <rect width="256" height="256" rx="56" fill="{BLUE}"/>
 <g clip-path="url(#tc{uid})">
  <g transform="translate(38.4 {38.4 + 40 * (1 - rise):.2f}) scale(0.7)" opacity="{rise:.3f}"><path fill="#fff" d="{RACK}"/></g>
  <g transform="translate(38.4 {38.4 - 150 * (1 - crate):.2f}) scale(0.7)" opacity="{a_crate:.3f}"><path fill="#f2b04a" d="{CRATE}"/></g>
  {f'<rect width="256" height="256" fill="url(#gl{uid})"/>' if 0 < sheen < 1 else ''}
 </g>
</g>'''

def frame(t, W, H, tall):
    out, cx = [], W / 2
    dy = H / 2 - 70                       # drive centre
    ex = cx - 960                         # x shift for the heartbeat line (drawn for a 1920 canvas)
    m = in_out(seg(t, 3.95, 4.75))        # drive -> app tile morph
    bg = hexmix("#000000", LIGHT, in_out(seg(t, 4.2, 5.0)))
    out.append(f'<rect width="{W}" height="{H}" fill="{bg}"/>')

    # ---------------- act 1-2: dying drive, jolt, revived, morph into the tile
    p1, p2 = in_out(seg(t, 8.2, 9.0)), in_out(seg(t, 12.5, 13.3))   # camera pans: both scenes move together
    if t < 9.0:
        a_in = out_expo(seg(t, 0.0, 0.8))
        alive = seg(t, 2.85, 3.0)
        jolt = seg(t, 2.8, 3.25)
        shake = 0 if jolt in (0, 1) else 18 * math.exp(-6 * jolt) * math.sin(jolt * 40)
        # scene exit: everything on the light stage slides LEFT (the film's current)
        exit_x = -W * p1
        size = 360
        tile_y = dy - 80 * in_out(seg(t, 6.0, 6.8))
        bw, bh, rx = mix(300, size, m), mix(400, size, m), mix(30, size * 56 / 256, m)
        by = mix(dy, tile_y, m) if t < 6 else tile_y
        settle = seg(t, 4.75, 5.5)
        pop = 1 + (0.05 * math.exp(-5 * settle) * math.sin(settle * 14) if 0 < settle < 1 else 0)
        fill = hexmix("#24272c", BLUE, m)
        inner = (1 - in_out(seg(t, 3.95, 4.45))) * a_in
        led = hexmix(RED, GREEN, alive)
        out.append(f'<g transform="translate({cx + shake + exit_x:.2f} {by:.2f}) scale({mix(0.96, 1, a_in) * pop:.4f})" opacity="{a_in:.3f}">')
        if m >= 1:                         # the morph has finished: from here on it IS the app icon
            r = out_expo(seg(t, 5.0, 5.8))
            c = bounce(seg(t, 5.6, 6.45))
            out.append(icon(0, 0, size, r, c, out_expo(seg(t, 5.6, 5.9)), uid="a"))
        else:
            out.append(f'<rect x="{-bw / 2:.2f}" y="{-bh / 2:.2f}" width="{bw:.2f}" height="{bh:.2f}" rx="{rx:.2f}" fill="{fill}" '
                       f'stroke="#3a3e46" stroke-opacity="{1 - m:.3f}" stroke-width="3"/>')
            if inner > 0:
                out.append(f'''<g opacity="{inner:.3f}"><circle cx="0" cy="-40" r="118" fill="#3d424a"/><circle cx="0" cy="-40" r="84" fill="#353940"/>
 <circle cx="0" cy="-40" r="22" fill="#5a606a"/><path d="M110 100 L28 -12" stroke="#8a919c" stroke-width="18" stroke-linecap="round"/>
 <circle cx="110" cy="100" r="22" fill="#5a606a"/><circle cx="-110" cy="160" r="9" fill="{led}"/>
 {f'<circle cx="-110" cy="160" r="26" fill="{led}" opacity="{0.35 * (1 - jolt):.3f}"/>' if 0 < jolt < 1 else ''}</g>''')
        out.append("</g>")
        # heartbeat line: dying (red), revived (green); the green line then pulls in to the drive's centre
        ly = dy + 320
        rd, gd = red_reveal(t), green_reveal(t)
        if t < 3.0:
            out.append(f'<clipPath id="cr"><rect x="{560 + ex}" y="{ly - 160}" width="{rd:.1f}" height="320"/></clipPath>')
            out.append(f'<g clip-path="url(#cr)" opacity="{(1 - alive) * a_in:.3f}"><path transform="translate({ex} {ly})" d="{DYING}" '
                       f'fill="none" stroke="{RED}" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/></g>')
        pull = in_out(seg(t, 3.9, 4.6))
        if gd > 0 and pull < 1:
            out.append(f'<clipPath id="cg"><rect x="{560 + ex}" y="{ly - 160}" width="{gd:.1f}" height="320"/></clipPath>')
            out.append(f'<g transform="translate({cx:.1f} {mix(ly, dy, pull):.1f}) scale({1 - pull:.4f} {1 - 0.6 * pull:.4f}) translate({-cx:.1f} {-ly:.1f})" '
                       f'opacity="{1 - pull:.3f}"><g clip-path="url(#cg)"><path transform="translate({ex} {ly})" d="{ALIVE}" fill="none" '
                       f'stroke="{GREEN}" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/></g></g>')
        # captions above the drive
        cy0 = dy - (380 if tall else 320)
        c1 = out_expo(seg(t, 0.4, 1.1)) * (1 - seg(t, 2.6, 2.85))
        out.append(text(cx, cy0, "Your hard drive is dying.", 64, LIGHT, 700, c1, 16 * (1 - c1)))
        c1b = out_expo(seg(t, 1.6, 2.1)) * (1 - seg(t, 2.6, 2.85))
        out.append(text(cx, cy0 + 55, "S.M.A.R.T. STATUS: FAILED", 28, RED, 500, c1b, mono=True))
        c2 = out_expo(seg(t, 3.0, 3.6)) * (1 - seg(t, 3.9, 4.25))
        l2 = ["Warehouse Manager", "brings it partly back."] if tall else "Warehouse Manager brings it partly back."
        out.append(text(cx, cy0 - (60 if tall else 0), l2, 64, LIGHT, 700, c2, 16 * (1 - c2)))
        out.append(text(cx, cy0 + 55 + (20 if tall else 0), "Not a repair. A second life.", 30, GREEN, 500, c2))
        fl = seg(t, 2.8, 3.05)
        if 0 < fl < 1:
            out.append(f'<rect width="{W}" height="{H}" fill="#fff" opacity="{0.75 * (1 - fl):.3f}"/>')
        # title block under the icon
        ty = tile_y + 250
        for i, (yo, s, size_, fill_, w_, start) in enumerate([
                (0, "Warehouse Manager", 80, INK, 700, 6.3),
                (65, "Half-dead hard drives, back to work.", 38, INK, 500, 6.6)]):
            k = out_expo(seg(t, start, start + 0.9))
            out.append(f'<g transform="translate({exit_x:.1f} 0)">' + text(cx, ty + yo, s, size_, fill_, w_, k, 24 * (1 - k), 1 - k, fid=f"b{i}") + "</g>")

    # ---------------- act 3: the real app (enters from the right, leaves to the left)
    if 8.2 <= t < 13.3:
        x_off = W * (1 - p1) - W * p2
        ww = (W - 80) if tall else 1240
        wh = ww * 800 / 1280
        wx, wy = cx - ww / 2 + x_off, H / 2 - wh / 2 + (40 if tall else 50)
        fi = 0 if t < T_FOOT else min(len(FOOT_B64) - 1, int((t - T_FOOT) * FOOT_FPS))
        cap = ["Archive a game.", "Every byte is read back and checked."] if tall else "Archive a game. Every byte is read back and checked."
        cyc = wy - (150 if tall else 70)
        out.append(f'<g transform="translate({x_off:.1f} 0)">' + text(cx, cyc, cap, 44 if tall else 46, INK, 700) + "</g>")
        out.append(f'''<defs><filter id="ws" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="30"/></filter>
 <clipPath id="wc"><rect x="{wx:.1f}" y="{wy:.1f}" width="{ww:.1f}" height="{wh:.1f}" rx="16"/></clipPath></defs>
<rect x="{wx + 20:.1f}" y="{wy + 40:.1f}" width="{ww - 40:.1f}" height="{wh - 20:.1f}" rx="16" fill="#000" opacity=".28" filter="url(#ws)"/>
<image clip-path="url(#wc)" x="{wx:.1f}" y="{wy:.1f}" width="{ww:.1f}" height="{wh:.1f}" href="data:image/png;base64,{FOOT_B64[fi]}"/>''')
        out.append(f'<g transform="translate({x_off:.1f} 0)">' + text(cx, wy + wh + 50, "The real app · demo library", 24, GREY, 500) + "</g>")

    # ---------------- end card: the real result
    if t >= 12.5:
        xo = W * (1 - p2)
        base = H / 2 - (140 if tall else 100)
        out.append(f'<g transform="translate({xo:.1f} 0)">')
        out.append(icon(cx, base - 200, 170, sheen=seg(t, 14.2, 15.2), uid="e"))
        out.append(text(cx, base - 30, "Warehouse Manager", 64, INK, 700))
        line = ["Tested on a 4 TB drive", "that failed S.M.A.R.T."] if tall else "Tested on a 4 TB drive that failed S.M.A.R.T."
        out.append(text(cx, base + 50, line, 34, GREY, 500))
        bx = base + (190 if tall else 160)
        out.append(text(cx, bx, "1.5 TB back in use.", 88 if tall else 96, BLUE, 700))
        k2 = out_expo(seg(t, 13.8, 14.5))
        out.append(text(cx, bx + 75, "Not a repair. Slow, but every file is checked.", 26 if tall else 28, GREY, 400, k2, 12 * (1 - k2)))
        out.append(text(cx, bx + 120, "Free and open source · Linux", 26 if tall else 28, INK, 600, k2, 12 * (1 - k2)))
        out.append("</g>")
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">' + "\n".join(out) + "</svg>"

# ---------------------------------------------------------------- sound
SR = 48000
def sound(path):
    n = int(DUR * SR); a = np.zeros(n); rng = np.random.default_rng(7)
    def add(t0, sig):
        i = int(t0 * SR); sig = sig[: max(0, n - i)]; a[i:i + len(sig)] += sig
    def tone(f, d, v, attack=0.004, decay=None):
        tt = np.arange(int(d * SR)) / SR
        env = np.minimum(1, tt / attack) * (np.exp(-tt / decay) if decay else np.minimum(1, (d - tt) / 0.01))
        return v * env * np.sin(2 * np.pi * f * tt)
    def noise(d, v, smooth):
        x = np.convolve(rng.standard_normal(int(d * SR)), np.ones(smooth) / smooth, "same")
        return v * x / (np.abs(x).max() + 1e-9) * np.sin(np.linspace(0, np.pi, len(x)))
    def when(reveal, x, a0, a1):        # time the heartbeat reveal reaches x
        for t in np.arange(a0, a1, 1 / 600):
            if reveal(t) >= x - 560:
                return t
    for (x, amp), v in zip(DYING_BEATS, (0.35, 0.24, 0.12)):
        add(when(red_reveal, x, 0.5, 2.4), tone(988, 0.11, v))
    t_flat = when(red_reveal, 1100, 0.5, 2.4)
    add(t_flat, tone(988, 2.8 - t_flat, 0.07, attack=0.3))                          # flatline
    add(2.8, tone(55, 0.6, 0.9, decay=0.18) + np.pad(noise(0.09, 0.5, 4), (0, int(0.51 * SR))))   # jolt
    for x, _ in ALIVE_BEATS:
        add(when(green_reveal, x, 2.9, 4.0), tone(988, 0.1, 0.3))
    add(3.95, noise(0.9, 0.22, 60))                                                  # morph whoosh
    for k in range(4):                                                               # crate bounces
        x = math.sqrt((math.pi / 2 + k * math.pi) / 9)
        if x < 1:
            add(5.6 + 0.85 * x, tone(180, 0.12, 0.5, decay=0.03) * math.exp(-4 * x))
    for f in (523.25, 659.25, 783.99):                                               # title chime
        add(6.6, tone(f, 3.0, 0.09, attack=0.03, decay=0.9))
    add(8.2, noise(0.6, 0.14, 40)); add(12.5, noise(0.6, 0.14, 40))                   # scene swooshes
    add(T_FOOT + len(FOOT) / FOOT_FPS - 1.4, tone(1318.5, 0.5, 0.08, decay=0.12))    # "verified" tick in the app clip
    for f in (392.0, 523.25, 659.25, 1046.5):                                         # end chime
        add(13.4, tone(f, 2.6, 0.07, attack=0.02, decay=1.0))
    tt = np.arange(n) / SR                                                            # soft pad under the light scenes
    pad = sum(np.sin(2 * np.pi * f * tt) for f in (130.81, 196.0, 261.63)) * 0.025
    a += pad * np.clip((tt - 4.6) / 1.2, 0, 1) * np.clip((DUR - tt) / 1.5, 0, 1)
    a = np.tanh(a * 1.2) / np.tanh(1.2) * 0.9
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((a * 32767).astype(np.int16).tobytes())

def render(W, H, out, wav):
    tall = H > W
    with tempfile.TemporaryDirectory() as d:
        procs = []
        for i in range(int(DUR * FPS)):
            svg = f"{d}/f{i:04d}.svg"
            pathlib.Path(svg).write_text(frame(i / FPS, W, H, tall))
            procs.append(subprocess.Popen(["rsvg-convert", "-o", f"{d}/f{i:04d}.png", svg]))
            if len(procs) >= os.cpu_count():
                assert procs.pop(0).wait() == 0
        for p in procs:
            assert p.wait() == 0
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", f"{d}/f%04d.png", "-i", str(wav),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", "-c:a", "aac", "-b:a", "192k",
                        "-shortest", "-movflags", "+faststart", str(out)], check=True)
    print("wrote", out)

if __name__ == "__main__":
    assert FOOT, "run footage.py first"
    with tempfile.TemporaryDirectory() as d:
        wav = pathlib.Path(d) / "sound.wav"
        sound(wav)
        render(1920, 1080, HERE / "logo-intro.mp4", wav)
        render(1080, 1920, HERE / "logo-intro-vertical.mp4", wav)
