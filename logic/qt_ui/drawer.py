# language: Python 3.11+, file: logic/qt_ui/drawer.py, target: Zero-allocation persistent-widget native Qt6 Player Detail Drawer (0 widgets/HWNDs created on player open/close, 0 memory leak)
from __future__ import annotations

import html as _html
import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QEnterEvent, QFont, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import analyze as core_analyze
from dwrs import familiarity_degree_info
from qt_ui.columns import (
    ATTR_GROUPS_GK,
    ATTR_GROUPS_OUTFIELD,
    HIDDEN_NAME_TO_KEY,
    format_height,
    format_tooltip_html,
)
from qt_ui.dialogs import PITCH_POSITIONS, _familiarity_color_for_theme
from qt_ui.theme import ability_color, flag_strip_pixmap, masked_stat_color, score_color, stat_color


def _hex(col: QColor) -> str:
    return col.name()


class _SpeedScrollArea(QScrollArea):
    """QScrollArea with configurable smooth scroll speed multiplier (25%–400%, default 100%)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scroll_speed_pct: int = 100
        self._wheel_rem_y: float = 0.0

    def set_scroll_speed(self, pct: int) -> None:
        self._scroll_speed_pct = max(25, min(400, int(pct)))
        self._wheel_rem_y = 0.0

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        scale = self._scroll_speed_pct / 100.0
        pdelta = event.pixelDelta()
        adelta = event.angleDelta()
        if not pdelta.isNull():
            dy = float(pdelta.y()) * scale
        else:
            lines = max(1, QApplication.wheelScrollLines())
            notch_px = float(lines * 24)
            dy = (float(adelta.y()) / 120.0) * notch_px * scale
        if dy != 0.0:
            vsb = self.verticalScrollBar()
            if vsb is not None and vsb.maximum() > vsb.minimum():
                total_y = self._wheel_rem_y + dy
                step_y = int(total_y)
                self._wheel_rem_y = total_y - step_y
                if step_y != 0:
                    vsb.setValue(max(vsb.minimum(), min(vsb.maximum(), vsb.value() - step_y)))
            event.accept()
            return
        super().wheelEvent(event)


class _WagePeriodPopup(QFrame):
    """Single reusable floating hover menu letting the user pick Yearly / Monthly / Weekly wage display."""

    periodChosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(5)
        self._btns: dict[str, QPushButton] = {}
        for key, lbl in (("yearly", "Yearly"), ("monthly", "Monthly"), ("weekly", "Weekly")):
            b = QPushButton(lbl, self)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self._pick(k))
            self._btns[key] = b
            lay.addWidget(b)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(260)
        self.hide_timer.timeout.connect(self.hide)

    def configure(self, palette: dict[str, Any], active_period: str) -> None:
        bg = palette.get("panel", "#0b0e14")
        line = palette.get("accent", "#60a5fa")
        self.setStyleSheet(
            f"_WagePeriodPopup {{ background-color: {bg}; border: 1px solid {line}; border-radius: 7px; }}"
        )
        for key, b in self._btns.items():
            b.setChecked(key == active_period)

    def _pick(self, key: str) -> None:
        self.hide_timer.stop()
        self.hide()
        self.periodChosen.emit(key)

    def enterEvent(self, event: QEnterEvent) -> None:
        self.hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.hide_timer.start()
        super().leaveEvent(event)


class _WageHoverLabel(QLabel):
    """Reusable hoverable/clickable Wage label with ONE lazily created popup (zero HWND churn)."""

    periodChosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Hover or click to switch between Yearly, Monthly, or Weekly wage")
        self._palette: dict[str, Any] = {}
        self._active_period: str = "yearly"
        self._popup: _WagePeriodPopup | None = None

    def set_popup_context(self, palette: dict[str, Any], active_period: str) -> None:
        self._palette = palette
        self._active_period = active_period
        if self._popup is not None:
            self._popup.configure(palette, active_period)

    def hide_popup(self) -> None:
        if self._popup is not None:
            self._popup.hide_timer.stop()
            self._popup.hide()

    def _show_popup(self) -> None:
        if self._popup is None:
            self._popup = _WagePeriodPopup(self)
            self._popup.periodChosen.connect(self.periodChosen.emit)
        self._popup.configure(self._palette, self._active_period)
        self._popup.hide_timer.stop()
        self._popup.adjustSize()
        pos = self.mapToGlobal(QPoint(0, self.height() + 3))
        scr = QApplication.screenAt(pos) or self.screen()
        if scr is not None:
            av = scr.availableGeometry()
            pw = self._popup.width()
            ph = self._popup.height()
            x = max(av.left() + 4, min(pos.x(), av.right() - pw - 4))
            y = pos.y()
            if y + ph > av.bottom() - 4:
                y = max(av.top() + 4, self.mapToGlobal(QPoint(0, 0)).y() - ph - 3)
            pos = QPoint(x, y)
        self._popup.move(pos)
        self._popup.show()
        self._popup.raise_()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._show_popup()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._popup is not None:
            self._popup.hide_timer.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._show_popup()
            event.accept()
            return
        super().mousePressEvent(event)


class _FootPillWidget(QFrame):
    """Persistent reusable Foot L/R pill styled identically to the L Foot / R Foot table columns."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FootPill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(3)
        lay.addStretch(1)

        self._lbl_foot = QLabel("Foot", self)
        self._lbl_l = QLabel("L", self)
        self._val_l = QLabel("—", self)
        self._lbl_sep = QLabel("/", self)
        self._lbl_r = QLabel("R", self)
        self._val_r = QLabel("—", self)

        lay.addWidget(self._lbl_foot)
        lay.addSpacing(2)
        lay.addWidget(self._lbl_l)
        lay.addWidget(self._val_l)
        lay.addWidget(self._lbl_sep)
        lay.addWidget(self._lbl_r)
        lay.addWidget(self._val_r)
        lay.addStretch(1)

        self._last_frame_css = ""
        self._last_muted_css = ""
        self._last_l_css = ""
        self._last_r_css = ""

    def update_values(self, lf: Any, rf: Any, pal: dict[str, Any], zoom_pct: int) -> None:
        is_light = pal.get("key") == "daylight"
        scale = max(0.75, min(1.8, zoom_pct / 100.0))
        pill_px = max(9, max(12, round(pal.get("font_pt", 10) * 1.24 * scale)) - 1)
        muted = pal.get("muted", "#96a4b8")
        stat20_bg = "rgba(21, 128, 61, 28)" if is_light else "rgba(46, 212, 77, 36)"
        stat20_fg = "#15803d" if is_light else "#2ed44d"

        frame_css = (
            f"QFrame#FootPill {{ background-color: {pal.get('panel2', '#070a0f')}; "
            f"border: 1px solid {pal.get('line', '#1f2937')}; border-radius: 10px; }}"
        )
        if frame_css != self._last_frame_css:
            self._last_frame_css = frame_css
            self.setStyleSheet(frame_css)

        muted_css = f"color: {muted}; font-size: {pill_px}px; border: none; background: transparent;"
        if muted_css != self._last_muted_css:
            self._last_muted_css = muted_css
            for w in (self._lbl_foot, self._lbl_l, self._lbl_sep, self._lbl_r):
                w.setStyleSheet(muted_css)

        def _fmt(val: Any) -> tuple[str, str]:
            if isinstance(val, str):
                col_c, is_20, has_band = masked_stat_color(val, pal)
                if is_20:
                    return val.strip(), (
                        f"color: {stat20_fg}; background-color: {stat20_bg}; "
                        f"border: 1px solid {stat20_fg}; border-radius: 4px; "
                        f"font-size: {pill_px}px; font-weight: 700; padding: 0px 4px;"
                    )
                return val, (
                    f"color: {_hex(col_c) if has_band else muted}; font-size: {pill_px}px; "
                    f"font-weight: {'700' if has_band else '600'}; border: none; background: transparent;"
                )
            try:
                iv = int(val)
            except (TypeError, ValueError):
                iv = 0
            if iv <= 0:
                return "—", f"color: {muted}; font-size: {pill_px}px; font-weight: 700; border: none; background: transparent;"
            if iv == 20:
                return "20", (
                    f"color: {stat20_fg}; background-color: {stat20_bg}; "
                    f"border: 1px solid {stat20_fg}; border-radius: 4px; "
                    f"font-size: {pill_px}px; font-weight: 700; padding: 0px 4px;"
                )
            return str(iv), (
                f"color: {_hex(stat_color(iv, pal))}; font-size: {pill_px}px; "
                f"font-weight: 700; border: none; background: transparent;"
            )

        lt, lc = _fmt(lf)
        self._val_l.setText(lt)
        if lc != self._last_l_css:
            self._last_l_css = lc
            self._val_l.setStyleSheet(lc)

        rt, rc = _fmt(rf)
        self._val_r.setText(rt)
        if rc != self._last_r_css:
            self._last_r_css = rc
            self._val_r.setStyleSheet(rc)


class PlayerPitchFamiliarityWidget(QWidget):
    """Spacious, crisp, zoom-scaled zero-allocation FM pitch showing a player's 1–20 familiarity across all 14 positions."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._z: float = 1.0
        self.setFixedSize(296, 336)
        self.setMouseTracking(True)
        self._pos_ratings: dict[str, int] = {}
        self._palette: dict[str, Any] = {}
        self._is_light: bool = False
        self._hover_pos: str | None = None

    def set_data(self, pos_ratings: dict[str, int] | None, palette: dict[str, Any], zoom_pct: int = 100) -> None:
        self._pos_ratings = {str(k): max(1, min(20, int(v))) for k, v in (pos_ratings or {}).items()}
        self._palette = palette
        self._is_light = palette.get("key") == "daylight"
        z = max(1.0, min(1.25, float(zoom_pct) / 100.0))
        if abs(z - self._z) > 0.01:
            self._z = z
            self.setFixedSize(int(round(296 * z)), int(round(336 * z)))
        self.update()

    def _pitch_rect(self) -> QRectF:
        return QRectF(6.0, 6.0, self.width() - 12.0, self.height() - 12.0)

    def _slot_center(self, nx: float, ny: float) -> QPointF:
        pr = self._pitch_rect()
        clamped_x = max(0.19, min(0.81, nx))
        return QPointF(pr.left() + clamped_x * pr.width(), pr.top() + ny * pr.height())

    def _hit_test(self, pt: QPointF) -> str | None:
        best_lbl: str | None = None
        rad = 30.0 * self._z
        best_d2 = rad * rad
        for lbl, _tag, nx, ny in PITCH_POSITIONS:
            c = self._slot_center(nx, ny)
            dx = pt.x() - c.x()
            dy = pt.y() - c.y()
            d2 = dx * dx + dy * dy
            if d2 <= best_d2:
                best_d2 = d2
                best_lbl = lbl
        return best_lbl

    @staticmethod
    def _mini_jersey_path(cx: float, cy: float, scale: float = 1.24) -> QPainterPath:
        s = scale
        top = cy - 16.0 * s
        bot = cy + 16.0 * s
        p = QPainterPath()
        p.moveTo(cx - 5.2 * s, top)
        p.quadTo(cx, top + 4.4 * s, cx + 5.2 * s, top)
        p.lineTo(cx + 13.4 * s, top + 1.2 * s)
        p.lineTo(cx + 22.0 * s, top + 8.8 * s)
        p.lineTo(cx + 17.8 * s, top + 15.6 * s)
        p.lineTo(cx + 14.0 * s, top + 12.6 * s)
        p.lineTo(cx + 14.0 * s, bot)
        p.lineTo(cx - 14.0 * s, bot)
        p.lineTo(cx - 14.0 * s, top + 12.6 * s)
        p.lineTo(cx - 17.8 * s, top + 15.6 * s)
        p.lineTo(cx - 22.0 * s, top + 8.8 * s)
        p.lineTo(cx - 13.4 * s, top + 1.2 * s)
        p.closeSubpath()
        return p

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        if hit != self._hover_pos:
            self._hover_pos = hit
            self.update()
            if hit is not None:
                val = self._pos_ratings.get(hit, 1)
                deg_lbl, deg_col = familiarity_degree_info(val)
                tip = format_tooltip_html(
                    f"{hit} · {deg_lbl} ({val} / 20)",
                    "Player's in-game FM27 position familiarity rating.",
                    title_color=deg_col,
                )
                QToolTip.showText(event.globalPosition().toPoint(), tip, self)
            else:
                QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hover_pos is not None:
            self._hover_pos = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pr = self._pitch_rect()

        clip = QPainterPath()
        clip.addRoundedRect(pr, 8.0, 8.0)
        p.save()
        p.setClipPath(clip)

        # Subtle calm turf stripes
        n_stripes = 8
        sh = pr.height() / n_stripes
        c_a = QColor("#d9efe0" if self._is_light else "#0b1c14")
        c_b = QColor("#cee8d7" if self._is_light else "#0e2218")
        for i in range(n_stripes):
            p.fillRect(QRectF(pr.left(), pr.top() + i * sh, pr.width(), sh + 1.0), c_a if i % 2 == 0 else c_b)

        # Crisp understated pitch markings
        line_col = QColor(255, 255, 255, 200) if self._is_light else QColor(255, 255, 255, 36)
        p.setPen(QPen(line_col, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        inset = pr.adjusted(6.0, 6.0, -6.0, -6.0)
        p.drawRect(inset)
        mid_y = inset.center().y()
        p.drawLine(QPointF(inset.left(), mid_y), QPointF(inset.right(), mid_y))
        p.drawEllipse(inset.center(), 21.0, 21.0)
        p.setBrush(line_col)
        p.drawEllipse(inset.center(), 1.8, 1.8)
        p.setBrush(Qt.BrushStyle.NoBrush)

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

        # Subtle outer pitch border
        bd = QColor("#8cb99c" if self._is_light else "#1b3427")
        p.setPen(QPen(bd, 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pr, 8.0, 8.0)

        f_tag = QFont(self.font())
        f_tag.setPixelSize(max(12, int(round(12.5 * self._z))))
        f_tag.setBold(True)
        f_sub = QFont(self.font())
        f_sub.setPixelSize(max(10, int(round(11.0 * self._z))))
        f_sub.setBold(True)

        for lbl, tag, nx, ny in PITCH_POSITIONS:
            c = self._slot_center(nx, ny)
            val = self._pos_ratings.get(lbl, 1)
            is_hov = self._hover_pos == lbl

            if val <= 1:
                # Quiet understated dot for unplayable positions (no visual clutter or eye tire)
                dot_r = (6.0 if is_hov else 4.5) * self._z
                dot_c = QColor("#475569" if self._is_light else "#64748b")
                dot_c.setAlpha(200 if is_hov else 95)
                p.setBrush(dot_c)
                p.setPen(QPen(QColor(255, 255, 255, 120 if is_hov else 45), 1.0))
                p.drawEllipse(c, dot_r, dot_r)
                continue

            fill_hex, txt_hex = _familiarity_color_for_theme(val, self._is_light)
            fill_c = QColor(fill_hex)
            scale = (1.24 if val >= 9 else 1.08) * self._z
            if val < 9:
                # Softer alpha on emergency Awkward/Makeshift positions so Natural/Accomplished stay the focal point
                fill_c.setAlpha(195 if not is_hov else 240)
            elif is_hov:
                fill_c = fill_c.lighter(112)

            jpath = self._mini_jersey_path(c.x(), c.y(), scale=scale)
            edge_c = QColor("#ffffff" if is_hov else ("#0f172a" if self._is_light else "#041008"))
            edge_c.setAlpha(225 if is_hov else 160)
            p.setBrush(fill_c)
            p.setPen(QPen(edge_c, 1.4 if is_hov else 1.15))
            p.drawPath(jpath)

            p.setFont(f_sub if (val < 9 or len(tag) >= 3) else f_tag)
            p.setPen(QColor(txt_hex))
            p.drawText(QRectF(c.x() - 22.0 * self._z, c.y() - 9.0 * self._z, 44.0 * self._z, 19.0 * self._z), Qt.AlignmentFlag.AlignCenter, tag)

        p.end()


class PlayerDrawer(QFrame):
    """Zero-allocation native Qt6 right-side player profile panel.

    All cards and labels are created ONCE in __init__ and updated in-place on player switch —
    0 QWidget allocations, 0 HWND creations, 0 deleteLater churn, 0 memory leak!
    """

    closed = Signal()
    rawToggled = Signal(bool)
    copyNameRequested = Signal(str)
    statsRequested = Signal(int)
    shortlistToggled = Signal(int, str)
    wagePeriodChanged = Signal(str)
    scrollSpeedChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DrawerPanel")
        self.setMinimumWidth(470)
        self._palette: dict[str, Any] = {}
        self._currency: str = "EUR"
        self._eur_rate: float = float(core_analyze.EUR_PER_GBP)
        self._privacy: dict[str, Any] = {}
        self._roles_meta: dict[str, dict[str, Any]] = {}
        self._zoom_pct: int = 100
        self._scroll_speed_pct: int = 100
        self._height_unit: str = "cm"
        self._wage_period: str = "yearly"
        self._detail: dict[str, Any] | None = None
        self._uid: int | None = None
        self._last_style_sig: tuple[Any, ...] = ()
        self._last_ca_css: str = ""
        self._last_pa_css: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sticky Drawer Header
        hdr = QFrame(self)
        hdr.setObjectName("HeaderBar")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 8, 10, 8)
        hl.setSpacing(5)
        self.title_lbl = QLabel("Player Profile", hdr)
        self.title_lbl.setObjectName("CardTitle")
        self.title_lbl.setWordWrap(False)
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        scroll_tip = "Player Sidebar Scroll Speed (25%–400%, default 100%)"
        self.lbl_scroll = QLabel("Scroll", hdr)
        self.lbl_scroll.setObjectName("MutedLabel")
        self.lbl_scroll.setToolTip(scroll_tip)
        self.lbl_scroll.hide()
        self.sl_scroll = QSlider(Qt.Orientation.Horizontal, hdr)
        self.sl_scroll.setRange(25, 400)
        self.sl_scroll.setSingleStep(5)
        self.sl_scroll.setPageStep(25)
        self.sl_scroll.setFixedWidth(44)
        self.sl_scroll.setValue(self._scroll_speed_pct)
        self.sl_scroll.setToolTip(scroll_tip)
        self.sl_scroll.valueChanged.connect(self._on_scroll_slider)

        self.sp_scroll = QSpinBox(hdr)
        self.sp_scroll.setRange(25, 400)
        self.sp_scroll.setSingleStep(10)
        self.sp_scroll.setSuffix("%")
        self.sp_scroll.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_scroll.setFixedWidth(68)
        self.sp_scroll.setValue(self._scroll_speed_pct)
        self.sp_scroll.setToolTip(scroll_tip)
        self.sp_scroll.valueChanged.connect(self._on_scroll_spin)

        self.btn_shortlist = QPushButton("☆", hdr)
        self.btn_shortlist.setFixedSize(34, 30)
        self.btn_shortlist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shortlist.setToolTip("Add / remove player from Shortlist (Ctrl+Click row)")
        self.btn_shortlist.clicked.connect(self._on_shortlist_clicked)
        self.btn_stats = QPushButton("Stats", hdr)
        self.btn_stats.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stats.setStyleSheet("QPushButton { padding: 3px 9px; font-weight: 600; }")
        self.btn_stats.setToolTip("Open full Statistical Radar, Per-90 Breakdown & Player Comparison")
        self.btn_stats.clicked.connect(self._on_stats_clicked)
        self.btn_copy = QPushButton("Copy", hdr)
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.setStyleSheet("QPushButton { padding: 3px 9px; }")
        self.btn_copy.setToolTip("Copy player name to clipboard")
        self.btn_copy.clicked.connect(self._on_copy)
        self.btn_close = QPushButton("✕", hdr)
        self.btn_close.setFixedSize(30, 30)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setStyleSheet("QPushButton { padding: 0px; }")
        self.btn_close.setToolTip("Close Player Profile (Esc)")
        self.btn_close.clicked.connect(self._on_close)
        hl.addWidget(self.title_lbl, 1)
        hl.addWidget(self.sl_scroll)
        hl.addWidget(self.sp_scroll)
        hl.addWidget(self.btn_shortlist)
        hl.addWidget(self.btn_stats)
        hl.addWidget(self.btn_copy)
        hl.addWidget(self.btn_close)
        root.addWidget(hdr)

        # Persistent Scrollable Body (created ONCE, never destroyed or recreated!)
        self.scroll = _SpeedScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.set_scroll_speed(self._scroll_speed_pct)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 12, 12, 18)
        self.body_layout.setSpacing(10)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)

        self._build_persistent_cards()

    @staticmethod
    def _make_html_label(parent: QWidget) -> QLabel:
        lbl = QLabel("", parent)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return lbl

    def _make_card(self, title: str | None = None) -> tuple[QFrame, QVBoxLayout, QLabel | None]:
        card = QFrame(self.body)
        card.setObjectName("Card")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(8)
        t_lbl = None
        if title is not None:
            t_lbl = QLabel(title, card)
            t_lbl.setObjectName("CardTitle")
            cl.addWidget(t_lbl)
        return card, cl, t_lbl

    def _build_persistent_cards(self) -> None:
        # 1. Hero Card
        self._hero_card, hl_root, _ = self._make_card()
        top_row = QHBoxLayout()
        top_row.setSpacing(14)

        self._face_lbl = QLabel(self._hero_card)
        self._face_lbl.setFixedSize(166, 166)
        self._face_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._face_lbl.hide()
        top_row.addWidget(self._face_lbl, 0, Qt.AlignmentFlag.AlignTop)

        bio_col = QVBoxLayout()
        bio_col.setSpacing(5)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self._name_lbl = QLabel("", self._hero_card)
        self._name_lbl.setWordWrap(True)
        self._name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._flag_lbl = QLabel(self._hero_card)
        self._flag_lbl.hide()
        name_row.addWidget(self._name_lbl, 1)
        name_row.addWidget(self._flag_lbl, 0, Qt.AlignmentFlag.AlignTop)
        bio_col.addLayout(name_row)

        self._sub_lbl = QLabel("", self._hero_card)
        self._sub_lbl.setWordWrap(True)
        self._sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bio_col.addWidget(self._sub_lbl)

        self._val_lbl = QLabel("", self._hero_card)
        self._val_lbl.setWordWrap(True)
        self._val_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bio_col.addWidget(self._val_lbl)

        wage_row = QHBoxLayout()
        wage_row.setContentsMargins(0, 0, 0, 0)
        wage_row.setSpacing(4)
        self._wage_lbl = _WageHoverLabel(self._hero_card)
        self._wage_lbl.periodChosen.connect(self._on_wage_period_picked)
        wage_row.addWidget(self._wage_lbl, 0, Qt.AlignmentFlag.AlignLeft)
        wage_row.addStretch(1)
        bio_col.addLayout(wage_row)

        self._exp_lbl = QLabel("", self._hero_card)
        self._exp_lbl.setWordWrap(True)
        self._exp_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bio_col.addWidget(self._exp_lbl)

        self._pill_ca = QLabel("", self._hero_card)
        self._pill_ca.setObjectName("Pill")
        self._pill_ca.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pill_pa = QLabel("", self._hero_card)
        self._pill_pa.setObjectName("Pill")
        self._pill_pa.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pill_foot = _FootPillWidget(self._hero_card)
        self._pill_uid = QLabel("", self._hero_card)
        self._pill_uid.setObjectName("Pill")
        self._pill_uid.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._pgrid = QGridLayout()
        self._pgrid.setHorizontalSpacing(6)
        self._pgrid.setVerticalSpacing(5)
        self._pgrid.setColumnStretch(0, 1)
        self._pgrid.setColumnStretch(1, 1)
        self._pgrid.addWidget(self._pill_ca, 0, 0)
        self._pgrid.addWidget(self._pill_pa, 0, 1)
        self._pgrid.addWidget(self._pill_foot, 1, 0)
        self._pgrid.addWidget(self._pill_uid, 1, 1)
        bio_col.addLayout(self._pgrid)
        bio_col.addStretch(1)

        top_row.addLayout(bio_col, 1)
        hl_root.addLayout(top_row)

        self._masked_lbl = QLabel("Attribute masking active — values shown as scouted bands.", self._hero_card)
        self._masked_lbl.setObjectName("PillWarn")
        self._masked_lbl.setWordWrap(True)
        self._masked_lbl.hide()
        hl_root.addWidget(self._masked_lbl)
        self.body_layout.addWidget(self._hero_card)

        # 2. Positional Ratings + Full-Width Readable Pitch Familiarity Map (stacked cleanly so nothing gets squished)
        self._pos_card, posl, self._pos_title = self._make_card("Positional Ratings & Familiarity")
        self._pos_lbl = self._make_html_label(self._pos_card)
        posl.addWidget(self._pos_lbl)

        self._pos_pitch_wrap = QWidget(self._pos_card)
        pw_lay = QVBoxLayout(self._pos_pitch_wrap)
        pw_lay.setContentsMargins(0, 6, 0, 2)
        pw_lay.setSpacing(6)
        self._pos_pitch = PlayerPitchFamiliarityWidget(self._pos_pitch_wrap)
        self._pos_pitch_legend = QLabel("", self._pos_pitch_wrap)
        self._pos_pitch_legend.setTextFormat(Qt.TextFormat.RichText)
        self._pos_pitch_legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pw_lay.addWidget(self._pos_pitch, 0, Qt.AlignmentFlag.AlignHCenter)
        pw_lay.addWidget(self._pos_pitch_legend)
        self._pos_pitch_wrap.hide()
        posl.addWidget(self._pos_pitch_wrap)

        self.body_layout.addWidget(self._pos_card)

        # 3. Attribute Group Cards (4 reusable slots: Technical/Goalkeeping, Mental, Physical, Hidden)
        self._attr_slots: list[tuple[QFrame, QLabel, QLabel]] = []
        for _ in range(4):
            acard, alay, atitle = self._make_card("")
            albl = self._make_html_label(acard)
            alay.addWidget(albl)
            acard.hide()
            self.body_layout.addWidget(acard)
            self._attr_slots.append((acard, atitle, albl))  # type: ignore[arg-type]

        # 5. Special Skills
        self._skills_card, slay, self._skills_title = self._make_card("Special Skills")
        self._skills_lbl = QLabel("", self._skills_card)
        self._skills_lbl.setWordWrap(True)
        slay.addWidget(self._skills_lbl)
        self._skills_card.hide()
        self.body_layout.addWidget(self._skills_card)

        # 6. Exported CSV Fields
        self._extra_card, elay, self._extra_title = self._make_card("In-Game Export Fields")
        self._extra_lbl = self._make_html_label(self._extra_card)
        elay.addWidget(self._extra_lbl)
        self._extra_card.hide()
        self.body_layout.addWidget(self._extra_card)

        # 7. IP & OOP Role Ratings + Show All Raw toggle
        self._roles_card, rlay, _ = self._make_card("Role Suitability Ratings")
        self.chk_raw = QCheckBox("Show All Raw Roles (all 79)", self._roles_card)
        self.chk_raw.setChecked(True)
        self.chk_raw.toggled.connect(self.rawToggled.emit)
        rlay.addWidget(self.chk_raw)
        self._roles_lbl = self._make_html_label(self._roles_card)
        rlay.addWidget(self._roles_lbl)
        self._roles_empty = QLabel("Ratings hidden by privacy settings or unavailable.", self._roles_card)
        self._roles_empty.setObjectName("MutedLabel")
        self._roles_empty.hide()
        rlay.addWidget(self._roles_empty)
        self.body_layout.addWidget(self._roles_card)
        self.body_layout.addStretch(1)

    def _apply_static_styles(self) -> None:
        pal = self._palette
        is_light = pal.get("key") == "daylight"
        sig = (pal.get("key"), pal.get("line"), pal.get("bg"), pal.get("text_strong"), pal.get("accent"), self._zoom_pct)
        if sig == self._last_style_sig:
            return
        self._last_style_sig = sig
        scale = max(0.85, min(1.5, self._zoom_pct / 100.0))
        name_px = round(18 * scale)
        bio_px = round(14 * scale)
        money_px = round(14.5 * scale)
        exp_px = round(13.5 * scale)
        bio_col_hex = "#1e293b" if is_light else "#e2e8f0"
        money_col = "#15803d" if is_light else "#4ade80"
        exp_col = "#334155" if is_light else "#cbd5e1"

        self._face_lbl.setStyleSheet(
            f"border: 1px solid {pal.get('line', '#1f2937')}; "
            f"border-radius: 10px; background: {pal.get('bg', '#040608')}; padding: 2px;"
        )
        self._name_lbl.setStyleSheet(f"font-size: {name_px}px; font-weight: 700; color: {pal.get('text_strong', '#fff')};")
        self._sub_lbl.setStyleSheet(f"color: {bio_col_hex}; font-size: {bio_px}px; font-weight: 600;")
        self._val_lbl.setStyleSheet(f"color: {money_col}; font-size: {money_px}px; font-weight: 700; padding-top: 1px;")
        self._wage_lbl.setStyleSheet(f"color: {money_col}; font-size: {money_px}px; font-weight: 700;")
        self._exp_lbl.setStyleSheet(f"color: {exp_col}; font-size: {exp_px}px; font-weight: 600; padding-bottom: 2px;")
        self._skills_lbl.setStyleSheet(f"color: {'#7e22ce' if is_light else '#c084fc'}; font-weight: 600;")

    def set_scroll_speed(self, pct: int) -> None:
        clamped = max(25, min(400, int(pct)))
        self._scroll_speed_pct = clamped
        self.scroll.set_scroll_speed(clamped)
        self.sl_scroll.blockSignals(True)
        self.sl_scroll.setValue(clamped)
        self.sl_scroll.blockSignals(False)
        self.sp_scroll.blockSignals(True)
        self.sp_scroll.setValue(clamped)
        self.sp_scroll.blockSignals(False)

    def _on_scroll_slider(self, val: int) -> None:
        self._apply_scroll_speed(val)

    def _on_scroll_spin(self, val: int) -> None:
        self._apply_scroll_speed(val)

    def _apply_scroll_speed(self, pct: int) -> None:
        clamped = max(25, min(400, int(pct)))
        if clamped == self._scroll_speed_pct:
            return
        self.set_scroll_speed(clamped)
        self.scrollSpeedChanged.emit(clamped)

    def _on_wage_period_picked(self, period: str) -> None:
        if period not in ("weekly", "monthly", "yearly"):
            return
        self._wage_period = period
        self.wagePeriodChanged.emit(period)

    def _on_copy(self) -> None:
        if self._detail and self._detail.get("name"):
            self.copyNameRequested.emit(str(self._detail["name"]))

    def _on_stats_clicked(self) -> None:
        if self._uid:
            self.statsRequested.emit(int(self._uid))

    def _on_shortlist_clicked(self) -> None:
        if self._uid and self._detail:
            self.shortlistToggled.emit(int(self._uid), str(self._detail.get("name") or ""))

    def set_shortlisted(self, is_shortlisted: bool) -> None:
        is_light = self._palette.get("key") == "daylight"
        if is_shortlisted:
            self.btn_shortlist.setText("★")
            fg = "#b45309" if is_light else "#fbbf24"
            bg = "rgba(245, 158, 11, 0.18)"
            self.btn_shortlist.setStyleSheet(
                f"QPushButton {{ color: {fg}; background-color: {bg}; border: 1px solid {fg}; "
                f"font-weight: 700; padding: 0px; font-size: 15px; }}"
            )
            self.btn_shortlist.setToolTip("Shortlisted — click to remove from Shortlist")
        else:
            self.btn_shortlist.setText("☆")
            self.btn_shortlist.setStyleSheet("QPushButton { padding: 0px; font-size: 15px; }")
            self.btn_shortlist.setToolTip("Add player to Shortlist (or Ctrl+Click row)")

    def _on_close(self) -> None:
        fw = self.focusWidget()
        if fw is not None:
            fw.clearFocus()
        self._clear_body()
        self._detail = None
        self._uid = None
        self.hide()
        self.closed.emit()

    def _clear_body(self) -> None:
        """Release pixmap & rich-text QTextDocument buffers in-place without destroying/recreating widgets."""
        self._wage_lbl.hide_popup()
        self._face_lbl.clear()
        self._face_lbl.hide()
        self._flag_lbl.clear()
        self._flag_lbl.hide()
        self._pos_lbl.setText("")
        for acard, _atitle, albl in self._attr_slots:
            albl.setText("")
            acard.hide()
        self._skills_lbl.setText("")
        self._skills_card.hide()
        self._extra_lbl.setText("")
        self._extra_card.hide()
        self._roles_lbl.setText("")

    def set_context(
        self,
        *,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        privacy: dict[str, Any],
        roles: list[dict[str, Any]],
        zoom_pct: int = 100,
        height_unit: str = "cm",
        wage_period: str = "yearly",
    ) -> None:
        self._palette = palette
        self._zoom_pct = max(75, min(180, int(zoom_pct)))
        self._height_unit = str(height_unit or "cm")
        wp = str(wage_period or "yearly").lower()
        self._wage_period = wp if wp in ("weekly", "monthly", "yearly") else "yearly"
        self._currency = currency
        self._eur_rate = eur_rate
        self._privacy = dict(privacy or {})
        self._roles_meta = {str(r["id"]): r for r in roles}
        self._apply_static_styles()
        self._wage_lbl.set_popup_context(self._palette, self._wage_period)

    def show_player(self, detail: dict[str, Any], face_path: Path | None, *, raw_mode: bool) -> None:
        self._detail = detail
        self._uid = int(detail.get("uid") or 0)
        self.title_lbl.setText(str(detail.get("name") or "Player Profile"))
        self.chk_raw.blockSignals(True)
        self.chk_raw.setChecked(raw_mode)
        self.chk_raw.blockSignals(False)
        self._populate(detail, face_path)
        self.scroll.verticalScrollBar().setValue(0)
        self.show()

    def _populate(self, d: dict[str, Any], face_path: Path | None) -> None:
        self._apply_static_styles()
        self._wage_lbl.hide_popup()
        self._wage_lbl.set_popup_context(self._palette, self._wage_period)

        pal = self._palette
        priv = self._privacy
        hidden_attrs = set(priv.get("hide_hidden_attrs") or ())
        muted_hex = pal.get("muted", "#96a4b8")
        text_hex = pal.get("text", "#eef3fa")
        accent_hex = pal.get("accent", "#60a5fa")
        is_light = pal.get("key") == "daylight"
        stat20_fg = "#15803d" if is_light else "#2ed44d"

        # 1. Portrait (freed immediately when player has no face)
        shown_face = False
        if face_path is not None and face_path.is_file():
            pm = QPixmap(str(face_path))
            if not pm.isNull():
                scaled_pm = pm.scaled(
                    320, 320,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                scaled_pm.setDevicePixelRatio(2.0)
                self._face_lbl.setPixmap(scaled_pm)
                self._face_lbl.show()
                shown_face = True
            del pm
        if not shown_face:
            self._face_lbl.clear()
            self._face_lbl.hide()

        self._name_lbl.setText(str(d.get("name") or ""))
        nkeys = d.get("nation_keys") or []
        if nkeys:
            self._flag_lbl.setPixmap(flag_strip_pixmap(nkeys, 32, 22))
            self._flag_lbl.show()
        else:
            self._flag_lbl.clear()
            self._flag_lbl.hide()

        club = d.get("club") or "Free Agent"
        pos = d.get("positions") or "—"
        age = d.get("age")
        ht = d.get("height_num")
        lf = d.get("left_foot")
        rf = d.get("right_foot")
        sub_parts = [f"Age {age}" if age is not None else "", str(club), str(pos)]
        if ht:
            sub_parts.append(format_height(ht, self._height_unit))
        self._sub_lbl.setText(" · ".join(p for p in sub_parts if p))

        val_str = (
            core_analyze.format_money_in_currency(d.get("value_num"), self._currency, self._eur_rate)
            if d.get("value_num") is not None and d.get("value_num", -1) >= 0
            else "—"
        )
        wage_yr = d.get("wage_yr_num")
        wage_wk = d.get("wage_wk_num")
        if self._wage_period == "weekly":
            w_label = "Wage/wk"
            w_val = wage_wk if (wage_wk is not None and wage_wk > 0) else (wage_yr / 52.0 if (wage_yr is not None and wage_yr > 0) else None)
        elif self._wage_period == "monthly":
            w_label = "Wage/mo"
            w_val = (wage_yr / 12.0) if (wage_yr is not None and wage_yr > 0) else ((wage_wk * 52.0 / 12.0) if (wage_wk is not None and wage_wk > 0) else None)
        else:
            w_label = "Wage/yr"
            w_val = wage_yr if (wage_yr is not None and wage_yr > 0) else ((wage_wk * 52.0) if (wage_wk is not None and wage_wk > 0) else None)
        wage_str = core_analyze.format_money_in_currency(w_val, self._currency, self._eur_rate) if (w_val is not None and w_val > 0) else "—"
        exp_str = d.get("contract_end_str") or "—"

        rc_num = d.get("release_clause_num")
        if rc_num is not None and rc_num > 0:
            rc_str = core_analyze.format_money_in_currency(rc_num, self._currency, self._eur_rate)
            self._val_lbl.setText(f"Value: {val_str}  ·  Rel. Clause: {rc_str}")
        else:
            self._val_lbl.setText(f"Value: {val_str}")
        self._wage_lbl.setText(f"{w_label}: {wage_str} ▾")
        self._exp_lbl.setText(f"Expires: {exp_str}")

        # Pills (updated in-place, zero widget churn)
        if not priv.get("hide_ca") and d.get("ca") is not None:
            ca_col = _hex(ability_color(d["ca"], pal))
            ca_css = f"color: {ca_col}; border: 1px solid {ca_col}; font-weight: 700; border-radius: 10px; padding: 2px 9px;"
            self._pill_ca.setText(f"CA  {d['ca']}")
            if ca_css != self._last_ca_css:
                self._last_ca_css = ca_css
                self._pill_ca.setStyleSheet(ca_css)
            self._pill_ca.show()
        else:
            self._pill_ca.hide()

        pa_num: int | None = None
        raw_pa = d.get("pa")
        if raw_pa is not None and not isinstance(raw_pa, bool):
            try:
                pa_f = float(raw_pa)
                if math.isfinite(pa_f):
                    pa_num = int(round(pa_f))
            except (TypeError, ValueError):
                pa_num = None
        if not priv.get("hide_pa") and pa_num is not None and pa_num >= 0:
            pa_col = _hex(ability_color(pa_num, pal))
            pa_css = f"color: {pa_col}; border: 1px solid {pa_col}; font-weight: 700; border-radius: 10px; padding: 2px 9px;"
            self._pill_pa.setText(f"PA  {pa_num}")
            if pa_css != self._last_pa_css:
                self._last_pa_css = pa_css
                self._pill_pa.setStyleSheet(pa_css)
            self._pill_pa.show()
        else:
            self._pill_pa.hide()

        if lf is not None and rf is not None:
            self._pill_foot.update_values(lf, rf, pal, self._zoom_pct)
            self._pill_foot.show()
        else:
            self._pill_foot.hide()

        self._pill_uid.setText(f"UID  {d.get('uid', '')}")
        self._masked_lbl.setVisible(bool(d.get("is_masked")))

        def _kv_2col_html(pairs: list[tuple[str, str, str, bool]]) -> str:
            """Render attributes in FM-style vertical alphabetical columns (top-to-bottom left column, then right column)."""
            half = (len(pairs) + 1) // 2
            rows_html: list[str] = []
            for i in range(half):
                left = pairs[i]
                right = pairs[i + half] if (i + half) < len(pairs) else None

                def _fmt_cell(item: tuple[str, str, str, bool] | None, pad_r: int = 0) -> str:
                    if item is None:
                        return "<td></td><td></td>"
                    lbl_t, val_t, col_h, is_20 = item
                    val_html = (
                        f"<span style='color:{stat20_fg}; font-weight:700;'>[{_html.escape(val_t)}]</span>"
                        if is_20
                        else f"<span style='color:{col_h}; font-weight:700;'>{_html.escape(val_t)}</span>"
                    )
                    pr = f" padding-right:{pad_r}px;" if pad_r else ""
                    return (
                        f"<td style='color:{muted_hex}; padding:2px 6px 2px 0;'>{_html.escape(lbl_t)}</td>"
                        f"<td align='right' style='padding:2px 0;{pr} white-space:nowrap;'>{val_html}</td>"
                    )

                rows_html.append(f"<tr>{_fmt_cell(left, pad_r=18)}{_fmt_cell(right)}</tr>")
            return "<table width='100%' cellspacing='0' cellpadding='0'>" + "".join(rows_html) + "</table>"

        # 2. Positional Ratings + Pitch Familiarity Map
        strict_scores = d.get("strict_scores")
        pos_ratings = d.get("pos_ratings") if isinstance(d.get("pos_ratings"), dict) else {}
        has_scores = isinstance(strict_scores, dict) and bool(strict_scores)
        has_pitch = bool(pos_ratings)

        if has_pitch:
            self._pos_pitch.set_data(pos_ratings, pal, zoom_pct=self._zoom_pct)
            nat_c = "#16a34a" if is_light else "#22c55e"
            acc_c = "#65a30d" if is_light else "#84cc16"
            cmp_c = "#ca8a04" if is_light else "#eab308"
            unc_c = "#ea580c" if is_light else "#f97316"
            leg_px = max(11, int(round(11 * max(1.0, min(1.32, self._zoom_pct / 100.0)))))
            self._pos_pitch_legend.setText(
                f"<span style='font-size:{leg_px}px; color:{muted_hex};'>"
                f"<span style='color:{nat_c};'>●</span> Natural &nbsp;&nbsp;"
                f"<span style='color:{acc_c};'>●</span> Accomplished &nbsp;&nbsp;"
                f"<span style='color:{cmp_c};'>●</span> Competent &nbsp;&nbsp;"
                f"<span style='color:{unc_c};'>●</span> Unconvincing"
                f"</span>"
            )
            self._pos_pitch_wrap.show()
        else:
            self._pos_pitch_wrap.hide()

        if has_scores:
            nat_pos = {p.strip() for p in str(d.get("positions") or "").split(",") if p.strip()}
            pos_to_grps: dict[str, tuple[str, ...]] = {
                "GK": ("GK",),
                "DC": ("CB",), "D (C)": ("CB",),
                "DL": ("FB/WB",), "DR": ("FB/WB",), "WBL": ("FB/WB",), "WBR": ("FB/WB",),
                "D (L)": ("FB/WB",), "D (R)": ("FB/WB",), "WB (L)": ("FB/WB",), "WB (R)": ("FB/WB",),
                "DM": ("DM",),
                "MC": ("CM", "CM/AM"), "M (C)": ("CM", "CM/AM"),
                "ML": ("WM", "WM/W"), "MR": ("WM", "WM/W"),
                "M (L)": ("WM", "WM/W"), "M (R)": ("WM", "WM/W"),
                "AML": ("WM/W", "AM/W"), "AMR": ("WM/W", "AM/W"),
                "AM (L)": ("WM/W", "AM/W"), "AM (R)": ("WM/W", "AM/W"),
                "AMC": ("CM/AM", "AM/W"), "AM (C)": ("CM/AM", "AM/W"),
                "ST": ("ST",), "ST (C)": ("ST",),
            }
            nat_groups = {grp for np in nat_pos for grp in pos_to_grps.get(np, ())}
            ranked_items: list[tuple[Any, float]] = []
            for plbl, raw_sc in strict_scores.items():
                try:
                    fsc = float(raw_sc)
                    if math.isfinite(fsc):
                        ranked_items.append((plbl, fsc))
                except (TypeError, ValueError):
                    continue
            ranked = sorted(ranked_items, key=lambda kv: kv[1], reverse=True)
            pos_rows: list[str] = []
            for i in range(0, len(ranked), 2):
                cells_html = []
                for j in range(2):
                    if i + j < len(ranked):
                        plbl, sc = ranked[i + j]
                        is_nat = plbl in nat_groups
                        p_col = accent_hex if is_nat else text_hex
                        p_wt = "700" if is_nat else "500"
                        star = " ★" if is_nat else ""
                        sc_col = _hex(score_color(sc, pal))
                        pr = " padding-right:18px;" if j == 0 else ""
                        cells_html.append(
                            f"<td style='color:{p_col}; font-weight:{p_wt}; padding:3px 6px 3px 2px;'>"
                            f"{_html.escape(str(plbl))}{star}</td>"
                            f"<td align='right' style='color:{sc_col}; font-weight:700; padding:3px 2px 3px 0;{pr} white-space:nowrap;'>"
                            f"{float(sc):.1f}</td>"
                        )
                    else:
                        cells_html.append("<td></td><td></td>")
                pos_rows.append("<tr>" + "".join(cells_html) + "</tr>")
            self._pos_lbl.setText("<table width='100%' cellspacing='0' cellpadding='0'>" + "".join(pos_rows) + "</table>")
            self._pos_lbl.show()
            if self._pos_title is not None:
                self._pos_title.setText("Positional Ratings & Familiarity" if has_pitch else "Positional Ratings (High → Low)")
            self._pos_card.show()
        elif has_pitch:
            self._pos_lbl.setText("")
            self._pos_lbl.hide()
            if self._pos_title is not None:
                self._pos_title.setText("Position Familiarity")
            self._pos_card.show()
        else:
            self._pos_lbl.setText("")
            self._pos_card.hide()

        # 3. Attributes cards (reusing 4 fixed slots: Technical/GK, Mental, Physical, Hidden — all 13 hidden/personality stats live under Hidden Attributes)
        attrs = d.get("attrs") if isinstance(d.get("attrs"), dict) else {}
        hidden_specs = (
            ("adaptability", "Adaptability", "Adaptability", False),
            ("amb", "Ambition", "Ambition", False),
            ("cons", "Consistency", "Consistency", False),
            ("controversy", "Controversy", "Controversy", True),
            ("dirtiness", "Dirtiness", "Dirtiness", True),
            ("imp_m", "Important Matches", "Imp. Matches", False),
            ("inj", "Injury Proneness", "Injury Prone.", True),
            ("loyalty", "Loyalty", "Loyalty", False),
            ("pres", "Pressure", "Pressure", False),
            ("prof", "Professionalism", "Professionalism", False),
            ("sportsmanship", "Sportsmanship", "Sportsmanship", False),
            ("temperament", "Temperament", "Temperament", False),
            ("versatility", "Versatility", "Versatility", False),
        )
        slot_i = 0
        groups = ATTR_GROUPS_GK if d.get("is_gk") else ATTR_GROUPS_OUTFIELD
        for gname, attr_names in groups.items():
            if slot_i >= len(self._attr_slots):
                break
            present: list[tuple[str, str, str, bool]] = []
            if gname == "Hidden":
                for dkey, aname, disp_lbl, inv in hidden_specs:
                    if dkey in hidden_attrs:
                        continue
                    av = attrs[aname] if aname in attrs else d.get(dkey)
                    if av is None:
                        continue
                    if isinstance(av, str):
                        col_c, is_20, _hb = masked_stat_color(av, pal, invert=inv)
                        present.append((disp_lbl, av, _hex(col_c), is_20))
                    elif av == 0:
                        present.append((disp_lbl, "—", muted_hex, False))
                    elif av == 20 and not inv:
                        present.append((disp_lbl, "20", stat20_fg, True))
                    else:
                        present.append((disp_lbl, str(av), _hex(stat_color(av, pal, invert=inv)), False))
            elif attrs:
                for an in attr_names:
                    hk = HIDDEN_NAME_TO_KEY.get(an)
                    if hk and hk in hidden_attrs:
                        continue
                    if an in attrs:
                        av = attrs[an]
                        if isinstance(av, str):
                            col_c, is_20, _hb = masked_stat_color(av, pal)
                            present.append((an, av, _hex(col_c), is_20))
                        elif av in (None, 0):
                            present.append((an, "—", muted_hex, False))
                        elif av == 20:
                            present.append((an, "20", stat20_fg, True))
                        else:
                            present.append((an, str(av), _hex(stat_color(av, pal)), False))
            if not present:
                continue
            acard, atitle, albl = self._attr_slots[slot_i]
            atitle.setText(f"{gname} Attributes")
            albl.setText(_kv_2col_html(present))
            acard.show()
            slot_i += 1
        while slot_i < len(self._attr_slots):
            acard, _atitle, albl = self._attr_slots[slot_i]
            albl.setText("")
            acard.hide()
            slot_i += 1

        # 5. Special Skills
        skills = d.get("skills") or []
        if skills:
            if self._skills_title is not None:
                self._skills_title.setText(f"Special Skills ({len(skills)})")
            self._skills_lbl.setText(" · ".join(str(s) for s in skills))
            self._skills_card.show()
        else:
            self._skills_lbl.setText("")
            self._skills_card.hide()

        # 6. Exported CSV Fields
        extra = d.get("extra")
        if isinstance(extra, dict) and extra:
            if self._extra_title is not None:
                self._extra_title.setText(f"In-Game Export Fields ({len(extra)})")
            erows = "".join(
                f"<tr><td style='color:{muted_hex}; padding:2px 10px 2px 0; white-space:nowrap;'>{_html.escape(str(ek))}</td>"
                f"<td style='color:{text_hex}; padding:2px 0;'>{_html.escape(str(ev))}</td></tr>"
                for ek, ev in extra.items()
            )
            self._extra_lbl.setText(f"<table width='100%' cellspacing='0' cellpadding='0'>{erows}</table>")
            self._extra_card.show()
        else:
            self._extra_lbl.setText("")
            self._extra_card.hide()

        # 7. IP & OOP Role Ratings
        all_scores = d.get("all_scores")
        if isinstance(all_scores, dict) and all_scores:
            ip_list = []
            oop_list = []
            for rid, sc in all_scores.items():
                try:
                    fsc = float(sc)
                    if not math.isfinite(fsc):
                        continue
                except (TypeError, ValueError):
                    continue
                meta = self._roles_meta.get(rid, {})
                phase = meta.get("phase", "ip")
                rname = meta.get("name", rid)
                entry = (rid, rname, fsc)
                if phase == "oop":
                    oop_list.append(entry)
                else:
                    ip_list.append(entry)
            ip_list.sort(key=lambda x: x[2], reverse=True)
            oop_list.sort(key=lambda x: x[2], reverse=True)

            max_len = max(len(ip_list), len(oop_list))
            r_rows = [
                f"<tr>"
                f"<td colspan='2' style='color:{muted_hex}; font-weight:700; padding:0 16px 5px 0;'>In Possession</td>"
                f"<td colspan='2' style='color:{muted_hex}; font-weight:700; padding:0 0 5px 0;'>Out of Possession</td>"
                f"</tr>"
            ]
            for i in range(max_len):
                parts = []
                for col_i, lst in enumerate((ip_list, oop_list)):
                    if i < len(lst):
                        rid, rname, sc = lst[i]
                        sc_col = _hex(score_color(sc, pal))
                        pr = " padding-right:16px;" if col_i == 0 else ""
                        parts.append(
                            f"<td style='color:{text_hex}; padding:2px 6px 2px 0;'>{_html.escape(f'{rid} · {rname}')}</td>"
                            f"<td align='right' style='color:{sc_col}; font-weight:700; padding:2px 0;{pr} white-space:nowrap;'>{sc:.1f}</td>"
                        )
                    else:
                        parts.append("<td></td><td></td>")
                r_rows.append("<tr>" + "".join(parts) + "</tr>")
            self._roles_lbl.setText("<table width='100%' cellspacing='0' cellpadding='0'>" + "".join(r_rows) + "</table>")
            self._roles_lbl.show()
            self._roles_empty.hide()
        else:
            self._roles_lbl.setText("")
            self._roles_lbl.hide()
            self._roles_empty.show()
