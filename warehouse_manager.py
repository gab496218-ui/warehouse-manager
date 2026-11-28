#!/usr/bin/env python3
"""Warehouse Manager: archive replaceable apps and games from the SSD to a second drive, and bring them back.

Local only: PySide6 + the Python standard library. All the real work is in warehouse_core.py.
"""
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QProcess, QPropertyAnimation, QRect, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QMenu, QSystemTrayIcon, QButtonGroup, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMainWindow, QProgressBar, QPushButton, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

import warehouse_core as wc
from warehouse_core import fmt, fmt_time

HERE = Path(__file__).resolve().parent
HELPER = "/usr/local/sbin/warehouse-reconnect"     # root-owned replug script, started through pkexec
DRIVE_SPEED = 4e6     # bytes per second this drive manages on a good day; only used for time estimates
CAVEAT = ("The warehouse copy was read back from the drive and matched the original byte for byte. "
          "That proves the copy is good today. It does not guarantee the drive will still return it later: "
          "drives, failing ones most of all, can stop working without warning.")
ACCENT, GREEN, AMBER, RED, BLUE, PURPLE, TEAL, GREY = "#6d7dff", "#4ade80", "#f5a524", "#f87171", "#60a5fa", "#a78bfa", "#2dd4bf", "#71717a"
STATUS_COLOR = {"On SSD": BLUE, "In warehouse only": PURPLE, "In warehouse + still on SSD": GREEN, "Can't be moved": GREY,
                "Failed last check": RED}
KIND = {  # type -> (theme icon, tint)
    "Steam game": ("applications-games", BLUE), "Steam runtime": ("preferences-plugin", GREY),
    "Unity editor": ("applications-development", PURPLE), "Android system image": ("smartphone", GREEN),
    "Android emulator device": ("smartphone", GREEN), "Portable app (AppImage)": ("application-x-executable", AMBER),
    "Epic game (Heroic)": ("applications-games", TEAL), "GOG game (Heroic)": ("applications-games", PURPLE),
    "Lutris game": ("applications-games", AMBER),
    "Folder": ("folder", TEAL), "File": ("text-x-generic", TEAL)}
KIND_ROLE, ID_ROLE = Qt.UserRole + 2, Qt.UserRole + 1

STYLE = """
* { font-family: "Adwaita Sans", "Inter", "Noto Sans"; font-size: 10.5pt; }
QMainWindow, QWidget#root, QFileDialog { background: #09090b; color: #fafafa; }
QDialog { background: #111116; }
QLabel { color: #fafafa; background: transparent; }
QLabel#appname { font-size: 12.5pt; font-weight: 700; }
QLabel#page { font-size: 18pt; font-weight: 700; }
QLabel#muted { color: #a1a1aa; }
QLabel#caption { color: #71717a; font-size: 9pt; }
QLabel#big { font-size: 17pt; font-weight: 700; }
QLabel#mid { font-size: 13pt; font-weight: 700; }
QLabel#cardtitle { color: #71717a; font-size: 8.5pt; font-weight: 700; letter-spacing: 1.2px; }
QLabel#dlgtitle { font-size: 13.5pt; font-weight: 700; }
QLabel#dlgbody { color: #c4c4cc; }
QLabel#count { color: #71717a; font-size: 9pt; }
QLabel#toast { background: #1b1b25; border: 1px solid #34344a; border-radius: 12px; padding: 12px 16px; color: #fafafa; }
QFrame#side { background: #0c0c10; border-right: 1px solid #1c1c23; }
QFrame#card { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #141419, stop:1 #101014); border: 1px solid #22222a; border-radius: 14px; }
QFrame#line { background: #1c1c23; max-height: 1px; min-height: 1px; border: none; }
QLineEdit { background: #101014; border: 1px solid #26262f; border-radius: 10px; padding: 8px 12px; color: #fafafa; selection-background-color: #6d7dff; }
QLineEdit:focus { border-color: #6d7dff; }
QDoubleSpinBox { background: #101014; border: 1px solid #26262f; border-radius: 10px; padding: 7px 10px; color: #fafafa; min-width: 96px; font-weight: 700; }
QDoubleSpinBox:focus { border-color: #6d7dff; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; border: none; }
QPushButton { background: #17171d; color: #fafafa; border: 1px solid #2a2a34; border-radius: 10px; padding: 8px 16px; min-height: 20px; }
QPushButton:hover { background: #1f1f28; border-color: #363644; }
QPushButton:pressed { background: #14141a; }
QPushButton:disabled { color: #52525b; background: #101014; border-color: #1c1c23; }
QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #7f8dff, stop:1 #5a6bf5); border: 1px solid #8a97ff; color: #ffffff; font-weight: 700; }
QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #909cff, stop:1 #6878ff); }
QPushButton#primary:disabled { background: #17182b; border-color: #1e2040; color: #50547a; }
QPushButton#danger { color: #fca5a5; border-color: #4a2026; background: #1a1012; }
QPushButton#danger:hover { background: #2a1418; border-color: #6b2a32; }
QPushButton#danger:disabled { color: #52525b; background: #101014; border-color: #1c1c23; }
QPushButton#dangerfill { background: #dc2626; border: 1px solid #ef4444; color: #ffffff; font-weight: 700; }
QPushButton#dangerfill:hover { background: #ef4444; }
QPushButton#ghost { background: transparent; border-color: transparent; color: #a1a1aa; text-align: left; padding: 7px 12px; }
QPushButton#ghost:hover { background: #15151b; color: #fafafa; }
QPushButton#nav { background: transparent; border: 1px solid transparent; border-radius: 10px; }
QPushButton#nav:hover { background: #13131a; }
QPushButton#nav:checked { background: #181824; border-color: #2a2a40; }
QProgressBar { background: #1c1c23; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; }
QProgressBar::chunk { border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6d7dff, stop:1 #4ade80); }
QTreeWidget { background: #0d0d11; border: 1px solid #22222a; border-radius: 14px; outline: 0; color: #e4e4e7; }
QTreeWidget::item { border: none; border-bottom: 1px solid #16161c; }
QTreeWidget::item:hover { background: #121218; }
QTreeWidget::item:selected { background: #191926; color: #fafafa; }
QHeaderView { background: transparent; }
QHeaderView::section { background: #0d0d11; color: #71717a; border: none; border-bottom: 1px solid #1c1c23; padding: 9px 12px; font-size: 8.5pt; font-weight: 700; }
QHeaderView::section:first { border-top-left-radius: 14px; }
QHeaderView::section:last { border-top-right-radius: 14px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 6px 2px; }
QScrollBar::handle:vertical { background: #2a2a34; border-radius: 3px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { background: #1b1b25; color: #fafafa; border: 1px solid #34344a; padding: 5px; }
"""


def dot(color: str, text: str) -> str:
    return f"<span style='color:{color}'>●</span>&nbsp;{text.replace(' ', '&nbsp;')}"


def label(text="", name="", wrap=False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def button(text, name="", slot=None) -> QPushButton:
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def card(margins=(18, 16, 18, 16)) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(8)
    return f, lay


class Job(QThread):
    """Runs one core operation off the UI thread. Only one exists at a time."""
    progress = Signal(dict)
    finished_job = Signal(bool, str)

    def __init__(self, fn):
        super().__init__()
        self.fn, self.cancel = fn, wc.Control()

    def run(self):
        try:
            self.finished_job.emit(True, self.fn(self.progress.emit, self.cancel) or "")
        except wc.Cancelled:
            self.finished_job.emit(False, "Cancelled. Finished parts are kept, so you can continue later.")
        except wc.WarehouseError as e:
            self.finished_job.emit(False, str(e))
        except Exception as e:                                  # never report success on an unknown failure
            self.finished_job.emit(False, f"Unexpected error, nothing was marked as done: {e!r}")


class Scan(QThread):
    found = Signal(list)

    def __init__(self, cfg, store):
        super().__init__()
        self.cfg, self.store = cfg, store

    def run(self):
        self.found.emit(wc.detect(self.cfg, self.store))


class Ring(QWidget):
    """Round usage gauge."""

    def __init__(self, color: str):
        super().__init__()
        self.setFixedSize(86, 86)
        self.color, self.frac, self.text = QColor(color), 0.0, ""

    def set(self, frac: float, text: str):
        self.frac, self.text = max(0.0, min(frac, 1.0)), text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(8, 8, self.width() - 16, self.height() - 16)
        pen = QPen(QColor("#22222a"), 8)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, 0, 360 * 16)
        if self.frac > 0.004:
            pen.setColor(self.color)
            p.setPen(pen)
            p.drawArc(r, 90 * 16, -int(360 * 16 * self.frac))
        f = QFont(self.font())
        f.setBold(True)
        f.setPointSizeF(11)
        p.setFont(f)
        p.setPen(QColor("#fafafa"))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)


class Row(QTreeWidgetItem):
    def __lt__(self, other):                                    # sort the size column by bytes, not by text
        col = self.treeWidget().sortColumn()
        a, b = self.data(col, Qt.UserRole), other.data(col, Qt.UserRole)
        return a < b if a is not None and b is not None else self.text(col).lower() < other.text(col).lower()


class ItemCell(QStyledItemDelegate):
    """Name column: tinted icon badge, the name, and the type underneath."""

    def paint(self, p, opt, idx):
        self.initStyleOption(opt, idx)
        name, icon, kind = opt.text, idx.data(Qt.DecorationRole), idx.data(KIND_ROLE) or ""
        opt.text, opt.icon = "", QIcon()
        opt.features &= ~(QStyleOptionViewItem.HasDecoration | QStyleOptionViewItem.HasDisplay)
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)      # row background and selection
        r = opt.rect
        badge = QRect(r.x() + 14, r.center().y() - 17, 36, 36)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        tint = QColor(KIND.get(kind, ("", GREY))[1])
        bg = QColor(tint)
        bg.setAlpha(40)
        p.setBrush(bg)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(badge, 10, 10)
        if icon:
            icon.paint(p, badge.adjusted(7, 7, -7, -7))
        if opt.state & QStyle.State_Selected:                       # accent bar on the selected row
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRect(r.x() + 3, r.y() + 14, 3, r.height() - 28), 1.5, 1.5)
        x, w = badge.right() + 13, r.right() - badge.right() - 20
        f = QFont(opt.font)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor("#fafafa"))
        p.drawText(QRect(x, r.y() + 9, w, 20), Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(f).elidedText(name, Qt.ElideRight, w))
        f = QFont(opt.font)
        f.setPointSizeF(opt.font.pointSizeF() - 1.5)
        p.setFont(f)
        p.setPen(QColor("#8a8a94"))
        p.drawText(QRect(x, r.y() + 30, w, 18), Qt.AlignLeft | Qt.AlignVCenter, kind)
        p.restore()

    def sizeHint(self, opt, idx):
        return QSize(320, 56)


class Pill(QStyledItemDelegate):
    """Status column as a coloured rounded badge."""

    def paint(self, p, opt, idx):
        self.initStyleOption(opt, idx)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        color = QColor(STATUS_COLOR.get(text, AMBER))
        r = QRect(opt.rect.x() + 10, opt.rect.center().y() - 11, opt.fontMetrics.horizontalAdvance(text) + 34, 24)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        bg = QColor(color)
        bg.setAlpha(34)
        edge = QColor(color)
        edge.setAlpha(90)
        p.setBrush(bg)
        p.setPen(QPen(edge, 1))
        p.drawRoundedRect(r, 12, 12)
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(r.x() + 10, r.center().y() - 3, 7, 7)
        p.setPen(color.lighter(125))
        p.drawText(r.adjusted(22, 0, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        p.restore()

    def sizeHint(self, opt, idx):
        return QSize(super().sizeHint(opt, idx).width() + 60, 56)


class Dialog(QDialog):
    """In-app confirmation or message, styled like the rest of the window."""

    def __init__(self, parent, title: str, text: str, confirm: str = "OK", cancel: str = "", danger: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(12)
        lay.addWidget(label(title, "dlgtitle"))
        body = label(text, "dlgbody", wrap=True)
        body.setTextFormat(Qt.PlainText)
        body.setFixedWidth(470)
        body.setMinimumHeight(body.heightForWidth(470))          # wrapped labels under-report their height otherwise
        lay.addWidget(body)
        lay.addSpacing(6)
        row = QHBoxLayout()
        row.addStretch(1)
        if cancel:
            row.addWidget(button(cancel, "", self.reject))
        ok = button(confirm, "dangerfill" if danger else "primary", self.accept)
        ok.setDefault(not danger)                               # Enter never confirms a destructive choice
        row.addWidget(ok)
        lay.addLayout(row)


class Planner(QDialog):
    """Works out what to take off the SSD to reach a free-space goal, and offers the first step."""
    W = 600

    def __init__(self, win):
        super().__init__(win)
        self.win, self.first = win, None
        self.setWindowTitle("Make room on the SSD")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(12)
        lay.addWidget(label("Make room on the SSD", "dlgtitle"))
        row = QHBoxLayout()
        self.spin = QDoubleSpinBox()
        self.spin.setRange(1, 4000)
        self.spin.setDecimals(0)
        self.spin.setSuffix(" GB")
        self.spin.setValue(135)                                  # what Red Dead Redemption 2 needs, with headroom
        for w in (label("I need", "dlgbody"), self.spin, label("free on the SSD", "dlgbody")):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.summary, self.steps, self.verdict = label("", "mid"), label("", "dlgbody", wrap=True), label("", "dlgbody", wrap=True)
        for lab in (self.summary, self.steps, self.verdict):
            lab.setFixedWidth(self.W)
            lay.addWidget(lab)
        lay.addSpacing(6)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Close", "", self.reject))
        self.go = button("", "primary", self.accept)
        row.addWidget(self.go)
        lay.addLayout(row)
        self.spin.valueChanged.connect(self.update_plan)
        self.update_plan()

    def update_plan(self, *_):
        p, free = self.win.plan(self.spin.value())
        self.first = p["steps"][0] if p["steps"] else None
        self.summary.setText(f"{fmt(free)} free now · " + (f"{fmt(p['short'])} short" if p["short"] else "already enough"))
        rows = "".join(
            f"<tr><td style='color:#71717a'>{n}.&nbsp;</td><td><b style='color:#fafafa'>{s['item'].name}</b><br><span style='color:#8a8a94'>"
            f"{'already in the warehouse: only the SSD copy has to go' if s['instant'] else 'archive, verify, then remove the SSD copy'}</span></td>"
            f"<td align='right'>&nbsp;&nbsp;{fmt(s['item'].size).replace(' ', '&nbsp;')}</td><td align='right' style='color:#a1a1aa'>&nbsp;&nbsp;"
            f"{'no&nbsp;transfer' if s['instant'] else 'about&nbsp;' + fmt_time(s['seconds']).replace(' ', '&nbsp;')}</td></tr>"
            for n, s in enumerate(p["steps"], 1))
        self.steps.setText(f"<table cellspacing='0' cellpadding='5' width='100%'>{rows}</table>")
        self.steps.setVisible(bool(rows))
        if not p["short"]:
            verdict, color = "Nothing needs to move.", GREEN
        elif not p["enough"]:
            verdict, color = (f"Not enough. Moving everything that can be moved frees {fmt(p['possible'])}, which still leaves you "
                              f"{fmt(p['short'] - p['possible'])} short. The rest of the SSD is the system, saves and things this app never touches."), RED
        else:
            verdict, color = (f"This frees {fmt(p['frees'])}, leaving {fmt(free + p['frees'])} free. Transfer time is about "
                              f"{fmt_time(p['seconds'])} in total, one item at a time."), GREEN
            hdd, to_store = wc.drive_status(self.win.cfg), sum(s["item"].size for s in p["steps"] if not s["instant"])
            if not hdd["mounted"]:
                verdict, color = verdict + " The warehouse drive is not connected right now.", AMBER
            elif to_store + wc.MARGIN > hdd["free"]:
                verdict, color = verdict + f" The warehouse has only {fmt(hdd['free'])} free, which is not enough for this.", RED
        self.verdict.setText(f"<span style='color:{color}'>●</span> {verdict}")
        for lab in (self.steps, self.verdict):                   # wrapped labels under-report their height otherwise
            lab.setMinimumHeight(lab.heightForWidth(self.W) if lab.text() and not lab.isHidden() else 0)
        if self.first:
            name = self.first["item"].name if len(self.first["item"].name) < 34 else self.first["item"].name[:32] + "…"
            self.go.setText(("Remove SSD copy of " if self.first["instant"] else "Archive ") + name)
        self.go.setVisible(bool(self.first))
        self.go.setEnabled(self.win.job is None)
        self.adjustSize()


class Window(QMainWindow):
    def __init__(self, cfg: wc.Config):
        super().__init__()
        self.tray, self.quitting, self.auto_running, self.was_healthy = None, False, False, False
        self.last_auto = time.monotonic() - 3000                # first weekly check 10 min after start, not at boot
        self.cfg, self.store = cfg, wc.Store(cfg)
        self.items, self.job, self.scan, self.rescan, self.last_progress = {}, None, None, False, 0.0
        self.setWindowTitle("Warehouse Manager")
        self.setWindowIcon(QIcon(str(HERE / "icon.svg")))
        self.resize(1180, 860)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- sidebar: brand, filters with counts, totals
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(236)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 18, 14, 14)
        sl.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QIcon(str(HERE / "icon.svg")).pixmap(34, 34))
        brand.addWidget(logo)
        brand.addSpacing(4)
        brand.addWidget(label("Warehouse\nManager", "appname"), 1)
        sl.addLayout(brand)
        sl.addSpacing(18)
        sl.addWidget(label("LIBRARY", "cardtitle"))
        sl.addSpacing(4)
        self.seg, self.counts = QButtonGroup(self), []
        for i, name in enumerate(["Everything", "On SSD", "In warehouse", "Can't be moved"]):
            b = button("", "nav")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setFixedHeight(38)
            inner = QHBoxLayout(b)
            inner.setContentsMargins(12, 0, 12, 0)
            name_lab, count = label(name), label("0", "count")
            for lab in (name_lab, count):
                lab.setAttribute(Qt.WA_TransparentForMouseEvents)
            inner.addWidget(name_lab, 1)
            inner.addWidget(count)
            self.seg.addButton(b, i)
            self.counts.append(count)
            sl.addWidget(b)
        sl.addStretch(1)
        sl.addWidget(label("WAREHOUSE TOTALS", "cardtitle"))
        sl.addSpacing(4)
        self.s_items, self.s_stored, self.s_freed = label("0", "mid"), label("0 B", "mid"), label("0 B", "mid")
        self.s_stored_cap = label("stored in the warehouse", "caption", wrap=True)
        for big, cap in ((self.s_items, label("items archived", "caption")), (self.s_stored, self.s_stored_cap),
                         (self.s_freed, label("SSD space freed", "caption"))):
            sl.addWidget(big)
            sl.addWidget(cap)
            sl.addSpacing(8)
        line = QFrame()
        line.setObjectName("line")
        sl.addWidget(line)
        sl.addSpacing(6)
        self.b_why, self.b_refresh = button("What can't be moved?", "ghost", self.explain), button("Refresh list", "ghost", self.refresh)
        self.b_check = button("Check the warehouse", "ghost", self.do_check)
        self.b_size = button("Warehouse size…", "ghost", self.set_size)
        sl.addWidget(self.b_check)
        sl.addWidget(self.b_size)
        sl.addWidget(self.b_why)
        sl.addWidget(self.b_refresh)
        outer.addWidget(side)

        # ---- main column
        main = QWidget()
        lay = QVBoxLayout(main)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)
        outer.addWidget(main, 1)

        top = QHBoxLayout()
        top.addWidget(label("Library", "page"), 1)
        self.search = QLineEdit(placeholderText="Search by name or type")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(300)
        self.b_plan, self.b_add = button("Make room…", "", self.open_planner), button("+ Add folder", "", self.add_folder)
        top.addWidget(self.search)
        top.addWidget(self.b_plan)
        top.addWidget(self.b_add)
        lay.addLayout(top)

        cards = QHBoxLayout()
        cards.setSpacing(14)
        self.ssd_ring, self.hdd_ring = Ring(ACCENT), Ring(AMBER)
        self.ssd_big, self.ssd_text = label("", "big"), label("", "muted")
        self.hdd_big, self.hdd_text = label("", "big"), label("", "muted", wrap=True)
        self.b_reconnect = button("Reconnect drive", "primary", self.reconnect)
        for title, ring, big, text, extra in (("SSD · FAST, HEALTHY", self.ssd_ring, self.ssd_big, self.ssd_text, None),
                                               (f"WAREHOUSE · {cfg.warehouse}", self.hdd_ring, self.hdd_big, self.hdd_text, self.b_reconnect)):
            c, cl = card()
            row = QHBoxLayout()
            row.setSpacing(16)
            row.addWidget(ring, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(3)
            col.addWidget(label(title, "cardtitle"))
            col.addWidget(big)
            col.addWidget(text)
            if extra:
                col.addSpacing(4)
                col.addWidget(extra, 0, Qt.AlignLeft)
            col.addStretch(1)
            row.addLayout(col, 1)
            cl.addLayout(row)
            cards.addWidget(c, 1)
        lay.addLayout(cards)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["ITEM", "SIZE", "STATUS"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(0)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(1, Qt.DescendingOrder)
        self.tree.setItemDelegateForColumn(0, ItemCell(self.tree))
        self.tree.setItemDelegateForColumn(2, Pill(self.tree))
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setMinimumHeight(240)
        lay.addWidget(self.tree, 1)

        acard, al = card((18, 12, 18, 14))
        self.detail = label("Select an item.", "muted")
        self.detail.setMinimumHeight(42)                         # always room for the name line and the path line
        al.addWidget(self.detail)
        acts = QHBoxLayout()
        acts.setSpacing(10)
        self.b_archive, self.b_recover = button("Archive to warehouse", "primary", self.do_archive), button("Recover to SSD", "", self.do_recover)
        self.b_remove, self.b_delete = button("Remove SSD copy…", "", self.do_remove), button("Delete warehouse copy…", "danger", self.do_delete)
        acts.addWidget(self.b_archive, 2)
        for b in (self.b_recover, self.b_remove, self.b_delete):
            acts.addWidget(b, 1)
        al.addLayout(acts)
        lay.addWidget(acard)

        tcard, tl = card((18, 12, 18, 14))
        row = QHBoxLayout()
        self.t_label, self.t_pct = label("Nothing is being transferred.", "muted"), label("", "mid")
        self.b_cancel = button("Cancel", "", self.cancel)
        self.b_pause = button("Pause", "", self.toggle_pause)
        row.addWidget(label("TRANSFER", "cardtitle"))
        row.addSpacing(8)
        row.addWidget(self.t_label, 1)
        row.addWidget(self.t_pct)
        row.addSpacing(8)
        row.addWidget(self.b_pause)
        row.addWidget(self.b_cancel)
        tl.addLayout(row)
        self.t_bar, self.t_info = QProgressBar(), label("", "muted", wrap=True)
        self.t_bar.setRange(0, 1000)
        self.t_bar.setTextVisible(False)
        self.anim = QPropertyAnimation(self.t_bar, b"value", self)
        self.anim.setDuration(350)
        tl.addWidget(self.t_bar)
        tl.addWidget(self.t_info)
        self.t_info.hide()
        lay.addWidget(tcard)

        self.toast = QLabel(root)
        self.toast.setObjectName("toast")
        self.toast.setWordWrap(True)
        self.toast.hide()
        self.toast_timer = QTimer(self, singleShot=True, interval=7000, timeout=self.toast.hide)

        self.search.textChanged.connect(self.apply_filter)
        self.seg.idClicked.connect(self.apply_filter)
        self.tree.itemSelectionChanged.connect(self.update_buttons)
        self.timer = QTimer(self, interval=1000, timeout=self.tick)
        self.timer.start()
        self.tick()
        self.refresh()

    # ---- dialogs (separate methods so a test can answer them)
    def ask(self, title: str, text: str, confirm: str = "Continue", danger: bool = False) -> bool:
        return Dialog(self, title, text, confirm, "Cancel", danger).exec() == QDialog.Accepted

    def tell(self, text: str, problem: bool = False):
        if problem or len(text) > 170:                           # problems and long explanations need a click
            Dialog(self, "Something needs your attention" if problem else "Warehouse Manager", text).exec()
            return
        self.toast.setText(text)                                 # good news just slides in and goes away
        self.toast.setFixedWidth(min(440, self.width() - 60))
        self.toast.adjustSize()
        self.toast.move(self.width() - self.toast.width() - 24, self.height() - self.toast.height() - 24)
        self.toast.show()
        self.toast.raise_()
        self.toast_timer.start()

    # ---- state
    def tick(self):
        total, used, free = wc.shutil.disk_usage(self.cfg.home)
        self.ssd_ring.set(used / total, f"{100 * used / total:.0f}%")
        self.ssd_big.setText(f"{fmt(free)} free")
        self.ssd_text.setText(f"{fmt(used)} used of {fmt(total)}")
        st = wc.drive_status(self.cfg)
        healthy = st["mounted"] and not st["read_only"]
        if not st["mounted"]:
            self.hdd_ring.set(0, "off")
            self.hdd_big.setText("Not connected")
            self.hdd_text.setText("<span style='color:%s'>●</span> The drive is not answering. It freezes sometimes, often right after the PC starts. " % RED +
                                  "Nothing can be archived or recovered until it is back.")
        else:
            frac = st["used"] / st["total"] if st["total"] else 0
            self.hdd_ring.set(frac, f"{100 * frac:.0f}%")
            self.hdd_big.setText(f"{fmt(st['free'])} free")
            chips = [dot(RED, "Read-only after disk errors") if st["read_only"] else dot(GREEN, "Connected"),
                     dot(RED, f"{st['errors']} disk errors recorded") if st["errors"] else dot(GREEN, "0 disk errors")]
            if st["tuned"]:
                chips.append(dot(GREEN, "Tuning on"))
            cap = "limit" if self.cfg.limit else ""
            self.hdd_text.setText(f"{fmt(st['used'])} used of {fmt(st['total'])} {cap}<br>" + " &nbsp;&nbsp; ".join(chips))
        if self.b_reconnect.isEnabled():
            self.b_reconnect.setVisible(not healthy and not wc.WIN)
        if self.was_healthy and not healthy:
            self.notify("The warehouse drive disconnected", "Nothing more can be archived or recovered until it is back.")
        self.was_healthy = healthy
        self.auto_check(healthy)
        if self.job and not self.job.cancel.pause.is_set() and time.monotonic() - self.last_progress > 20:
            self.t_info.setText(f"No data for {int(time.monotonic() - self.last_progress)} s. The drive is not answering right now. "
                                "This drive freezes sometimes; waiting for it. Cancel takes effect once it answers.")
        s = self.store.stats()
        self.s_items.setText(str(s["count"]))
        self.s_stored.setText(fmt(s["stored"]))
        self.s_stored_cap.setText(f"stored in the warehouse ({100 * s['stored'] / s['size']:.0f}% of {fmt(s['size'])})" if s["size"] else "stored in the warehouse")
        self.s_freed.setText(fmt(s["freed"]))

    def notify(self, title, text):
        """Tray notification, only when the window is hidden (otherwise the window already says it)."""
        if self.tray and not self.isVisible():
            self.tray.showMessage(title, text, self.windowIcon(), 8000)

    def auto_check(self, healthy):
        """Weekly check, one item at a time: reread the item checked longest ago, at most once an hour,
        so a weak drive is never kept busy for long and damage still shows up within about a week."""
        if not healthy or self.job or self.scan or time.monotonic() - self.last_auto < 3600:
            return
        self.last_auto = time.monotonic()
        iid = wc.due_for_check(self.store)
        if not iid:
            return
        name = self.store.q("SELECT name FROM items WHERE id=?", iid)[0][0]
        def quiet(msg):
            self.tell(f"Weekly check: {name} was reread from the drive and is intact.")
        self.start(f"Weekly check of {name}", lambda cb, c: wc.check_archives(self.cfg, self.store, cb, c, only=[iid]), after=quiet)
        self.auto_running = True

    def reconnect(self):
        """Software replug of the drive. Needs the root helper, so the system asks for the password."""
        if self.job:
            return
        if not Path(HELPER).exists():
            return self.tell(f"The reconnect helper is not installed. Install it once with:\n\n"
                             f"sudo install -m755 {HERE / 'warehouse-reconnect'} {HELPER}", problem=True)
        self.b_reconnect.setEnabled(False)
        self.b_reconnect.setText("Reconnecting… this can take two minutes")
        self.proc = QProcess(self)
        self.proc.finished.connect(self.reconnected)
        self.proc.start("pkexec", [HELPER, str(self.cfg.warehouse)])

    def reconnected(self, code, _status):
        out = bytes(self.proc.readAllStandardOutput()).decode(errors="replace").strip().splitlines()
        self.b_reconnect.setEnabled(True)
        self.b_reconnect.setText("Reconnect drive")
        self.tick()
        self.refresh()
        if code != 0:
            self.tell(out[-1] if out else "Reconnecting was cancelled.", problem=True)
        else:
            self.tell("The drive is connected again.")

    def refresh(self):
        if self.scan:
            self.rescan = True                                  # the list changed while it was being read: read it again
            return
        self.rescan = False
        self.b_refresh.setEnabled(False)
        self.scan = Scan(self.cfg, self.store)
        self.scan.found.connect(self.populate)
        self.scan.start()

    def matches(self, it, mode: int) -> bool:
        return (mode == 0 or (mode == 1 and it.movable and it.present()) or (mode == 2 and it.state == "archived")
                or (mode == 3 and not it.movable))

    def populate(self, items):
        self.scan.wait()
        self.scan = None
        self.b_refresh.setEnabled(True)
        keep = self.selected().id if self.selected() else None
        self.items = {i.id: i for i in items}
        self.tree.clear()
        for it in items:
            row = Row([it.name, fmt(it.size), it.status()])
            row.setIcon(0, QIcon.fromTheme(KIND.get(it.kind, ("package-x-generic", GREY))[0]))
            row.setData(0, ID_ROLE, it.id)
            row.setData(0, KIND_ROLE, it.kind)
            row.setData(1, Qt.UserRole, it.size)
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setToolTip(0, str(it.base / it.entries[0]))
            self.tree.addTopLevelItem(row)
            if it.id == keep:
                self.tree.setCurrentItem(row)
        self.tree.resizeColumnToContents(2)
        self.tree.setColumnWidth(1, 110)
        for mode, count in enumerate(self.counts):
            count.setText(str(sum(self.matches(it, mode) for it in items)))
        self.apply_filter()
        self.update_buttons()
        if self.rescan:
            self.refresh()

    def apply_filter(self, *_):
        text, mode = self.search.text().lower(), self.seg.checkedId()
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            it = self.items[row.data(0, ID_ROLE)]
            row.setHidden(not ((text in it.name.lower() or text in it.kind.lower()) and self.matches(it, mode)))

    def selected(self):
        rows = self.tree.selectedItems()
        return self.items.get(rows[0].data(0, ID_ROLE)) if rows else None

    def select(self, item_id: str):
        for i in range(self.tree.topLevelItemCount()):
            if self.tree.topLevelItem(i).data(0, ID_ROLE) == item_id:
                self.tree.setCurrentItem(self.tree.topLevelItem(i))

    def update_buttons(self):
        it, idle = self.selected(), self.job is None
        here = bool(it and it.present())
        self.b_archive.setEnabled(bool(idle and it and it.movable and here and it.state != "archived"))
        self.b_archive.setText("Continue archive" if it and it.state == "incomplete" else "Archive to warehouse")
        self.b_recover.setEnabled(bool(idle and it and it.state == "archived" and not here))
        self.b_remove.setEnabled(bool(idle and it and it.state == "archived" and here))
        self.b_delete.setEnabled(bool(idle and it and it.state))
        self.b_cancel.setEnabled(not idle)
        self.b_pause.setEnabled(not idle)
        if idle:
            self.b_pause.setText("Pause")
        self.b_check.setEnabled(idle)
        if not it:
            self.detail.setText("Select an item.")
        elif not it.movable:
            self.detail.setWordWrap(True)
            self.detail.setText(f"<b style='color:#fafafa'>{it.name}</b> can't be moved. {it.reason}")
        else:
            extra = f" · takes {fmt(it.stored)} in the warehouse" if it.state == "archived" else ""
            if it.state == "archived" and it.checked_at:
                when = time.strftime("%d %b, %H:%M", time.localtime(it.checked_at))
                extra += (f" · last checked {when}: intact" if it.check_ok else
                          f" · <span style='color:{RED}'>failed its check on {when}</span>")
            path = self.detail.fontMetrics().elidedText(str(it.base / it.entries[0]), Qt.ElideMiddle, max(self.detail.width() - 12, 300))
            self.detail.setWordWrap(False)
            self.detail.setText(f"<b style='color:#fafafa'>{it.name}</b> · {fmt(it.size)}{extra}<br>"
                                f"<span style='color:#71717a'>{path}</span>")

    # ---- transfers (one at a time)
    def start(self, label_text: str, fn, after=None):
        self.job = Job(fn)
        self.job.progress.connect(self.on_progress)
        self.job.finished_job.connect(lambda ok, msg: self.on_done(ok, msg, after))
        self.t_label.setText(label_text)
        self.t_pct.setText("")
        self.anim.stop()
        self.t_bar.setValue(0)
        self.t_info.show()
        self.t_info.setText("Starting…")
        self.last_progress = time.monotonic()
        self.update_buttons()
        self.job.start()

    def on_progress(self, p: dict):
        self.last_progress = time.monotonic()
        self.t_label.setText(f"<b style='color:#fafafa'>{p['name']}</b> · {p['phase']}")
        self.t_pct.setText(f"{100 * p['done'] / p['total']:.0f}%")
        self.anim.stop()
        self.anim.setStartValue(self.t_bar.value())
        self.anim.setEndValue(int(1000 * p["done"] / p["total"]))
        self.anim.start()
        drive = f" · drive is moving {fmt(p['drive_rate'])}/s" if p["drive_rate"] else ""
        self.t_info.setText(f"{fmt(p['rate'])}/s · about {fmt_time(p['eta'])} left{drive}")

    def on_done(self, ok: bool, msg: str, after):
        self.notify("Transfer finished" if ok else "Transfer stopped", msg[:200])
        if self.auto_running and not ok and "Cancelled" in msg:
            msg, ok, after = "", True, (lambda m: None)            # user stopped the background check: not an error
        self.auto_running = False
        self.job.wait()
        self.job = None
        self.anim.stop()
        self.t_label.setText("Finished." if ok else "Stopped.")
        self.t_info.setText(msg)
        if ok:
            self.t_bar.setValue(1000)
            self.t_pct.setText("100%")
        self.tick()
        self.refresh()
        self.update_buttons()
        if not ok:
            self.tell(msg, problem=True)
        elif after:
            after(msg)
        else:
            self.tell(msg)

    def toggle_pause(self):
        if not self.job:
            return
        p = self.job.cancel.pause
        if p.is_set():
            p.clear()
            self.b_pause.setText("Pause")
            self.t_info.setText("Resuming…")
        else:
            p.set()
            self.b_pause.setText("Resume")
            self.t_info.setText("Paused. The drive is left alone until you press Resume. Closing the app keeps finished parts.")
        self.last_progress = time.monotonic()

    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.job.cancel.pause.clear()
            self.t_info.setText("Cancelling after the current write finishes…")

    def do_archive(self):
        it = self.selected()
        if not it:
            return
        est = fmt_time(2 * it.size / DRIVE_SPEED)
        if not self.ask("Archive to warehouse", f"Copy {it.name} ({fmt(it.size)}) to the warehouse?\n\n"
                        f"Writing and then reading it back to check it takes up to about {est} on this drive, less if it compresses well. "
                        "The copy on the SSD stays until you choose to remove it.", "Archive"):
            return
        self.start(f"Archiving {it.name}", lambda cb, c: wc.archive(self.cfg, self.store, it, cb, c),
                   after=lambda msg: self.do_remove(it, intro=msg + "\n\n"))

    def do_remove(self, it=None, intro=""):
        it = it or self.selected()
        if not it:
            return
        if not self.ask("Remove SSD copy", f"{intro}Remove {it.name} from the SSD to free {fmt(it.size)}?\n\n{CAVEAT}\n\n"
                        "Only continue if you could download or reinstall it again.", "Remove from SSD", danger=True):
            return
        try:
            self.tell(wc.remove_original(self.cfg, self.store, it))
        except wc.WarehouseError as e:
            self.tell(str(e), problem=True)
        self.tick()
        self.refresh()

    def do_recover(self):
        it = self.selected()
        if not it:
            return
        free = self.cfg.free_bytes(it.base)
        if not self.ask("Recover to SSD", f"Bring {it.name} ({fmt(it.size)}) back to the SSD?\n\n"
                        f"The SSD has {fmt(free)} free. Reading it from this drive takes about {fmt_time(it.size / DRIVE_SPEED)}. "
                        "Every file is checked against its original while it is recovered.", "Recover"):
            return
        self.start(f"Recovering {it.name}", lambda cb, c: wc.restore(self.cfg, self.store, it, cb, c))

    def do_delete(self):
        it = self.selected()
        if not it:
            return
        only = it.state == "archived" and not it.present()
        text = (f"The warehouse holds the ONLY copy of {it.name}. Deleting it means downloading or reinstalling it from scratch.\n\nDelete it anyway?"
                if only else f"Delete the warehouse copy of {it.name}? The copy on the SSD is not touched.")
        if self.ask("Delete warehouse copy", text, "Delete", danger=True):
            self.start(f"Deleting {it.name} from the warehouse", lambda cb, c: wc.delete_archive(self.cfg, self.store, it, force=True))

    def set_size(self):
        st = wc.drive_status(self.cfg)
        if not st["mounted"]:
            return self.tell("Connect the warehouse drive first.", problem=True)
        free_gb = shutil.disk_usage(self.cfg.warehouse).free / 1e9
        gb = ask_size(self, self.cfg, free_gb)
        if gb is None:
            return
        stored_gb = self.store.stats()["stored"] / 1e9
        if gb and gb < stored_gb:
            return self.tell(f"The warehouse already holds {stored_gb:.1f} GB, so the limit can't be lower than that.", problem=True)
        self.cfg.limit = int(gb * 1e9)
        self.cfg.save()
        self.tick()
        self.tell(f"The warehouse may now use up to {gb} GB." if gb else "The warehouse may now use all the free space on its drive.")

    def do_check(self):
        s = self.store.stats()
        if not s["count"]:
            return self.tell("There is nothing in the warehouse to check yet.")
        if self.ask("Check the warehouse", f"Reread all {s['count']} archived item(s) ({fmt(s['stored'])}) from the drive and compare them "
                    f"with their saved checksums?\n\nThis takes about {fmt_time(s['stored'] / 4.5e6)}. Nothing is changed on either drive. "
                    "You find out whether everything is still intact, before the day you need it back.", "Check now"):
            self.start("Checking the warehouse", lambda cb, c: wc.check_archives(self.cfg, self.store, cb, c))

    def plan(self, need_gb: float) -> tuple[dict, int]:
        free = wc.shutil.disk_usage(self.cfg.home).free
        return wc.plan_space(list(self.items.values()), int(need_gb * (1 << 30)), free, wc.measured_rate(self.store)), free

    def open_planner(self):
        d = Planner(self)
        if d.exec() == QDialog.Accepted and d.first:             # carry out the first step through the normal, confirmed path
            self.seg.button(0).setChecked(True)
            self.search.clear()
            self.apply_filter()
            self.select(d.first["item"].id)
            self.do_remove() if d.first["instant"] else self.do_archive()

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a replaceable folder to list", str(self.cfg.home))
        if path:
            self.add_path(Path(path))

    def add_path(self, path: Path):
        if why := wc.check_custom(self.cfg, path):
            self.tell(f"{path.name} can't be archived. {why}", problem=True)
        elif self.ask("Add folder", f"List {path} as something that can be archived?\n\nI can't tell whether it is replaceable. "
                      "Only add things you could download or recreate: this drive can fail without warning.", "Add to list"):
            self.store.q("INSERT OR IGNORE INTO custom(path) VALUES(?)", str(path.resolve()))
            self.refresh()

    def explain(self):
        self.tell("These are never offered for archiving:\n\n" + "\n\n".join(f"• {n}\n   Why: {w}\n   Instead: {alt}" for n, w, alt in wc.NOT_MOVABLE))

    def closeEvent(self, ev):
        if self.job and self.tray and not self.quitting:
            self.hide()                                             # keep working in the tray
            self.tray.showMessage("Still working", "Warehouse Manager keeps going in the background. "
                                  "Click the tray icon to open it.", self.windowIcon(), 6000)
            return ev.ignore()
        if self.job:
            if not self.ask("Transfer running", "A transfer is running. Cancel it and close? Finished parts are kept.", "Cancel transfer and close", danger=True):
                return ev.ignore()
            self.job.cancel.set()
            self.job.wait()
        if self.scan:
            self.scan.wait()
        ev.accept()


def make_app() -> QApplication:
    app = QApplication(sys.argv)
    app.setApplicationName("Warehouse Manager")
    app.setDesktopFileName("warehouse-manager")
    QIcon.setThemeSearchPaths(QIcon.themeSearchPaths() + ["/usr/share/icons", str(Path.home() / ".local/share/icons")])
    if Path("/usr/share/icons/breeze-dark").is_dir():
        QIcon.setThemeName("breeze-dark")                       # light glyphs for the dark window
    app.setStyle("Fusion")                                      # a neutral base so the stylesheet looks the same everywhere
    app.setStyleSheet(STYLE)
    return app


def setup(cfg) -> bool:
    """First run: pick a folder on the second drive to keep the warehouse in, and how much of it to use."""
    Dialog(None, "Welcome to Warehouse Manager",
           "Pick a folder on your second drive (a hard drive or an SSD). Archived apps and games will be stored there, "
           "and they can be brought back to your fast drive later.").exec()
    while True:
        d = QFileDialog.getExistingDirectory(None, "Choose the warehouse folder (on the second drive)", "" if wc.WIN else "/mnt")
        if not d:
            return False
        if Path(d).stat().st_dev == cfg.home.stat().st_dev:
            Dialog(None, "Pick another drive", "That folder is on the same drive as your home folder, so archiving there "
                   "would free no space. Choose a folder on the other drive.").exec()
            continue
        cfg.warehouse = Path(d)
        gb = ask_size(None, cfg, shutil.disk_usage(d).free / 1e9)
        if gb is None:
            return False
        cfg.limit = int(gb * 1e9)
        cfg.save()
        return True


def ask_size(parent, cfg, free_gb) -> float | None:
    """How many GB the warehouse may use on its drive. 0 = all the free space."""
    gb, ok = QInputDialog.getInt(parent, "Warehouse size",
                                 f"How many GB may the warehouse use on this drive?\n{free_gb:.0f} GB is free there now. "
                                 "Enter 0 to let it use all the free space.",
                                 int(cfg.limit / 1e9) if cfg.limit else int(free_gb), 0, 1_000_000)
    return gb if ok else None


def add_tray(win):
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return
    win.tray = QSystemTrayIcon(win.windowIcon(), win)
    win.tray.setToolTip("Warehouse Manager")
    menu = QMenu()
    menu.addAction("Open Warehouse Manager", lambda: (win.show(), win.raise_(), win.activateWindow()))
    def quit_():
        win.quitting = True
        win.close()
        if not win.isVisible():
            QApplication.quit()
    menu.addAction("Quit", quit_)
    win.tray.setContextMenu(menu)
    win.tray.activated.connect(lambda r: (win.show(), win.raise_()) if r == QSystemTrayIcon.Trigger else None)
    win.tray.show()
    QApplication.setQuitOnLastWindowClosed(False)
    win.destroyed.connect(QApplication.quit)


def main():
    app = make_app()
    cfg = wc.Config.default()
    cfg.data.mkdir(parents=True, exist_ok=True)
    if cfg.warehouse is None and not setup(cfg):
        return 0
    lock = QLockFile(str(cfg.data / "lock"))
    if not lock.tryLock(0):                                     # two copies would mean two transfers at once
        Dialog(None, "Warehouse Manager", "Warehouse Manager is already open.").exec()
        return 0
    win = Window(cfg)
    add_tray(win)
    win.show()
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
