# language: Python 3.11+, file: logic/qt_ui/settings_dialog.py, target: Native Qt6 6-tab Settings & Formulas dialog with live status pill, synced sliders, interactive QPainter 1-20 & Dev Age curves, full Privacy & Masking, Theme & Facepack, and exported_weighings bar
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QLocale, QModelIndex, QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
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
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from dev import _EMPIRICAL_AGE_WEIGHTS, _LEGACY_BASELINE_AGE_REF, _is_legacy_default_age_table
from dwrs import (
    CANONICAL_POSITION_GROUPS,
    CUSTOMIZABLE_GK_ATTRS,
    CUSTOMIZABLE_OUTFIELD_ATTRS,
    POS_FAMILIARITY_ATTR,
    POS_FAMILIARITY_MAX,
    familiarity_degree_info,
    normalize_custom_curves,
    normalize_custom_role_familiarity,
    normalize_custom_role_mods,
    normalize_custom_role_weights,
    normalize_custom_synergies,
    normalize_custom_weights,
    normalize_pos_familiarity_boost,
    normalize_pos_familiarity_scope,
)
from qt_ui.columns import PRIVACY_HIDDEN_ATTR_META, SHORT_LABEL, format_tooltip_html
from setup_helper import clean_path_text, resolve_app_path
from qt_ui.theme import THEMES

_SHORT_EXTRA_LABELS = {
    POS_FAMILIARITY_ATTR: "PosFam",
    "PacAccSynergy": "Pac×Acc",
    "Weak Foot": "WF",
}
_FAM_SCOPE_SHORT = {"both": "Both", "positions": "Pos", "roles": "Roles"}
_FAM_SCOPE_LONG = {"both": "Both (Positions & Roles)", "positions": "Positions Only", "roles": "Roles Only"}

_ROLE_BASE_TEXT = int(Qt.ItemDataRole.UserRole) + 10
_ROLE_CHANGE_BADGE = int(Qt.ItemDataRole.UserRole) + 11


class _WeightTargetDelegate(QStyledItemDelegate):
    """Paints position/role dropdown rows with a crisp gold change badge next to modified entries."""

    def __init__(self, palette: dict[str, Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._is_light = palette.get("key") == "daylight"

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        fm = option.fontMetrics
        return QSize(super().sizeHint(option, index).width(), max(26, fm.height() + 9))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        painter.save()
        rect = option.rect
        target_id = index.data(Qt.ItemDataRole.UserRole)
        base_text = str(index.data(_ROLE_BASE_TEXT) or index.data(Qt.ItemDataRole.DisplayRole) or "")
        badge_text = str(index.data(_ROLE_CHANGE_BADGE) or "")
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        # Row background (distinct hover grey vs selected highlight)
        if target_id is None:
            painter.fillRect(rect, QColor(self._palette.get("panel2", "#070a0f")))
        elif is_selected and is_hovered:
            sel_hov = QColor("#bfdbfe" if self._is_light else "#1d385c")
            painter.fillRect(rect, sel_hov)
        elif is_selected:
            painter.fillRect(rect, QColor(self._palette.get("active_row", "#152740")))
        elif is_hovered:
            hov_col = QColor("#e2e8f0" if self._is_light else "#1c2533")
            painter.fillRect(rect, hov_col)
            if badge_text:
                tint = QColor(217, 119, 6, 20) if self._is_light else QColor(245, 184, 61, 22)
                painter.fillRect(rect, tint)
        elif badge_text:
            tint = QColor(217, 119, 6, 18) if self._is_light else QColor(245, 184, 61, 20)
            painter.fillRect(rect, tint)
        else:
            painter.fillRect(rect, QColor(self._palette.get("panel", "#0b0e14")))

        inner = rect.adjusted(8, 2, -8, -2)

        # Disabled stratum section header (e.g. ── CB (Centre-Back) ──)
        if target_id is None:
            f = QFont(option.font)
            f.setBold(True)
            painter.setFont(f)
            painter.setPen(QColor(self._palette.get("muted", "#96a4b8")))
            painter.drawText(inner, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), base_text)
            painter.restore()
            return

        # Base name font & color
        f_name = QFont(option.font)
        if badge_text:
            f_name.setBold(True)
        painter.setFont(f_name)
        fm_name = QFontMetrics(f_name)
        name_color = QColor(
            self._palette.get("text_strong", "#ffffff")
            if (is_selected or badge_text)
            else self._palette.get("text", "#eef3fa")
        )

        if not badge_text:
            painter.setPen(name_color)
            elided = fm_name.elidedText(base_text, Qt.TextElideMode.ElideRight, max(20, inner.width()))
            painter.drawText(inner, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
            painter.restore()
            return

        # Changed role/group: draw name + warm gold dot & change summary pill right next to it
        raw_name_w = fm_name.horizontalAdvance(base_text)
        max_name_w = max(120, int(inner.width() * 0.56))
        name_w = min(raw_name_w, max_name_w)
        name_rect = QRectF(inner.left(), inner.top(), name_w, inner.height())
        painter.setPen(name_color)
        painter.drawText(
            name_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            fm_name.elidedText(base_text, Qt.TextElideMode.ElideRight, int(name_w)),
        )

        # Gold change pill right next to the name
        pill_x = inner.left() + name_w + 10
        avail_w = inner.right() - pill_x
        if avail_w >= 26:
            f_badge = QFont(option.font)
            if f_badge.pixelSize() > 0:
                f_badge.setPixelSize(max(10, f_badge.pixelSize() - 1))
            elif f_badge.pointSizeF() > 0:
                f_badge.setPointSizeF(max(8.0, f_badge.pointSizeF() - 0.8))
            f_badge.setBold(True)
            fm_b = QFontMetrics(f_badge)

            dot_space = 13  # 6px dot + padding
            pad_h = 8
            elided_b = fm_b.elidedText(badge_text, Qt.TextElideMode.ElideRight, max(10, int(avail_w - dot_space - pad_h * 2)))
            pill_w = min(avail_w, dot_space + fm_b.horizontalAdvance(elided_b) + pad_h * 2)
            pill_h = min(inner.height(), fm_b.height() + 5)
            pill_y = inner.top() + (inner.height() - pill_h) / 2.0
            pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)

            gold_dot = QColor("#d97706" if self._is_light else "#f5b83d")
            gold_fg = QColor("#92400e" if self._is_light else "#fcd34d")
            gold_bg = QColor(217, 119, 6, 30) if self._is_light else QColor(245, 184, 61, 34)
            gold_border = QColor(180, 83, 9, 130) if self._is_light else QColor(245, 184, 61, 145)

            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(gold_bg)
            painter.setPen(QPen(gold_border, 1.0))
            painter.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)

            # Small gold dot indicator
            dot_r = 3.0
            dot_cx = pill_rect.left() + pad_h + dot_r
            dot_cy = pill_rect.center().y()
            painter.setBrush(gold_dot)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(dot_cx, dot_cy), dot_r, dot_r)

            # Gold change summary text
            painter.setFont(f_badge)
            painter.setPen(gold_fg)
            txt_rect = QRectF(dot_cx + dot_r + 5, pill_rect.top(), pill_rect.right() - (dot_cx + dot_r + 5) - pad_h + 2, pill_rect.height())
            painter.drawText(txt_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided_b)

        painter.restore()

RATING_MODE_NAMES = {
    "strict": "FM27 Positional",
    "empirical": "FM27 Positional + Role Mix",
    "legacy": "FM26 Classic",
    "positional_blank": "Positional Blank",
    "role_blank": "Role-Only Blank",
}
RATING_MODE_INFO = {
    "strict": (
        "FM27 Positional (Default): Evaluates players using 10 position-level attribute weight profiles "
        "(GK, CB, FB/WB, DM, CM, WM, WM/W, CM/AM, AM/W, ST) with empirical 1–20 attribute curves."
    ),
    "empirical": (
        "FM27 Positional + Role Mix: Starts from your 10 Position Group weights and mixes in each role's "
        "custom tilts (all 79 IP & OOP roles). Use the sliders below to control how strongly those "
        "role tilts apply — keep Normal 1:1 (default) for exact role tilts, set 0.00 to turn all "
        "role tilts off, or raise them to separate specialists further."
    ),
    "legacy": (
        "FM26 Classic: Uses the classic global attribute curve blended with each role's Key & Preferable "
        "attributes using Role Share and Key/Preferable multipliers."
    ),
    "positional_blank": (
        "Positional Blank (All 0 — Manual): Assumes ALL attribute weights are 0 across all 10 Position "
        "Groups (GK → ST) with no built-in weights, no role tilts, and no role share. Open Weights & "
        "Roles → 10 Position Groups and set only the exact weights you want yourself."
    ),
    "role_blank": (
        "Role-Only Blank (All 0 — Manual): Assumes ALL attribute weights are 0 across all 79 individual "
        "IP & OOP roles with no Position Group weights, no built-in defaults, and no role share. Open "
        "Weights & Roles → 79 Individual Roles and build only the exact roles you want yourself."
    ),
}
RATING_MODE_TOOLTIPS = {
    "strict": (
        "FM27 Positional (Default)",
        "Uses 10 built-in FM27 Position Group profiles (GK, CB, FB/WB, DM, CM, WM, WM/W, CM/AM, AM/W, ST).\n\n"
        "• Fast and clean: every role in the same position shares that position's weights.\n"
        "• You can still tweak any position weight (positive or negative) or override individual roles using 'Use ONLY this role's own weights'.",
    ),
    "empirical": (
        "FM27 Positional + Role Mix (79 Roles)",
        "Starts from the 10 Position Group weights and mixes in per-role tilts for all 79 In-Possession & Out-of-Possession roles.\n\n"
        "• Differentiates specialists (e.g., Poacher vs Target Forward vs Deep-Lying Forward) while keeping the Position Group as the foundation.\n"
        "• Use the Role Tilt Strength sliders below to scale role tilts, or mark any role as 'Role-Only' to ignore its Position Group completely.",
    ),
    "legacy": (
        "FM26 Classic (Role Share + Key/Pref)",
        "Classic FM26-style model blending a global attribute curve with each role's in-game Key and Preferable highlighted attributes.\n\n"
        "• Controlled by Outfield/GK Role Share and Key/Preferable Multipliers below.",
    ),
    "positional_blank": (
        "Positional Blank — All 10 Positions Start at 0",
        "Starts every one of the 10 Position Groups (GK, CB, FB/WB, DM, CM, WM, WM/W, CM/AM, AM/W, ST) with ALL attribute weights at 0.\n\n"
        "• Zero built-in weights, zero role tilts, zero role share — 100% pure manual positional weights.\n"
        "• Go to Weights & Roles → 10 Position Groups and dial in only the exact positive or negative weights you care about.\n"
        "• Any position you leave at all 0 simply shows '—' until you add weights to it.\n"
        "• Your 1–20 attribute curves still apply normally.",
    ),
    "role_blank": (
        "Role-Only Blank — All 79 Roles Start at 0",
        "Starts every one of the 79 individual In-Possession & Out-of-Possession roles with ALL attribute weights at 0.\n\n"
        "• Completely ignores all 10 Position Groups, all built-in defaults, all tilts, and Role Share.\n"
        "• Go to Weights & Roles → 79 Individual Roles and set 100% of each role's own positive or negative weights (-500 to +500) manually.\n"
        "• Every role is completely independent — editing Poacher never touches Target Forward or any other role.\n"
        "• Any role you leave at all 0 simply shows '—' until you add weights to it.\n"
        "• Your 1–20 attribute curves still apply normally.",
    ),
}
DEV_MODE_INFO = {
    "empirical": (
        "FM27 Empirical (Default): Calibrated growth rate with a sharp post-23 cliff, GK age offset, "
        "attitude blend (Professionalism / Ambition / Determination / Work Rate), and annual CA scale."
    ),
    "legacy": (
        "Classic Age-Table: Direct age multiplier table (Ages 15–28 + 29+) blended with attitude, "
        "natural fitness bonus, and injury proneness penalty."
    ),
}
DEFAULT_EMPIRICAL_AGE_MAP = {str(a): float(w) for a, w in _EMPIRICAL_AGE_WEIGHTS if a <= 28}


class _NoWheelFilter(QObject):
    """Block mouse-wheel changes on sliders, spinboxes, and combos so scrolling Settings tabs never alters values."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False


class BipolarWeightRow(QFrame):
    """Synced bipolar slider + double spinbox + inline reset button for Position Weights (-500..+500) or Role Tilts (-2..+2)."""

    valueChanged = Signal(str, float)
    resetClicked = Signal(str)

    def __init__(
        self,
        attr: str,
        value: float,
        default_val: float,
        *,
        bipolar: bool,
        max_val: float,
        palette: dict[str, Any],
        spin_limit: float | None = None,
        slider_cap: float | None = None,
        decimals: int | None = None,
        step: float | None = None,
        default_label: str = "",
        tooltip: str = "",
        force_modified: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.attr = attr
        self.default_val = default_val
        self.bipolar = bipolar
        self._decimals = (2 if bipolar else 1) if decimals is None else int(decimals)
        self._step = (0.05 if bipolar else 1.0) if step is None else float(step)
        self._spin_limit = (2.0 if bipolar else 500.0) if spin_limit is None else float(spin_limit)
        self._slider_cap = self._spin_limit if slider_cap is None else float(slider_cap)
        self._palette = palette
        self._force_modified = force_modified
        self._blocking = False
        self._scale = 100  # integer slider steps per 1.0 unit

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(8)

        self.name_lbl = QLabel(attr, self)
        self.name_lbl.setMinimumWidth(148)
        self.name_lbl.setMaximumWidth(180)
        if tooltip:
            self.name_lbl.setToolTip(tooltip)
            self.setToolTip(tooltip)
        lay.addWidget(self.name_lbl)

        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        lim = max(100, int(round(max_val * self._scale)))
        if bipolar:
            self.slider.setRange(-lim, lim)
        else:
            self.slider.setRange(0, lim)
        self.slider.setMinimumWidth(140)
        self.slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay.addWidget(self.slider, 1)

        self.spin = QDoubleSpinBox(self)
        self.spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.spin.setLocale(QLocale.c())
        self.spin.setDecimals(self._decimals)
        self.spin.setSingleStep(self._step)
        self.spin.setRange(-self._spin_limit, self._spin_limit) if bipolar else self.spin.setRange(0.0, self._spin_limit)
        self.spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setFixedWidth(94)
        lay.addWidget(self.spin)

        self._no_wheel = _NoWheelFilter(self)
        self.slider.installEventFilter(self._no_wheel)
        self.spin.installEventFilter(self._no_wheel)

        def_str = f"{default_val:+.2f}" if self._decimals >= 2 else f"{default_val:.1f}"
        self.def_lbl = QLabel(default_label or f"def {def_str}", self)
        self.def_lbl.setObjectName("MutedLabel")
        self.def_lbl.setFixedWidth(96)
        lay.addWidget(self.def_lbl)

        self.btn_rst = QPushButton("↺", self)
        self.btn_rst.setToolTip(f"Reset {attr} to {default_label or ('default (' + def_str + ')')}")
        self.btn_rst.setFixedSize(26, 24)
        self.btn_rst.setStyleSheet("padding: 0px;")
        self.btn_rst.clicked.connect(lambda: self.resetClicked.emit(self.attr))
        lay.addWidget(self.btn_rst)

        self.set_value(value)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

    def _update_visuals(self, val: float) -> None:
        modified = (
            bool(self._force_modified)
            if (self._force_modified is not None and abs(val - self.default_val) <= 1e-4)
            else abs(val - self.default_val) > 1e-4
        )
        self.btn_rst.setVisible(modified)
        pal = self._palette
        if self.bipolar:
            if val > 0.005:
                accent = pal.get("good", "#3fb950")
            elif val < -0.005:
                accent = pal.get("bad", "#f85149")
            else:
                accent = pal.get("muted", "#96a4b8")
            self.slider.setStyleSheet(
                f"QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 3px; }}"
                f"QSlider::handle:horizontal {{ width: 13px; height: 13px; margin: -5px 0; border-radius: 7px; background: #fff; border: 2px solid {accent}; }}"
            )
        border = pal.get("warn", "#d29922") if modified else "transparent"
        is_light = pal.get("key") == "daylight"
        hover_bg = "rgba(15, 23, 42, 0.06)" if is_light else "rgba(148, 163, 184, 0.12)"
        hover_bd = pal.get("warn", "#d29922") if modified else ("rgba(15, 23, 42, 0.16)" if is_light else "rgba(148, 163, 184, 0.26)")
        self.setStyleSheet(
            f"BipolarWeightRow {{ border: 1px solid {border}; border-radius: 5px; background: transparent; }}"
            f"BipolarWeightRow:hover {{ background-color: {hover_bg}; border-color: {hover_bd}; }}"
        )

    def _sync_slider_bounds(self, iv: int) -> None:
        max_cap = int(round(self._slider_cap * self._scale))
        if self.bipolar:
            need = min(max_cap, abs(iv))
            if need > self.slider.maximum() or -need < self.slider.minimum():
                lim = max(need, self.slider.maximum())
                self.slider.setRange(-lim, lim)
        elif iv > self.slider.maximum():
            self.slider.setMaximum(min(max_cap, iv))

    def set_value(self, val: float) -> None:
        self._blocking = True
        try:
            self.spin.setValue(val)
            iv = int(round(val * self._scale))
            self._sync_slider_bounds(iv)
            self.slider.setValue(max(self.slider.minimum(), min(self.slider.maximum(), iv)))
            self._update_visuals(val)
        finally:
            self._blocking = False

    def _from_slider(self, iv: int) -> None:
        if self._blocking:
            return
        val = round(iv / self._scale, self._decimals)
        if self._force_modified is not None and abs(val - self.default_val) <= 1e-4:
            self._force_modified = None
        self._blocking = True
        try:
            self.spin.setValue(val)
            self._update_visuals(val)
        finally:
            self._blocking = False
        self.valueChanged.emit(self.attr, val)

    def _from_spin(self, val: float) -> None:
        if self._blocking:
            return
        if self._force_modified is not None and abs(val - self.default_val) <= 1e-4:
            self._force_modified = None
        self._blocking = True
        try:
            iv = int(round(val * self._scale))
            self._sync_slider_bounds(iv)
            self.slider.setValue(max(self.slider.minimum(), min(self.slider.maximum(), iv)))
            self._update_visuals(val)
        finally:
            self._blocking = False
        self.valueChanged.emit(self.attr, float(val))


class CurveCanvasWidget(QWidget):
    """Interactive click-and-drag 20-point attribute response curve editor (values 1..20 -> [0.0..1.0])."""

    curveChanged = Signal(list)

    def __init__(self, palette: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._palette = palette
        self._defaults: list[float] = [i / 19.0 for i in range(20)]
        self._points: list[float] = list(self._defaults)
        self._dragging_idx: int = -1

    def set_curves(self, points: list[float], defaults: list[float]) -> None:
        self._defaults = [float(x) for x in defaults[:20]] if len(defaults) == 20 else [i / 19.0 for i in range(20)]
        self._points = [float(x) for x in points[:20]] if len(points) == 20 else list(self._defaults)
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(42, 16, max(80, self.width() - 60), max(80, self.height() - 44))

    def _pt_to_screen(self, idx: int, val: float, rect: QRectF) -> QPointF:
        x = rect.left() + (idx / 19.0) * rect.width()
        y = rect.bottom() - max(0.0, min(1.0, val)) * rect.height()
        return QPointF(x, y)

    def _update_from_mouse(self, pos: QPointF) -> None:
        rect = self._plot_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return
        idx = int(round(((pos.x() - rect.left()) / rect.width()) * 19.0))
        idx = max(0, min(19, idx))
        val = max(0.0, min(1.0, (rect.bottom() - pos.y()) / rect.height()))
        self._points[idx] = round(val, 4)
        self.update()
        self.curveChanged.emit(list(self._points))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging_idx = 1
            self._update_from_mouse(event.position())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging_idx >= 0 and (event.buttons() & Qt.MouseButton.LeftButton):
            self._update_from_mouse(event.position())
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._dragging_idx = -1
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self._palette
        rect = self._plot_rect()

        # Background frame
        p.fillRect(self.rect(), QColor(pal.get("bg", "#040608")))
        p.setPen(QPen(QColor(pal.get("line", "#1f2937")), 1))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)

        # Gridlines
        grid_pen = QPen(QColor(pal.get("line_soft", "#141b24")), 1, Qt.PenStyle.DashLine)
        label_pen = QPen(QColor(pal.get("muted", "#96a4b8")))
        f_small = QFont(self.font())
        f_small.setPixelSize(10)
        p.setFont(f_small)

        for gy in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = rect.bottom() - gy * rect.height()
            p.setPen(grid_pen)
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(label_pen)
            p.drawText(QRectF(4, y - 8, 34, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{gy:.2f}")

        for attr_v in (1, 5, 10, 15, 20):
            x = rect.left() + ((attr_v - 1) / 19.0) * rect.width()
            p.setPen(grid_pen)
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            p.setPen(label_pen)
            p.drawText(QRectF(x - 14, rect.bottom() + 4, 28, 16), Qt.AlignmentFlag.AlignCenter, str(attr_v))

        # Default dashed curve
        def_path = QPainterPath()
        for i, v in enumerate(self._defaults):
            pt = self._pt_to_screen(i, v, rect)
            def_path.moveTo(pt) if i == 0 else def_path.lineTo(pt)
        p.setPen(QPen(QColor(pal.get("muted", "#96a4b8")), 1.5, Qt.PenStyle.DashLine))
        p.drawPath(def_path)

        # Active curve + area fill
        accent = QColor(pal.get("accent", "#60a5fa"))
        cur_path = QPainterPath()
        fill_path = QPainterPath()
        for i, v in enumerate(self._points):
            pt = self._pt_to_screen(i, v, rect)
            if i == 0:
                cur_path.moveTo(pt)
                fill_path.moveTo(QPointF(pt.x(), rect.bottom()))
                fill_path.lineTo(pt)
            else:
                cur_path.lineTo(pt)
                fill_path.lineTo(pt)
        fill_path.lineTo(QPointF(rect.right(), rect.bottom()))
        fill_path.closeSubpath()

        fill_col = QColor(accent)
        fill_col.setAlpha(38)
        p.fillPath(fill_path, fill_col)
        p.setPen(QPen(accent, 2.2))
        p.drawPath(cur_path)

        # Control dots
        p.setBrush(QColor("#ffffff"))
        p.setPen(QPen(accent, 1.8))
        for i, v in enumerate(self._points):
            pt = self._pt_to_screen(i, v, rect)
            p.drawEllipse(pt, 4.0, 4.0)
        p.end()


class DevAgeCanvasWidget(QWidget):
    """Live Outfield vs Goalkeeper development age curve chart."""

    def __init__(self, palette: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(185)
        self._palette = palette
        self._ages: list[int] = list(range(15, 30))
        self._outfield: list[float] = [1.0] * 15
        self._gk: list[float] = [1.0] * 15
        self._show_gk: bool = True

    def set_series(self, outfield: list[float], gk: list[float], *, show_gk: bool = True) -> None:
        self._outfield = list(outfield)
        self._gk = list(gk)
        self._show_gk = bool(show_gk)
        self.update()

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self._palette
        rect = QRectF(42, 18, max(80, self.width() - 60), max(80, self.height() - 44))
        p.fillRect(self.rect(), QColor(pal.get("bg", "#040608")))
        p.setPen(QPen(QColor(pal.get("line", "#1f2937")), 1))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)

        grid_pen = QPen(QColor(pal.get("line_soft", "#141b24")), 1, Qt.PenStyle.DashLine)
        lbl_pen = QPen(QColor(pal.get("muted", "#96a4b8")))
        f_small = QFont(self.font())
        f_small.setPixelSize(10)
        p.setFont(f_small)

        for gy in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = rect.bottom() - gy * rect.height()
            p.setPen(grid_pen)
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(lbl_pen)
            p.drawText(QRectF(4, y - 8, 34, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(gy * 100)}%")

        n = len(self._ages)
        for i, age in enumerate(self._ages):
            x = rect.left() + (i / max(1, n - 1)) * rect.width()
            if age % 2 == 1 or age == 29:
                p.setPen(lbl_pen)
                p.drawText(QRectF(x - 14, rect.bottom() + 4, 28, 16), Qt.AlignmentFlag.AlignCenter, "29+" if age == 29 else str(age))

        def _draw_line(vals: list[float], color: QColor, dashed: bool = False) -> None:
            path = QPainterPath()
            for i, v in enumerate(vals):
                x = rect.left() + (i / max(1, len(vals) - 1)) * rect.width()
                y = rect.bottom() - max(0.0, min(1.0, v)) * rect.height()
                path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
            pen = QPen(color, 2.2, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
            p.setPen(pen)
            p.drawPath(path)

        _draw_line(self._outfield, QColor(pal.get("accent", "#60a5fa")), False)
        if self._show_gk:
            _draw_line(self._gk, QColor(pal.get("good", "#3fb950")), True)

        # Legend
        if self._show_gk:
            p.setPen(QColor(pal.get("accent", "#60a5fa")))
            p.drawText(QRectF(rect.right() - 190, 4, 90, 14), Qt.AlignmentFlag.AlignRight, "— Outfield")
            p.setPen(QColor(pal.get("good", "#3fb950")))
            p.drawText(QRectF(rect.right() - 95, 4, 95, 14), Qt.AlignmentFlag.AlignRight, "-- GK (shifted)")
        else:
            p.setPen(QColor(pal.get("accent", "#60a5fa")))
            p.drawText(QRectF(rect.right() - 120, 4, 120, 14), Qt.AlignmentFlag.AlignRight, "— All Positions")
        p.end()


class CustomSynergiesDialog(QDialog):
    """Clean, compact manager for user-defined multi-attribute synergies (A × B × C…)."""

    def __init__(
        self,
        existing: list[dict[str, Any]],
        palette: dict[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Custom Attribute Synergies")
        self.resize(660, 470)
        self._palette = palette
        self._synergies: list[dict[str, Any]] = copy.deepcopy(normalize_custom_synergies(existing))
        self._checked_attrs: list[str] = []

        # Build clean deduplicated attribute catalog (Outfield + GK + extras like Weak Foot & Position Familiarity)
        out_set = {a for a in CUSTOMIZABLE_OUTFIELD_ATTRS if a != "PacAccSynergy"}
        gk_set = {a for a in CUSTOMIZABLE_GK_ATTRS if a != "PacAccSynergy"}
        self._out_only = out_set - gk_set
        self._gk_only = gk_set - out_set
        all_attrs = sorted(out_set | gk_set, key=lambda s: (0 if s in (POS_FAMILIARITY_ATTR, "Weak Foot") else 1, s.lower()))
        self._all_attrs = all_attrs

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        intro = QLabel(
            "Combine 2–8 attributes multiplicatively (e.g. Pace × Acceleration × Stamina). "
            "Each synergy automatically appears in Weights & Roles (for weighting) and Curves (1–20) (for curve shaping).",
            self,
        )
        intro.setObjectName("MutedLabel")
        intro.setWordWrap(True)
        root.addWidget(intro)

        cols = QHBoxLayout()
        cols.setSpacing(12)

        # Left column: Create New Synergy
        left_card = QFrame(self)
        left_card.setObjectName("Card")
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(7)

        lt = QLabel("Create Synergy", left_card)
        lt.setObjectName("CardTitle")
        ll.addWidget(lt)

        self.le_attr_search = QLineEdit(left_card)
        self.le_attr_search.setPlaceholderText("Filter attributes…")
        self.le_attr_search.textChanged.connect(self._rebuild_attr_list)
        ll.addWidget(self.le_attr_search)

        self.attr_list = QListWidget(left_card)
        self.attr_list.setMouseTracking(True)
        self.attr_list.viewport().setMouseTracking(True)
        self.attr_list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.attr_list.itemClicked.connect(self._on_attr_row_clicked)
        self.attr_list.itemChanged.connect(self._on_attr_toggled)
        ll.addWidget(self.attr_list, 1)

        self.lbl_formula = QLabel("Pick 2 or more attributes above", left_card)
        self.lbl_formula.setObjectName("Pill")
        self.lbl_formula.setWordWrap(True)
        ll.addWidget(self.lbl_formula)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        self.le_name = QLineEdit(left_card)
        self.le_name.setPlaceholderText("Optional name (auto if blank)")
        self.cb_pool = QComboBox(left_card)
        self.cb_pool.addItem("Auto Pool", "auto")
        self.cb_pool.addItem("Outfield & GK", "both")
        self.cb_pool.addItem("Outfield Only", "outfield")
        self.cb_pool.addItem("GK Only", "gk")
        self.cb_pool.setToolTip(
            format_tooltip_html(
                "Synergy Pool",
                "Controls whether this synergy appears in Outfield, Goalkeeper, or Both weight & curve lists.\n"
                "Auto Pool automatically detects the right pool from the attributes you picked.",
            )
        )
        name_row.addWidget(self.le_name, 1)
        name_row.addWidget(self.cb_pool)
        ll.addLayout(name_row)

        add_row = QHBoxLayout()
        self.btn_clear_pick = QPushButton("Clear Picks", left_card)
        self.btn_clear_pick.clicked.connect(self._clear_picks)
        self.btn_add = QPushButton("+ Add Synergy", left_card)
        self.btn_add.setProperty("variant", "primary")
        self.btn_add.setEnabled(False)
        self.btn_add.clicked.connect(self._add_synergy)
        add_row.addWidget(self.btn_clear_pick)
        add_row.addStretch(1)
        add_row.addWidget(self.btn_add)
        ll.addLayout(add_row)
        cols.addWidget(left_card, 1)

        # Right column: Existing Synergies
        right_card = QFrame(self)
        right_card.setObjectName("Card")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(10, 10, 10, 10)
        rl.setSpacing(7)

        rt = QLabel("Active Custom Synergies", right_card)
        rt.setObjectName("CardTitle")
        rl.addWidget(rt)

        builtin = QLabel("Built-in: PacAccSynergy (Pace × Acceleration) is always available in Weights & Curves.", right_card)
        builtin.setObjectName("MutedLabel")
        builtin.setWordWrap(True)
        rl.addWidget(builtin)

        self.syn_list = QListWidget(right_card)
        self.syn_list.setMouseTracking(True)
        self.syn_list.viewport().setMouseTracking(True)
        self.syn_list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.syn_list.itemSelectionChanged.connect(self._sync_remove_btn)
        rl.addWidget(self.syn_list, 1)

        rem_row = QHBoxLayout()
        rem_row.addStretch(1)
        self.btn_remove = QPushButton("Remove Selected", right_card)
        self.btn_remove.setProperty("variant", "danger")
        self.btn_remove.setEnabled(False)
        self.btn_remove.clicked.connect(self._remove_selected)
        rem_row.addWidget(self.btn_remove)
        rl.addLayout(rem_row)
        cols.addWidget(right_card, 1)

        root.addLayout(cols, 1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_cancel = QPushButton("Cancel", self)
        btn_done = QPushButton("Done", self)
        btn_done.setProperty("variant", "primary")
        btn_cancel.clicked.connect(self.reject)
        btn_done.clicked.connect(self.accept)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_done)
        root.addLayout(foot)

        self._rebuild_attr_list()
        self._rebuild_syn_list()

    def _rebuild_attr_list(self) -> None:
        q = self.le_attr_search.text().strip().lower()
        checked_set = set(self._checked_attrs)
        self.attr_list.blockSignals(True)
        self.attr_list.clear()
        for attr in self._all_attrs:
            if q and q not in attr.lower():
                continue
            tag = " [GK]" if attr in self._gk_only else (" [Out]" if attr in self._out_only else "")
            it = QListWidgetItem(f"{attr}{tag}")
            it.setData(Qt.ItemDataRole.UserRole, attr)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if attr in checked_set else Qt.CheckState.Unchecked)
            self.attr_list.addItem(it)
        self.attr_list.blockSignals(False)

    def _on_attr_row_clicked(self, item: QListWidgetItem) -> None:
        # Clicking anywhere on the row label outside the checkbox toggles its check state (DPI/zoom-aware)
        pos = self.attr_list.viewport().mapFromGlobal(self.attr_list.cursor().pos())
        rect = self.attr_list.visualItemRect(item)
        opt = QStyleOptionViewItem()
        self.attr_list.initViewItemOption(opt)
        opt.rect = rect
        opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        cb_rect = self.attr_list.style().subElementRect(
            QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, self.attr_list
        )
        if not cb_rect.adjusted(-3, -3, 3, 3).contains(pos):
            item.setCheckState(
                Qt.CheckState.Unchecked
                if item.checkState() == Qt.CheckState.Checked
                else Qt.CheckState.Checked
            )

    def _on_attr_toggled(self, item: QListWidgetItem) -> None:
        attr = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not attr:
            return
        if item.checkState() == Qt.CheckState.Checked:
            if attr not in self._checked_attrs:
                if len(self._checked_attrs) >= 8:
                    self.attr_list.blockSignals(True)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self.attr_list.blockSignals(False)
                    return
                self._checked_attrs.append(attr)
        else:
            if attr in self._checked_attrs:
                self._checked_attrs.remove(attr)
        self._update_formula_preview()

    def _update_formula_preview(self) -> None:
        n = len(self._checked_attrs)
        if n < 2:
            if n == 0:
                self.lbl_formula.setText("Pick 2–8 attributes above")
            else:
                self.lbl_formula.setText(f"{self._checked_attrs[0]} × … (pick at least 1 more)")
            self.btn_add.setEnabled(False)
        else:
            self.lbl_formula.setText(" × ".join(self._checked_attrs))
            self.btn_add.setEnabled(True)

    def _clear_picks(self) -> None:
        self._checked_attrs.clear()
        self.le_name.clear()
        self._rebuild_attr_list()
        self._update_formula_preview()

    def _resolve_pool(self, attrs: list[str]) -> str:
        has_gk_only = any(a in self._gk_only for a in attrs)
        has_out_only = any(a in self._out_only for a in attrs)
        if has_gk_only and has_out_only:
            return ""
        choice = str(self.cb_pool.currentData() or "auto")
        if choice == "gk" and not has_out_only:
            return "gk"
        if choice == "outfield" and not has_gk_only:
            return "outfield"
        if choice == "both" and not has_gk_only and not has_out_only:
            return "both"
        if has_gk_only:
            return "gk"
        if has_out_only:
            return "outfield"
        return "both"

    def _add_synergy(self, *, silent: bool = False) -> bool:
        if len(self._checked_attrs) < 2:
            return False
        attrs = list(self._checked_attrs)
        pool = self._resolve_pool(attrs)
        if not pool:
            if not silent:
                QMessageBox.warning(
                    self,
                    "Incompatible Attributes",
                    "Cannot mix Outfield-only [Out] and Goalkeeper-only [GK] attributes in the same synergy.",
                )
            return False
        raw_name = self.le_name.text().strip()
        if not raw_name:
            parts = [SHORT_LABEL.get(a, _SHORT_EXTRA_LABELS.get(a, a[:4])) for a in attrs]
            raw_name = "×".join(parts) + " Syn"
        candidate = {"name": raw_name, "attrs": attrs, "pool": pool}
        existing_names = {s["name"].lower() for s in self._synergies}
        if raw_name.lower() in existing_names:
            if not silent:
                QMessageBox.warning(self, "Duplicate Name", f"A custom synergy named '{raw_name}' already exists.")
            return False
        normalized = normalize_custom_synergies(self._synergies + [candidate])
        if len(normalized) == len(self._synergies):
            if not silent:
                QMessageBox.warning(
                    self,
                    "Invalid Synergy",
                    "That name conflicts with a built-in attribute/synergy or uses incompatible attributes. Try another name.",
                )
            return False
        self._synergies = normalized
        self._clear_picks()
        self._rebuild_syn_list()
        return True

    def accept(self) -> None:
        # If user checked 2+ attributes and clicked Done directly, auto-add and validate instead of silently discarding
        if len(self._checked_attrs) >= 2:
            if not self._add_synergy(silent=False):
                return
        super().accept()

    def _rebuild_syn_list(self) -> None:
        self.syn_list.clear()
        pool_lbls = {"both": "Outfield & GK", "outfield": "Outfield", "gk": "GK"}
        for s in self._synergies:
            formula = " × ".join(s["attrs"])
            pl = pool_lbls.get(s.get("pool", "both"), "Outfield & GK")
            it = QListWidgetItem(f"{s['name']}\n  {formula}  [{pl}]")
            it.setData(Qt.ItemDataRole.UserRole, s["name"])
            self.syn_list.addItem(it)
        self._sync_remove_btn()

    def _sync_remove_btn(self) -> None:
        self.btn_remove.setEnabled(self.syn_list.currentItem() is not None)

    def _remove_selected(self) -> None:
        it = self.syn_list.currentItem()
        if it is None:
            return
        name = str(it.data(Qt.ItemDataRole.UserRole) or "")
        self._synergies = [s for s in self._synergies if s["name"] != name]
        self._rebuild_syn_list()

    def synergies(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._synergies)


class SettingsDialog(QDialog):
    """Full 8-tab Settings & Formulas dialog with calm single-focus tabs, live status pill, synced sliders, interactive QPainter 1-20 & Dev Age curves, Privacy & Masking, Display, and Files & Engine."""

    settingsApplied = Signal(dict)
    weighingsChanged = Signal()

    def __init__(
        self,
        state: Any,
        status_payload: dict[str, Any],
        palette: dict[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings & Formulas")
        screen = parent.screen() if parent is not None else None
        if screen is not None:
            av = screen.availableGeometry()
            self.resize(min(1120, av.width() - 40), min(700, av.height() - 48))
        else:
            self.resize(1080, 680)
        self.setMinimumSize(860, 560)
        self.state = state
        self.status = copy.deepcopy(status_payload)
        self.palette = palette

        cfg = self.status.get("config", {})
        self.dwrs_cfg = copy.deepcopy(cfg.get("dwrs", {}))
        self.dev_cfg = copy.deepcopy(cfg.get("development", {}))
        self.priv_cfg = copy.deepcopy(cfg.get("privacy", {}))
        if self.dwrs_cfg.get("include_hidden_hg", True) and self.priv_cfg.get("exclude_hidden_from_ratings"):
            self.priv_cfg["exclude_hidden_from_ratings"] = False
        self.ui_cfg = copy.deepcopy(cfg.get("ui", {}))
        self.facepack_dir = str(cfg.get("facepack_dir") or "")
        self.save_parser_mode = str(cfg.get("save_parser_mode") or "rust").strip().lower()
        if self.save_parser_mode not in ("rust", "python"):
            self.save_parser_mode = "rust"
        self.save_parser_info = copy.deepcopy(self.status.get("save_parser") or {})

        self.pos_meta = copy.deepcopy(self.status.get("position_weights", {}))
        self.curve_meta = copy.deepcopy(self.status.get("attribute_curves", {}))
        self.role_meta = copy.deepcopy(self.status.get("role_mods", {}))

        try:
            self._preserved_min_pos: int = max(1, min(20, int(self.dwrs_cfg.get("min_position_rating", 15))))
        except (TypeError, ValueError):
            self._preserved_min_pos = 15
        self.custom_weights: dict[str, dict[str, float]] = copy.deepcopy(self.dwrs_cfg.get("custom_weights") or {})
        self.custom_curves: dict[str, dict[str, list[float]]] = copy.deepcopy(self.dwrs_cfg.get("custom_curves") or {})
        self.custom_role_mods: dict[str, dict[str, float]] = copy.deepcopy(self.dwrs_cfg.get("custom_role_mods") or {})
        self.custom_role_weights: dict[str, dict[str, float]] = copy.deepcopy(self.dwrs_cfg.get("custom_role_weights") or {})
        self.custom_role_familiarity: dict[str, float] = normalize_custom_role_familiarity(
            self.dwrs_cfg.get("custom_role_familiarity")
        )
        self.custom_synergies: list[dict[str, Any]] = normalize_custom_synergies(
            self.dwrs_cfg.get("custom_synergies")
        )

        self._cur_curve_pool = "outfield"
        self._cur_curve_attr = ""
        self._committing_inputs = False
        self._weights_rows_dirty = False
        self._prev_dev_mode: str = str(self.dev_cfg.get("dev_mode", "empirical"))
        self._curve_spins: list[QDoubleSpinBox] = []
        self._age_spins: dict[str, QDoubleSpinBox] = {}
        self._priv_hidden_checks: dict[str, QCheckBox] = {}
        self._weighing_presets: list[dict[str, Any]] = list(self.status.get("weighings", {}).get("presets", []))

        self._no_wheel_filter = _NoWheelFilter(self)
        self._build_ui()
        self._install_no_wheel_on_inputs()
        self._load_all_controls()
        self._update_status_pill()

    def _install_no_wheel_on_inputs(self) -> None:
        for cls in (QSlider, QSpinBox, QDoubleSpinBox, QComboBox):
            for w in self.findChildren(cls):
                w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                w.installEventFilter(self._no_wheel_filter)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Top header with live status pill
        hdr = QHBoxLayout()
        title = QLabel("Settings & Formulas", self)
        title.setObjectName("BrandTitle")
        self.status_pill = QLabel("", self)
        self.status_pill.setObjectName("PillOk")
        hdr.addWidget(title)
        hdr.addSpacing(10)
        hdr.addWidget(self.status_pill)
        hdr.addStretch(1)
        root.addLayout(hdr)

        # 8 calm, single-focus tabs (escaped && for Qt tab mnemonics; concise titles fit on one row with zero scroll arrows)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_tab_formulas(), "Ratings")
        self.tabs.addTab(self._build_tab_weights(), "Weights && Roles")
        self.tabs.addTab(self._build_tab_curves(), "Curves (1–20)")
        self.tabs.addTab(self._build_tab_development(), "Development")
        self.tabs.addTab(self._build_tab_dev_age(), "Dev Age")
        self.tabs.addTab(self._build_tab_privacy(), "Privacy")
        self.tabs.addTab(self._build_tab_theme(), "Display")
        self.tabs.addTab(self._build_tab_system(), "Files && Engine")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # Footer: exported_weighings bar + actions
        wbar = QFrame(self)
        wbar.setObjectName("Card")
        wl = QHBoxLayout(wbar)
        wl.setContentsMargins(10, 6, 10, 6)
        wl.setSpacing(6)
        wl.addWidget(QLabel("Weighing Presets:", wbar))
        self.cb_weighing = QComboBox(wbar)
        self.cb_weighing.setMinimumWidth(190)
        wl.addWidget(self.cb_weighing, 1)
        self.btn_w_export = QPushButton("Export…", wbar)
        self.btn_w_import = QPushButton("Import && Apply", wbar)
        self.btn_w_file = QPushButton("From File…", wbar)
        self.btn_w_del = QPushButton("Delete", wbar)
        self.btn_w_del.setProperty("variant", "danger")
        self.btn_w_folder = QPushButton("Open Folder", wbar)
        for b in (self.btn_w_export, self.btn_w_import, self.btn_w_file, self.btn_w_del, self.btn_w_folder):
            wl.addWidget(b)
        self.btn_w_export.clicked.connect(self._export_weighing)
        self.btn_w_import.clicked.connect(self._import_weighing_selected)
        self.btn_w_file.clicked.connect(self._import_weighing_file)
        self.btn_w_del.clicked.connect(self._delete_weighing)
        self.btn_w_folder.clicked.connect(self._open_weighings_folder)
        root.addWidget(wbar)

        # Bottom action buttons
        foot = QHBoxLayout()
        self.btn_verify = QPushButton("Verify Math", self)
        self.btn_reset = QPushButton("Reset Defaults", self)
        self.btn_reset.setProperty("variant", "danger")
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_save = QPushButton("Save && Apply", self)
        self.btn_save.setProperty("variant", "primary")
        self.btn_verify.clicked.connect(self._run_verify_math)
        self.btn_reset.clicked.connect(self._reset_formula_defaults)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._save_and_apply)
        foot.addWidget(self.btn_verify)
        foot.addWidget(self.btn_reset)
        foot.addStretch(1)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_save)
        root.addLayout(foot)

    # ── Tab 1: Formulas ──────────────────────────────────────────────
    def _build_tab_formulas(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # DWRS card
        c1 = QFrame(w)
        c1.setObjectName("Card")
        l1 = QVBoxLayout(c1)
        l1.setSpacing(8)
        t1 = QLabel("Player Rating Model (DWRS)", c1)
        t1.setObjectName("CardTitle")
        l1.addWidget(t1)

        g1 = QGridLayout()
        g1.setHorizontalSpacing(12)
        g1.setVerticalSpacing(6)
        self.cb_rating_mode = QComboBox(c1)
        _mode_items = (
            ("FM27 Positional (Default)", "strict"),
            ("FM27 Positional + Role Mix (79 roles)", "empirical"),
            ("FM26 Classic (Role Share + Key/Pref)", "legacy"),
            ("Positional Blank (All 0 — Manual)", "positional_blank"),
            ("Role-Only Blank (All 0 — Manual)", "role_blank"),
        )
        _tip_col = "#60a5fa" if self.palette.get("key") != "daylight" else "#1d4ed8"
        for m_lbl, m_key in _mode_items:
            self.cb_rating_mode.addItem(m_lbl, m_key)
            idx = self.cb_rating_mode.count() - 1
            t_title, t_body = RATING_MODE_TOOLTIPS[m_key]
            self.cb_rating_mode.setItemData(
                idx,
                format_tooltip_html(t_title, t_body, title_color=_tip_col),
                Qt.ItemDataRole.ToolTipRole,
            )
        self.cb_rating_mode.currentIndexChanged.connect(self._on_rating_mode_changed)

        self.lbl_rating_info = QLabel("", c1)
        self.lbl_rating_info.setObjectName("MutedLabel")
        self.lbl_rating_info.setWordWrap(True)

        self.chk_hidden_hg = QCheckBox("Include Hidden Match Attributes (Consistency, Important Matches, Pressure, Professionalism)", c1)
        self.chk_hidden_hg.toggled.connect(self._on_hidden_hg_toggled)

        # Global Position Familiarity Boost row (default 0.0 = off; scope: Both / Positions Only / Roles Only)
        self.pos_fam_box = QFrame(c1)
        self.pos_fam_box.setObjectName("SettingRow")
        self.pos_fam_box.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.pos_fam_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        pf_lay = QHBoxLayout(self.pos_fam_box)
        pf_lay.setContentsMargins(6, 4, 6, 4)
        pf_lay.setSpacing(8)
        self._pos_fam_syncing = False

        fam_boost_tip = format_tooltip_html(
            "Global Position Familiarity Boost (Default: 0.0 — Off)",
            "Applies a global Position Familiarity weight across your chosen scope:\n"
            "• Both: applies to both 10 Position Groups and 79 Individual Roles\n"
            "• Positions Only: applies only to Positional ratings (FM27 Positional, Positional Blank, & Drawer Positional Ratings)\n"
            "• Roles Only: applies only to Individual Role ratings (Positional + Role Mix, Role-Only Blank, FM26 Classic, & Role-Only profiles)\n\n"
            "Individual Override Rule:\n"
            "If you also set a different 'Position Familiarity' weight for a specific Position Group or Role in Weights & Roles, "
            "that individual setting overrides this global value for that position or role (setting an individual position/role to 0 overrides a non-zero global boost).\n\n"
            "Tip: Drag the slider for quick -100 to +100 adjustments, or type any value into the input box (up to ±1,000,000). "
            "Shape how 1–20 familiarity scores in Curves (1–20) → Position Familiarity.",
            title_color=_tip_col,
        )
        self.lbl_pos_fam = QLabel("Global Position Familiarity Boost:", self.pos_fam_box)
        self.lbl_pos_fam.setToolTip(fam_boost_tip)
        self.sl_pos_fam = QSlider(Qt.Orientation.Horizontal, self.pos_fam_box)
        self.sl_pos_fam.setRange(-100, 100)
        self.sl_pos_fam.setMinimumWidth(130)
        self.sl_pos_fam.setToolTip(fam_boost_tip)
        self.sp_pos_fam = QDoubleSpinBox(self.pos_fam_box)
        self.sp_pos_fam.setRange(-POS_FAMILIARITY_MAX, POS_FAMILIARITY_MAX)
        self.sp_pos_fam.setDecimals(1)
        self.sp_pos_fam.setSingleStep(5.0)
        self.sp_pos_fam.setFixedWidth(94)
        self.sp_pos_fam.setLocale(QLocale.c())
        self.sp_pos_fam.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.sp_pos_fam.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_pos_fam.setToolTip(fam_boost_tip)
        self.cb_pos_fam_scope = QComboBox(self.pos_fam_box)
        self.cb_pos_fam_scope.addItem("Both (Positions & Roles)", "both")
        self.cb_pos_fam_scope.addItem("Positions Only", "positions")
        self.cb_pos_fam_scope.addItem("Roles Only", "roles")
        self.cb_pos_fam_scope.setToolTip(fam_boost_tip)
        self.btn_pos_fam_reset = QPushButton("↺", self.pos_fam_box)
        self.btn_pos_fam_reset.setFixedSize(26, 24)
        self.btn_pos_fam_reset.setStyleSheet("padding: 0px;")
        self.btn_pos_fam_reset.setToolTip("Reset Global Position Familiarity Boost to 0.0 (Off)")
        self.btn_pos_fam_reset.clicked.connect(self._reset_global_pos_fam)
        self.sl_pos_fam.valueChanged.connect(self._on_pos_fam_slider)
        self.sp_pos_fam.valueChanged.connect(self._on_pos_fam_spin)
        self.cb_pos_fam_scope.currentIndexChanged.connect(self._on_pos_fam_scope_changed)

        pf_lay.addWidget(self.lbl_pos_fam)
        pf_lay.addWidget(self.sl_pos_fam, 1)
        pf_lay.addWidget(self.sp_pos_fam)
        pf_lay.addWidget(self.cb_pos_fam_scope)
        pf_lay.addWidget(self.btn_pos_fam_reset)

        # Shared Role Share / Tilt Scale container (visible in FM27 Role-Adjusted & FM26 Classic)
        self.role_share_box = QFrame(c1)
        self.role_share_box.setObjectName("RoleShareWrap")
        self.role_share_box.setStyleSheet("QFrame#RoleShareWrap { background: transparent; border: none; }")
        rs_outer = QHBoxLayout(self.role_share_box)
        rs_outer.setContentsMargins(0, 4, 0, 2)
        rs_outer.setSpacing(8)
        rs_rows = QVBoxLayout()
        rs_rows.setContentsMargins(0, 0, 0, 0)
        rs_rows.setSpacing(4)
        self._share_syncing = False

        rs_row1 = QFrame(self.role_share_box)
        rs_row1.setObjectName("SettingRow")
        rs_row1.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        rs_row1.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        r1l = QHBoxLayout(rs_row1)
        r1l.setContentsMargins(6, 3, 6, 3)
        r1l.setSpacing(10)
        self.lbl_role_share = QLabel("Outfield Role Share:", rs_row1)
        self.lbl_role_share.setMinimumWidth(148)
        self.sl_role_share = QSlider(Qt.Orientation.Horizontal, rs_row1)
        self.sl_role_share.setRange(0, 95)
        self.sl_role_share.setMinimumWidth(140)
        self.sp_role_share = QDoubleSpinBox(rs_row1)
        self.sp_role_share.setRange(0.0, 0.95)
        self.sp_role_share.setDecimals(2)
        self.sp_role_share.setSingleStep(0.01)
        self.sp_role_share.setFixedWidth(72)
        self.lbl_role_share_badge = QLabel("", rs_row1)
        self.lbl_role_share_badge.setMinimumWidth(132)
        r1l.addWidget(self.lbl_role_share)
        r1l.addWidget(self.sl_role_share, 1)
        r1l.addWidget(self.sp_role_share)
        r1l.addWidget(self.lbl_role_share_badge)

        rs_row2 = QFrame(self.role_share_box)
        rs_row2.setObjectName("SettingRow")
        rs_row2.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        rs_row2.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        r2l = QHBoxLayout(rs_row2)
        r2l.setContentsMargins(6, 3, 6, 3)
        r2l.setSpacing(10)
        self.lbl_gk_role_share = QLabel("GK Role Share:", rs_row2)
        self.lbl_gk_role_share.setMinimumWidth(148)
        self.sl_gk_role_share = QSlider(Qt.Orientation.Horizontal, rs_row2)
        self.sl_gk_role_share.setRange(0, 95)
        self.sl_gk_role_share.setMinimumWidth(140)
        self.sp_gk_role_share = QDoubleSpinBox(rs_row2)
        self.sp_gk_role_share.setRange(0.0, 0.95)
        self.sp_gk_role_share.setDecimals(2)
        self.sp_gk_role_share.setSingleStep(0.01)
        self.sp_gk_role_share.setFixedWidth(72)
        self.lbl_gk_role_share_badge = QLabel("", rs_row2)
        self.lbl_gk_role_share_badge.setMinimumWidth(132)
        r2l.addWidget(self.lbl_gk_role_share)
        r2l.addWidget(self.sl_gk_role_share, 1)
        r2l.addWidget(self.sp_gk_role_share)
        r2l.addWidget(self.lbl_gk_role_share_badge)

        rs_rows.addWidget(rs_row1)
        rs_rows.addWidget(rs_row2)
        self.btn_share_1to1 = QPushButton("Normal 1:1", self.role_share_box)
        self.btn_share_1to1.clicked.connect(self._reset_role_shares_1to1)
        rs_outer.addLayout(rs_rows, 1)
        rs_outer.addWidget(self.btn_share_1to1, 0, Qt.AlignmentFlag.AlignVCenter)

        # Legacy-only Key / Preferable multipliers container (FM26 Classic only)
        self.legacy_box = QWidget(c1)
        lg = QGridLayout(self.legacy_box)
        lg.setContentsMargins(0, 4, 0, 0)
        self.sp_key_factor = QDoubleSpinBox(self.legacy_box)
        self.sp_key_factor.setRange(1.0, 4.0)
        self.sp_key_factor.setSingleStep(0.1)
        self.sp_pref_factor = QDoubleSpinBox(self.legacy_box)
        self.sp_pref_factor.setRange(1.0, 4.0)
        self.sp_pref_factor.setSingleStep(0.1)
        for sp in (self.sp_role_share, self.sp_gk_role_share, self.sp_key_factor, self.sp_pref_factor):
            sp.setLocale(QLocale.c())
            sp.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_key_factor.valueChanged.connect(self._update_status_pill)
        self.sp_pref_factor.valueChanged.connect(self._update_status_pill)
        self.sl_role_share.valueChanged.connect(lambda iv: self._on_share_slider("out", iv))
        self.sp_role_share.valueChanged.connect(lambda v: self._on_share_spin("out", v))
        self.sl_gk_role_share.valueChanged.connect(lambda iv: self._on_share_slider("gk", iv))
        self.sp_gk_role_share.valueChanged.connect(lambda v: self._on_share_spin("gk", v))
        lbl_kf = QLabel("Key Attribute Multiplier:", self.legacy_box)
        lbl_pf = QLabel("Preferable Multiplier:", self.legacy_box)
        kf_tip = format_tooltip_html(
            "Key Attribute Multiplier (FM26 Classic)",
            "Multiplies base attribute weight for attributes marked as Key in a role's FM26 definition (default 1.50×).",
        )
        pf_tip = format_tooltip_html(
            "Preferable Multiplier (FM26 Classic)",
            "Multiplies base attribute weight for attributes marked as Preferable in a role's FM26 definition (default 1.20×).",
        )
        lbl_kf.setToolTip(kf_tip)
        self.sp_key_factor.setToolTip(kf_tip)
        lbl_pf.setToolTip(pf_tip)
        self.sp_pref_factor.setToolTip(pf_tip)
        lg.addWidget(lbl_kf, 0, 0)
        lg.addWidget(self.sp_key_factor, 0, 1)
        lg.addWidget(lbl_pf, 0, 2)
        lg.addWidget(self.sp_pref_factor, 0, 3)

        g1.addWidget(QLabel("Rating Model:"), 0, 0)
        g1.addWidget(self.cb_rating_mode, 0, 1)
        g1.setColumnStretch(1, 1)
        l1.addLayout(g1)
        l1.addWidget(self.lbl_rating_info)
        l1.addWidget(self.chk_hidden_hg)
        l1.addWidget(self.pos_fam_box)
        l1.addWidget(self.role_share_box)
        l1.addWidget(self.legacy_box)
        lay.addWidget(c1)
        lay.addStretch(1)
        scroll.setWidget(w)
        return scroll

    # ── Tab 4: Development Model ─────────────────────────────────────
    def _build_tab_development(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        c2 = QFrame(w)
        c2.setObjectName("Card")
        l2 = QVBoxLayout(c2)
        l2.setContentsMargins(14, 12, 14, 12)
        l2.setSpacing(10)
        t2 = QLabel("Development Probability & Projected CA", c2)
        t2.setObjectName("CardTitle")
        l2.addWidget(t2)

        g2 = QGridLayout()
        g2.setHorizontalSpacing(14)
        g2.setVerticalSpacing(10)
        self.cb_dev_mode = QComboBox(c2)
        self.cb_dev_mode.addItem("FM27 Empirical (Default)", "empirical")
        self.cb_dev_mode.addItem("Classic Age-Table", "legacy")
        self.cb_dev_mode.currentIndexChanged.connect(self._on_dev_mode_changed)

        self.lbl_dev_info = QLabel("", c2)
        self.lbl_dev_info.setObjectName("MutedLabel")
        self.lbl_dev_info.setWordWrap(True)

        self.chk_gap_aware = QCheckBox("Use Gap-Aware Mode for primary Dev%", c2)
        self.chk_gap_aware.toggled.connect(self._update_status_pill)
        self.sp_prof_w = QDoubleSpinBox(c2)
        self.sp_amb_w = QDoubleSpinBox(c2)
        self.sp_det_w = QDoubleSpinBox(c2)
        self.sp_wor_w = QDoubleSpinBox(c2)
        self.sp_gk_shift = QDoubleSpinBox(c2)
        self.sp_ca_scale = QDoubleSpinBox(c2)
        self.sp_nat_bonus = QDoubleSpinBox(c2)
        self.sp_inj_pen = QDoubleSpinBox(c2)

        for sp in (self.sp_prof_w, self.sp_amb_w, self.sp_det_w, self.sp_wor_w):
            sp.setRange(0.0, 2.0)
            sp.setSingleStep(0.05)
        self.sp_gk_shift.setRange(0.0, 6.0)
        self.sp_gk_shift.setSingleStep(0.5)
        self.sp_ca_scale.setRange(5.0, 40.0)
        self.sp_ca_scale.setSingleStep(1.0)
        self.sp_nat_bonus.setRange(0.0, 0.5)
        self.sp_nat_bonus.setSingleStep(0.01)
        self.sp_inj_pen.setRange(0.0, 0.5)
        self.sp_inj_pen.setSingleStep(0.01)

        for sp in (self.sp_prof_w, self.sp_amb_w, self.sp_det_w, self.sp_wor_w, self.sp_gk_shift, self.sp_ca_scale, self.sp_nat_bonus, self.sp_inj_pen):
            sp.setLocale(QLocale.c())
            sp.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.valueChanged.connect(self._on_dev_knob_changed)

        g2.addWidget(QLabel("Development Model:"), 0, 0)
        g2.addWidget(self.cb_dev_mode, 0, 1)
        g2.addWidget(self.chk_gap_aware, 0, 2, 1, 2)
        g2.addWidget(QLabel("Professionalism Weight:"), 1, 0)
        g2.addWidget(self.sp_prof_w, 1, 1)
        g2.addWidget(QLabel("Ambition Weight:"), 1, 2)
        g2.addWidget(self.sp_amb_w, 1, 3)
        g2.addWidget(QLabel("Determination Weight:"), 2, 0)
        g2.addWidget(self.sp_det_w, 2, 1)
        g2.addWidget(QLabel("Work Rate Weight:"), 2, 2)
        g2.addWidget(self.sp_wor_w, 2, 3)
        g2.addWidget(QLabel("GK Age Shift (years):"), 3, 0)
        g2.addWidget(self.sp_gk_shift, 3, 1)
        g2.addWidget(QLabel("Annual CA Scale:"), 3, 2)
        g2.addWidget(self.sp_ca_scale, 3, 3)
        g2.addWidget(QLabel("Natural Fitness Bonus:"), 4, 0)
        g2.addWidget(self.sp_nat_bonus, 4, 1)
        g2.addWidget(QLabel("Injury Proneness Penalty:"), 4, 2)
        g2.addWidget(self.sp_inj_pen, 4, 3)

        l2.addLayout(g2)
        l2.addWidget(self.lbl_dev_info)
        lay.addWidget(c2)
        lay.addStretch(1)
        scroll.setWidget(w)
        return scroll

    # ── Tab 2: Position & Role Weights ───────────────────────────────
    def _build_tab_weights(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.btn_mode_pos = QPushButton("10 Position Groups", w)
        self.btn_mode_role = QPushButton("79 Individual Roles", w)
        self.btn_mode_pos.setCheckable(True)
        self.btn_mode_role.setCheckable(True)
        self.btn_mode_pos.setChecked(True)
        self.btn_mode_pos.clicked.connect(lambda: self._switch_weight_mode("pos"))
        self.btn_mode_role.clicked.connect(lambda: self._switch_weight_mode("role"))

        self.cb_weight_target = QComboBox(w)
        self.cb_weight_target.setMinimumWidth(260)
        self.cb_weight_target.setMaxVisibleItems(16)
        self.cb_weight_target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._weight_target_delegate = _WeightTargetDelegate(self.palette, self.cb_weight_target)
        self.cb_weight_target.setItemDelegate(self._weight_target_delegate)
        self.cb_weight_target.currentIndexChanged.connect(self._render_weight_rows)

        self.btn_zero_group = QPushButton("Set All to 0", w)
        self.btn_zero_group.clicked.connect(self._zero_current_weight_target)

        self.btn_rst_group = QPushButton("Reset Selected", w)
        self.btn_rst_group.clicked.connect(self._reset_current_weight_target)

        row1.addWidget(self.btn_mode_pos)
        row1.addWidget(self.btn_mode_role)
        row1.addWidget(self.cb_weight_target, 1)
        row1.addWidget(self.btn_zero_group)
        row1.addWidget(self.btn_rst_group)
        lay.addLayout(row1)

        # Standalone Role-Only toggle bar (visible only in 79 Individual Roles mode)
        self.role_standalone_bar = QFrame(w)
        self.role_standalone_bar.setObjectName("Card")
        sb_lay = QHBoxLayout(self.role_standalone_bar)
        sb_lay.setContentsMargins(10, 5, 10, 5)
        sb_lay.setSpacing(10)
        self.chk_role_standalone = QCheckBox(
            "Use ONLY this role's own weights (ignore Position Group & Role Share)",
            self.role_standalone_bar,
        )
        self.chk_role_standalone.setToolTip(
            format_tooltip_html(
                "Standalone Role-Only Weights",
                "When checked, this single role completely ignores its Position Group weights and the Role Share slider.\n"
                "It uses 100% ONLY the attribute weights (-500 to +500) you set right here for this role — every other role and position stays untouched.\n\n"
                "Tip: Click 'Set All to 0' right above to clear ONLY this role to zero and build it from scratch.",
                title_color="#fbbf24" if self.palette.get("key") != "daylight" else "#b45309",
            )
        )
        self.chk_role_standalone.toggled.connect(self._on_role_standalone_toggled)
        sb_lay.addWidget(self.chk_role_standalone)
        sb_lay.addStretch(1)
        self.role_standalone_bar.setVisible(False)
        lay.addWidget(self.role_standalone_bar)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.le_weight_filter = QLineEdit(w)
        self.le_weight_filter.setPlaceholderText("Filter attributes…")
        self.le_weight_filter.setMinimumWidth(200)
        self.le_weight_filter.setMaximumWidth(280)
        self.le_weight_filter.textChanged.connect(self._render_weight_rows)

        self.chk_show_zero = QCheckBox("Show 0-weighted (all attributes)", w)
        self.chk_show_zero.setChecked(True)
        self.chk_show_zero.toggled.connect(self._render_weight_rows)

        self.btn_synergies = QPushButton("+ Synergies", w)
        self.btn_synergies.clicked.connect(self._open_custom_synergies)

        self.lbl_weight_hint = QLabel("", w)
        self.lbl_weight_hint.setObjectName("MutedLabel")
        self.lbl_weight_hint.setWordWrap(True)

        row2.addWidget(self.le_weight_filter)
        row2.addWidget(self.chk_show_zero)
        row2.addWidget(self.btn_synergies)
        row2.addStretch(1)
        lay.addLayout(row2)
        lay.addWidget(self.lbl_weight_hint)

        self.weight_scroll = QScrollArea(w)
        self.weight_scroll.setWidgetResizable(True)
        self.weight_container = QWidget()
        self.weight_rows_lay = QVBoxLayout(self.weight_container)
        self.weight_rows_lay.setContentsMargins(4, 4, 4, 4)
        self.weight_rows_lay.setSpacing(4)
        self.weight_scroll.setWidget(self.weight_container)
        lay.addWidget(self.weight_scroll, 1)

        self._weight_mode = "pos"
        return w

    def _switch_weight_mode(self, mode: str) -> None:
        self._weight_mode = mode
        self.btn_mode_pos.setChecked(mode == "pos")
        self.btn_mode_role.setChecked(mode == "role")
        self.role_standalone_bar.setVisible(mode == "role")
        self._populate_weight_targets()
        self._render_weight_rows()

    @staticmethod
    def _fmt_num_compact(val: float) -> str:
        s = f"{val:.1f}"
        return s[:-2] if s.endswith(".0") else s

    def _format_target_changes(
        self,
        overrides: dict[str, float],
        defaults: dict[str, Any],
        *,
        is_role: bool,
    ) -> tuple[str, str]:
        """Return (inline_badge, full_tooltip_body) describing exact attribute changes from default."""
        if not overrides:
            return "", ""
        entries: list[tuple[float, str, float, float]] = []
        for attr, cur_v in overrides.items():
            dv = float(defaults.get(attr, 0.0))
            cv = float(cur_v)
            entries.append((abs(cv - dv), str(attr), dv, cv))
        entries.sort(key=lambda t: (-t[0], t[1].lower()))

        # Detect all-zero override or zeroed-then-customized pattern for crisp badges
        eff_keys = set(defaults.keys()) | set(overrides.keys())
        all_eff_zero = bool(eff_keys) and all(
            abs(float(overrides[k]) if k in overrides else float(defaults.get(k, 0.0))) < 1e-4
            for k in eff_keys
        )
        zeroed_entries = [e for e in entries if abs(e[3]) < 1e-4 and abs(e[2]) >= 1e-4]
        nonzero_entries = [e for e in entries if abs(e[3]) >= 1e-4]

        tip_lines: list[str] = []
        if all_eff_zero:
            tip_lines.append(f"All values set to 0 (cleared {len(zeroed_entries)} defaults)")
        for _delta, attr, dv, cv in entries:
            if is_role:
                if abs(dv) < 1e-4:
                    ch_full = f"• {attr}: 0.00 → {cv:+.2f}"
                else:
                    ch_full = f"• {attr}: {dv:+.2f} → {cv:+.2f}"
            else:
                d_s = self._fmt_num_compact(dv)
                c_s = self._fmt_num_compact(cv)
                diff = cv - dv
                ch_full = f"• {attr}: {d_s} → {c_s} ({diff:+.1f})"
            tip_lines.append(ch_full)

        if all_eff_zero:
            return "All 0", "\n".join(tip_lines)

        badge_source = (
            nonzero_entries
            if (len(zeroed_entries) >= 4 and nonzero_entries)
            else entries
        )
        short_parts: list[str] = []
        use_short = len(entries) > 1
        for idx, (_delta, attr, dv, cv) in enumerate(badge_source):
            if idx >= 2:
                break
            lbl = SHORT_LABEL.get(attr, _SHORT_EXTRA_LABELS.get(attr, attr)) if use_short else attr
            if is_role:
                ch_short = f"{lbl} {cv:+.2f}" if abs(dv) < 1e-4 else f"{lbl} {dv:+.2f}→{cv:+.2f}"
            else:
                ch_short = f"{lbl} {self._fmt_num_compact(dv)}→{self._fmt_num_compact(cv)}"
            short_parts.append(ch_short)

        badge = ", ".join(short_parts)
        if badge_source is nonzero_entries:
            rem_nz = len(nonzero_entries) - len(short_parts)
            tail = f"+{rem_nz}, {len(zeroed_entries)} zeroed" if rem_nz > 0 else f"+{len(zeroed_entries)} zeroed"
            badge += f" ({tail})"
        else:
            extra = len(entries) - len(short_parts)
            if extra > 0:
                badge += f" (+{extra})"
        return badge, "\n".join(tip_lines)

    def _cur_rating_mode(self) -> str:
        if hasattr(self, "cb_rating_mode"):
            return str(self.cb_rating_mode.currentData() or "strict")
        return str(self.dwrs_cfg.get("rating_mode", "strict"))

    def _apply_weight_target_item_style(self, idx: int, base_label: str, target_id: str) -> None:
        mode = self._cur_rating_mode()
        tip_title = ""
        if self._weight_mode == "pos":
            g_pf_val, _ = self._inherited_pos_fam_for_group()
            if mode == "positional_blank":
                ov = {
                    k: v
                    for k, v in self.custom_weights.get(target_id, {}).items()
                    if (k == POS_FAMILIARITY_ATTR and abs(float(v) - g_pf_val) >= 1e-4)
                    or (k != POS_FAMILIARITY_ATTR and abs(float(v)) >= 1e-4)
                }
                entries = sorted(
                    [(abs(float(v)), str(a), float(v)) for a, v in ov.items()],
                    key=lambda t: (-t[0], t[1].lower()),
                )
                if not entries:
                    badge, tip_body = "", ""
                else:
                    use_short = len(entries) > 1
                    top_parts = [
                        f"{SHORT_LABEL.get(a, a) if use_short else a} {self._fmt_num_compact(v)}"
                        for _, a, v in entries[:2]
                    ]
                    extra = len(entries) - len(top_parts)
                    badge = ", ".join(top_parts) + (f" (+{extra})" if extra > 0 else "")
                    tip_lines = ["Positional Blank — manual weights set for this position:"]
                    tip_lines.extend(f"• {a}: {self._fmt_num_compact(v)}" for _, a, v in entries)
                    tip_body = "\n".join(tip_lines)
                    tip_title = f"{base_label.strip()} — {len(entries)} Weights Set"
            else:
                grp = next((g for g in self.pos_meta.get("groups", []) if g["id"] == target_id), None)
                defaults = dict(grp.get("defaults", {})) if grp else {}
                if abs(g_pf_val) >= 1e-4:
                    defaults[POS_FAMILIARITY_ATTR] = g_pf_val
                ov = self.custom_weights.get(target_id, {})
                badge, tip_body = self._format_target_changes(ov, defaults, is_role=False)
                tip_title = f"{base_label.strip()} — {len(ov)} Modified"
        elif mode == "role_blank" or target_id in self.custom_role_weights:
            sw = dict(self.custom_role_weights.get(target_id, {}))
            if target_id in self.custom_role_familiarity:
                sw[POS_FAMILIARITY_ATTR] = float(self.custom_role_familiarity[target_id])
            entries = sorted(
                [(abs(float(v)), str(a), float(v)) for a, v in sw.items() if (a == POS_FAMILIARITY_ATTR and target_id in self.custom_role_familiarity) or abs(float(v)) >= 1e-4],
                key=lambda t: (-t[0], t[1].lower()),
            )
            if not entries:
                if mode == "role_blank":
                    badge, tip_body = "", ""
                else:
                    badge = "Role-Only: All 0"
                    tip_body = "Uses ONLY this role's own weights (ignores Position Group & Role Share).\nAll attributes are currently 0."
                    tip_title = f"{base_label.strip()} — Role-Only (All 0)"
            else:
                use_short = len(entries) > 1
                top_parts = [
                    f"{SHORT_LABEL.get(a, _SHORT_EXTRA_LABELS.get(a, a)) if use_short else a} {self._fmt_num_compact(v)}"
                    for _, a, v in entries[:2]
                ]
                extra = len(entries) - len(top_parts)
                prefix = "" if mode == "role_blank" else "Role-Only: "
                badge = prefix + ", ".join(top_parts) + (f" (+{extra})" if extra > 0 else "")
                hdr = (
                    "Role-Only Blank — manual weights set for this role:"
                    if mode == "role_blank"
                    else "Uses ONLY this role's own weights (ignores Position Group & Role Share):"
                )
                tip_lines = [hdr]
                tip_lines.extend(f"• {a}: {self._fmt_num_compact(v)}" for _, a, v in entries)
                tip_body = "\n".join(tip_lines)
                tip_title = (
                    f"{base_label.strip()} — {len(entries)} Weights Set"
                    if mode == "role_blank"
                    else f"{base_label.strip()} — Role-Only ({len(entries)} attrs)"
                )
        else:
            rspec = next((r for r in self.role_meta.get("roles", []) if r["id"] == target_id), None)
            defaults = rspec.get("defaults", {}) if rspec else {}
            ov = self.custom_role_mods.get(target_id, {})
            badge, tip_body = self._format_target_changes(ov, defaults, is_role=True)
            mod_cnt = len(ov)
            if target_id in self.custom_role_familiarity:
                rf_v = float(self.custom_role_familiarity[target_id])
                rf_tag = f"PosFam {self._fmt_num_compact(rf_v)}"
                badge = f"{rf_tag}, {badge}" if badge else rf_tag
                rf_line = f"• {POS_FAMILIARITY_ATTR}: {self._fmt_num_compact(rf_v)} (role override)"
                tip_body = f"{rf_line}\n{tip_body}" if tip_body else rf_line
                mod_cnt += 1
            tip_title = f"{base_label.strip()} — {mod_cnt} Modified"

        display_text = f"{base_label}  ● {badge}" if badge else base_label
        self.cb_weight_target.setItemText(idx, display_text)
        mdl = self.cb_weight_target.model()
        item = mdl.item(idx) if hasattr(mdl, "item") else None
        if item is not None:
            item.setData(base_label, _ROLE_BASE_TEXT)
            item.setData(badge, _ROLE_CHANGE_BADGE)
            if badge:
                tip_html = format_tooltip_html(
                    tip_title,
                    tip_body,
                    title_color="#fbbf24" if self.palette.get("key") != "daylight" else "#b45309",
                )
                item.setToolTip(tip_html)
            else:
                item.setToolTip("")

    def _refresh_weight_target_item(self, target_id: str) -> None:
        mdl = self.cb_weight_target.model()
        for i in range(self.cb_weight_target.count()):
            if self.cb_weight_target.itemData(i) == target_id:
                item = mdl.item(i) if hasattr(mdl, "item") else None
                base_label = str(item.data(_ROLE_BASE_TEXT) or "") if item is not None else ""
                if not base_label:
                    base_label = self.cb_weight_target.itemText(i).split("  ● ")[0]
                self._apply_weight_target_item_style(i, base_label, target_id)
                break

    def _populate_weight_targets(self) -> None:
        self.cb_weight_target.blockSignals(True)
        self.cb_weight_target.clear()
        if self._weight_mode == "pos":
            self.lbl_weight_hint.setText("Adjust attribute importance for each of the 10 position groups (positive = desired, 0 = ignored, negative = penalized).")
            self.btn_zero_group.setToolTip("Set every attribute weight for this position group to 0.0 so you can customize from scratch.")
            for grp in self.pos_meta.get("groups", []):
                gid = grp["id"]
                base_label = f"{gid} — {grp['label']}"
                self.cb_weight_target.addItem(base_label, gid)
                self._apply_weight_target_item_style(self.cb_weight_target.count() - 1, base_label, gid)
        else:
            out_m = max(0.0, min(2.0, float(self.sp_role_share.value()) / 0.33))
            gk_m = max(0.0, min(3.0, float(self.sp_gk_role_share.value()) / 0.20))
            self.lbl_weight_hint.setText(
                f"Fine-tune per-role tilts (-2.00 to +2.00) grouped by pitch position (GK → ST). "
                f"Active in FM27 Positional + Role Mix (current scale: Outfield {out_m:.2f}× · GK {gk_m:.2f}×)."
            )
            self.btn_zero_group.setToolTip("Set every tilt modifier for this role to 0.00 so you can customize from scratch.")
            pos_label_map = {gid: lbl for gid, lbl, _, _ in CANONICAL_POSITION_GROUPS}
            last_stratum = None
            for r in self.role_meta.get("roles", []):
                st = r.get("stratum", "")
                if st != last_stratum:
                    last_stratum = st
                    hdr_txt = f"── {st} ({pos_label_map.get(st, st)}) ──"
                    self.cb_weight_target.addItem(hdr_txt, None)
                    idx = self.cb_weight_target.count() - 1
                    item = self.cb_weight_target.model().item(idx)
                    if item is not None:
                        item.setEnabled(False)
                        item.setData(hdr_txt, _ROLE_BASE_TEXT)
                rid = r["id"]
                phase = "OOP" if r.get("phase") == "oop" else "IP"
                base_label = f"  {rid} · {r['name']} ({phase})"
                self.cb_weight_target.addItem(base_label, rid)
                self._apply_weight_target_item_style(self.cb_weight_target.count() - 1, base_label, rid)
            # Select first real role
            for i in range(self.cb_weight_target.count()):
                if self.cb_weight_target.itemData(i):
                    self.cb_weight_target.setCurrentIndex(i)
                    break
        self.cb_weight_target.blockSignals(False)

    def _render_weight_rows(self) -> None:
        while self.weight_rows_lay.count():
            item = self.weight_rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.weight_scroll.verticalScrollBar().setValue(0)

        target = self.cb_weight_target.currentData()
        if not target:
            return
        q = self.le_weight_filter.text().strip().lower()
        show_zero = self.chk_show_zero.isChecked()

        mode = self._cur_rating_mode()
        if self._weight_mode == "pos":
            grp = next((g for g in self.pos_meta.get("groups", []) if g["id"] == target), None)
            if grp is None:
                return
            attrs = self.pos_meta.get("gk_attrs", []) if grp.get("is_gk") else self.pos_meta.get("outfield_attrs", [])
            is_pos_blank = mode == "positional_blank"
            if is_pos_blank:
                self.lbl_weight_hint.setText(
                    "Positional Blank mode: all 10 positions start at 0 (no defaults, tilts, or share). Set only the exact weights (-500 to +500) you want."
                )
            elif mode == "role_blank":
                self.lbl_weight_hint.setText(
                    "Role-Only Blank mode is active — 10 Position Groups are ignored. Switch to 79 Individual Roles to edit weights per role."
                )
            else:
                self.lbl_weight_hint.setText(
                    "Adjust attribute importance for each of the 10 position groups (positive = desired, 0 = ignored, negative = penalized)."
                )
            defaults = {} if is_pos_blank else grp.get("defaults", {})
            raw_ov = self.custom_weights.get(target, {})
            overrides = (
                {k: v for k, v in raw_ov.items() if k == POS_FAMILIARITY_ATTR or abs(float(v)) >= 1e-4}
                if is_pos_blank
                else raw_ov
            )
            g_pf_val, g_pf_lbl = self._inherited_pos_fam_for_group()
            syn_formulas = self.pos_meta.get("synergy_formulas") or {}
            max_w = max(
                [abs(float(v)) for k, v in defaults.items() if k != POS_FAMILIARITY_ATTR]
                + [abs(float(v)) for k, v in overrides.items() if k != POS_FAMILIARITY_ATTR]
                + [30.0]
            )
            slider_max = min(500.0, max(40.0, round(max_w * 1.5, 0)))

            def _eff_pos_val(a: str) -> float:
                if a in overrides:
                    return float(overrides[a])
                if a == POS_FAMILIARITY_ATTR:
                    return g_pf_val
                return float(defaults.get(a, 0.0))

            ordered = sorted(
                attrs,
                key=lambda a: (
                    -abs(_eff_pos_val(a)),
                    0 if _eff_pos_val(a) >= 0 else 1,
                    a.lower(),
                ),
            )
            for attr in ordered:
                if q and q not in attr.lower():
                    continue
                is_pf = attr == POS_FAMILIARITY_ATTR
                dval = g_pf_val if is_pf else float(defaults.get(attr, 0.0))
                cur = float(overrides[attr]) if attr in overrides else dval
                if not show_zero and abs(cur) < 1e-4 and abs(dval) < 1e-4 and attr not in overrides:
                    continue
                row_tip = self._attr_row_tooltip(attr, syn_formulas, is_role=False)
                row = BipolarWeightRow(
                    attr,
                    cur,
                    dval,
                    bipolar=True,
                    max_val=(100.0 if is_pf else slider_max),
                    spin_limit=(POS_FAMILIARITY_MAX if is_pf else 500.0),
                    slider_cap=(100.0 if is_pf else None),
                    decimals=1,
                    step=1.0,
                    default_label=(g_pf_lbl if is_pf else ""),
                    tooltip=row_tip,
                    force_modified=(True if (is_pf and attr in overrides) else None),
                    palette=self.palette,
                    parent=self.weight_container,
                )
                row.valueChanged.connect(lambda a, v, gid=target, dv=dval: self._set_pos_weight(gid, a, v, dv))
                row.resetClicked.connect(lambda a, gid=target: self._reset_pos_attr(gid, a))
                self.weight_rows_lay.addWidget(row)
        else:
            rspec = next((r for r in self.role_meta.get("roles", []) if r["id"] == target), None)
            if rspec is None:
                return
            attrs = self.role_meta.get("gk_attrs", []) if rspec.get("is_gk") else self.role_meta.get("outfield_attrs", [])
            syn_formulas = self.role_meta.get("synergy_formulas") or self.pos_meta.get("synergy_formulas") or {}
            stratum_grp = str(rspec.get("stratum", ""))
            is_role_blank = mode == "role_blank"
            is_standalone = is_role_blank or (target in self.custom_role_weights)
            self.chk_role_standalone.blockSignals(True)
            self.chk_role_standalone.setChecked(is_standalone)
            self.chk_role_standalone.setEnabled(not is_role_blank)
            self.chk_role_standalone.setText(
                "Role-Only Blank active — all 79 roles start at 0 and use ONLY their own weights (Position Groups & Share ignored)"
                if is_role_blank
                else "Use ONLY this role's own weights (ignore Position Group & Role Share)"
            )
            self.chk_role_standalone.blockSignals(False)

            inh_pf_val, inh_pf_lbl = self._inherited_pos_fam_for_role(stratum_grp, is_standalone=is_standalone)

            if is_standalone:
                sw = self.custom_role_weights.get(target, {})
                if is_role_blank:
                    self.lbl_weight_hint.setText(
                        "Role-Only Blank mode: every role starts at 0. Set only the exact weights (-500 to +500) you want for this role (other roles stay untouched)."
                    )
                else:
                    self.lbl_weight_hint.setText(
                        "Role-Only mode ON: uses 100% ONLY the weights below for this role (ignores Position Group & Role Share). Positive = desired, 0 = ignored, negative = penalized."
                    )
                self.btn_zero_group.setToolTip(
                    "Set every attribute weight for ONLY this role to 0.0 so you can build it from scratch (all other roles stay untouched)."
                )
                max_w = max(
                    [abs(float(v)) for k, v in sw.items() if k != POS_FAMILIARITY_ATTR]
                    + [30.0]
                )
                slider_max = min(500.0, max(40.0, round(max_w * 1.5, 0)))

                def _eff_sw(a: str) -> float:
                    if a == POS_FAMILIARITY_ATTR:
                        if target in self.custom_role_familiarity:
                            return float(self.custom_role_familiarity[target])
                        if POS_FAMILIARITY_ATTR in sw:
                            return float(sw[POS_FAMILIARITY_ATTR])
                        return inh_pf_val
                    return float(sw.get(a, 0.0))

                ordered = sorted(
                    attrs,
                    key=lambda a: (
                        -abs(_eff_sw(a)),
                        0 if _eff_sw(a) >= 0 else 1,
                        a.lower(),
                    ),
                )
                for attr in ordered:
                    if q and q not in attr.lower():
                        continue
                    is_pf = attr == POS_FAMILIARITY_ATTR
                    dval = inh_pf_val if is_pf else 0.0
                    cur = _eff_sw(attr)
                    has_ov = ((target in self.custom_role_familiarity) or (POS_FAMILIARITY_ATTR in sw)) if is_pf else (attr in sw)
                    if not show_zero and abs(cur) < 1e-4 and abs(dval) < 1e-4 and not has_ov:
                        continue
                    row_tip = self._attr_row_tooltip(attr, syn_formulas, is_role=True)
                    row = BipolarWeightRow(
                        attr,
                        cur,
                        dval,
                        bipolar=True,
                        max_val=(100.0 if is_pf else slider_max),
                        spin_limit=(POS_FAMILIARITY_MAX if is_pf else 500.0),
                        slider_cap=(100.0 if is_pf else None),
                        decimals=1,
                        step=1.0,
                        default_label=(inh_pf_lbl if is_pf else ""),
                        tooltip=row_tip,
                        force_modified=(True if (is_pf and has_ov) else None),
                        palette=self.palette,
                        parent=self.weight_container,
                    )
                    if is_pf:
                        row.valueChanged.connect(lambda _a, v, rid=target, dv=dval: self._set_role_familiarity(rid, v, dv))
                        row.resetClicked.connect(lambda _a, rid=target: self._reset_role_familiarity(rid))
                    else:
                        row.valueChanged.connect(lambda a, v, rid=target: self._set_role_standalone_weight(rid, a, v))
                        row.resetClicked.connect(lambda a, rid=target: self._reset_role_standalone_attr(rid, a))
                    self.weight_rows_lay.addWidget(row)
            else:
                if mode == "positional_blank":
                    self.lbl_weight_hint.setText(
                        "Positional Blank mode is active — role tilts are ignored. Switch to 10 Position Groups to edit weights."
                    )
                else:
                    out_m = max(0.0, min(2.0, float(self.sp_role_share.value()) / 0.33))
                    gk_m = max(0.0, min(3.0, float(self.sp_gk_role_share.value()) / 0.20))
                    self.lbl_weight_hint.setText(
                        f"Tilt mode (layered onto {stratum_grp} Position Group · scale Outfield {out_m:.2f}× / GK {gk_m:.2f}×). Check the box above for 100% standalone weights."
                    )
                self.btn_zero_group.setToolTip("Set every tilt modifier for this role to 0.00 so you can customize from scratch.")
                defaults = rspec.get("defaults", {})
                overrides = self.custom_role_mods.get(target, {})
                pf_cur = float(self.custom_role_familiarity[target]) if target in self.custom_role_familiarity else inh_pf_val

                def _sort_tilt_key(a: str) -> tuple[int, float, str]:
                    if a == POS_FAMILIARITY_ATTR:
                        active_pf = (target in self.custom_role_familiarity) or abs(pf_cur) >= 1e-4
                        return (0 if active_pf else 1, -abs(pf_cur) if active_pf else 0.0, a.lower())
                    return (1, -abs(overrides.get(a, defaults.get(a, 0.0))), a.lower())

                ordered = sorted(attrs, key=_sort_tilt_key)
                for attr in ordered:
                    if q and q not in attr.lower():
                        continue
                    row_tip = self._attr_row_tooltip(attr, syn_formulas, is_role=True)
                    if attr == POS_FAMILIARITY_ATTR:
                        has_ov = target in self.custom_role_familiarity
                        if not show_zero and abs(pf_cur) < 1e-4 and abs(inh_pf_val) < 1e-4 and not has_ov:
                            continue
                        row = BipolarWeightRow(
                            attr,
                            pf_cur,
                            inh_pf_val,
                            bipolar=True,
                            max_val=100.0,
                            spin_limit=POS_FAMILIARITY_MAX,
                            slider_cap=100.0,
                            decimals=1,
                            step=1.0,
                            default_label=inh_pf_lbl,
                            tooltip=row_tip,
                            force_modified=(True if has_ov else None),
                            palette=self.palette,
                            parent=self.weight_container,
                        )
                        row.valueChanged.connect(lambda _a, v, rid=target, dv=inh_pf_val: self._set_role_familiarity(rid, v, dv))
                        row.resetClicked.connect(lambda _a, rid=target: self._reset_role_familiarity(rid))
                        self.weight_rows_lay.addWidget(row)
                        continue
                    dval = float(defaults.get(attr, 0.0))
                    cur = float(overrides[attr]) if attr in overrides else dval
                    if not show_zero and abs(cur) < 1e-4 and abs(dval) < 1e-4 and attr not in overrides:
                        continue
                    row = BipolarWeightRow(
                        attr,
                        cur,
                        dval,
                        bipolar=True,
                        max_val=2.0,
                        tooltip=row_tip,
                        palette=self.palette,
                        parent=self.weight_container,
                    )
                    row.valueChanged.connect(lambda a, v, rid=target, dv=dval: self._set_role_mod(rid, a, v, dv))
                    row.resetClicked.connect(lambda a, rid=target: self._reset_role_attr(rid, a))
                    self.weight_rows_lay.addWidget(row)

        self.weight_rows_lay.addStretch(1)
        self.weight_rows_lay.activate()
        self.weight_container.adjustSize()

    def _inherited_pos_fam_for_group(self) -> tuple[float, str]:
        g_val = float(self.sp_pos_fam.value()) if hasattr(self, "sp_pos_fam") else 0.0
        g_scope = str(self.cb_pos_fam_scope.currentData() or "both") if hasattr(self, "cb_pos_fam_scope") else "both"
        if g_scope in ("both", "positions") and abs(g_val) >= 1e-4:
            return g_val, f"global {g_val:+.1f}"
        return 0.0, "def 0.0"

    def _inherited_pos_fam_for_role(self, stratum_grp: str, *, is_standalone: bool) -> tuple[float, str]:
        if not is_standalone and stratum_grp:
            pos_ov = self.custom_weights.get(stratum_grp, {})
            if POS_FAMILIARITY_ATTR in pos_ov:
                pv = float(pos_ov[POS_FAMILIARITY_ATTR])
                return pv, f"pos {pv:+.1f}"
        g_val = float(self.sp_pos_fam.value()) if hasattr(self, "sp_pos_fam") else 0.0
        g_scope = str(self.cb_pos_fam_scope.currentData() or "both") if hasattr(self, "cb_pos_fam_scope") else "both"
        if g_scope in ("both", "roles") and abs(g_val) >= 1e-4:
            return g_val, f"global {g_val:+.1f}"
        return 0.0, "def 0.0"

    def _attr_row_tooltip(self, attr: str, syn_formulas: dict[str, list[str]], *, is_role: bool) -> str:
        if attr == POS_FAMILIARITY_ATTR:
            scope_txt = "this individual role" if is_role else "this position group"
            return format_tooltip_html(
                "Position Familiarity Boost",
                f"Direct familiarity weight for {scope_txt}, scored from the player's 1–20 FM familiarity in the position. Drag the slider (-100 to +100) or type any value into the input box (up to ±1,000,000).\n\n"
                "Setting a value here overrides the Global Position Familiarity Boost (even setting 0.0 disables a non-zero global boost for just this target).\n"
                "Customize its 1–20 response curve in Curves (1–20) → Position Familiarity.",
            )
        if attr in syn_formulas:
            formula = " × ".join(syn_formulas[attr])
            return format_tooltip_html(
                f"{attr} (Synergy)",
                f"Formula: {formula}\n\n"
                "Multiplies the 1–20 curved scores of each component attribute, then applies this synergy's own curve from Curves (1–20).",
            )
        return ""

    def _set_role_familiarity(self, rid: str, val: float, dval: float) -> None:
        if rid in self.custom_role_weights:
            self.custom_role_weights[rid].pop(POS_FAMILIARITY_ATTR, None)
        if abs(val - dval) < 1e-4:
            self.custom_role_familiarity.pop(rid, None)
        else:
            self.custom_role_familiarity[rid] = round(float(val), 4)
        self._refresh_weight_target_item(rid)
        self._update_status_pill()

    def _reset_role_familiarity(self, rid: str) -> None:
        self.custom_role_familiarity.pop(rid, None)
        if rid in self.custom_role_weights:
            self.custom_role_weights[rid].pop(POS_FAMILIARITY_ATTR, None)
        self._refresh_weight_target_item(rid)
        self._render_weight_rows()
        self._update_status_pill()

    def _update_synergies_button(self) -> None:
        n = len(self.custom_synergies)
        self.btn_synergies.setText(f"Synergies ({n})" if n else "+ Synergies")
        self.btn_synergies.setProperty("variant", "active" if n else "")
        self.btn_synergies.style().unpolish(self.btn_synergies)
        self.btn_synergies.style().polish(self.btn_synergies)
        if n:
            lines = [f"• {s['name']}: {' × '.join(s['attrs'])}" for s in self.custom_synergies]
            tip = format_tooltip_html(
                f"Custom Synergies ({n})",
                "\n".join(lines) + "\n\nClick to add or remove custom multi-attribute synergies.\nAll custom synergies appear in both Weights & Roles and Curves (1–20).",
            )
        else:
            tip = format_tooltip_html(
                "Custom Attribute Synergies",
                "Create your own multiplicative synergies (e.g. Pace × Acceleration × Stamina or Finishing × Composure).\n"
                "Every synergy you add automatically appears in Weights & Roles AND Curves (1–20).",
            )
        self.btn_synergies.setToolTip(tip)

    def _refresh_synergy_metadata(self) -> None:
        """Keep pos_meta, role_meta, and curve_meta in sync with self.custom_synergies live."""
        self.custom_synergies = normalize_custom_synergies(self.custom_synergies)
        out_syn = [s["name"] for s in self.custom_synergies if s.get("pool") in ("outfield", "both")]
        gk_syn = [s["name"] for s in self.custom_synergies if s.get("pool") in ("gk", "both")]
        syn_formulas: dict[str, list[str]] = {"PacAccSynergy": ["Pace", "Acceleration"]}
        for s in self.custom_synergies:
            syn_formulas[s["name"]] = list(s["attrs"])

        out_attrs = list(CUSTOMIZABLE_OUTFIELD_ATTRS) + out_syn
        gk_attrs = list(CUSTOMIZABLE_GK_ATTRS) + gk_syn
        valid_out = set(out_attrs)
        valid_gk = set(gk_attrs)
        valid_all = valid_out | valid_gk

        self.pos_meta["outfield_attrs"] = list(out_attrs)
        self.pos_meta["gk_attrs"] = list(gk_attrs)
        self.pos_meta["synergy_formulas"] = dict(syn_formulas)

        self.role_meta["outfield_attrs"] = list(out_attrs)
        self.role_meta["gk_attrs"] = list(gk_attrs)
        self.role_meta["synergy_formulas"] = dict(syn_formulas)

        linear = [round(i / 19.0, 6) for i in range(20)]
        for pool, attrs_list in (("outfield", out_attrs), ("gk", gk_attrs)):
            pmeta = self.curve_meta.setdefault(pool, {})
            pmeta["attrs"] = list(attrs_list)
            pmeta["synergy_formulas"] = dict(syn_formulas)
            defs = pmeta.setdefault("defaults", {})
            effs = pmeta.setdefault("effective", {})
            for a in attrs_list:
                if a not in defs:
                    defs[a] = list(linear)
                if a not in effs:
                    effs[a] = list(self.custom_curves.get(pool, {}).get(a, defs[a]))

        # Prune orphaned weights/mods/curves referencing removed custom synergies
        for bucket_map in (self.custom_weights, self.custom_role_mods, self.custom_role_weights):
            for tid in list(bucket_map.keys()):
                inner = bucket_map[tid]
                for a in list(inner.keys()):
                    if a not in valid_all:
                        inner.pop(a, None)
                if not inner and bucket_map is not self.custom_role_weights:
                    bucket_map.pop(tid, None)
        for pool, vset in (("outfield", valid_out), ("gk", valid_gk)):
            cb = self.custom_curves.get(pool)
            if isinstance(cb, dict):
                for a in list(cb.keys()):
                    if a not in vset:
                        cb.pop(a, None)
                if not cb:
                    self.custom_curves.pop(pool, None)

        self._update_synergies_button()

    def _open_custom_synergies(self) -> None:
        dlg = CustomSynergiesDialog(self.custom_synergies, self.palette, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.custom_synergies = dlg.synergies()
            self._refresh_synergy_metadata()
            cur_target = self.cb_weight_target.currentData()
            self._populate_weight_targets()
            if cur_target:
                for i in range(self.cb_weight_target.count()):
                    if self.cb_weight_target.itemData(i) == cur_target:
                        self.cb_weight_target.setCurrentIndex(i)
                        break
            self._render_weight_rows()
            self._populate_curve_list()
            self._update_status_pill()

    def _set_pos_weight(self, gid: str, attr: str, val: float, dval: float) -> None:
        bucket = self.custom_weights.setdefault(gid, {})
        if abs(val - dval) < 1e-4:
            bucket.pop(attr, None)
            if not bucket:
                self.custom_weights.pop(gid, None)
        else:
            bucket[attr] = round(val, 4)
        self._refresh_weight_target_item(gid)
        self._update_status_pill()

    def _reset_pos_attr(self, gid: str, attr: str) -> None:
        if gid in self.custom_weights:
            self.custom_weights[gid].pop(attr, None)
            if not self.custom_weights[gid]:
                self.custom_weights.pop(gid, None)
        if attr == POS_FAMILIARITY_ATTR:
            self._prune_redundant_pos_fam_overrides()
        self._refresh_weight_target_item(gid)
        self._render_weight_rows()
        self._update_status_pill()

    def _set_role_mod(self, rid: str, attr: str, val: float, dval: float) -> None:
        bucket = self.custom_role_mods.setdefault(rid, {})
        if abs(val - dval) < 1e-4:
            bucket.pop(attr, None)
            if not bucket:
                self.custom_role_mods.pop(rid, None)
        else:
            bucket[attr] = round(val, 4)
        self._refresh_weight_target_item(rid)
        self._update_status_pill()

    def _reset_role_attr(self, rid: str, attr: str) -> None:
        if rid in self.custom_role_mods:
            self.custom_role_mods[rid].pop(attr, None)
            if not self.custom_role_mods[rid]:
                self.custom_role_mods.pop(rid, None)
        self._refresh_weight_target_item(rid)
        self._render_weight_rows()
        self._update_status_pill()

    def _on_role_standalone_toggled(self, checked: bool) -> None:
        if self._weight_mode != "role":
            return
        rid = self.cb_weight_target.currentData()
        if not rid:
            return
        if checked:
            if rid not in self.custom_role_weights:
                rspec = next((r for r in self.role_meta.get("roles", []) if r["id"] == rid), None)
                seed = dict(rspec.get("base_weights", {})) if rspec else {}
                self.custom_role_weights[rid] = seed
        else:
            self.custom_role_weights.pop(rid, None)
        self._refresh_weight_target_item(rid)
        self._render_weight_rows()
        self._update_status_pill()

    def _set_role_standalone_weight(self, rid: str, attr: str, val: float) -> None:
        is_role_blank = self._cur_rating_mode() == "role_blank"
        bucket = self.custom_role_weights.setdefault(rid, {})
        if abs(val) < 1e-4:
            bucket.pop(attr, None)
            if is_role_blank and not bucket:
                self.custom_role_weights.pop(rid, None)
        else:
            bucket[attr] = round(val, 4)
        self._refresh_weight_target_item(rid)
        self._update_status_pill()

    def _reset_role_standalone_attr(self, rid: str, attr: str) -> None:
        if rid in self.custom_role_weights:
            self.custom_role_weights[rid].pop(attr, None)
            if self._cur_rating_mode() == "role_blank" and not self.custom_role_weights[rid]:
                self.custom_role_weights.pop(rid, None)
        self._refresh_weight_target_item(rid)
        self._render_weight_rows()
        self._update_status_pill()

    def _zero_current_weight_target(self) -> None:
        target = self.cb_weight_target.currentData()
        if not target:
            return
        mode = self._cur_rating_mode()
        if self._weight_mode == "pos":
            g_pf_val, _ = self._inherited_pos_fam_for_group()
            if mode == "positional_blank":
                if abs(g_pf_val) >= 1e-4:
                    self.custom_weights[target] = {POS_FAMILIARITY_ATTR: 0.0}
                else:
                    self.custom_weights.pop(target, None)
            else:
                grp = next((g for g in self.pos_meta.get("groups", []) if g["id"] == target), None)
                if grp is None:
                    return
                defaults = grp.get("defaults", {})
                zero_map = {str(a): 0.0 for a, v in defaults.items() if abs(float(v)) >= 1e-4}
                if abs(g_pf_val) >= 1e-4:
                    zero_map[POS_FAMILIARITY_ATTR] = 0.0
                if zero_map:
                    self.custom_weights[target] = zero_map
                else:
                    self.custom_weights.pop(target, None)
            self._prune_redundant_pos_fam_overrides()
        else:
            rspec = next((r for r in self.role_meta.get("roles", []) if r["id"] == target), None)
            stratum_grp = str(rspec.get("stratum", "")) if rspec else ""
            is_standalone = (mode == "role_blank") or (target in self.custom_role_weights)
            if mode == "role_blank":
                self.custom_role_weights.pop(target, None)
            elif target in self.custom_role_weights:
                # Standalone Role-Only mode: clear ONLY this role's direct weights to 0 (stay in Role-Only mode)
                self.custom_role_weights[target] = {}
            else:
                if rspec is None:
                    return
                defaults = rspec.get("defaults", {})
                zero_map = {str(a): 0.0 for a, v in defaults.items() if abs(float(v)) >= 1e-4}
                if zero_map:
                    self.custom_role_mods[target] = zero_map
                else:
                    self.custom_role_mods.pop(target, None)
            inh_pf_val, _ = self._inherited_pos_fam_for_role(stratum_grp, is_standalone=is_standalone)
            if abs(inh_pf_val) >= 1e-4:
                self.custom_role_familiarity[target] = 0.0
            else:
                self.custom_role_familiarity.pop(target, None)
        if not self.chk_show_zero.isChecked():
            self.chk_show_zero.blockSignals(True)
            self.chk_show_zero.setChecked(True)
            self.chk_show_zero.blockSignals(False)
        self._refresh_weight_target_item(target)
        self._render_weight_rows()
        self._update_status_pill()

    def _reset_current_weight_target(self) -> None:
        target = self.cb_weight_target.currentData()
        if not target:
            return
        if self._weight_mode == "pos":
            self.custom_weights.pop(target, None)
        else:
            self.custom_role_mods.pop(target, None)
            self.custom_role_weights.pop(target, None)
            self.custom_role_familiarity.pop(target, None)
        self._populate_weight_targets()
        for i in range(self.cb_weight_target.count()):
            if self.cb_weight_target.itemData(i) == target:
                self.cb_weight_target.setCurrentIndex(i)
                break
        self._render_weight_rows()
        self._update_status_pill()

    # ── Tab 3: Attribute Curves 1-20 ─────────────────────────────────
    def _build_tab_curves(self) -> QWidget:
        w = QWidget(self)
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # Left attribute picker
        left = QVBoxLayout()
        pool_row = QHBoxLayout()
        self.btn_pool_out = QPushButton("Outfield", w)
        self.btn_pool_gk = QPushButton("Goalkeeper", w)
        self.btn_pool_out.setCheckable(True)
        self.btn_pool_gk.setCheckable(True)
        self.btn_pool_out.setChecked(True)
        self.btn_pool_out.clicked.connect(lambda: self._switch_curve_pool("outfield"))
        self.btn_pool_gk.clicked.connect(lambda: self._switch_curve_pool("gk"))
        pool_row.addWidget(self.btn_pool_out)
        pool_row.addWidget(self.btn_pool_gk)
        left.addLayout(pool_row)

        self.le_curve_search = QLineEdit(w)
        self.le_curve_search.setPlaceholderText("Search attribute…")
        self.le_curve_search.setMinimumWidth(250)
        self.le_curve_search.setMaximumWidth(290)
        self.le_curve_search.textChanged.connect(self._populate_curve_list)
        left.addWidget(self.le_curve_search)

        self.curve_list = QListWidget(w)
        self.curve_list.setMinimumWidth(250)
        self.curve_list.setMaximumWidth(290)
        self.curve_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.curve_list.setMouseTracking(True)
        self.curve_list.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.curve_list.viewport().setMouseTracking(True)
        self.curve_list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._curve_list_delegate = _WeightTargetDelegate(self.palette, self.curve_list)
        self.curve_list.setItemDelegate(self._curve_list_delegate)
        self.curve_list.currentItemChanged.connect(self._on_curve_attr_selected)
        left.addWidget(self.curve_list, 1)
        lay.addLayout(left)

        # Right interactive editor
        right = QVBoxLayout()
        right.setSpacing(8)
        hdr = QHBoxLayout()
        self.lbl_curve_title = QLabel("Select an attribute", w)
        self.lbl_curve_title.setObjectName("CardTitle")
        self.btn_curve_zero = QPushButton("Set All to 0", w)
        self.btn_curve_zero.setToolTip("Set all 20 points (1–20) of this attribute's curve to 0.00 so you can customize specific levels.")
        self.btn_curve_zero.clicked.connect(self._zero_selected_curve)
        self.btn_curve_reset = QPushButton("Reset Curve", w)
        self.btn_curve_reset.clicked.connect(self._reset_selected_curve)
        hdr.addWidget(self.lbl_curve_title, 1)
        hdr.addWidget(self.btn_curve_zero)
        hdr.addWidget(self.btn_curve_reset)
        right.addLayout(hdr)

        self.curve_canvas = CurveCanvasWidget(self.palette, w)
        self.curve_canvas.curveChanged.connect(self._on_canvas_curve_dragged)
        right.addWidget(self.curve_canvas, 1)

        # Presets + Power slider
        prow = QHBoxLayout()
        prow.setSpacing(5)
        for lbl, preset in (
            ("Linear", "linear"),
            ("Elite Steep", "steep"),
            ("Diminishing", "diminish"),
            ("S-Curve", "scurve"),
            ("Threshold 12+", "thresh"),
            ("Flat", "flat"),
        ):
            b = QPushButton(lbl, w)
            b.clicked.connect(lambda _c=False, p=preset: self._apply_curve_preset(p))
            prow.addWidget(b)
        prow.addStretch(1)
        right.addLayout(prow)

        pow_wrap = QFrame(w)
        pow_wrap.setObjectName("SettingRow")
        pow_wrap.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        pow_wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        pow_row = QHBoxLayout(pow_wrap)
        pow_row.setContentsMargins(6, 4, 6, 4)
        pow_row.setSpacing(8)
        pow_row.addWidget(QLabel("Power Shape:", pow_wrap))
        self.sl_power = QSlider(Qt.Orientation.Horizontal, pow_wrap)
        self.sl_power.setRange(30, 300)
        self.sl_power.setValue(100)
        self.lbl_power = QLabel("1.00", pow_wrap)
        self.sl_power.valueChanged.connect(self._on_power_slider)
        pow_row.addWidget(self.sl_power, 1)
        pow_row.addWidget(self.lbl_power)
        right.addWidget(pow_wrap)

        # 20 numeric inputs (2 rows x 10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(5)
        self._curve_spins.clear()
        for i in range(20):
            r_i, c_i = divmod(i, 10)
            holder = QFrame(w)
            holder.setObjectName("CurveCell")
            holder.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            cell = QVBoxLayout(holder)
            cell.setContentsMargins(3, 3, 3, 3)
            cell.setSpacing(2)
            lb = QLabel(str(i + 1), holder)
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lb.setObjectName("MutedLabel")
            sp = QDoubleSpinBox(holder)
            sp.setLocale(QLocale.c())
            sp.setRange(0.0, 1.0)
            sp.setDecimals(2)
            sp.setSingleStep(0.05)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            sp.valueChanged.connect(lambda _v, idx=i: self._on_curve_spin_changed(idx))
            cell.addWidget(lb)
            cell.addWidget(sp)
            grid.addWidget(holder, r_i, c_i)
            self._curve_spins.append(sp)
        right.addLayout(grid)
        lay.addLayout(right, 1)
        return w

    @staticmethod
    def _curve_preset_points(preset: str) -> list[float]:
        import math
        pts: list[float] = []
        for i in range(20):
            t = i / 19.0
            if preset == "linear":
                v = t
            elif preset == "steep":
                v = t ** 2.2
            elif preset == "diminish":
                v = t ** 0.55
            elif preset == "scurve":
                v = 1.0 / (1.0 + math.exp(-10.0 * (t - 0.52)))
                v = (v - 1.0 / (1.0 + math.exp(5.2))) / (1.0 / (1.0 + math.exp(-4.8)) - 1.0 / (1.0 + math.exp(5.2)))
            elif preset == "thresh":
                v = 0.0 if (i + 1) < 12 else ((i + 1 - 11) / 9.0)
            else:
                v = 0.5
            pts.append(round(max(0.0, min(1.0, v)), 4))
        return pts

    def _describe_curve_change(self, cur: list[float], defs: list[float]) -> tuple[str, str]:
        """Return (short_badge, tooltip_body) summarizing how a 20-point curve differs from its default."""
        if len(cur) != 20 or len(defs) != 20 or all(abs(a - b) < 1e-4 for a, b in zip(cur, defs)):
            return "", ""
        import math

        changed = [(i + 1, defs[i], cur[i]) for i in range(20) if abs(cur[i] - defs[i]) > 0.004]
        badge = ""
        shape_desc = ""

        if all(abs(v) <= 1e-4 for v in cur):
            badge = "All 0"
            shape_desc = "All 20 points set to 0.00"
        else:
            preset_labels = (
                ("linear", "Linear", "Preset: Linear"),
                ("steep", "Elite Steep", "Preset: Elite Steep"),
                ("diminish", "Diminishing", "Preset: Diminishing"),
                ("scurve", "S-Curve", "Preset: S-Curve"),
                ("thresh", "Thresh 12+", "Preset: Threshold 12+"),
                ("flat", "Flat 0.50", "Preset: Flat (0.50)"),
            )
            for pkey, plbl, pdesc in preset_labels:
                ref = self._curve_preset_points(pkey)
                if max(abs(a - b) for a, b in zip(cur, ref)) <= 0.007:
                    badge = plbl
                    shape_desc = pdesc
                    break

        if not badge:
            if max(cur) - min(cur) <= 0.002:
                badge = f"Flat {cur[0]:.2f}"
                shape_desc = f"Flat constant curve ({cur[0]:.2f})"
            else:
                # Check Power Shape (t ** pw)
                pw_samples: list[float] = []
                for idx in (4, 9, 14):
                    t = idx / 19.0
                    v = cur[idx]
                    if 0.005 < v < 0.995:
                        pw_samples.append(math.log(v) / math.log(t))
                if pw_samples:
                    pw = sum(pw_samples) / len(pw_samples)
                    if 0.25 <= pw <= 4.0:
                        err = max(abs(cur[i] - ((i / 19.0) ** pw)) for i in range(20))
                        if err <= 0.009:
                            badge = f"Pow {pw:.2f}"
                            shape_desc = f"Power Shape (p = {pw:.2f})"

        if not badge:
            if cur[0] - cur[19] >= 0.15 and sum(1 for i in range(19) if cur[i + 1] <= cur[i] + 0.02) >= 16:
                badge = "Inverted"
                shape_desc = f"Inverted curve ({cur[0]:.2f} → {cur[19]:.2f})"
            elif len(changed) == 1:
                lvl, dv, cv = changed[0]
                badge = f"@{lvl}→{cv:.2f}"
                shape_desc = f"Level {lvl} edited ({dv:.2f} → {cv:.2f})"
            elif 2 <= len(changed) <= 4:
                avg_d = sum(cv - dv for _, dv, cv in changed) / len(changed)
                badge = f"{len(changed)} pts ({avg_d:+.2f})"
                shape_desc = f"{len(changed)} points edited (avg {avg_d:+.2f})"
            else:
                avg_d = sum(cur[i] - defs[i] for i in range(20)) / 20.0
                badge = f"Custom ({avg_d:+.2f})" if abs(avg_d) >= 0.015 else "Custom"
                shape_desc = f"Custom curve ({len(changed)} pts modified, avg {avg_d:+.2f})"

        tip_lines = [shape_desc]
        if 1 <= len(changed) <= 6:
            for lvl, dv, cv in changed:
                tip_lines.append(f"• Level {lvl}: {dv:.2f} → {cv:.2f}")
        else:
            for idx in (0, 4, 9, 14, 19):
                tip_lines.append(f"• Level {idx + 1}: {defs[idx]:.2f} → {cur[idx]:.2f}")
        return badge, "\n".join(tip_lines)

    def _update_curve_pool_buttons(self) -> None:
        out_n = len(self.custom_curves.get("outfield", {}))
        gk_n = len(self.custom_curves.get("gk", {}))
        self.btn_pool_out.setText(f"Outfield ({out_n})" if out_n else "Outfield")
        self.btn_pool_gk.setText(f"Goalkeeper ({gk_n})" if gk_n else "Goalkeeper")

    def _apply_curve_item_style(self, item: QListWidgetItem, attr: str) -> None:
        cur, defs = self._get_curve_pair(self._cur_curve_pool, attr)
        badge, tip_body = self._describe_curve_change(cur, defs)
        item.setData(Qt.ItemDataRole.UserRole, attr)
        item.setData(_ROLE_BASE_TEXT, attr)
        item.setData(_ROLE_CHANGE_BADGE, badge)
        item.setText(f"{attr}  ● {badge}" if badge else attr)
        syn_formulas = self.curve_meta.get(self._cur_curve_pool, {}).get("synergy_formulas") or self.pos_meta.get("synergy_formulas") or {}
        formula_line = ""
        if attr in syn_formulas:
            formula_line = f"Synergy: {' × '.join(syn_formulas[attr])}"
        elif attr == POS_FAMILIARITY_ATTR:
            formula_line = "Maps 1–20 FM Position Familiarity to [0.00..1.00]"
        pool_lbl = "Goalkeeper" if self._cur_curve_pool == "gk" else "Outfield"
        if badge:
            body = f"{formula_line}\n\n{tip_body}" if formula_line else tip_body
            tip_html = format_tooltip_html(
                f"{attr} ({pool_lbl}) — {badge}",
                body,
                title_color="#fbbf24" if self.palette.get("key") != "daylight" else "#b45309",
            )
            item.setToolTip(tip_html)
        elif formula_line:
            item.setToolTip(format_tooltip_html(f"{attr} ({pool_lbl})", formula_line))
        else:
            item.setToolTip("")

    def _refresh_curve_list_item(self, attr: str) -> None:
        for i in range(self.curve_list.count()):
            item = self.curve_list.item(i)
            if item is not None and str(item.data(Qt.ItemDataRole.UserRole) or "") == attr:
                self._apply_curve_item_style(item, attr)
                break
        self._update_curve_pool_buttons()

    def _switch_curve_pool(self, pool: str) -> None:
        self._cur_curve_pool = pool
        self.btn_pool_out.setChecked(pool == "outfield")
        self.btn_pool_gk.setChecked(pool == "gk")
        self._populate_curve_list()

    def _populate_curve_list(self) -> None:
        q = self.le_curve_search.text().strip().lower()
        pmeta = self.curve_meta.get(self._cur_curve_pool, {})
        attrs = pmeta.get("attrs", [])
        prev_attr = self._cur_curve_attr
        self.curve_list.blockSignals(True)
        self.curve_list.clear()
        sel_row = 0
        for attr in attrs:
            if q and q not in attr.lower():
                continue
            item = QListWidgetItem(attr)
            self._apply_curve_item_style(item, attr)
            self.curve_list.addItem(item)
            if attr == prev_attr:
                sel_row = self.curve_list.count() - 1
        self.curve_list.blockSignals(False)
        self._update_curve_pool_buttons()
        if self.curve_list.count() > 0:
            self.curve_list.setCurrentRow(sel_row)
            self._on_curve_attr_selected(self.curve_list.currentItem(), None)

    def _get_curve_pair(self, pool: str, attr: str) -> tuple[list[float], list[float]]:
        pmeta = self.curve_meta.get(pool, {})
        linear = [i / 19.0 for i in range(20)]
        raw_defs = pmeta.get("defaults", {}).get(attr)
        defs = [float(x) for x in raw_defs[:20]] if (isinstance(raw_defs, list) and len(raw_defs) >= 20) else list(linear)
        raw_cur = self.custom_curves.get(pool, {}).get(attr)
        cur = [float(x) for x in raw_cur[:20]] if (isinstance(raw_cur, list) and len(raw_cur) >= 20) else list(defs)
        return cur, defs

    def _on_curve_attr_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        attr = str(current.data(Qt.ItemDataRole.UserRole) or "")
        if not attr:
            return
        self._cur_curve_attr = attr
        pool_lbl = "Goalkeeper" if self._cur_curve_pool == "gk" else "Outfield"
        syn_formulas = self.curve_meta.get(self._cur_curve_pool, {}).get("synergy_formulas") or self.pos_meta.get("synergy_formulas") or {}
        if attr in syn_formulas:
            sub = " × ".join(syn_formulas[attr])
            self.lbl_curve_title.setText(f"{attr} ({sub}) — Drag points to edit")
        elif attr == POS_FAMILIARITY_ATTR:
            self.lbl_curve_title.setText(f"{attr} (1–20 Familiarity) — Drag points to edit")
        else:
            self.lbl_curve_title.setText(f"{attr} ({pool_lbl}) — Drag points to edit")
        cur, defs = self._get_curve_pair(self._cur_curve_pool, attr)
        self.curve_canvas.set_curves(cur, defs)
        self._sync_curve_spins(cur)

    def _sync_curve_spins(self, pts: list[float]) -> None:
        for i, sp in enumerate(self._curve_spins):
            sp.blockSignals(True)
            sp.setValue(float(pts[i]) if i < len(pts) else 0.0)
            sp.blockSignals(False)

    def _store_curve(self, pts: list[float]) -> None:
        if not self._cur_curve_attr:
            return
        _, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        same = all(abs(a - b) < 1e-4 for a, b in zip(pts, defs))
        bucket = self.custom_curves.setdefault(self._cur_curve_pool, {})
        if same:
            bucket.pop(self._cur_curve_attr, None)
            if not bucket:
                self.custom_curves.pop(self._cur_curve_pool, None)
        else:
            bucket[self._cur_curve_attr] = [round(float(x), 6) for x in pts]
        self._refresh_curve_list_item(self._cur_curve_attr)
        self._update_status_pill()

    def _on_canvas_curve_dragged(self, pts: list[float]) -> None:
        self._sync_curve_spins(pts)
        self._store_curve(pts)

    def _on_curve_spin_changed(self, idx: int) -> None:
        if not self._cur_curve_attr:
            return
        cur, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        cur[idx] = round(float(self._curve_spins[idx].value()), 6)
        self.curve_canvas.set_curves(cur, defs)
        self._store_curve(cur)

    def _apply_curve_preset(self, preset: str) -> None:
        if not self._cur_curve_attr:
            return
        pts = self._curve_preset_points(preset)
        _, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        self.curve_canvas.set_curves(pts, defs)
        self._sync_curve_spins(pts)
        self._store_curve(pts)

    def _zero_selected_curve(self) -> None:
        if not self._cur_curve_attr:
            return
        pts = [0.0] * 20
        _, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        self.curve_canvas.set_curves(pts, defs)
        self._sync_curve_spins(pts)
        self._store_curve(pts)

    def _on_power_slider(self, iv: int) -> None:
        pw = iv / 100.0
        self.lbl_power.setText(f"{pw:.2f}")
        if not self._cur_curve_attr:
            return
        pts = [round((i / 19.0) ** pw, 4) for i in range(20)]
        _, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        self.curve_canvas.set_curves(pts, defs)
        self._sync_curve_spins(pts)
        self._store_curve(pts)

    def _reset_selected_curve(self) -> None:
        if not self._cur_curve_attr:
            return
        if self._cur_curve_pool in self.custom_curves:
            self.custom_curves[self._cur_curve_pool].pop(self._cur_curve_attr, None)
            if not self.custom_curves[self._cur_curve_pool]:
                self.custom_curves.pop(self._cur_curve_pool, None)
        cur, defs = self._get_curve_pair(self._cur_curve_pool, self._cur_curve_attr)
        self.curve_canvas.set_curves(cur, defs)
        self._sync_curve_spins(cur)
        self._refresh_curve_list_item(self._cur_curve_attr)
        self._update_status_pill()

    # ── Tab 4: Dev Age Curve ─────────────────────────────────────────
    def _build_tab_dev_age(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        hint = QLabel("Customize how strongly each age contributes to annual CA growth (1.00 = peak growth rate). Goalkeepers automatically use the GK Age Shift.", w)
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.dev_age_canvas = DevAgeCanvasWidget(self.palette, w)
        lay.addWidget(self.dev_age_canvas)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._age_spins.clear()
        ages = [str(a) for a in range(15, 29)] + ["post_peak"]
        for idx, akey in enumerate(ages):
            r_i, c_i = divmod(idx, 5)
            holder = QFrame(w)
            holder.setObjectName("CurveCell")
            holder.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            box = QHBoxLayout(holder)
            box.setContentsMargins(5, 3, 5, 3)
            box.setSpacing(6)
            lbl = QLabel("Age 29+:" if akey == "post_peak" else f"Age {akey}:", holder)
            lbl.setObjectName("MutedLabel")
            sp = QDoubleSpinBox(holder)
            sp.setLocale(QLocale.c())
            sp.setRange(0.0, 1.5)
            sp.setDecimals(3)
            sp.setSingleStep(0.05)
            sp.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.valueChanged.connect(self._refresh_dev_age_chart)
            box.addWidget(lbl)
            box.addWidget(sp)
            grid.addWidget(holder, r_i, c_i)
            self._age_spins[akey] = sp
        lay.addLayout(grid)

        rst_row = QHBoxLayout()
        btn_zero_age = QPushButton("Set All to 0", w)
        btn_zero_age.setToolTip("Set every age growth factor (15–29+) to 0.000 so you can customize specific ages.")
        btn_zero_age.clicked.connect(self._zero_dev_age_curve)
        btn_rst_age = QPushButton("Reset Age Curve to Model Defaults", w)
        btn_rst_age.clicked.connect(self._reset_dev_age_curve)
        rst_row.addWidget(btn_zero_age)
        rst_row.addWidget(btn_rst_age)
        rst_row.addStretch(1)
        lay.addLayout(rst_row)
        lay.addStretch(1)
        return w

    def _refresh_dev_age_chart(self) -> None:
        out = [float(self._age_spins[str(a)].value()) for a in range(15, 29)]
        post = float(self._age_spins["post_peak"].value())
        out.append(post)
        shift = float(self.sp_gk_shift.value())
        gk: list[float] = []
        for age in range(15, 30):
            eff = age - shift
            if eff <= 15.0:
                gk.append(out[0])
            elif eff >= 29.0:
                gk.append(post)
            else:
                lo = int(eff)
                frac = eff - lo
                v_lo = out[lo - 15]
                v_hi = out[min(14, lo + 1 - 15)]
                gk.append(v_lo + (v_hi - v_lo) * frac)
        is_emp = (str(self.cb_dev_mode.currentData() or "empirical") == "empirical") if hasattr(self, "cb_dev_mode") else True
        self.dev_age_canvas.set_series(out, gk, show_gk=is_emp)
        self._update_status_pill()

    def _zero_dev_age_curve(self) -> None:
        for sp in self._age_spins.values():
            sp.blockSignals(True)
            sp.setValue(0.0)
            sp.blockSignals(False)
        self._refresh_dev_age_chart()

    def _reset_dev_age_curve(self) -> None:
        mode = self.cb_dev_mode.currentData() or "empirical"
        base = DEFAULT_EMPIRICAL_AGE_MAP if mode == "empirical" else _LEGACY_BASELINE_AGE_REF
        for a in range(15, 29):
            sp = self._age_spins[str(a)]
            sp.blockSignals(True)
            sp.setValue(float(base.get(str(a), 0.01)))
            sp.blockSignals(False)
        self._age_spins["post_peak"].blockSignals(True)
        self._age_spins["post_peak"].setValue(0.01)
        self._age_spins["post_peak"].blockSignals(False)
        self._refresh_dev_age_chart()

    # ── Tab 5: Privacy & Masking ─────────────────────────────────────
    def _build_tab_privacy(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # Quick presets
        pcard = QFrame(w)
        pcard.setObjectName("Card")
        pl = QHBoxLayout(pcard)
        pl.addWidget(QLabel("Quick Presets:", pcard))
        for lbl, pkey in (
            ("Full Visibility (Default)", "full"),
            ("No CA / PA Spoilers", "no_capa"),
            ("Pure Fog-of-War", "fog"),
        ):
            b = QPushButton(lbl, pcard)
            b.clicked.connect(lambda _c=False, pk=pkey: self._apply_privacy_preset(pk))
            pl.addWidget(b)
        pl.addStretch(1)
        lay.addWidget(pcard)

        # Ability & Dev visibility
        c1 = QFrame(w)
        c1.setObjectName("Card")
        l1 = QVBoxLayout(c1)
        t1 = QLabel("Hide Ability, Projection & Reputation Data", c1)
        t1.setObjectName("CardTitle")
        l1.addWidget(t1)
        g1 = QGridLayout()
        self.chk_hide_ca = QCheckBox("Hide Current Ability (CA)", c1)
        self.chk_hide_pa = QCheckBox("Hide Potential Ability (PA)", c1)
        self.chk_hide_gap = QCheckBox("Hide Headroom (Gap)", c1)
        self.chk_hide_dev = QCheckBox("Hide Dev% && GADev%", c1)
        self.chk_hide_proj = QCheckBox("Hide Projected CA", c1)
        self.chk_hide_rep = QCheckBox("Hide Reputation Columns", c1)
        self.chk_excl_hidden = QCheckBox("Exclude Hidden Attributes from DWRS Ratings", c1)
        self.chk_excl_hidden.toggled.connect(self._on_excl_hidden_toggled)
        for idx, cb in enumerate((self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap, self.chk_hide_dev, self.chk_hide_proj, self.chk_hide_rep)):
            cb.toggled.connect(self._update_status_pill)
            g1.addWidget(cb, idx // 3, idx % 3)
        l1.addLayout(g1)
        l1.addWidget(self.chk_excl_hidden)
        lay.addWidget(c1)

        # Attribute Masking
        c2 = QFrame(w)
        c2.setObjectName("Card")
        l2 = QVBoxLayout(c2)
        t2 = QLabel("Attribute Masking (Fog of War)", c2)
        t2.setObjectName("CardTitle")
        l2.addWidget(t2)
        g2 = QGridLayout()
        self.cb_mask_mode = QComboBox(c2)
        self.cb_mask_mode.addItem("Off — Show exact attributes", "off")
        self.cb_mask_mode.addItem("Scouted Band Ranges (e.g. 12-15)", "band_ranges")
        self.cb_mask_mode.addItem("Export-Only (exact from CSV, masked otherwise)", "export_only")
        self.cb_mask_mode.currentIndexChanged.connect(self._update_status_pill)
        band_tip = format_tooltip_html(
            "Attribute Band Width (Fog of War)",
            "Controls how wide the masked attribute range is for players outside your club.\n\n"
            "• Choose a preset band width (±3, ±4, ±5, ±6) or pick 'Custom Band Width…' to enter any span from 1 to 19.\n"
            "• Masked ranges are colored automatically using Football Manager's attribute color tiers.\n"
            "• Note: FM27 .fm save files store only exact true attributes (not FM's live per-attribute scouted band widths, which FM computes in memory at runtime). "
            "To show FM's exact variable in-game ranges, switch Masking Mode to 'Export-Only' with an in-game CSV/HTML export.",
        )
        self.cb_mask_style = QComboBox(c2)
        self.cb_mask_style.addItem("±3 Band (Tight — e.g. 12–15)", "range_tight")
        self.cb_mask_style.addItem("±4 Band (Medium — e.g. 12–16)", "range_4")
        self.cb_mask_style.addItem("±5 Band (Wide — e.g. 11–16)", "range_wide")
        self.cb_mask_style.addItem("±6 Band (Very Wide — e.g. 10–16)", "range_6")
        self.cb_mask_style.addItem("Custom Band Width…", "range_custom")
        self.cb_mask_style.addItem("Completely Hidden (—)", "hidden")
        self.cb_mask_style.setToolTip(band_tip)
        self.cb_mask_style.currentIndexChanged.connect(self._sync_mask_style_ui)

        self.sp_mask_band_span = QSpinBox(c2)
        self.sp_mask_band_span.setRange(1, 19)
        self.sp_mask_band_span.setValue(4)
        self.sp_mask_band_span.setFixedWidth(64)
        self.sp_mask_band_span.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_mask_band_span.setToolTip(band_tip)
        self.sp_mask_band_span.setVisible(False)
        self.sp_mask_band_span.valueChanged.connect(self._update_status_pill)
        self.lbl_mask_band_pts = QLabel("pts", c2)
        self.lbl_mask_band_pts.setObjectName("MutedLabel")
        self.lbl_mask_band_pts.setVisible(False)

        band_row = QHBoxLayout()
        band_row.setContentsMargins(0, 0, 0, 0)
        band_row.setSpacing(6)
        band_row.addWidget(self.cb_mask_style, 1)
        band_row.addWidget(self.sp_mask_band_span)
        band_row.addWidget(self.lbl_mask_band_pts)
        band_w = QWidget(c2)
        band_w.setLayout(band_row)

        lbl_band_style = QLabel("Band Style:", c2)
        lbl_band_style.setToolTip(band_tip)

        self.chk_mask_own = QCheckBox("Always reveal own club players", c2)
        self.chk_mask_ratings = QCheckBox("Hide role ratings for masked players", c2)
        self.chk_mask_own.toggled.connect(self._update_status_pill)
        self.chk_mask_ratings.toggled.connect(self._update_status_pill)
        g2.addWidget(QLabel("Masking Mode:"), 0, 0)
        g2.addWidget(self.cb_mask_mode, 0, 1)
        g2.addWidget(lbl_band_style, 0, 2)
        g2.addWidget(band_w, 0, 3)
        g2.addWidget(self.chk_mask_own, 1, 0, 1, 2)
        g2.addWidget(self.chk_mask_ratings, 1, 2, 1, 2)
        l2.addLayout(g2)
        lay.addWidget(c2)

        # Individual 13 hidden attributes
        c3 = QFrame(w)
        c3.setObjectName("Card")
        l3 = QVBoxLayout(c3)
        h3 = QHBoxLayout()
        t3 = QLabel("Hide Specific Hidden Attributes (13)", c3)
        t3.setObjectName("CardTitle")
        btn_ha_all = QPushButton("Hide All 13", c3)
        btn_ha_none = QPushButton("Show All 13", c3)
        btn_ha_all.clicked.connect(lambda: [cb.setChecked(True) for cb in self._priv_hidden_checks.values()])
        btn_ha_none.clicked.connect(lambda: [cb.setChecked(False) for cb in self._priv_hidden_checks.values()])
        h3.addWidget(t3)
        h3.addStretch(1)
        h3.addWidget(btn_ha_all)
        h3.addWidget(btn_ha_none)
        l3.addLayout(h3)

        g3 = QGridLayout()
        self._priv_hidden_checks.clear()
        for idx, (key, label, cat, _core) in enumerate(PRIVACY_HIDDEN_ATTR_META):
            cb = QCheckBox(f"{label} ({cat.replace('&', '&&')})", c3)
            cb.toggled.connect(self._update_status_pill)
            self._priv_hidden_checks[key] = cb
            g3.addWidget(cb, idx // 3, idx % 3)
        l3.addLayout(g3)
        lay.addWidget(c3)
        lay.addStretch(1)
        scroll.setWidget(w)
        return scroll

    def _apply_privacy_preset(self, preset: str) -> None:
        if preset == "full":
            for cb in (self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap, self.chk_hide_dev, self.chk_hide_proj, self.chk_hide_rep, self.chk_excl_hidden, self.chk_mask_ratings):
                cb.setChecked(False)
            if hasattr(self, "chk_hidden_hg"):
                self.chk_hidden_hg.setChecked(True)
            self.chk_mask_own.setChecked(True)
            self.cb_mask_mode.setCurrentIndex(0)
            for cb in self._priv_hidden_checks.values():
                cb.setChecked(False)
        elif preset == "no_capa":
            self.chk_hide_ca.setChecked(True)
            self.chk_hide_pa.setChecked(True)
            self.chk_hide_gap.setChecked(True)
            self.chk_hide_dev.setChecked(True)
            self.chk_hide_proj.setChecked(True)
            self.chk_hide_rep.setChecked(False)
            self.chk_excl_hidden.setChecked(False)
            self.chk_mask_ratings.setChecked(False)
            if hasattr(self, "chk_hidden_hg"):
                self.chk_hidden_hg.setChecked(True)
            self.cb_mask_mode.setCurrentIndex(0)
            for cb in self._priv_hidden_checks.values():
                cb.setChecked(False)
        else:  # fog
            for cb in (self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap, self.chk_hide_dev, self.chk_hide_proj, self.chk_hide_rep, self.chk_excl_hidden, self.chk_mask_own, self.chk_mask_ratings):
                cb.setChecked(True)
            self.cb_mask_mode.setCurrentIndex(1)
            for cb in self._priv_hidden_checks.values():
                cb.setChecked(True)
        self._update_status_pill()

    # ── Tab 6: Theme & Facepack ──────────────────────────────────────
    def _build_tab_theme(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        c1 = QFrame(w)
        c1.setObjectName("Card")
        g1 = QGridLayout(c1)
        g1.setHorizontalSpacing(12)
        g1.setVerticalSpacing(8)
        t1 = QLabel("Appearance", c1)
        t1.setObjectName("CardTitle")
        g1.addWidget(t1, 0, 0, 1, 4)

        self.cb_theme = QComboBox(c1)
        for k, td in THEMES.items():
            self.cb_theme.addItem(td["label"], k)
        self.cb_density = QComboBox(c1)
        self.cb_density.addItem("Compact", "compact")
        self.cb_density.addItem("Comfortable (Default)", "comfortable")
        self.cb_density.addItem("Large", "large")

        self.le_accent = QLineEdit(c1)
        self.le_accent.setPlaceholderText("Default theme accent (e.g. #60a5fa)")
        btn_pick_col = QPushButton("Pick Color…", c1)
        btn_pick_col.clicked.connect(self._pick_accent_color)
        btn_clr_col = QPushButton("Default", c1)
        btn_clr_col.clicked.connect(lambda: self.le_accent.clear())

        self.chk_high_contrast = QCheckBox("High-Contrast Bold Numbers", c1)

        self.cb_height_unit = QComboBox(c1)
        self.cb_height_unit.addItem("Centimeters (cm — e.g. 192 cm)", "cm")
        self.cb_height_unit.addItem("Feet & Inches (ft'in\" — e.g. 6'4\")", "ft")

        g1.addWidget(QLabel("Theme:"), 1, 0)
        g1.addWidget(self.cb_theme, 1, 1)
        g1.addWidget(QLabel("Row Density:"), 1, 2)
        g1.addWidget(self.cb_density, 1, 3)
        g1.addWidget(QLabel("Height Unit:"), 2, 0)
        g1.addWidget(self.cb_height_unit, 2, 1)
        g1.addWidget(self.chk_high_contrast, 2, 2, 1, 2)
        g1.addWidget(QLabel("Custom Accent:"), 3, 0)
        ah = QHBoxLayout()
        ah.addWidget(self.le_accent, 1)
        ah.addWidget(btn_pick_col)
        ah.addWidget(btn_clr_col)
        aw = QWidget(c1)
        aw.setLayout(ah)
        g1.addWidget(aw, 3, 1, 1, 3)
        lay.addWidget(c1)
        lay.addStretch(1)
        return w

    # ── Tab 8: Files & Engine ────────────────────────────────────────
    def _build_tab_system(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        # Facepack card (clean consumer-facing text, no internal jargon!)
        c2 = QFrame(w)
        c2.setObjectName("Card")
        l2 = QVBoxLayout(c2)
        l2.setContentsMargins(14, 12, 14, 12)
        l2.setSpacing(8)
        t2 = QLabel("Player Facepack Folder (Optional)", c2)
        t2.setObjectName("CardTitle")
        l2.addWidget(t2)
        desc = QLabel(
            "Point to your Football Manager facepack folder to show player portraits in the side profile panel. Leave blank if you don't use a facepack.",
            c2,
        )
        desc.setObjectName("MutedLabel")
        desc.setWordWrap(True)
        l2.addWidget(desc)
        frow = QHBoxLayout()
        self.le_facepack = QLineEdit(c2)
        self.le_facepack.setPlaceholderText("Optional — e.g. Documents/Sports Interactive/Football Manager 27/graphics/faces")
        btn_fb = QPushButton("Browse…", c2)
        btn_fc = QPushButton("Clear", c2)
        btn_fb.clicked.connect(self._browse_facepack)
        btn_fc.clicked.connect(lambda: self.le_facepack.clear())
        frow.addWidget(self.le_facepack, 1)
        frow.addWidget(btn_fb)
        frow.addWidget(btn_fc)
        l2.addLayout(frow)
        lay.addWidget(c2)

        c3 = QFrame(w)
        c3.setObjectName("Card")
        l3 = QVBoxLayout(c3)
        l3.setContentsMargins(14, 12, 14, 12)
        l3.setSpacing(8)
        t3 = QLabel("Save File Parser Engine", c3)
        t3.setObjectName("CardTitle")
        l3.addWidget(t3)
        pdesc = QLabel(
            "Rust Multi-Core Native decodes .fm saves across all CPU cores (default). "
            "If an fmsave update changes game layouts before our native binary updates, FMPY27 automatically "
            "switches to Python fmsave compatibility mode at startup — and restores Rust once compatible again.",
            c3,
        )
        pdesc.setObjectName("MutedLabel")
        pdesc.setWordWrap(True)
        l3.addWidget(pdesc)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Parser Engine:", c3))
        self.cb_parser_mode = QComboBox(c3)
        self.cb_parser_mode.addItem("Rust Multi-Core Native (Default — Auto-Fallback)", "rust")
        self.cb_parser_mode.addItem("Python fmsave (Compatibility Mode)", "python")
        prow.addWidget(self.cb_parser_mode, 1)
        l3.addLayout(prow)
        self.lbl_parser_status = QLabel("", c3)
        self.lbl_parser_status.setObjectName("MutedLabel")
        self.lbl_parser_status.setWordWrap(True)
        l3.addWidget(self.lbl_parser_status)
        lay.addWidget(c3)

        lay.addStretch(1)
        return w

    def _pick_accent_color(self) -> None:
        cur = QColor(self.le_accent.text().strip() or self.palette.get("accent", "#60a5fa"))
        if not cur.isValid():
            cur = QColor(self.palette.get("accent", "#60a5fa"))
        col = QColorDialog.getColor(cur, self, "Choose Custom Accent Color")
        if col.isValid():
            self.le_accent.setText(col.name())

    def _browse_facepack(self) -> None:
        raw = clean_path_text(self.le_facepack.text())
        start_path = resolve_app_path(raw) if raw else Path.home()
        start = str(start_path) if start_path.is_dir() else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Player Facepack Folder", start)
        if chosen:
            self.le_facepack.setText(chosen)

    # ── Load & sync all tabs ─────────────────────────────────────────
    def _set_combo_data(self, cb: QComboBox, data: Any) -> None:
        for i in range(cb.count()):
            if cb.itemData(i) == data:
                cb.setCurrentIndex(i)
                return

    def _rebuild_engine_metadata(self) -> None:
        """Refresh pos_meta & role_meta defaults whenever rating_mode or hidden-attr inclusion changes."""
        try:
            mode = str(self.cb_rating_mode.currentData() or self.dwrs_cfg.get("rating_mode", "strict"))
            inc_hg = bool(self.chk_hidden_hg.isChecked()) and not (
                hasattr(self, "chk_excl_hidden") and bool(self.chk_excl_hidden.isChecked())
            )
            tmp_eng = self.state._build_engine({
                "rating_mode": mode,
                "include_hidden_hg": inc_hg,
                "custom_synergies": self.custom_synergies,
            })
            self.pos_meta = copy.deepcopy(tmp_eng.position_weights_metadata())
            self.role_meta = copy.deepcopy(tmp_eng.role_mods_metadata())
            self._refresh_synergy_metadata()
        except Exception:
            pass

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1 and getattr(self, "_weights_rows_dirty", False):
            self._weights_rows_dirty = False
            self._refresh_all_weight_target_items()
            if hasattr(self, "weight_rows_lay"):
                self._render_weight_rows()

    def _on_hidden_hg_toggled(self, checked: bool) -> None:
        if checked and hasattr(self, "chk_excl_hidden") and self.chk_excl_hidden.isChecked():
            self.chk_excl_hidden.blockSignals(True)
            self.chk_excl_hidden.setChecked(False)
            self.chk_excl_hidden.blockSignals(False)
        self._rebuild_engine_metadata()
        if hasattr(self, "weight_rows_lay"):
            self._render_weight_rows()
        self._update_status_pill()

    def _on_excl_hidden_toggled(self, checked: bool) -> None:
        if checked and hasattr(self, "chk_hidden_hg") and self.chk_hidden_hg.isChecked():
            self.chk_hidden_hg.blockSignals(True)
            self.chk_hidden_hg.setChecked(False)
            self.chk_hidden_hg.blockSignals(False)
        self._rebuild_engine_metadata()
        if hasattr(self, "weight_rows_lay"):
            self._render_weight_rows()
        self._update_status_pill()

    def _sync_mask_style_ui(self) -> None:
        style = str(self.cb_mask_style.currentData() or "range_tight")
        is_custom = style == "range_custom"
        self.sp_mask_band_span.setVisible(is_custom)
        if hasattr(self, "lbl_mask_band_pts"):
            self.lbl_mask_band_pts.setVisible(is_custom)
        if hasattr(self, "status_pill"):
            self._update_status_pill()

    def _on_pos_fam_slider(self, iv: int) -> None:
        if self._pos_fam_syncing:
            return
        self._pos_fam_syncing = True
        try:
            self.sp_pos_fam.setValue(float(iv))
        finally:
            self._pos_fam_syncing = False
        self._refresh_pos_fam_ui()

    def _on_pos_fam_spin(self, val: float) -> None:
        if self._pos_fam_syncing:
            return
        self._pos_fam_syncing = True
        try:
            self.sl_pos_fam.setValue(max(-100, min(100, int(round(val)))))
        finally:
            self._pos_fam_syncing = False
        self._refresh_pos_fam_ui()

    def _on_pos_fam_scope_changed(self) -> None:
        self._refresh_pos_fam_ui()

    def _reset_global_pos_fam(self) -> None:
        self._pos_fam_syncing = True
        try:
            self.sp_pos_fam.setValue(0.0)
            self.sl_pos_fam.setValue(0)
            self._set_combo_data(self.cb_pos_fam_scope, "both")
        finally:
            self._pos_fam_syncing = False
        self._refresh_pos_fam_ui()

    def _prune_redundant_pos_fam_overrides(self) -> None:
        g_pf_val, _ = self._inherited_pos_fam_for_group()
        for gid in list(self.custom_weights.keys()):
            ov = self.custom_weights[gid]
            if POS_FAMILIARITY_ATTR in ov and abs(float(ov[POS_FAMILIARITY_ATTR]) - g_pf_val) < 1e-4:
                ov.pop(POS_FAMILIARITY_ATTR, None)
                if not ov:
                    self.custom_weights.pop(gid, None)
        mode = self._cur_rating_mode()
        stratum_by_role = {str(r["id"]): str(r.get("stratum", "")) for r in self.role_meta.get("roles", [])}
        for rid in list(self.custom_role_familiarity.keys()):
            is_standalone = (mode == "role_blank") or (rid in self.custom_role_weights)
            inh_pf_val, _ = self._inherited_pos_fam_for_role(stratum_by_role.get(rid, ""), is_standalone=is_standalone)
            if abs(float(self.custom_role_familiarity[rid]) - inh_pf_val) < 1e-4:
                self.custom_role_familiarity.pop(rid, None)

    def _refresh_all_weight_target_items(self) -> None:
        if not hasattr(self, "cb_weight_target"):
            return
        for i in range(self.cb_weight_target.count()):
            tid = self.cb_weight_target.itemData(i)
            if tid:
                self._refresh_weight_target_item(str(tid))

    def _refresh_pos_fam_ui(self) -> None:
        val = float(self.sp_pos_fam.value())
        scope = str(self.cb_pos_fam_scope.currentData() or "both")
        self.btn_pos_fam_reset.setVisible(abs(val) > 1e-4 or scope != "both")
        if not getattr(self, "_committing_inputs", False):
            # Defer pruning until _collect_payload() so multi-digit typing / slider drags never delete existing overrides;
            # defer row widget recreation until the Weights & Roles tab is actually viewed.
            if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
                self._refresh_all_weight_target_items()
                if hasattr(self, "weight_rows_lay"):
                    self._render_weight_rows()
            else:
                self._weights_rows_dirty = True
        self._update_status_pill()

    def _load_all_controls(self) -> None:
        d = self.dwrs_cfg
        p = self.priv_cfg
        dev = self.dev_cfg
        try:
            self._preserved_min_pos = max(1, min(20, int(d.get("min_position_rating", 15))))
        except (TypeError, ValueError):
            self._preserved_min_pos = 15

        # Block signals while populating widgets to avoid side effects and redundant rebuilds
        excl_hidden = bool(p.get("exclude_hidden_from_ratings", False))
        inc_hidden = bool(d.get("include_hidden_hg", True)) and not excl_hidden

        for w in (
            self.cb_rating_mode, self.chk_hidden_hg, self.sp_pos_fam, self.sl_pos_fam, self.cb_pos_fam_scope,
            self.sp_role_share, self.sl_role_share, self.sp_gk_role_share, self.sl_gk_role_share,
            self.sp_key_factor, self.sp_pref_factor, self.cb_dev_mode, self.chk_gap_aware,
            self.sp_prof_w, self.sp_amb_w, self.sp_det_w, self.sp_wor_w, self.sp_gk_shift,
            self.sp_ca_scale, self.sp_nat_bonus, self.sp_inj_pen,
            self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap, self.chk_hide_dev,
            self.chk_hide_proj, self.chk_hide_rep, self.chk_excl_hidden,
            self.cb_mask_mode, self.cb_mask_style, self.sp_mask_band_span,
            self.chk_mask_own, self.chk_mask_ratings,
            self.cb_theme, self.cb_density, self.cb_height_unit, self.cb_parser_mode,
            *self._priv_hidden_checks.values(),
        ):
            w.blockSignals(True)
        try:
            self._set_combo_data(self.cb_rating_mode, str(d.get("rating_mode", "strict")))
            self.chk_hidden_hg.setChecked(inc_hidden)
            pf_v = normalize_pos_familiarity_boost(d.get("pos_familiarity_boost", 0.0))
            pf_sc = normalize_pos_familiarity_scope(d.get("pos_familiarity_scope", "both"))
            self.sp_pos_fam.setValue(pf_v)
            self.sl_pos_fam.setValue(max(-100, min(100, int(round(pf_v)))))
            self._set_combo_data(self.cb_pos_fam_scope, pf_sc)
            self.btn_pos_fam_reset.setVisible(abs(pf_v) > 1e-4 or pf_sc != "both")

            rs_v = float(d.get("role_share", 0.33))
            gks_v = float(d.get("gk_role_share", 0.2))
            self.sp_role_share.setValue(rs_v)
            self.sl_role_share.setValue(max(0, min(95, int(round(rs_v * 100.0)))))
            self.sp_gk_role_share.setValue(gks_v)
            self.sl_gk_role_share.setValue(max(0, min(95, int(round(gks_v * 100.0)))))
            self.sp_key_factor.setValue(float(d.get("key_factor", 1.5)))
            self.sp_pref_factor.setValue(float(d.get("preferable_factor", 1.2)))

            self._set_combo_data(self.cb_dev_mode, str(dev.get("dev_mode", "empirical")))
            self.chk_gap_aware.setChecked(bool(dev.get("gap_aware", False)))
            self.sp_prof_w.setValue(float(dev.get("prof_weight", 0.5)))
            self.sp_amb_w.setValue(float(dev.get("amb_weight", 0.25)))
            self.sp_det_w.setValue(float(dev.get("det_weight", 0.25)))
            self.sp_wor_w.setValue(float(dev.get("work_rate_weight", 0.0)))
            self.sp_gk_shift.setValue(float(dev.get("gk_age_shift", 2.5)))
            self.sp_ca_scale.setValue(float(dev.get("annual_ca_scale", 15.0)))
            self.sp_nat_bonus.setValue(float(dev.get("natural_fitness_bonus", 0.06)))
            self.sp_inj_pen.setValue(float(dev.get("injury_proneness_penalty", 0.0)))

            # Age curve values
            mode = str(dev.get("dev_mode", "empirical"))
            base_ages = DEFAULT_EMPIRICAL_AGE_MAP if mode == "empirical" else _LEGACY_BASELINE_AGE_REF
            raw_saved_ages = dev.get("age_factors") if isinstance(dev.get("age_factors"), dict) else {}
            saved_ages = {} if (mode == "empirical" and _is_legacy_default_age_table(raw_saved_ages)) else raw_saved_ages
            for a in range(15, 29):
                k = str(a)
                sp = self._age_spins[k]
                sp.blockSignals(True)
                sp.setValue(float(saved_ages.get(k, base_ages.get(k, 0.01))))
                sp.blockSignals(False)
            self._age_spins["post_peak"].blockSignals(True)
            self._age_spins["post_peak"].setValue(float(dev.get("post_peak_age_factor", 0.01)))
            self._age_spins["post_peak"].blockSignals(False)
            self._prev_dev_mode = mode

            # Privacy
            self.chk_hide_ca.setChecked(bool(p.get("hide_ca", False)))
            self.chk_hide_pa.setChecked(bool(p.get("hide_pa", False)))
            self.chk_hide_gap.setChecked(bool(p.get("hide_gap", False)))
            self.chk_hide_dev.setChecked(bool(p.get("hide_dev_pct", False)))
            self.chk_hide_proj.setChecked(bool(p.get("hide_proj_ca", False)))
            self.chk_hide_rep.setChecked(bool(p.get("hide_reputation", False)))
            self.chk_excl_hidden.setChecked(excl_hidden)
            self._set_combo_data(self.cb_mask_mode, str(p.get("attribute_masking_mode", "off")))
            self._set_combo_data(self.cb_mask_style, str(p.get("mask_style", "range_tight")))
            try:
                mbs = int(p.get("mask_band_span", 4))
            except (TypeError, ValueError):
                mbs = 4
            self.sp_mask_band_span.setValue(max(1, min(19, mbs)))
            self.chk_mask_own.setChecked(bool(p.get("mask_allow_own_club", True)))
            self.chk_mask_ratings.setChecked(bool(p.get("mask_hide_unscouted_ratings", False)))
            hset = set(p.get("hide_hidden_attrs") or ())
            for k, cb in self._priv_hidden_checks.items():
                cb.setChecked(k in hset)

            # Theme & Facepack
            self._set_combo_data(self.cb_theme, str(self.ui_cfg.get("theme", "oled")))
            self._set_combo_data(self.cb_density, str(self.ui_cfg.get("density", "comfortable")))
            self._set_combo_data(self.cb_height_unit, str(self.ui_cfg.get("height_unit", "cm")))
            self.le_accent.setText(str(self.ui_cfg.get("accent") or ""))
            self.chk_high_contrast.setChecked(bool(self.ui_cfg.get("high_contrast", False)))
            self.le_facepack.setText(self.facepack_dir)
            self._set_combo_data(self.cb_parser_mode, self.save_parser_mode)
        finally:
            for w in (
                self.cb_rating_mode, self.chk_hidden_hg, self.sp_pos_fam, self.sl_pos_fam, self.cb_pos_fam_scope,
                self.sp_role_share, self.sl_role_share, self.sp_gk_role_share, self.sl_gk_role_share,
                self.sp_key_factor, self.sp_pref_factor, self.cb_dev_mode, self.chk_gap_aware,
                self.sp_prof_w, self.sp_amb_w, self.sp_det_w, self.sp_wor_w, self.sp_gk_shift,
                self.sp_ca_scale, self.sp_nat_bonus, self.sp_inj_pen,
                self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap, self.chk_hide_dev,
                self.chk_hide_proj, self.chk_hide_rep, self.chk_excl_hidden,
                self.cb_mask_mode, self.cb_mask_style, self.sp_mask_band_span,
                self.chk_mask_own, self.chk_mask_ratings,
                self.cb_theme, self.cb_density, self.cb_height_unit, self.cb_parser_mode,
                *self._priv_hidden_checks.values(),
            ):
                w.blockSignals(False)

        sp_info = self.save_parser_info
        if sp_info:
            compat_ok = bool(sp_info.get("compatible", False))
            auto_sw = bool(sp_info.get("auto_switched", False))
            eff = str(sp_info.get("effective_mode") or self.save_parser_mode)
            reason = str(sp_info.get("reason") or sp_info.get("detail") or "").strip()
            if auto_sw:
                self.lbl_parser_status.setText(f"Status: Auto-switched to Python compatibility mode ({reason}).")
            elif eff == "rust" and compat_ok:
                self.lbl_parser_status.setText(f"Status: Rust Multi-Core compatible and active ({reason or 'OK'}).")
            elif self.save_parser_mode == "python":
                extra = " (Rust core is compatible if you switch back.)" if compat_ok else (f" ({reason})" if reason else "")
                self.lbl_parser_status.setText(f"Status: Manual Python fmsave compatibility mode active.{extra}")
            else:
                self.lbl_parser_status.setText(f"Status: Using Python fallback ({reason or 'Rust unavailable'}).")
        else:
            self.lbl_parser_status.setText("Status: Rust Multi-Core Native (checked automatically on startup).")

        # Sync metadata and derived UI ONCE (no redundant double rebuilds)
        self._refresh_synergy_metadata()
        self._sync_mask_style_ui()
        self._on_dev_mode_changed()
        self._refresh_dev_age_chart()

        cur_rmode = self._cur_rating_mode()
        if cur_rmode == "role_blank":
            self._weight_mode = "role"
        elif cur_rmode == "positional_blank":
            self._weight_mode = "pos"
        self.btn_mode_pos.setChecked(self._weight_mode == "pos")
        self.btn_mode_role.setChecked(self._weight_mode == "role")
        self.role_standalone_bar.setVisible(self._weight_mode == "role")
        self._on_rating_mode_changed()
        self._populate_curve_list()
        self._refresh_weighing_combo()

    def _on_share_slider(self, which: str, iv: int) -> None:
        if self._share_syncing:
            return
        self._share_syncing = True
        try:
            val = round(iv / 100.0, 2)
            if which == "out":
                self.sp_role_share.setValue(val)
            else:
                self.sp_gk_role_share.setValue(val)
        finally:
            self._share_syncing = False
        self._refresh_role_share_ui()
        self._update_status_pill()

    def _on_share_spin(self, which: str, val: float) -> None:
        if self._share_syncing:
            return
        self._share_syncing = True
        try:
            iv = max(0, min(95, int(round(float(val) * 100.0))))
            if which == "out":
                self.sl_role_share.setValue(iv)
            else:
                self.sl_gk_role_share.setValue(iv)
        finally:
            self._share_syncing = False
        self._refresh_role_share_ui()
        self._update_status_pill()

    def _reset_role_shares_1to1(self) -> None:
        self._share_syncing = True
        try:
            self.sp_role_share.setValue(0.33)
            self.sl_role_share.setValue(33)
            self.sp_gk_role_share.setValue(0.20)
            self.sl_gk_role_share.setValue(20)
        finally:
            self._share_syncing = False
        self._refresh_role_share_ui()
        self._update_status_pill()

    def _refresh_role_share_ui(self) -> None:
        mode = str(self.cb_rating_mode.currentData() or "strict")
        out_v = float(self.sp_role_share.value())
        gk_v = float(self.sp_gk_role_share.value())
        pal = self.palette
        is_emp = mode == "empirical"

        self.role_share_box.setVisible(mode in ("empirical", "legacy"))
        self.legacy_box.setVisible(mode == "legacy")
        self.btn_share_1to1.setVisible(is_emp)

        if is_emp:
            out_m = max(0.0, min(2.0, out_v / 0.33))
            gk_m = max(0.0, min(3.0, gk_v / 0.20))

            def _badge_style(mult: float, cap: float) -> tuple[str, str]:
                if abs(mult - 1.0) < 0.02:
                    return "1.00× (Normal 1:1)", pal.get("good", "#3fb950")
                if mult <= 0.005:
                    return "Off (No Tilts)", pal.get("muted", "#96a4b8")
                if mult >= cap - 0.01:
                    return f"{cap:.2f}× (Max)", pal.get("warn", "#d29922")
                if mult < 1.0:
                    return f"{mult:.2f}× (Softer)", pal.get("warn", "#d29922")
                return f"{mult:.2f}× (Stronger)", pal.get("warn", "#d29922")

            out_txt, out_col = _badge_style(out_m, 2.0)
            gk_txt, gk_col = _badge_style(gk_m, 3.0)
            self.lbl_role_share.setText("Outfield Role Tilt Strength:")
            self.lbl_gk_role_share.setText("Goalkeeper Role Tilt Strength:")
            self.lbl_role_share_badge.setText(out_txt)
            self.lbl_role_share_badge.setStyleSheet(f"color: {out_col}; font-weight: 700;")
            self.lbl_gk_role_share_badge.setText(gk_txt)
            self.lbl_gk_role_share_badge.setStyleSheet(f"color: {gk_col}; font-weight: 700;")

            out_tip = format_tooltip_html(
                "Outfield Role Tilt Strength",
                "Controls how much individual outfield role tilts (edited in Weights & Roles → 79 Individual Roles) shift a player's rating away from the general Position Group rating.\n\n"
                "• 0.33 = Normal 1:1 (Recommended): Every role tilt applies at 100% exactly as set — no extra boost or reduction.\n"
                "• 0.00 = Off (No Role Tilts): Turns off ALL outfield role tilts (both built-in defaults and your custom tilts). Every role in the same position (e.g. Poacher, Target Forward, Deep-Lying Forward) will score identically using only the Position Group weights.\n"
                "• 0.01–0.32 = Softer: Makes differences between roles subtler than 1:1.\n"
                "• 0.34–0.66+ = Stronger (up to 2× max): Makes role tilts hit up to twice as hard so role specialists stand out further.\n\n"
                "Tip: Want a single role to ignore Position Groups and Role Share completely? Open Weights & Roles → 79 Individual Roles, pick that role, and check 'Use ONLY this role's own weights'.",
                title_color="#60a5fa" if pal.get("key") != "daylight" else "#1d4ed8",
            )
            gk_tip = format_tooltip_html(
                "Goalkeeper Role Tilt Strength",
                "Controls how much individual Goalkeeper role tilts shift a keeper's rating away from the general Goalkeeper position rating.\n\n"
                "• 0.20 = Normal 1:1 (Recommended): Every GK role tilt applies at 100% exactly as set — no extra boost or reduction.\n"
                "• 0.00 = Off (No GK Tilts): Turns off ALL GK role tilts (both built-in defaults and custom), so every GK role scores identically using only the GK Position Group weights.\n"
                "• 0.01–0.19 = Softer: Makes differences between GK roles subtler.\n"
                "• 0.21–0.60+ = Stronger (up to 3× max): Makes Sweeper Keeper vs traditional Goalkeeper tilts up to three times stronger.",
                title_color="#60a5fa" if pal.get("key") != "daylight" else "#1d4ed8",
            )
            btn_tip = format_tooltip_html(
                "Reset Both to Normal 1:1 (100%)",
                "Snaps Outfield back to 0.33 (1.00×) and Goalkeeper back to 0.20 (1.00×) so all 79 role tilts apply at exact 1:1 strength without extra scaling.",
            )
            self.btn_share_1to1.setToolTip(btn_tip)
        else:
            self.lbl_role_share.setText("Outfield Role Share:")
            self.lbl_gk_role_share.setText("GK Role Share:")
            self.lbl_role_share_badge.setText(f"{int(round(out_v * 100))}% role")
            self.lbl_role_share_badge.setStyleSheet(f"color: {pal.get('muted', '#96a4b8')}; font-weight: 600;")
            self.lbl_gk_role_share_badge.setText(f"{int(round(gk_v * 100))}% role")
            self.lbl_gk_role_share_badge.setStyleSheet(f"color: {pal.get('muted', '#96a4b8')}; font-weight: 600;")

            out_tip = format_tooltip_html(
                "Outfield Role Share (FM26 Classic)",
                "How much of an outfield player's FM26 Classic rating comes from that role's Key & Preferable attributes vs the overall general attribute rating.\n\n"
                "• Default 0.33: 33% role-specific Key/Preferable attributes, 67% overall curve.\n"
                "• 0.00: Ignores role Key/Preferable highlights completely (all outfield roles score identically).\n"
                "• Higher values make FM's highlighted Key & Preferable attributes dominate the score.",
            )
            gk_tip = format_tooltip_html(
                "GK Role Share (FM26 Classic)",
                "How much of a Goalkeeper's FM26 Classic rating comes from differences between GK roles' Key & Preferable attributes vs general Goalkeeper weights.\n\n"
                "• Default 0.20: 20% GK role-specific highlights, 80% base Goalkeeper weights.\n"
                "• 0.00: All GK roles score identically using only the base Goalkeeper weights.",
            )

        for w_out in (self.lbl_role_share, self.sl_role_share, self.sp_role_share, self.lbl_role_share_badge):
            w_out.setToolTip(out_tip)
        for w_gk in (self.lbl_gk_role_share, self.sl_gk_role_share, self.sp_gk_role_share, self.lbl_gk_role_share_badge):
            w_gk.setToolTip(gk_tip)

        if self._weight_mode == "role" and hasattr(self, "lbl_weight_hint"):
            cur_target = self.cb_weight_target.currentData() if hasattr(self, "cb_weight_target") else None
            if cur_target not in self.custom_role_weights:
                out_m = max(0.0, min(2.0, out_v / 0.33))
                gk_m = max(0.0, min(3.0, gk_v / 0.20))
                self.lbl_weight_hint.setText(
                    f"Tilt mode (layered onto Position Group · scale Outfield {out_m:.2f}× / GK {gk_m:.2f}×). Check the box above for 100% standalone weights."
                )

    def _on_rating_mode_changed(self) -> None:
        mode = str(self.cb_rating_mode.currentData() or "strict")
        self.lbl_rating_info.setText(RATING_MODE_INFO.get(mode, ""))
        if mode in RATING_MODE_TOOLTIPS:
            t_title, t_body = RATING_MODE_TOOLTIPS[mode]
            t_html = format_tooltip_html(
                t_title,
                t_body,
                title_color="#60a5fa" if self.palette.get("key") != "daylight" else "#1d4ed8",
            )
            self.cb_rating_mode.setToolTip(t_html)
            self.lbl_rating_info.setToolTip(t_html)
        self._refresh_role_share_ui()
        self._rebuild_engine_metadata()
        if hasattr(self, "cb_weight_target"):
            if mode == "positional_blank" and self._weight_mode != "pos":
                self._switch_weight_mode("pos")
            elif mode == "role_blank" and self._weight_mode != "role":
                self._switch_weight_mode("role")
            else:
                cur_target = self.cb_weight_target.currentData() if self.cb_weight_target.count() > 0 else None
                self._populate_weight_targets()
                if cur_target is not None:
                    for i in range(self.cb_weight_target.count()):
                        if self.cb_weight_target.itemData(i) == cur_target:
                            self.cb_weight_target.setCurrentIndex(i)
                            break
                self._render_weight_rows()
        self._update_status_pill()

    def _on_dev_mode_changed(self) -> None:
        mode = str(self.cb_dev_mode.currentData() or "empirical")
        prev = getattr(self, "_prev_dev_mode", mode)
        if mode != prev and self._age_spins:
            old_defaults = DEFAULT_EMPIRICAL_AGE_MAP if prev == "empirical" else _LEGACY_BASELINE_AGE_REF
            new_defaults = DEFAULT_EMPIRICAL_AGE_MAP if mode == "empirical" else _LEGACY_BASELINE_AGE_REF
            unmodified = all(
                abs(float(self._age_spins[str(a)].value()) - float(old_defaults.get(str(a), 0.01))) < 1e-4
                for a in range(15, 29)
                if str(a) in self._age_spins
            )
            if unmodified:
                for a in range(15, 29):
                    k = str(a)
                    if k in self._age_spins:
                        sp = self._age_spins[k]
                        sp.blockSignals(True)
                        sp.setValue(float(new_defaults.get(k, 0.01)))
                        sp.blockSignals(False)
                self._refresh_dev_age_chart()
        self._prev_dev_mode = mode
        is_emp = mode == "empirical"
        if hasattr(self, "sp_wor_w"):
            self.sp_wor_w.setEnabled(not is_emp)
            self.sp_inj_pen.setEnabled(not is_emp)
            emp_off_tip = (
                "Active in Classic Age-Table mode only (FM27 Empirical excludes Work Rate and Injury Proneness from CA growth)."
                if is_emp
                else ""
            )
            self.sp_wor_w.setToolTip(emp_off_tip)
            self.sp_inj_pen.setToolTip(emp_off_tip)
            self.sp_gk_shift.setEnabled(is_emp)
            self.sp_ca_scale.setEnabled(is_emp)
            leg_off_tip = (
                "Active in FM27 Empirical mode only (Classic Age-Table uses the direct age lookup table identically for all positions)."
                if not is_emp
                else ""
            )
            self.sp_gk_shift.setToolTip(leg_off_tip)
            self.sp_ca_scale.setToolTip(leg_off_tip)
        if hasattr(self, "dev_age_canvas") and self._age_spins:
            self._refresh_dev_age_chart()
        self.lbl_dev_info.setText(DEV_MODE_INFO.get(mode, ""))
        self._update_status_pill()

    def _on_dev_knob_changed(self) -> None:
        self._refresh_dev_age_chart()

    def _commit_all_inputs(self) -> None:
        """Force-commit any typed-but-unblurred text in spinboxes before collecting payload."""
        self._committing_inputs = True
        try:
            # Commit weight-row spinboxes first before global controls so no row rebuild can drop edits
            for row in self.findChildren(BipolarWeightRow):
                try:
                    row.spin.interpretText()
                except Exception:
                    pass
            for cls in (QSpinBox, QDoubleSpinBox):
                for sp in self.findChildren(cls):
                    try:
                        sp.interpretText()
                    except Exception:
                        pass
        finally:
            self._committing_inputs = False

    def _collect_payload(self) -> dict[str, Any]:
        self._commit_all_inputs()
        self._prune_redundant_pos_fam_overrides()
        mode = str(self.cb_rating_mode.currentData() or "strict")
        dmode = str(self.cb_dev_mode.currentData() or "empirical")
        age_factors = {str(a): round(float(self._age_spins[str(a)].value()), 4) for a in range(15, 29)}
        dwrs_out = {
            "rating_mode": mode,
            "min_position_rating": int(self._preserved_min_pos),
            "include_hidden_hg": bool(self.chk_hidden_hg.isChecked()) and not bool(self.chk_excl_hidden.isChecked()),
            "role_share": round(float(self.sp_role_share.value()), 4),
            "gk_role_share": round(float(self.sp_gk_role_share.value()), 4),
            "key_factor": round(float(self.sp_key_factor.value()), 4),
            "preferable_factor": round(float(self.sp_pref_factor.value()), 4),
            "pos_familiarity_boost": normalize_pos_familiarity_boost(self.sp_pos_fam.value()),
            "pos_familiarity_scope": normalize_pos_familiarity_scope(self.cb_pos_fam_scope.currentData()),
            "custom_weights": normalize_custom_weights(self.custom_weights),
            "custom_curves": normalize_custom_curves(self.custom_curves),
            "custom_role_mods": normalize_custom_role_mods(self.custom_role_mods),
            "custom_role_weights": normalize_custom_role_weights(self.custom_role_weights),
            "custom_role_familiarity": normalize_custom_role_familiarity(self.custom_role_familiarity),
            "custom_synergies": normalize_custom_synergies(self.custom_synergies),
        }
        dev_out = {
            "dev_mode": dmode,
            "gap_aware": bool(self.chk_gap_aware.isChecked()),
            "prof_weight": round(float(self.sp_prof_w.value()), 4),
            "amb_weight": round(float(self.sp_amb_w.value()), 4),
            "det_weight": round(float(self.sp_det_w.value()), 4),
            "work_rate_weight": round(float(self.sp_wor_w.value()), 4),
            "gk_age_shift": round(float(self.sp_gk_shift.value()), 4),
            "annual_ca_scale": round(float(self.sp_ca_scale.value()), 4),
            "natural_fitness_bonus": round(float(self.sp_nat_bonus.value()), 4),
            "injury_proneness_penalty": round(float(self.sp_inj_pen.value()), 4),
            "age_factors": age_factors,
            "post_peak_age_factor": round(float(self._age_spins["post_peak"].value()), 4),
        }
        priv_out = {
            "hide_ca": bool(self.chk_hide_ca.isChecked()),
            "hide_pa": bool(self.chk_hide_pa.isChecked()),
            "hide_gap": bool(self.chk_hide_gap.isChecked()),
            "hide_dev_pct": bool(self.chk_hide_dev.isChecked()),
            "hide_proj_ca": bool(self.chk_hide_proj.isChecked()),
            "hide_reputation": bool(self.chk_hide_rep.isChecked()),
            "exclude_hidden_from_ratings": bool(self.chk_excl_hidden.isChecked()),
            "attribute_masking_mode": str(self.cb_mask_mode.currentData() or "off"),
            "mask_style": str(self.cb_mask_style.currentData() or "range_tight"),
            "mask_band_span": int(self.sp_mask_band_span.value()),
            "mask_allow_own_club": bool(self.chk_mask_own.isChecked()),
            "mask_hide_unscouted_ratings": bool(self.chk_mask_ratings.isChecked()),
            "hide_hidden_attrs": [k for k, cb in self._priv_hidden_checks.items() if cb.isChecked()],
        }
        ui_out = {
            "theme": str(self.cb_theme.currentData() or "oled"),
            "density": str(self.cb_density.currentData() or "comfortable"),
            "accent": self.le_accent.text().strip(),
            "high_contrast": bool(self.chk_high_contrast.isChecked()),
            "height_unit": str(self.cb_height_unit.currentData() or "cm"),
        }
        return {
            "dwrs": dwrs_out,
            "development": dev_out,
            "privacy": priv_out,
            "ui": ui_out,
            "facepack_dir": self.le_facepack.text().strip(),
            "save_parser_mode": str(self.cb_parser_mode.currentData() or "rust"),
        }

    def _update_status_pill(self) -> None:
        mode = str(self.cb_rating_mode.currentData() or "strict")
        model_name = RATING_MODE_NAMES.get(mode, "FM27 Positional")
        parts: list[str] = []
        tip_lines: list[str] = [f"Rating Model: {model_name}"]

        pf_val = float(self.sp_pos_fam.value()) if hasattr(self, "sp_pos_fam") else 0.0
        pf_scope = str(self.cb_pos_fam_scope.currentData() or "both") if hasattr(self, "cb_pos_fam_scope") else "both"
        if abs(pf_val) >= 1e-4:
            sc_short = _FAM_SCOPE_SHORT.get(pf_scope, "Both")
            parts.append(f"pos fam {pf_val:+.1f} ({sc_short})")
            tip_lines.append(f"• Global Position Familiarity Boost: {pf_val:+.1f} ({_FAM_SCOPE_LONG.get(pf_scope, 'Both')})")
        else:
            tip_lines.append("• Global Position Familiarity Boost: 0.0 (Off)")

        rf_cnt = len(self.custom_role_familiarity)
        syn_cnt = len(self.custom_synergies)
        w_cnt = sum(len(v) for v in self.custom_weights.values())
        r_cnt = sum(len(v) for v in self.custom_role_mods.values())
        rw_cnt = len(self.custom_role_weights)
        c_cnt = sum(len(v) for v in self.custom_curves.values())

        if syn_cnt:
            parts.append(f"{syn_cnt} custom synerg{'ies' if syn_cnt != 1 else 'y'}")
            for s in self.custom_synergies:
                tip_lines.append(f"• Synergy '{s['name']}': {' × '.join(s['attrs'])}")
        if rf_cnt:
            parts.append(f"{rf_cnt} role fam override{'s' if rf_cnt != 1 else ''}")
            preview_rf = ", ".join(f"{k} {v:+.1f}" for k, v in list(self.custom_role_familiarity.items())[:5])
            if rf_cnt > 5:
                preview_rf += f" (+{rf_cnt - 5})"
            tip_lines.append(f"• Per-Role Familiarity Overrides: {preview_rf}")
        if w_cnt:
            parts.append(f"{w_cnt} position weight{'s' if w_cnt != 1 else ''}")
            tip_lines.append(f"• Position Group Weight Overrides: {w_cnt}")
        if r_cnt:
            parts.append(f"{r_cnt} role tilt{'s' if r_cnt != 1 else ''}")
            tip_lines.append(f"• Individual Role Tilt Overrides: {r_cnt}")
        if rw_cnt:
            parts.append(f"{rw_cnt} role-only profile{'s' if rw_cnt != 1 else ''}")
            tip_lines.append(f"• Standalone Role-Only Profiles: {rw_cnt}")
        if c_cnt:
            parts.append(f"{c_cnt} curve{'s' if c_cnt != 1 else ''}")
            tip_lines.append(f"• Custom 1–20 Curves: {c_cnt}")
        if mode == "empirical":
            out_v = float(self.sp_role_share.value())
            gk_v = float(self.sp_gk_role_share.value())
            if abs(out_v - 0.33) > 0.004 or abs(gk_v - 0.20) > 0.004:
                out_m = max(0.0, min(2.0, out_v / 0.33))
                gk_m = max(0.0, min(3.0, gk_v / 0.20))
                parts.append(f"tilt scale {out_m:.2f}×/{gk_m:.2f}×")
                tip_lines.append(f"• Role Tilt Scale: Outfield {out_m:.2f}× / GK {gk_m:.2f}×")
        elif mode == "legacy":
            out_v = float(self.sp_role_share.value())
            gk_v = float(self.sp_gk_role_share.value())
            kf_v = float(self.sp_key_factor.value())
            pf_f_v = float(self.sp_pref_factor.value())
            if abs(out_v - 0.33) > 0.004 or abs(gk_v - 0.20) > 0.004:
                parts.append(f"role share {out_v:.2f}/{gk_v:.2f}")
                tip_lines.append(f"• Classic Role Share: Outfield {out_v:.2f} / GK {gk_v:.2f}")
            if abs(kf_v - 1.5) > 0.004 or abs(pf_f_v - 1.2) > 0.004:
                parts.append(f"key/pref {kf_v:.2f}×/{pf_f_v:.2f}×")
                tip_lines.append(f"• Key / Preferable Multipliers: {kf_v:.2f}× / {pf_f_v:.2f}×")
        if not self.chk_hidden_hg.isChecked():
            parts.append("hidden excluded")
            tip_lines.append("• Hidden Match Attributes: Excluded")
        dmode = str(self.cb_dev_mode.currentData() or "empirical")
        if dmode != "empirical":
            parts.append("Classic Dev")
            tip_lines.append("• Development Model: Classic Age-Table")
        if hasattr(self, "chk_gap_aware") and self.chk_gap_aware.isChecked():
            parts.append("Gap-Aware Dev")
            tip_lines.append("• Primary Dev% Mode: Gap-Aware ON")
        if hasattr(self, "sp_prof_w"):
            def_det = 0.25 if dmode == "empirical" else 0.15
            def_wor = 0.0 if dmode == "empirical" else 0.10
            dev_knobs_mod = (
                abs(float(self.sp_prof_w.value()) - 0.50) > 1e-3
                or abs(float(self.sp_amb_w.value()) - 0.25) > 1e-3
                or abs(float(self.sp_det_w.value()) - def_det) > 1e-3
                or abs(float(self.sp_nat_bonus.value()) - 0.06) > 1e-3
                or (dmode == "empirical" and (abs(float(self.sp_gk_shift.value()) - 2.5) > 1e-3 or abs(float(self.sp_ca_scale.value()) - 15.0) > 1e-3))
                or (dmode == "legacy" and (abs(float(self.sp_wor_w.value()) - def_wor) > 1e-3 or abs(float(self.sp_inj_pen.value()) - 0.0) > 1e-3))
            )
            if dev_knobs_mod:
                parts.append("dev weights")
                tip_lines.append("• Development Weights / Scaling: Customized")
        if self._age_spins:
            age_defs = DEFAULT_EMPIRICAL_AGE_MAP if dmode == "empirical" else _LEGACY_BASELINE_AGE_REF
            age_mod_cnt = sum(
                1
                for a in range(15, 29)
                if str(a) in self._age_spins and abs(float(self._age_spins[str(a)].value()) - float(age_defs.get(str(a), 0.01))) > 1e-4
            )
            if "post_peak" in self._age_spins and abs(float(self._age_spins["post_peak"].value()) - 0.01) > 1e-4:
                age_mod_cnt += 1
            if age_mod_cnt > 0:
                parts.append(f"{age_mod_cnt} dev age{'s' if age_mod_cnt != 1 else ''}")
                tip_lines.append(f"• Custom Dev Age Curve Points: {age_mod_cnt}")

        min_deg, _ = familiarity_degree_info(self._preserved_min_pos)
        tip_lines.append(f"• Saved Min Position Familiarity (Pitch Dropdown): {min_deg} ({self._preserved_min_pos}+)")
        if hasattr(self, "cb_mask_mode"):
            mm = str(self.cb_mask_mode.currentData() or "off")
            if mm != "off":
                ms = str(self.cb_mask_style.currentData() or "range_tight")
                span_lbls = {
                    "range_tight": "±3 band",
                    "range_4": "±4 band",
                    "range_wide": "±5 band",
                    "range_6": "±6 band",
                    "range_custom": f"custom ±{int(self.sp_mask_band_span.value())} band",
                    "hidden": "hidden (—)",
                }
                mode_lbl = "Export-Only" if mm == "export_only" else "Band Ranges"
                parts.append(f"masking ({span_lbls.get(ms, ms)})")
                tip_lines.append(f"• Privacy Masking: {mode_lbl} ({span_lbls.get(ms, ms)})")
            hidden_cols_cnt = sum(
                1
                for cb in (
                    self.chk_hide_ca, self.chk_hide_pa, self.chk_hide_gap,
                    self.chk_hide_dev, self.chk_hide_proj, self.chk_hide_rep,
                )
                if cb.isChecked()
            )
            hidden_attrs_cnt = sum(1 for cb in self._priv_hidden_checks.values() if cb.isChecked())
            if hidden_cols_cnt or hidden_attrs_cnt:
                if mm == "off":
                    parts.append("privacy active")
                tip_lines.append(
                    f"• Privacy Hidden Data: {hidden_cols_cnt} column group(s), {hidden_attrs_cnt} hidden attr(s)"
                )

        if parts:
            self.status_pill.setObjectName("PillWarn")
            self.status_pill.setText(f"{model_name} · Customized: {', '.join(parts)}")
            tip_col = "#fbbf24" if self.palette.get("key") != "daylight" else "#b45309"
        elif mode == "positional_blank":
            self.status_pill.setObjectName("PillOk")
            self.status_pill.setText("Positional Blank — all 10 positions start at 0 (set weights in Weights & Roles)")
            tip_col = "#3fb950" if self.palette.get("key") != "daylight" else "#15803d"
        elif mode == "role_blank":
            self.status_pill.setObjectName("PillOk")
            self.status_pill.setText("Role-Only Blank — all 79 roles start at 0 (set weights in Weights & Roles)")
            tip_col = "#3fb950" if self.palette.get("key") != "daylight" else "#15803d"
        else:
            self.status_pill.setObjectName("PillOk")
            self.status_pill.setText(f"Using default {model_name} — no custom changes made")
            tip_col = "#3fb950" if self.palette.get("key") != "daylight" else "#15803d"
        self.status_pill.setToolTip(format_tooltip_html("Active Settings Tracker", "\n".join(tip_lines), title_color=tip_col))
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)

    # ── Weighings presets bar ────────────────────────────────────────
    def _refresh_weighing_combo(self) -> None:
        self.cb_weighing.clear()
        if not self._weighing_presets:
            self.cb_weighing.addItem("No saved weighing presets", "")
            return
        for p in self._weighing_presets:
            rm = RATING_MODE_NAMES.get(p.get("rating_mode", "strict"), p.get("rating_mode", ""))
            self.cb_weighing.addItem(f"{p['name']} ({rm})", p["name"])

    def _export_weighing(self) -> None:
        name, ok = QInputDialog.getText(self, "Export Weighing Preset", "Preset name (saved in exports/weighings/):")
        if not ok or not name.strip():
            return
        payload = self._collect_payload()
        try:
            res = self.state.export_weighing_preset(
                name.strip(),
                {"dwrs": payload["dwrs"], "development": payload["development"]},
                overwrite=True,
            )
            self._weighing_presets = list(res.get("weighings", {}).get("presets", []))
            self._refresh_weighing_combo()
            self.weighingsChanged.emit()
            QMessageBox.information(self, "Exported", f"Saved weighing preset '{res['name']}' to exports/weighings/.")
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))

    def _import_weighing_selected(self) -> None:
        name = str(self.cb_weighing.currentData() or "").strip()
        if not name:
            return
        try:
            res = self.state.import_weighing_preset(name, persist=True, profile=self.state.active_profile or None)
            self._apply_imported_state(res)
            QMessageBox.information(self, "Imported", f"Imported and applied weighing preset '{name}'.")
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    def _import_weighing_file(self) -> None:
        import ui as core_ui
        start_dir = str(core_ui.ensure_export_subdir("weighings"))
        path, _ = QFileDialog.getOpenFileName(self, "Import Weighing JSON", start_dir, "JSON Files (*.json)")
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            res = self.state.import_weighing_preset(
                raw_data=raw,
                save_copy_as=Path(path).stem,
                persist=True,
                profile=self.state.active_profile or None,
            )
            self._apply_imported_state(res)
            QMessageBox.information(self, "Imported", f"Imported weighing preset from {Path(path).name}.")
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))

    def _apply_imported_state(self, res: dict[str, Any]) -> None:
        new_st = res.get("state") or self.state.status_payload()
        self.status = copy.deepcopy(new_st)
        cfg = self.status.get("config", {})
        self.dwrs_cfg = copy.deepcopy(cfg.get("dwrs", {}))
        self.dev_cfg = copy.deepcopy(cfg.get("development", {}))
        self.priv_cfg = copy.deepcopy(cfg.get("privacy", self.priv_cfg))
        if self.dwrs_cfg.get("include_hidden_hg", True) and self.priv_cfg.get("exclude_hidden_from_ratings"):
            self.priv_cfg["exclude_hidden_from_ratings"] = False
        self.pos_meta = copy.deepcopy(self.status.get("position_weights", {}))
        self.curve_meta = copy.deepcopy(self.status.get("attribute_curves", {}))
        self.role_meta = copy.deepcopy(self.status.get("role_mods", {}))
        try:
            self._preserved_min_pos = max(1, min(20, int(self.dwrs_cfg.get("min_position_rating", 15))))
        except (TypeError, ValueError):
            self._preserved_min_pos = 15
        self.custom_weights = copy.deepcopy(self.dwrs_cfg.get("custom_weights") or {})
        self.custom_curves = copy.deepcopy(self.dwrs_cfg.get("custom_curves") or {})
        self.custom_role_mods = copy.deepcopy(self.dwrs_cfg.get("custom_role_mods") or {})
        self.custom_role_weights = copy.deepcopy(self.dwrs_cfg.get("custom_role_weights") or {})
        self.custom_role_familiarity = normalize_custom_role_familiarity(self.dwrs_cfg.get("custom_role_familiarity"))
        self.custom_synergies = normalize_custom_synergies(self.dwrs_cfg.get("custom_synergies"))
        self._weighing_presets = list(res.get("weighings", {}).get("presets", []))
        self._load_all_controls()
        self._update_status_pill()
        self.weighingsChanged.emit()
        self.settingsApplied.emit(self.status)

    def _delete_weighing(self) -> None:
        name = str(self.cb_weighing.currentData() or "").strip()
        if not name:
            return
        if QMessageBox.question(self, "Delete Preset", f"Delete weighing preset '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.state.delete_weighing_preset(name)
            self._weighing_presets = list(res.get("weighings", {}).get("presets", []))
            self._refresh_weighing_combo()
            self.weighingsChanged.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))

    def _open_weighings_folder(self) -> None:
        from setup_helper import open_folder_in_os
        import ui as core_ui
        try:
            core_ui.EXPORTED_WEIGHINGS_DIR.mkdir(parents=True, exist_ok=True)
            open_folder_in_os(core_ui.EXPORTED_WEIGHINGS_DIR)
        except Exception as exc:
            QMessageBox.warning(self, "Open Folder Failed", str(exc))

    # ── Bottom actions ───────────────────────────────────────────────
    def _run_verify_math(self) -> None:
        import ui as core_ui
        try:
            res = core_ui.run_parity_tests()
        except Exception as exc:
            QMessageBox.warning(self, "Verification Failed", str(exc))
            return
        if res.get("ok"):
            QMessageBox.information(self, "Math Verification Passed", f"All {res['run']} formula & database verification checks passed.")
        else:
            QMessageBox.warning(self, "Verification Issues", f"Ran {res['run']} checks: {res['failures']} failed, {res['errors']} errors.")

    def _reset_formula_defaults(self) -> None:
        if (
            QMessageBox.question(
                self,
                "Reset Defaults",
                "Reset all formula parameters, position weights, role tilts, curves, privacy/masking, and display settings to defaults?\n\n"
                "(Your folder and facepack paths will be kept.)",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        import ui as core_ui
        self.dwrs_cfg = copy.deepcopy(core_ui.FORMULA_DEFAULTS["dwrs"])
        self.dev_cfg = copy.deepcopy(core_ui.FORMULA_DEFAULTS["development"])
        self.priv_cfg = copy.deepcopy(core_ui.PRIVACY_DEFAULTS)
        self.ui_cfg = copy.deepcopy(core_ui.UI_THEME_DEFAULTS)
        self.save_parser_mode = "rust"
        self._preserved_min_pos = 15
        self.custom_weights = {}
        self.custom_curves = {}
        self.custom_role_mods = {}
        self.custom_role_weights = {}
        self.custom_role_familiarity = {}
        self.custom_synergies = []
        self._load_all_controls()
        self._rebuild_engine_metadata()
        if hasattr(self, "cb_weight_target"):
            self._populate_weight_targets()
            self._render_weight_rows()
        self._update_status_pill()

    def _save_and_apply(self) -> None:
        try:
            payload = self._collect_payload()
            facepack_dir = payload.pop("facepack_dir", "")
            save_parser_mode = str(payload.pop("save_parser_mode", "rust") or "rust")
            self.state.save_setup_config({
                "facepack_dir": facepack_dir,
                "ui": payload["ui"],
                "save_parser_mode": save_parser_mode,
            })
            new_status = self.state.update_config({
                "dwrs": payload["dwrs"],
                "development": payload["development"],
                "privacy": payload["privacy"],
                "ui": payload["ui"],
                "save_parser_mode": save_parser_mode,
                "persist": True,
                "profile": self.state.active_profile or None,
            })
            self.settingsApplied.emit(new_status)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Save Settings", str(exc))

