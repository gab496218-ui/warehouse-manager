"""2-minute presentation film: the dying-drive intro from animate.py, then keynote-style slides, then the result.
-> warehouse-manager-presentation.mp4 (1920x1080, 60 fps, 120 s, with sound).
Run: python3 footage.py && python3 footage_long.py && python3 presentation.py   (needs rsvg-convert, ffmpeg, numpy)"""
import base64, json, math, os, subprocess, tempfile, wave, pathlib
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import animate as A
from animate import seg, out_expo, in_out, mix, text, icon, INK, GREY, LIGHT, BLUE, GREEN, RED

W, H, FPS = 1920, 1080, 60
OUT = A.HERE / "warehouse-manager-presentation.mp4"
TR = 0.8                                     # slide-to-slide camera pan
AMBER = "#f2b04a"
FL = A.HERE / "footage-long"
FL_TIMES = json.loads((FL / "times.json").read_text())
FL_B64 = [base64.b64encode((FL / f"f{i:04d}.png").read_bytes()).decode() for i in range(len(FL_TIMES))]
TICKS = []                                   # (absolute time, kind) for the sound track, filled while slides are built

def ent(lt, start, dur=0.7):
    """Entry progress for an element appearing at local time `start`."""
    return out_expo(seg(lt, start, start + dur))

def head(lt, kicker, title, y=250, sub=None):
    k1, k2 = ent(lt, -0.3), ent(lt, -0.15)
    s = text(W / 2, y - 80, kicker, 26, BLUE, 700, k1, 20 * (1 - k1))
    s += text(W / 2, y, title, 76, INK, 700, k2, 24 * (1 - k2))
    if sub:
        k3 = ent(lt, sub[1])
        s += text(W / 2, sub[2] if len(sub) > 2 else 900, sub[0], 34, GREY, 500, k3, 16 * (1 - k3))
    return s

def card(x, y, w, h, op, fill="#ffffff", rx=28, dy=0.0):
    return (f'<g opacity="{op:.3f}" transform="translate(0 {dy:.1f})"><rect x="{x + 6}" y="{y + 16}" width="{w - 12}" height="{h}" rx="{rx}" '
            f'fill="#000" opacity=".06"/><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"/></g>')

def check(cx, cy, r, op, color=GREEN):
    return (f'<g opacity="{op:.3f}"><circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}"/><path d="M{cx - r * .45} {cy + r * .02} '
            f'L{cx - r * .12} {cy + r * .35} L{cx + r * .48} {cy - r * .32}" fill="none" stroke="#fff" stroke-width="{r * .22:.1f}" '
            f'stroke-linecap="round" stroke-linejoin="round"/></g>')

def cross(cx, cy, r, op):
    d = r * .32
    return (f'<g opacity="{op:.3f}"><circle cx="{cx}" cy="{cy}" r="{r}" fill="{RED}"/><path d="M{cx - d} {cy - d} L{cx + d} {cy + d} '
            f'M{cx + d} {cy - d} L{cx - d} {cy + d}" stroke="#fff" stroke-width="{r * .22:.1f}" stroke-linecap="round"/></g>')

def ltext(x, y, s, size, fill, weight=600, op=1.0):
    return (f'<text x="{x}" y="{y}" font-family="SF Pro Display" font-size="{size}" font-weight="{weight}" fill="{fill}" '
            f'opacity="{op:.3f}" letter-spacing="-0.3">{s}</text>')

# ---------------------------------------------------------------- slides: f(lt) -> svg, with tick times (local)

def s_problem(lt):
    out = head(lt, "THE PROBLEM", "Your SSD is full.",
               sub=("And the big old hard drive? It failed S.M.A.R.T. and freezes every few minutes.", 6.0, 880))
    x0, y0, bw, bh = 360, 470, 1200, 96
    k = ent(lt, 0.6, 1.0)
    out += card(x0 - 16, y0 - 16, bw + 32, bh + 32, k, rx=30)
    used = in_out(seg(lt, 0.9, 2.6)) * 0.77
    out += f'<rect x="{x0}" y="{y0}" width="{bw * used:.1f}" height="{bh}" rx="18" fill="{INK}" opacity="{k:.3f}"/>'
    out += f'<rect x="{x0 + bw * 0.24}" y="{y0}" width="{max(0, bw * (used - 0.24)):.1f}" height="{bh}" fill="{BLUE}" opacity="{k * (used > .24):.3f}"/>'
    lab = ent(lt, 2.4)
    out += text(x0 + bw * .12, y0 + 60, "System", 30, "#fff", 600, lab)
    out += text(x0 + bw * .5, y0 + 60, "Games", 30, "#fff", 600, lab)
    out += text(x0 + bw * .885, y0 + 60, "57 GB free", 30, INK, 600, lab)
    out += text(W / 2, y0 + bh + 70, "250 GB SSD", 28, GREY, 500, lab)
    # a new game tries to fit and bounces off
    g = seg(lt, 3.4, 4.4)
    if g > 0:
        gx = mix(W + 100, x0 + bw * 0.77, out_expo(g))
        hit = seg(lt, 4.3, 4.9)
        shake = 14 * math.exp(-5 * hit) * math.sin(hit * 40) if 0 < hit < 1 else 0
        red = ent(lt, 4.3, 0.3)
        col = A.hexmix(AMBER, RED, red)
        out += (f'<rect x="{gx + shake:.1f}" y="{y0 - 6}" width="{bw * .42:.1f}" height="{bh + 12}" rx="18" fill="{col}" opacity=".92"/>'
                + ltext(gx + shake + 30, y0 + 62, "New game · 135 GB", 32, "#fff", 700))
        out += text(W / 2, y0 - 70, "Doesn't fit.", 40, RED, 700, ent(lt, 4.6))
    return out
s_problem.ticks = [(0.6, "tick"), (4.3, "thud"), (6.0, "tick")]

def s_idea(lt):
    out = head(lt, "THE IDEA", "Park what you're not playing.",
               sub=("Works with a failing hard drive, a spare HDD, or an old SSD.", 7.5, 900))
    k1, k2 = ent(lt, 0.4), ent(lt, 0.8)
    out += card(260, 430, 420, 300, k1)
    out += text(470, 560, "SSD", 56, INK, 700, k1) + text(470, 615, "fast · full", 30, GREY, 500, k1)
    out += card(1240, 430, 420, 300, k2)
    out += text(1450, 560, "Warehouse", 56, INK, 700, k2) + text(1450, 615, "any second drive", 30, GREY, 500, k2)
    ka = ent(lt, 1.4)
    out += (f'<g opacity="{ka:.3f}"><path d="M720 520 H1180" stroke="{BLUE}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="M1160 504 L1186 520 L1160 536" fill="none" stroke="{BLUE}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M1200 650 H740" stroke="{GREEN}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="M760 634 L734 650 L760 666" fill="none" stroke="{GREEN}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></g>')
    out += text(950, 495, "Archive", 32, BLUE, 700, ka) + text(950, 700, "Recover", 32, GREEN, 700, ka)
    for i in range(3):                       # crates rise out of the SSD, travel over, and settle low in the warehouse card
        a0 = ent(lt, 1.6 + i * 0.15, 0.4)
        m = in_out(seg(lt, 2.2 + i * 0.7, 3.4 + i * 0.7))
        back = in_out(seg(lt, 5.6, 6.9)) if i == 0 else 0
        lane = 498 if not back else 628     # archive arrow on top, recover arrow below
        sx, ex = 400 + i * 54, 1376 + i * 54
        x = mix(sx, ex, m) if not back else mix(ex, sx, back)
        u = m if not back else back
        y = 660 - (660 - lane) * min(1, u * 5, (1 - u) * 5) if 0 < u < 1 else 660
        out += f'<rect x="{x:.1f}" y="{y:.1f}" width="44" height="44" rx="7" fill="{AMBER}" opacity="{a0:.3f}"/>'
    return out
s_idea.ticks = [(0.4, "tick"), (0.8, "tick"), (3.4, "tock"), (4.1, "tock"), (4.8, "tock"), (6.8, "tock"), (7.5, "tick")]

def s_app(lt):
    out = head(lt, "SEE IT WORK", "Search. Archive. Pause. Recover.", y=180)
    k = ent(lt, 0.2, 0.9)
    ww, wh = 1280, 800
    wx, wy = W / 2 - ww / 2, 240 + 40 * (1 - k)
    t = lt - 0.8
    fi = 0
    while fi + 1 < len(FL_TIMES) and FL_TIMES[fi + 1] <= t:
        fi += 1
    out += (f'<defs><filter id="ws" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="30"/></filter>'
            f'<clipPath id="wc"><rect x="{wx}" y="{wy:.1f}" width="{ww}" height="{wh}" rx="16"/></clipPath></defs>'
            f'<g opacity="{k:.3f}"><rect x="{wx + 20}" y="{wy + 40:.1f}" width="{ww - 40}" height="{wh - 20}" rx="16" fill="#000" opacity=".28" filter="url(#ws)"/>'
            f'<image clip-path="url(#wc)" x="{wx}" y="{wy:.1f}" width="{ww}" height="{wh}" href="data:image/png;base64,{FL_B64[fi]}"/></g>')
    out += text(W / 2, wy + wh + 46, "The real app · demo library", 24, GREY, 500, k)
    return out
s_app.ticks = [(0.2, "tick")]

def s_verify(lt):
    out = head(lt, "EVERY BYTE CHECKED", "Copied. Read back. Compared.",
               sub=("Only then can the SSD copy be removed. And it always asks first.", 7.0, 880))
    steps = [("1", "Copy", "into compressed parts"), ("2", "Read back", "from the drive itself"), ("3", "Compare", "SHA-256 of every file")]
    for i, (n, a, b) in enumerate(steps):
        st = 0.6 + i * 1.6
        k = ent(lt, st)
        x = 330 + i * 450
        out += card(x, 420, 360, 330, k, dy=30 * (1 - k))
        out += f'<g opacity="{k:.3f}" transform="translate(0 {30 * (1 - k):.1f})">'
        out += text(x + 180, 520, n, 64, BLUE, 700) + text(x + 180, 600, a, 44, INK, 700) + text(x + 180, 650, b, 26, GREY, 500)
        out += "</g>"
        out += check(x + 180, 720, 30, ent(lt, st + 1.0, 0.4))
    return out
s_verify.ticks = [(0.6, "tick"), (1.6, "ding"), (2.2, "tick"), (3.2, "ding"), (3.8, "tick"), (4.8, "ding"), (7.0, "tick")]

def s_bad(lt):
    out = head(lt, "BUILT FOR BAD DRIVES", "When the drive freezes, nothing is lost.")
    items = [("Pause and resume", "Leave the drive alone whenever you want."),
             ("Picks up where it stopped", "Finished parts are kept after a crash or a freeze."),
             ("Reconnect button", "Unplugs and replugs the drive in software (Linux)."),
             ("Weekly check", "Rereads one item at a time, so damage shows up early.")]
    for i, (a, b) in enumerate(items):
        k = ent(lt, 0.7 + i * 1.1)
        x, y = 300 + (i % 2) * 680, 380 + (i // 2) * 250
        out += card(x, y, 640, 210, k, dy=24 * (1 - k))
        out += f'<g opacity="{k:.3f}" transform="translate(0 {24 * (1 - k):.1f})">'
        out += check(x + 70, y + 80, 28, 1, BLUE) + ltext(x + 120, y + 92, a, 38, INK, 700) + ltext(x + 120, y + 145, b, 26, GREY, 500)
        out += "</g>"
    return out
s_bad.ticks = [(0.7 + i * 1.1, "tick") for i in range(4)]

def s_safe(lt):
    out = head(lt, "SAFE BY DESIGN", "It refuses what you can't get back.",
               sub=("Only things you could download again go to the warehouse.", 6.0, 900))
    items = ["Game saves", "Proton and Wine prefixes", "System files", "Your projects and documents"]
    for i, s in enumerate(items):
        k = ent(lt, 0.7 + i * 0.9)
        y = 410 + i * 105
        out += card(560, y, 800, 86, k, rx=43, dy=20 * (1 - k))
        out += f'<g opacity="{k:.3f}" transform="translate(0 {20 * (1 - k):.1f})">' + cross(612, y + 43, 24, 1) + ltext(660, y + 55, s, 36, INK, 600) + "</g>"
    return out
s_safe.ticks = [(0.7 + i * 0.9, "tick") for i in range(4)] + [(6.0, "tick")]

def s_finds(lt):
    out = head(lt, "FINDS YOUR STUFF", "Steam, Heroic, Lutris and more.",
               sub=("Or add any folder yourself.", 6.2, 880))
    chips = ["Steam games", "Epic games (Heroic)", "GOG games (Heroic)", "Lutris games",
             "Unity editors", "Android emulator images", "AppImages", "Any folder you add"]
    for i, s in enumerate(chips):
        k = ent(lt, 0.6 + i * 0.45, 0.5)
        r, c = divmod(i, 4)
        w = 380
        x, y = 160 + c * 410, 420 + r * 140
        out += card(x, y, w, 100, k, rx=50, dy=18 * (1 - k))
        out += f'<g opacity="{k:.3f}" transform="translate(0 {18 * (1 - k):.1f})">' + text(x + w / 2, y + 62, s, 30, INK, 600) + "</g>"
    return out
s_finds.ticks = [(0.6 + i * 0.45, "tick") for i in range(8)]

def s_room(lt):
    out = head(lt, "MAKE ROOM", "Need space? It plans the moves.",
               sub=("Example plan. Nothing moves until you say yes.", 7.0, 940))
    k = ent(lt, 0.5)
    out += card(760, 360, 400, 100, k, rx=50) + text(960, 425, "I need 135 GB", 36, INK, 700, k)
    rows = [("Remove SSD copy of a game already in the warehouse", "instant", GREEN),
            ("Archive Game A", "38 GB", BLUE), ("Archive Game B", "22 GB", BLUE)]
    for i, (a, b, col) in enumerate(rows):
        kr = ent(lt, 1.6 + i * 0.9)
        y = 510 + i * 100
        out += card(420, y, 1080, 82, kr, rx=20, dy=16 * (1 - kr))
        out += (f'<g opacity="{kr:.3f}" transform="translate(0 {16 * (1 - kr):.1f})">' + ltext(470, y + 52, f"{i + 1}.  {a}", 30, INK, 600)
                + f'<text x="1460" y="{y + 52}" text-anchor="end" font-family="SF Pro Display" font-size="30" font-weight="700" fill="{col}">{b}</text></g>')
    kv = ent(lt, 4.6)
    out += check(840, 852, 22, kv) + ltext(878, 864, "Enough room", 32, GREEN, 700, kv)
    return out
s_room.ticks = [(0.5, "tick"), (1.6, "tick"), (2.5, "tick"), (3.4, "tick"), (4.6, "ding"), (7.0, "tick")]

def s_end(lt):
    base = H / 2 - 100
    out = icon(W / 2, base - 200, 170, rise=ent(lt, 0.1), crate=A.bounce(seg(lt, 0.4, 1.2)), a_crate=ent(lt, 0.4, 0.3),
               sheen=seg(lt, 2.0, 3.0), uid="e")
    k = ent(lt, 0.2)
    out += text(W / 2, base - 30, "Warehouse Manager", 64, INK, 700, k)
    out += text(W / 2, base + 50, "Tested on a 4 TB drive that failed S.M.A.R.T.", 34, GREY, 500, ent(lt, 1.0))
    out += text(W / 2, base + 160, "1.5 TB back in use.", 96, BLUE, 700, ent(lt, 1.6))
    k2 = ent(lt, 3.0)
    out += text(W / 2, base + 235, "Not a repair. Slow, but every file is checked.", 28, GREY, 400, k2, 12 * (1 - k2))
    out += text(W / 2, base + 280, "Free and open source · Linux · Windows (beta)", 28, INK, 600, k2, 12 * (1 - k2))
    return out
s_end.ticks = [(0.4, "tock"), (1.6, "chime")]

INTRO = 9.6
SLIDES = [(s_problem, 10.6), (s_idea, 10.8), (s_app, 22), (s_verify, 12), (s_bad, 12), (s_safe, 10), (s_finds, 10), (s_room, 11), (s_end, 0)]
STARTS, t = [], INTRO
for f, d in SLIDES:
    STARTS.append(t); t += d
DUR = 120.0
SLIDES[-1] = (s_end, DUR - STARTS[-1])

def strip_svg(svg):
    return svg[svg.index(">") + 1: svg.rindex("</svg>")]

def frame(t):
    out = [f'<rect width="{W}" height="{H}" fill="{LIGHT if t >= 5 else A.hexmix("#000000", LIGHT, in_out(seg(t, 4.2, 5.0)))}"/>']
    # intro: animate.py's film up to the title, then panned away like any slide
    p = in_out(seg(t, INTRO - TR, INTRO))
    if t < INTRO:
        out.append(f'<g transform="translate({-W * p:.1f} 0)">' + strip_svg(A.frame(min(t, 8.19), W, H, False)) + "</g>")
    for i, (f, d) in enumerate(SLIDES):
        s = STARTS[i]
        q_in = in_out(seg(t, s - TR, s))
        q_out = in_out(seg(t, s + d - TR, s + d)) if i < len(SLIDES) - 1 else 0
        if q_in <= 0 or q_out >= 1:
            continue
        out.append(f'<g transform="translate({W * (1 - q_in) - W * q_out:.1f} 0)">{f(t - s)}</g>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">' + "".join(out) + "</svg>"

# ---------------------------------------------------------------- sound
SR = 48000
def sound(path):
    with tempfile.TemporaryDirectory() as d:                         # the intro's own track for its first seconds
        A.sound(pathlib.Path(d) / "i.wav")
        with wave.open(str(pathlib.Path(d) / "i.wav")) as w:
            intro = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float) / 32767
    n = int(DUR * SR); a = np.zeros(n); rng = np.random.default_rng(3)
    cut = int((INTRO - 0.3) * SR)
    a[:cut] = intro[:cut] * np.minimum(1, (cut - np.arange(cut)) / (0.4 * SR))   # intro track, faded out before slide 1
    def add(t0, sig):
        i = int(t0 * SR); sig = sig[: max(0, n - i)]; a[i:i + len(sig)] += sig
    def tone(f, dur, v, attack=0.004, decay=None):
        tt = np.arange(int(dur * SR)) / SR
        env = np.minimum(1, tt / attack) * (np.exp(-tt / decay) if decay else np.minimum(1, (dur - tt) / 0.01))
        return v * env * np.sin(2 * np.pi * f * tt)
    def swoosh(dur, v):
        x = np.convolve(rng.standard_normal(int(dur * SR)), np.ones(40) / 40, "same")
        return v * x / (np.abs(x).max() + 1e-9) * np.sin(np.linspace(0, np.pi, len(x)))
    sounds = {"tick": lambda: tone(1760, 0.08, 0.06, decay=0.02), "tock": lambda: tone(190, 0.12, 0.35, decay=0.03),
              "thud": lambda: tone(70, 0.5, 0.6, decay=0.12), "ding": lambda: tone(1318.5, 0.6, 0.08, decay=0.15),
              "chime": lambda: sum(tone(f, 3, 0.07, attack=0.02, decay=1.0) for f in (392.0, 523.25, 659.25, 1046.5))}
    for i, (f, d) in enumerate(SLIDES):
        add(STARTS[i] - TR, swoosh(0.7, 0.10))
        for lt, kind in f.ticks:
            add(STARTS[i] + lt, sounds[kind]())
    tt = np.arange(n) / SR                                              # soft pad: C, then F, G, C, changing per slide
    chords = [(130.81, 196.0, 261.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66), (130.81, 196.0, 261.63)]
    pad = np.zeros(n)
    bounds = [4.6] + STARTS + [DUR]
    for i in range(len(bounds) - 1):
        s0, e = bounds[i], bounds[i + 1]
        idx = slice(int(s0 * SR), int(e * SR))
        x = tt[idx]
        env = np.clip((x - s0) / 1.0, 0, 1) * np.clip((e - x) / 1.0, 0, 1)
        pad[idx] += sum(np.sin(2 * np.pi * f * x) for f in chords[i % 4]) * 0.022 * env
    a += pad * np.clip((DUR - tt) / 3, 0, 1)
    a = np.tanh(a * 1.2) / np.tanh(1.2) * 0.9
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((a * 32767).astype(np.int16).tobytes())

def png(i):
    return subprocess.run(["rsvg-convert"], input=frame(i / FPS).encode(), capture_output=True, check=True).stdout

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        wav = pathlib.Path(d) / "s.wav"
        sound(wav)
        ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-i", "-",
                               "-i", str(wav), "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-crf", "18",
                               "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(OUT)], stdin=subprocess.PIPE)
        n = int(DUR * FPS)
        with ThreadPoolExecutor(os.cpu_count()) as ex:
            for b in range(0, n, 240):                                  # bounded batches: frames stream, never pile up
                for data in ex.map(png, range(b, min(n, b + 240))):
                    ff.stdin.write(data)
        ff.stdin.close()
        assert ff.wait() == 0
    print("wrote", OUT)
