# language: Python 3.11+, file: logic/qt_ui/dialogs.py, target: Native Qt6 dialogs for MultiSelect, Quick & Advanced Filters (with Quick Filter Filters), Edit Columns, Configs Manager, 3-Step Setup Wizard (with Step 2 auto-install UID view + logic/views), and Updates
from __future__ import annotations

import copy
import html as _html
import math
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from dwrs import FM_FAMILIARITY_DEGREES, POS_INDEX, familiarity_degree_info
import analyze as core_analyze
import bug_stats as _bug_stats
import stats_engine as _se

from qt_ui.columns import (
    ALL_ATTR_NAMES,
    COL_PRESETS,
    ColDef,
    NATION_KEY_NAMES,
    PRIVACY_HIDDEN_ATTR_META,
    STRICT_GROUP_BY_MEMBER,
    STRICT_ROLE_GROUPS,
    _attr_cat,
    col_tooltip_parts,
    format_tooltip_html,
    is_col_hidden_by_privacy,
    is_col_masked_by_privacy,
    parse_money_bound,
    qf_fields_to_col_filters,
)
from qt_ui.theme import club_columns_icon, hide_tooltip_if_left, hide_tooltip_now, stats_columns_icon
from setup_helper import (
    DEFAULT_EXPORTS_REL,
    SLIDES_DIR,
    VIEWS_DIR,
    clean_path_text,
    default_games_dir,
    detect_fm_game_dir,
    has_bepinex_core,
    has_fmviewexporter_plugin,
    install_uid_view,
    normalize_fm_game_dir,
    open_folder_in_os,
    probe_setup_status,
    resolve_app_path,
)

_SLIDE_PALETTE: dict[str, dict[str, Any]] = {
    "red":   {"stroke": QColor("#ff5a65"), "fill": QColor(255, 90, 101, 44), "badge": QColor("#e53945")},
    "amber": {"stroke": QColor("#f5b83d"), "fill": QColor(245, 184, 61, 38), "badge": QColor("#d99316")},
    "green": {"stroke": QColor("#3fb950"), "fill": QColor(63, 185, 80, 44),  "badge": QColor("#2ea043")},
    "blue":  {"stroke": QColor("#58a6ff"), "fill": QColor(88, 166, 255, 44), "badge": QColor("#2f81f7")},
}

GUIDE_SLIDES: tuple[dict[str, Any], ...] = (
    {
        "index": 1,
        "pill": "1. The Problem",
        "title": "Step 1 of 6 · Why You Must NOT Export the Default View (>10k & 13 Columns)",
        "caption": (
            "<b>Don't press F8 on the default Overview table!</b> Two problems here: "
            "(1) <b>39,146 Players Found (First 10000 Shown)</b> — FM27 caps the visible table at 10,000 rows, "
            "so exporting now silently drops ~29,000 players; (2) <b>13 bloated columns</b> slow BepInEx down "
            "even though FMPY27 already reads every attribute, CA/PA, hidden stat, wage &amp; value directly "
            "from your <code>.fm</code> save. Start by clicking <b>Overview ▾</b>."
        ),
        "boxes": [
            {"x": 32, "y": 190, "w": 382, "h": 38, "color": "red"},
            {"x": 86, "y": 229, "w": 1790, "h": 28, "color": "amber"},
            {"x": 1732, "y": 184, "w": 158, "h": 46, "color": "green"},
        ],
        "arrows": [
            {"x1": 222, "y1": 345, "x2": 222, "y2": 235, "color": "red"},
            {"x1": 945, "y1": 420, "x2": 945, "y2": 264, "color": "amber"},
            {"x1": 1805, "y1": 345, "x2": 1810, "y2": 237, "color": "green"},
        ],
        "cards": [
            {
                "num": 1, "x": 42, "y": 345, "w": 545, "h": 176, "color": "red",
                "title": "FM27 caps tables at 10,000 rows!",
                "lines": [
                    "Exporting while over 10,000 players",
                    "are listed cuts off everyone past",
                    "#10,000. We'll slice <10k in Steps 4–6.",
                ],
            },
            {
                "num": 2, "x": 625, "y": 420, "w": 645, "h": 198, "color": "amber",
                "title": "Too many columns = slow & bloated",
                "lines": [
                    "FMPY27 already reads every stat,",
                    "hidden trait, CA/PA, wage & value from",
                    "your .fm save. Exporting 13 columns is",
                    "slow and risky — we only need 1 (UID)!",
                ],
            },
            {
                "num": 3, "x": 1315, "y": 345, "w": 560, "h": 156, "color": "green",
                "title": "Click Overview ▾ first",
                "lines": [
                    "Open the view menu to replace all 13",
                    "columns with a single Unique ID column.",
                ],
            },
        ],
    },
    {
        "index": 2,
        "pill": "2. Import View",
        "title": "Step 2 of 6 · Switch to a 1-Column Unique ID View",
        "caption": (
            "In the <b>Overview ▾</b> dropdown: click <b>Import View...</b> to load our bundled 1-column view "
            "(<code>FOREXPORTPLAYERDATABASEUIDONLY.fmf</code> — click <i>Auto-Install View</i> in Step 2 first!), "
            "OR click <b>Create Copy Of Current View...</b> and remove every column except <b>Unique ID</b>."
        ),
        "boxes": [
            {"x": 1584, "y": 611, "w": 296, "h": 36, "color": "blue", "dashed": True},
            {"x": 1584, "y": 714, "w": 296, "h": 36, "color": "green"},
        ],
        "arrows": [
            {"x1": 1480, "y1": 545, "x2": 1576, "y2": 626, "color": "blue"},
            {"x1": 1480, "y1": 732, "x2": 1576, "y2": 732, "color": "green"},
        ],
        "cards": [
            {
                "num": 1, "x": 775, "y": 435, "w": 705, "h": 185, "color": "blue",
                "title": "Option B · Build 1-column view manually",
                "lines": [
                    "Click 'Create Copy Of Current View...',",
                    "delete every column except Unique ID,",
                    "and save. Only 1 column (UID) is needed!",
                ],
            },
            {
                "num": 2, "x": 775, "y": 655, "w": 705, "h": 195, "color": "green",
                "title": "Option A · Click Import View... (Fastest)",
                "lines": [
                    "Click 'Auto-Install View' in Tab 2 once,",
                    "then click Import View... here to load",
                    "our ready-made 1-column UID view!",
                ],
            },
        ],
    },
    {
        "index": 3,
        "pill": "3. Load UID View",
        "title": "Step 3 of 6 · Select FOREXPORTPLAYERDATABASEUIDONLY & Click Load",
        "caption": (
            "Select <b>FOREXPORTPLAYERDATABASEUIDONLY</b> in your Local views list and click <b>✓ Load</b>. "
            "This view displays <b>only 1 column (Unique ID)</b> so FM View Exporter runs with "
            "<code>ScanColumns = false</code> at maximum speed and creates tiny KB files."
        ),
        "boxes": [
            {"x": 418, "y": 361, "w": 522, "h": 49, "color": "green"},
            {"x": 1412, "y": 920, "w": 96, "h": 48, "color": "green"},
        ],
        "arrows": [
            {"x1": 675, "y1": 520, "x2": 675, "y2": 418, "color": "green"},
            {"x1": 1455, "y1": 865, "x2": 1460, "y2": 912, "color": "green"},
        ],
        "cards": [
            {
                "num": 1, "x": 420, "y": 520, "w": 545, "h": 185, "color": "green",
                "title": "Select FOREXPORTPLAYERDATABASEUIDONLY",
                "lines": [
                    "Minimal 1-column Unique ID view.",
                    "Zero horizontal scrolling, tiny CSV",
                    "files, and fast, reliable exports.",
                ],
            },
            {
                "num": 2, "x": 990, "y": 710, "w": 520, "h": 155, "color": "green",
                "title": "Click ✓ Load",
                "lines": [
                    "Applies the 1-column Unique ID view",
                    "to your Player Database table.",
                ],
            },
        ],
    },
    {
        "index": 4,
        "pill": "4. Filter <10k",
        "title": "Step 4 of 6 · 1-Column View Loaded — Now Click Edit Search to Get Under 10,000",
        "caption": (
            "Awesome — only the single <b>Unique ID</b> column is shown. However, the search still matches "
            "<b>39,146 players (First 10000 Shown)</b>. Set <b>Player's interest</b> if desired "
            "(e.g. Transfer / Loan interest) and click <b>Edit Search</b> to filter the list below <b>10,000</b>."
        ),
        "boxes": [
            {"x": 86, "y": 228, "w": 86, "h": 26, "color": "green"},
            {"x": 32, "y": 190, "w": 382, "h": 38, "color": "red"},
            {"x": 1474, "y": 188, "w": 246, "h": 42, "color": "blue", "dashed": True},
            {"x": 1776, "y": 127, "w": 114, "h": 42, "color": "green"},
        ],
        "arrows": [
            {"x1": 130, "y1": 360, "x2": 128, "y2": 262, "color": "green"},
            {"x1": 625, "y1": 390, "x2": 408, "y2": 233, "color": "red"},
            {"x1": 1595, "y1": 360, "x2": 1595, "y2": 238, "color": "blue"},
            {"x1": 1830, "y1": 360, "x2": 1833, "y2": 177, "color": "green"},
        ],
        "cards": [
            {
                "num": 1, "x": 46, "y": 360, "w": 540, "h": 176, "color": "green",
                "title": "1-column Unique ID view active!",
                "lines": [
                    "Only numeric player Unique IDs are",
                    "shown — ready for lightning-fast,",
                    "zero-cutoff BepInEx CSV exports.",
                ],
            },
            {
                "num": 2, "x": 625, "y": 360, "w": 575, "h": 176, "color": "red",
                "title": "Still over 10,000 players!",
                "lines": [
                    "Don't export yet — FM27 hides every",
                    "player past row 10,000 until you",
                    "narrow the search below 10,000.",
                ],
            },
            {
                "num": 3, "x": 1240, "y": 360, "w": 635, "h": 198, "color": "green",
                "title": "Click Edit Search (and Player's interest)",
                "lines": [
                    "Set Player's interest (Transfer / Loan)",
                    "if scouting realistic targets, then click",
                    "Edit Search to split into <10k slices!",
                ],
            },
        ],
    },
    {
        "index": 5,
        "pill": "5. Slice Search",
        "title": "Step 5 of 6 · Slice by Position or Age (<10,000) & Click Apply",
        "caption": (
            "Add a clean slice condition — like a <b>Position</b> (e.g. <code>D (C)</code>) or <b>Age</b> range "
            "(e.g. 15–21, 22–26, 27+) — so the result drops under <b>10,000</b>. Skip attribute filters here so "
            "FMPY27 can rank everyone from your <code>.fm</code> save, then click <b>✓ Apply</b>."
        ),
        "boxes": [
            {"x": 66, "y": 294, "w": 296, "h": 200, "color": "green"},
            {"x": 404, "y": 456, "w": 338, "h": 108, "color": "blue", "dashed": True},
            {"x": 1796, "y": 1006, "w": 96, "h": 46, "color": "green"},
        ],
        "arrows": [
            {"x1": 825, "y1": 425, "x2": 370, "y2": 438, "color": "green"},
            {"x1": 825, "y1": 505, "x2": 750, "y2": 505, "color": "blue"},
            {"x1": 1790, "y1": 910, "x2": 1842, "y2": 998, "color": "green"},
        ],
        "cards": [
            {
                "num": 1, "x": 825, "y": 325, "w": 715, "h": 222, "color": "green",
                "title": "Slice by Position or Age to stay <10,000",
                "lines": [
                    "Example: pick D (C) on the pitch, or split",
                    "Age into brackets (15–21, 22–26, 27+).",
                    "Don't add attribute filters here — let",
                    "FMPY27 score everyone cleanly!",
                ],
            },
            {
                "num": 2, "x": 1135, "y": 770, "w": 655, "h": 176, "color": "green",
                "title": "Click ✓ Apply",
                "lines": [
                    "Runs this <10,000 slice. Export multiple",
                    "slices and merge them all together inside",
                    "FMPY27's In-Game View dropdown!",
                ],
            },
        ],
    },
    {
        "index": 6,
        "pill": "6. Press F8 && Merge",
        "title": "Step 6 of 6 · Under 10,000 & 1 Column — Press F8 to Export!",
        "caption": (
            "<b>6,909 Players Found</b> — <code>(First 10000 Shown)</code> is gone, meaning 100% of matching "
            "players are in the table! Press <b>F8</b> (or <b>F9</b>) and keep <b>hands off mouse &amp; keyboard</b> "
            "until scrolling stops. Your CSV lands directly inside <code>FMPY27/logic/exports</code> and "
            "appears live in <b>In-Game View</b>. Need more slices? Click <b>Edit Search (1)</b>, export the next "
            "slice, then check multiple files in In-Game View → <b>Apply Selection</b> to merge them!"
        ),
        "boxes": [
            {"x": 32, "y": 190, "w": 412, "h": 38, "color": "green"},
            {"x": 1756, "y": 127, "w": 134, "h": 42, "color": "blue"},
        ],
        "arrows": [
            {"x1": 235, "y1": 330, "x2": 235, "y2": 235, "color": "green"},
            {"x1": 1822, "y1": 310, "x2": 1822, "y2": 177, "color": "blue"},
        ],
        "cards": [
            {
                "num": 1, "x": 46, "y": 330, "w": 575, "h": 176, "color": "green",
                "title": "Under 10,000 — 100% of players shown!",
                "lines": [
                    "'(First 10000 Shown)' is gone, so zero",
                    "players will be missed when BepInEx",
                    "exports this 1-column Unique ID list.",
                ],
            },
            {
                "num": 2, "x": 500, "y": 565, "w": 920, "h": 202, "color": "green",
                "title": "Press F8 (or F9) now — hands off mouse & keyboard!",
                "lines": [
                    "FM View Exporter auto-scrolls from top to bottom and saves a tiny CSV",
                    "straight into FMPY27/logic/exports/ (appears live in In-Game View).",
                    "Wait until scrolling finishes (or 'Export fertig' in BepInEx/LogOutput.log).",
                ],
            },
            {
                "num": 3, "x": 1245, "y": 310, "w": 630, "h": 198, "color": "blue",
                "title": "Want more positions or age slices?",
                "lines": [
                    "Click Edit Search (1) for the next slice,",
                    "press F8 again, then check multiple CSVs",
                    "in In-Game View → Apply Selection to merge",
                    "all slices into one combined player pool!",
                ],
            },
        ],
    },
)

GUIDE_SLIDE_CAPTIONS = tuple(s["title"] for s in GUIDE_SLIDES)

_BEPINEX_OS_GUIDES: dict[str, str] = {
    "windows": (
        "<ol style='margin:4px 0 4px 18px; line-height:1.5;'>"
        "<li><b>1-Click Install:</b> Select your FM27 folder above (auto-detected for Steam/Epic/Xbox) and click <b>⚡ Auto-Setup &amp; Install BepInEx For Me</b>. FMPY27 installs BepInEx + FM View Exporter, applies all fast-scan tweaks (<code>RowsPerStep=400</code>, <code>CsvOnly</code>, <code>F8</code> → <code>logic/exports</code>), and installs the 1-Column UID view automatically.</li>"
        "<li><b>Already have BepInEx?</b> Clicking Auto-Setup lets you update just the plugin &amp; fast-scan config without overwriting your existing BepInEx version, or click <b>Write Config Only</b> to apply FMPY27's speed tweaks.</li>"
        "<li><b>First FM27 launch:</b> Start FM27 once (first launch initializes BepInEx in ~1–2 min). Then open FM27's Player Database, apply your in-game Transferable / Loanable filters, select the 1-column UID view, and press <b>F8</b> (see Tab 3 for 6 visual slides).</li>"
        "</ol>"
    ),
    "linux": (
        "<ol style='margin:4px 0 4px 18px; line-height:1.5;'>"
        "<li><b>Auto-Setup works with Steam Proton:</b> Click <b>⚡ Auto-Setup &amp; Install BepInEx For Me</b> above (make sure your FM27 folder points to <code>steamapps/common/Football Manager 27</code>). Wine's <code>Z:\\...</code> path to <code>logic/exports</code> is configured automatically.</li>"
        "<li><b>Required Steam Launch Option:</b> Copy the Proton launch command in the highlighted box directly below and paste it into Steam → FM27 → <i>Properties → General → Launch Options</i>.</li>"
        "<li>Launch FM27 once to initialize BepInEx (~1–2 min), then press <b>F8</b> on your filtered in-game database view to export directly into FMPY27.</li>"
        "</ol>"
    ),
    "macos": (
        "<ol style='margin:4px 0 4px 18px; line-height:1.5;'>"
        "<li><b>Full <code>.fm</code> save scouting works 100% natively on macOS</b> (Apple Silicon &amp; Intel) without BepInEx — attributes, CA/PA, clubs, and stats all work out of the box.</li>"
        "<li><b>CrossOver / Whisky / Parallels (Windows FM27):</b> Select your Windows FM27 folder containing <code>fm.exe</code> and click <b>⚡ Auto-Setup &amp; Install BepInEx For Me</b> above (your macOS exports path is automatically mapped to Wine's <code>Z:\\Users\\...</code>), then add a <code>winhttp</code> DLL override (<code>native,builtin</code>).</li>"
        "<li><b>Native macOS FM27 (<code>.app</code>):</b> The FM View Exporter BepInEx plugin relies on Windows <code>user32.dll</code> hotkeys and does not run inside the native macOS <code>.app</code> bundle — use native <code>.fm</code> save scouting or CrossOver/Whisky if you need in-game <code>F8</code> transferable list exports.</li>"
        "</ol>"
    ),
}


class _NoWheelFilter(QObject):
    """Ignore mouse-wheel events on combo boxes inside scroll areas so scrolling never mutates dropdowns."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False


class InstantTipListWidget(QListWidget):
    """QListWidget that displays item ToolTipRole instantly (0 ms delay) with smooth row hover highlighting."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.viewport().setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hover_row: int = -1

    def _on_hover_row_changed(self, _old_row: int, _new_row: int) -> None:
        pass

    def _show_instant_tip(self, pos: QPoint, global_pos: QPoint) -> None:
        item = self.itemAt(pos)
        row = self.row(item) if item is not None else -1
        if row == self._hover_row:
            return
        old_row = self._hover_row
        self._hover_row = row
        self._on_hover_row_changed(old_row, row)
        if item is not None:
            tip = item.toolTip()
            if tip:
                QToolTip.showText(global_pos + QPoint(14, 14), tip, self)
                return
        hide_tooltip_now()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._show_instant_tip(event.position().toPoint(), event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: Any) -> None:
        hide_tooltip_now()
        super().wheelEvent(event)

    def clear(self) -> None:  # type: ignore[override]
        self._hover_row = -1
        super().clear()

    def leaveEvent(self, event: QEvent) -> None:
        old_row = self._hover_row
        self._hover_row = -1
        if old_row != -1:
            self._on_hover_row_changed(old_row, -1)
        hide_tooltip_if_left(self)
        super().leaveEvent(event)


class ClickCheckListWidget(InstantTipListWidget):
    """QListWidget with instant hover tips, optional single-click exclusive mode (Ctrl+Click multi / Shift+Click range), and strong color highlight."""

    exclusiveSelected = Signal(str)  # emitted when single_click_exclusive plain-clicks a key ("" if deselected)
    batchToggleFinished = Signal()

    def __init__(self, parent: QWidget | None = None, *, single_click_exclusive: bool = False) -> None:
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.single_click_exclusive = bool(single_click_exclusive)
        self._last_row: int = -1
        self._batch_toggling: bool = False
        self.itemChanged.connect(self._style_item)

    def clear(self) -> None:  # type: ignore[override]
        self._last_row = -1
        super().clear()

    def addItem(self, item: Any) -> None:  # type: ignore[override]
        super().addItem(item)
        if isinstance(item, QListWidgetItem):
            self._style_item(item)

    def _on_hover_row_changed(self, old_row: int, new_row: int) -> None:
        for r in (old_row, new_row):
            if 0 <= r < self.count():
                it = self.item(r)
                if it is not None:
                    self._style_item(it, hovered=(r == new_row))

    def _style_item(self, item: QListWidgetItem, *, hovered: bool | None = None) -> None:
        if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
            return
        if hovered is None:
            hovered = self.row(item) == self._hover_row and self._hover_row >= 0
        checked = item.checkState() == Qt.CheckState.Checked
        is_light = self.palette().window().color().lightness() > 140
        f = item.font()
        f.setBold(checked)
        was_blocked = self.signalsBlocked()
        self.blockSignals(True)
        try:
            item.setFont(f)
            if checked:
                if hovered:
                    bg = "#bfdbfe" if is_light else "#214672"
                    fg = "#1e3a8a" if is_light else "#ffffff"
                else:
                    bg = "#dbeafe" if is_light else "#163458"
                    fg = "#1d4ed8" if is_light else "#93c5fd"
                item.setBackground(QBrush(QColor(bg)))
                item.setForeground(QBrush(QColor(fg)))
            elif hovered:
                bg = "#e2e8f0" if is_light else "#1b2330"
                fg = "#0b1220" if is_light else "#ffffff"
                item.setBackground(QBrush(QColor(bg)))
                item.setForeground(QBrush(QColor(fg)))
            else:
                item.setBackground(QBrush())
                item.setForeground(QBrush())
        finally:
            self.blockSignals(was_blocked)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if item is not None and (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                row = self.row(item)
                mods = QApplication.keyboardModifiers()
                is_shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                is_ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)

                if self.single_click_exclusive and not is_ctrl and not is_shift:
                    # Plain click: select ONLY this single item (or deselect if it was already the sole checked item)
                    checked_rows = [
                        r for r in range(self.count())
                        if self.item(r) is not None and self.item(r).checkState() == Qt.CheckState.Checked
                    ]
                    already_only = len(checked_rows) == 1 and checked_rows[0] == row
                    self.blockSignals(True)
                    for r in range(self.count()):
                        it = self.item(r)
                        if it is not None and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                            st = Qt.CheckState.Checked if (r == row and not already_only) else Qt.CheckState.Unchecked
                            if it.checkState() != st:
                                it.setCheckState(st)
                            self._style_item(it)
                    self.blockSignals(False)
                    chosen_key = "" if already_only else str(item.data(Qt.ItemDataRole.UserRole) or "")
                    self.setCurrentRow(row)
                    self.exclusiveSelected.emit(chosen_key)
                    self._last_row = row
                    event.accept()
                    return

                new_state = (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                if is_shift and 0 <= self._last_row < self.count():
                    lo, hi = sorted((self._last_row, row))
                    targets = [
                        self.item(r) for r in range(lo, min(hi + 1, self.count()))
                        if self.item(r) is not None and (self.item(r).flags() & Qt.ItemFlag.ItemIsUserCheckable)
                    ]
                    self._batch_toggling = True
                    try:
                        for it in targets:
                            if it is not None:
                                it.setCheckState(new_state)
                    finally:
                        self._batch_toggling = False
                    self.batchToggleFinished.emit()
                else:
                    item.setCheckState(new_state)
                cnt_after = self.count()
                if cnt_after > 0:
                    clamped_row = min(row, cnt_after - 1)
                    self.setCurrentRow(clamped_row)
                    self._last_row = clamped_row
                else:
                    self._last_row = -1
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)


# ─────────────────────────────────────────────────────────────────────
# 1. Searchable Multi-Select Picker (Roles / Positions / Nations / Skills)
# ─────────────────────────────────────────────────────────────────────
class MultiSelectDialog(QDialog):
    def __init__(
        self,
        title: str,
        items: list[tuple[str, str]],
        selected: list[str],
        *,
        simplify_option: tuple[str, bool] | None = None,
        single_click_exclusive: bool = False,
        tooltips: dict[str, tuple[str, str]] | None = None,
        icons: dict[str, QIcon] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 520)
        self._all_items = list(items)
        self._selected: set[str] = set(selected)
        self._group_ids: set[str] = {str(g["id"]) for g in STRICT_ROLE_GROUPS}
        self._tooltips: dict[str, tuple[str, str]] = dict(tooltips or {})
        self._icons: dict[str, QIcon] = dict(icons or {})
        self.simplify_checked: bool = bool(simplify_option[1]) if simplify_option else False
        # Track selections per mode so switching Simplified Positional <-> Individual Role preserves both automatically!
        if simplify_option is not None:
            if self.simplify_checked:
                self._sel_group: set[str] = {k for k in selected if k in self._group_ids}
                self._sel_raw: set[str] = {k for k in selected if k not in self._group_ids}
            else:
                self._sel_group = set()
                self._sel_raw = set(selected)
        else:
            self._sel_group = set()
            self._sel_raw = set(selected)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        hint_txt = (
            "Click: single (switching Positional ↔ Raw keeps both) · Ctrl+Click: multi · Shift+Click: range · Hover for details."
            if (single_click_exclusive and simplify_option is not None)
            else (
                "Click: select single · Ctrl+Click: toggle multi · Shift+Click: range · Hover for details."
                if single_click_exclusive
                else "Click: toggle · Shift+Click: range · Hover item for details."
            )
        )
        hint = QLabel(hint_txt, self)
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.chk_simplify: QCheckBox | None = None
        if simplify_option is not None:
            self.chk_simplify = QCheckBox(simplify_option[0], self)
            self.chk_simplify.setChecked(self.simplify_checked)
            self.chk_simplify.toggled.connect(self._on_simplify_toggled)
            lay.addWidget(self.chk_simplify)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search…")
        self.search.textChanged.connect(self._rebuild)
        lay.addWidget(self.search)

        self.list_w = ClickCheckListWidget(self, single_click_exclusive=single_click_exclusive)
        if self._icons:
            self.list_w.setIconSize(QSize(24, 17))
        self.list_w.itemChanged.connect(self._on_item_changed)
        self.list_w.exclusiveSelected.connect(self._on_exclusive_selected)
        lay.addWidget(self.list_w, 1)

        btns = QHBoxLayout()
        b_all = QPushButton("Select Visible", self)
        b_clr = QPushButton("Clear All", self)
        b_cancel = QPushButton("Cancel", self)
        b_ok = QPushButton("Apply", self)
        b_ok.setProperty("variant", "primary")
        b_all.clicked.connect(self._select_visible)
        b_clr.clicked.connect(self._clear_all)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        btns.addWidget(b_all)
        btns.addWidget(b_clr)
        btns.addStretch(1)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        lay.addLayout(btns)

        self._rebuild()

    def _in_group_mode(self) -> bool:
        return bool(self.chk_simplify is not None and self.chk_simplify.isChecked())

    def _sync_selected_union(self) -> None:
        self._selected = self._sel_group | self._sel_raw

    def _sync_list_checkstates(self) -> None:
        self.list_w.blockSignals(True)
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            if it is None:
                continue
            k = str(it.data(Qt.ItemDataRole.UserRole) or "")
            st = Qt.CheckState.Checked if k in self._selected else Qt.CheckState.Unchecked
            if it.checkState() != st:
                it.setCheckState(st)
            self.list_w._style_item(it)
        self.list_w.blockSignals(False)

    def _on_exclusive_selected(self, key: str) -> None:
        if self.chk_simplify is not None:
            # Plain-click replaces only the CURRENT mode's selection while preserving the other mode (Positional <-> Raw)!
            if not key:
                self._sel_group.clear()
                self._sel_raw.clear()
            elif self._in_group_mode():
                if self._sel_group == {key}:
                    self._sel_group.clear()
                    self._sel_raw.discard(key)
                else:
                    self._sel_group = {key}
            else:
                if self._sel_raw == {key}:
                    self._sel_raw.clear()
                    self._sel_group.discard(key)
                else:
                    self._sel_raw = {key}
            self._sync_selected_union()
            self._sync_list_checkstates()
        else:
            self._selected.clear()
            if key:
                self._selected.add(key)
            self._sel_raw = set(self._selected)

    def _on_simplify_toggled(self, checked: bool) -> None:
        self.simplify_checked = checked
        self._rebuild()

    def set_items(self, items: list[tuple[str, str]]) -> None:
        self._all_items = list(items)
        self._rebuild()

    def _active_items(self) -> list[tuple[str, str]]:
        if self.chk_simplify is not None and self.chk_simplify.isChecked():
            return [(g["id"], f"{g['display_id']} — {g['name']}") for g in STRICT_ROLE_GROUPS]
        return self._all_items

    def _tooltip_for(self, key: str) -> str:
        if self.chk_simplify is not None and self.chk_simplify.isChecked():
            grp = STRICT_GROUP_BY_MEMBER.get(key)
            if grp:
                return format_tooltip_html(
                    f"{grp['display_id']} · {grp['name']}",
                    f"FM27 Positional {grp['name']} rating (0-100).\nShared across: {', '.join(grp['members'])}.",
                )
        pair = self._tooltips.get(key)
        if pair:
            return format_tooltip_html(pair[0], pair[1])
        return ""

    def _rebuild(self) -> None:
        q = self.search.text().strip().lower()
        self.list_w.blockSignals(True)
        self.list_w.clear()
        for key, label in self._active_items():
            if q and q not in label.lower() and q not in key.lower():
                continue
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if key in self._selected else Qt.CheckState.Unchecked)
            if key in self._icons:
                it.setIcon(self._icons[key])
            tip = self._tooltip_for(key)
            if tip:
                it.setToolTip(tip)
            self.list_w.addItem(it)
        self.list_w.blockSignals(False)

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        k = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if item.checkState() == Qt.CheckState.Checked:
            if self._in_group_mode():
                self._sel_group.add(k)
            else:
                self._sel_raw.add(k)
        else:
            self._sel_group.discard(k)
            self._sel_raw.discard(k)
        self._sync_selected_union()

    def _select_visible(self) -> None:
        self.list_w.blockSignals(True)
        target_set = self._sel_group if self._in_group_mode() else self._sel_raw
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            it.setCheckState(Qt.CheckState.Checked)
            self.list_w._style_item(it)
            target_set.add(str(it.data(Qt.ItemDataRole.UserRole) or ""))
        self.list_w.blockSignals(False)
        self._sync_selected_union()

    def _clear_all(self) -> None:
        self._sel_group.clear()
        self._sel_raw.clear()
        self._selected.clear()
        self._rebuild()

    def selected_keys(self) -> list[str]:
        if self.chk_simplify is not None:
            ordered: list[str] = []
            seen: set[str] = set()
            for g in STRICT_ROLE_GROUPS:
                gid = str(g["id"])
                if gid in self._selected and gid not in seen:
                    ordered.append(gid)
                    seen.add(gid)
            for k, _ in self._all_items:
                if k in self._selected and k not in seen:
                    ordered.append(k)
                    seen.add(k)
            return ordered
        valid = {k for k, _ in self._active_items()}
        return [k for k, _ in self._active_items() if k in self._selected and k in valid]


# ─────────────────────────────────────────────────────────────────────
# 1b. Mini-Pitch Positions Dropdown with FM Familiarity Degrees
# ─────────────────────────────────────────────────────────────────────
# Tactical pitch layout: (canonical FM label, compact jersey tag, norm_x, norm_y)
PITCH_POSITIONS: tuple[tuple[str, str, float, float], ...] = (
    ("ST (C)", "ST",  0.50, 0.095),
    ("AM (L)", "AML", 0.20, 0.255),
    ("AM (C)", "AMC", 0.50, 0.255),
    ("AM (R)", "AMR", 0.80, 0.255),
    ("M (L)",  "ML",  0.20, 0.425),
    ("M (C)",  "MC",  0.50, 0.425),
    ("M (R)",  "MR",  0.80, 0.425),
    ("WB (L)", "WBL", 0.18, 0.595),
    ("DM",     "DM",  0.50, 0.595),
    ("WB (R)", "WBR", 0.82, 0.595),
    ("D (L)",  "DL",  0.20, 0.760),
    ("D (C)",  "DC",  0.50, 0.760),
    ("D (R)",  "DR",  0.80, 0.760),
    ("GK",     "GK",  0.50, 0.905),
)
_PITCH_SHORT_TAG: dict[str, str] = {lbl: tag for lbl, tag, _, _ in PITCH_POSITIONS}
_FAMILIARITY_CYCLE: tuple[int, ...] = (18, 15, 12, 9, 5, 2)


def _familiarity_color_for_theme(rating: int, is_light: bool) -> tuple[str, str]:
    """Return (fill_hex, text_hex) for an FM 1..20 familiarity rating respecting dark/light theme."""
    val = max(1, min(20, int(rating)))
    if is_light:
        if val >= 18:
            return "#16a34a", "#ffffff"
        if val >= 15:
            return "#65a30d", "#ffffff"
        if val >= 12:
            return "#ca8a04", "#ffffff"
        if val >= 9:
            return "#ea580c", "#ffffff"
        if val >= 5:
            return "#dc2626", "#ffffff"
        if val >= 2:
            return "#991b1b", "#ffffff"
        return "#475569", "#ffffff"
    if val >= 18:
        return "#22c55e", "#04160a"
    if val >= 15:
        return "#84cc16", "#0b1604"
    if val >= 12:
        return "#eab308", "#1a1102"
    if val >= 9:
        return "#f97316", "#1a0902"
    if val >= 5:
        return "#ef4444", "#ffffff"
    if val >= 2:
        return "#b91c1c", "#ffffff"
    return "#64748b", "#ffffff"


def _next_familiarity_cycle(current: int | None) -> int | None:
    """Advance one click through FM familiarity degrees: Off -> 18 -> 15 -> 12 -> 9 -> 5 -> 2 -> Off."""
    if current is None:
        return 18
    for threshold in _FAMILIARITY_CYCLE:
        if current >= threshold:
            idx = _FAMILIARITY_CYCLE.index(threshold)
            return _FAMILIARITY_CYCLE[idx + 1] if idx + 1 < len(_FAMILIARITY_CYCLE) else None
    return None


_SHORT_TO_CANON_POS: dict[str, str] = {
    "GK": "GK",
    "DC": "D (C)",
    "DL": "D (L)",
    "DR": "D (R)",
    "WBL": "WB (L)",
    "WBR": "WB (R)",
    "DM": "DM",
    "MC": "M (C)",
    "ML": "M (L)",
    "MR": "M (R)",
    "AMC": "AM (C)",
    "AML": "AM (L)",
    "AMR": "AM (R)",
    "ST": "ST (C)",
}
_CANON_TO_SHORT_POS: dict[str, str] = {v.upper(): k for k, v in _SHORT_TO_CANON_POS.items()}


def _parse_stats_shorthand_positions(raw: str) -> set[str]:
    """Parse shorthand ('DC,ST,AML'), canonical ('D (C):15,ST (C):18'), compact ('D(C):15'), or FM multi-pos ('D (RL)') into _STATS_POS_ORDER codes."""
    parsed = core_analyze.parse_position_specs(raw, default_min=15)
    out: set[str] = set()
    for canon in parsed:
        sc = _CANON_TO_SHORT_POS.get(canon.upper())
        if sc:
            out.add(sc)
    return out


def parse_position_spec_str(raw: str, default_min: int = 15) -> dict[str, int]:
    """Parse 'ST (C):18,AM (L):12', lowercase/compact canonicals, FM multi-positions ('D (RL)', 'AM (RLC)'), or shorthand ('ST,AML') into {canonical_pos: min_1_20}."""
    parsed = core_analyze.parse_position_specs(raw, default_min=default_min)
    return {lbl: mv for lbl, mv in parsed.items() if lbl in POS_INDEX}


def format_position_spec_str(pos_mins: dict[str, int]) -> str:
    """Serialize {canonical_pos: min_1_20} into stable tactical-order 'ST (C):18,AM (L):12' string."""
    ordered: list[str] = []
    seen: set[str] = set()
    for lbl, _tag, _nx, _ny in PITCH_POSITIONS:
        if lbl in pos_mins:
            mv = max(1, min(20, int(pos_mins[lbl])))
            ordered.append(f"{lbl}:{mv}")
            seen.add(lbl)
    for lbl, mv in pos_mins.items():
        if lbl not in seen and lbl in POS_INDEX:
            ordered.append(f"{lbl}:{max(1, min(20, int(mv)))}")
    return ",".join(ordered)


class MiniPitchWidget(QWidget):
    """Interactive QPainter mini football pitch with jersey icons that cycle FM familiarity degrees."""

    selectionChanged = Signal()
    positionFocused = Signal(str, int)  # (pos_label, rating) — empty pos_label if none focused

    def __init__(
        self,
        pos_mins: dict[str, int],
        palette: dict[str, Any],
        parent: QWidget | None = None,
        *,
        zoom_pct: int = 100,
    ) -> None:
        super().__init__(parent)
        self._z = max(1.0, min(1.45, float(zoom_pct) / 100.0))
        self.setFixedSize(int(round(332 * self._z)), int(round(432 * self._z)))
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._palette = palette
        self._is_light = palette.get("key") == "daylight"
        self._pos_mins: dict[str, int] = {
            k: max(1, min(20, int(v))) for k, v in (pos_mins or {}).items() if k in POS_INDEX
        }
        self._focused_pos: str | None = next(iter(self._pos_mins), None)
        self._hover_pos: str | None = None

    def pos_mins(self) -> dict[str, int]:
        return dict(self._pos_mins)

    def focused_pos(self) -> str | None:
        return self._focused_pos if (self._focused_pos in self._pos_mins) else None

    def clear_focus(self) -> None:
        if self._focused_pos is not None:
            self._focused_pos = None
            self.update()
            self.positionFocused.emit("", 0)

    def set_focused_rating(self, rating: int) -> None:
        if self._focused_pos and self._focused_pos in self._pos_mins:
            val = max(1, min(20, int(rating)))
            if self._pos_mins[self._focused_pos] != val:
                self._pos_mins[self._focused_pos] = val
                self.update()
                self.selectionChanged.emit()

    def clear_all(self) -> None:
        self._pos_mins.clear()
        self._focused_pos = None
        self.update()
        self.selectionChanged.emit()
        self.positionFocused.emit("", 0)

    def click_position(self, pos_label: str, *, right_click: bool = False) -> None:
        """Cycle a position's FM familiarity degree (or clear on right-click)."""
        if pos_label not in POS_INDEX:
            return
        if right_click:
            if pos_label in self._pos_mins:
                self._pos_mins.pop(pos_label, None)
                if self._focused_pos == pos_label:
                    self._focused_pos = next(iter(self._pos_mins), None)
                self.update()
                self.selectionChanged.emit()
                if self._focused_pos:
                    self.positionFocused.emit(self._focused_pos, self._pos_mins[self._focused_pos])
                else:
                    self.positionFocused.emit("", 0)
            return

        cur = self._pos_mins.get(pos_label)
        nxt = _next_familiarity_cycle(cur)
        if nxt is None:
            self._pos_mins.pop(pos_label, None)
            if self._focused_pos == pos_label:
                self._focused_pos = next(iter(self._pos_mins), None)
        else:
            self._pos_mins[pos_label] = nxt
            self._focused_pos = pos_label
        self.update()
        self.selectionChanged.emit()
        if self._focused_pos and self._focused_pos in self._pos_mins:
            self.positionFocused.emit(self._focused_pos, self._pos_mins[self._focused_pos])
        else:
            self.positionFocused.emit("", 0)

    def _pitch_rect(self) -> QRectF:
        return QRectF(8.0, 8.0, self.width() - 16.0, self.height() - 16.0)

    def _jersey_center(self, nx: float, ny: float) -> QPointF:
        pr = self._pitch_rect()
        return QPointF(pr.left() + nx * pr.width(), pr.top() + ny * pr.height())

    def _hit_test(self, pt: QPointF) -> str | None:
        best_lbl: str | None = None
        rad = 33.0 * self._z
        best_d2 = rad * rad
        for lbl, _tag, nx, ny in PITCH_POSITIONS:
            c = self._jersey_center(nx, ny)
            dx = pt.x() - c.x()
            dy = pt.y() - c.y()
            d2 = dx * dx + dy * dy
            if d2 <= best_d2:
                best_d2 = d2
                best_lbl = lbl
        return best_lbl

    @staticmethod
    def _jersey_path(cx: float, cy: float, s: float = 1.32) -> QPainterPath:
        """Build a crisp scaled football jersey silhouette centered at (cx, cy)."""
        top = cy - 17.5 * s
        bot = cy + 17.5 * s
        p = QPainterPath()
        p.moveTo(cx - 5.4 * s, top)
        p.quadTo(cx, top + 4.6 * s, cx + 5.4 * s, top)
        p.lineTo(cx + 13.8 * s, top + 1.2 * s)
        p.lineTo(cx + 22.8 * s, top + 9.2 * s)
        p.lineTo(cx + 18.4 * s, top + 16.2 * s)
        p.lineTo(cx + 14.4 * s, top + 13.0 * s)
        p.lineTo(cx + 14.4 * s, bot)
        p.lineTo(cx - 14.4 * s, bot)
        p.lineTo(cx - 14.4 * s, top + 13.0 * s)
        p.lineTo(cx - 18.4 * s, top + 16.2 * s)
        p.lineTo(cx - 22.8 * s, top + 9.2 * s)
        p.lineTo(cx - 13.8 * s, top + 1.2 * s)
        p.closeSubpath()
        return p

    def mousePressEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        if hit is not None:
            if event.button() == Qt.MouseButton.RightButton:
                self.click_position(hit, right_click=True)
                event.accept()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                self.click_position(hit, right_click=False)
                self._show_pos_tooltip(hit, event.globalPosition().toPoint())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton) and self._hit_test(event.position()) is not None:
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        if hit != self._hover_pos:
            self._hover_pos = hit
            self.update()
            if hit is not None:
                self._show_pos_tooltip(hit, event.globalPosition().toPoint())
            else:
                hide_tooltip_now()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hover_pos is not None:
            self._hover_pos = None
            self.update()
        hide_tooltip_if_left(self)
        super().leaveEvent(event)

    def _show_pos_tooltip(self, pos_label: str, gpos: QPoint) -> None:
        cur = self._pos_mins.get(pos_label)
        if cur is not None:
            deg_lbl, deg_col = familiarity_degree_info(cur)
            nxt = _next_familiarity_cycle(cur)
            if nxt is not None:
                n_lbl, _ = familiarity_degree_info(nxt)
                nxt_line = f"Left-click: switch to {n_lbl} ({nxt}+)"
            else:
                nxt_line = "Left-click: turn Off"
            tip = format_tooltip_html(
                f"{pos_label} · {deg_lbl} ({cur}+)",
                f"{nxt_line}\nRight-click: clear immediately\nUse slider/input on the right for exact 1–20.",
                title_color=deg_col,
            )
        else:
            tip = format_tooltip_html(
                f"{pos_label} — Not filtered",
                "Left-click: select Natural (18+)\nClick again to cycle: Accomplished (15+) → Competent (12+) → Unconvincing (9+) → Awkward (5+) → Makeshift (2+) → Off",
            )
        QToolTip.showText(gpos + QPoint(14, 14), tip, self)

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pr = self._pitch_rect()

        # Clip to rounded pitch bounds
        clip = QPainterPath()
        clip.addRoundedRect(pr, 9.0, 9.0)
        p.save()
        p.setClipPath(clip)

        # Turf stripes
        n_stripes = 8
        sh = pr.height() / n_stripes
        c_a = QColor("#d6eedd" if self._is_light else "#0c2016")
        c_b = QColor("#cae7d3" if self._is_light else "#10281c")
        for i in range(n_stripes):
            p.fillRect(QRectF(pr.left(), pr.top() + i * sh, pr.width(), sh + 1.0), c_a if i % 2 == 0 else c_b)

        # Pitch markings
        line_col = QColor(255, 255, 255, 210) if self._is_light else QColor(255, 255, 255, 44)
        p.setPen(QPen(line_col, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        inset = pr.adjusted(7.0, 7.0, -7.0, -7.0)
        p.drawRect(inset)
        mid_y = inset.center().y()
        p.drawLine(QPointF(inset.left(), mid_y), QPointF(inset.right(), mid_y))
        p.drawEllipse(inset.center(), 28.0, 28.0)
        p.setBrush(line_col)
        p.drawEllipse(inset.center(), 2.2, 2.2)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # Top & bottom penalty areas + 6-yard boxes
        pen_w = inset.width() * 0.56
        pen_h = inset.height() * 0.145
        six_w = inset.width() * 0.28
        six_h = inset.height() * 0.055
        cx = inset.center().x()
        p.drawRect(QRectF(cx - pen_w / 2.0, inset.top(), pen_w, pen_h))
        p.drawRect(QRectF(cx - six_w / 2.0, inset.top(), six_w, six_h))
        p.drawRect(QRectF(cx - pen_w / 2.0, inset.bottom() - pen_h, pen_w, pen_h))
        p.drawRect(QRectF(cx - six_w / 2.0, inset.bottom() - six_h, six_w, six_h))
        p.restore()

        # Outer pitch border
        border_col = QColor("#86b898" if self._is_light else "#1f3c2d")
        p.setPen(QPen(border_col, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pr, 9.0, 9.0)

        # Draw all 14 jersey icons (scaled crisply with app zoom)
        js = 1.32 * self._z
        f_tag = QFont(self.font())
        f_tag.setPixelSize(max(12, int(round(13 * self._z))))
        f_tag.setBold(True)
        f_tag_3 = QFont(self.font())
        f_tag_3.setPixelSize(max(11, int(round(12 * self._z))))
        f_tag_3.setBold(True)
        f_badge = QFont(self.font())
        f_badge.setPixelSize(max(10, int(round(11 * self._z))))
        f_badge.setBold(True)

        for lbl, tag, nx, ny in PITCH_POSITIONS:
            c = self._jersey_center(nx, ny)
            val = self._pos_mins.get(lbl)
            is_sel = val is not None
            is_hov = self._hover_pos == lbl
            is_foc = self._focused_pos == lbl and is_sel
            jpath = self._jersey_path(c.x(), c.y(), js)
            tag_font = f_tag_3 if len(tag) >= 3 else f_tag

            # Subtle focus halo on the active jersey being synced with the vertical slider
            if is_foc:
                fill_hex, _ = _familiarity_color_for_theme(val, self._is_light)
                halo = QColor(fill_hex)
                halo.setAlpha(95)
                p.setPen(QPen(halo, 3.8 * self._z))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(jpath)

            if is_sel:
                fill_hex, txt_hex = _familiarity_color_for_theme(val, self._is_light)
                fill_c = QColor(fill_hex)
                if is_hov:
                    fill_c = fill_c.lighter(112)
                edge_c = QColor("#ffffff" if (is_foc or is_hov) else ("#0f172a" if self._is_light else "#041008"))
                edge_c.setAlpha(225 if (is_foc or is_hov) else 165)
                p.setBrush(fill_c)
                p.setPen(QPen(edge_c, 1.5))
                p.drawPath(jpath)

                p.setFont(tag_font)
                p.setPen(QColor(txt_hex))
                p.drawText(QRectF(c.x() - 22.0 * self._z, c.y() - 16.5 * self._z, 44.0 * self._z, 19.0 * self._z), Qt.AlignmentFlag.AlignCenter, tag)

                # Compact readable numeric familiarity badge on lower jersey hem (e.g. "18+")
                badge_txt = f"{val}+"
                bw = 30.0 * self._z
                bh = 15.0 * self._z
                b_rect = QRectF(c.x() - bw / 2.0, c.y() + 5.5 * self._z, bw, bh)
                p.setBrush(QColor(8, 12, 18, 205))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(b_rect, 4.0, 4.0)
                p.setFont(f_badge)
                p.setPen(QColor("#ffffff"))
                p.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)
            else:
                if self._is_light:
                    bg_c = QColor(255, 255, 255, 235 if is_hov else 204)
                    bd_c = QColor("#1d64d8" if is_hov else "#64748b")
                    fg_c = QColor("#0f172a" if is_hov else "#334155")
                else:
                    bg_c = QColor(34, 48, 62, 230) if is_hov else QColor(16, 26, 33, 205)
                    bd_c = QColor(96, 165, 250, 225) if is_hov else QColor(255, 255, 255, 76)
                    fg_c = QColor("#f8fafc" if is_hov else "#b4c3d6")
                p.setBrush(bg_c)
                p.setPen(QPen(bd_c, 1.4 if is_hov else 1.15))
                p.drawPath(jpath)

                p.setFont(tag_font)
                p.setPen(fg_c)
                p.drawText(QRectF(c.x() - 22.0 * self._z, c.y() - 9.5 * self._z, 44.0 * self._z, 20.0 * self._z), Qt.AlignmentFlag.AlignCenter, tag)

        p.end()


class PositionsPitchPopup(QDialog):
    """Sleek dropdown popup combining the 14-position Mini Pitch with FM familiarity cycling and vertical 1–20 control."""

    def __init__(
        self,
        pos_mins: dict[str, int],
        min_position_rating: int,
        palette: dict[str, Any],
        parent: QWidget | None = None,
        *,
        zoom_pct: int = 100,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self._palette = palette
        self._is_light = palette.get("key") == "daylight"
        want_z = max(1.0, min(1.45, float(zoom_pct) / 100.0))
        scr = (parent.screen() if parent is not None else None) or QGuiApplication.primaryScreen()
        if scr is not None:
            avail_h = scr.availableGeometry().height()
            if avail_h > 0:
                max_z = max(0.85, (avail_h - 115.0) / 432.0)
                want_z = min(want_z, max_z)
        self._z = want_z
        eff_zoom = int(round(self._z * 100.0))
        self._initial_min_pos = max(1, min(20, int(min_position_rating)))
        self._min_pos_rating = self._initial_min_pos
        self._min_pos_changed = False
        self._syncing_rail = False
        self._toggle_anchors: tuple[QWidget, ...] = ()
        self._swallowed_anchor_click: bool = False
        self.dismissed_on_anchor: QWidget | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        card = QFrame(self)
        card.setObjectName("PitchPopupCard")
        card.setStyleSheet(
            f"QFrame#PitchPopupCard {{ background-color: {palette.get('panel', '#0b0e14')}; "
            f"border: 1px solid {palette.get('line', '#1f2937')}; border-radius: 10px; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 12, 12, 12)
        cl.setSpacing(10)

        # Main row: Mini Pitch (left) + Vertical Familiarity Rail (right)
        body = QHBoxLayout()
        body.setSpacing(12)

        self.pitch = MiniPitchWidget(pos_mins, palette, card, zoom_pct=eff_zoom)
        self.pitch.selectionChanged.connect(self._update_footer)
        self.pitch.positionFocused.connect(self._on_pitch_focused)
        body.addWidget(self.pitch)

        # Right vertical familiarity strip (zoom-scaled, clearly legible)
        rail_frame = QFrame(card)
        rail_frame.setFixedWidth(int(round(138 * self._z)))
        rail_frame.setStyleSheet(
            f"QFrame {{ background-color: {palette.get('panel2', '#070a0f')}; "
            f"border: 1px solid {palette.get('line_soft', '#141b24')}; border-radius: 8px; }}"
        )
        rl = QVBoxLayout(rail_frame)
        rl.setContentsMargins(10, 10, 10, 10)
        rl.setSpacing(8)
        rl.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self._px_sm = max(11, int(round(12 * self._z)))
        self._px_md = max(12, int(round(13 * self._z)))
        self._px_lg = max(14, int(round(15 * self._z)))

        self.lbl_rail_target = QLabel("Min Fam", rail_frame)
        self.lbl_rail_target.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_rail_target.setStyleSheet(
            f"color: {palette.get('text_strong', '#ffffff')}; font-size: {self._px_md}px; font-weight: 700; border: none; background: transparent;"
        )
        rl.addWidget(self.lbl_rail_target)

        self.lbl_degree = QLabel("Accomplished", rail_frame)
        self.lbl_degree.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_degree.setMinimumHeight(int(round(28 * self._z)))
        rl.addWidget(self.lbl_degree)

        fam_tip = format_tooltip_html(
            "Position Familiarity Threshold (1–20)",
            "Controls FM's familiarity degree threshold (1–20).\n\n"
            "• When a pitch jersey is selected, the slider/box fine-tunes ONLY that position's filter minimum (without altering your saved global setting).\n"
            "• When editing 'Global Min' (no jersey focused, or click 'Global: N+' below), the slider/box updates your saved Natural/Playable Position threshold (used for the Positions column and persisted in config & profiles).\n\n"
            "FM Degrees: Natural (18–20) · Accomplished (15–17) · Competent (12–14) · Unconvincing (9–11) · Awkward (5–8) · Makeshift (2–4)",
        )

        self.sl_fam = QSlider(Qt.Orientation.Vertical, rail_frame)
        self.sl_fam.setRange(1, 20)
        self.sl_fam.setSingleStep(1)
        self.sl_fam.setPageStep(3)
        self.sl_fam.setFixedSize(int(round(34 * self._z)), int(round(224 * self._z)))
        self.sl_fam.setToolTip(fam_tip)
        self.sl_fam.valueChanged.connect(self._on_slider_changed)
        rl.addWidget(self.sl_fam, 0, Qt.AlignmentFlag.AlignHCenter)

        self.sp_fam = QSpinBox(rail_frame)
        self.sp_fam.setRange(1, 20)
        self.sp_fam.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_fam.setFixedSize(int(round(78 * self._z)), int(round(34 * self._z)))
        self.sp_fam.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sp_bg = "#ffffff" if self._is_light else "#111824"
        sp_bd = "#94a3b8" if self._is_light else "#334155"
        sp_fg = "#0f172a" if self._is_light else "#f8fafc"
        self.sp_fam.setStyleSheet(
            f"QSpinBox {{ font-size: {self._px_lg}px; font-weight: 700; "
            f"background-color: {sp_bg}; color: {sp_fg}; border: 1px solid {sp_bd}; border-radius: 6px; padding: 2px 6px; }}"
        )
        self.sp_fam.setToolTip(fam_tip)
        self.sp_fam.valueChanged.connect(self._on_spin_changed)
        rl.addWidget(self.sp_fam, 0, Qt.AlignmentFlag.AlignHCenter)

        self.btn_global_min = QPushButton("", rail_frame)
        self.btn_global_min.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_global_min.setAutoDefault(False)
        self.btn_global_min.setDefault(False)
        self.btn_global_min.setToolTip(
            format_tooltip_html(
                "Edit Saved Global Min Familiarity",
                "Click to switch the slider/box to edit your saved global Min Position Familiarity (1–20) without clearing your selected pitch filters.",
            )
        )
        self.btn_global_min.clicked.connect(self._focus_global_min)
        rl.addWidget(self.btn_global_min)

        body.addWidget(rail_frame)
        cl.addLayout(body)

        # Compact footer
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.lbl_summary = QLabel("", card)
        self.lbl_summary.setObjectName("MutedLabel")
        btn_h = max(30, int(round(32 * self._z)))
        self.btn_clear = QPushButton("Clear", card)
        self.btn_clear.setFixedHeight(btn_h)
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_apply = QPushButton("Apply", card)
        self.btn_apply.setProperty("variant", "primary")
        self.btn_apply.setFixedHeight(btn_h)
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        foot.addWidget(self.lbl_summary, 1)
        foot.addWidget(self.btn_clear)
        foot.addWidget(self.btn_apply)
        cl.addLayout(foot)

        outer.addWidget(card)
        self.adjustSize()

        # Sync initial rail value from focused jersey (if any) or saved min_position_rating
        foc = self.pitch.focused_pos()
        if foc:
            self._set_rail_visual(self.pitch.pos_mins()[foc], foc)
        else:
            self._set_rail_visual(self._min_pos_rating, "")
        self._update_footer()

    def popup_under(self, anchor: QWidget, *, toggle_anchors: tuple[QWidget, ...] = ()) -> int:
        """Position cleanly below anchor widget clamped within screen bounds and exec()."""
        seen: list[QWidget] = []
        for w in (anchor, *toggle_anchors):
            if w is not None and w not in seen:
                seen.append(w)
        self._toggle_anchors = tuple(seen)
        self._swallowed_anchor_click = True
        self.dismissed_on_anchor = None
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self.adjustSize()
        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
        screen = anchor.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            ag = screen.availableGeometry()
            x = max(ag.left() + 6, min(pos.x(), ag.right() - self.width() - 6))
            y = pos.y()
            if y + self.height() > ag.bottom() - 6:
                y = max(ag.top() + 6, anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4)
            pos = QPoint(x, y)
        self.move(pos)
        return self.exec()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.rect().contains(event.position().toPoint()):
            gpos = event.globalPosition().toPoint()
            for w in self._toggle_anchors:
                try:
                    if w is not None and w.isVisible():
                        w_rect = QRect(w.mapToGlobal(QPoint(0, 0)), w.size())
                        if w_rect.contains(gpos):
                            self.dismissed_on_anchor = w
                            break
                except RuntimeError:
                    pass
            event.accept()
            self.reject()
            return
        super().mousePressEvent(event)

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)

    def _set_rail_visual(self, val: int, focus_lbl: str) -> None:
        v = max(1, min(20, int(val)))
        deg_lbl, _raw_hex = familiarity_degree_info(v)
        fill_hex, _txt_hex = _familiarity_color_for_theme(v, self._is_light)
        c = QColor(fill_hex)
        self._syncing_rail = True
        try:
            self.sl_fam.setValue(v)
            self.sp_fam.setValue(v)
        finally:
            self._syncing_rail = False

        self.lbl_rail_target.setText(_PITCH_SHORT_TAG.get(focus_lbl, focus_lbl) if focus_lbl else "Global Min")
        self.lbl_degree.setText(deg_lbl)
        self.lbl_degree.setStyleSheet(
            f"color: {fill_hex}; "
            f"background-color: rgba({c.red()}, {c.green()}, {c.blue()}, {28 if self._is_light else 34}); "
            f"border: 1px solid rgba({c.red()}, {c.green()}, {c.blue()}, 160); "
            f"border-radius: 6px; font-size: {self._px_md}px; font-weight: 700; padding: 3px 8px;"
        )
        groove_bg = "#cbd5e1" if self._is_light else "#1e293b"
        groove_bd = "#94a3b8" if self._is_light else "#334155"
        handle_bg = "#ffffff"
        self.sl_fam.setStyleSheet(
            f"QSlider::groove:vertical {{ width: 8px; background: {groove_bg}; border: 1px solid {groove_bd}; border-radius: 4px; }}"
            f"QSlider::add-page:vertical {{ background: {fill_hex}; border-radius: 4px; }}"
            f"QSlider::sub-page:vertical {{ background: {groove_bg}; border-radius: 4px; }}"
            f"QSlider::handle:vertical {{ height: 18px; width: 18px; margin: 0 -6px; border-radius: 9px; "
            f"background: {handle_bg}; border: 2px solid {fill_hex}; }}"
        )
        self.btn_global_min.setText(f"Global: {self._min_pos_rating}+")
        if focus_lbl:
            self.btn_global_min.setStyleSheet(
                f"QPushButton {{ color: {self._palette.get('muted', '#96a4b8')}; font-size: {self._px_sm}px; "
                f"background: transparent; border: 1px solid {self._palette.get('line', '#1f2937')}; border-radius: 5px; padding: 3px 6px; min-height: 0px; }}"
                f"QPushButton:hover {{ color: {self._palette.get('text_strong', '#ffffff')}; border-color: {self._palette.get('accent', '#60a5fa')}; }}"
            )
        else:
            acc = self._palette.get("accent", "#60a5fa")
            self.btn_global_min.setStyleSheet(
                f"QPushButton {{ color: {acc}; font-size: {self._px_sm}px; font-weight: 700; "
                f"background: transparent; border: 1px solid {acc}; border-radius: 5px; padding: 3px 6px; min-height: 0px; }}"
            )

    def _focus_global_min(self) -> None:
        self.pitch.clear_focus()
        self._set_rail_visual(self._min_pos_rating, "")

    def _on_apply_clicked(self) -> None:
        self.sp_fam.interpretText()
        self.accept()

    def _on_pitch_focused(self, pos_lbl: str, rating: int) -> None:
        if pos_lbl and rating > 0:
            self._set_rail_visual(rating, pos_lbl)
        else:
            self._set_rail_visual(self._min_pos_rating, "")

    def _apply_rail_user_change(self, val: int) -> None:
        v = max(1, min(20, int(val)))
        foc = self.pitch.focused_pos()
        if foc:
            self.pitch.set_focused_rating(v)
            self._set_rail_visual(v, foc)
        else:
            self._min_pos_rating = v
            self._min_pos_changed = True
            self._set_rail_visual(v, "")
        self._update_footer()

    def _on_slider_changed(self, val: int) -> None:
        if self._syncing_rail:
            return
        self._apply_rail_user_change(val)

    def _on_spin_changed(self, val: int) -> None:
        if self._syncing_rail:
            return
        self._apply_rail_user_change(val)

    def _on_clear(self) -> None:
        self.pitch.clear_all()
        self._set_rail_visual(self._min_pos_rating, "")
        self._update_footer()

    def _update_footer(self) -> None:
        pm = self.pitch.pos_mins()
        if not pm:
            self.lbl_summary.setText("Click jersey to cycle · Right-click clear")
        elif len(pm) == 1:
            k, v = next(iter(pm.items()))
            deg, _ = familiarity_degree_info(v)
            self.lbl_summary.setText(f"{_PITCH_SHORT_TAG.get(k, k)} · {deg} ({v}+)")
        else:
            self.lbl_summary.setText(f"{len(pm)} positions selected")

    def selected_position_mins(self) -> dict[str, int]:
        return self.pitch.pos_mins()

    def min_position_rating(self) -> int:
        return self._min_pos_rating

    def min_position_rating_changed(self) -> bool:
        return self._min_pos_changed and (self._min_pos_rating != self._initial_min_pos)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._on_apply_clicked()
            return
        super().keyPressEvent(event)


# ─────────────────────────────────────────────────────────────────────
# 2. Quick & Advanced Filters + Saved "Quick Filter Filters"
# ─────────────────────────────────────────────────────────────────────
class QuickFiltersDialog(QDialog):
    """Full Quick & Advanced Filters dialog with saved Quick Filter Filters (logic/quick_filters/)."""

    def __init__(
        self,
        state: Any,
        *,
        adv_filters: dict[str, Any],
        qf_fields: dict[str, str],
        scope: str,
        pos_str: str,
        skills_catalog: list[dict[str, Any]],
        privacy: dict[str, Any],
        currency: str,
        height_unit: str = "cm",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quick & Advanced Filters")
        screen = parent.screen() if parent is not None else None
        if screen is not None:
            av = screen.availableGeometry()
            self.resize(min(1040, av.width() - 40), min(670, av.height() - 48))
        else:
            self.resize(1000, 650)
        self.state = state
        self.privacy = dict(privacy or {})
        self.skills_catalog = list(skills_catalog)
        self.currency = currency
        self.height_unit = str(height_unit or "cm")
        self._scope = scope
        self._scope_locked: bool = str(scope or "").strip().lower() == "shortlist"
        self._pos_str = pos_str
        self._suppress_summary: bool = False
        self._selected_skill_ids: list[int] = [
            int(str(x)) for x in (adv_filters.get("skill_ids") or [])
            if not isinstance(x, bool) and str(x).isascii() and str(x).isdigit()
        ]
        self._fields: dict[str, QLineEdit] = {}
        self._field_groups: list[tuple[str, str, str]] = []
        self._skill_name_by_id: dict[int, str] = {
            int(str(s["id"])): str(s.get("name") or s["id"])
            for s in self.skills_catalog
            if not isinstance(s.get("id", ""), bool) and str(s.get("id", "")).isascii() and str(s.get("id", "")).isdigit()
        }
        self._result_data: dict[str, Any] | None = None

        self._build_ui()
        self._refresh_privacy_field_states()
        self._load_values(adv_filters, qf_fields)
        self._refresh_saved_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Saved Quick Filter Filters bar
        sbar = QFrame(self)
        sbar.setObjectName("Card")
        sl = QHBoxLayout(sbar)
        sl.setContentsMargins(10, 6, 10, 6)
        sl.setSpacing(6)
        sl.addWidget(QLabel("Quick Filter Filters:", sbar))
        self.cb_saved = QComboBox(sbar)
        self.cb_saved.setMinimumWidth(200)
        sl.addWidget(self.cb_saved, 1)
        b_load = QPushButton("Load", sbar)
        b_save = QPushButton("Save…", sbar)
        b_save.setProperty("variant", "primary")
        b_ren = QPushButton("Rename…", sbar)
        b_del = QPushButton("Delete", sbar)
        b_del.setProperty("variant", "danger")
        b_load.clicked.connect(self._load_saved_qf)
        b_save.clicked.connect(self._save_qf)
        b_ren.clicked.connect(self._rename_qf)
        b_del.clicked.connect(self._delete_qf)
        for b in (b_load, b_save, b_ren, b_del):
            sl.addWidget(b)
        root.addWidget(sbar)

        # Quick Specs row
        qrow = QHBoxLayout()
        qrow.setSpacing(6)
        qrow.addWidget(QLabel("Quick Specs:", self))
        for lbl, key in (
            ("Wonderkids (U21)", "wonderkid"),
            ("Prime First-Team", "prime"),
            ("Free / Expiring 6m", "expiring"),
            ("Physical Monsters", "physical"),
            ("Reset All", "reset"),
        ):
            b = QPushButton(lbl, self)
            b.clicked.connect(lambda _c=False, k=key: self._apply_spec(k))
            qrow.addWidget(b)
        qrow.addStretch(1)
        root.addLayout(qrow)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setMinimumWidth(0)
        blay = QVBoxLayout(body)
        blay.setContentsMargins(2, 2, 2, 8)
        blay.setSpacing(10)

        # Helper: compact paired [Min] – [Max] widget
        self._range_pairs: list[tuple[QLineEdit, QLineEdit, str | None, str, str]] = []

        def _make_range_pair(
            parent_w: QWidget,
            k_min: str,
            k_max: str,
            *,
            summary_label: str = "",
            priv_col: str | None = None,
            ph_min: str = "Min",
            ph_max: str = "Max",
        ) -> QWidget:
            wrap = QWidget(parent_w)
            hl = QHBoxLayout(wrap)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(4)
            le_min = QLineEdit(wrap)
            le_max = QLineEdit(wrap)
            le_min.setMinimumWidth(46)
            le_max.setMinimumWidth(46)
            le_min.setAlignment(Qt.AlignmentFlag.AlignCenter)
            le_max.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._range_pairs.append((le_min, le_max, priv_col, ph_min, ph_max))
            self._apply_range_pair_privacy(le_min, le_max, priv_col, ph_min, ph_max)
            dash = QLabel("–", wrap)
            dash.setObjectName("MutedLabel")
            hl.addWidget(le_min, 1)
            hl.addWidget(dash)
            hl.addWidget(le_max, 1)
            self._fields[k_min] = le_min
            self._fields[k_max] = le_max
            self._field_groups.append((summary_label or k_min, k_min, k_max))
            le_min.textChanged.connect(self._update_active_summary)
            le_max.textChanged.connect(self._update_active_summary)
            return wrap

        # Card 1: Age, Ability, Potential & Finances (smart paired Min / Max rows!)
        c1 = QFrame(body)
        c1.setObjectName("Card")
        g1 = QGridLayout(c1)
        g1.setHorizontalSpacing(10)
        g1.setVerticalSpacing(6)
        t1 = QLabel("Age, Ability, Potential & Finances (Min – Max)", c1)
        t1.setObjectName("CardTitle")
        g1.addWidget(t1, 0, 0, 1, 6)

        ht_lbl = "Height (ft)" if self.height_unit == "ft" else "Height (cm)"
        ht_ph_min = "6'0\"" if self.height_unit == "ft" else "Min"
        ht_ph_max = "6'5\"" if self.height_unit == "ft" else "Max"
        specs1 = [
            ("age_min", "age_max", "Age", None, "Min", "Max"),
            ("ca_min", "ca_max", "CA", "ca", "Min", "Max"),
            ("pa_min", "pa_max", "PA", "pa", "Min", "Max"),
            ("gap_min", "gap_max", "Gap", "gap", "Min", "Max"),
            ("dev_min", "dev_max", "Dev%", "dev_pct", "Min", "Max"),
            ("proj_min", "proj_max", "Proj CA", "proj_ca", "Min", "Max"),
            ("val_min", "val_max", f"Value ({self.currency})", None, "Min", "e.g. 20M"),
            ("wage_min", "wage_max", f"Wage/yr ({self.currency})", None, "Min", "e.g. 3M"),
            ("rc_min", "rc_max", f"Rel. Clause ({self.currency})", None, "Min", "e.g. 20M"),
            ("height_min", "height_max", ht_lbl, None, ht_ph_min, ht_ph_max),
        ]
        for c in (1, 3, 5):
            g1.setColumnStretch(c, 1)
        for idx, (k_min, k_max, label, priv_col, ph_lo, ph_hi) in enumerate(specs1):
            r_i = 1 + idx // 3
            c_i = (idx % 3) * 2
            lbl = QLabel(label + ":", c1)
            lbl.setObjectName("MutedLabel")
            g1.addWidget(lbl, r_i, c_i)
            g1.addWidget(
                _make_range_pair(
                    c1, k_min, k_max,
                    summary_label=label.split(" (")[0],
                    priv_col=priv_col, ph_min=ph_lo, ph_max=ph_hi,
                ),
                r_i, c_i + 1,
            )
        blay.addWidget(c1)

        # Card 2: Contract, Loan, Foot, Eligibility & Gender
        c2 = QFrame(body)
        c2.setObjectName("Card")
        g2 = QGridLayout(c2)
        g2.setHorizontalSpacing(10)
        g2.setVerticalSpacing(6)
        t2 = QLabel("Contract, Loan, Foot & Eligibility", c2)
        t2.setObjectName("CardTitle")
        g2.addWidget(t2, 0, 0, 1, 4)

        self.chk_free = QCheckBox("Free Transfers Only (Unattached)", c2)
        self.cb_loan = QComboBox(c2)
        self.cb_loan.addItem("All Players (Include Loans)", "")
        self.cb_loan.addItem("Exclude Loaned-Out / External Loans", "exclude")
        self.cb_loan.addItem("On Loan Only", "only")

        self.cb_expiry = QComboBox(c2)
        self.cb_expiry.addItem("Any Contract Expiry", "")
        self.cb_expiry.addItem("Expiring within 6 months", "exp_6")
        self.cb_expiry.addItem("Expiring within 12 months", "exp_12")
        self.cb_expiry.addItem("Free or Expiring within 6 months", "free_or_6")
        self.cb_expiry.addItem("Free or Expiring within 12 months", "free_or_12")

        self.cb_foot = QComboBox(c2)
        self.cb_foot.addItem("Any Foot", "")
        self.cb_foot.addItem("Strong Left Foot (15+)", "left")
        self.cb_foot.addItem("Strong Right Foot (15+)", "right")
        self.cb_foot.addItem("Either / Both Feet (15+)", "both")
        self.cb_foot.addItem("Left Dominant", "left_dom")
        self.cb_foot.addItem("Right Dominant", "right_dom")

        self.cb_hg = QComboBox(c2)
        self.cb_hg.addItem("Any Homegrown Status", "")
        self.cb_hg.addItem("Trained in Nation (My Club's Nation)", "nation")
        self.cb_hg.addItem("Trained at Club (My Club)", "club")
        self.cb_hg.addItem("Domestic Nationality (My Club's Nation)", "domestic")

        self.cb_eu = QComboBox(c2)
        self.cb_eu.addItem("Any EU / EEA Status", "")
        self.cb_eu.addItem("EU National", "eu")
        self.cb_eu.addItem("EEA / Switzerland National", "eea")
        self.cb_eu.addItem("Non-EU National", "non_eu")

        self.cb_rc_mode = QComboBox(c2)
        self.cb_rc_mode.addItem("Any Release Clause", "")
        self.cb_rc_mode.addItem("Has Release Clause", "has")
        self.cb_rc_mode.addItem("No Release Clause", "none")

        self.cb_gender = QComboBox(c2)
        self.cb_gender.addItem("Exclude Women (Default)", "exclude_women")
        self.cb_gender.addItem("All Players", "all")
        self.cb_gender.addItem("Men Only", "men")
        self.cb_gender.addItem("Women Only", "women")

        g2.setColumnStretch(1, 1)
        g2.setColumnStretch(3, 1)
        g2.addWidget(self.chk_free, 1, 0, 1, 2)
        g2.addWidget(QLabel("Gender Filter:"), 1, 2)
        g2.addWidget(self.cb_gender, 1, 3)
        g2.addWidget(QLabel("Loan Status:"), 2, 0)
        g2.addWidget(self.cb_loan, 2, 1)
        g2.addWidget(QLabel("Contract Expiry:"), 2, 2)
        g2.addWidget(self.cb_expiry, 2, 3)
        g2.addWidget(QLabel("Preferred Foot:"), 3, 0)
        g2.addWidget(self.cb_foot, 3, 1)
        g2.addWidget(QLabel("Homegrown:"), 3, 2)
        g2.addWidget(self.cb_hg, 3, 3)
        g2.addWidget(QLabel("EU / EEA:"), 4, 0)
        g2.addWidget(self.cb_eu, 4, 1)
        g2.addWidget(QLabel("Release Clause:"), 4, 2)
        g2.addWidget(self.cb_rc_mode, 4, 3)

        # Special skills row inside Card 2
        sk_row = QHBoxLayout()
        sk_row.setContentsMargins(0, 0, 0, 0)
        self.btn_skills = QPushButton("Select Special Skills (Any)", c2)
        self.btn_skills.clicked.connect(self._pick_skills)
        self.cb_skill_mode = QComboBox(c2)
        self.cb_skill_mode.addItem("Match ALL selected", "all")
        self.cb_skill_mode.addItem("Match ANY selected", "any")
        sk_row.addWidget(self.btn_skills, 1)
        sk_row.addWidget(self.cb_skill_mode)
        sk_w = QWidget(c2)
        sk_w.setLayout(sk_row)
        g2.addWidget(QLabel("Special Skills:"), 5, 0)
        g2.addWidget(sk_w, 5, 1, 1, 3)
        blay.addWidget(c2)

        # Card 3: Hidden & Personality Attributes (All 13 — Min / Max)
        c3 = QFrame(body)
        c3.setObjectName("Card")
        g3 = QGridLayout(c3)
        g3.setHorizontalSpacing(10)
        g3.setVerticalSpacing(5)
        t3 = QLabel("Hidden & Personality Attributes (All 13 — Min – Max)", c3)
        t3.setObjectName("CardTitle")
        g3.addWidget(t3, 0, 0, 1, 6)
        for c in (1, 3, 5):
            g3.setColumnStretch(c, 1)
        _hidden_legacy_keys = {
            "prof": ("prof_min", "prof_max"),
            "amb": ("amb_min", "amb_max"),
            "pres": ("pres_min", "pres_max"),
            "cons": ("cons_min", "cons_max"),
            "imp_m": ("impm_min", "impm_max"),
            "inj": ("inj_min", "inj_max"),
        }
        for idx, (hkey, hname, _hsub, _hcore) in enumerate(PRIVACY_HIDDEN_ATTR_META):
            r_i = 1 + idx // 3
            c_i = (idx % 3) * 2
            k_min, k_max = _hidden_legacy_keys.get(hkey, (f"col:{hkey}:min", f"col:{hkey}:max"))
            lbl = QLabel(hname + ":", c3)
            lbl.setObjectName("MutedLabel")
            g3.addWidget(lbl, r_i, c_i)
            g3.addWidget(_make_range_pair(c3, k_min, k_max, summary_label=hname, priv_col=hkey), r_i, c_i + 1)
        blay.addWidget(c3)

        # Card 4: ALL Visible Player Attributes (All 47 — Min / Max, searchable!)
        c4 = QFrame(body)
        c4.setObjectName("Card")
        c4_root = QVBoxLayout(c4)
        c4_root.setContentsMargins(10, 8, 10, 10)
        c4_root.setSpacing(6)
        hdr4 = QHBoxLayout()
        t4 = QLabel("All Player Attributes (All 47 — Min – Max)", c4)
        t4.setObjectName("CardTitle")
        self.le_attr_search = QLineEdit(c4)
        self.le_attr_search.setPlaceholderText("Filter attributes (e.g. Pace, Finishing, Reflexes)…")
        self.le_attr_search.setMaximumWidth(280)
        hdr4.addWidget(t4)
        hdr4.addStretch(1)
        hdr4.addWidget(self.le_attr_search)
        c4_root.addLayout(hdr4)

        self._attr_filter_widgets: list[tuple[str, QWidget]] = []
        self._attr_cat_headers: list[tuple[QLabel, list[tuple[str, QWidget]]]] = []

        # Group all 47 attributes cleanly (Determination + ALL_ATTR_NAMES)
        _legacy_attr_keys = {
            "Determination": ("det_min", "det_max"),
            "Work Rate": ("wor_min", "wor_max"),
            "Pace": ("pace_min", "pace_max"),
            "Acceleration": ("acc_min", "acc_max"),
        }
        grouped_attrs: dict[str, list[str]] = {"Technical": [], "Mental": ["Determination"], "Physical": [], "Goalkeeping": []}
        for aname in ALL_ATTR_NAMES:
            grouped_attrs[_attr_cat(aname)].append(aname)
        for lst in grouped_attrs.values():
            lst.sort()

        for cat_name in ("Technical", "Mental", "Physical", "Goalkeeping"):
            names = grouped_attrs[cat_name]
            cat_lbl = QLabel(f"{cat_name} ({len(names)})", c4)
            cat_lbl.setStyleSheet("font-weight: 700; color: #60a5fa; padding-top: 4px;")
            c4_root.addWidget(cat_lbl)
            grid_w = QWidget(c4)
            ga = QGridLayout(grid_w)
            ga.setContentsMargins(0, 0, 0, 2)
            ga.setHorizontalSpacing(10)
            ga.setVerticalSpacing(5)
            for c in (0, 1, 2):
                ga.setColumnStretch(c, 1)
            cat_cells: list[tuple[str, QWidget]] = []
            for idx, aname in enumerate(names):
                cell = QWidget(grid_w)
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(6)
                lbl = QLabel(aname + ":", cell)
                lbl.setObjectName("MutedLabel")
                lbl.setMinimumWidth(112)
                k_min, k_max = _legacy_attr_keys.get(aname, (f"attr:{aname}:min", f"attr:{aname}:max"))
                priv_k = "det" if aname == "Determination" else f"attr:{aname}"
                pair = _make_range_pair(cell, k_min, k_max, summary_label=aname, priv_col=priv_k)
                cl.addWidget(lbl)
                cl.addWidget(pair, 1)
                ga.addWidget(cell, idx // 3, idx % 3)
                entry = (aname.lower(), cell)
                self._attr_filter_widgets.append(entry)
                cat_cells.append(entry)
            c4_root.addWidget(grid_w)
            self._attr_cat_headers.append((cat_lbl, cat_cells))

        self.le_attr_search.textChanged.connect(self._filter_attr_cells)
        blay.addWidget(c4)
        blay.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # Live active-filter summary updates on checkboxes & dropdowns
        self.chk_free.toggled.connect(self._update_active_summary)
        for cb in (self.cb_loan, self.cb_expiry, self.cb_foot, self.cb_hg, self.cb_eu, self.cb_rc_mode, self.cb_gender, self.cb_skill_mode):
            cb.currentIndexChanged.connect(self._update_active_summary)

        # Footer buttons + live active-filter summary right next to Clear All Filters
        foot = QHBoxLayout()
        foot.setSpacing(10)
        b_clear = QPushButton("Clear All Filters", self)
        b_clear.setProperty("variant", "danger")
        self.lbl_active_filters = QLabel("No filters chosen", self)
        self.lbl_active_filters.setObjectName("MutedLabel")
        self.lbl_active_filters.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_active_filters.setWordWrap(True)
        self.lbl_active_filters.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_active_filters.setMinimumWidth(0)
        b_cancel = QPushButton("Cancel", self)
        b_apply = QPushButton("Apply Filters", self)
        b_apply.setProperty("variant", "primary")
        b_clear.clicked.connect(lambda: self._apply_spec("reset"))
        b_cancel.clicked.connect(self.reject)
        b_apply.clicked.connect(self._accept_filters)
        foot.addWidget(b_clear, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(self.lbl_active_filters, 1, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(b_cancel, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(b_apply, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(foot)

        # Prevent mouse-wheel scrolling from accidentally changing any dropdown in Quick Filters
        self._no_wheel_filter = _NoWheelFilter(self)
        for cb in self.findChildren(QComboBox):
            cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            cb.installEventFilter(self._no_wheel_filter)

    def _filter_attr_cells(self, text: str) -> None:
        q = text.strip().lower()
        for cat_lbl, cells in self._attr_cat_headers:
            any_vis = False
            for low_name, cell_w in cells:
                vis = (not q) or (q in low_name)
                cell_w.setVisible(vis)
                if vis:
                    any_vis = True
            cat_lbl.setVisible(any_vis)

    def _is_valid_qf_bound(self, fk: str, raw: str) -> bool:
        s = str(raw or "").strip()
        if not s:
            return False
        return bool(qf_fields_to_col_filters({fk: s}, currency=self.currency, eur_rate=1.18, height_unit=self.height_unit))

    def _collect_active_summary_items(self) -> list[str]:
        items: list[str] = []
        if self._scope == "my_club":
            items.append("Scope: My Club")
        if self._pos_str.strip() and core_analyze.parse_position_specs(self._pos_str):
            items.append(f"Pos: {self._pos_str.strip()}")
        for lbl, k_min, k_max in self._field_groups:
            le_lo = self._fields.get(k_min)
            le_hi = self._fields.get(k_max)
            lo_raw = le_lo.text().strip() if (le_lo is not None and le_lo.isEnabled()) else ""
            hi_raw = le_hi.text().strip() if (le_hi is not None and le_hi.isEnabled()) else ""
            lo = lo_raw if (lo_raw and self._is_valid_qf_bound(k_min, lo_raw)) else ""
            hi = hi_raw if (hi_raw and self._is_valid_qf_bound(k_max, hi_raw)) else ""
            if lo and hi:
                items.append(f"{lbl}: {lo}–{hi}")
            elif lo:
                items.append(f"{lbl}: ≥{lo}")
            elif hi:
                items.append(f"{lbl}: ≤{hi}")

        if self.chk_free.isChecked():
            items.append("Free Transfers Only")

        _combo_labels = (
            (self.cb_loan, {"exclude": "Exclude Loans", "only": "On Loan Only"}),
            (self.cb_expiry, {
                "exp_6": "Expiring ≤6m",
                "exp_12": "Expiring ≤12m",
                "free_or_6": "Free / ≤6m",
                "free_or_12": "Free / ≤12m",
            }),
            (self.cb_foot, {
                "left": "Left Foot (15+)",
                "right": "Right Foot (15+)",
                "both": "Both Feet (15+)",
                "left_dom": "Left Dominant",
                "right_dom": "Right Dominant",
            }),
            (self.cb_hg, {"nation": "HG: Nation", "club": "HG: Club", "domestic": "Domestic"}),
            (self.cb_eu, {"eu": "EU National", "eea": "EEA / CH", "non_eu": "Non-EU"}),
            (self.cb_rc_mode, {"has": "Has Release Clause", "none": "No Release Clause"}),
            (self.cb_gender, {"men": "Men Only", "women": "Women Only", "all": "All Genders"}),
        )
        for cb, label_map in _combo_labels:
            if not cb.isEnabled():
                continue
            val = str(cb.currentData() or "")
            if val in label_map:
                items.append(label_map[val])

        if self._selected_skill_ids:
            mode_tag = "ANY" if str(self.cb_skill_mode.currentData() or "all") == "any" else "ALL"
            names = [self._skill_name_by_id.get(sid, str(sid)) for sid in self._selected_skill_ids]
            if len(names) <= 2:
                items.append(f"Skills ({mode_tag}): {', '.join(names)}")
            else:
                items.append(f"Skills ({mode_tag}): {len(names)} selected")
        return items

    def _update_active_summary(self, *_args: Any) -> None:
        if self._suppress_summary or not hasattr(self, "lbl_active_filters"):
            return
        items = self._collect_active_summary_items()
        if not items:
            self.lbl_active_filters.setObjectName("MutedLabel")
            self.lbl_active_filters.setText("No filters chosen")
            self.lbl_active_filters.setToolTip("")
            return
        max_inline = 8
        shown = items[:max_inline]
        more = len(items) - len(shown)
        parts = " · ".join(_html.escape(x) for x in shown)
        if more > 0:
            parts += f" (+{more} more)"
        fg_hex = self.palette().text().color().name()
        self.lbl_active_filters.setText(
            f"<span style='color:#60a5fa; font-weight:700;'>Active ({len(items)}):</span> "
            f"<span style='color:{fg_hex};'>{parts}</span>"
        )
        self.lbl_active_filters.setToolTip(
            format_tooltip_html(f"Active Filters ({len(items)})", "• " + "\n• ".join(items))
        )

    def _set_combo(self, cb: QComboBox, val: Any) -> None:
        for i in range(cb.count()):
            if cb.itemData(i) == val:
                cb.setCurrentIndex(i)
                return
        if cb.count() > 0:
            cb.setCurrentIndex(0)

    def _load_values(self, adv: dict[str, Any], fields: dict[str, str]) -> None:
        self._suppress_summary = True
        try:
            adv_d = adv if isinstance(adv, dict) else {}
            fld_d = fields if isinstance(fields, dict) else {}
            for k, le in self._fields.items():
                if not le.isEnabled():
                    le.clear()
                else:
                    raw_v = fld_d.get(k)
                    le.setText("" if (raw_v is None or isinstance(raw_v, bool)) else str(raw_v))
            self.chk_free.setChecked(bool(adv_d.get("free_transfer", False)))
            self._set_combo(self.cb_loan, str(adv_d.get("loan_mode") or ""))
            self._set_combo(self.cb_expiry, str(adv_d.get("contract_expiry") or ""))
            self._set_combo(self.cb_foot, str(adv_d.get("foot_mode") or "") if self.cb_foot.isEnabled() else "")
            self._set_combo(self.cb_hg, str(adv_d.get("hg_mode") or ""))
            self._set_combo(self.cb_eu, str(adv_d.get("eu_mode") or ""))
            self._set_combo(self.cb_rc_mode, str(adv_d.get("release_clause_mode") or ""))
            self._set_combo(self.cb_gender, str(adv_d.get("gender_mode") or "exclude_women"))
            self._set_combo(self.cb_skill_mode, str(adv_d.get("skill_mode") or "all"))
            self._selected_skill_ids = [
                int(str(x)) for x in (adv_d.get("skill_ids") or [])
                if not isinstance(x, bool) and str(x).isascii() and str(x).isdigit()
            ]
            self._update_skills_btn()
        finally:
            self._suppress_summary = False
        self._update_active_summary()

    def _update_skills_btn(self) -> None:
        n = len(self._selected_skill_ids)
        self.btn_skills.setText(f"Select Special Skills ({n} selected)" if n else "Select Special Skills (Any)")

    def _pick_skills(self) -> None:
        items = [(str(s["id"]), str(s["name"])) for s in self.skills_catalog]
        dlg = MultiSelectDialog("Special Skills", items, [str(x) for x in self._selected_skill_ids], parent=self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._selected_skill_ids = [int(x) for x in dlg.selected_keys() if x.isascii() and x.isdigit()]
                self._update_skills_btn()
                self._update_active_summary()
        finally:
            dlg.hide()
            dlg.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _apply_range_pair_privacy(
        self,
        le_min: QLineEdit,
        le_max: QLineEdit,
        priv_col: str | None,
        ph_min: str,
        ph_max: str,
    ) -> None:
        hidden = bool(priv_col and is_col_hidden_by_privacy(priv_col, self.privacy))
        masked = bool(not hidden and priv_col and is_col_masked_by_privacy(priv_col, self.privacy, self._scope))
        if hidden or masked:
            le_min.setEnabled(False)
            le_max.setEnabled(False)
            le_min.clear()
            le_max.clear()
            ph = "Hidden" if hidden else "Masked"
            le_min.setPlaceholderText(ph)
            le_max.setPlaceholderText(ph)
            tip = (
                "Disabled while Attribute Masking is active for external players (switch scope to My Club or adjust Settings → Privacy)."
                if masked
                else ""
            )
            le_min.setToolTip(tip)
            le_max.setToolTip(tip)
        else:
            le_min.setEnabled(True)
            le_max.setEnabled(True)
            le_min.setPlaceholderText(ph_min)
            le_max.setPlaceholderText(ph_max)
            le_min.setToolTip("")
            le_max.setToolTip("")

    def _refresh_privacy_field_states(self) -> None:
        for le_min, le_max, priv_col, ph_min, ph_max in getattr(self, "_range_pairs", ()):
            self._apply_range_pair_privacy(le_min, le_max, priv_col, ph_min, ph_max)
        if hasattr(self, "cb_foot"):
            foot_masked = is_col_masked_by_privacy("left_foot", self.privacy, self._scope)
            self.cb_foot.setEnabled(not foot_masked)
            if foot_masked:
                self._set_combo(self.cb_foot, "")
            self.cb_foot.setToolTip(
                "Disabled while Attribute Masking is active for external players (switch scope to My Club or adjust Settings → Privacy)."
                if foot_masked
                else ""
            )

    def _apply_spec(self, key: str) -> None:
        self._suppress_summary = True
        try:
            for le in self._fields.values():
                le.clear()
            self.chk_free.setChecked(False)
            self._set_combo(self.cb_loan, "")
            self._set_combo(self.cb_expiry, "")
            self._set_combo(self.cb_foot, "")
            self._set_combo(self.cb_hg, "")
            self._set_combo(self.cb_eu, "")
            self._set_combo(self.cb_rc_mode, "")
            self._set_combo(self.cb_gender, "exclude_women")
            self._set_combo(self.cb_skill_mode, "all")
            self._selected_skill_ids = []
            self._update_skills_btn()
            if key == "reset":
                self._pos_str = ""
                if not self._scope_locked:
                    self._scope = "all"
                self._refresh_privacy_field_states()
            elif key == "wonderkid":
                self._fields["age_max"].setText("21")
                if self._fields["pa_min"].isEnabled():
                    self._fields["pa_min"].setText("145")
                if self._fields["dev_min"].isEnabled():
                    self._fields["dev_min"].setText("55")
            elif key == "prime":
                self._fields["age_min"].setText("22")
                self._fields["age_max"].setText("28")
                if self._fields["ca_min"].isEnabled():
                    self._fields["ca_min"].setText("140")
            elif key == "expiring":
                self._set_combo(self.cb_expiry, "free_or_6")
                self._set_combo(self.cb_loan, "exclude")
            elif key == "physical":
                if self._fields["pace_min"].isEnabled():
                    self._fields["pace_min"].setText("15")
                if self._fields["acc_min"].isEnabled():
                    self._fields["acc_min"].setText("15")
        finally:
            self._suppress_summary = False
        self._update_active_summary()

    def _collect_current(self, *, for_save: bool = False) -> dict[str, Any]:
        fields = {
            k: le.text().strip()
            for k, le in self._fields.items()
            if le.isEnabled() and le.text().strip() and self._is_valid_qf_bound(k, le.text().strip())
        }
        gmode = str(self.cb_gender.currentData() or "exclude_women")
        adv: dict[str, Any] = {}
        if (not for_save) or gmode != "exclude_women":
            adv["gender_mode"] = gmode
        if self.chk_free.isChecked():
            adv["free_transfer"] = True
        for key, cb in (
            ("loan_mode", self.cb_loan),
            ("contract_expiry", self.cb_expiry),
            ("foot_mode", self.cb_foot),
            ("hg_mode", self.cb_hg),
            ("eu_mode", self.cb_eu),
            ("release_clause_mode", self.cb_rc_mode),
        ):
            if not cb.isEnabled():
                continue
            v = str(cb.currentData() or "")
            if v:
                adv[key] = v
        if self._selected_skill_ids:
            adv["skill_ids"] = list(self._selected_skill_ids)
            adv["skill_mode"] = str(self.cb_skill_mode.currentData() or "all")
        save_scope = "all" if (for_save and self._scope == "shortlist") else self._scope
        payload: dict[str, Any] = {"adv_filters": adv, "fields": fields, "scope": save_scope, "pos": self._pos_str}
        if for_save:
            payload["source_tab"] = "players"
        return payload

    def _refresh_saved_list(self) -> None:
        self.cb_saved.clear()
        items = self.state.list_quick_filters()
        if not items:
            self.cb_saved.addItem("No saved quick filters", "")
            return
        for it in items:
            self.cb_saved.addItem(f"{it['name']} ({it.get('rules', 0)} rules)", it["name"])

    def _load_saved_qf(self) -> None:
        name = str(self.cb_saved.currentData() or "").strip()
        if not name:
            return
        try:
            res = self.state.load_quick_filter(name)
            data = res.get("filter") if isinstance(res, dict) and isinstance(res.get("filter"), dict) else {}
            if not self._scope_locked and data.get("scope") in ("my_club", "all"):
                self._scope = str(data["scope"])
            self._pos_str = str(data.get("pos") or "")
            self._refresh_privacy_field_states()
            adv_d = data.get("adv_filters") if isinstance(data.get("adv_filters"), dict) else {}
            fld_d = data.get("fields") if isinstance(data.get("fields"), dict) else {}
            self._load_values(adv_d, fld_d)
        except Exception as exc:
            QMessageBox.warning(self, "Load Failed", str(exc))

    def _save_qf(self) -> None:
        cur = str(self.cb_saved.currentData() or "")
        name, ok = QInputDialog.getText(self, "Save Quick Filter", "Quick filter name:", text=cur)
        if not ok or not name.strip():
            return
        try:
            res = self.state.save_quick_filter(name.strip(), self._collect_current(for_save=True), overwrite=True)
            saved_name = str((res or {}).get("name") or name.strip())
            self._refresh_saved_list()
            for i in range(self.cb_saved.count()):
                if self.cb_saved.itemData(i) == saved_name:
                    self.cb_saved.setCurrentIndex(i)
                    break
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))

    def _rename_qf(self) -> None:
        old = str(self.cb_saved.currentData() or "").strip()
        if not old:
            return
        new, ok = QInputDialog.getText(self, "Rename Quick Filter", f"New name for '{old}':", text=old)
        if not ok or not new.strip():
            return
        try:
            res = self.state.rename_quick_filter(old, new.strip(), overwrite=False)
            if not res.get("ok"):
                QMessageBox.warning(self, "Rename Failed", str(res.get("error") or "Already exists."))
            renamed_to = str(res.get("name") or new.strip()) if res.get("ok") else old
            self._refresh_saved_list()
            for i in range(self.cb_saved.count()):
                if self.cb_saved.itemData(i) == renamed_to:
                    self.cb_saved.setCurrentIndex(i)
                    break
        except Exception as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))

    def _delete_qf(self) -> None:
        name = str(self.cb_saved.currentData() or "").strip()
        if not name:
            return
        if QMessageBox.question(self, "Delete Quick Filter", f"Delete saved quick filter '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.state.delete_quick_filter(name)
            self._refresh_saved_list()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))

    def _accept_filters(self) -> None:
        self._result_data = self._collect_current()
        self.accept()

    def result_payload(self) -> dict[str, Any] | None:
        return self._result_data


_STATS_PRESSURE_KEYS = frozenset({"press_att_p90", "press_comp_p90", "press_pct"})
_STATS_POS_ORDER: tuple[str, ...] = (
    "GK", "DC", "DL", "DR", "WBL", "WBR", "DM", "MC", "ML", "MR", "AMC", "AML", "AMR", "ST",
)
_STATS_POS_BUCKETS: dict[str, tuple[str, ...]] = {
    "DEF": ("DC", "DL", "DR", "WBL", "WBR"),
    "MID": ("DM", "MC", "ML", "MR", "AMC"),
    "FWD": ("AML", "AMR", "ST"),
}


_STATS_SIGNED_KEYS = frozenset({"xg_overperf", "xa_overperf", "poss_net_p90", "xg_prev_p90"})


def _qf_str_bound(val: Any) -> str:
    if val is None or isinstance(val, bool):
        return ""
    return str(val).strip()


def _stat_is_blocked_for_stats_filter(stat_key: str, privacy: dict[str, Any], *, scope: str = "all") -> tuple[bool, str]:
    """Return (blocked, placeholder_reason) for a stat_engine key under active privacy / archived-season rules.

    Note: stats_query_table enforces Fog-of-War globally (full-cohort percentiles cannot unmask external players),
    so masked stat keys stay blocked in Tab 1/Tab 2 regardless of club scope (own-club raw attributes remain
    available in Tab 3/Tab 4 via resolve_quick_filter_uids).
    """
    _ = scope
    if stat_key in _STATS_PRESSURE_KEYS and privacy.get("_hide_pressures"):
        return True, "Archive N/A"
    if stat_key == "ca" and privacy.get("hide_ca"):
        return True, "Hidden"
    if stat_key == "pa" and privacy.get("hide_pa"):
        return True, "Hidden"
    if stat_key == "proj_ca" and privacy.get("hide_proj_ca"):
        return True, "Hidden"
    if stat_key == "dev_pct" and privacy.get("hide_dev_pct"):
        return True, "Hidden"
    mask_mode = str(privacy.get("attribute_masking_mode") or "off").strip().lower()
    if mask_mode != "off":
        if stat_key in ("pace", "acc", "sta", "jmp"):
            return True, "Masked"
        if privacy.get("mask_hide_unscouted_ratings") and stat_key in ("best_ip_score", "best_oop_score"):
            return True, "Masked"
    return False, ""


class ExpandedStatisticsFiltersDialog(QDialog):
    """Comprehensive 4-tab Statistics Filters dialog: Match Stats (72), Percentile Ranks (85), Profile/Club/Contract, and All 60 Attributes."""

    def __init__(
        self,
        state: Any,
        *,
        adv_filters: dict[str, Any],
        qf_fields: dict[str, str],
        stat_filters: dict[str, dict[str, str]],
        stat_pct_filters: dict[str, dict[str, str]],
        scope: str,
        pos_str: str,
        club_text: str = "",
        nation_codes: list[str] | None = None,
        skills_catalog: list[dict[str, Any]],
        privacy: dict[str, Any],
        currency: str,
        height_unit: str = "cm",
        season_label: str = "Current Season",
        min_mins: int = 270,
        vs_same_pos: bool = True,
        has_match_stats: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Expanded Statistics Filters")
        screen = parent.screen() if parent is not None else None
        if screen is not None:
            av = screen.availableGeometry()
            self.resize(min(1140, av.width() - 40), min(740, av.height() - 48))
        else:
            self.resize(1100, 720)
        self.state = state
        self.privacy = dict(privacy or {})
        self.skills_catalog = list(skills_catalog or [])
        self.currency = currency
        self.height_unit = str(height_unit or "cm")
        self._season_label = str(season_label or "Current Season")
        self._min_mins = max(0, int(min_mins))
        self._vs_same_pos = bool(vs_same_pos)
        self._has_match_stats = bool(has_match_stats)
        self._scope = str(scope) if scope in ("my_club", "all") else "all"
        self._selected_positions: set[str] = _parse_stats_shorthand_positions(pos_str)
        self._selected_nations: list[str] = sorted({
            str(x).strip().upper() for x in (nation_codes or []) if str(x).strip()
        })
        self._club_text_init = str(club_text or "").strip()
        self._selected_skill_ids: list[int] = [
            int(str(x)) for x in (adv_filters.get("skill_ids") or [])
            if not isinstance(x, bool) and str(x).isascii() and str(x).isdigit()
        ]
        self._skill_name_by_id: dict[int, str] = {
            int(str(s["id"])): str(s.get("name") or s["id"])
            for s in self.skills_catalog
            if not isinstance(s.get("id", ""), bool) and str(s.get("id", "")).isascii() and str(s.get("id", "")).isdigit()
        }

        self._fields: dict[str, QLineEdit] = {}
        self._field_groups: list[tuple[str, str, str]] = []
        self._range_pairs: list[tuple[QLineEdit, QLineEdit, str | None, str, str]] = []
        self._stat_raw_inputs: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self._stat_pct_inputs: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self._stat_raw_cards: list[tuple[str, QFrame, list[tuple[str, str, QWidget]]]] = []
        self._stat_pct_cards: list[tuple[str, QFrame, list[tuple[str, str, QWidget]]]] = []
        self._raw_group_filter: str = "All"
        self._pct_group_filter: str = "All"
        self._suppress_summary: bool = False
        self._result_data: dict[str, Any] | None = None

        self._build_ui()
        self._refresh_privacy_field_states()
        self._load_all_values(adv_filters, qf_fields, stat_filters, stat_pct_filters, self._club_text_init, self._selected_nations)
        self._refresh_saved_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # ── Top Saved Presets Bar ──
        sbar = QFrame(self)
        sbar.setObjectName("Card")
        sl = QHBoxLayout(sbar)
        sl.setContentsMargins(10, 6, 10, 6)
        sl.setSpacing(6)
        sl.addWidget(QLabel("Saved Filter Presets:", sbar))
        self.cb_saved = QComboBox(sbar)
        self.cb_saved.setMinimumWidth(210)
        sl.addWidget(self.cb_saved, 1)
        b_load = QPushButton("Load", sbar)
        b_save = QPushButton("Save…", sbar)
        b_save.setProperty("variant", "primary")
        b_ren = QPushButton("Rename…", sbar)
        b_del = QPushButton("Delete", sbar)
        b_del.setProperty("variant", "danger")
        b_load.clicked.connect(self._load_saved_qf)
        b_save.clicked.connect(self._save_qf)
        b_ren.clicked.connect(self._rename_qf)
        b_del.clicked.connect(self._delete_qf)
        for b in (b_load, b_save, b_ren, b_del):
            sl.addWidget(b)
        root.addWidget(sbar)

        # ── One-Click Statistical Scouting Presets (2 compact rows so minSizeHint stays <= 860px at any zoom) ──
        pgrid = QGridLayout()
        pgrid.setContentsMargins(0, 0, 0, 0)
        pgrid.setHorizontalSpacing(5)
        pgrid.setVerticalSpacing(4)
        lbl_sp = QLabel("Stat Presets:", self)
        lbl_sp.setObjectName("MutedLabel")
        pgrid.addWidget(lbl_sp, 0, 0, 2, 1, Qt.AlignmentFlag.AlignVCenter)
        _stat_presets = (
            ("Clinical Finisher", "finisher", "G/90 ≥ 0.45 · xG/90 ≥ 0.35 · Conv% ≥ 18 · Goals−xG ≥ 0"),
            ("Chance Creator", "creator", "Key Pass/90 ≥ 2.0 · xA/90 ≥ 0.25 · Prog Pass/90 ≥ 4.0"),
            ("Ball-Playing Def", "bpd", "Pass% ≥ 86 · Prog Pass/90 ≥ 4.5 · Aerial% ≥ 60 · Tackles/90 ≥ 1.5"),
            ("Pressing Machine", "presser", "Press/90 ≥ 18 (current) · Tackles/90 ≥ 2.0 · Int/90 ≥ 1.5 · Poss Won/90 ≥ 6.0"),
            ("Elite Dribbler", "dribbler", "Dribbles/90 ≥ 3.0 · OP Key Pass/90 ≥ 1.5 · xG+xA/90 ≥ 0.45"),
            ("Shot-Stopping GK", "gk", "GK · Save% ≥ 76 · xG Prevented/90 ≥ 0.10 · Goals Allowed/90 ≤ 1.10"),
            ("Top 15% All-Round", "top15", "Percentiles: Avg Rating ≥ 85th · xG+xA/90 ≥ 80th · Pass% ≥ 75th"),
            ("Wonderkids (U21)", "wonderkid", "Age ≤ 21 · PA ≥ 145 · Dev% ≥ 55 (when unhidden)"),
        )
        for idx_p, (lbl, pkey, tip) in enumerate(_stat_presets):
            b = QPushButton(lbl.replace("&", "&&"), self)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, k=pkey: self._apply_preset(k))
            pgrid.addWidget(b, idx_p // 4, 1 + (idx_p % 4))
        for ci_p in (1, 2, 3, 4):
            pgrid.setColumnStretch(ci_p, 1)
        root.addLayout(pgrid)

        # ── 4-Tab Workspace ──
        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        # Helper for compact paired Min – Max inputs (for Profile & Attributes tabs)
        def _make_range_pair(
            parent_w: QWidget,
            k_min: str,
            k_max: str,
            *,
            summary_label: str = "",
            priv_col: str | None = None,
            ph_min: str = "Min",
            ph_max: str = "Max",
        ) -> QWidget:
            wrap = QWidget(parent_w)
            hl = QHBoxLayout(wrap)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(4)
            le_min = QLineEdit(wrap)
            le_max = QLineEdit(wrap)
            le_min.setMinimumWidth(46)
            le_max.setMinimumWidth(46)
            le_min.setAlignment(Qt.AlignmentFlag.AlignCenter)
            le_max.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._range_pairs.append((le_min, le_max, priv_col, ph_min, ph_max))
            self._apply_range_pair_privacy(le_min, le_max, priv_col, ph_min, ph_max)
            dash = QLabel("–", wrap)
            dash.setObjectName("MutedLabel")
            hl.addWidget(le_min, 1)
            hl.addWidget(dash)
            hl.addWidget(le_max, 1)
            self._fields[k_min] = le_min
            self._fields[k_max] = le_max
            self._field_groups.append((summary_label or k_min, k_min, k_max))
            le_min.textChanged.connect(self._update_active_summary)
            le_max.textChanged.connect(self._update_active_summary)
            return wrap

        # ══════════════════════════════════════════════════════════════
        # TAB 1: Match Statistics (All 72 Raw Match & Derived Stats)
        # ══════════════════════════════════════════════════════════════
        tab_raw = QWidget(self.tabs)
        tr_lay = QVBoxLayout(tab_raw)
        tr_lay.setContentsMargins(8, 8, 8, 6)
        tr_lay.setSpacing(7)

        raw_bar = QHBoxLayout()
        raw_bar.setSpacing(6)
        self.le_raw_search = QLineEdit(tab_raw)
        self.le_raw_search.setPlaceholderText("Search match stats (e.g. xG, Tackles, Pressures, Save %, Cross, Distance)…")
        self.le_raw_search.setMinimumWidth(260)
        self.le_raw_search.textChanged.connect(self._filter_raw_stat_cards)
        raw_bar.addWidget(self.le_raw_search, 1)

        ctx_note = QLabel(f"Season: {self._season_label}  ·  Min mins floor: {self._min_mins}", tab_raw)
        ctx_note.setObjectName("MutedLabel")
        ctx_note.setToolTip(
            "Filters apply to the active season. Setting a lower Minutes Played Min here automatically adjusts the toolbar Min mins floor."
        )
        raw_bar.addWidget(ctx_note)
        tr_lay.addLayout(raw_bar)

        raw_pills_grid = QGridLayout()
        raw_pills_grid.setContentsMargins(0, 0, 0, 0)
        raw_pills_grid.setHorizontalSpacing(4)
        raw_pills_grid.setVerticalSpacing(4)
        self._raw_group_btns: dict[str, QPushButton] = {}
        raw_groups = ("All", "General", "Attacking", "Passing", "Defending", "Goalkeeping", "Physical", "Derived", "Active Only")
        for idx_rg, gname in enumerate(raw_groups):
            gb = QPushButton(gname, tab_raw)
            gb.setCheckable(True)
            gb.setChecked(gname == "All")
            gb.setProperty("variant", "active" if gname == "All" else "")
            gb.setCursor(Qt.CursorShape.PointingHandCursor)
            gb.clicked.connect(lambda _c=False, g=gname: self._set_raw_group_filter(g))
            raw_pills_grid.addWidget(gb, idx_rg // 5, idx_rg % 5)
            self._raw_group_btns[gname] = gb
        raw_pills_grid.setColumnStretch(5, 1)
        tr_lay.addLayout(raw_pills_grid)

        if not self._has_match_stats:
            no_ms = QLabel(
                "Note: No match minutes are recorded yet in the active season — you can still configure/save presets or use the Scouting / Profile / Attributes tabs.",
                tab_raw,
            )
            no_ms.setObjectName("HintChip")
            no_ms.setWordWrap(True)
            tr_lay.addWidget(no_ms)

        raw_scroll = QScrollArea(tab_raw)
        raw_scroll.setWidgetResizable(True)
        raw_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        raw_body = QWidget()
        raw_body.setMinimumWidth(0)
        raw_blay = QVBoxLayout(raw_body)
        raw_blay.setContentsMargins(2, 2, 2, 8)
        raw_blay.setSpacing(8)

        _signed_keys = _STATS_SIGNED_KEYS
        for grp in ("General", "Attacking", "Passing", "Defending", "Goalkeeping", "Physical", "Derived"):
            stats_in_grp = _se.STATS_BY_GROUP.get(grp) or []
            if not stats_in_grp:
                continue
            card = QFrame(raw_body)
            card.setObjectName("Card")
            cg = QGridLayout(card)
            cg.setContentsMargins(10, 8, 10, 10)
            cg.setHorizontalSpacing(10)
            cg.setVerticalSpacing(5)
            ct = QLabel(f"{grp} ({len(stats_in_grp)}) — Min – Max", card)
            ct.setObjectName("CardTitle")
            cg.addWidget(ct, 0, 0, 1, 3)
            for ci in (0, 1, 2):
                cg.setColumnStretch(ci, 1)

            card_cells: list[tuple[str, str, QWidget]] = []
            for idx, sd in enumerate(stats_in_grp):
                cell = QWidget(card)
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(5)
                lbl_txt = f"{sd.label} ↓" if not sd.higher_is_better else sd.label
                lbl = QLabel(lbl_txt + ":", cell)
                lbl.setObjectName("MutedLabel")
                lbl.setMinimumWidth(148)
                lbl.setMaximumWidth(175)
                tip_parts = [f"{sd.label} ({sd.short})"]
                if sd.fmt == "pct":
                    tip_parts.append("Percentage (0–100)")
                elif sd.key in _signed_keys:
                    tip_parts.append("Supports negative values (e.g. -2.0 to 3.0)")
                if not sd.higher_is_better:
                    tip_parts.append("Lower raw value is better")
                lbl.setToolTip(" · ".join(tip_parts))

                le_lo = QLineEdit(cell)
                le_hi = QLineEdit(cell)
                le_lo.setMinimumWidth(46)
                le_hi.setMinimumWidth(46)
                le_lo.setAlignment(Qt.AlignmentFlag.AlignCenter)
                le_hi.setAlignment(Qt.AlignmentFlag.AlignCenter)
                ph_lo = "-Min" if sd.key in _signed_keys else ("0%" if sd.fmt == "pct" else "Min")
                ph_hi = "+Max" if sd.key in _signed_keys else ("100%" if sd.fmt == "pct" else "Max")
                le_lo.setPlaceholderText(ph_lo)
                le_hi.setPlaceholderText(ph_hi)
                le_lo.textChanged.connect(self._update_active_summary)
                le_hi.textChanged.connect(self._update_active_summary)
                self._stat_raw_inputs[sd.key] = (le_lo, le_hi)

                dash = QLabel("–", cell)
                dash.setObjectName("MutedLabel")
                cl.addWidget(lbl)
                cl.addWidget(le_lo, 1)
                cl.addWidget(dash)
                cl.addWidget(le_hi, 1)
                cg.addWidget(cell, 1 + idx // 3, idx % 3)
                search_hay = f"{sd.label} {sd.short} {sd.key} {grp}".lower()
                card_cells.append((sd.key, search_hay, cell))

            raw_blay.addWidget(card)
            self._stat_raw_cards.append((grp, card, card_cells))

        raw_blay.addStretch(1)
        raw_scroll.setWidget(raw_body)
        tr_lay.addWidget(raw_scroll, 1)
        self.tabs.addTab(tab_raw, "Match Statistics")

        # ══════════════════════════════════════════════════════════════
        # TAB 2: Percentile Ranks (0–100th Percentile across ALL 85 Stats)
        # ══════════════════════════════════════════════════════════════
        tab_pct = QWidget(self.tabs)
        tp_lay = QVBoxLayout(tab_pct)
        tp_lay.setContentsMargins(8, 8, 8, 6)
        tp_lay.setSpacing(7)

        pct_bar = QHBoxLayout()
        pct_bar.setSpacing(6)
        self.le_pct_search = QLineEdit(tab_pct)
        self.le_pct_search.setPlaceholderText("Search percentile stats (e.g. xG, Prog Pass, Pressures, Save %, CA)…")
        self.le_pct_search.setMinimumWidth(260)
        self.le_pct_search.textChanged.connect(self._filter_pct_stat_cards)
        pct_bar.addWidget(self.le_pct_search, 1)

        self.btn_cohort_mode = QPushButton(tab_pct)
        self.btn_cohort_mode.setCheckable(True)
        self.btn_cohort_mode.setChecked(self._vs_same_pos)
        self.btn_cohort_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cohort_mode.setToolTip("Toggle whether percentile thresholds compare players against Same Position or All Players")
        self.btn_cohort_mode.toggled.connect(self._on_cohort_toggled)
        self._sync_cohort_btn()
        pct_bar.addWidget(self.btn_cohort_mode)
        tp_lay.addLayout(pct_bar)

        pct_hint = QLabel(
            "Filter by true full-cohort percentile (0–100). Example: Min 80 = Top 20%. Lower-is-better stats (Goals Allowed/90, Poss Lost/90, Cards) are already oriented so 100 = best.",
            tab_pct,
        )
        pct_hint.setObjectName("HintChip")
        pct_hint.setWordWrap(True)
        tp_lay.addWidget(pct_hint)

        pct_pills_grid = QGridLayout()
        pct_pills_grid.setContentsMargins(0, 0, 0, 0)
        pct_pills_grid.setHorizontalSpacing(4)
        pct_pills_grid.setVerticalSpacing(4)
        self._pct_group_btns: dict[str, QPushButton] = {}
        pct_groups = ("All", "General", "Attacking", "Passing", "Defending", "Goalkeeping", "Physical", "Derived", "Scouting", "Active Only")
        for idx_pg, gname in enumerate(pct_groups):
            gb = QPushButton(gname, tab_pct)
            gb.setCheckable(True)
            gb.setChecked(gname == "All")
            gb.setProperty("variant", "active" if gname == "All" else "")
            gb.setCursor(Qt.CursorShape.PointingHandCursor)
            gb.clicked.connect(lambda _c=False, g=gname: self._set_pct_group_filter(g))
            pct_pills_grid.addWidget(gb, idx_pg // 5, idx_pg % 5)
            self._pct_group_btns[gname] = gb
        pct_pills_grid.setColumnStretch(5, 1)
        tp_lay.addLayout(pct_pills_grid)

        pct_scroll = QScrollArea(tab_pct)
        pct_scroll.setWidgetResizable(True)
        pct_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pct_body = QWidget()
        pct_body.setMinimumWidth(0)
        pct_blay = QVBoxLayout(pct_body)
        pct_blay.setContentsMargins(2, 2, 2, 8)
        pct_blay.setSpacing(8)

        for grp in _se.STAT_GROUPS:
            stats_in_grp = _se.STATS_BY_GROUP.get(grp) or []
            if not stats_in_grp:
                continue
            card = QFrame(pct_body)
            card.setObjectName("Card")
            cg = QGridLayout(card)
            cg.setContentsMargins(10, 8, 10, 10)
            cg.setHorizontalSpacing(10)
            cg.setVerticalSpacing(5)
            ct = QLabel(f"{grp} Percentiles ({len(stats_in_grp)}) — 0 to 100", card)
            ct.setObjectName("CardTitle")
            cg.addWidget(ct, 0, 0, 1, 3)
            for ci in (0, 1, 2):
                cg.setColumnStretch(ci, 1)

            card_cells = []
            for idx, sd in enumerate(stats_in_grp):
                cell = QWidget(card)
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(5)
                lbl = QLabel(sd.label + ":", cell)
                lbl.setObjectName("MutedLabel")
                lbl.setMinimumWidth(148)
                lbl.setMaximumWidth(175)
                lbl.setToolTip(f"{sd.label} ({sd.short}) — Percentile Rank (0–100, 100 = best)")

                le_lo = QLineEdit(cell)
                le_hi = QLineEdit(cell)
                le_lo.setMinimumWidth(44)
                le_hi.setMinimumWidth(44)
                le_lo.setAlignment(Qt.AlignmentFlag.AlignCenter)
                le_hi.setAlignment(Qt.AlignmentFlag.AlignCenter)
                le_lo.setPlaceholderText("Min %")
                le_hi.setPlaceholderText("Max %")
                le_lo.textChanged.connect(self._update_active_summary)
                le_hi.textChanged.connect(self._update_active_summary)
                self._stat_pct_inputs[sd.key] = (le_lo, le_hi)

                dash = QLabel("–", cell)
                dash.setObjectName("MutedLabel")
                cl.addWidget(lbl)
                cl.addWidget(le_lo, 1)
                cl.addWidget(dash)
                cl.addWidget(le_hi, 1)
                cg.addWidget(cell, 1 + idx // 3, idx % 3)
                search_hay = f"{sd.label} {sd.short} {sd.key} {grp}".lower()
                card_cells.append((sd.key, search_hay, cell))

            pct_blay.addWidget(card)
            self._stat_pct_cards.append((grp, card, card_cells))

        pct_blay.addStretch(1)
        pct_scroll.setWidget(pct_body)
        tp_lay.addWidget(pct_scroll, 1)
        self.tabs.addTab(tab_pct, "Percentile Ranks")

        # ══════════════════════════════════════════════════════════════
        # TAB 3: Profile, Club, Nationality, Positions & Contract
        # ══════════════════════════════════════════════════════════════
        tab_prof = QWidget(self.tabs)
        tpf_root = QVBoxLayout(tab_prof)
        tpf_root.setContentsMargins(4, 6, 4, 4)
        tpf_scroll = QScrollArea(tab_prof)
        tpf_scroll.setWidgetResizable(True)
        tpf_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        prof_body = QWidget()
        prof_body.setMinimumWidth(0)
        blay = QVBoxLayout(prof_body)
        blay.setContentsMargins(4, 2, 4, 8)
        blay.setSpacing(10)

        # Card 0: Squad Scope, Club, Nationality & Positions
        c0 = QFrame(prof_body)
        c0.setObjectName("Card")
        g0 = QGridLayout(c0)
        g0.setHorizontalSpacing(10)
        g0.setVerticalSpacing(7)
        t0 = QLabel("Scope, Club, Nationality & Positions", c0)
        t0.setObjectName("CardTitle")
        g0.addWidget(t0, 0, 0, 1, 6)

        self.cb_scope = QComboBox(c0)
        self.cb_scope.addItem("All Clubs (Full Save)", "all")
        self.cb_scope.addItem("My Club Only", "my_club")
        self.cb_scope.currentIndexChanged.connect(self._on_scope_changed)

        self.le_club = QLineEdit(c0)
        self.le_club.setPlaceholderText("Filter by club name (e.g. Levante, Real Madrid)…")
        self.le_club.textChanged.connect(self._update_active_summary)

        self.btn_nations = QPushButton("Select Nationalities (Any)", c0)
        self.btn_nations.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_nations.clicked.connect(self._pick_nations)

        g0.setColumnStretch(1, 1)
        g0.setColumnStretch(3, 1)
        g0.setColumnStretch(5, 1)
        g0.addWidget(QLabel("Club Scope:", c0), 1, 0)
        g0.addWidget(self.cb_scope, 1, 1)
        g0.addWidget(QLabel("Club Name:", c0), 1, 2)
        g0.addWidget(self.le_club, 1, 3)
        g0.addWidget(QLabel("Nationality:", c0), 1, 4)
        g0.addWidget(self.btn_nations, 1, 5)

        pos_row_w = QWidget(c0)
        pos_g = QGridLayout(pos_row_w)
        pos_g.setContentsMargins(0, 0, 0, 0)
        pos_g.setHorizontalSpacing(3)
        pos_g.setVerticalSpacing(4)
        self._pos_btns: dict[str, QPushButton] = {}
        for idx_p, pcode in enumerate(_STATS_POS_ORDER):
            pb = QPushButton(pcode, pos_row_w)
            pb.setCheckable(True)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setMinimumWidth(34)
            pb.clicked.connect(lambda checked, p=pcode: self._on_pos_pill_toggled(p, checked))
            pos_g.addWidget(pb, idx_p // 9, idx_p % 9)
            self._pos_btns[pcode] = pb
        bkt_start = len(_STATS_POS_ORDER)
        for bi, bname in enumerate(("DEF", "MID", "FWD")):
            bb = QPushButton(bname, pos_row_w)
            bb.setCursor(Qt.CursorShape.PointingHandCursor)
            bb.setToolTip(f"Toggle all {bname} positions")
            bb.clicked.connect(lambda _c=False, bn=bname: self._toggle_pos_bucket(bn))
            pos_g.addWidget(bb, (bkt_start + bi) // 9, (bkt_start + bi) % 9)
        b_pclr = QPushButton("Clear", pos_row_w)
        b_pclr.setCursor(Qt.CursorShape.PointingHandCursor)
        b_pclr.clicked.connect(self._clear_positions)
        pos_g.addWidget(b_pclr, (bkt_start + 3) // 9, (bkt_start + 3) % 9)
        pos_g.setColumnStretch(9, 1)
        g0.addWidget(QLabel("Positions:", c0), 2, 0)
        g0.addWidget(pos_row_w, 2, 1, 1, 5)
        blay.addWidget(c0)

        # Card 1: Age, Ability, Role Scores, Reputation & Finances
        c1 = QFrame(prof_body)
        c1.setObjectName("Card")
        g1 = QGridLayout(c1)
        g1.setHorizontalSpacing(10)
        g1.setVerticalSpacing(6)
        t1 = QLabel("Age, Ability, Role Scores, Reputation & Finances (Min – Max)", c1)
        t1.setObjectName("CardTitle")
        g1.addWidget(t1, 0, 0, 1, 6)

        ht_lbl = "Height (ft)" if self.height_unit == "ft" else "Height (cm)"
        ht_ph_min = "6'0\"" if self.height_unit == "ft" else "Min"
        ht_ph_max = "6'5\"" if self.height_unit == "ft" else "Max"
        specs1 = [
            ("age_min", "age_max", "Age", None, "Min", "Max"),
            ("ca_min", "ca_max", "CA", "ca", "Min", "Max"),
            ("pa_min", "pa_max", "PA", "pa", "Min", "Max"),
            ("gap_min", "gap_max", "Gap", "gap", "Min", "Max"),
            ("dev_min", "dev_max", "Dev%", "dev_pct", "Min", "Max"),
            ("proj_min", "proj_max", "Proj CA", "proj_ca", "Min", "Max"),
            ("col:best_ip_score:min", "col:best_ip_score:max", "Best IP Score", "best_ip_score", "Min", "Max"),
            ("col:best_oop_score:min", "col:best_oop_score:max", "Best OOP Score", "best_oop_score", "Min", "Max"),
            ("col:caps:min", "col:caps:max", "Int'l Caps", None, "Min", "Max"),
            ("col:rep_current:min", "col:rep_current:max", "Player Rep", "rep_current", "Min", "Max"),
            ("col:club_reputation:min", "col:club_reputation:max", "Club Rep", "club_reputation", "Min", "Max"),
            ("height_min", "height_max", ht_lbl, None, ht_ph_min, ht_ph_max),
            ("val_min", "val_max", f"Value ({self.currency})", None, "Min", "e.g. 20M"),
            ("wage_min", "wage_max", f"Wage/yr ({self.currency})", None, "Min", "e.g. 3M"),
            ("rc_min", "rc_max", f"Rel. Clause ({self.currency})", None, "Min", "e.g. 20M"),
        ]
        for ci in (1, 3, 5):
            g1.setColumnStretch(ci, 1)
        for idx, (k_min, k_max, label, priv_col, ph_lo, ph_hi) in enumerate(specs1):
            r_i = 1 + idx // 3
            c_i = (idx % 3) * 2
            lbl = QLabel(label + ":", c1)
            lbl.setObjectName("MutedLabel")
            g1.addWidget(lbl, r_i, c_i)
            g1.addWidget(
                _make_range_pair(
                    c1, k_min, k_max,
                    summary_label=label.split(" (")[0],
                    priv_col=priv_col, ph_min=ph_lo, ph_max=ph_hi,
                ),
                r_i, c_i + 1,
            )
        blay.addWidget(c1)

        # Card 2: Contract, Loan, Foot, Eligibility, Gender & Special Skills
        c2 = QFrame(prof_body)
        c2.setObjectName("Card")
        g2 = QGridLayout(c2)
        g2.setHorizontalSpacing(10)
        g2.setVerticalSpacing(6)
        t2 = QLabel("Contract, Loan, Foot, Eligibility & Special Skills", c2)
        t2.setObjectName("CardTitle")
        g2.addWidget(t2, 0, 0, 1, 4)

        self.chk_free = QCheckBox("Free Transfers Only (Unattached)", c2)
        self.cb_loan = QComboBox(c2)
        self.cb_loan.addItem("All Players (Include Loans)", "")
        self.cb_loan.addItem("Exclude Loaned-Out / External Loans", "exclude")
        self.cb_loan.addItem("On Loan Only", "only")

        self.cb_expiry = QComboBox(c2)
        self.cb_expiry.addItem("Any Contract Expiry", "")
        self.cb_expiry.addItem("Expiring within 6 months", "exp_6")
        self.cb_expiry.addItem("Expiring within 12 months", "exp_12")
        self.cb_expiry.addItem("Free or Expiring within 6 months", "free_or_6")
        self.cb_expiry.addItem("Free or Expiring within 12 months", "free_or_12")

        self.cb_foot = QComboBox(c2)
        self.cb_foot.addItem("Any Foot", "")
        self.cb_foot.addItem("Strong Left Foot (15+)", "left")
        self.cb_foot.addItem("Strong Right Foot (15+)", "right")
        self.cb_foot.addItem("Either / Both Feet (15+)", "both")
        self.cb_foot.addItem("Left Dominant", "left_dom")
        self.cb_foot.addItem("Right Dominant", "right_dom")

        self.cb_hg = QComboBox(c2)
        self.cb_hg.addItem("Any Homegrown Status", "")
        self.cb_hg.addItem("Trained in Nation (My Club's Nation)", "nation")
        self.cb_hg.addItem("Trained at Club (My Club)", "club")
        self.cb_hg.addItem("Domestic Nationality (My Club's Nation)", "domestic")

        self.cb_eu = QComboBox(c2)
        self.cb_eu.addItem("Any EU / EEA Status", "")
        self.cb_eu.addItem("EU National", "eu")
        self.cb_eu.addItem("EEA / Switzerland National", "eea")
        self.cb_eu.addItem("Non-EU National", "non_eu")

        self.cb_rc_mode = QComboBox(c2)
        self.cb_rc_mode.addItem("Any Release Clause", "")
        self.cb_rc_mode.addItem("Has Release Clause", "has")
        self.cb_rc_mode.addItem("No Release Clause", "none")

        self.cb_gender = QComboBox(c2)
        self.cb_gender.addItem("All Players (Default for Stats)", "all")
        self.cb_gender.addItem("Exclude Women", "exclude_women")
        self.cb_gender.addItem("Men Only", "men")
        self.cb_gender.addItem("Women Only", "women")

        g2.setColumnStretch(1, 1)
        g2.setColumnStretch(3, 1)
        g2.addWidget(self.chk_free, 1, 0, 1, 2)
        g2.addWidget(QLabel("Gender Filter:", c2), 1, 2)
        g2.addWidget(self.cb_gender, 1, 3)
        g2.addWidget(QLabel("Loan Status:", c2), 2, 0)
        g2.addWidget(self.cb_loan, 2, 1)
        g2.addWidget(QLabel("Contract Expiry:", c2), 2, 2)
        g2.addWidget(self.cb_expiry, 2, 3)
        g2.addWidget(QLabel("Preferred Foot:", c2), 3, 0)
        g2.addWidget(self.cb_foot, 3, 1)
        g2.addWidget(QLabel("Homegrown:", c2), 3, 2)
        g2.addWidget(self.cb_hg, 3, 3)
        g2.addWidget(QLabel("EU / EEA:", c2), 4, 0)
        g2.addWidget(self.cb_eu, 4, 1)
        g2.addWidget(QLabel("Release Clause:", c2), 4, 2)
        g2.addWidget(self.cb_rc_mode, 4, 3)

        sk_row = QHBoxLayout()
        sk_row.setContentsMargins(0, 0, 0, 0)
        self.btn_skills = QPushButton("Select Special Skills (Any)", c2)
        self.btn_skills.clicked.connect(self._pick_skills)
        self.cb_skill_mode = QComboBox(c2)
        self.cb_skill_mode.addItem("Match ALL selected", "all")
        self.cb_skill_mode.addItem("Match ANY selected", "any")
        sk_row.addWidget(self.btn_skills, 1)
        sk_row.addWidget(self.cb_skill_mode)
        sk_w = QWidget(c2)
        sk_w.setLayout(sk_row)
        g2.addWidget(QLabel("Special Skills:", c2), 5, 0)
        g2.addWidget(sk_w, 5, 1, 1, 3)
        blay.addWidget(c2)
        blay.addStretch(1)

        tpf_scroll.setWidget(prof_body)
        tpf_root.addWidget(tpf_scroll, 1)
        self.tabs.addTab(tab_prof, "Profile, Club & Contract")

        # ══════════════════════════════════════════════════════════════
        # TAB 4: Attributes & Hidden (All 13 Hidden + All 47 Visible)
        # ══════════════════════════════════════════════════════════════
        tab_attr = QWidget(self.tabs)
        ta_root = QVBoxLayout(tab_attr)
        ta_root.setContentsMargins(4, 6, 4, 4)
        ta_scroll = QScrollArea(tab_attr)
        ta_scroll.setWidgetResizable(True)
        ta_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        attr_body = QWidget()
        attr_body.setMinimumWidth(0)
        attr_blay = QVBoxLayout(attr_body)
        attr_blay.setContentsMargins(4, 2, 4, 8)
        attr_blay.setSpacing(10)

        c3 = QFrame(attr_body)
        c3.setObjectName("Card")
        g3 = QGridLayout(c3)
        g3.setHorizontalSpacing(10)
        g3.setVerticalSpacing(5)
        t3 = QLabel("Hidden & Personality Attributes (All 13 — Min – Max)", c3)
        t3.setObjectName("CardTitle")
        g3.addWidget(t3, 0, 0, 1, 6)
        for ci in (1, 3, 5):
            g3.setColumnStretch(ci, 1)
        _hidden_legacy_keys = {
            "prof": ("prof_min", "prof_max"),
            "amb": ("amb_min", "amb_max"),
            "pres": ("pres_min", "pres_max"),
            "cons": ("cons_min", "cons_max"),
            "imp_m": ("impm_min", "impm_max"),
            "inj": ("inj_min", "inj_max"),
        }
        for idx, (hkey, hname, _hsub, _hcore) in enumerate(PRIVACY_HIDDEN_ATTR_META):
            r_i = 1 + idx // 3
            c_i = (idx % 3) * 2
            k_min, k_max = _hidden_legacy_keys.get(hkey, (f"col:{hkey}:min", f"col:{hkey}:max"))
            lbl = QLabel(hname + ":", c3)
            lbl.setObjectName("MutedLabel")
            g3.addWidget(lbl, r_i, c_i)
            g3.addWidget(_make_range_pair(c3, k_min, k_max, summary_label=hname, priv_col=hkey), r_i, c_i + 1)
        attr_blay.addWidget(c3)

        c4 = QFrame(attr_body)
        c4.setObjectName("Card")
        c4_root = QVBoxLayout(c4)
        c4_root.setContentsMargins(10, 8, 10, 10)
        c4_root.setSpacing(6)
        hdr4 = QHBoxLayout()
        t4 = QLabel("All Player Attributes (All 47 — Min – Max)", c4)
        t4.setObjectName("CardTitle")
        self.le_attr_search = QLineEdit(c4)
        self.le_attr_search.setPlaceholderText("Filter attributes (e.g. Pace, Finishing, Reflexes)…")
        self.le_attr_search.setMaximumWidth(280)
        hdr4.addWidget(t4)
        hdr4.addStretch(1)
        hdr4.addWidget(self.le_attr_search)
        c4_root.addLayout(hdr4)

        self._attr_cat_headers: list[tuple[QLabel, list[tuple[str, QWidget]]]] = []
        _legacy_attr_keys = {
            "Determination": ("det_min", "det_max"),
            "Work Rate": ("wor_min", "wor_max"),
            "Pace": ("pace_min", "pace_max"),
            "Acceleration": ("acc_min", "acc_max"),
        }
        grouped_attrs: dict[str, list[str]] = {"Technical": [], "Mental": ["Determination"], "Physical": [], "Goalkeeping": []}
        for aname in ALL_ATTR_NAMES:
            grouped_attrs[_attr_cat(aname)].append(aname)
        for lst in grouped_attrs.values():
            lst.sort()

        for cat_name in ("Technical", "Mental", "Physical", "Goalkeeping"):
            names = grouped_attrs[cat_name]
            cat_lbl = QLabel(f"{cat_name} ({len(names)})", c4)
            cat_lbl.setStyleSheet("font-weight: 700; color: #60a5fa; padding-top: 4px;")
            c4_root.addWidget(cat_lbl)
            grid_w = QWidget(c4)
            ga = QGridLayout(grid_w)
            ga.setContentsMargins(0, 0, 0, 2)
            ga.setHorizontalSpacing(10)
            ga.setVerticalSpacing(5)
            for ci in (0, 1, 2):
                ga.setColumnStretch(ci, 1)
            cat_cells: list[tuple[str, QWidget]] = []
            for idx, aname in enumerate(names):
                cell = QWidget(grid_w)
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(6)
                lbl = QLabel(aname + ":", cell)
                lbl.setObjectName("MutedLabel")
                lbl.setMinimumWidth(112)
                k_min, k_max = _legacy_attr_keys.get(aname, (f"attr:{aname}:min", f"attr:{aname}:max"))
                priv_k = "det" if aname == "Determination" else f"attr:{aname}"
                pair = _make_range_pair(cell, k_min, k_max, summary_label=aname, priv_col=priv_k)
                cl.addWidget(lbl)
                cl.addWidget(pair, 1)
                ga.addWidget(cell, idx // 3, idx % 3)
                cat_cells.append((aname.lower(), cell))
            c4_root.addWidget(grid_w)
            self._attr_cat_headers.append((cat_lbl, cat_cells))

        self.le_attr_search.textChanged.connect(self._filter_attr_cells)
        attr_blay.addWidget(c4)
        attr_blay.addStretch(1)
        ta_scroll.setWidget(attr_body)
        ta_root.addWidget(ta_scroll, 1)
        self.tabs.addTab(tab_attr, "Attributes & Hidden")

        # Signals for Profile dropdowns
        self.chk_free.toggled.connect(self._update_active_summary)
        for cb in (self.cb_loan, self.cb_expiry, self.cb_foot, self.cb_hg, self.cb_eu, self.cb_rc_mode, self.cb_gender, self.cb_skill_mode):
            cb.currentIndexChanged.connect(self._update_active_summary)

        # ── Footer ──
        foot = QHBoxLayout()
        foot.setSpacing(10)
        b_clear = QPushButton("Clear All Filters", self)
        b_clear.setProperty("variant", "danger")
        self.lbl_active_filters = QLabel("No filters chosen", self)
        self.lbl_active_filters.setObjectName("MutedLabel")
        self.lbl_active_filters.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_active_filters.setWordWrap(True)
        self.lbl_active_filters.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_active_filters.setMinimumWidth(0)
        b_cancel = QPushButton("Cancel", self)
        b_apply = QPushButton("Apply Filters", self)
        b_apply.setProperty("variant", "primary")
        b_clear.clicked.connect(lambda: self._apply_preset("reset"))
        b_cancel.clicked.connect(self.reject)
        b_apply.clicked.connect(self._accept_filters)
        foot.addWidget(b_clear, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(self.lbl_active_filters, 1, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(b_cancel, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(b_apply, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(foot)

        self._no_wheel_filter = _NoWheelFilter(self)
        for cb in self.findChildren(QComboBox):
            cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            cb.installEventFilter(self._no_wheel_filter)

    def _sync_cohort_btn(self) -> None:
        self.btn_cohort_mode.setText("Cohort: vs Same Pos" if self._vs_same_pos else "Cohort: vs All Players")
        self.btn_cohort_mode.setProperty("variant", "active" if self._vs_same_pos else "")
        self.btn_cohort_mode.style().unpolish(self.btn_cohort_mode)
        self.btn_cohort_mode.style().polish(self.btn_cohort_mode)

    def _on_cohort_toggled(self, checked: bool) -> None:
        self._vs_same_pos = bool(checked)
        self._sync_cohort_btn()

    def _on_scope_changed(self) -> None:
        sc = str(self.cb_scope.currentData() or "all")
        self._scope = sc if sc in ("my_club", "all") else "all"
        prev_sup = self._suppress_summary
        self._suppress_summary = True
        try:
            self._refresh_privacy_field_states()
        finally:
            self._suppress_summary = prev_sup
        if self._raw_group_filter == "Active Only":
            self._filter_raw_stat_cards()
        if self._pct_group_filter == "Active Only":
            self._filter_pct_stat_cards()
        self._update_active_summary()

    def _sync_pos_buttons(self) -> None:
        for pcode, pb in self._pos_btns.items():
            chk = pcode in self._selected_positions
            pb.blockSignals(True)
            pb.setChecked(chk)
            pb.setProperty("variant", "active" if chk else "")
            pb.style().unpolish(pb)
            pb.style().polish(pb)
            pb.blockSignals(False)

    def _on_pos_pill_toggled(self, pcode: str, checked: bool) -> None:
        if checked:
            self._selected_positions.add(pcode)
        else:
            self._selected_positions.discard(pcode)
        self._sync_pos_buttons()
        self._update_active_summary()

    def _toggle_pos_bucket(self, bucket: str) -> None:
        members = _STATS_POS_BUCKETS.get(bucket, ())
        if not members:
            return
        if all(p in self._selected_positions for p in members):
            self._selected_positions.difference_update(members)
        else:
            self._selected_positions.update(members)
        self._sync_pos_buttons()
        self._update_active_summary()

    def _clear_positions(self) -> None:
        self._selected_positions.clear()
        self._sync_pos_buttons()
        self._update_active_summary()

    def _set_raw_group_filter(self, grp: str) -> None:
        self._raw_group_filter = grp
        for gname, gb in self._raw_group_btns.items():
            chk = gname == grp
            gb.setChecked(chk)
            gb.setProperty("variant", "active" if chk else "")
            gb.style().unpolish(gb)
            gb.style().polish(gb)
        self._filter_raw_stat_cards()

    def _filter_raw_stat_cards(self, *_args: Any) -> None:
        q = self.le_raw_search.text().strip().lower()
        grp_f = self._raw_group_filter
        for grp, card, cells in self._stat_raw_cards:
            if grp_f not in ("All", "Active Only") and grp != grp_f:
                card.setVisible(False)
                continue
            any_vis = False
            for skey, hay, cell_w in cells:
                le_lo, le_hi = self._stat_raw_inputs[skey]
                has_val = bool(
                    le_lo.isEnabled()
                    and (
                        self._is_valid_stat_bound(le_lo.text(), skey, is_pct=False)
                        or self._is_valid_stat_bound(le_hi.text(), skey, is_pct=False)
                    )
                )
                vis = ((not q) or (q in hay)) and (grp_f != "Active Only" or has_val)
                cell_w.setVisible(vis)
                if vis:
                    any_vis = True
            card.setVisible(any_vis)

    def _set_pct_group_filter(self, grp: str) -> None:
        self._pct_group_filter = grp
        for gname, gb in self._pct_group_btns.items():
            chk = gname == grp
            gb.setChecked(chk)
            gb.setProperty("variant", "active" if chk else "")
            gb.style().unpolish(gb)
            gb.style().polish(gb)
        self._filter_pct_stat_cards()

    def _filter_pct_stat_cards(self, *_args: Any) -> None:
        q = self.le_pct_search.text().strip().lower()
        grp_f = self._pct_group_filter
        for grp, card, cells in self._stat_pct_cards:
            if grp_f not in ("All", "Active Only") and grp != grp_f:
                card.setVisible(False)
                continue
            any_vis = False
            for skey, hay, cell_w in cells:
                le_lo, le_hi = self._stat_pct_inputs[skey]
                has_val = bool(
                    le_lo.isEnabled()
                    and (
                        self._is_valid_stat_bound(le_lo.text(), skey, is_pct=True)
                        or self._is_valid_stat_bound(le_hi.text(), skey, is_pct=True)
                    )
                )
                vis = ((not q) or (q in hay)) and (grp_f != "Active Only" or has_val)
                cell_w.setVisible(vis)
                if vis:
                    any_vis = True
            card.setVisible(any_vis)

    def _filter_attr_cells(self, text: str) -> None:
        q = text.strip().lower()
        for cat_lbl, cells in self._attr_cat_headers:
            any_vis = False
            for low_name, cell_w in cells:
                vis = (not q) or (q in low_name)
                cell_w.setVisible(vis)
                if vis:
                    any_vis = True
            cat_lbl.setVisible(any_vis)

    def _apply_range_pair_privacy(
        self,
        le_min: QLineEdit,
        le_max: QLineEdit,
        priv_col: str | None,
        ph_min: str,
        ph_max: str,
    ) -> None:
        hidden = bool(priv_col and is_col_hidden_by_privacy(priv_col, self.privacy))
        masked = bool(not hidden and priv_col and is_col_masked_by_privacy(priv_col, self.privacy, self._scope))
        if hidden or masked:
            le_min.setEnabled(False)
            le_max.setEnabled(False)
            le_min.clear()
            le_max.clear()
            ph = "Hidden" if hidden else "Masked"
            le_min.setPlaceholderText(ph)
            le_max.setPlaceholderText(ph)
            tip = (
                "Disabled while Attribute Masking is active for external players (switch scope to My Club or adjust Settings → Privacy)."
                if masked
                else ""
            )
            le_min.setToolTip(tip)
            le_max.setToolTip(tip)
        else:
            le_min.setEnabled(True)
            le_max.setEnabled(True)
            le_min.setPlaceholderText(ph_min)
            le_max.setPlaceholderText(ph_max)
            le_min.setToolTip("")
            le_max.setToolTip("")

    def _refresh_privacy_field_states(self) -> None:
        for le_min, le_max, priv_col, ph_min, ph_max in self._range_pairs:
            self._apply_range_pair_privacy(le_min, le_max, priv_col, ph_min, ph_max)
        if hasattr(self, "cb_foot"):
            foot_masked = is_col_masked_by_privacy("left_foot", self.privacy, self._scope)
            self.cb_foot.setEnabled(not foot_masked)
            if foot_masked:
                self._set_combo(self.cb_foot, "")
            self.cb_foot.setToolTip(
                "Disabled while Attribute Masking is active for external players (switch scope to My Club or adjust Settings → Privacy)."
                if foot_masked
                else ""
            )
        _signed_keys = _STATS_SIGNED_KEYS
        for skey, (le_lo, le_hi) in self._stat_raw_inputs.items():
            blocked, reason = _stat_is_blocked_for_stats_filter(skey, self.privacy, scope=self._scope)
            sd = _se.STAT_BY_KEY.get(skey)
            if blocked:
                le_lo.setEnabled(False)
                le_hi.setEnabled(False)
                le_lo.setPlaceholderText(reason)
                le_hi.setPlaceholderText(reason)
                tip = (
                    "Pressure counts are unavailable in FM27 archived seasons."
                    if reason == "Archive N/A"
                    else f"Disabled by active Privacy / Masking settings ({reason})."
                )
                le_lo.setToolTip(tip)
                le_hi.setToolTip(tip)
            else:
                le_lo.setEnabled(True)
                le_hi.setEnabled(True)
                ph_lo = "-Min" if skey in _signed_keys else ("0%" if (sd and sd.fmt == "pct") else "Min")
                ph_hi = "+Max" if skey in _signed_keys else ("100%" if (sd and sd.fmt == "pct") else "Max")
                le_lo.setPlaceholderText(ph_lo)
                le_hi.setPlaceholderText(ph_hi)
                le_lo.setToolTip("")
                le_hi.setToolTip("")
        for skey, (le_lo, le_hi) in self._stat_pct_inputs.items():
            blocked, reason = _stat_is_blocked_for_stats_filter(skey, self.privacy, scope=self._scope)
            if blocked:
                le_lo.setEnabled(False)
                le_hi.setEnabled(False)
                le_lo.setPlaceholderText(reason)
                le_hi.setPlaceholderText(reason)
                tip = (
                    "Pressure counts are unavailable in FM27 archived seasons."
                    if reason == "Archive N/A"
                    else f"Disabled by active Privacy / Masking settings ({reason})."
                )
                le_lo.setToolTip(tip)
                le_hi.setToolTip(tip)
            else:
                le_lo.setEnabled(True)
                le_hi.setEnabled(True)
                le_lo.setPlaceholderText("Min %")
                le_hi.setPlaceholderText("Max %")
                le_lo.setToolTip("")
                le_hi.setToolTip("")

    def _set_combo(self, cb: QComboBox, val: Any) -> None:
        for i in range(cb.count()):
            if cb.itemData(i) == val:
                cb.setCurrentIndex(i)
                return
        if cb.count() > 0:
            cb.setCurrentIndex(0)

    def _update_nations_btn(self) -> None:
        n = len(self._selected_nations)
        if n == 0:
            self.btn_nations.setText("Select Nationalities (Any)")
        elif n <= 2:
            lbls = [NATION_KEY_NAMES.get(c, c) for c in self._selected_nations]
            self.btn_nations.setText(", ".join(lbls).replace("&", "&&"))
        else:
            self.btn_nations.setText(f"{n} Nationalities selected")

    def _pick_nations(self) -> None:
        items = sorted(((k, f"{v} ({k})") for k, v in NATION_KEY_NAMES.items()), key=lambda x: x[1].lower())
        dlg = MultiSelectDialog("Filter by Nationality", items, list(self._selected_nations), parent=self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._selected_nations = sorted({str(x).strip().upper() for x in dlg.selected_keys() if str(x).strip()})
                self._update_nations_btn()
                self._update_active_summary()
        finally:
            dlg.hide()
            dlg.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _update_skills_btn(self) -> None:
        n = len(self._selected_skill_ids)
        self.btn_skills.setText(f"Select Special Skills ({n} selected)" if n else "Select Special Skills (Any)")

    def _pick_skills(self) -> None:
        items = [(str(s["id"]), str(s["name"])) for s in self.skills_catalog]
        dlg = MultiSelectDialog("Special Skills", items, [str(x) for x in self._selected_skill_ids], parent=self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._selected_skill_ids = [int(x) for x in dlg.selected_keys() if x.isascii() and x.isdigit()]
                self._update_skills_btn()
                self._update_active_summary()
        finally:
            dlg.hide()
            dlg.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _is_valid_stat_bound(self, raw: str, stat_key: str, *, is_pct: bool) -> bool:
        s = str(raw or "").strip()
        if not s:
            return False
        if not is_pct:
            sd = _se.STAT_BY_KEY.get(stat_key)
            if sd is not None and sd.fmt == "money":
                return parse_money_bound(s, self.currency, 1.18) is not None
        s = s.replace(" ", "").replace("\u00a0", "").replace("\u2212", "-")
        if s.endswith("%"):
            s = s[:-1].strip()
        if is_pct and len(s) > 2 and s[-2:].lower() in ("st", "nd", "rd", "th"):
            s = s[:-2].strip()
        if "," in s:
            if "." in s:
                if s.rfind(",") > s.rfind("."):
                    s = s.replace(".", "").replace(",", ".")
                else:
                    s = s.replace(",", "")
            else:
                parts = s.split(",")
                p0 = parts[0].lstrip("+-")
                if len(parts) >= 2 and p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                    s = "".join(parts)
                else:
                    s = s.replace(",", ".")
        elif s.count(".") > 1:
            parts = s.split(".")
            p0 = parts[0].lstrip("+-")
            if p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                s = "".join(parts)
        try:
            fv = float(s)
            return math.isfinite(fv)
        except ValueError:
            return False

    def _is_valid_profile_bound(self, fk: str, raw: str) -> bool:
        s = str(raw or "").strip()
        if not s:
            return False
        return bool(qf_fields_to_col_filters({fk: s}, currency=self.currency, eur_rate=1.18, height_unit=self.height_unit))

    def _load_all_values(
        self,
        adv: dict[str, Any],
        fields: dict[str, str],
        stat_filters: dict[str, dict[str, str]],
        stat_pct_filters: dict[str, dict[str, str]],
        club_text: str,
        nation_codes: list[str],
    ) -> None:
        self._suppress_summary = True
        try:
            self._archive_preserved_raw: dict[str, dict[str, str]] = {}
            self._archive_preserved_pct: dict[str, dict[str, str]] = {}
            self.cb_scope.blockSignals(True)
            self._set_combo(self.cb_scope, self._scope)
            self.cb_scope.blockSignals(False)
            self.le_club.setText(str(club_text or "").strip())
            self._selected_nations = sorted({str(x).strip().upper() for x in (nation_codes or []) if str(x).strip()})
            self._update_nations_btn()
            self._sync_pos_buttons()

            for skey, (le_lo, le_hi) in self._stat_raw_inputs.items():
                spec = stat_filters.get(skey) if isinstance(stat_filters, dict) else None
                if le_lo.isEnabled() and isinstance(spec, dict):
                    le_lo.setText(_qf_str_bound(spec.get("min")))
                    le_hi.setText(_qf_str_bound(spec.get("max")))
                else:
                    le_lo.clear()
                    le_hi.clear()
                    if isinstance(spec, dict) and _stat_is_blocked_for_stats_filter(skey, self.privacy, scope=self._scope)[1] == "Archive N/A":
                        lo_s, hi_s = _qf_str_bound(spec.get("min")), _qf_str_bound(spec.get("max"))
                        if lo_s or hi_s:
                            self._archive_preserved_raw[skey] = {k: v for k, v in (("min", lo_s), ("max", hi_s)) if v}

            for skey, (le_lo, le_hi) in self._stat_pct_inputs.items():
                spec = stat_pct_filters.get(skey) if isinstance(stat_pct_filters, dict) else None
                if le_lo.isEnabled() and isinstance(spec, dict):
                    le_lo.setText(_qf_str_bound(spec.get("min")))
                    le_hi.setText(_qf_str_bound(spec.get("max")))
                else:
                    le_lo.clear()
                    le_hi.clear()
                    if isinstance(spec, dict) and _stat_is_blocked_for_stats_filter(skey, self.privacy, scope=self._scope)[1] == "Archive N/A":
                        lo_s, hi_s = _qf_str_bound(spec.get("min")), _qf_str_bound(spec.get("max"))
                        if lo_s or hi_s:
                            self._archive_preserved_pct[skey] = {k: v for k, v in (("min", lo_s), ("max", hi_s)) if v}

            for k, le in self._fields.items():
                if not le.isEnabled():
                    le.clear()
                else:
                    raw_v = fields.get(k) if isinstance(fields, dict) else None
                    le.setText(_qf_str_bound(raw_v))

            self.chk_free.setChecked(bool(adv.get("free_transfer", False)))
            self._set_combo(self.cb_loan, str(adv.get("loan_mode") or ""))
            self._set_combo(self.cb_expiry, str(adv.get("contract_expiry") or ""))
            self._set_combo(self.cb_foot, str(adv.get("foot_mode") or "") if self.cb_foot.isEnabled() else "")
            self._set_combo(self.cb_hg, str(adv.get("hg_mode") or ""))
            self._set_combo(self.cb_eu, str(adv.get("eu_mode") or ""))
            self._set_combo(self.cb_rc_mode, str(adv.get("release_clause_mode") or ""))
            self._set_combo(self.cb_gender, str(adv.get("gender_mode") or "all"))
            self._set_combo(self.cb_skill_mode, str(adv.get("skill_mode") or "all"))
            self._selected_skill_ids = [
                int(str(x)) for x in (adv.get("skill_ids") or [])
                if not isinstance(x, bool) and str(x).isascii() and str(x).isdigit()
            ]
            self._update_skills_btn()
        finally:
            self._suppress_summary = False
        self._update_active_summary()

    def _clear_all_inputs(self) -> None:
        self._suppress_summary = True
        try:
            self._archive_preserved_raw = {}
            self._archive_preserved_pct = {}
            for le_lo, le_hi in self._stat_raw_inputs.values():
                le_lo.clear()
                le_hi.clear()
            for le_lo, le_hi in self._stat_pct_inputs.values():
                le_lo.clear()
                le_hi.clear()
            for le in self._fields.values():
                le.clear()
            self.le_club.clear()
            self._selected_nations = []
            self._update_nations_btn()
            self._selected_positions.clear()
            self._sync_pos_buttons()
            self._scope = "all"
            self.cb_scope.blockSignals(True)
            self._set_combo(self.cb_scope, "all")
            self.cb_scope.blockSignals(False)
            self.chk_free.setChecked(False)
            self._set_combo(self.cb_loan, "")
            self._set_combo(self.cb_expiry, "")
            self._set_combo(self.cb_foot, "")
            self._set_combo(self.cb_hg, "")
            self._set_combo(self.cb_eu, "")
            self._set_combo(self.cb_rc_mode, "")
            self._set_combo(self.cb_gender, "all")
            self._set_combo(self.cb_skill_mode, "all")
            self._selected_skill_ids = []
            self._update_skills_btn()
            self._refresh_privacy_field_states()
        finally:
            self._suppress_summary = False

    def _set_raw_if_enabled(self, skey: str, *, lo: str = "", hi: str = "") -> None:
        pair = self._stat_raw_inputs.get(skey)
        if pair is None:
            return
        le_lo, le_hi = pair
        if le_lo.isEnabled():
            if lo:
                le_lo.setText(lo)
            if hi:
                le_hi.setText(hi)

    def _set_pct_if_enabled(self, skey: str, *, lo: str = "", hi: str = "") -> None:
        pair = self._stat_pct_inputs.get(skey)
        if pair is None:
            return
        le_lo, le_hi = pair
        if le_lo.isEnabled():
            if lo:
                le_lo.setText(lo)
            if hi:
                le_hi.setText(hi)

    def _apply_preset(self, key: str) -> None:
        self._clear_all_inputs()
        if key == "finisher":
            self._set_raw_if_enabled("goals_p90", lo="0.45")
            self._set_raw_if_enabled("xg_p90", lo="0.35")
            self._set_raw_if_enabled("conv_pct", lo="18")
            self._set_raw_if_enabled("xg_overperf", lo="0")
            self.tabs.setCurrentIndex(0)
        elif key == "creator":
            self._set_raw_if_enabled("key_pass_p90", lo="2.0")
            self._set_raw_if_enabled("xa_p90", lo="0.25")
            self._set_raw_if_enabled("prog_pass_p90", lo="4.0")
            self.tabs.setCurrentIndex(0)
        elif key == "bpd":
            self._set_raw_if_enabled("pass_pct", lo="86")
            self._set_raw_if_enabled("prog_pass_p90", lo="4.5")
            self._set_raw_if_enabled("hdrs_pct", lo="60")
            self._set_raw_if_enabled("tkl_comp_p90", lo="1.5")
            self._selected_positions = {"DC"}
            self._sync_pos_buttons()
            self.tabs.setCurrentIndex(0)
        elif key == "presser":
            self._set_raw_if_enabled("press_comp_p90", lo="18")
            self._set_raw_if_enabled("tkl_comp_p90", lo="2.0")
            self._set_raw_if_enabled("interceptions_p90", lo="1.5")
            self._set_raw_if_enabled("poss_won_p90", lo="6.0")
            self.tabs.setCurrentIndex(0)
        elif key == "dribbler":
            self._set_raw_if_enabled("dribbles_p90", lo="3.0")
            self._set_raw_if_enabled("op_key_pass_p90", lo="1.5")
            self._set_raw_if_enabled("xg_xa_p90", lo="0.45")
            self.tabs.setCurrentIndex(0)
        elif key == "gk":
            self._set_raw_if_enabled("save_pct", lo="76")
            self._set_raw_if_enabled("xg_prev_p90", lo="0.10")
            self._set_raw_if_enabled("goals_allowed_p90", hi="1.10")
            self._selected_positions = {"GK"}
            self._sync_pos_buttons()
            self.tabs.setCurrentIndex(0)
        elif key == "top15":
            self._set_pct_if_enabled("avg_rating", lo="85")
            self._set_pct_if_enabled("xg_xa_p90", lo="80")
            self._set_pct_if_enabled("pass_pct", lo="75")
            self.tabs.setCurrentIndex(1)
        elif key == "wonderkid":
            self._fields["age_max"].setText("21")
            if self._fields["pa_min"].isEnabled():
                self._fields["pa_min"].setText("145")
            if self._fields["dev_min"].isEnabled():
                self._fields["dev_min"].setText("55")
            self.tabs.setCurrentIndex(2)
        if self._raw_group_filter == "Active Only":
            self._filter_raw_stat_cards()
        if self._pct_group_filter == "Active Only":
            self._filter_pct_stat_cards()
        self._update_active_summary()

    def _collect_active_summary_items(self) -> tuple[list[str], tuple[int, int, int, int]]:
        raw_items: list[str] = []
        pct_items: list[str] = []
        prof_items: list[str] = []
        attr_items: list[str] = []

        for skey, (le_lo, le_hi) in self._stat_raw_inputs.items():
            if not le_lo.isEnabled():
                continue
            lo = le_lo.text().strip()
            hi = le_hi.text().strip()
            lo_ok = lo if self._is_valid_stat_bound(lo, skey, is_pct=False) else ""
            hi_ok = hi if self._is_valid_stat_bound(hi, skey, is_pct=False) else ""
            if not lo_ok and not hi_ok:
                continue
            sd = _se.STAT_BY_KEY.get(skey)
            tag = sd.short if sd else skey
            if lo_ok and hi_ok:
                raw_items.append(f"{tag}: {lo_ok}–{hi_ok}")
            elif lo_ok:
                raw_items.append(f"{tag}: ≥{lo_ok}")
            else:
                raw_items.append(f"{tag}: ≤{hi_ok}")

        for skey, (le_lo, le_hi) in self._stat_pct_inputs.items():
            if not le_lo.isEnabled():
                continue
            lo = le_lo.text().strip()
            hi = le_hi.text().strip()
            lo_ok = lo if self._is_valid_stat_bound(lo, skey, is_pct=True) else ""
            hi_ok = hi if self._is_valid_stat_bound(hi, skey, is_pct=True) else ""
            if not lo_ok and not hi_ok:
                continue
            sd = _se.STAT_BY_KEY.get(skey)
            tag = f"{sd.short} Pct" if sd else f"{skey} Pct"
            if lo_ok and hi_ok:
                pct_items.append(f"{tag}: {lo_ok}–{hi_ok}%")
            elif lo_ok:
                pct_items.append(f"{tag}: ≥{lo_ok}%")
            else:
                pct_items.append(f"{tag}: ≤{hi_ok}%")

        if self._scope == "my_club":
            prof_items.append("Scope: My Club")
        club_txt = self.le_club.text().strip()
        if club_txt:
            prof_items.append(f"Club: {club_txt}")
        if self._selected_nations:
            if len(self._selected_nations) <= 2:
                prof_items.append("Nation: " + ", ".join(NATION_KEY_NAMES.get(c, c) for c in self._selected_nations))
            else:
                prof_items.append(f"Nations: {len(self._selected_nations)}")
        if self._selected_positions:
            ordered = [p for p in _STATS_POS_ORDER if p in self._selected_positions]
            prof_items.append(f"Pos: {','.join(ordered)}")

        _prof_field_keys = frozenset({
            "age_min", "ca_min", "pa_min", "gap_min", "dev_min", "proj_min",
            "col:best_ip_score:min", "col:best_oop_score:min", "col:caps:min",
            "col:rep_current:min", "col:club_reputation:min", "height_min",
            "val_min", "wage_min", "rc_min",
        })
        for lbl, k_min, k_max in self._field_groups:
            le_lo = self._fields.get(k_min)
            le_hi = self._fields.get(k_max)
            lo_raw = le_lo.text().strip() if (le_lo is not None and le_lo.isEnabled()) else ""
            hi_raw = le_hi.text().strip() if (le_hi is not None and le_hi.isEnabled()) else ""
            lo = lo_raw if (lo_raw and self._is_valid_profile_bound(k_min, lo_raw)) else ""
            hi = hi_raw if (hi_raw and self._is_valid_profile_bound(k_max, hi_raw)) else ""
            if not lo and not hi:
                continue
            entry = f"{lbl}: {lo}–{hi}" if (lo and hi) else (f"{lbl}: ≥{lo}" if lo else f"{lbl}: ≤{hi}")
            if k_min in _prof_field_keys:
                prof_items.append(entry)
            else:
                attr_items.append(entry)

        if self.chk_free.isChecked():
            prof_items.append("Free Transfers Only")
        for cb, label_map in (
            (self.cb_loan, {"exclude": "Exclude Loans", "only": "On Loan Only"}),
            (self.cb_expiry, {
                "exp_6": "Expiring ≤6m", "exp_12": "Expiring ≤12m",
                "free_or_6": "Free / ≤6m", "free_or_12": "Free / ≤12m",
            }),
            (self.cb_foot, {
                "left": "Left Foot (15+)", "right": "Right Foot (15+)", "both": "Both Feet (15+)",
                "left_dom": "Left Dominant", "right_dom": "Right Dominant",
            }),
            (self.cb_hg, {"nation": "HG: Nation", "club": "HG: Club", "domestic": "Domestic"}),
            (self.cb_eu, {"eu": "EU National", "eea": "EEA / CH", "non_eu": "Non-EU"}),
            (self.cb_rc_mode, {"has": "Has Release Clause", "none": "No Release Clause"}),
            (self.cb_gender, {"exclude_women": "Exclude Women", "men": "Men Only", "women": "Women Only"}),
        ):
            if not cb.isEnabled():
                continue
            v = str(cb.currentData() or "")
            if v in label_map:
                prof_items.append(label_map[v])
        if self._selected_skill_ids:
            mode_tag = "ANY" if str(self.cb_skill_mode.currentData() or "all") == "any" else "ALL"
            names = [self._skill_name_by_id.get(sid, str(sid)) for sid in self._selected_skill_ids]
            prof_items.append(
                f"Skills ({mode_tag}): {', '.join(names)}" if len(names) <= 2 else f"Skills ({mode_tag}): {len(names)} selected"
            )

        all_items = raw_items + pct_items + prof_items + attr_items
        return all_items, (len(raw_items), len(pct_items), len(prof_items), len(attr_items))

    def _update_active_summary(self, *_args: Any) -> None:
        if self._suppress_summary or not hasattr(self, "lbl_active_filters"):
            return
        items, (n_raw, n_pct, n_prof, n_attr) = self._collect_active_summary_items()
        base_titles = ("Match Statistics", "Percentile Ranks", "Profile, Club & Contract", "Attributes & Hidden")
        for idx, (bt, cnt) in enumerate(zip(base_titles, (n_raw, n_pct, n_prof, n_attr))):
            self.tabs.setTabText(idx, f"{bt} ({cnt})" if cnt else bt)

        if not items:
            self.lbl_active_filters.setObjectName("MutedLabel")
            self.lbl_active_filters.setText("No filters chosen")
            self.lbl_active_filters.setToolTip("")
            return
        max_inline = 8
        shown = items[:max_inline]
        more = len(items) - len(shown)
        parts = " · ".join(_html.escape(x) for x in shown)
        if more > 0:
            parts += f" (+{more} more)"
        fg_hex = self.palette().text().color().name()
        self.lbl_active_filters.setText(
            f"<span style='color:#60a5fa; font-weight:700;'>Active ({len(items)}):</span> "
            f"<span style='color:{fg_hex};'>{parts}</span>"
        )
        self.lbl_active_filters.setToolTip(
            format_tooltip_html(f"Active Statistics Filters ({len(items)})", "• " + "\n• ".join(items))
        )

    def _collect_current(self, *, for_save: bool = False) -> dict[str, Any]:
        fields = {
            k: le.text().strip()
            for k, le in self._fields.items()
            if le.isEnabled() and le.text().strip() and self._is_valid_profile_bound(k, le.text().strip())
        }
        stat_filters: dict[str, dict[str, str]] = {
            k: dict(v) for k, v in getattr(self, "_archive_preserved_raw", {}).items()
        }
        for skey, (le_lo, le_hi) in self._stat_raw_inputs.items():
            if not le_lo.isEnabled():
                continue
            lo = le_lo.text().strip()
            hi = le_hi.text().strip()
            lo_ok = lo if self._is_valid_stat_bound(lo, skey, is_pct=False) else ""
            hi_ok = hi if self._is_valid_stat_bound(hi, skey, is_pct=False) else ""
            if lo_ok or hi_ok:
                spec: dict[str, str] = {}
                if lo_ok:
                    spec["min"] = lo_ok
                if hi_ok:
                    spec["max"] = hi_ok
                stat_filters[skey] = spec
        stat_pct_filters: dict[str, dict[str, str]] = {
            k: dict(v) for k, v in getattr(self, "_archive_preserved_pct", {}).items()
        }
        for skey, (le_lo, le_hi) in self._stat_pct_inputs.items():
            if not le_lo.isEnabled():
                continue
            lo = le_lo.text().strip()
            hi = le_hi.text().strip()
            lo_ok = lo if self._is_valid_stat_bound(lo, skey, is_pct=True) else ""
            hi_ok = hi if self._is_valid_stat_bound(hi, skey, is_pct=True) else ""
            if lo_ok or hi_ok:
                spec = {}
                if lo_ok:
                    spec["min"] = lo_ok
                if hi_ok:
                    spec["max"] = hi_ok
                stat_pct_filters[skey] = spec

        gmode = str(self.cb_gender.currentData() or "all")
        adv: dict[str, Any] = {}
        if (not for_save) or gmode != "all":
            adv["gender_mode"] = gmode
        if self.chk_free.isChecked():
            adv["free_transfer"] = True
        for key, cb in (
            ("loan_mode", self.cb_loan),
            ("contract_expiry", self.cb_expiry),
            ("foot_mode", self.cb_foot),
            ("hg_mode", self.cb_hg),
            ("eu_mode", self.cb_eu),
            ("release_clause_mode", self.cb_rc_mode),
        ):
            if not cb.isEnabled():
                continue
            v = str(cb.currentData() or "")
            if v:
                adv[key] = v
        if self._selected_skill_ids:
            adv["skill_ids"] = list(self._selected_skill_ids)
            adv["skill_mode"] = str(self.cb_skill_mode.currentData() or "all")

        pos_ordered = ",".join(p for p in _STATS_POS_ORDER if p in self._selected_positions)
        payload: dict[str, Any] = {
            "adv_filters": adv,
            "fields": fields,
            "stat_filters": stat_filters,
            "stat_pct_filters": stat_pct_filters,
            "scope": self._scope,
            "pos": pos_ordered,
            "club_text": self.le_club.text().strip(),
            "nation_codes": list(self._selected_nations),
            "vs_same_pos": self._vs_same_pos,
        }
        if for_save:
            payload["source_tab"] = "stats"
        return payload

    def _refresh_saved_list(self) -> None:
        self.cb_saved.clear()
        items = self.state.list_quick_filters() if self.state is not None else []
        if not items:
            self.cb_saved.addItem("No saved filter presets", "")
            return
        for it in items:
            self.cb_saved.addItem(f"{it['name']} ({it.get('rules', 0)} rules)", it["name"])

    def _load_saved_qf(self) -> None:
        name = str(self.cb_saved.currentData() or "").strip()
        if not name or self.state is None:
            return
        try:
            res = self.state.load_quick_filter(name)
            data = res.get("filter", {})
            sc = data.get("scope")
            self._scope = str(sc) if sc in ("my_club", "all") else "all"
            pos_raw = str(data.get("pos") or "")
            self._selected_positions = _parse_stats_shorthand_positions(pos_raw)
            if data.get("vs_same_pos") is not None:
                self._vs_same_pos = bool(data["vs_same_pos"])
                self.btn_cohort_mode.blockSignals(True)
                self.btn_cohort_mode.setChecked(self._vs_same_pos)
                self.btn_cohort_mode.blockSignals(False)
                self._sync_cohort_btn()
            self._refresh_privacy_field_states()
            self._load_all_values(
                data.get("adv_filters", {}) if isinstance(data.get("adv_filters"), dict) else {},
                data.get("fields", {}) if isinstance(data.get("fields"), dict) else {},
                data.get("stat_filters", {}) if isinstance(data.get("stat_filters"), dict) else {},
                data.get("stat_pct_filters", {}) if isinstance(data.get("stat_pct_filters"), dict) else {},
                str(data.get("club_text") or ""),
                data.get("nation_codes", []) if isinstance(data.get("nation_codes"), list) else [],
            )
            if self._raw_group_filter == "Active Only":
                self._filter_raw_stat_cards()
            if self._pct_group_filter == "Active Only":
                self._filter_pct_stat_cards()
        except Exception as exc:
            QMessageBox.warning(self, "Load Failed", str(exc))

    def _save_qf(self) -> None:
        if self.state is None:
            return
        cur = str(self.cb_saved.currentData() or "")
        name, ok = QInputDialog.getText(self, "Save Filter Preset", "Filter preset name:", text=cur)
        if not ok or not name.strip():
            return
        try:
            res = self.state.save_quick_filter(name.strip(), self._collect_current(for_save=True), overwrite=True)
            saved_name = str((res or {}).get("name") or name.strip())
            self._refresh_saved_list()
            for i in range(self.cb_saved.count()):
                if self.cb_saved.itemData(i) == saved_name:
                    self.cb_saved.setCurrentIndex(i)
                    break
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))

    def _rename_qf(self) -> None:
        if self.state is None:
            return
        old = str(self.cb_saved.currentData() or "").strip()
        if not old:
            return
        new, ok = QInputDialog.getText(self, "Rename Filter Preset", f"New name for '{old}':", text=old)
        if not ok or not new.strip():
            return
        try:
            res = self.state.rename_quick_filter(old, new.strip(), overwrite=False)
            if not res.get("ok"):
                QMessageBox.warning(self, "Rename Failed", str(res.get("error") or "Already exists."))
            renamed_to = str(res.get("name") or new.strip()) if res.get("ok") else old
            self._refresh_saved_list()
            for i in range(self.cb_saved.count()):
                if self.cb_saved.itemData(i) == renamed_to:
                    self.cb_saved.setCurrentIndex(i)
                    break
        except Exception as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))

    def _delete_qf(self) -> None:
        if self.state is None:
            return
        name = str(self.cb_saved.currentData() or "").strip()
        if not name:
            return
        if QMessageBox.question(self, "Delete Filter Preset", f"Delete saved preset '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.state.delete_quick_filter(name)
            self._refresh_saved_list()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))

    def _accept_filters(self) -> None:
        self._result_data = self._collect_current()
        self.accept()

    def result_payload(self) -> dict[str, Any] | None:
        return self._result_data


# ─────────────────────────────────────────────────────────────────────
# 3. Edit Columns Dialog
# ─────────────────────────────────────────────────────────────────────
class ColumnsDialog(QDialog):
    def __init__(
        self,
        all_cols: list[ColDef],
        visible_keys: list[str],
        *,
        privacy: dict[str, Any],
        simplify_roles: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Table Columns")
        self.resize(780, 580)
        self._all_cols = all_cols
        self._by_key = {c.key: c for c in all_cols}
        self._privacy = dict(privacy or {})
        self._hidden_preserved: list[tuple[int, str]] = [
            (idx, k)
            for idx, k in enumerate(visible_keys)
            if k in self._by_key and is_col_hidden_by_privacy(k, self._privacy)
        ]
        self._visible = [k for k in visible_keys if k in self._by_key and not is_col_hidden_by_privacy(k, self._privacy)]
        if not self._visible and "name" in self._by_key:
            self._visible = ["name"]
        self._simplify = bool(simplify_roles)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Presets + Simplify Roles
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Presets:", self))
        for pkey, plbl in (("default", "Default"), ("scouting", "Scouting"), ("wonderkid", "Wonderkid"), ("compact", "Compact")):
            b = QPushButton(plbl, self)
            b.clicked.connect(lambda _c=False, pk=pkey: self._apply_preset(pk))
            prow.addWidget(b)
        prow.addStretch(1)
        self.chk_simp = QCheckBox("Simplify Role Columns (10 positional groups)", self)
        self.chk_simp.setChecked(self._simplify)
        self.chk_simp.toggled.connect(self._on_simp_toggled)
        prow.addWidget(self.chk_simp)
        root.addLayout(prow)

        split = QHBoxLayout()
        split.setSpacing(10)

        # Left: Active columns (with instant hover tooltip cards)
        left = QVBoxLayout()
        left.addWidget(QLabel("Active Columns (drag order with ↑ / ↓ · hover for details):", self))
        self.active_list = InstantTipListWidget(self)
        left.addWidget(self.active_list, 1)
        ab = QHBoxLayout()
        b_up = QPushButton("↑ Up", self)
        b_dn = QPushButton("↓ Down", self)
        b_rm = QPushButton("✕ Remove", self)
        b_rm.setProperty("variant", "danger")
        b_up.clicked.connect(lambda: self._move_active(-1))
        b_dn.clicked.connect(lambda: self._move_active(1))
        b_rm.clicked.connect(self._remove_active)
        ab.addWidget(b_up)
        ab.addWidget(b_dn)
        ab.addWidget(b_rm)
        left.addLayout(ab)
        split.addLayout(left, 1)

        # Right: All columns searchable
        right = QVBoxLayout()
        right.addWidget(QLabel("All Available Columns (click to add/remove · hover for instant details):", self))
        self.le_search = QLineEdit(self)
        self.le_search.setPlaceholderText("Search columns, attributes, or roles…")
        self.le_search.textChanged.connect(self._rebuild_catalog)
        right.addWidget(self.le_search)
        self.cat_list = ClickCheckListWidget(self)
        self.cat_list.itemChanged.connect(self._on_cat_toggled)
        right.addWidget(self.cat_list, 1)
        split.addLayout(right, 1)
        root.addLayout(split, 1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton("Cancel", self)
        b_ok = QPushButton("Apply Columns", self)
        b_ok.setProperty("variant", "primary")
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        root.addLayout(foot)

        self._rebuild_active()
        self._rebuild_catalog()

    def _on_simp_toggled(self) -> None:
        self._rebuild_active()
        self._rebuild_catalog()

    def _apply_preset(self, key: str) -> None:
        preset_keys = [k for k in COL_PRESETS.get(key, COL_PRESETS["default"]) if k in self._by_key]
        self._hidden_preserved = [
            (idx, k) for idx, k in enumerate(preset_keys) if is_col_hidden_by_privacy(k, self._privacy)
        ]
        self._visible = [k for k in preset_keys if not is_col_hidden_by_privacy(k, self._privacy)]
        self._rebuild_active()
        self._rebuild_catalog()

    def _rebuild_active(self) -> None:
        cur_row = self.active_list.currentRow()
        simp = self.chk_simp.isChecked()
        self.active_list.clear()
        for k in self._visible:
            c = self._by_key[k]
            lbl = f"{STRICT_GROUP_BY_MEMBER[c.role_id]['display_id']} · {STRICT_GROUP_BY_MEMBER[c.role_id]['name']}" if (simp and c.role_id and c.role_id in STRICT_GROUP_BY_MEMBER) else c.display_modal_label
            it = QListWidgetItem(f"{lbl}  [{c.cat}]")
            it.setData(Qt.ItemDataRole.UserRole, k)
            it.setToolTip(format_tooltip_html(*col_tooltip_parts(c, simp)))
            self.active_list.addItem(it)
        if 0 <= cur_row < self.active_list.count():
            self.active_list.setCurrentRow(cur_row)

    def _rebuild_catalog(self) -> None:
        q = self.le_search.text().strip().lower()
        simp = self.chk_simp.isChecked()
        strict_ids = {g["id"] for g in STRICT_ROLE_GROUPS}
        vis_set = set(self._visible)
        self.cat_list.blockSignals(True)
        self.cat_list.clear()
        for c in self._all_cols:
            if is_col_hidden_by_privacy(c.key, self._privacy):
                continue
            if simp and c.role_id and c.role_id not in strict_ids:
                continue
            disp = f"{STRICT_GROUP_BY_MEMBER[c.role_id]['display_id']} · {STRICT_GROUP_BY_MEMBER[c.role_id]['name']}" if (simp and c.role_id and c.role_id in STRICT_GROUP_BY_MEMBER) else c.display_modal_label
            lbl = f"{c.cat}: {disp}"
            if q and q not in lbl.lower() and q not in c.key.lower():
                continue
            it = QListWidgetItem(lbl)
            it.setData(Qt.ItemDataRole.UserRole, c.key)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if c.key in vis_set else Qt.CheckState.Unchecked)
            it.setToolTip(format_tooltip_html(*col_tooltip_parts(c, simp)))
            self.cat_list.addItem(it)
        self.cat_list.blockSignals(False)

    def _on_cat_toggled(self, item: QListWidgetItem) -> None:
        k = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if item.checkState() == Qt.CheckState.Checked:
            if k not in self._visible:
                self._visible.append(k)
        else:
            if k in self._visible and len(self._visible) > 1:
                self._visible.remove(k)
            else:
                self.cat_list.blockSignals(True)
                item.setCheckState(Qt.CheckState.Checked)
                self.cat_list._style_item(item)
                self.cat_list.blockSignals(False)
        self._rebuild_active()

    def _move_active(self, delta: int) -> None:
        row = self.active_list.currentRow()
        nxt = row + delta
        if row < 0 or not (0 <= nxt < len(self._visible)):
            return
        self._visible[row], self._visible[nxt] = self._visible[nxt], self._visible[row]
        self._rebuild_active()
        self.active_list.setCurrentRow(nxt)

    def _remove_active(self) -> None:
        row = self.active_list.currentRow()
        if row < 0 or len(self._visible) <= 1:
            return
        self._visible.pop(row)
        self._rebuild_active()
        self._rebuild_catalog()

    def result_columns(self) -> tuple[list[str], bool]:
        merged = list(self._visible)
        for idx, k in self._hidden_preserved:
            if k not in merged:
                merged.insert(min(idx, len(merged)), k)
        return merged, bool(self.chk_simp.isChecked())


class _ScopedColumnsDialog(QDialog):
    """Branded dual-pane column editor with category pills, live search, presets, and Up/Down reordering."""

    def __init__(
        self,
        *,
        title: str,
        subtitle: str,
        badge_icon: QIcon | None,
        catalog: list[tuple[str, str, str, str]],  # (key, label, category, tooltip)
        visible_keys: list[str],
        presets: list[tuple[str, list[str]]],
        pinned_keys: tuple[str, ...] = (),
        min_active: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        if badge_icon is not None and not badge_icon.isNull():
            self.setWindowIcon(badge_icon)
        screen = parent.screen() if parent is not None else QApplication.primaryScreen()
        if screen is not None:
            av = screen.availableGeometry()
            self.resize(min(880, max(620, av.width() - 48)), min(640, max(440, av.height() - 64)))
        else:
            self.resize(860, 620)
        # Deduplicate catalog preserving first occurrence
        dedup_cat: list[tuple[str, str, str, str]] = []
        seen_ck: set[str] = set()
        for k, lbl, cat, tip in catalog:
            if k not in seen_ck:
                seen_ck.add(k)
                dedup_cat.append((k, lbl, cat, tip))
        self._catalog = dedup_cat
        self._by_key = {k: (k, lbl, cat, tip) for k, lbl, cat, tip in self._catalog}
        self._presets = [(plbl, list(pcols)) for plbl, pcols in presets if pcols]
        self._pinned = tuple(k for k in dict.fromkeys(pinned_keys) if k in self._by_key)
        self._min_active = max(1, min(int(min_active), max(1, len(self._catalog))))
        self._active_cat_filter = "All"
        self._visible: list[str] = self._normalize_visible(visible_keys)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Branded header strip with distinctive icon
        hdr_card = QFrame(self)
        hdr_card.setObjectName("Card")
        hl = QHBoxLayout(hdr_card)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(10)
        if badge_icon is not None and not badge_icon.isNull():
            ic_lbl = QLabel(hdr_card)
            ic_lbl.setPixmap(badge_icon.pixmap(26, 26))
            hl.addWidget(ic_lbl)
        txt_box = QVBoxLayout()
        txt_box.setContentsMargins(0, 0, 0, 0)
        txt_box.setSpacing(1)
        t_lbl = QLabel(title, hdr_card)
        t_lbl.setObjectName("CardTitle")
        s_lbl = QLabel(subtitle, hdr_card)
        s_lbl.setObjectName("MutedLabel")
        s_lbl.setWordWrap(True)
        txt_box.addWidget(t_lbl)
        txt_box.addWidget(s_lbl)
        hl.addLayout(txt_box, 1)
        self.lbl_count = QLabel(hdr_card)
        self.lbl_count.setObjectName("Pill")
        hl.addWidget(self.lbl_count)
        root.addWidget(hdr_card)

        # Presets row (wrapped grid when >5 buttons so narrow screens never overflow horizontally)
        has_all_preset = any(len(set(pcols) & set(self._by_key)) == len(self._catalog) for _, pcols in self._presets)
        preset_entries: list[tuple[str, Any]] = [
            (plbl, (lambda _c=False, pc=list(pcols): self._apply_preset(pc)))
            for plbl, pcols in self._presets
        ]
        if not has_all_preset:
            preset_entries.append(("Select All", self._select_all))
        if preset_entries:
            pgrid = QGridLayout()
            pgrid.setContentsMargins(0, 0, 0, 0)
            pgrid.setHorizontalSpacing(5)
            pgrid.setVerticalSpacing(4)
            pl = QLabel("Presets:", self)
            pl.setObjectName("MutedLabel")
            pgrid.addWidget(pl, 0, 0, Qt.AlignmentFlag.AlignVCenter)
            per_row = 4
            for idx_p, (plbl, cb_fn) in enumerate(preset_entries):
                b = QPushButton(plbl.replace("&", "&&"), self)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(cb_fn)
                pgrid.addWidget(b, idx_p // per_row, 1 + (idx_p % per_row))
            pgrid.setColumnStretch(1 + min(per_row, len(preset_entries)), 1)
            root.addLayout(pgrid)

        # Category filter pills (escape '&' -> '&&' so Qt never eats ampersands as mnemonics)
        cats = list(dict.fromkeys(cat for _, _, cat, _ in self._catalog))
        if len(cats) > 1:
            cgrid = QGridLayout()
            cgrid.setContentsMargins(0, 0, 0, 0)
            cgrid.setHorizontalSpacing(4)
            cgrid.setVerticalSpacing(4)
            self._cat_btns: dict[str, QPushButton] = {}
            all_cat_pills = ("All", *cats, "Selected Only")
            c_per_row = 4
            for idx_c, cname in enumerate(all_cat_pills):
                cb = QPushButton(cname.replace("&", "&&"), self)
                cb.setCheckable(True)
                cb.setChecked(cname == "All")
                cb.setProperty("variant", "active" if cname == "All" else "")
                cb.setCursor(Qt.CursorShape.PointingHandCursor)
                cb.clicked.connect(lambda _c=False, c=cname: self._set_cat_filter(c))
                cgrid.addWidget(cb, idx_c // c_per_row, idx_c % c_per_row)
                self._cat_btns[cname] = cb
            cgrid.setColumnStretch(min(c_per_row, len(all_cat_pills)), 1)
            root.addLayout(cgrid)
        else:
            self._cat_btns = {}

        # Dual pane: Left = Searchable Catalog (click-anywhere toggle + instant tooltips), Right = Active Order
        body = QHBoxLayout()
        body.setSpacing(10)

        left_box = QVBoxLayout()
        left_box.setSpacing(6)
        self.le_search = QLineEdit(self)
        self.le_search.setPlaceholderText("Search columns…")
        self.le_search.textChanged.connect(self._rebuild_catalog)
        self.cat_list = ClickCheckListWidget(self)
        self.cat_list.itemChanged.connect(self._on_cat_toggled)
        self.cat_list.batchToggleFinished.connect(self._on_batch_toggle_finished)
        left_box.addWidget(self.le_search)
        left_box.addWidget(self.cat_list, 1)

        right_box = QVBoxLayout()
        right_box.setSpacing(6)
        r_hdr = QLabel("Visible Columns (Left → Right Order)", self)
        r_hdr.setObjectName("CardTitle")
        self.active_list = InstantTipListWidget(self)
        r_btns = QHBoxLayout()
        r_btns.setSpacing(6)
        b_up = QPushButton("▲ Move Up", self)
        b_dn = QPushButton("▼ Move Down", self)
        b_rm = QPushButton("Remove", self)
        b_rm.setProperty("variant", "danger")
        b_up.clicked.connect(lambda: self._move_active(-1))
        b_dn.clicked.connect(lambda: self._move_active(1))
        b_rm.clicked.connect(self._remove_active)
        r_btns.addWidget(b_up)
        r_btns.addWidget(b_dn)
        r_btns.addStretch(1)
        r_btns.addWidget(b_rm)
        right_box.addWidget(r_hdr)
        right_box.addWidget(self.active_list, 1)
        right_box.addLayout(r_btns)

        body.addLayout(left_box, 3)
        body.addLayout(right_box, 2)
        root.addLayout(body, 1)

        # Footer
        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton("Cancel", self)
        b_apply = QPushButton("Apply Columns", self)
        b_apply.setProperty("variant", "primary")
        b_cancel.clicked.connect(self.reject)
        b_apply.clicked.connect(self.accept)
        foot.addWidget(b_cancel)
        foot.addWidget(b_apply)
        root.addLayout(foot)

        self._rebuild_catalog()
        self._rebuild_active()

    def _normalize_visible(self, keys: list[str]) -> list[str]:
        clean = list(dict.fromkeys(k for k in keys if k in self._by_key))
        # Always pin pinned keys to the front in declared order so non-pinned keys can never get trapped above them
        for pk in reversed(self._pinned):
            if pk in clean:
                clean.remove(pk)
            clean.insert(0, pk)
        if len(clean) < self._min_active:
            for k, _, _, _ in self._catalog:
                if k not in clean:
                    clean.append(k)
                    if len(clean) >= self._min_active:
                        break
        return clean

    def _set_cat_filter(self, cname: str) -> None:
        self._active_cat_filter = cname
        for nm, btn in self._cat_btns.items():
            chk = nm == cname
            btn.setChecked(chk)
            btn.setProperty("variant", "active" if chk else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._rebuild_catalog()

    def _apply_preset(self, cols: list[str]) -> None:
        self._visible = self._normalize_visible(cols)
        self._rebuild_catalog()
        self._rebuild_active()

    def _select_all(self) -> None:
        self._visible = self._normalize_visible([k for k, _, _, _ in self._catalog])
        self._rebuild_catalog()
        self._rebuild_active()

    def _rebuild_active(self) -> None:
        cur_row = self.active_list.currentRow()
        self.active_list.clear()
        for k in self._visible:
            _k, lbl, cat, tip = self._by_key[k]
            pin = " (Pinned)" if k in self._pinned else ""
            it = QListWidgetItem(f"{lbl}  [{cat}]{pin}")
            it.setData(Qt.ItemDataRole.UserRole, k)
            if tip:
                it.setToolTip(tip)
            self.active_list.addItem(it)
        cnt = self.active_list.count()
        if cnt > 0 and cur_row >= 0:
            self.active_list.setCurrentRow(min(cur_row, cnt - 1))
        self.lbl_count.setText(f"{len(self._visible)} / {len(self._catalog)} active")

    def _rebuild_catalog(self) -> None:
        q = self.le_search.text().strip().lower()
        vis_set = set(self._visible)
        cf = self._active_cat_filter
        self.cat_list.blockSignals(True)
        self.cat_list.clear()
        for k, lbl, cat, tip in self._catalog:
            if cf == "Selected Only" and k not in vis_set:
                continue
            if cf not in ("All", "Selected Only") and cat != cf:
                continue
            disp = f"{cat}: {lbl}"
            if q and q not in disp.lower() and q not in k.lower() and q not in tip.lower():
                continue
            it = QListWidgetItem(disp)
            it.setData(Qt.ItemDataRole.UserRole, k)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if k in vis_set else Qt.CheckState.Unchecked)
            if tip:
                it.setToolTip(tip)
            self.cat_list.addItem(it)
        self.cat_list.blockSignals(False)

    def _on_cat_toggled(self, item: QListWidgetItem) -> None:
        k = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if item.checkState() == Qt.CheckState.Checked:
            if k not in self._visible:
                self._visible.append(k)
        else:
            if k in self._pinned or len(self._visible) <= self._min_active:
                self.cat_list.blockSignals(True)
                item.setCheckState(Qt.CheckState.Checked)
                self.cat_list._style_item(item)
                self.cat_list.blockSignals(False)
                return
            if k in self._visible:
                self._visible.remove(k)
        self._rebuild_active()
        if self._active_cat_filter == "Selected Only" and not getattr(self.cat_list, "_batch_toggling", False):
            self._rebuild_catalog()

    def _on_batch_toggle_finished(self) -> None:
        if self._active_cat_filter == "Selected Only":
            self._rebuild_catalog()

    def _move_active(self, delta: int) -> None:
        row = self.active_list.currentRow()
        nxt = row + delta
        if row < 0 or not (0 <= nxt < len(self._visible)):
            return
        if self._visible[row] in self._pinned or self._visible[nxt] in self._pinned:
            return
        self._visible[row], self._visible[nxt] = self._visible[nxt], self._visible[row]
        self._rebuild_active()
        self.active_list.setCurrentRow(nxt)

    def _remove_active(self) -> None:
        row = self.active_list.currentRow()
        if row < 0 or len(self._visible) <= self._min_active:
            return
        if self._visible[row] in self._pinned:
            return
        self._visible.pop(row)
        self._rebuild_active()
        self._rebuild_catalog()

    def result_columns(self) -> list[str]:
        return list(self._visible)


class EditClubColumnsDialog(_ScopedColumnsDialog):
    """Dedicated Club Columns editor branded with the Club Shield emblem."""

    def __init__(
        self,
        *,
        catalog: list[tuple[str, str, str, str]],
        visible_keys: list[str],
        presets: list[tuple[str, list[str]]],
        palette: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            title="Edit Club Columns",
            subtitle="Choose & reorder Club table columns — stadium, facilities, finances, average PA, squad depth & manager stats.",
            badge_icon=club_columns_icon(palette, 26),
            catalog=catalog,
            visible_keys=visible_keys,
            presets=presets,
            pinned_keys=("club",),
            min_active=2,
            parent=parent,
        )


class EditStatsColumnsDialog(_ScopedColumnsDialog):
    """Dedicated Statistics Table Columns editor branded with the Statistics Bar-Chart emblem."""

    def __init__(
        self,
        *,
        catalog: list[tuple[str, str, str, str]],
        visible_keys: list[str],
        presets: list[tuple[str, list[str]]],
        category_label: str = "",
        palette: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        sub = (
            f"Choose & reorder any of the {len(catalog)} available statistics for the '{category_label}' view (Player, Club, Age & Pos remain fixed on the left)."
            if category_label
            else f"Choose & reorder any of the {len(catalog)} available statistics shown in the Statistics table."
        )
        super().__init__(
            title="Edit Statistics Columns",
            subtitle=sub,
            badge_icon=stats_columns_icon(palette, 26),
            catalog=catalog,
            visible_keys=visible_keys,
            presets=presets,
            pinned_keys=(),
            min_active=1,
            parent=parent,
        )


# ─────────────────────────────────────────────────────────────────────
# 4. Saved Configs & Layouts Manager (logic/profiles/)
# ─────────────────────────────────────────────────────────────────────
class ConfigsDialog(QDialog):
    profileLoaded = Signal(dict)
    profilesChanged = Signal()

    def __init__(self, state: Any, current_view_fn: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Saved Configs & Layouts")
        self.resize(620, 440)
        self.state = state
        self._current_view_fn = current_view_fn

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self.le_new = QLineEdit(self)
        self.le_new.setPlaceholderText("New config name (saves columns, widths, currency, formulas & privacy)…")
        b_save = QPushButton("Save New Config", self)
        b_save.setProperty("variant", "primary")
        b_save.clicked.connect(self._save_new)
        top.addWidget(self.le_new, 1)
        top.addWidget(b_save)
        lay.addLayout(top)

        self.list_w = QListWidget(self)
        self.list_w.setMouseTracking(True)
        self.list_w.viewport().setMouseTracking(True)
        self.list_w.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        lay.addWidget(self.list_w, 1)

        row = QHBoxLayout()
        b_load = QPushButton("Load Selected", self)
        b_load.setProperty("variant", "primary")
        b_ov = QPushButton("Overwrite with Current", self)
        b_ren = QPushButton("Rename…", self)
        b_auto = QPushButton("Toggle Auto-Load ★", self)
        b_del = QPushButton("Delete", self)
        b_del.setProperty("variant", "danger")
        b_close = QPushButton("Close", self)
        b_load.clicked.connect(self._load_sel)
        b_ov.clicked.connect(self._overwrite_sel)
        b_ren.clicked.connect(self._rename_sel)
        b_auto.clicked.connect(self._toggle_auto)
        b_del.clicked.connect(self._delete_sel)
        b_close.clicked.connect(self.accept)
        for b in (b_load, b_ov, b_ren, b_auto, b_del):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(b_close)
        lay.addLayout(row)

        self._refresh()

    def _selected_name(self) -> str:
        it = self.list_w.currentItem()
        return str(it.data(Qt.ItemDataRole.UserRole) or "") if it else ""

    def _refresh(self) -> None:
        self.list_w.clear()
        for p in self.state.list_profiles():
            star = " ★ Auto-Load" if p.get("auto_load") else ""
            active = " [Active]" if p["name"] == self.state.active_profile else ""
            txt = f"{p['name']}{active}{star}  —  {p.get('cols', 0)} cols · {p.get('currency', 'EUR')}"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, p["name"])
            self.list_w.addItem(it)

    def _save_new(self) -> None:
        name = self.le_new.text().strip()
        if not name:
            return
        try:
            res = self.state.save_profile(name, self._current_view_fn(), overwrite=False)
            if not res.get("ok") and res.get("exists"):
                if QMessageBox.question(self, "Overwrite?", f"Config '{name}' already exists. Overwrite it?") == QMessageBox.StandardButton.Yes:
                    res = self.state.save_profile(name, self._current_view_fn(), overwrite=True)
            if res.get("ok"):
                self.le_new.clear()
                self._refresh()
                self.profilesChanged.emit()
            elif res.get("error"):
                QMessageBox.warning(self, "Save Failed", str(res["error"]))
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))

    def _load_sel(self) -> None:
        name = self._selected_name()
        if not name:
            return
        try:
            res = self.state.load_profile(name)
            self._refresh()
            self.profileLoaded.emit(res)
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, "Load Failed", str(exc))

    def _overwrite_sel(self) -> None:
        name = self._selected_name()
        if not name:
            return
        try:
            self.state.save_profile(name, self._current_view_fn(), overwrite=True)
            self._refresh()
            self.profilesChanged.emit()
            QMessageBox.information(self, "Updated", f"Config '{name}' updated with current layout & settings.")
        except Exception as exc:
            QMessageBox.warning(self, "Update Failed", str(exc))

    def _rename_sel(self) -> None:
        old = self._selected_name()
        if not old:
            return
        new, ok = QInputDialog.getText(self, "Rename Config", f"New name for '{old}':", text=old)
        if not ok or not new.strip():
            return
        try:
            res = self.state.rename_profile(old, new.strip(), overwrite=False)
            if not res.get("ok"):
                QMessageBox.warning(self, "Rename Failed", str(res.get("error") or "Error"))
            self._refresh()
            self.profilesChanged.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))

    def _toggle_auto(self) -> None:
        name = self._selected_name()
        if not name:
            return
        try:
            cur_def = str(self.state.config.get("default_profile", "")).strip()
            self.state.set_default_profile("" if cur_def == name else name)
            self._refresh()
            self.profilesChanged.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Auto-Load Failed", str(exc))

    def _delete_sel(self) -> None:
        name = self._selected_name()
        if not name:
            return
        if QMessageBox.question(self, "Delete Config", f"Delete saved config '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.state.delete_profile(name)
            self._refresh()
            self.profilesChanged.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))


# ─────────────────────────────────────────────────────────────────────
# 5. 3-Step Setup Wizard (with Step 2 auto-install UID view + logic/views)
# ─────────────────────────────────────────────────────────────────────
class _AnnotatedSlideCanvas(QWidget):
    """High-DPI native QPainter canvas rendering 1920x1080 FM27 screenshots with vector boxes, arrows, and callout cards."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None, *, clickable: bool = True) -> None:
        super().__init__(parent)
        self._slide: dict[str, Any] = GUIDE_SLIDES[0]
        self._pixmap: QPixmap | None = None
        self._clickable = clickable
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("Click to open fullscreen zoom")
        self.setMinimumSize(640, 360)

    def set_slide(self, slide: dict[str, Any]) -> None:
        self._slide = slide
        p = SLIDES_DIR / f"{slide['index']}.png"
        if p.is_file():
            pm = QPixmap(str(p))
            self._pixmap = pm if not pm.isNull() else None
        else:
            self._pixmap = None
        self.update()

    def clear_pixmap(self) -> None:
        self._pixmap = None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = self.rect()
        painter.fillRect(rect, QColor("#05080f"))

        if self._pixmap is None or self._pixmap.isNull():
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Slide {self._slide.get('index', '')} image not found.")
            return

        # Fit 16:9 (1920x1080) snugly inside available canvas area
        avail_w = max(1, rect.width() - 4)
        avail_h = max(1, rect.height() - 4)
        scale = min(avail_w / 1920.0, avail_h / 1080.0)
        dw = 1920.0 * scale
        dh = 1080.0 * scale
        dx = rect.x() + (rect.width() - dw) * 0.5
        dy = rect.y() + (rect.height() - dh) * 0.5

        target = QRectF(dx, dy, dw, dh)
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))

        # Draw crisp border around screenshot
        painter.setPen(QPen(QColor("#27313f"), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(target)

        # Render all 1920x1080 vector annotations in native coordinate space (razor-sharp at any scale!)
        painter.save()
        painter.translate(dx, dy)
        painter.scale(scale, scale)

        halo_col = QColor("#05080f")

        # 1. Highlight bounding boxes
        for b in self._slide.get("boxes") or ():
            pal = _SLIDE_PALETTE.get(b.get("color", "green"), _SLIDE_PALETTE["green"])
            bx, by, bw, bh = float(b["x"]), float(b["y"]), float(b["w"]), float(b["h"])
            r_box = QRectF(bx, by, bw, bh)
            pen_halo = QPen(halo_col, 9.0)
            pen_fg = QPen(pal["stroke"], 4.5)
            if b.get("dashed"):
                pen_halo.setDashPattern([12.0, 8.0])
                pen_fg.setDashPattern([12.0, 8.0])
            painter.setBrush(QBrush(pal["fill"]))
            painter.setPen(pen_halo)
            painter.drawRoundedRect(r_box, 9.0, 9.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(pen_fg)
            painter.drawRoundedRect(r_box, 9.0, 9.0)

        # 2. Vector arrows + crisp arrowheads
        for a in self._slide.get("arrows") or ():
            pal = _SLIDE_PALETTE.get(a.get("color", "green"), _SLIDE_PALETTE["green"])
            x1, y1, x2, y2 = float(a["x1"]), float(a["y1"]), float(a["x2"]), float(a["y2"])
            ang = math.atan2(y2 - y1, x2 - x1)
            head_len = 24.0
            head_w = 13.0
            # Pull shaft slightly back from tip so round cap doesn't poke past arrowhead
            sx2 = x2 - math.cos(ang) * (head_len * 0.65)
            sy2 = y2 - math.sin(ang) * (head_len * 0.65)

            p_halo = QPen(halo_col, 11.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p_shaft = QPen(pal["stroke"], 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(p_halo)
            painter.drawLine(QPointF(x1, y1), QPointF(sx2, sy2))
            painter.setPen(p_shaft)
            painter.drawLine(QPointF(x1, y1), QPointF(sx2, sy2))

            tip = QPointF(x2, y2)
            base_x = x2 - math.cos(ang) * head_len
            base_y = y2 - math.sin(ang) * head_len
            perp_x = -math.sin(ang) * head_w
            perp_y = math.cos(ang) * head_w
            poly = QPolygonF([
                tip,
                QPointF(base_x + perp_x, base_y + perp_y),
                QPointF(base_x - perp_x, base_y - perp_y),
            ])
            painter.setBrush(QBrush(pal["stroke"]))
            painter.setPen(QPen(halo_col, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolygon(poly)

        # 3. Numbered callout cards
        f_num = QFont("Segoe UI")
        f_num.setPixelSize(22)
        f_num.setBold(True)
        f_title = QFont("Segoe UI")
        f_title.setPixelSize(25)
        f_title.setBold(True)
        f_body = QFont("Segoe UI")
        f_body.setPixelSize(22)

        for c in self._slide.get("cards") or ():
            pal = _SLIDE_PALETTE.get(c.get("color", "green"), _SLIDE_PALETTE["green"])
            cx, cy, cw, ch = float(c["x"]), float(c["y"]), float(c["w"]), float(c["h"])
            # Drop shadow
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 175))
            painter.drawRoundedRect(QRectF(cx + 5, cy + 7, cw, ch), 14.0, 14.0)
            # Card surface & border
            painter.setBrush(QColor(10, 15, 24, 242))
            painter.setPen(QPen(pal["stroke"], 3.5))
            painter.drawRoundedRect(QRectF(cx, cy, cw, ch), 14.0, 14.0)
            # Circular number badge
            bx, by, br = cx + 30.0, cy + 34.0, 18.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pal["badge"])
            painter.drawEllipse(QPointF(bx, by), br, br)
            painter.setFont(f_num)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(bx - br, by - br, br * 2, br * 2), Qt.AlignmentFlag.AlignCenter, str(c.get("num", "")))
            # Card title
            painter.setFont(f_title)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                QRectF(cx + 58.0, cy + 12.0, cw - 72.0, 44.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                str(c.get("title", "")),
            )
            # Body lines
            painter.setFont(f_body)
            painter.setPen(QColor("#dce6f4"))
            for li, ln in enumerate(c.get("lines") or ()):
                painter.drawText(
                    QRectF(cx + 22.0, cy + 62.0 + li * 31.0, cw - 40.0, 32.0),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    str(ln),
                )

        painter.restore()


class _SlideLightboxDialog(QDialog):
    """Near-fullscreen zoom inspector for the 6 annotated FM27 BepInEx export slides (← / → / Esc)."""

    def __init__(self, start_idx: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("FM27 BepInEx Export Guide — Fullscreen Zoom")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            ag = screen.availableGeometry()
            self.resize(int(ag.width() * 0.92), int(ag.height() * 0.90))
        else:
            self.resize(1360, 840)

        self._idx = max(1, min(len(GUIDE_SLIDES), int(start_idx)))
        self._seen_slides: set[int] = {self._idx}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.lbl_title = QLabel("", self)
        self.lbl_title.setObjectName("CardTitle")
        self.lbl_title.setWordWrap(True)
        b_prev = QPushButton("← Prev", self)
        b_next = QPushButton("Next →", self)
        b_close = QPushButton("Close (Esc)", self)
        b_prev.clicked.connect(lambda: self.show_slide(self._idx - 1))
        b_next.clicked.connect(lambda: self.show_slide(self._idx + 1))
        b_close.clicked.connect(self.accept)
        top.addWidget(self.lbl_title, 1)
        top.addWidget(b_prev)
        top.addWidget(b_next)
        top.addWidget(b_close)
        lay.addLayout(top)

        self.canvas = _AnnotatedSlideCanvas(self, clickable=False)
        lay.addWidget(self.canvas, 1)

        self.lbl_cap = QLabel("", self)
        self.lbl_cap.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_cap.setWordWrap(True)
        self.lbl_cap.setStyleSheet(
            "background-color: #0b111c; border: 1px solid #27313f; border-radius: 6px; "
            "padding: 9px 12px; color: #e2e8f0; font-size: 13px;"
        )
        lay.addWidget(self.lbl_cap)

        pills = QHBoxLayout()
        self._pill_btns: list[QPushButton] = []
        for s in GUIDE_SLIDES:
            b = QPushButton(s["pill"], self)
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, i=s["index"]: self.show_slide(i))
            self._pill_btns.append(b)
            pills.addWidget(b)
        pills.addStretch(1)
        lay.addLayout(pills)

        self.show_slide(self._idx)

    @property
    def current_slide_idx(self) -> int:
        return self._idx

    @property
    def seen_slides(self) -> set[int]:
        return set(self._seen_slides)

    def show_slide(self, idx: int) -> None:
        n = len(GUIDE_SLIDES)
        self._idx = ((idx - 1) % n) + 1
        self._seen_slides.add(self._idx)
        slide = GUIDE_SLIDES[self._idx - 1]
        self.lbl_title.setText(slide["title"])
        self.lbl_cap.setText(slide["caption"])
        self.canvas.set_slide(slide)
        for i, b in enumerate(self._pill_btns, 1):
            b.setChecked(i == self._idx)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Left:
            self.show_slide(self._idx - 1)
            return
        if event.key() == Qt.Key.Key_Right:
            self.show_slide(self._idx + 1)
            return
        super().keyPressEvent(event)

    def done(self, r: int) -> None:
        self.canvas.clear_pixmap()
        super().done(r)

    def closeEvent(self, event: Any) -> None:
        self.canvas.clear_pixmap()
        super().closeEvent(event)


_ACTIVE_SETUP_WORKERS: set[QThread] = set()


class _BepInExInstallWorker(QThread):
    progressChanged = Signal(str, int)
    finishedOk = Signal(object)
    failed = Signal(str)

    def __init__(self, state: Any, payload: dict[str, Any]) -> None:
        super().__init__(None)
        self._state = state
        self._payload = dict(payload)
        self.finished.connect(self._on_thread_finished)

    def run(self) -> None:
        st = self._state
        payload = self._payload
        self._state = None
        try:
            res = st.auto_install_bepinex(
                payload,
                on_progress=lambda msg, pct: self.progressChanged.emit(str(msg), int(pct)),
            )
            self.finishedOk.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))

    def _on_thread_finished(self) -> None:
        _ACTIVE_SETUP_WORKERS.discard(self)
        self.deleteLater()


class _BepInExSkipWarnDialog(QDialog):
    """Mandatory 5-second warning shown on first run if the user tries to finish/skip without BepInEx / fast config ready."""

    COUNTDOWN_SECONDS: int = 5

    def __init__(self, parent: QWidget | None = None, *, bep_status: dict[str, Any] | None = None) -> None:
        super().__init__(parent)
        bep = dict(bep_status or {})
        has_core = bool(bep.get("has_bepinex_core"))
        has_plugin = bool(bep.get("has_plugin"))
        cfg_matches = bool(bep.get("cfg_matches_exports"))
        cfg_fast = bool(bep.get("cfg_fast_tweaks"))

        self._config_only_fix: bool = bool(has_core and has_plugin)
        self.choice: str = "setup_now"
        self._secs_left: int = self.COUNTDOWN_SECONDS
        self._unlocked: bool = False
        self.setModal(True)
        self.setMinimumWidth(600)

        if self._config_only_fix:
            self.setWindowTitle("BepInEx Config Needs Updating — Please Read")
            if (not cfg_matches) and (not cfg_fast):
                headline = "⚠️ BepInEx Is Installed, But Config Needs Updating (Exports Path & Speed Tweaks)!"
            elif not cfg_matches:
                headline = "⚠️ BepInEx Config Points to an Old / Different Folder!"
            else:
                headline = "⚠️ BepInEx Export Speed Tweaks Are Not Applied Yet!"

            reasons: list[str] = []
            if not cfg_matches:
                reasons.append(
                    "• <b>Exports Folder Mismatch:</b> Your BepInEx config points <code>OutputFolder</code> to a different/old folder "
                    "instead of this FMPY27 folder's <code>logic/exports</code>, so pressing <b>F8</b> in FM27 will <b>not</b> appear in FMPY27 automatically."
                )
            if not cfg_fast:
                reasons.append(
                    "• <b>Missing Fast-Scan Speed Tweaks:</b> Your config does not have FMPY27's speed tweaks yet "
                    "(<code>RowsPerStep = 400</code> for 2× faster scanning, <code>Formats = CsvOnly</code> to skip slow HTML files, "
                    "<code>ScanColumns = false</code>, <code>FramesPerStep = 1</code>)."
                )
            body_html = (
                "BepInEx and FM View Exporter are already installed in FM27, but your exporter config needs a 1-click update:<br><br>"
                + "<br><br>".join(reasons)
                + "<br><br>• Click <b>⚡ Write Fast-Scan Config Now</b> in <b>Setup → Tab 2</b> — either <b>right now</b> or <b>later</b> "
                "via the top <b>Setup</b> button — to fix your config immediately without reinstalling BepInEx."
            )
            self._primary_ready_txt = "⚡ Go Back && Write Config"
            self._primary_cd_prefix = "⚡ Go Back && Write Config"
            self._skip_ready_txt = "Continue As-Is"
            self._skip_cd_prefix = "Continue As-Is"
            self._unlock_status_txt = "✓ Choose an option below."
        elif has_core and not has_plugin:
            self.setWindowTitle("FM View Exporter Plugin Missing — Please Read")
            headline = "⚠️ FM View Exporter Plugin Is Not Installed Yet!"
            body_html = (
                "BepInEx is detected in your FM27 folder, but <b>FMViewExporter.dll</b> is not installed yet.<br><br>"
                "• Without the plugin, you <b>CANNOT export your transferable / interested / in-game filtered player lists</b> "
                "from FM27's in-game database filters into FMPY27 (<b>In-Game View</b>).<br><br>"
                "• Click <b>⚡ Install FMViewExporter Plugin &amp; Fast Config</b> in <b>Setup → Tab 2</b> — either <b>right now</b> or <b>later</b> "
                "via the top <b>Setup</b> button (placed cleanly into your existing <code>BepInEx/plugins/</code> without touching your BepInEx core or other mods)."
            )
            self._primary_ready_txt = "⚡ Go Back && Install Plugin"
            self._primary_cd_prefix = "⚡ Go Back && Install Plugin"
            self._skip_ready_txt = "Continue Without Plugin"
            self._skip_cd_prefix = "Continue Without Plugin"
            self._unlock_status_txt = "✓ Choose an option below."
        else:
            self.setWindowTitle("BepInEx Not Set Up — Please Read")
            headline = "⚠️ BepInEx Is Not Installed Yet!"
            body_html = (
                "You haven't clicked <b>⚡ Auto-Setup &amp; Install BepInEx For Me</b> yet, and BepInEx is not set up in your FM27 folder.<br><br>"
                "• Without clicking that button to install BepInEx, you <b>CANNOT export your transferable / interested / in-game filtered player lists</b> "
                "from FM27's in-game database filters into FMPY27 (<b>In-Game View</b>).<br><br>"
                "• You must click <b>⚡ Auto-Setup &amp; Install BepInEx For Me</b> in <b>Setup → Tab 2</b> — either <b>right now</b> or <b>later</b> "
                "via the top <b>Setup</b> button — if you want to use in-game view exports."
            )
            self._primary_ready_txt = "⚡ Go Back && Auto-Setup"
            self._primary_cd_prefix = "⚡ Go Back && Auto-Setup"
            self._skip_ready_txt = "Continue Without BepInEx"
            self._skip_cd_prefix = "Continue Without BepInEx"
            self._unlock_status_txt = "✓ Choose an option below."

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        is_light = self.palette().window().color().lightness() > 140
        warn_bg = "rgba(217, 119, 6, 0.11)" if is_light else "rgba(245, 158, 11, 0.14)"
        warn_bd = "rgba(217, 119, 6, 0.55)" if is_light else "rgba(245, 158, 11, 0.60)"
        title_col = "#92400e" if is_light else "#fcd34d"
        body_col = "#1e293b" if is_light else "#f1f5f9"

        box = QFrame(self)
        box.setObjectName("BepSkipWarnBox")
        box.setStyleSheet(
            f"QFrame#BepSkipWarnBox {{ background-color: {warn_bg}; border: 1px solid {warn_bd}; border-radius: 8px; }}"
        )
        bl = QVBoxLayout(box)
        bl.setContentsMargins(14, 12, 14, 12)
        bl.setSpacing(8)

        lbl_t = QLabel(headline, box)
        lbl_t.setWordWrap(True)
        lbl_t.setStyleSheet(f"color: {title_col}; font-size: 14.5px; font-weight: 800; background: transparent;")
        bl.addWidget(lbl_t)

        lbl_b = QLabel(body_html, box)
        lbl_b.setTextFormat(Qt.TextFormat.RichText)
        lbl_b.setWordWrap(True)
        lbl_b.setStyleSheet(f"color: {body_col}; line-height: 1.45; background: transparent;")
        bl.addWidget(lbl_b)
        lay.addWidget(box)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.lbl_cd = QLabel(f"⏳ Please read carefully ({self._secs_left}s)…", self)
        self.lbl_cd.setObjectName("PillWarn")
        self.pb_cd = QProgressBar(self)
        self.pb_cd.setRange(0, self.COUNTDOWN_SECONDS)
        self.pb_cd.setValue(0)
        self.pb_cd.setTextVisible(False)
        self.pb_cd.setFixedSize(120, 10)
        prog_row.addWidget(self.lbl_cd)
        prog_row.addWidget(self.pb_cd)
        prog_row.addStretch(1)
        lay.addLayout(prog_row)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.btn_continue = QPushButton(f"{self._skip_cd_prefix} ({self._secs_left}s)", self)
        self.btn_setup_now = QPushButton(f"{self._primary_cd_prefix} ({self._secs_left}s)", self)
        self.btn_setup_now.setProperty("variant", "primary")
        self.btn_continue.setEnabled(False)
        self.btn_setup_now.setEnabled(False)
        for b in (self.btn_continue, self.btn_setup_now):
            b.setAutoDefault(False)
            b.setDefault(False)
            b.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            b.setMinimumHeight(34)
        self.btn_continue.clicked.connect(self._choose_continue)
        self.btn_setup_now.clicked.connect(self._choose_setup_now)
        btns.addStretch(1)
        btns.addWidget(self.btn_continue)
        btns.addWidget(self.btn_setup_now)
        lay.addLayout(btns)
        self._fit_button_widths()

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _fit_button_widths(self) -> None:
        """Reserve generous width for both countdown and unlocked labels so button text never clips at any zoom."""
        for btn, candidates in (
            (self.btn_continue, (f"{self._skip_cd_prefix} (5s)", self._skip_ready_txt)),
            (self.btn_setup_now, (f"{self._primary_cd_prefix} (5s)", self._primary_ready_txt)),
        ):
            f_meas = QFont(btn.font())
            f_meas.setBold(True)
            fm = QFontMetrics(f_meas)
            max_w = max(fm.horizontalAdvance(t.replace("&&", "&")) for t in candidates) + 48
            btn.setMinimumWidth(max_w)
            btn.updateGeometry()
        if self.layout() is not None:
            self.layout().activate()
        hint = self.sizeHint()
        if hint.width() > self.width():
            self.resize(hint.width() + 16, max(self.height(), hint.height()))

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._fit_button_widths()

    def _tick(self) -> None:
        if self._unlocked:
            self._timer.stop()
            return
        if not self.isVisible() or self.isMinimized():
            return
        self._secs_left = max(0, self._secs_left - 1)
        self.pb_cd.setValue(self.COUNTDOWN_SECONDS - self._secs_left)
        if self._secs_left <= 0:
            self._unlocked = True
            self._timer.stop()
            self.lbl_cd.setObjectName("PillOk")
            self.lbl_cd.setText(self._unlock_status_txt)
            self.lbl_cd.style().unpolish(self.lbl_cd)
            self.lbl_cd.style().polish(self.lbl_cd)
            self.pb_cd.hide()
            self.btn_continue.setText(self._skip_ready_txt)
            self.btn_setup_now.setText(self._primary_ready_txt)
            self.btn_continue.setEnabled(True)
            self.btn_setup_now.setEnabled(True)
            self._fit_button_widths()
        else:
            self.lbl_cd.setText(f"⏳ Please read carefully ({self._secs_left}s)…")
            self.btn_continue.setText(f"{self._skip_cd_prefix} ({self._secs_left}s)")
            self.btn_setup_now.setText(f"{self._primary_cd_prefix} ({self._secs_left}s)")

    def _choose_setup_now(self) -> None:
        if not self._unlocked:
            return
        self.choice = "setup_now"
        self.accept()

    def _choose_continue(self) -> None:
        if not self._unlocked:
            return
        self.choice = "continue_without"
        self.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and not self._unlocked:
            event.accept()
            return
        super().keyPressEvent(event)

    def reject(self) -> None:
        if not self._unlocked:
            return
        self.choice = "setup_now"
        super().reject()

    def done(self, r: int) -> None:
        if hasattr(self, "_timer"):
            self._timer.stop()
        super().done(r)

    def closeEvent(self, event: Any) -> None:
        if not self._unlocked:
            event.ignore()
            return
        if hasattr(self, "_timer"):
            self._timer.stop()
        super().closeEvent(event)


class _SmallArrowWidget(QWidget):
    """Crisp antialiased vector arrow pointing right (or left) to draw attention to a required setup action."""

    def __init__(self, parent: QWidget | None = None, *, color: str = "#fbbf24", direction: str = "right") -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._direction = direction
        self.setFixedSize(26, 18)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        mid_y = h * 0.5
        pen = QPen(self._color, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(QBrush(self._color))
        if self._direction == "left":
            p.drawLine(QPointF(w - 3.0, mid_y), QPointF(8.5, mid_y))
            poly = QPolygonF([
                QPointF(2.5, mid_y),
                QPointF(10.5, mid_y - 5.2),
                QPointF(10.5, mid_y + 5.2),
            ])
        else:
            p.drawLine(QPointF(3.0, mid_y), QPointF(w - 8.5, mid_y))
            poly = QPolygonF([
                QPointF(w - 2.5, mid_y),
                QPointF(w - 10.5, mid_y - 5.2),
                QPointF(w - 10.5, mid_y + 5.2),
            ])
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(poly)


class SetupWizardDialog(QDialog):
    setupSaved = Signal(dict)
    STEP1_READ_SECONDS: int = 3
    FIRST_RUN_READ_SECONDS: int = 12

    def __init__(
        self,
        state: Any,
        setup_payload: dict[str, Any],
        parent: QWidget | None = None,
        *,
        first_run: bool = False,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self.setup = copy.deepcopy(setup_payload)
        self._first_run: bool = bool(first_run and not self.setup.get("initialized"))
        self._step1_seconds_left: int = self.STEP1_READ_SECONDS if self._first_run else 0
        self._step1_done: bool = not self._first_run
        self._read_seconds_left: int = self.FIRST_RUN_READ_SECONDS if self._first_run else 0
        self._step2_done: bool = not self._first_run
        self._slides_seen: set[int] = set()
        self._step3_done: bool = not self._first_run
        self._read_unlocked: bool = not self._first_run
        self._bep_skip_warn_acknowledged: bool = False
        self._init_persisted: bool = False
        self._skipped_silent: bool = False
        self._mutated_setup: bool = False
        self._slide_idx = 1
        self._guide_os = str(self.setup.get("os_key") or "windows").lower()
        self._bep_worker: _BepInExInstallWorker | None = None
        self._bep_installing: bool = False
        self._bep_banner_is_auto: bool = False

        self.setWindowTitle(
            "FMPY27 First-Time Setup — Step 1 of 3" if self._first_run else "FMPY27 Setup Wizard"
        )
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            ag = screen.availableGeometry()
            self.resize(min(1180, int(ag.width() * 0.88)), min(850, int(ag.height() * 0.88)))
        else:
            self.resize(1100, 780)

        self._read_timer = QTimer(self)
        self._read_timer.setInterval(1000)
        self._read_timer.timeout.connect(self._tick_first_run_timer)

        self._reprobe_timer = QTimer(self)
        self._reprobe_timer.setSingleShot(True)
        self._reprobe_timer.setInterval(250)
        self._reprobe_timer.timeout.connect(self._reprobe_live_paths)

        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.setInterval(2500)
        self._copy_reset_timer.timeout.connect(self._reset_copy_proton_btn)

        self._build_ui()
        for _btn in self.findChildren(QPushButton):
            _btn.setAutoDefault(False)
            _btn.setDefault(False)
        self._sync_from_setup(self.setup)
        if self._first_run:
            self.tabs.setTabEnabled(1, False)
            self.tabs.setTabEnabled(2, False)
            self.tabs.setCurrentIndex(0)
            self._sync_first_run_gate()
            self._read_timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Setup & FM27 Integration", self)
        t.setObjectName("BrandTitle")
        self.lbl_os = QLabel("", self)
        self.lbl_os.setObjectName("Pill")
        hdr.addWidget(t)
        hdr.addSpacing(8)
        hdr.addWidget(self.lbl_os)
        hdr.addStretch(1)
        root.addLayout(hdr)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_step1(), "1. Folders && Facepack")
        self.tabs.addTab(self._build_step2(), "2. BepInEx Auto-Setup && Guide (Important)")
        self.tabs.addTab(self._build_step3(), "3. Export Guide (6 Slides)")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.lbl_read_gate = QLabel("", self)
        self.lbl_read_gate.setObjectName("PillWarn")
        self.lbl_read_gate.setWordWrap(False)
        self.read_progress = QProgressBar(self)
        self.read_progress.setRange(0, self.STEP1_READ_SECONDS)
        self.read_progress.setValue(0)
        self.read_progress.setTextVisible(False)
        self.read_progress.setFixedSize(110, 10)
        self.btn_step_action = QPushButton("Next Step →", self)
        self.btn_step_action.setProperty("variant", "primary")
        self.btn_step_action.clicked.connect(self._on_step_action_clicked)
        self.lbl_read_gate.setVisible(self._first_run)
        self.read_progress.setVisible(self._first_run)
        self.btn_step_action.setVisible(False)

        self.btn_close = QPushButton("Skip for Now" if self._first_run else "Close", self)
        self.btn_save = QPushButton("Save Paths && Finish", self)
        self.btn_save.setProperty("variant", "primary")
        self.btn_close.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._save_paths)

        foot.addWidget(self.lbl_read_gate)
        foot.addWidget(self.read_progress)
        foot.addWidget(self.btn_step_action)
        foot.addStretch(1)
        foot.addWidget(self.btn_close)
        foot.addWidget(self.btn_save)
        root.addLayout(foot)

    def _build_step1(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # Games folder
        c1 = QFrame(w)
        c1.setObjectName("Card")
        l1 = QVBoxLayout(c1)
        l1.addWidget(QLabel("<b>FM27 Saves Folder (games)</b>", c1))
        self.lbl_games_stat = QLabel("", c1)
        self.lbl_games_stat.setObjectName("MutedLabel")
        l1.addWidget(self.lbl_games_stat)
        r1 = QHBoxLayout()
        self.le_games = QLineEdit(c1)
        self.le_games.textEdited.connect(self._schedule_reprobe)
        self.le_games.editingFinished.connect(self._reprobe_live_paths)
        b_gb = QPushButton("Browse…", c1)
        b_gd = QPushButton("Auto-Detect", c1)
        b_gb.clicked.connect(lambda: self._browse_into(self.le_games, "Select FM27 Saves Folder"))
        b_gd.clicked.connect(self._autodetect_games_dir)
        r1.addWidget(self.le_games, 1)
        r1.addWidget(b_gb)
        r1.addWidget(b_gd)
        l1.addLayout(r1)
        lay.addWidget(c1)

        # Exports folder
        c2 = QFrame(w)
        c2.setObjectName("Card")
        l2 = QVBoxLayout(c2)
        l2.addWidget(QLabel("<b>CSV Exports Folder</b> (self-contained default: logic/exports)", c2))
        self.lbl_exp_stat = QLabel("", c2)
        self.lbl_exp_stat.setObjectName("MutedLabel")
        l2.addWidget(self.lbl_exp_stat)
        r2 = QHBoxLayout()
        self.le_exports = QLineEdit(c2)
        self.le_exports.textEdited.connect(self._schedule_reprobe)
        self.le_exports.editingFinished.connect(self._reprobe_live_paths)
        b_eb = QPushButton("Browse…", c2)
        b_eo = QPushButton("Open Folder", c2)
        b_eb.clicked.connect(lambda: self._browse_into(self.le_exports, "Select CSV Exports Folder"))
        b_eo.clicked.connect(self._open_exports_folder)
        r2.addWidget(self.le_exports, 1)
        r2.addWidget(b_eb)
        r2.addWidget(b_eo)
        l2.addLayout(r2)
        lay.addWidget(c2)

        # Facepack folder
        c3 = QFrame(w)
        c3.setObjectName("Card")
        l3 = QVBoxLayout(c3)
        l3.addWidget(QLabel("<b>Player Facepack Folder (Optional)</b>", c3))
        d3 = QLabel("Point to your Football Manager facepack folder to display player portraits in the profile drawer. Leave blank if you don't use one.", c3)
        d3.setObjectName("MutedLabel")
        d3.setWordWrap(True)
        l3.addWidget(d3)
        self.lbl_facepack_stat = QLabel("", c3)
        self.lbl_facepack_stat.setObjectName("MutedLabel")
        self.lbl_facepack_stat.setWordWrap(True)
        l3.addWidget(self.lbl_facepack_stat)
        r3 = QHBoxLayout()
        self.le_facepack = QLineEdit(c3)
        self.le_facepack.setPlaceholderText("Optional — leave blank if unused")
        self.le_facepack.textEdited.connect(self._schedule_reprobe)
        self.le_facepack.editingFinished.connect(self._reprobe_live_paths)
        b_fb = QPushButton("Browse…", c3)
        b_fc = QPushButton("Clear", c3)
        b_fb.clicked.connect(lambda: self._browse_into(self.le_facepack, "Select Player Facepack Folder"))
        b_fc.clicked.connect(self._clear_facepack_dir)
        r3.addWidget(self.le_facepack, 1)
        r3.addWidget(b_fb)
        r3.addWidget(b_fc)
        l3.addLayout(r3)
        lay.addWidget(c3)

        # Reminder banner linking straight to Tab 2 BepInEx Auto-Setup
        c4 = QFrame(w)
        c4.setObjectName("InfoBox")
        l4 = QHBoxLayout(c4)
        l4.setContentsMargins(12, 10, 12, 10)
        l4.setSpacing(10)
        d4 = QLabel(
            "<b>⚠️ Want to scout only players interested in transferring or loaning to your club?</b><br>"
            "Without <b>BepInEx (FM View Exporter)</b>, you cannot export your Transferable / Interested player list "
            "using FM27's in-game database filters. Use Tab 2 for <b>1-Click Automatic Setup</b>.",
            c4,
        )
        d4.setTextFormat(Qt.TextFormat.RichText)
        d4.setWordWrap(True)
        self.btn_step1_next = QPushButton("Open Tab 2: BepInEx Auto-Setup →", c4)
        self.btn_step1_next.setProperty("variant", "primary")
        self.btn_step1_next.clicked.connect(self._go_to_step2)
        l4.addWidget(d4, 1)
        l4.addWidget(self.btn_step1_next)
        lay.addWidget(c4)

        lay.addStretch(1)
        return w

    def _build_step2(self) -> QWidget:
        scroll = QScrollArea(self)
        self._step2_scroll = scroll
        scroll.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        is_light = self.palette().window().color().lightness() > 140
        warn_bg = "rgba(217, 119, 6, 0.11)" if is_light else "rgba(245, 158, 11, 0.13)"
        warn_bd = "rgba(217, 119, 6, 0.55)" if is_light else "rgba(245, 158, 11, 0.55)"
        warn_title_col = "#92400e" if is_light else "#fcd34d"
        warn_txt_col = "#1e293b" if is_light else "#f1f5f9"

        # Card 0: Explicit High-Visibility Warning explaining WHY BepInEx is required
        warn_box = QFrame(w)
        warn_box.setObjectName("BepWarnBox")
        warn_box.setStyleSheet(
            f"QFrame#BepWarnBox {{ background-color: {warn_bg}; border: 1px solid {warn_bd}; border-radius: 8px; }}"
        )
        wl = QVBoxLayout(warn_box)
        wl.setContentsMargins(12, 10, 12, 10)
        wl.setSpacing(5)
        wt = QLabel("⚠️ IMPORTANT: Without BepInEx, You Cannot Export FM27's In-Game Transferable / Filtered Player Lists", warn_box)
        wt.setWordWrap(True)
        wt.setStyleSheet(f"color: {warn_title_col}; font-weight: 800; font-size: 13.5px; background: transparent;")
        wl.addWidget(wt)
        wb = QLabel(
            "Football Manager 27 calculates <b>Transfer / Loan Interest</b>, <b>Scouting Range</b>, and <b>In-Game Database Filters</b> "
            "live inside the game UI — they are <b>NOT stored inside <code>.fm</code> save files</b>.<br>"
            "• <b>Without BepInEx:</b> You can still open <code>.fm</code> saves directly (full database, attributes, CA/PA, clubs, stats), "
            "<b>but you CANNOT export your transferable / interested / in-game filtered player lists</b> from FM27.<br>"
            "• <b>With BepInEx (FM View Exporter):</b> Press <b>one hotkey (F8)</b> on any FM27 Player Database, Recruitment Focus, or Shortlist screen "
            "to export your exact filtered transferable list into FMPY27. <i>(100% read-only, offline, never touches your save.)</i>",
            warn_box,
        )
        wb.setTextFormat(Qt.TextFormat.RichText)
        wb.setWordWrap(True)
        wb.setStyleSheet(f"color: {warn_txt_col}; line-height: 1.45; background: transparent;")
        wl.addWidget(wb)
        lay.addWidget(warn_box)

        # Card 1: 1-Click Automatic BepInEx + FMViewExporter + Config + UID View Installer
        ac = QFrame(w)
        ac.setObjectName("InfoBox")
        al = QVBoxLayout(ac)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(8)

        at_row = QHBoxLayout()
        at = QLabel("1. ⚡ Automatic BepInEx Setup (Install & Configure Everything For Me)", ac)
        at.setObjectName("CardTitle")
        at_row.addWidget(at)
        at_row.addStretch(1)
        al.addLayout(at_row)

        ad = QLabel(
            "Automatically downloads the official SHA-256 verified <b>BepInEx 6 IL2CPP + FM View Exporter</b> bundle from GitHub, "
            "installs it into your FM27 folder, writes <code>de.electrohugin.fmviewexporter.cfg</code> with fast-scan speed tweaks "
            "(<code>RowsPerStep=400</code>, <code>CsvOnly</code>, <code>ScanColumns=false</code>, <code>FramesPerStep=1</code>, <code>F8</code> → <code>logic/exports</code>), "
            "and installs the bundled <b>1-Column Unique ID View</b> — zero manual editing needed.",
            ac,
        )
        ad.setTextFormat(Qt.TextFormat.RichText)
        ad.setWordWrap(True)
        ad.setObjectName("MutedLabel")
        al.addWidget(ad)

        self.lbl_bep_pills = QLabel("", ac)
        self.lbl_bep_pills.setWordWrap(True)
        al.addWidget(self.lbl_bep_pills)

        r_game = QHBoxLayout()
        self.le_fm_game = QLineEdit(ac)
        self.le_fm_game.setPlaceholderText("FM27 Game Install Folder (contains fm.exe, e.g. Steam\\steamapps\\common\\Football Manager 27)")
        self.le_fm_game.textEdited.connect(self._schedule_reprobe)
        self.le_fm_game.editingFinished.connect(self._reprobe_live_paths)
        self.btn_fm_browse = QPushButton("Browse…", ac)
        self.btn_fm_detect = QPushButton("Auto-Detect", ac)
        b_open_fm = QPushButton("Open Folder", ac)
        self.btn_fm_browse.clicked.connect(lambda: self._browse_into(self.le_fm_game, "Select Football Manager 27 Install Folder (contains fm.exe)"))
        self.btn_fm_detect.clicked.connect(self._autodetect_fm_game_dir)
        b_open_fm.clicked.connect(self._open_fm_folder)
        r_game.addWidget(QLabel("FM27 Folder:", ac))
        r_game.addWidget(self.le_fm_game, 1)
        r_game.addWidget(self.btn_fm_browse)
        r_game.addWidget(self.btn_fm_detect)
        r_game.addWidget(b_open_fm)
        al.addLayout(r_game)

        r_act = QHBoxLayout()
        self.le_hotkey = QLineEdit(ac)
        self.le_hotkey.setMaximumWidth(95)
        self.le_hotkey.setPlaceholderText("F8")
        self.le_hotkey.textEdited.connect(self._schedule_reprobe)
        self.le_hotkey.editingFinished.connect(self._reprobe_live_paths)
        self.btn_auto_bep = QPushButton("⚡ Auto-Setup && Install BepInEx For Me", ac)
        self.btn_auto_bep.setProperty("variant", "primary")
        self.btn_auto_bep.setMinimumHeight(34)
        self.btn_auto_bep.clicked.connect(self._auto_install_bepinex)
        self.btn_write_cfg = QPushButton("Write Config Only", ac)
        self.btn_write_cfg.clicked.connect(self._write_bepinex_cfg)
        r_act.addWidget(QLabel("Export Hotkey:", ac))
        r_act.addWidget(self.le_hotkey)
        r_act.addSpacing(4)
        r_act.addWidget(self.btn_auto_bep)
        r_act.addWidget(self.btn_write_cfg)
        r_act.addStretch(1)
        al.addLayout(r_act)

        self.bep_progress = QProgressBar(ac)
        self.bep_progress.setRange(0, 100)
        self.bep_progress.setValue(0)
        self.bep_progress.setFixedHeight(16)
        self.bep_progress.hide()
        al.addWidget(self.bep_progress)

        self.lbl_bep_progress = QLabel("", ac)
        self.lbl_bep_progress.setWordWrap(True)
        self.lbl_bep_progress.hide()
        al.addWidget(self.lbl_bep_progress)
        lay.addWidget(ac)

        # Card 2: Step-by-Step Instructions & Platform Notes (Windows / macOS / Linux)
        ic = QFrame(w)
        ic.setObjectName("Card")
        il = QVBoxLayout(ic)
        il.setSpacing(6)
        ihdr = QHBoxLayout()
        it_lbl = QLabel("2. Step-by-Step Setup & Platform Notes", ic)
        it_lbl.setObjectName("CardTitle")
        ihdr.addWidget(it_lbl)
        ihdr.addStretch(1)
        self._os_btns: dict[str, QPushButton] = {}
        for os_k, os_lbl in (("windows", "Windows"), ("macos", "macOS"), ("linux", "Linux")):
            ob = QPushButton(os_lbl, ic)
            ob.setCheckable(True)
            ob.clicked.connect(lambda _c=False, k=os_k: self._select_bep_os(k))
            self._os_btns[os_k] = ob
            ihdr.addWidget(ob)
        il.addLayout(ihdr)

        self.lbl_bep_os_guide = QLabel("", ic)
        self.lbl_bep_os_guide.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_bep_os_guide.setWordWrap(True)
        self.lbl_bep_os_guide.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        il.addWidget(self.lbl_bep_os_guide)

        # Dedicated copiable Linux Steam Proton Launch Option box (with attention arrow when BepInEx is not ready yet)
        self.linux_cmd_box = QFrame(ic)
        self.linux_cmd_box.setObjectName("LinuxCmdBox")
        lcl = QVBoxLayout(self.linux_cmd_box)
        lcl.setContentsMargins(10, 8, 10, 8)
        lcl.setSpacing(6)
        lrow = QHBoxLayout()
        lrow.setSpacing(8)
        self.lbl_linux_arrow_tag = QLabel("Required on Linux", self.linux_cmd_box)
        self.lbl_linux_arrow_tag.setObjectName("PillWarn")
        self.w_linux_arrow = _SmallArrowWidget(
            self.linux_cmd_box,
            color="#b45309" if is_light else "#fbbf24",
            direction="right",
        )
        self.le_proton_cmd = QLineEdit('WINEDLLOVERRIDES="winhttp=n,b" %command%', self.linux_cmd_box)
        self.le_proton_cmd.setReadOnly(True)
        self.le_proton_cmd.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace; font-weight: 700;")
        self.le_proton_cmd.setToolTip("Click to select or click 'Copy Command' to copy into Steam Launch Options")
        self.btn_copy_proton = QPushButton("Copy Command", self.linux_cmd_box)
        self.btn_copy_proton.clicked.connect(self._copy_proton_launch_opt)
        self.w_linux_arrow_left = _SmallArrowWidget(
            self.linux_cmd_box,
            color="#b45309" if is_light else "#fbbf24",
            direction="left",
        )
        lrow.addWidget(self.lbl_linux_arrow_tag)
        lrow.addWidget(self.w_linux_arrow)
        lrow.addWidget(self.le_proton_cmd, 1)
        lrow.addWidget(self.btn_copy_proton)
        lrow.addWidget(self.w_linux_arrow_left)
        lcl.addLayout(lrow)

        self.lbl_linux_cmd_hint = QLabel(
            "Paste into Steam → Football Manager 27 → Properties → General → Launch Options.",
            self.linux_cmd_box,
        )
        self.lbl_linux_cmd_hint.setObjectName("MutedLabel")
        self.lbl_linux_cmd_hint.setWordWrap(True)
        lcl.addWidget(self.lbl_linux_cmd_hint)
        self.linux_cmd_box.setVisible(self._guide_os == "linux")
        il.addWidget(self.linux_cmd_box)
        lay.addWidget(ic)

        # Card 3: 1-Column UID View Auto-Installer & Manual Folder
        vc = QFrame(w)
        vc.setObjectName("Card")
        vl = QVBoxLayout(vc)
        vl.setSpacing(6)
        vt = QLabel("3. 1-Column Unique ID View (FOREXPORTPLAYERDATABASEUIDONLY.fmf)", vc)
        vt.setObjectName("CardTitle")
        vl.addWidget(vt)
        vd = QLabel(
            "Automatically installed by Auto-Setup above — or click below to place the 1-column Unique ID view directly into your "
            "Football Manager 27 views folder (used in Slides 2–3 of Tab 3).",
            vc,
        )
        vd.setObjectName("MutedLabel")
        vd.setWordWrap(True)
        vl.addWidget(vd)
        self.lbl_view_status = QLabel("", vc)
        self.lbl_view_status.setWordWrap(True)
        vl.addWidget(self.lbl_view_status)

        vbtns = QHBoxLayout()
        self.btn_install_view = QPushButton("Auto-Install View to FM27 Views Folder", vc)
        self.btn_open_views_bundle = QPushButton("Open logic/views Folder (Manual)", vc)
        self.btn_install_view.clicked.connect(self._auto_install_uid_view)
        self.btn_open_views_bundle.clicked.connect(self._open_views_bundle)
        vbtns.addWidget(self.btn_install_view)
        vbtns.addWidget(self.btn_open_views_bundle)
        vbtns.addStretch(1)
        vl.addLayout(vbtns)
        lay.addWidget(vc)

        # Card 4: Live Config Preview
        bc = QFrame(w)
        bc.setObjectName("Card")
        bl = QVBoxLayout(bc)
        bl.setSpacing(6)
        bt = QLabel("4. Exporter Config Preview (de.electrohugin.fmviewexporter.cfg)", bc)
        bt.setObjectName("CardTitle")
        bl.addWidget(bt)

        self.txt_cfg_preview = QPlainTextEdit(bc)
        self.txt_cfg_preview.setReadOnly(True)
        self.txt_cfg_preview.setMaximumHeight(140)
        self.txt_cfg_preview.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        bl.addWidget(self.txt_cfg_preview)
        lay.addWidget(bc)
        lay.addStretch(1)

        scroll.setWidget(w)
        return scroll

    def _build_step3(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(7)

        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.lbl_slide_title = QLabel("", w)
        self.lbl_slide_title.setObjectName("CardTitle")
        self.lbl_slide_title.setWordWrap(True)
        self.lbl_slides_progress = QLabel("", w)
        self.lbl_slides_progress.setObjectName("PillWarn")
        self.lbl_slides_progress.setVisible(self._first_run)
        b_prev = QPushButton("← Prev", w)
        b_next = QPushButton("Next →", w)
        b_zoom = QPushButton("⛶ Fullscreen Zoom", w)
        b_zoom.setProperty("variant", "primary")
        b_zoom.setToolTip("Open this annotated slide near-fullscreen for crystal-clear reading (or click image)")
        b_prev.clicked.connect(lambda: self._show_slide(self._slide_idx - 1))
        b_next.clicked.connect(lambda: self._show_slide(self._slide_idx + 1))
        b_zoom.clicked.connect(self._open_slide_lightbox)
        nav.addWidget(self.lbl_slide_title, 1)
        nav.addWidget(self.lbl_slides_progress)
        nav.addWidget(b_prev)
        nav.addWidget(b_next)
        nav.addWidget(b_zoom)
        lay.addLayout(nav)

        pills = QHBoxLayout()
        pills.setSpacing(5)
        self._slide_btns: list[QPushButton] = []
        for s in GUIDE_SLIDES:
            b = QPushButton(s["pill"], w)
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, i=s["index"]: self._show_slide(i))
            self._slide_btns.append(b)
            pills.addWidget(b)
        pills.addStretch(1)
        lay.addLayout(pills)

        self.slide_canvas = _AnnotatedSlideCanvas(w, clickable=True)
        self.slide_canvas.clicked.connect(self._open_slide_lightbox)
        lay.addWidget(self.slide_canvas, 1)

        self.lbl_slide_cap = QLabel("", w)
        self.lbl_slide_cap.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_slide_cap.setWordWrap(True)
        self.lbl_slide_cap.setStyleSheet(
            "background-color: #0b111c; border: 1px solid #27313f; border-radius: 6px; "
            "padding: 8px 11px; color: #e2e8f0; font-size: 13px;"
        )
        lay.addWidget(self.lbl_slide_cap)
        return w

    def _select_bep_os(self, os_key: str) -> None:
        self._guide_os = os_key if os_key in _BEPINEX_OS_GUIDES else "windows"
        for k, b in self._os_btns.items():
            b.setChecked(k == self._guide_os)
        self.lbl_bep_os_guide.setText(_BEPINEX_OS_GUIDES[self._guide_os])
        self._sync_linux_cmd_box()

    def _sync_linux_cmd_box(self) -> None:
        if not hasattr(self, "linux_cmd_box"):
            return
        is_linux = self._guide_os == "linux"
        self.linux_cmd_box.setVisible(is_linux)
        if not is_linux:
            return
        bep = self.setup.get("bepinex", {}) if isinstance(self.setup, dict) else {}
        needs_attention = not bool(bep.get("fully_ready"))
        is_light = self.palette().window().color().lightness() > 140
        if needs_attention:
            bg = "rgba(217, 119, 6, 0.10)" if is_light else "rgba(245, 158, 11, 0.12)"
            bd = "rgba(217, 119, 6, 0.65)" if is_light else "rgba(245, 158, 11, 0.70)"
            self.linux_cmd_box.setStyleSheet(
                f"QFrame#LinuxCmdBox {{ background-color: {bg}; border: 1.5px solid {bd}; border-radius: 7px; }}"
            )
            self.btn_copy_proton.setProperty("variant", "primary")
        else:
            bg = "rgba(15, 23, 42, 0.04)" if is_light else "rgba(148, 163, 184, 0.06)"
            bd = "rgba(15, 23, 42, 0.16)" if is_light else "rgba(148, 163, 184, 0.22)"
            self.linux_cmd_box.setStyleSheet(
                f"QFrame#LinuxCmdBox {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 7px; }}"
            )
            self.btn_copy_proton.setProperty("variant", "")
        self.lbl_linux_arrow_tag.setVisible(needs_attention)
        self.w_linux_arrow.setVisible(needs_attention)
        self.w_linux_arrow_left.setVisible(needs_attention)
        self.btn_copy_proton.style().unpolish(self.btn_copy_proton)
        self.btn_copy_proton.style().polish(self.btn_copy_proton)

    def _is_close_locked(self) -> bool:
        return bool(self._bep_installing or (self._first_run and not self._read_unlocked))

    def _go_to_step2(self) -> None:
        if self._first_run and not self._step1_done:
            self._nudge_lock_banner()
            return
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)

    def _next_unseen_slide(self) -> int:
        for s in GUIDE_SLIDES:
            i = int(s["index"])
            if i not in self._slides_seen:
                return i
        return self._slide_idx

    def _on_step_action_clicked(self) -> None:
        if not self._first_run or self._read_unlocked:
            return
        if not self._step1_done:
            self.tabs.setCurrentIndex(0)
            return
        if not self._step2_done:
            self.tabs.setTabEnabled(1, True)
            self.tabs.setCurrentIndex(1)
            return
        if not self._step3_done:
            self.tabs.setTabEnabled(2, True)
            if self.tabs.currentIndex() != 2:
                self.tabs.setCurrentIndex(2)
            else:
                self._show_slide(self._next_unseen_slide())

    def _mark_slide_seen(self, idx: int) -> None:
        if not self._first_run:
            return
        if 1 <= int(idx) <= len(GUIDE_SLIDES):
            self._slides_seen.add(int(idx))
        if self._step1_done and self._step2_done and len(self._slides_seen) >= len(GUIDE_SLIDES):
            self._step3_done = True
            self._read_unlocked = True
            self._read_timer.stop()
            self.setWindowTitle("FMPY27 Setup Wizard")
        self._sync_slide_pills()
        self._sync_first_run_gate()

    def _sync_slide_pills(self) -> None:
        total = len(GUIDE_SLIDES)
        if hasattr(self, "_slide_btns"):
            for i, b in enumerate(self._slide_btns, 1):
                base_pill = GUIDE_SLIDES[i - 1]["pill"]
                if self._first_run and i in self._slides_seen:
                    b.setText(f"✓ {base_pill}")
                else:
                    b.setText(base_pill)
                b.setChecked(i == self._slide_idx)
        if hasattr(self, "lbl_slides_progress") and self._first_run:
            n_seen = len(self._slides_seen)
            if n_seen >= total:
                self.lbl_slides_progress.setObjectName("PillOk")
                self.lbl_slides_progress.setText(f"✓ All {total}/{total} slides viewed")
            else:
                self.lbl_slides_progress.setObjectName("PillWarn")
                self.lbl_slides_progress.setText(f"Slides viewed: {n_seen}/{total}")
            self.lbl_slides_progress.style().unpolish(self.lbl_slides_progress)
            self.lbl_slides_progress.style().polish(self.lbl_slides_progress)

    def _on_tab_changed(self, idx: int) -> None:
        if not self._first_run:
            return
        if idx == 2 and self._step2_done:
            self._mark_slide_seen(self._slide_idx)
        elif not self._read_unlocked:
            self._sync_first_run_gate()

    def _tick_first_run_timer(self) -> None:
        if not self._first_run or self._read_unlocked:
            self._read_timer.stop()
            return
        if not self.isVisible() or self.isMinimized():
            return
        cur = self.tabs.currentIndex()
        if not self._step1_done:
            if cur == 0:
                self._step1_seconds_left = max(0, self._step1_seconds_left - 1)
                if self._step1_seconds_left <= 0:
                    self._step1_done = True
                    self.tabs.setTabEnabled(1, True)
            self._sync_first_run_gate()
            return
        if not self._step2_done:
            if cur == 1:
                self._read_seconds_left = max(0, self._read_seconds_left - 1)
                if self._read_seconds_left <= 0:
                    self._complete_step2()
                    return
            self._sync_first_run_gate()
            return
        # Both timed steps done; Step 3 is slide-click driven.
        self._read_timer.stop()
        self._sync_first_run_gate()

    def _complete_step2(self) -> None:
        self._step1_done = True
        self._step1_seconds_left = 0
        self._step2_done = True
        self._read_seconds_left = 0
        self._read_timer.stop()
        self.tabs.setTabEnabled(1, True)
        self.tabs.setTabEnabled(2, True)
        if len(self._slides_seen) >= len(GUIDE_SLIDES):
            self._step3_done = True
            self._read_unlocked = True
            self.setWindowTitle("FMPY27 Setup Wizard")
        self._sync_first_run_gate()

    def _sync_first_run_gate(self) -> None:
        if not self._first_run:
            self._sync_footer_buttons()
            return
        total_slides = len(GUIDE_SLIDES)
        cur = self.tabs.currentIndex()
        if hasattr(self, "btn_step1_next"):
            if not self._step1_done:
                self.btn_step1_next.setEnabled(False)
                self.btn_step1_next.setText(f"Review Folders ({max(1, self._step1_seconds_left)}s)…")
            else:
                self.btn_step1_next.setEnabled(True)
                self.btn_step1_next.setText("Continue to Step 2: BepInEx Auto-Setup →")

        if self._read_unlocked:
            self.setWindowTitle("FMPY27 Setup Wizard")
            self.lbl_read_gate.setObjectName("PillOk")
            self.lbl_read_gate.setText("✓ All 3 setup steps reviewed — ready to finish.")
            self.lbl_read_gate.style().unpolish(self.lbl_read_gate)
            self.lbl_read_gate.style().polish(self.lbl_read_gate)
            self.lbl_read_gate.setVisible(True)
            self.read_progress.setVisible(False)
            self.btn_step_action.setVisible(False)
            self._sync_footer_buttons()
            return

        self.lbl_read_gate.setObjectName("PillWarn")
        if not self._step1_done:
            rem = max(1, int(self._step1_seconds_left))
            self.setWindowTitle("FMPY27 First-Time Setup — Step 1 of 3: Folders & Facepack")
            self.read_progress.setRange(0, self.STEP1_READ_SECONDS)
            self.read_progress.setValue(max(0, self.STEP1_READ_SECONDS - self._step1_seconds_left))
            self.read_progress.setVisible(True)
            self.lbl_read_gate.setText(f"⏳ Step 1/3: Review Folders & Facepack ({rem}s)")
            self.btn_step_action.setVisible(False)
        elif not self._step2_done:
            rem = max(1, int(self._read_seconds_left))
            self.setWindowTitle("FMPY27 First-Time Setup — Step 2 of 3: BepInEx Guide")
            self.read_progress.setRange(0, self.FIRST_RUN_READ_SECONDS)
            self.read_progress.setValue(max(0, self.FIRST_RUN_READ_SECONDS - self._read_seconds_left))
            self.read_progress.setVisible(True)
            if cur == 1:
                self.lbl_read_gate.setText(f"⏳ Step 2/3: Read BepInEx guide ({rem}s)")
                self.btn_step_action.setVisible(False)
            else:
                self.lbl_read_gate.setText(f"✓ Step 1 done — open Tab 2: BepInEx ({rem}s)")
                self.btn_step_action.setText("Go to Step 2: BepInEx →")
                self.btn_step_action.setVisible(True)
        else:
            n_seen = len(self._slides_seen)
            self.setWindowTitle(f"FMPY27 First-Time Setup — Step 3 of 3: Export Slides ({n_seen}/{total_slides})")
            self.read_progress.setRange(0, total_slides)
            self.read_progress.setValue(n_seen)
            self.read_progress.setVisible(True)
            if cur != 2:
                self.lbl_read_gate.setText(f"✓ Step 2 done — view all {total_slides} slides ({n_seen}/{total_slides})")
                self.btn_step_action.setText("Go to Step 3: Export Slides →")
                self.btn_step_action.setVisible(True)
            else:
                nxt = self._next_unseen_slide()
                self.lbl_read_gate.setText(f"⏳ Step 3/3: View all {total_slides} Export Guide slides ({n_seen}/{total_slides})")
                self.btn_step_action.setText(f"Next Slide ({nxt}/{total_slides}) →")
                self.btn_step_action.setVisible(True)

        self.lbl_read_gate.style().unpolish(self.lbl_read_gate)
        self.lbl_read_gate.style().polish(self.lbl_read_gate)
        self.lbl_read_gate.setVisible(True)
        self._sync_footer_buttons()

    def _sync_footer_buttons(self) -> None:
        if not hasattr(self, "btn_save") or not hasattr(self, "btn_close"):
            return
        if self._bep_installing:
            self.btn_close.setEnabled(False)
            self.btn_save.setEnabled(False)
            self.btn_close.setText("Installing…")
            self.btn_save.setText("Installing BepInEx…")
            return
        if self._first_run and not self._read_unlocked:
            self.btn_close.setEnabled(False)
            self.btn_save.setEnabled(False)
            if not self._step1_done:
                rem = max(1, int(self._step1_seconds_left))
                self.btn_close.setText(f"Locked ({rem}s)")
                self.btn_save.setText(f"Step 1/3 ({rem}s)…")
            elif not self._step2_done:
                rem = max(1, int(self._read_seconds_left))
                self.btn_close.setText(f"Locked ({rem}s)")
                self.btn_save.setText(f"Step 2/3 ({rem}s)…")
            else:
                n_seen = len(self._slides_seen)
                tot = len(GUIDE_SLIDES)
                self.btn_close.setText(f"Slides ({n_seen}/{tot})")
                self.btn_save.setText(f"View Slides ({n_seen}/{tot})…")
        else:
            self.btn_close.setEnabled(True)
            self.btn_save.setEnabled(True)
            self.btn_close.setText("Skip for Now" if self._first_run else "Close")
            self.btn_save.setText("Save Paths && Finish")

    def _nudge_lock_banner(self) -> None:
        if self._bep_installing:
            self.lbl_read_gate.setObjectName("PillWarn")
            self.lbl_read_gate.setText("⏳ Please wait until BepInEx Auto-Setup finishes installing…")
            self.lbl_read_gate.style().unpolish(self.lbl_read_gate)
            self.lbl_read_gate.style().polish(self.lbl_read_gate)
            self.lbl_read_gate.setVisible(True)
            return
        if self._first_run and not self._read_unlocked:
            if not self._step1_done:
                self.tabs.setCurrentIndex(0)
                rem = max(1, int(self._step1_seconds_left))
                self.lbl_read_gate.setText(f"🔒 Review Step 1 (Folders) first — {rem}s")
            elif not self._step2_done:
                self.tabs.setTabEnabled(1, True)
                self.tabs.setCurrentIndex(1)
                rem = max(1, int(self._read_seconds_left))
                self.lbl_read_gate.setText(f"🔒 Read Step 2 (BepInEx) first — {rem}s")
            else:
                self.tabs.setTabEnabled(2, True)
                self.tabs.setCurrentIndex(2)
                n_seen = len(self._slides_seen)
                tot = len(GUIDE_SLIDES)
                self.lbl_read_gate.setText(f"🔒 View all {tot} Export Guide slides first ({n_seen}/{tot})")

    def _confirm_bepinex_skip_if_needed(self) -> bool:
        """Force a 5s warning popup if user finishes/skips first run without BepInEx / fast-scan config ready."""
        if not self._first_run or self._bep_skip_warn_acknowledged:
            return True
        self._reprobe_live_paths()
        bep = self.setup.get("bepinex", {}) if isinstance(self.setup, dict) else {}
        if bool(bep.get("fully_ready")) or bool(bep.get("is_native_macos_app")):
            return True
        warn = _BepInExSkipWarnDialog(self, bep_status=bep)
        try:
            warn.exec()
            choice = warn.choice
            config_only = warn._config_only_fix
        finally:
            warn.hide()
            warn.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if choice == "continue_without":
            self._bep_skip_warn_acknowledged = True
            return True
        # User chose to go back and fix BepInEx / config now
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)
        if hasattr(self, "_step2_scroll"):
            self._step2_scroll.verticalScrollBar().setValue(0)
        if config_only and hasattr(self, "btn_write_cfg"):
            self.btn_write_cfg.setFocus()
            self.lbl_read_gate.setText("⚡ Click 'Write Fast-Scan Config Now' above to update your BepInEx config.")
        elif hasattr(self, "btn_auto_bep"):
            self.btn_auto_bep.setFocus()
            btn_lbl = self.btn_auto_bep.text().replace("&&", "&").lstrip("⚡✓ ").strip()
            self.lbl_read_gate.setText(f"⚡ Click '{btn_lbl}' above to install now.")
        self.lbl_read_gate.setObjectName("PillWarn")
        self.lbl_read_gate.style().unpolish(self.lbl_read_gate)
        self.lbl_read_gate.style().polish(self.lbl_read_gate)
        self.lbl_read_gate.setVisible(True)
        return False

    def _mark_initialized_silent(self) -> None:
        if not self._first_run or self._init_persisted:
            return
        self._init_persisted = True
        self._skipped_silent = True
        try:
            res = self.state.save_setup_config({"initialized": True})
            self.setupSaved.emit(res["state"])
        except Exception:
            pass

    def _detach_bep_worker(self) -> None:
        w = self._bep_worker
        self._bep_worker = None
        if w is not None:
            for sig, slot in (
                (w.progressChanged, self._on_bep_progress),
                (w.finishedOk, self._on_bep_install_done),
                (w.failed, self._on_bep_install_failed),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

    def _show_slide(self, idx: int) -> None:
        n = len(GUIDE_SLIDES)
        idx = ((idx - 1) % n) + 1
        self._slide_idx = idx
        slide = GUIDE_SLIDES[idx - 1]
        self.lbl_slide_title.setText(slide["title"])
        self.lbl_slide_cap.setText(slide["caption"])
        self.slide_canvas.set_slide(slide)
        if self._first_run and hasattr(self, "tabs") and self.tabs.currentIndex() == 2:
            self._mark_slide_seen(idx)
        else:
            self._sync_slide_pills()

    def _open_slide_lightbox(self) -> None:
        lb = _SlideLightboxDialog(self._slide_idx, self)
        try:
            lb.exec()
            if self._first_run and hasattr(self, "tabs") and self.tabs.currentIndex() == 2:
                for seen_i in lb.seen_slides:
                    self._slides_seen.add(int(seen_i))
            self._show_slide(lb.current_slide_idx)
        finally:
            lb.hide()
            lb.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._is_close_locked():
            self._nudge_lock_banner()
            event.accept()
            return
        if self.tabs.currentIndex() == 2:
            if event.key() == Qt.Key.Key_Left:
                self._show_slide(self._slide_idx - 1)
                return
            if event.key() == Qt.Key.Key_Right:
                self._show_slide(self._slide_idx + 1)
                return
        super().keyPressEvent(event)

    def reject(self) -> None:
        if self._is_close_locked():
            self._nudge_lock_banner()
            return
        if not self._confirm_bepinex_skip_if_needed():
            return
        if self._first_run and self._read_unlocked:
            self._mark_initialized_silent()
        super().reject()

    def done(self, r: int) -> None:
        for tname in ("_read_timer", "_reprobe_timer", "_copy_reset_timer"):
            if hasattr(self, tname):
                getattr(self, tname).stop()
        self._detach_bep_worker()
        if hasattr(self, "slide_canvas"):
            self.slide_canvas.clear_pixmap()
        super().done(r)

    def closeEvent(self, event: Any) -> None:
        if self._is_close_locked():
            self._nudge_lock_banner()
            event.ignore()
            return
        if not self._confirm_bepinex_skip_if_needed():
            event.ignore()
            return
        for tname in ("_read_timer", "_reprobe_timer", "_copy_reset_timer"):
            if hasattr(self, tname):
                getattr(self, tname).stop()
        self._detach_bep_worker()
        if self._first_run and self._read_unlocked:
            self._mark_initialized_silent()
        if hasattr(self, "slide_canvas"):
            self.slide_canvas.clear_pixmap()
        super().closeEvent(event)

    def _sync_from_setup(self, st: dict[str, Any], *, preserve_keys: set[str] | None = None) -> None:
        keep = preserve_keys or set()
        self.setup = copy.deepcopy(st)
        self.lbl_os.setText(f"OS: {st.get('os_label', '')}")
        gd = st.get("games_dir", {})
        if "games" not in keep:
            self.le_games.setText(gd.get("raw") or gd.get("resolved", ""))
        self.lbl_games_stat.setText(
            f"Found {gd.get('save_count', 0)} .fm save file(s) in {gd.get('resolved', '')}"
            if gd.get("exists")
            else f"Folder not found: {gd.get('resolved', '')}"
        )
        ed = st.get("exports_dir", {})
        if "exports" not in keep:
            self.le_exports.setText(ed.get("raw") or ed.get("default_rel", "logic/exports"))
        self.lbl_exp_stat.setText(f"Resolved: {ed.get('resolved', '')} ({ed.get('export_count', 0)} export file(s))")
        fp = st.get("facepack", {})
        if "facepack" not in keep:
            self.le_facepack.setText(fp.get("raw") or "")
        if hasattr(self, "lbl_facepack_stat"):
            if not fp.get("enabled"):
                self.lbl_facepack_stat.setText("Not configured (optional — portraits hidden until a facepack folder is selected).")
            elif fp.get("exists"):
                self.lbl_facepack_stat.setText(f"✓ Facepack folder found: {fp.get('resolved', '')}")
            else:
                self.lbl_facepack_stat.setText(f"⚠️ Facepack folder not found: {fp.get('resolved', '')}")

        # Step 2 UID view status
        uv = st.get("uid_view", {})
        if uv.get("installed"):
            self.lbl_view_status.setObjectName("PillOk")
            self.lbl_view_status.setText(f"✓ Installed in FM27 views folder: {uv.get('installed_path', '')}")
        else:
            self.lbl_view_status.setObjectName("PillWarn")
            self.lbl_view_status.setText(f"Not yet installed in FM27 views folder. Target: {uv.get('views_dir', '')}")
        self.lbl_view_status.style().unpolish(self.lbl_view_status)
        self.lbl_view_status.style().polish(self.lbl_view_status)

        # Step 2 BepInEx status
        bep = st.get("bepinex", {})
        if "fm_game" not in keep:
            self.le_fm_game.setText(bep.get("fm_game_dir_raw") or bep.get("fm_game_dir", ""))
        if "hotkey" not in keep:
            self.le_hotkey.setText(bep.get("hotkey", "F8"))
        self.txt_cfg_preview.setPlainText(bep.get("recommended_cfg", ""))
        has_core = bool(bep.get("has_bepinex_core"))
        has_plugin = bool(bep.get("has_plugin"))
        cfg_matches = bool(bep.get("cfg_matches_exports"))
        cfg_fast = bool(bep.get("cfg_fast_tweaks"))
        fully_ready = bool(bep.get("fully_ready"))
        bep_ok = has_core
        checks = [
            f"FM27 Folder: {'✓' if bep.get('fm_exists') else '✕'}",
            f"BepInEx Loader: {'✓' if bep_ok else '✕'}",
            f"FMViewExporter Plugin: {'✓' if has_plugin else '✕'}",
            f"Exports Path: {'✓' if cfg_matches else 'Pending'}",
            f"Fast-Scan Tweaks (400 rows · CsvOnly): {'✓' if cfg_fast else 'Pending'}",
            f"1-Col UID View: {'✓' if uv.get('installed') else 'Pending'}",
        ]
        self.lbl_bep_pills.setText("   ·   ".join(checks))
        if hasattr(self, "btn_auto_bep") and hasattr(self, "btn_write_cfg") and not self._bep_installing:
            if fully_ready:
                self.btn_auto_bep.setText("✓ Update Plugin / Reinstall BepInEx")
                self.btn_auto_bep.setProperty("variant", "")
                self.btn_write_cfg.setText("Write Config Only")
                self.btn_write_cfg.setProperty("variant", "")
                if not self.lbl_bep_progress.isHidden() and self._bep_banner_is_auto:
                    self.lbl_bep_progress.setObjectName("PillOk")
                    self.lbl_bep_progress.setText("✓ BepInEx, FM View Exporter, Exports Path & Fast-Scan Speed Tweaks are all ready!")
                    self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
                    self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
            elif has_core and has_plugin:
                self.btn_auto_bep.setText("✓ Update Plugin / Reinstall BepInEx")
                self.btn_auto_bep.setProperty("variant", "")
                self.btn_write_cfg.setText("⚡ Write Fast-Scan Config Now")
                self.btn_write_cfg.setProperty("variant", "primary")
                issues: list[str] = []
                if not cfg_matches:
                    issues.append("Exports Path points to a different/old folder")
                if not cfg_fast:
                    issues.append("fast-scan speed tweaks (400 rows/step · CsvOnly) are not applied yet")
                self._bep_banner_is_auto = True
                self.lbl_bep_progress.setObjectName("PillWarn")
                self.lbl_bep_progress.setText(
                    f"⚠️ BepInEx is already installed, but {' and '.join(issues)} — click '⚡ Write Fast-Scan Config Now' above!"
                )
                self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
                self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
                self.lbl_bep_progress.show()
            elif has_core:
                self.btn_auto_bep.setText("⚡ Install FMViewExporter Plugin && Fast Config")
                self.btn_auto_bep.setProperty("variant", "primary")
                self.btn_write_cfg.setText("Write Config Only")
                self.btn_write_cfg.setProperty("variant", "")
                self._bep_banner_is_auto = True
                self.lbl_bep_progress.setObjectName("PillOk")
                self.lbl_bep_progress.setText(
                    "✓ Existing BepInEx detected — Auto-Setup will place FMViewExporter.dll cleanly into BepInEx/plugins/ without touching your BepInEx core or other mods."
                )
                self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
                self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
                self.lbl_bep_progress.show()
            else:
                self.btn_auto_bep.setText("⚡ Auto-Setup && Install BepInEx For Me")
                self.btn_auto_bep.setProperty("variant", "primary")
                self.btn_write_cfg.setText("Write Config Only")
                self.btn_write_cfg.setProperty("variant", "")
                if self._bep_banner_is_auto:
                    self._bep_banner_is_auto = False
                    self.lbl_bep_progress.hide()
            for _b in (self.btn_auto_bep, self.btn_write_cfg):
                _b.style().unpolish(_b)
                _b.style().polish(_b)
        self._select_bep_os(self._guide_os)
        self._show_slide(self._slide_idx)

    def _autodetect_games_dir(self) -> None:
        detected = str(default_games_dir() or self.setup.get("games_dir", {}).get("detected_default", "") or "").strip()
        if detected:
            self.le_games.setText(detected)
            self._reprobe_live_paths()
        else:
            QMessageBox.information(
                self,
                "Auto-Detect",
                "Could not auto-detect your FM27 saves folder.\n\nClick Browse… to select your Sports Interactive\\Football Manager 27\\games folder.",
            )

    def _autodetect_fm_game_dir(self) -> None:
        found = detect_fm_game_dir()
        detected = str(found) if found is not None else str(self.setup.get("bepinex", {}).get("detected_fm_game_dir", "") or "").strip()
        if detected:
            self.le_fm_game.setText(detected)
            self._reprobe_live_paths()
        else:
            QMessageBox.information(
                self,
                "FM27 Folder Not Auto-Detected",
                "Could not automatically locate your Football Manager 27 install folder.\n\n"
                "Click Browse… and select the folder containing fm.exe (e.g. Steam\\steamapps\\common\\Football Manager 27).",
            )

    def _schedule_reprobe(self, _text: str = "") -> None:
        if self._bep_installing or not hasattr(self, "_reprobe_timer"):
            return
        self._reprobe_timer.start()

    def _reprobe_live_paths(self) -> None:
        """Re-probe BepInEx, plugin, speed tweaks, saves & views against the currently entered folder paths."""
        if hasattr(self, "_reprobe_timer"):
            self._reprobe_timer.stop()
        if self._bep_installing:
            return
        try:
            base_cfg = dict(getattr(self.state, "config", {}) or {})
            base_cfg["games_dir"] = self.le_games.text().strip()
            base_cfg["exports_dir"] = self.le_exports.text().strip() or DEFAULT_EXPORTS_REL
            base_cfg["fm_game_dir"] = self.le_fm_game.text().strip()
            base_cfg["bepinex_hotkey"] = self.le_hotkey.text().strip() or "F8"
            base_cfg["facepack_dir"] = self.le_facepack.text().strip()
            live_st = probe_setup_status(base_cfg, prefer_cfg_hotkey=True)
            self._sync_from_setup(live_st, preserve_keys={"games", "exports", "facepack", "fm_game", "hotkey"})
        except Exception:
            pass

    def _clear_facepack_dir(self) -> None:
        self.le_facepack.clear()
        self._reprobe_live_paths()

    def _browse_into(self, target: QLineEdit, title: str) -> None:
        raw = clean_path_text(target.text())
        start_path = resolve_app_path(raw) if raw else Path.home()
        start = str(start_path) if start_path.is_dir() else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, title, start)
        if chosen:
            target.setText(chosen)
            self._reprobe_live_paths()

    def _auto_install_uid_view(self) -> None:
        try:
            cfg_tmp = dict(self.state.config)
            g = self.le_games.text().strip()
            if g:
                cfg_tmp["games_dir"] = g
            dst = install_uid_view(cfg_tmp)
            self._mutated_setup = True
            self._reprobe_live_paths()
            QMessageBox.information(self, "View Installed", f"Placed 1-column UID view into:\n{dst}\n\nIn FM27, click Views → Import View to select it.")
        except Exception as exc:
            QMessageBox.warning(self, "Install Failed", str(exc))

    def _open_exports_folder(self) -> None:
        raw_exp = self.le_exports.text().strip() or str(self.setup.get("exports_dir", {}).get("resolved", DEFAULT_EXPORTS_REL))
        try:
            open_folder_in_os(resolve_app_path(raw_exp, DEFAULT_EXPORTS_REL))
        except Exception as exc:
            QMessageBox.warning(self, "Open Folder Failed", str(exc))

    def _open_views_bundle(self) -> None:
        try:
            VIEWS_DIR.mkdir(parents=True, exist_ok=True)
            open_folder_in_os(VIEWS_DIR)
        except Exception as exc:
            QMessageBox.warning(self, "Open Folder Failed", str(exc))

    def _copy_proton_launch_opt(self) -> None:
        opt = self.le_proton_cmd.text().strip() if hasattr(self, "le_proton_cmd") else 'WINEDLLOVERRIDES="winhttp=n,b" %command%'
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(opt)
        if hasattr(self, "le_proton_cmd"):
            self.le_proton_cmd.selectAll()
        if hasattr(self, "btn_copy_proton"):
            self.btn_copy_proton.setText("✓ Copied!")
        if hasattr(self, "lbl_linux_cmd_hint"):
            is_light = self.palette().window().color().lightness() > 140
            ok_col = "#15803d" if is_light else "#4ade80"
            self.lbl_linux_cmd_hint.setText("✓ Copied to clipboard! Paste into Steam → Football Manager 27 → Properties → General → Launch Options.")
            self.lbl_linux_cmd_hint.setStyleSheet(f"color: {ok_col}; font-weight: 700; background: transparent;")
        if hasattr(self, "_copy_reset_timer"):
            self._copy_reset_timer.start()

    def _reset_copy_proton_btn(self) -> None:
        if hasattr(self, "btn_copy_proton"):
            self.btn_copy_proton.setText("Copy Command")
        if hasattr(self, "lbl_linux_cmd_hint"):
            self.lbl_linux_cmd_hint.setText("Paste into Steam → Football Manager 27 → Properties → General → Launch Options.")
            self.lbl_linux_cmd_hint.setStyleSheet("")

    def _set_bep_busy(self, busy: bool, msg: str = "", pct: int = 0) -> None:
        self._bep_installing = bool(busy)
        self.btn_auto_bep.setEnabled(not busy)
        self.btn_write_cfg.setEnabled(not busy)
        self.btn_install_view.setEnabled(not busy)
        self.le_fm_game.setEnabled(not busy)
        self.le_hotkey.setEnabled(not busy)
        if hasattr(self, "btn_fm_browse"):
            self.btn_fm_browse.setEnabled(not busy)
        if hasattr(self, "btn_fm_detect"):
            self.btn_fm_detect.setEnabled(not busy)
        if busy:
            self.bep_progress.setValue(max(0, min(100, int(pct))))
            self.bep_progress.show()
            if msg:
                self.lbl_bep_progress.setObjectName("MutedLabel")
                self.lbl_bep_progress.setText(msg)
                self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
                self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
                self.lbl_bep_progress.show()
        else:
            self.bep_progress.hide()
        self._sync_footer_buttons()

    def _auto_install_bepinex(self) -> None:
        if self._bep_worker is not None:
            try:
                if self._bep_worker.isRunning():
                    return
            except RuntimeError:
                pass
            self._bep_worker = None

        prev_fm_txt = self.le_fm_game.text().strip()
        fm_raw = prev_fm_txt or str(self.setup.get("bepinex", {}).get("detected_fm_game_dir") or "").strip()
        if not fm_raw:
            chosen = QFileDialog.getExistingDirectory(
                self,
                "Select Football Manager 27 Install Folder (contains fm.exe)",
                str(Path.home()),
            )
            if not chosen:
                return
            fm_raw = chosen
        self.le_fm_game.setText(fm_raw)
        if fm_raw != prev_fm_txt:
            self._reprobe_live_paths()

        force_full = False
        fm_path = normalize_fm_game_dir(fm_raw) or resolve_app_path(fm_raw)
        if fm_path != resolve_app_path(fm_raw):
            fm_raw = str(fm_path)
            self.le_fm_game.setText(fm_raw)
            self._reprobe_live_paths()
        existing_core = has_bepinex_core(fm_path)
        existing_plugin = has_fmviewexporter_plugin(fm_path)
        if existing_core and existing_plugin:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("BepInEx & Plugin Already Installed")
            box.setText("BepInEx and FMViewExporter are already installed in your FM27 folder.")
            box.setInformativeText(
                "Choose 'Update Plugin & Config Only' to safely update FMViewExporter.dll + speed settings while keeping your existing BepInEx version and other mods untouched, "
                "or 'Full Reinstall' to replace the entire BepInEx bundle."
            )
            b_upd = box.addButton("Update Plugin && Config Only (Recommended)", QMessageBox.ButtonRole.AcceptRole)
            b_full = box.addButton("Full Reinstall (BepInEx + Plugin)", QMessageBox.ButtonRole.DestructiveRole)
            b_can = box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(b_upd)
            box.exec()
            clicked = box.clickedButton()
            if clicked is b_can or clicked is None:
                return
            force_full = clicked is b_full

        payload = {
            "fm_game_dir": fm_raw,
            "exports_dir": self.le_exports.text().strip(),
            "games_dir": self.le_games.text().strip(),
            "hotkey": self.le_hotkey.text().strip() or "F8",
            "force_full": force_full,
        }
        start_msg = (
            "Existing BepInEx detected — placing FMViewExporter.dll cleanly into BepInEx/plugins/…"
            if (existing_core and not force_full)
            else "Starting automatic BepInEx + FM View Exporter setup…"
        )
        self._set_bep_busy(True, start_msg, 2)
        w = _BepInExInstallWorker(self.state, payload)
        w.progressChanged.connect(self._on_bep_progress)
        w.finishedOk.connect(self._on_bep_install_done)
        w.failed.connect(self._on_bep_install_failed)
        _ACTIVE_SETUP_WORKERS.add(w)
        self._bep_worker = w
        w.start()

    def _on_bep_progress(self, msg: str, pct: int) -> None:
        self.bep_progress.setValue(max(0, min(100, int(pct))))
        self.lbl_bep_progress.setText(msg)
        self.lbl_bep_progress.show()

    def _on_bep_install_done(self, res: Any) -> None:
        self._detach_bep_worker()
        self._set_bep_busy(False)
        self._mutated_setup = True
        info = res if isinstance(res, dict) else {}
        if isinstance(info.get("setup"), dict):
            self._sync_from_setup(info["setup"], preserve_keys={"facepack"})
        else:
            self._sync_from_setup(self.state.setup_payload(), preserve_keys={"facepack"})

        ver = str(info.get("version") or "latest")
        n_files = int(info.get("files_extracted") or 0)
        sha_txt = " (SHA-256 verified)" if info.get("sha256_verified") else ""
        view_line = (
            f"\n• 1-Column UID View installed: {info.get('view_path')}"
            if info.get("view_installed")
            else "\n• Tip: Click 'Auto-Install View to FM27 Views Folder' below once your FM27 saves folder exists."
        )
        linux_line = (
            '\n\nLinux Steam Proton reminder:\nPaste WINEDLLOVERRIDES="winhttp=n,b" %command% into Steam → FM27 → Launch Options.'
            if info.get("needs_proton_override")
            else ""
        )
        self._bep_banner_is_auto = False
        self.lbl_bep_progress.setObjectName("PillOk")
        plugin_only = info.get("mode") == "plugin_only"
        if plugin_only:
            self.lbl_bep_progress.setText(
                f"✓ Existing BepInEx preserved — placed FM View Exporter {ver}{sha_txt} into BepInEx/plugins/ & wrote fast-scan config!"
            )
        else:
            self.lbl_bep_progress.setText(
                f"✓ Installed BepInEx + FM View Exporter {ver}{sha_txt} ({n_files} files) & wrote fast-scan config!"
            )
        self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
        self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
        self.lbl_bep_progress.show()
        if self._first_run:
            if not self._step2_done:
                self._complete_step2()
            else:
                self._sync_first_run_gate()
        mode_hdr = (
            f"Existing BepInEx installation preserved — FM View Exporter ({ver}){sha_txt} was placed cleanly into BepInEx/plugins/FMViewExporter/ without modifying your BepInEx core or other mods!"
            if plugin_only
            else f"BepInEx 6 + FM View Exporter ({ver}){sha_txt} has been automatically installed and configured!"
        )
        next_step_txt = (
            "Next step: Launch Football Manager 27, filter players in FM27's Player Database, select the 1-column Unique ID view, and press "
            if plugin_only
            else "Next step: Launch Football Manager 27 once (first launch initializes BepInEx in ~1–2 min). Then filter players in FM27's Player Database, select the 1-column Unique ID view, and press "
        )
        QMessageBox.information(
            self,
            "BepInEx Setup Complete",
            f"{mode_hdr}\n\n"
            f"• FM27 folder: {info.get('fm_game_dir', '')}\n"
            f"• Exporter config: {info.get('cfg_path', '')}\n"
            f"• Fast-scan tweaks applied: RowsPerStep = 400 (2× speed), Formats = CsvOnly, ScanColumns = false, FramesPerStep = 1, Export = {self.le_hotkey.text().strip() or 'F8'}"
            f"{view_line}\n\n"
            f"{next_step_txt}{self.le_hotkey.text().strip() or 'F8'}."
            f"{linux_line}",
        )

    def _on_bep_install_failed(self, err: str) -> None:
        self._detach_bep_worker()
        self._set_bep_busy(False)
        self._bep_banner_is_auto = False
        self.lbl_bep_progress.setObjectName("PillWarn")
        self.lbl_bep_progress.setText(f"Auto-Setup could not finish: {err.splitlines()[0] if err else 'Unknown error'}")
        self.lbl_bep_progress.style().unpolish(self.lbl_bep_progress)
        self.lbl_bep_progress.style().polish(self.lbl_bep_progress)
        self.lbl_bep_progress.show()
        QMessageBox.warning(self, "BepInEx Auto-Setup Failed", err)

    def _write_bepinex_cfg(self) -> None:
        try:
            res = self.state.write_bepinex_config({
                "fm_game_dir": self.le_fm_game.text().strip(),
                "exports_dir": self.le_exports.text().strip(),
                "hotkey": self.le_hotkey.text().strip() or "F8",
            })
            self._mutated_setup = True
            self._sync_from_setup(res["setup"], preserve_keys={"games", "facepack"})
            self._reprobe_live_paths()
            if self._first_run:
                if not self._step2_done and bool(self.setup.get("bepinex", {}).get("fully_ready")):
                    self._complete_step2()
                else:
                    self._sync_first_run_gate()
            QMessageBox.information(
                self,
                "BepInEx Fast-Scan Config Written",
                f"Saved speed-tuned exporter config to:\n{res['cfg_path']}\n\n"
                "Applied: OutputFolder → this FMPY27 folder's exports, RowsPerStep = 400 (2× speed), "
                "Formats = CsvOnly, ScanColumns = false, FramesPerStep = 1.",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Write Config Failed", str(exc))

    def _open_fm_folder(self) -> None:
        raw = clean_path_text(self.le_fm_game.text())
        if not raw:
            QMessageBox.information(self, "FM27 Folder", "Select or auto-detect your FM27 folder first.")
            return
        p = normalize_fm_game_dir(raw) or resolve_app_path(raw)
        if p.is_dir():
            open_folder_in_os(p)
        else:
            QMessageBox.warning(self, "Folder Not Found", f"Folder does not exist:\n{p}")

    def _save_paths(self) -> None:
        if self._is_close_locked():
            self._nudge_lock_banner()
            return
        if not self._confirm_bepinex_skip_if_needed():
            return
        try:
            self._skipped_silent = False
            res = self.state.save_setup_config({
                "games_dir": self.le_games.text().strip(),
                "exports_dir": self.le_exports.text().strip(),
                "fm_game_dir": self.le_fm_game.text().strip(),
                "bepinex_hotkey": self.le_hotkey.text().strip() or "F8",
                "facepack_dir": self.le_facepack.text().strip(),
                "initialized": True,
                "auto_install_view": True,
            })
            self._init_persisted = True
            self.setupSaved.emit(res["state"])
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))


# ─────────────────────────────────────────────────────────────────────
# 6. Manual Updates Dialog (GitHub App Updater + PyPI Runtime Libraries)
# ─────────────────────────────────────────────────────────────────────
_ACTIVE_UPDATE_WORKERS: set["_UpdateTaskWorker"] = set()


class _UpdateTaskWorker(QThread):
    finishedOk = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, task: str, fn: Any) -> None:
        super().__init__(None)
        self._task = task
        self._fn = fn
        self.finished.connect(self._on_thread_finished)

    def run(self) -> None:
        fn = self._fn
        self._fn = None
        if fn is None:
            return
        try:
            res = fn()
            self.finishedOk.emit(self._task, res)
        except Exception as exc:
            self.failed.emit(self._task, str(exc))

    def _on_thread_finished(self) -> None:
        _ACTIVE_UPDATE_WORKERS.discard(self)
        self._fn = None
        self.deleteLater()


class UpdatesDialog(QDialog):
    restartRequested = Signal(bool)                # sync_requirements
    libraryUpgradeRestartRequested = Signal(list)  # list of package names (Windows DLL-safe upgrade)

    def __init__(self, state: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Updates — FMPY27 & Runtime Libraries")
        self.resize(600, 460)
        self.state = state
        self._worker: _UpdateTaskWorker | None = None
        self._release_url = ""
        self._sync_reqs_on_restart = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        # ── Card 1: FMPY27 (GitHub) ──
        app_card = QFrame(self)
        app_card.setObjectName("Card")
        al = QVBoxLayout(app_card)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(6)

        app_hdr = QHBoxLayout()
        app_title = QLabel("FMPY27 (GitHub)", app_card)
        app_title.setObjectName("CardTitle")
        self.lbl_app_pill = QLabel("Checking…", app_card)
        self.lbl_app_pill.setObjectName("Pill")
        app_hdr.addWidget(app_title)
        app_hdr.addStretch(1)
        app_hdr.addWidget(self.lbl_app_pill)
        al.addLayout(app_hdr)

        self.lbl_app = QLabel("", app_card)
        self.lbl_app.setWordWrap(True)
        al.addWidget(self.lbl_app)

        self.lbl_notes = QLabel("", app_card)
        self.lbl_notes.setObjectName("MutedLabel")
        self.lbl_notes.setWordWrap(True)
        self.lbl_notes.hide()
        al.addWidget(self.lbl_notes)

        app_btns = QHBoxLayout()
        app_btns.setSpacing(8)
        self.btn_install_app = QPushButton("Install App Update", app_card)
        self.btn_install_app.setProperty("variant", "primary")
        self.btn_install_app.clicked.connect(self._install_app_update)
        self.btn_restart = QPushButton("Restart Now to Apply", app_card)
        self.btn_restart.setProperty("variant", "primary")
        self.btn_restart.clicked.connect(self._trigger_restart)
        self.btn_release = QPushButton("Open GitHub", app_card)
        self.btn_release.clicked.connect(self._open_release)
        app_btns.addWidget(self.btn_install_app)
        app_btns.addWidget(self.btn_restart)
        app_btns.addStretch(1)
        app_btns.addWidget(self.btn_release)
        al.addLayout(app_btns)
        lay.addWidget(app_card)

        # ── Card 2: Runtime Libraries (PyPI) ──
        lib_card = QFrame(self)
        lib_card.setObjectName("Card")
        ll = QVBoxLayout(lib_card)
        ll.setContentsMargins(12, 10, 12, 10)
        ll.setSpacing(6)

        lib_hdr = QHBoxLayout()
        lib_title = QLabel("Python Runtime Libraries (PyPI)", lib_card)
        lib_title.setObjectName("CardTitle")
        self.lbl_lib_pill = QLabel("", lib_card)
        self.lbl_lib_pill.setObjectName("Pill")
        lib_hdr.addWidget(lib_title)
        lib_hdr.addStretch(1)
        lib_hdr.addWidget(self.lbl_lib_pill)
        ll.addLayout(lib_hdr)

        self.lib_list = ClickCheckListWidget(lib_card)
        self.lib_list.setMinimumHeight(96)
        ll.addWidget(self.lib_list, 1)

        lib_btns = QHBoxLayout()
        self.btn_upg = QPushButton("Upgrade Selected Libraries", lib_card)
        self.btn_upg.clicked.connect(self._upgrade_selected)
        lib_btns.addWidget(self.btn_upg)
        lib_btns.addStretch(1)
        ll.addLayout(lib_btns)
        lay.addWidget(lib_card, 1)

        # ── Save Parser Compatibility ──
        parser_card = QFrame(self)
        parser_card.setObjectName("Card")
        pl = QHBoxLayout(parser_card)
        pl.setContentsMargins(10, 7, 10, 7)
        self.lbl_parser_compat = QLabel("Save Parser: Checking compatibility…", parser_card)
        self.lbl_parser_compat.setWordWrap(True)
        self.lbl_parser_pill = QLabel("", parser_card)
        self.lbl_parser_pill.setObjectName("Pill")
        pl.addWidget(self.lbl_parser_compat, 1)
        pl.addWidget(self.lbl_parser_pill)
        lay.addWidget(parser_card)

        # ── Status + Footer ──
        self.lbl_status = QLabel("", self)
        self.lbl_status.setObjectName("MutedLabel")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        foot = QHBoxLayout()
        self.btn_chk = QPushButton("Check Now", self)
        self.btn_close = QPushButton("Close", self)
        self.btn_chk.clicked.connect(self._check_now)
        self.btn_close.clicked.connect(self.accept)
        foot.addWidget(self.btn_chk)
        foot.addStretch(1)
        foot.addWidget(self.btn_close)
        lay.addLayout(foot)

        cur_st = self.state.updates_status()
        self._render(cur_st)
        if not cur_st.get("checked") and not cur_st.get("checking"):
            self._check_now()

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self.btn_chk.setEnabled(not busy)
        self.btn_upg.setEnabled(not busy)
        self.btn_install_app.setEnabled(not busy and self.btn_install_app.isVisible())
        self.btn_restart.setEnabled(not busy)
        self.lbl_status.setText(msg)

    def _run_bg(self, task: str, busy_msg: str, fn: Any) -> None:
        if self._worker is not None:
            try:
                if self._worker.isRunning():
                    return
            except RuntimeError:
                pass
            self._worker = None
        self._set_busy(True, busy_msg)
        w = _UpdateTaskWorker(task, fn)
        w.finishedOk.connect(self._on_task_done)
        w.failed.connect(self._on_task_failed)
        _ACTIVE_UPDATE_WORKERS.add(w)
        self._worker = w
        w.start()

    def _detach_worker(self) -> None:
        w = self._worker
        self._worker = None
        if w is not None:
            try:
                w.finishedOk.disconnect(self._on_task_done)
            except (RuntimeError, TypeError):
                pass
            try:
                w.failed.disconnect(self._on_task_failed)
            except (RuntimeError, TypeError):
                pass

    def _on_task_done(self, task: str, res: Any) -> None:
        self._detach_worker()
        self._set_busy(False, "")
        if task == "check" and isinstance(res, dict):
            self._render(res)
            self.lbl_status.setText("Update check finished.")
        elif task == "install_app" and isinstance(res, dict):
            self._sync_reqs_on_restart = bool(res.get("requirements_changed") and not res.get("requirements_synced"))
            self._render(res.get("updates", self.state.updates_status()))
            new_v = res.get("new_version") or ""
            n_files = int(res.get("files_updated") or 0)
            self.lbl_status.setText(
                f"Installed FMPY27 v{new_v} cleanly ({n_files} files synced, your config & saves preserved). Restart to apply."
            )
            ans = QMessageBox.question(
                self,
                "App Update Installed",
                f"FMPY27 v{new_v} has been installed cleanly (your config, saves, and exports were preserved).\n\nRestart FMPY27 now to apply the update?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._trigger_restart()
        elif task == "upgrade_libs" and isinstance(res, dict):
            self._render(res.get("updates", self.state.updates_status()))
            self.lbl_status.setText("Library upgrade completed cleanly. Restart FMPY27 to apply.")
            ans = QMessageBox.question(
                self,
                "Libraries Upgraded",
                "Selected Python libraries were upgraded cleanly.\n\nRestart FMPY27 now to apply changes?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._trigger_restart()

    def _on_task_failed(self, task: str, err: str) -> None:
        self._detach_worker()
        self._set_busy(False, f"Error: {err}")
        title = "Update Failed" if task == "install_app" else ("Upgrade Failed" if task == "upgrade_libs" else "Check Failed")
        QMessageBox.warning(self, title, err)

    def _render(self, st: dict[str, Any]) -> None:
        app = st.get("app", {})
        cur_v = app.get("current_version", "1.0.0")
        lat_v = app.get("latest_version") or cur_v
        status = str(app.get("status") or "unchecked")
        avail = bool(app.get("update_available"))
        can_install = avail and bool(app.get("download_url"))
        self._release_url = str(app.get("release_url") or "")
        self._sync_reqs_on_restart = bool(st.get("requirements_changed", self._sync_reqs_on_restart))
        self.btn_release.setVisible(bool(self._release_url))
        self.btn_install_app.setVisible(can_install)
        self.btn_install_app.setEnabled(can_install)
        self.btn_restart.setVisible(bool(st.get("restart_recommended")))

        is_light = self.palette().window().color().lightness() > 140
        pill_ok_css = (
            "color: #15803d; border: 1px solid #16a34a; background-color: rgba(22, 163, 74, 0.12); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
            if is_light
            else "color: #4ade80; border: 1px solid #22c55e; background-color: rgba(34, 197, 94, 0.12); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
        )
        pill_warn_css = (
            "color: #b45309; border: 1px solid #d97706; background-color: rgba(217, 119, 6, 0.12); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
            if is_light
            else "color: #fbbf24; border: 1px solid #f59e0b; background-color: rgba(245, 158, 11, 0.14); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
        )
        pill_info_css = (
            "color: #1d4ed8; border: 1px solid #2563eb; background-color: rgba(37, 99, 235, 0.10); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
            if is_light
            else "color: #93c5fd; border: 1px solid #3b82f6; background-color: rgba(59, 130, 246, 0.12); "
            "font-weight: 700; border-radius: 10px; padding: 2px 9px;"
        )
        muted_col = "#475569" if is_light else "#94a3b8"

        cur_v_esc = _html.escape(cur_v)
        if st.get("checking"):
            self.lbl_app_pill.setText("Checking…")
            self.lbl_app_pill.setStyleSheet("")
            self.lbl_app.setText(f"<b>FMPY27 v{cur_v_esc}</b> — Checking GitHub…")
            self.lbl_notes.hide()
        elif avail:
            rel_name = _html.escape(str(app.get("release_name") or f"v{lat_v}"))
            self.lbl_app_pill.setText("Update Available")
            self.lbl_app_pill.setStyleSheet(pill_warn_css)
            self.lbl_app.setText(
                f"<b>New FMPY27 update available:</b> {rel_name} (installed: v{cur_v_esc})<br>"
                f"<span style='color:{muted_col};'>Updates app code cleanly from GitHub while keeping your config, profiles, saves, and exports intact.</span>"
            )
            notes = str(app.get("release_notes") or "").strip()
            if notes:
                short_notes = notes if len(notes) <= 360 else notes[:360].rstrip() + "…"
                self.lbl_notes.setText(f"Notes: {short_notes}")
                self.lbl_notes.show()
            else:
                self.lbl_notes.hide()
        elif status in ("offline", "error", "not_published", "placeholder"):
            self.lbl_app_pill.setText("Offline" if status == "offline" else ("Not Published" if status == "not_published" else "Info"))
            self.lbl_app_pill.setStyleSheet("")
            msg_esc = _html.escape(str(app.get("message") or status))
            self.lbl_app.setText(f"<b>FMPY27 v{cur_v_esc}</b> — {msg_esc}")
            self.lbl_notes.hide()
        else:
            self.lbl_app_pill.setText("Up to date")
            self.lbl_app_pill.setStyleSheet(pill_ok_css)
            self.lbl_app.setText(f"<b>FMPY27 v{cur_v_esc}</b> — Up to date.")
            self.lbl_notes.hide()

        self.lib_list.clear()
        lib_updates = 0
        for lib in st.get("libraries", []):
            name = str(lib.get("name") or "")
            inst = str(lib.get("installed") or "not installed")
            lat = str(lib.get("latest") or "")
            has_u = bool(lib.get("update_available"))
            if has_u:
                lib_updates += 1
                label = f"{name}   {inst} → {lat}   [Update Available]"
            elif lat:
                label = f"{name}   {inst}   [Up to date]"
            else:
                label = f"{name}   {inst}   [{lib.get('message') or lib.get('status') or 'Unchecked'}]"
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if has_u else Qt.CheckState.Unchecked)
            it.setToolTip(str(lib.get("message") or ""))
            self.lib_list.addItem(it)

        if lib_updates:
            self.lbl_lib_pill.setText(f"{lib_updates} Update{'s' if lib_updates > 1 else ''}")
            self.lbl_lib_pill.setStyleSheet(pill_warn_css)
            self.btn_upg.setProperty("variant", "primary")
        else:
            self.lbl_lib_pill.setText("Up to date" if st.get("checked") else "Checking…")
            self.lbl_lib_pill.setStyleSheet(pill_ok_css if st.get("checked") else "")
            self.btn_upg.setProperty("variant", "")
        self.btn_upg.style().unpolish(self.btn_upg)
        self.btn_upg.style().polish(self.btn_upg)

        sp = st.get("save_parser") if isinstance(st.get("save_parser"), dict) else {}
        if sp:
            eff = str(sp.get("effective_mode") or "rust").lower()
            req = str(sp.get("configured_mode") or eff).lower()
            compat_ok = bool(sp.get("compatible", False))
            auto_sw = bool(sp.get("auto_switched", False))
            reason = _html.escape(str(sp.get("reason") or "").strip())
            fm_ver = _html.escape(str(sp.get("fmsave_version") or ""))
            core_ver = _html.escape(str(sp.get("rust_core_version") or ""))
            ver_txt = f" (core v{core_ver}" + (f", fmsave {fm_ver})" if fm_ver else ")") if core_ver else ""
            if eff == "rust" and compat_ok:
                self.lbl_parser_pill.setText("Rust Multi-Core")
                self.lbl_parser_pill.setStyleSheet(pill_ok_css)
                self.lbl_parser_compat.setText(f"<b>Save Parser:</b> Rust Multi-Core Native active{ver_txt}.")
            elif auto_sw:
                self.lbl_parser_pill.setText("Auto-Fallback: Python")
                self.lbl_parser_pill.setStyleSheet(pill_warn_css)
                msg = f" — {reason}" if reason else ""
                self.lbl_parser_compat.setText(
                    f"<b>Save Parser:</b> Auto-switched to Python fmsave compatibility mode{ver_txt}{msg}."
                )
            elif req == "python":
                self.lbl_parser_pill.setText("Python (Manual)")
                self.lbl_parser_pill.setStyleSheet(pill_info_css)
                hint = (
                    " Rust native core is compatible and available in Settings."
                    if compat_ok
                    else (f" ({reason})" if reason else "")
                )
                self.lbl_parser_compat.setText(f"<b>Save Parser:</b> Python fmsave mode selected manually.{hint}")
            else:
                self.lbl_parser_pill.setText("Python Fallback")
                self.lbl_parser_pill.setStyleSheet(pill_warn_css)
                msg = f" — {reason}" if reason else ""
                self.lbl_parser_compat.setText(f"<b>Save Parser:</b> Using Python fmsave{msg}.")

    def _open_release(self) -> None:
        if self._release_url:
            QDesktopServices.openUrl(QUrl(self._release_url))

    def _check_now(self) -> None:
        self._run_bg("check", "Checking GitHub & PyPI for updates…", self.state.check_updates_now)

    def _install_app_update(self) -> None:
        ans = QMessageBox.question(
            self,
            "Install FMPY27 Update",
            "Download and install the latest FMPY27 update from GitHub?\n\n"
            "Your config, custom profiles, quick filters, saves, and exports will NOT be touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._run_bg(
            "install_app",
            "Downloading & installing update from GitHub (zero temp leftovers)…",
            self.state.install_app_update,
        )

    def _upgrade_selected(self) -> None:
        pkgs = []
        for i in range(self.lib_list.count()):
            it = self.lib_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                pkgs.append(str(it.data(Qt.ItemDataRole.UserRole)))
        if not pkgs:
            QMessageBox.information(self, "Nothing Selected", "Check at least one library to upgrade.")
            return
        if os.name == "nt":
            # On Windows, loaded Qt6 / fmsave DLLs cannot be overwritten in-process; hand off cleanly to post-exit pip + relaunch!
            ans = QMessageBox.question(
                self,
                "Upgrade & Relaunch",
                f"Upgrade {', '.join(pkgs)} cleanly?\n\n"
                "FMPY27 will briefly close so Windows can safely replace loaded library files, "
                "then automatically reopen as soon as the upgrade completes.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self.libraryUpgradeRestartRequested.emit(pkgs)
            self.accept()
            return
        self._run_bg(
            "upgrade_libs",
            f"Upgrading {', '.join(pkgs)} via pip --no-cache-dir…",
            lambda: self.state.upgrade_libraries(pkgs),
        )

    def _trigger_restart(self) -> None:
        self.restartRequested.emit(self._sync_reqs_on_restart)
        self.accept()

    def done(self, r: int) -> None:
        self._detach_worker()
        super().done(r)

    def closeEvent(self, event: Any) -> None:
        self._detach_worker()
        super().closeEvent(event)


# ─────────────────────────────────────────────────────────────────────
# 7. Report Bug Dialog (Direct GitHub Issue via Cloudflare Worker + Offline Fallback)
# ─────────────────────────────────────────────────────────────────────
_ACTIVE_BUG_WORKERS: set[QThread] = set()


class _BugSubmitWorker(QThread):
    finishedOk = Signal(object)
    finishedErr = Signal(str)

    def __init__(self, state: Any, payload: dict[str, Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._payload = payload

    def run(self) -> None:
        try:
            if self._state is not None and hasattr(self._state, "submit_bug_report"):
                res = self._state.submit_bug_report(**self._payload)
            else:
                res = _bug_stats.submit_bug_report(**self._payload)
            self.finishedOk.emit(res)
        except Exception as exc:
            self.finishedErr.emit(str(exc))


class ReportBugDialog(QDialog):
    """Proper in-app bug reporter submitting sanitized reports via Cloudflare Worker -> GitHub Issues."""

    def __init__(
        self,
        state: Any,
        status_payload: dict[str, Any] | None = None,
        *,
        zoom_pct: int = 100,
        prefill_category: str = "",
        prefill_title: str = "",
        prefill_description: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Report a Bug — FMPY27")
        screen = parent.screen() if parent is not None else None
        if screen is not None:
            av = screen.availableGeometry()
            self.resize(min(680, av.width() - 48), min(640, av.height() - 56))
        else:
            self.resize(660, 620)
        self.setMinimumSize(520, 480)

        self.state = state
        self._status = status_payload if isinstance(status_payload, dict) else {}
        self._zoom_pct = int(zoom_pct)
        self._worker: _BugSubmitWorker | None = None
        self._created_url: str = ""
        self._diag_full: dict[str, Any] = _bug_stats.collect_diagnostics(
            self.state, self._status, zoom_pct=self._zoom_pct, include_errors=True
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        title_lbl = QLabel("Report a Bug", self)
        title_lbl.setObjectName("BrandTitle")
        sub_lbl = QLabel(
            "Submits a bug report directly to the FMPY27 issue tracker — no GitHub account required.",
            self,
        )
        sub_lbl.setObjectName("MutedLabel")
        sub_lbl.setWordWrap(True)
        root.addWidget(title_lbl)
        root.addWidget(sub_lbl)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(scroll)
        blay = QVBoxLayout(body)
        blay.setContentsMargins(0, 2, 6, 4)
        blay.setSpacing(10)

        # Category + Title row
        top_grid = QGridLayout()
        top_grid.setHorizontalSpacing(10)
        top_grid.setVerticalSpacing(6)
        lbl_cat = QLabel("Category:", body)
        lbl_cat.setObjectName("MutedLabel")
        self.cb_category = QComboBox(body)
        for cat in _bug_stats.BUG_CATEGORIES:
            self.cb_category.addItem(cat, cat)
        if prefill_category:
            idx = self.cb_category.findData(prefill_category)
            if idx >= 0:
                self.cb_category.setCurrentIndex(idx)

        lbl_title = QLabel("Summary *:", body)
        lbl_title.setObjectName("MutedLabel")
        self.le_title = QLineEdit(body)
        self.le_title.setMaxLength(140)
        self.le_title.setPlaceholderText("Short summary (e.g. 'Drawer shows wrong position badge for AML')")
        if prefill_title:
            self.le_title.setText(prefill_title[:140])

        top_grid.addWidget(lbl_cat, 0, 0)
        top_grid.addWidget(self.cb_category, 0, 1)
        top_grid.addWidget(lbl_title, 1, 0)
        top_grid.addWidget(self.le_title, 1, 1)
        top_grid.setColumnStretch(1, 1)
        blay.addLayout(top_grid)

        # Description
        lbl_desc = QLabel("What happened? *:", body)
        lbl_desc.setObjectName("MutedLabel")
        self.te_desc = QPlainTextEdit(body)
        self.te_desc.setPlaceholderText("Describe the issue clearly — what were you doing and what went wrong?")
        self.te_desc.setMinimumHeight(92)
        if prefill_description:
            self.te_desc.setPlainText(prefill_description)
        blay.addWidget(lbl_desc)
        blay.addWidget(self.te_desc)

        # Steps to reproduce
        lbl_steps = QLabel("Steps to reproduce (optional):", body)
        lbl_steps.setObjectName("MutedLabel")
        self.te_steps = QPlainTextEdit(body)
        self.te_steps.setPlaceholderText("1. Load save…\n2. Open…\n3. Click…")
        self.te_steps.setMinimumHeight(64)
        self.te_steps.setMaximumHeight(110)
        blay.addWidget(lbl_steps)
        blay.addWidget(self.te_steps)

        # Expected + Contact
        opt_grid = QGridLayout()
        opt_grid.setHorizontalSpacing(10)
        opt_grid.setVerticalSpacing(6)
        lbl_exp = QLabel("Expected:", body)
        lbl_exp.setObjectName("MutedLabel")
        self.le_expected = QLineEdit(body)
        self.le_expected.setMaxLength(400)
        self.le_expected.setPlaceholderText("Optional — what should have happened instead?")

        lbl_contact = QLabel("Contact:", body)
        lbl_contact.setObjectName("MutedLabel")
        self.le_contact = QLineEdit(body)
        self.le_contact.setMaxLength(120)
        self.le_contact.setPlaceholderText("Optional — GitHub @handle, Discord, or email for follow-up")

        opt_grid.addWidget(lbl_exp, 0, 0)
        opt_grid.addWidget(self.le_expected, 0, 1)
        opt_grid.addWidget(lbl_contact, 1, 0)
        opt_grid.addWidget(self.le_contact, 1, 1)
        opt_grid.setColumnStretch(1, 1)
        blay.addLayout(opt_grid)

        # Safe Diagnostics card
        dcard = QFrame(body)
        dcard.setObjectName("Card")
        dlay = QVBoxLayout(dcard)
        dlay.setContentsMargins(12, 10, 12, 10)
        dlay.setSpacing(6)

        dhdr = QHBoxLayout()
        self.chk_diag = QCheckBox("Attach sanitized app & system diagnostics (no paths, usernames, or save names)", dcard)
        self.chk_diag.setChecked(True)
        self.chk_diag.toggled.connect(self._sync_diag_preview)
        self.btn_toggle_prev = QPushButton("Preview ▾", dcard)
        self.btn_toggle_prev.setCheckable(True)
        self.btn_toggle_prev.toggled.connect(self._toggle_preview)
        dhdr.addWidget(self.chk_diag, 1)
        dhdr.addWidget(self.btn_toggle_prev)
        dlay.addLayout(dhdr)

        has_errs = bool(str(self._diag_full.get("recent_errors") or "").strip())
        err_lbl = (
            "Include recent in-app error tracebacks (captured automatically, paths scrubbed)"
            if has_errs
            else "Include recent in-app error tracebacks (none recorded this session)"
        )
        self.chk_errs = QCheckBox(err_lbl, dcard)
        self.chk_errs.setChecked(has_errs)
        self.chk_errs.setEnabled(has_errs)
        self.chk_errs.toggled.connect(self._sync_diag_preview)
        dlay.addWidget(self.chk_errs)

        self.te_diag_preview = QPlainTextEdit(dcard)
        self.te_diag_preview.setReadOnly(True)
        self.te_diag_preview.setMinimumHeight(96)
        self.te_diag_preview.setMaximumHeight(150)
        self.te_diag_preview.hide()
        dlay.addWidget(self.te_diag_preview)

        blay.addWidget(dcard)
        blay.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # Status / Result strip
        self.status_card = QFrame(self)
        self.status_card.setObjectName("Card")
        slay = QHBoxLayout(self.status_card)
        slay.setContentsMargins(12, 8, 12, 8)
        slay.setSpacing(8)
        self.lbl_status = QLabel("", self.status_card)
        self.lbl_status.setWordWrap(True)
        self.btn_open_issue = QPushButton("Open Issue in Browser", self.status_card)
        self.btn_open_issue.setProperty("variant", "primary")
        self.btn_open_issue.clicked.connect(self._open_created_issue)
        self.btn_open_issue.hide()
        slay.addWidget(self.lbl_status, 1)
        slay.addWidget(self.btn_open_issue)
        self.status_card.hide()
        root.addWidget(self.status_card)

        # Footer action bar
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.btn_copy = QPushButton("Copy Markdown", self)
        self.btn_copy.setToolTip("Copy the formatted bug report and diagnostics to your clipboard")
        self.btn_copy.clicked.connect(self._copy_markdown)
        self.btn_gh_fallback = QPushButton("Open on GitHub", self)
        self.btn_gh_fallback.setToolTip("Open a pre-filled GitHub New Issue form in your browser")
        self.btn_gh_fallback.clicked.connect(self._open_github_fallback)

        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_submit = QPushButton("Submit Bug Report", self)
        self.btn_submit.setProperty("variant", "primary")
        self.btn_submit.clicked.connect(self._submit)

        foot.addWidget(self.btn_copy)
        foot.addWidget(self.btn_gh_fallback)
        foot.addStretch(1)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_submit)
        root.addLayout(foot)

        self._sync_diag_preview()
        self.le_title.setFocus()

    def _active_diagnostics(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.chk_diag.isChecked():
            for k, v in self._diag_full.items():
                if k != "recent_errors":
                    out[k] = v
        if self.chk_errs.isChecked() and self._diag_full.get("recent_errors"):
            out["recent_errors"] = self._diag_full["recent_errors"]
        return out

    def _sync_diag_preview(self) -> None:
        diag = self._active_diagnostics()
        if not diag:
            self.te_diag_preview.setPlainText("(No diagnostics attached)")
            return
        lines = [f"{k}: {v}" for k, v in diag.items() if k != "recent_errors" and v not in (None, "")]
        if diag.get("recent_errors"):
            lines.append("")
            lines.append("--- Recent In-App Errors ---")
            lines.append(str(diag["recent_errors"]))
        self.te_diag_preview.setPlainText("\n".join(lines))

    def _toggle_preview(self, checked: bool) -> None:
        self.te_diag_preview.setVisible(bool(checked))
        self.btn_toggle_prev.setText("Hide Preview ▴" if checked else "Preview ▾")

    def _build_payload(self) -> dict[str, Any]:
        return {
            "category": str(self.cb_category.currentData() or "Other"),
            "title": self.le_title.text().strip(),
            "description": self.te_desc.toPlainText().strip(),
            "steps": self.te_steps.toPlainText().strip(),
            "expected": self.le_expected.text().strip(),
            "contact": self.le_contact.text().strip(),
            "diagnostics": self._active_diagnostics(),
        }

    def _show_status(self, text: str, *, kind: str = "info", issue_url: str = "") -> None:
        self._created_url = issue_url
        self.lbl_status.setText(text)
        is_light = self.palette().window().color().lightness() > 140
        if kind == "ok":
            fg = "#15803d" if is_light else "#4ade80"
        elif kind == "err":
            fg = "#dc2626" if is_light else "#f87171"
        else:
            fg = "#1d4ed8" if is_light else "#93c5fd"
        self.lbl_status.setStyleSheet(f"color: {fg}; font-weight: 600;")
        self.btn_open_issue.setVisible(bool(issue_url))
        self.status_card.show()

    def _copy_markdown(self) -> None:
        p = self._build_payload()
        md = _bug_stats.format_bug_report_markdown(**p)
        QGuiApplication.clipboard().setText(md)
        self._show_status("Copied formatted bug report to clipboard.", kind="info")

    def _open_github_fallback(self) -> None:
        p = self._build_payload()
        url = _bug_stats.build_github_fallback_url(**p)
        QDesktopServices.openUrl(QUrl(url))

    def _open_created_issue(self) -> None:
        if self._created_url:
            QDesktopServices.openUrl(QUrl(self._created_url))

    def _set_busy(self, busy: bool) -> None:
        for w in (
            self.cb_category, self.le_title, self.te_desc, self.te_steps,
            self.le_expected, self.le_contact, self.chk_diag, self.btn_submit,
        ):
            w.setEnabled(not busy)
        if not busy:
            self.chk_errs.setEnabled(bool(str(self._diag_full.get("recent_errors") or "").strip()))
        else:
            self.chk_errs.setEnabled(False)
        self.btn_submit.setText("Submitting…" if busy else "Submit Bug Report")

    def _submit(self) -> None:
        payload = self._build_payload()
        if len(payload["title"]) < 4:
            self._show_status("Please enter a short summary (at least 4 characters).", kind="err")
            self.le_title.setFocus()
            return
        if len(payload["description"]) < 10:
            self._show_status("Please describe what happened (at least 10 characters).", kind="err")
            self.te_desc.setFocus()
            return

        self._set_busy(True)
        self._show_status("Sending bug report…", kind="info")
        self._detach_worker()
        w = _BugSubmitWorker(self.state, payload)
        w.finishedOk.connect(self._on_submit_ok)
        w.finishedErr.connect(self._on_submit_err)
        w.finished.connect(lambda _w=w: (_ACTIVE_BUG_WORKERS.discard(_w), _w.deleteLater()))
        _ACTIVE_BUG_WORKERS.add(w)
        self._worker = w
        w.start()

    def _on_submit_ok(self, res: dict[str, Any]) -> None:
        self._worker = None
        num = int(res.get("issue_number") or 0)
        url = str(res.get("issue_url") or "")
        msg = f"Thank you! Bug report submitted as GitHub Issue #{num}." if num else "Thank you! Bug report submitted."
        self._show_status(msg, kind="ok", issue_url=url)
        self.btn_submit.setText("Submitted")
        self.btn_submit.setEnabled(False)
        self.btn_cancel.setText("Close")

    def _on_submit_err(self, err: str) -> None:
        self._worker = None
        self._set_busy(False)
        self._show_status(
            f"Could not submit automatically: {err} — you can click 'Open on GitHub' or 'Copy Markdown' below.",
            kind="err",
        )

    def _detach_worker(self) -> None:
        w = self._worker
        self._worker = None
        if w is not None:
            try:
                w.finishedOk.disconnect(self._on_submit_ok)
            except (RuntimeError, TypeError):
                pass
            try:
                w.finishedErr.disconnect(self._on_submit_err)
            except (RuntimeError, TypeError):
                pass

    def done(self, r: int) -> None:
        self._detach_worker()
        super().done(r)

    def closeEvent(self, event: Any) -> None:
        self._detach_worker()
        super().closeEvent(event)


