# language: Python 3.11+, file: logic/qt_ui/stats_view.py, target: FMST26-style Statistics Workspace (Heatmap/Percentile Table + Interactive Scatter Plot) and Player Stats / Compare Modal (Position Benchmark, Accordions, Statistical Radar, Per-90 Breakdown)
from __future__ import annotations

import csv
import html
import json
import math
import struct
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import analyze as core_analyze
from dwrs import decode_pos_mask
from qt_ui.columns import (
    ATTR_GROUPS_GK,
    ATTR_GROUPS_OUTFIELD,
    HIDDEN_NAME_TO_KEY,
    format_loan_tooltip_html,
    is_col_hidden_by_privacy,
    is_col_masked_by_privacy,
    parse_money_bound,
    qf_fields_to_col_filters,
)
from qt_ui.drawer import _SpeedScrollArea
from qt_ui.theme import (
    club_badge_pixmap,
    club_cell_fg_color,
    club_row_bg_color,
    compute_loan_badge_layout,
    hide_tooltip_if_left,
    hide_tooltip_now,
    install_scrollable_combo,
    loan_badge_colors,
    loan_badge_hit_rect,
    loan_cell_tint_color,
    masked_stat_color,
    paint_name_with_loan_badge,
    stat_color,
    stats_columns_icon,
)

ROLE_STATS_ON_LOAN = int(Qt.ItemDataRole.UserRole) + 16
ROLE_STATS_IS_SORTED = int(Qt.ItemDataRole.UserRole) + 17
ROLE_STATS_SORT_IND = int(Qt.ItemDataRole.UserRole) + 18
ROLE_STATS_BASE_LABEL = int(Qt.ItemDataRole.UserRole) + 19

_STATS_QSETTINGS_ORG = "FMPY27"
_STATS_QSETTINGS_APP = "FMPY27"
_STATS_COLS_PREF_KEY = "stats_table/custom_cols_v1"
import stats_engine as se

_SCATTER_AXIS_EXCLUDED_ATTRS = frozenset({"pace", "acc", "sta", "jmp"})

_HIDDEN_ATTR_SPECS: tuple[tuple[str, str, str, bool], ...] = (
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

POS_PILL_ORDER: tuple[str, ...] = (
    "GK", "DC", "DL", "DR", "WBL", "WBR", "DM", "MC", "ML", "MR", "AMC", "AML", "AMR", "ST",
)

POS_BUCKET_COLORS: dict[str, str] = {
    "GK": "#f59e0b",
    "DEF": "#3b82f6",
    "MID": "#22c55e",
    "FWD": "#ef4444",
}

_CA_PRIVACY_KEYS = frozenset({"ca", "pa", "proj_ca", "dev_pct"})


class _NoWheelFilter(QObject):
    """Prevent accidental QComboBox mutations while mouse-wheel scrolling inside a scroll area."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False


def _is_light(pal: dict[str, Any]) -> bool:
    return str(pal.get("key") or "").lower() == "daylight"


def _p1_color(pal: dict[str, Any]) -> QColor:
    return QColor("#c02696" if _is_light(pal) else "#e846b8")


def _p2_color(pal: dict[str, Any]) -> QColor:
    return QColor("#d97706" if _is_light(pal) else "#f59e0b")


def _gold_color(pal: dict[str, Any]) -> QColor:
    return QColor("#d97706" if _is_light(pal) else "#facc15")


def _best_color(pal: dict[str, Any]) -> QColor:
    return QColor("#15803d" if _is_light(pal) else "#22c55e")


def _avg_color(pal: dict[str, Any]) -> QColor:
    return QColor("#64748b" if _is_light(pal) else "#94a3b8")


def _short_axis_label(key: str) -> str:
    sd = se.STAT_BY_KEY.get(key)
    if not sd:
        return key
    custom = {
        "goals_p90": "Goals/90",
        "xg_p90": "xG/90",
        "npxg_p90": "npxG/90",
        "assists_p90": "Assists/90",
        "xa_p90": "xA/90",
        "shots_p90": "Shots/90",
        "sot_p90": "SoT/90",
        "sot_pct": "SoT %",
        "conv_pct": "Conv %",
        "ccc_p90": "CCC/90",
        "dribbles_p90": "Dribbles/90",
        "pass_att_p90": "Pass Att/90",
        "pass_comp_p90": "Pass Cmp/90",
        "pass_pct": "Pass %",
        "prog_pass_p90": "Prog Pass/90",
        "key_pass_p90": "Key Pass/90",
        "op_key_pass_p90": "OP Key P/90",
        "cross_att_p90": "Cross Att/90",
        "cross_comp_p90": "Cross Cmp/90",
        "cross_pct": "Cross %",
        "tkl_att_p90": "Tkl Att/90",
        "tkl_comp_p90": "Tackles/90",
        "tkl_pct": "Tackle %",
        "key_tkl_p90": "Key Tkl/90",
        "interceptions_p90": "Int/90",
        "press_att_p90": "Press Att/90",
        "press_comp_p90": "Pressures/90",
        "press_pct": "Press %",
        "clearances_p90": "Clear/90",
        "blocks_p90": "Blocks/90",
        "hdrs_att_p90": "Hdrs Att/90",
        "hdrs_won_p90": "Hdrs Won/90",
        "hdrs_pct": "Aerial %",
        "poss_won_p90": "Poss Won/90",
        "poss_lost_p90": "Poss Lost/90",
        "save_pct": "Save %",
        "xg_prev_p90": "xG Prev/90",
        "goals_allowed_p90": "GA/90",
        "clean_sheets": "Clean Sheets",
        "distance_p90": "Dist km/90",
        "sprints_p90": "Sprints/90",
        "ga_p90": "G+A/90",
        "xg_xa_p90": "xG+xA/90",
        "avg_rating": "Avg Rating",
        "best_ip_score": "Best IP",
        "best_oop_score": "Best OOP",
        "proj_ca": "Proj CA",
    }
    return custom.get(key, sd.short or sd.label)


_PRESSURE_STAT_KEYS = frozenset({"press_att_p90", "press_comp_p90", "press_pct"})


def _stat_allowed(key: str, privacy: dict[str, Any] | None) -> bool:
    if not privacy:
        return True
    if key in _PRESSURE_STAT_KEYS and privacy.get("_hide_pressures"):
        return False
    if key == "ca" and privacy.get("hide_ca"):
        return False
    if key == "pa" and privacy.get("hide_pa"):
        return False
    if key == "proj_ca" and privacy.get("hide_proj_ca"):
        return False
    if key == "dev_pct" and privacy.get("hide_dev_pct"):
        return False
    if str(privacy.get("attribute_masking_mode") or "off").strip().lower() != "off":
        if key in ("pace", "acc", "sta", "jmp"):
            return False
        if privacy.get("mask_hide_unscouted_ratings") and key in ("best_ip_score", "best_oop_score"):
            return False
    return True


def _heatmap_bg_color(pct: float, is_light: bool) -> QColor:
    """Smooth percentile heatmap tint with guaranteed text legibility."""
    p = max(0.0, min(100.0, float(pct)))
    if is_light:
        if p >= 85.0:
            return QColor(34, 197, 94, 72)
        if p >= 68.0:
            return QColor(34, 197, 94, 42)
        if p >= 48.0:
            return QColor(234, 179, 8, 32)
        if p >= 28.0:
            return QColor(249, 115, 22, 34)
        return QColor(239, 68, 68, 46)
    if p >= 85.0:
        return QColor(34, 197, 94, 78)
    if p >= 68.0:
        return QColor(34, 197, 94, 44)
    if p >= 48.0:
        return QColor(234, 179, 8, 28)
    if p >= 28.0:
        return QColor(249, 115, 22, 36)
    return QColor(239, 68, 68, 56)


def _format_percentile_ordinal(pct: float) -> str:
    v = int(round(max(0.0, min(100.0, pct))))
    if 11 <= (v % 100) <= 13:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(v % 10, "th")
    return f"{v}{suf}"


def _rec_has_pos(rec: dict[str, Any], wanted_pos: set[str]) -> bool:
    if not wanted_pos:
        return True
    toks = rec.get("_pos_tokens")
    if toks is None:
        toks = se.expand_fm_positions(str(rec.get("positions") or ""), is_gk=bool(rec.get("is_gk")))
        rec["_pos_tokens"] = toks
    return bool(toks & wanted_pos)


# ─────────────────────────────────────────────────────────────────────
# 1. Custom Anti-Aliased Statistical Radar Chart Widget
# ─────────────────────────────────────────────────────────────────────
class RadarChartWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(580, 425)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

        self._palette: dict[str, Any] = {}
        self._axes: list[str] = []
        self._p1_name: str = ""
        self._p2_name: str = ""
        self._p1_norm: list[float | None] = []
        self._p2_norm: list[float | None] = []
        self._avg_norm: list[float | None] = []
        self._best_norm: list[float | None] = []
        self._p1_raw: list[str] = []
        self._p2_raw: list[str] = []
        self._avg_raw: list[str] = []
        self._best_raw: list[str] = []
        self._p1_pct: list[float | None] = []
        self._p2_pct: list[float | None] = []
        self._hover_idx: int = -1
        self._p1_pts: list[QPointF | None] = []
        self._p2_pts: list[QPointF | None] = []

    def sizeHint(self) -> QSize:
        return QSize(780, 440)

    def set_data(
        self,
        *,
        palette: dict[str, Any],
        axes: list[str],
        p1_name: str,
        p1_norm: list[float | None],
        p1_raw: list[str],
        p1_pct: list[float | None],
        avg_norm: list[float | None],
        avg_raw: list[str],
        best_norm: list[float | None],
        best_raw: list[str],
        p2_name: str = "",
        p2_norm: list[float | None] | None = None,
        p2_raw: list[str] | None = None,
        p2_pct: list[float | None] | None = None,
    ) -> None:
        self._palette = palette
        self._axes = list(axes)
        self._p1_name = p1_name
        self._p2_name = p2_name
        self._p1_norm = list(p1_norm)
        self._p2_norm = list(p2_norm or [])
        self._avg_norm = list(avg_norm)
        self._best_norm = list(best_norm)
        self._p1_raw = list(p1_raw)
        self._p2_raw = list(p2_raw or [])
        self._avg_raw = list(avg_raw)
        self._best_raw = list(best_raw)
        self._p1_pct = list(p1_pct)
        self._p2_pct = list(p2_pct or [])
        self._hover_idx = -1
        self._p1_pts = []
        self._p2_pts = []
        self.update()

    def _geom(self) -> tuple[QPointF, float]:
        w = float(self.width())
        h = float(self.height())
        # Generous horizontal & vertical clearance so 12 o'clock / 6 o'clock labels NEVER clip
        rx = max(72.0, (w - 290.0) * 0.5)
        ry = max(72.0, (h - 126.0) * 0.5)
        radius = min(rx, ry, 162.0)
        return QPointF(w * 0.5, h * 0.5), radius

    def _axis_angle(self, idx: int, count: int) -> float:
        return -math.pi * 0.5 + (2.0 * math.pi * idx / max(1, count))

    def _poly_for(self, center: QPointF, radius: float, vals: list[float | None]) -> tuple[QPolygonF, list[QPointF], list[bool]]:
        n = len(self._axes)
        pts: list[QPointF] = []
        valid: list[bool] = []
        for i in range(n):
            raw = vals[i] if i < len(vals) else None
            is_ok = raw is not None and math.isfinite(float(raw))
            v = max(0.03, min(1.0, float(raw))) if is_ok else 0.03
            ang = self._axis_angle(i, n)
            pts.append(QPointF(center.x() + radius * v * math.cos(ang), center.y() + radius * v * math.sin(ang)))
            valid.append(is_ok)
        return QPolygonF(pts), pts, valid

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        n = len(self._axes)
        if n < 3:
            return
        pos = event.position()
        center, radius = self._geom()
        best_i = -1
        best_d = 34.0
        for i in range(n):
            ang = self._axis_angle(i, n)
            outer = QPointF(center.x() + radius * math.cos(ang), center.y() + radius * math.sin(ang))
            # Check distance to valid vertex dots or outer label anchor
            cand_pts = [outer]
            if i < len(self._p1_pts) and self._p1_pts[i] is not None:
                cand_pts.append(self._p1_pts[i])
            if i < len(self._p2_pts) and self._p2_pts[i] is not None:
                cand_pts.append(self._p2_pts[i])
            for pt in cand_pts:
                d = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
                if d < best_d:
                    best_d = d
                    best_i = i
        if best_i != self._hover_idx:
            self._hover_idx = best_i
            self.update()
        if best_i >= 0:
            key = self._axes[best_i]
            sd = se.STAT_BY_KEY.get(key)
            title = html.escape(sd.label if sd else key)
            lines = [f"<b>{title}</b>"]
            p1_v = html.escape(self._p1_raw[best_i] if best_i < len(self._p1_raw) else "—")
            p1_p = self._p1_pct[best_i] if best_i < len(self._p1_pct) else None
            p1_ps = _format_percentile_ordinal(p1_p) if (p1_p is not None and math.isfinite(float(p1_p))) else "—"
            p1_hex = _p1_color(self._palette).name()
            p2_hex = _p2_color(self._palette).name()
            best_hex = _best_color(self._palette).name()
            lines.append(f"<span style='color:{p1_hex}'>●</span> {html.escape(self._p1_name)}: <b>{p1_v}</b> ({p1_ps})")
            if self._p2_name and best_i < len(self._p2_raw):
                p2_v = html.escape(self._p2_raw[best_i])
                p2_p = self._p2_pct[best_i] if best_i < len(self._p2_pct) else None
                p2_ps = _format_percentile_ordinal(p2_p) if (p2_p is not None and math.isfinite(float(p2_p))) else "—"
                lines.append(f"<span style='color:{p2_hex}'>●</span> {html.escape(self._p2_name)}: <b>{p2_v}</b> ({p2_ps})")
            if best_i < len(self._avg_raw):
                lines.append(f"Average: {html.escape(self._avg_raw[best_i])}")
            if not self._p2_name and best_i < len(self._best_raw):
                lines.append(f"<span style='color:{best_hex}'>●</span> Best: {html.escape(self._best_raw[best_i])}")
            QToolTip.showText(event.globalPosition().toPoint() + QPoint(14, 14), "<br>".join(lines), self)
        else:
            hide_tooltip_now()

    def leaveEvent(self, event: QEvent) -> None:
        hide_tooltip_if_left(self)
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event: Any) -> None:
        n = len(self._axes)
        if n < 3:
            return
        pal = self._palette
        is_light = _is_light(pal)
        grid_col = QColor("#cbd5e1" if is_light else "#2b394f")
        spoke_col = QColor("#dbe3ee" if is_light else "#202d40")
        lbl_col = QColor("#1e293b" if is_light else "#dce6f5")
        lbl_hi = QColor(pal.get("text_strong", "#ffffff"))

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center, radius = self._geom()

        # 1. Concentric reference rings (25%, 50%, 75%, 100%)
        for step in (0.25, 0.50, 0.75, 1.0):
            ring_pts = []
            for i in range(n):
                ang = self._axis_angle(i, n)
                ring_pts.append(QPointF(center.x() + radius * step * math.cos(ang), center.y() + radius * step * math.sin(ang)))
            pen = QPen(grid_col, 1.1 if step == 1.0 else 0.85)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(QPolygonF(ring_pts))

        # 2. Radial spokes
        p.setPen(QPen(spoke_col, 0.9))
        for i in range(n):
            ang = self._axis_angle(i, n)
            outer = QPointF(center.x() + radius * math.cos(ang), center.y() + radius * math.sin(ang))
            p.drawLine(center, outer)

        # 3. Best overlay (single-player mode)
        if not self._p2_name and self._best_norm and any(v is not None for v in self._best_norm):
            poly_b, _, _ = self._poly_for(center, radius, self._best_norm)
            bc = _best_color(pal)
            pen_b = QPen(bc, 1.5, Qt.PenStyle.DashLine)
            p.setPen(pen_b)
            fill_b = QColor(bc)
            fill_b.setAlpha(18)
            p.setBrush(fill_b)
            p.drawPolygon(poly_b)

        # 4. Average overlay (dashed gray)
        if self._avg_norm and any(v is not None for v in self._avg_norm):
            poly_a, _, _ = self._poly_for(center, radius, self._avg_norm)
            ac = _avg_color(pal)
            pen_a = QPen(ac, 1.4, Qt.PenStyle.DashLine)
            p.setPen(pen_a)
            fill_a = QColor(ac)
            fill_a.setAlpha(22)
            p.setBrush(fill_a)
            p.drawPolygon(poly_a)

        # 5. Player 1 polygon (magenta)
        c1 = _p1_color(pal)
        poly_1, pts_1, valid_1 = self._poly_for(center, radius, self._p1_norm)
        self._p1_pts = [pt if (i < len(valid_1) and valid_1[i]) else None for i, pt in enumerate(pts_1)]
        if any(valid_1):
            fill_1 = QColor(c1)
            fill_1.setAlpha(62 if not is_light else 48)
            p.setPen(QPen(c1, 2.2))
            p.setBrush(fill_1)
            p.drawPolygon(poly_1)

        # 6. Player 2 polygon (amber-gold, compare mode)
        self._p2_pts = []
        valid_2: list[bool] = []
        if self._p2_name and self._p2_norm:
            c2 = _p2_color(pal)
            poly_2, pts_2, valid_2 = self._poly_for(center, radius, self._p2_norm)
            self._p2_pts = [pt if (i < len(valid_2) and valid_2[i]) else None for i, pt in enumerate(pts_2)]
            if any(valid_2):
                fill_2 = QColor(c2)
                fill_2.setAlpha(58 if not is_light else 44)
                p.setPen(QPen(c2, 2.2))
                p.setBrush(fill_2)
                p.drawPolygon(poly_2)

        # 7. Vertex dots (only on finite axes!)
        for i, pt in enumerate(self._p1_pts):
            if pt is None:
                continue
            r = 6.2 if i == self._hover_idx else 4.3
            p.setPen(QPen(QColor("#ffffff"), 1.35))
            p.setBrush(c1)
            p.drawEllipse(pt, r, r)
        if self._p2_pts:
            c2 = _p2_color(pal)
            for i, pt in enumerate(self._p2_pts):
                if pt is None:
                    continue
                r = 6.2 if i == self._hover_idx else 4.3
                p.setPen(QPen(QColor("#ffffff"), 1.35))
                p.setBrush(c2)
                p.drawEllipse(pt, r, r)

        # 8. Axis peripheral labels (crisp, high-contrast, non-clipping)
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        fm = QFontMetrics(font)
        for i, key in enumerate(self._axes):
            ang = self._axis_angle(i, n)
            ca, sa = math.cos(ang), math.sin(ang)
            lx = center.x() + (radius + 19.0) * ca
            ly = center.y() + (radius + 19.0) * sa
            txt = _short_axis_label(key)
            tw = fm.horizontalAdvance(txt) + 8
            th = fm.height() + 4
            if abs(ca) < 0.22:
                rx = lx - tw * 0.5
                align = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
                ry = (ly - th + 1) if sa < 0 else (ly - 1)
            elif ca > 0:
                rx = lx + 3
                ry = ly - th * 0.5
                align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            else:
                rx = lx - tw - 3
                ry = ly - th * 0.5
                align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            if i == self._hover_idx:
                f_hi = QFont(font)
                f_hi.setBold(True)
                p.setFont(f_hi)
                p.setPen(lbl_hi)
            else:
                p.setFont(font)
                p.setPen(lbl_col)
            p.drawText(QRectF(rx, ry, tw + 4, th), align, txt)
        p.end()


# ─────────────────────────────────────────────────────────────────────
# 2. Per-90 Breakdown 3x2 Horizontal Bar Panels (Single & Compare Mode)
# ─────────────────────────────────────────────────────────────────────
class _Per90RowWidget(QWidget):
    def __init__(
        self,
        label: str,
        v1: float,
        txt1: str,
        pct1_txt: str,
        scale_max: float,
        pal: dict[str, Any],
        *,
        compare: bool = False,
        v2: float = 0.0,
        txt2: str = "",
        pct2_txt: str = "",
        lbl_width: int = 76,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._label = label
        self._v1 = float(v1) if math.isfinite(float(v1)) else 0.0
        self._v2 = float(v2) if math.isfinite(float(v2)) else 0.0
        self._txt1 = txt1
        self._txt2 = txt2
        self._pct1 = pct1_txt
        self._pct2 = pct2_txt
        sm = float(scale_max) if (scale_max is not None and math.isfinite(float(scale_max))) else 1.0
        self._max = max(1e-6, sm)
        self._pal = pal
        self._compare = compare
        self._lbl_w = max(84, int(lbl_width))
        self.setFixedHeight(42 if compare else 30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()
        pal = self._pal
        is_light = _is_light(pal)

        f = QFont(self.font())
        f.setPixelSize(13)
        p.setFont(f)
        fm_lbl = QFontMetrics(f)
        lbl_w = min(max(84, self._lbl_w, fm_lbl.horizontalAdvance(self._label) + 10), max(84, w // 2))
        val_w = 128 if self._compare else 112
        bar_x = lbl_w + 6
        bar_w = max(36, w - lbl_w - val_w - 12)

        # Left stat label (high contrast)
        p.setPen(QColor("#334155" if is_light else "#cbd5e1"))
        p.drawText(QRect(0, 0, lbl_w, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)

        track_col = QColor("#e2e8f0" if is_light else "#1a2535")
        c1 = _p1_color(pal)
        neg_col = QColor(pal.get("bad", "#f85149"))

        if not self._compare:
            bar_h = 11
            by = (h - bar_h) // 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track_col)
            p.drawRoundedRect(QRectF(bar_x, by, bar_w, bar_h), 4.0, 4.0)
            frac1 = max(0.0, min(1.0, abs(self._v1) / self._max))
            if frac1 > 0.0:
                fw = max(5.0, bar_w * frac1)
                p.setBrush(neg_col if self._v1 < 0.0 else c1)
                p.drawRoundedRect(QRectF(bar_x, by, fw, bar_h), 4.0, 4.0)

            # Right value + readable (pct%)
            vx = bar_x + bar_w + 8
            f_b = QFont(f)
            f_b.setBold(True)
            f_pct = QFont(f)
            f_pct.setPixelSize(12)
            fm_m = QFontMetrics(f_pct)
            pct_w = fm_m.horizontalAdvance(self._pct1) + (5 if self._pct1 else 0)
            if self._pct1:
                p.setFont(f_pct)
                p.setPen(QColor("#475569" if is_light else "#9fb0c7"))
                p.drawText(QRect(w - pct_w, 0, pct_w, h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._pct1)
            p.setFont(f_b)
            p.setPen(neg_col if self._v1 < 0.0 else QColor(pal.get("text_strong", "#ffffff")))
            p.drawText(QRect(vx, 0, max(16, w - vx - pct_w - 2), h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._txt1)
        else:
            c2 = _p2_color(pal)
            bh = 7
            y1 = 9
            y2 = 24
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track_col)
            p.drawRoundedRect(QRectF(bar_x, y1, bar_w, bh), 3.0, 3.0)
            p.drawRoundedRect(QRectF(bar_x, y2, bar_w, bh), 3.0, 3.0)

            f1 = max(0.0, min(1.0, abs(self._v1) / self._max))
            if f1 > 0.0:
                p.setBrush(neg_col if self._v1 < 0.0 else c1)
                p.drawRoundedRect(QRectF(bar_x, y1, max(5.0, bar_w * f1), bh), 3.0, 3.0)
            f2 = max(0.0, min(1.0, abs(self._v2) / self._max))
            if f2 > 0.0:
                p.setBrush(neg_col if self._v2 < 0.0 else c2)
                p.drawRoundedRect(QRectF(bar_x, y2, max(5.0, bar_w * f2), bh), 3.0, 3.0)

            vx = bar_x + bar_w + 8
            vw = max(24, w - vx)
            f_sm = QFont(f)
            f_sm.setPixelSize(12)
            f_sm.setBold(True)
            p.setFont(f_sm)
            t1 = f"{self._txt1} {self._pct1}".strip()
            t2 = f"{self._txt2} {self._pct2}".strip()
            p.setPen(c1 if is_light else QColor("#f472c8"))
            p.drawText(QRect(vx, 1, vw, h // 2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, t1)
            p.setPen(c2 if is_light else QColor("#fbbf24"))
            p.drawText(QRect(vx, h // 2 - 1, vw, h // 2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, t2)
        p.end()


class Per90BreakdownWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)

    @staticmethod
    def _fmt_p90_val(val: float, fmt: str) -> str:
        if not math.isfinite(val):
            return "—"
        if fmt == "pct":
            return f"{val:.0f}%"
        if fmt == "int":
            return f"{int(round(val)):,}"
        if fmt == "f1" or abs(val) >= 10.0:
            return f"{val:.1f}"
        return f"{val:.2f}"

    def populate(
        self,
        rec1: dict[str, Any],
        pal: dict[str, Any],
        *,
        rec2: dict[str, Any] | None = None,
        is_gk: bool = False,
        omit_pressures: bool = False,
    ) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        panels = se.PER90_BREAKDOWN_GK_PANELS if is_gk else se.PER90_BREAKDOWN_PANELS
        f_lbl = QFont(self.font())
        f_lbl.setPixelSize(13)
        fm_lbl = QFontMetrics(f_lbl)
        cols = 3

        def _safe_abs(val: Any) -> float:
            if val is None or isinstance(val, bool):
                return 0.0
            try:
                fv = float(val)
                return abs(fv) if math.isfinite(fv) else 0.0
            except (TypeError, ValueError):
                return 0.0

        def _unit_bucket(fmt_s: str) -> str:
            if fmt_s == "pct":
                return "pct"
            if fmt_s == "int":
                return "int"
            return "rate"

        for idx, (title, rows_spec) in enumerate(panels):
            card = QFrame(self)
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 14)
            cl.setSpacing(6)

            hdr = QLabel(title, card)
            hdr.setStyleSheet(
                f"font-weight: 700; color: {pal.get('text_strong', '#ffffff')}; "
                f"font-size: 14px; padding-bottom: 3px;"
            )
            cl.addWidget(hdr)

            eff_spec = [sp for sp in rows_spec if not (omit_pressures and sp[1] in _PRESSURE_STAT_KEYS)]
            if not eff_spec:
                na_lbl = QLabel("Unavailable in FM27 archived seasons\n(save history omits pressure counts).", card)
                na_lbl.setWordWrap(True)
                na_lbl.setStyleSheet(f"color: {pal.get('muted', '#96a4b8')}; font-size: 12px; padding-top: 6px;")
                cl.addWidget(na_lbl)
                cl.addStretch(1)
                self._grid.addWidget(card, idx // cols, idx % cols)
                continue
            rows_spec = eff_spec

            # Compute consistent panel label width & unit-aware bar scaling (group f1/f2 into one 'rate' unit!)
            panel_lbl_w = max([84] + [fm_lbl.horizontalAdvance(r_lbl) + 10 for r_lbl, _, _ in rows_spec])
            units_in_panel = {_unit_bucket(se.STAT_BY_KEY[k].fmt if k in se.STAT_BY_KEY else "f2") for _, k, _ in rows_spec}
            mixed_units = len(units_in_panel) > 1 or is_gk
            vals1_all = [_safe_abs(rec1.get(k)) for _, k, _ in rows_spec]
            vals2_all = [_safe_abs(rec2.get(k)) for _, k, _ in rows_spec] if rec2 else []
            panel_max = max(vals1_all + vals2_all + [0.01])

            unit_max: dict[str, float] = {}
            if mixed_units:
                for _, k, _ in rows_spec:
                    u_k = _unit_bucket(se.STAT_BY_KEY[k].fmt if k in se.STAT_BY_KEY else "f2")
                    if u_k == "pct":
                        unit_max[u_k] = 100.0
                    else:
                        v1_a = _safe_abs(rec1.get(k))
                        v2_a = _safe_abs(rec2.get(k)) if rec2 else 0.0
                        floor_v = 1.0 if u_k == "int" else 0.5
                        unit_max[u_k] = max(unit_max.get(u_k, floor_v), v1_a, v2_a)

            for r_lbl, v_key, pct_key in rows_spec:
                raw1 = rec1.get(v_key)
                sd = se.STAT_BY_KEY.get(v_key)
                fmt = sd.fmt if sd else "f2"
                u_k = _unit_bucket(fmt)
                v1 = 0.0
                txt1 = "—"
                if raw1 is not None and not isinstance(raw1, bool):
                    try:
                        fv1 = float(raw1)
                        if math.isfinite(fv1):
                            v1 = fv1
                            txt1 = self._fmt_p90_val(v1, fmt)
                    except (TypeError, ValueError):
                        pass
                pct1_txt = ""
                if pct_key and txt1 != "—" and rec1.get(pct_key) is not None and v1 > 0.0:
                    try:
                        pv1 = float(rec1.get(pct_key))
                        if math.isfinite(pv1):
                            pct1_txt = f"({pv1:.0f}%)"
                    except (TypeError, ValueError):
                        pass

                v2 = 0.0
                txt2 = ""
                pct2_txt = ""
                if rec2 is not None:
                    raw2 = rec2.get(v_key)
                    txt2 = "—"
                    if raw2 is not None and not isinstance(raw2, bool):
                        try:
                            fv2 = float(raw2)
                            if math.isfinite(fv2):
                                v2 = fv2
                                txt2 = self._fmt_p90_val(v2, fmt)
                        except (TypeError, ValueError):
                            pass
                    if pct_key and txt2 != "—" and rec2.get(pct_key) is not None and v2 > 0.0:
                        try:
                            pv2 = float(rec2.get(pct_key))
                            if math.isfinite(pv2):
                                pct2_txt = f"({pv2:.0f}%)"
                        except (TypeError, ValueError):
                            pass

                row_scale = unit_max.get(u_k, panel_max) if mixed_units else panel_max
                row_w = _Per90RowWidget(
                    r_lbl, v1, txt1, pct1_txt, row_scale, pal,
                    compare=rec2 is not None, v2=v2, txt2=txt2, pct2_txt=pct2_txt,
                    lbl_width=panel_lbl_w, parent=card,
                )
                cl.addWidget(row_w)
            cl.addStretch(1)
            self._grid.addWidget(card, idx // cols, idx % cols)


# ─────────────────────────────────────────────────────────────────────
# 3. Collapsible Statistics Overview Accordion Row & FM27 Attributes Section
# ─────────────────────────────────────────────────────────────────────
class AccordionSection(QFrame):
    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        summary_txt: str,
        rows: list[tuple[str, str, str | None, int]],  # (label, val1, val2_or_None, winner: 0/1/2)
        pal: dict[str, Any],
        *,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._expanded = expanded
        self._pal = pal
        is_light = _is_light(pal)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._hdr = QPushButton(self)
        self._hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hdr.setFlat(True)
        self._hdr.setMinimumHeight(34)
        self._hdr.setStyleSheet(
            f"QPushButton {{ text-align: left; border: none; border-radius: 6px; min-height: 32px; "
            f"padding: 6px 14px; background: transparent; color: {pal.get('text_strong', '#ffffff')}; "
            f"font-size: 13.5px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {pal.get('row_hover', '#131b26')}; }}"
        )
        self._title = title
        self._summary = summary_txt
        self._hdr.clicked.connect(self.toggle)
        lay.addWidget(self._hdr)

        self._body = QWidget(self)
        grid = QGridLayout(self._body)
        grid.setContentsMargins(16, 6, 16, 12)
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(6)

        is_cmp = any(r[2] is not None for r in rows)
        p1_hex = _p1_color(pal).name()
        p2_hex = _p2_color(pal).name()
        lbl_hex = "#1e293b" if is_light else "#e2e8f0"
        muted_hex = pal.get("muted", "#96a4b8")
        strong_hex = pal.get("text_strong", "#ffffff")
        line_hex = pal.get("line_soft", "#141b24")
        row_hover_bg = "rgba(15, 23, 42, 0.08)" if is_light else "rgba(148, 163, 184, 0.18)"
        self._body.setStyleSheet(
            f"QFrame#StatRow {{ border: none; border-bottom: 1px solid {line_hex}; border-radius: 4px; background-color: transparent; }}"
            f"QFrame#StatRow:hover {{ background-color: {row_hover_bg}; }}"
        )

        for i, (lbl_t, v1_t, v2_t, winner) in enumerate(rows):
            r = i // 2
            cell = QFrame(self._body)
            cell.setObjectName("StatRow")
            cell.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            hl = QHBoxLayout(cell)
            hl.setContentsMargins(6, 5, 6, 5)
            hl.setSpacing(10)
            kl = QLabel(lbl_t, cell)
            kl.setStyleSheet(f"color: {lbl_hex}; font-size: 14px; font-weight: 500; border: none; background: transparent;")
            hl.addWidget(kl, 1)
            if is_cmp:
                l1 = QLabel(v1_t, cell)
                l1.setStyleSheet(
                    f"color: {p1_hex if winner == 1 else strong_hex}; "
                    f"font-size: 14.5px; font-weight: {'800' if winner == 1 else '600'}; border: none; background: transparent;"
                )
                sep = QLabel("·", cell)
                sep.setStyleSheet(f"color: {muted_hex}; font-size: 14px; border: none; background: transparent;")
                l2 = QLabel(v2_t or "—", cell)
                l2.setStyleSheet(
                    f"color: {p2_hex if winner == 2 else strong_hex}; "
                    f"font-size: 14.5px; font-weight: {'800' if winner == 2 else '600'}; border: none; background: transparent;"
                )
                hl.addWidget(l1)
                hl.addWidget(sep)
                hl.addWidget(l2)
            else:
                vl = QLabel(v1_t, cell)
                vl.setStyleSheet(f"color: {strong_hex}; font-size: 14.5px; font-weight: 700; border: none; background: transparent;")
                hl.addWidget(vl)
            grid.addWidget(cell, r, i % 2)

        lay.addWidget(self._body)
        self._sync_ui()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, emit: bool = False) -> None:
        want = bool(expanded)
        if self._expanded == want:
            return
        self._expanded = want
        self._sync_ui()
        if emit:
            self.toggled.emit(self._expanded)

    def toggle(self) -> None:
        self._expanded = not self._expanded
        self._sync_ui()
        self.toggled.emit(self._expanded)

    def _sync_ui(self) -> None:
        chev = "▾" if self._expanded else "▸"
        if self._summary:
            self._hdr.setText(f"{chev}  {self._title}    —    {self._summary}")
        else:
            self._hdr.setText(f"{chev}  {self._title}")
        self._body.setVisible(self._expanded)


def _fmt_fm27_attr_val(val: Any, pal: dict[str, Any], *, invert: bool = False) -> tuple[str, str, bool, int | None]:
    """Return (text, color_hex, is_stat20, numeric_val_or_None) preserving genuine FM colors (NO grey washout!)."""
    is_light = _is_light(pal)
    muted_hex = pal.get("muted", "#96a4b8")
    stat20_fg = "#15803d" if is_light else "#2ed44d"
    if isinstance(val, str):
        s = val.strip()
        if not s or s in ("—", "-", "--"):
            return "—", muted_hex, False, None
        col_c, is_20, _hb = masked_stat_color(s, pal, invert=invert)
        # Never leak exact numeric comparisons for masked string values (even if single-digit export string when masked)
        return s, col_c.name(), is_20, None
    if val is None or isinstance(val, bool):
        return "—", muted_hex, False, None
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "—", muted_hex, False, None
        iv = int(round(fv))
    except (TypeError, ValueError, OverflowError):
        return "—", muted_hex, False, None
    if iv <= 0:
        return "—", muted_hex, False, None
    if iv == 20 and not invert:
        return "20", stat20_fg, True, 20
    return str(iv), stat_color(iv, pal, invert=invert).name(), False, iv


class AttributesAccordionSection(QFrame):
    """FM27-style 3-column Attributes & Side-by-Side Comparison Accordion (full FM coloring + privacy compliance)."""

    toggled = Signal(bool)

    def __init__(
        self,
        detail1: dict[str, Any],
        detail2: dict[str, Any] | None,
        privacy: dict[str, Any],
        pal: dict[str, Any],
        *,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._title = "Attributes"
        self._expanded = expanded
        self._pal = pal
        self._privacy = privacy or {}
        is_light = _is_light(pal)
        is_cmp = detail2 is not None

        d1 = detail1 or {}
        d2 = detail2 or {}
        a1: dict[str, Any] = d1.get("attrs") if isinstance(d1.get("attrs"), dict) else {}
        a2: dict[str, Any] = d2.get("attrs") if isinstance(d2.get("attrs"), dict) else {}
        is_gk1 = bool(d1.get("is_gk"))
        is_gk2 = bool(d2.get("is_gk")) if is_cmp else is_gk1
        masked1 = bool(d1.get("is_masked"))
        masked2 = bool(d2.get("is_masked")) if is_cmp else False
        hidden_set = set(self._privacy.get("hide_hidden_attrs") or ())

        def _cat_avg(attrs_map: dict[str, Any], names: tuple[str, ...], is_masked: bool) -> float | None:
            if is_masked:
                return None
            vals: list[int] = []
            for an in names:
                hk = HIDDEN_NAME_TO_KEY.get(an)
                if hk and hk in hidden_set:
                    continue
                v = attrs_map.get(an)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and int(round(float(v))) > 0:
                    vals.append(int(round(float(v))))
            return (sum(vals) / len(vals)) if vals else None

        # Header summary text (respects masking cleanly)
        prim1_grp = "Goalkeeping" if is_gk1 else "Technical"
        prim1_names = (ATTR_GROUPS_GK if is_gk1 else ATTR_GROUPS_OUTFIELD)[prim1_grp]
        if is_cmp:
            if masked1 or masked2:
                self._summary = "FM27 Side-by-Side · Fog-of-War Masking Active"
            else:
                self._summary = f"FM27 Side-by-Side · {d1.get('name', 'P1')} vs {d2.get('name', 'P2')}"
        else:
            if masked1:
                self._summary = "Fog-of-War Masking Active"
            else:
                av_p = _cat_avg(a1, prim1_names, False)
                av_m = _cat_avg(a1, ATTR_GROUPS_OUTFIELD["Mental"], False)
                av_ph = _cat_avg(a1, ATTR_GROUPS_OUTFIELD["Physical"], False)
                s_parts: list[str] = []
                if av_p is not None:
                    s_parts.append(f"{'GK' if is_gk1 else 'Tech'} {av_p:.1f}")
                if av_m is not None:
                    s_parts.append(f"Ment {av_m:.1f}")
                if av_ph is not None:
                    s_parts.append(f"Phys {av_ph:.1f}")
                self._summary = " · ".join(s_parts)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._hdr = QPushButton(self)
        self._hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hdr.setFlat(True)
        self._hdr.setMinimumHeight(34)
        self._hdr.setStyleSheet(
            f"QPushButton {{ text-align: left; border: none; border-radius: 6px; min-height: 32px; "
            f"padding: 6px 14px; background: transparent; color: {pal.get('text_strong', '#ffffff')}; "
            f"font-size: 13.5px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {pal.get('row_hover', '#131b26')}; }}"
        )
        self._hdr.clicked.connect(self.toggle)
        lay.addWidget(self._hdr)

        self._body = QWidget(self)
        bl = QVBoxLayout(self._body)
        bl.setContentsMargins(12, 8, 12, 12)
        bl.setSpacing(10)

        p1_hex = _p1_color(pal).name()
        p2_hex = _p2_color(pal).name()
        lbl_hex = "#1e293b" if is_light else "#eef3fa"
        muted_hex = "#475569" if is_light else "#94a3b8"
        strong_hex = pal.get("text_strong", "#ffffff")
        line_hex = pal.get("line_soft", "#141b24")
        sub_bg = "#f8fafc" if is_light else pal.get("panel2", "#070a0f")
        sub_border = pal.get("line", "#1f2937")
        stat20_bg = "rgba(21, 128, 61, 0.14)" if is_light else "rgba(46, 212, 77, 0.20)"
        stat20_bd = "rgba(21, 128, 61, 0.50)" if is_light else "rgba(46, 212, 77, 0.58)"
        attr_hover_bg = "rgba(15, 23, 42, 0.09)" if is_light else "rgba(148, 163, 184, 0.22)"

        # ── Top Info Strip: Preferred Foot + Category Averages + Masking Notice ──
        top_row = QHBoxLayout()
        top_row.setSpacing(14)

        def _foot_html(det: dict[str, Any]) -> str:
            lt, lc, _l20, _ = _fmt_fm27_attr_val(det.get("left_foot"), pal)
            rt, rc, _r20, _ = _fmt_fm27_attr_val(det.get("right_foot"), pal)
            return (
                f"<span style='color:{muted_hex}'>L</span> <b style='color:{lc}; font-size:15px'>{html.escape(lt)}</b>"
                f" <span style='color:{muted_hex}'>/ R</span> <b style='color:{rc}; font-size:15px'>{html.escape(rt)}</b>"
            )

        if is_cmp:
            n1_esc = html.escape(str(d1.get("name") or "Player 1"))
            n2_esc = html.escape(str(d2.get("name") or "Player 2"))
            leg = QLabel(
                f"<span style='color:{p1_hex}; font-weight:800'>■ {n1_esc}</span> "
                f"<span style='font-size:13px'>(Foot {_foot_html(d1)})</span>"
                f"&nbsp;&nbsp;&nbsp;<span style='color:{muted_hex}'>vs</span>&nbsp;&nbsp;&nbsp;"
                f"<span style='color:{p2_hex}; font-weight:800'>■ {n2_esc}</span> "
                f"<span style='font-size:13px'>(Foot {_foot_html(d2)})</span>",
                self._body,
            )
            leg.setTextFormat(Qt.TextFormat.RichText)
            leg.setWordWrap(True)
            leg.setStyleSheet("font-size: 14px; background: transparent;")
            top_row.addWidget(leg, 1)
        else:
            ft_lbl = QLabel(
                f"<span style='color:{muted_hex}; font-weight:700'>Preferred Foot:</span> &nbsp;{_foot_html(d1)}",
                self._body,
            )
            ft_lbl.setTextFormat(Qt.TextFormat.RichText)
            ft_lbl.setWordWrap(True)
            ft_lbl.setStyleSheet("font-size: 14px; background: transparent;")
            top_row.addWidget(ft_lbl, 1)

        if masked1 or masked2:
            mw = QLabel("🔒 Fog-of-War Masking Active (ranges preserved, exact diffs hidden)", self._body)
            mw.setStyleSheet(
                f"font-size: 12.5px; font-weight: 600; color: {'#b45309' if is_light else '#fbbf24'}; "
                f"background-color: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.35); "
                f"border-radius: 5px; padding: 3px 9px;"
            )
            top_row.addWidget(mw)
        elif is_cmp:
            hint_cmp = QLabel("Genuine FM colors · Diff = P1 − P2", self._body)
            hint_cmp.setStyleSheet(f"font-size: 12.5px; color: {muted_hex};")
            top_row.addWidget(hint_cmp)
        bl.addLayout(top_row)

        def _make_val_lbl(txt: str, col_hex: str, is_20: bool, winner_hex: str, parent_w: QWidget) -> QLabel:
            vl = QLabel(txt, parent_w)
            vl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            vl.setMinimumWidth(32 if is_cmp else 36)
            val_px = "16px" if is_cmp else "17px"
            deco = " text-decoration: underline;" if winner_hex else ""
            if is_20:
                vl.setStyleSheet(
                    f"color: {col_hex}; font-size: {val_px}; font-weight: 800;{deco} "
                    f"background-color: {stat20_bg}; border: 1px solid {stat20_bd}; "
                    f"border-radius: 4px; padding: 0px 4px;"
                )
            else:
                fw = "800" if winner_hex else "700"
                vl.setStyleSheet(
                    f"color: {col_hex}; font-size: {val_px}; font-weight: {fw};{deco} "
                    f"background: transparent; border: none; padding: 0px 2px;"
                )
            return vl

        def _build_attr_card(
            title_txt: str,
            items: list[tuple[str, Any, Any, bool]],  # (disp_label, raw1, raw2, invert)
            *,
            cols_inside: int = 1,
            avg1: float | None = None,
            avg2: float | None = None,
        ) -> QFrame:
            card = QFrame(self._body)
            card.setObjectName("AttrCard")
            card.setStyleSheet(
                f"QFrame#AttrCard {{ background-color: {sub_bg}; border: 1px solid {sub_border}; border-radius: 7px; }}"
                f"QFrame#AttrRow {{ background-color: transparent; border: none; border-bottom: 1px solid {line_hex}; border-radius: 4px; }}"
                f"QFrame#AttrRow:hover {{ background-color: {attr_hover_bg}; }}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(6)

            ch = QHBoxLayout()
            ch.setContentsMargins(4, 0, 4, 2)
            ct = QLabel(title_txt.upper(), card)
            ct.setStyleSheet(
                f"font-size: 13px; font-weight: 800; letter-spacing: 0.7px; "
                f"color: {pal.get('accent', '#60a5fa')}; border: none; background: transparent;"
            )
            ch.addWidget(ct)
            ch.addStretch(1)
            if is_cmp and avg1 is not None and avg2 is not None:
                cavg = QLabel(
                    f"<span style='color:{p1_hex}; font-weight:800'>{avg1:.1f}</span> "
                    f"<span style='color:{muted_hex}'>vs</span> "
                    f"<span style='color:{p2_hex}; font-weight:800'>{avg2:.1f}</span>",
                    card,
                )
                cavg.setTextFormat(Qt.TextFormat.RichText)
                cavg.setStyleSheet("font-size: 13px; border: none; background: transparent;")
                ch.addWidget(cavg)
            elif (not is_cmp) and avg1 is not None:
                cavg = QLabel(f"Avg {avg1:.1f}", card)
                cavg.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {muted_hex}; border: none; background: transparent;")
                ch.addWidget(cavg)
            cl.addLayout(ch)

            def _render_rows_col(sub_items: list[tuple[str, Any, Any, bool]]) -> QWidget:
                col_w = QWidget(card)
                col_w.setObjectName("AttrCol")
                col_w.setStyleSheet("QWidget#AttrCol { background: transparent; border: none; }")
                col_lay = QVBoxLayout(col_w)
                col_lay.setContentsMargins(0, 0, 0, 0)
                col_lay.setSpacing(1)
                for disp_lbl, rv1, rv2, inv in sub_items:
                    t1, c1, is20_1, n1 = _fmt_fm27_attr_val(rv1, pal, invert=inv)
                    row_f = QFrame(col_w)
                    row_f.setObjectName("AttrRow")
                    row_f.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
                    row_f.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
                    rl = QHBoxLayout(row_f)
                    rl.setContentsMargins(5, 4, 5, 4)
                    rl.setSpacing(4 if is_cmp else 6)

                    kl = QLabel(disp_lbl, row_f)
                    kl.setWordWrap(True)
                    kl.setMinimumWidth(0)
                    kl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                    kl.setStyleSheet(
                        f"color: {lbl_hex}; font-size: {'13.5px' if is_cmp else '14px'}; font-weight: 500; "
                        f"background: transparent; border: none;"
                    )
                    rl.addWidget(kl, 1)

                    if is_cmp:
                        t2, c2, is20_2, n2 = _fmt_fm27_attr_val(rv2, pal, invert=inv)
                        win1_hex = ""
                        win2_hex = ""
                        if n1 is not None and n2 is not None and (not masked1) and (not masked2):
                            raw_diff = n1 - n2
                            eff_diff = (n2 - n1) if inv else raw_diff
                            if eff_diff > 0:
                                win1_hex = p1_hex
                                d_txt = f"+{raw_diff}" if raw_diff > 0 else str(raw_diff)
                                d_col = p1_hex
                                d_fw = "800"
                            elif eff_diff < 0:
                                win2_hex = p2_hex
                                d_txt = f"+{raw_diff}" if raw_diff > 0 else str(raw_diff)
                                d_col = p2_hex
                                d_fw = "800"
                            else:
                                d_txt = "="
                                d_col = muted_hex
                                d_fw = "600"
                        else:
                            d_txt = "·"
                            d_col = muted_hex
                            d_fw = "600"

                        rl.addWidget(_make_val_lbl(t1, c1, is20_1, win1_hex, row_f))
                        dl = QLabel(d_txt, row_f)
                        dl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                        dl.setFixedWidth(30)
                        dl.setStyleSheet(
                            f"color: {d_col}; font-size: 13.5px; font-weight: {d_fw}; "
                            f"background: transparent; border: none;"
                        )
                        rl.addWidget(dl)
                        rl.addWidget(_make_val_lbl(t2, c2, is20_2, win2_hex, row_f))
                    else:
                        rl.addWidget(_make_val_lbl(t1, c1, is20_1, "", row_f))

                    col_lay.addWidget(row_f)
                col_lay.addStretch(1)
                return col_w

            if cols_inside <= 1 or len(items) <= 4:
                cl.addWidget(_render_rows_col(items))
            else:
                split_lay = QHBoxLayout()
                split_lay.setContentsMargins(0, 0, 0, 0)
                split_lay.setSpacing(16)
                per_col = (len(items) + cols_inside - 1) // cols_inside
                for ci in range(cols_inside):
                    chunk = items[ci * per_col : (ci + 1) * per_col]
                    if chunk:
                        split_lay.addWidget(_render_rows_col(chunk), 1)
                cl.addLayout(split_lay)
            cl.addStretch(1)
            return card

        # ── Main FM27 3-Column Grid: Technical/Goalkeeping | Mental | Physical ──
        main_cols_spec: list[tuple[str, tuple[str, ...]]] = []
        if is_cmp and is_gk1 != is_gk2:
            # Comparing GK vs Outfielder: show Technical, Mental, Physical + Goalkeeping card below
            main_cols_spec = [
                ("Technical", ATTR_GROUPS_OUTFIELD["Technical"]),
                ("Mental", ATTR_GROUPS_OUTFIELD["Mental"]),
                ("Physical", ATTR_GROUPS_OUTFIELD["Physical"]),
            ]
            extra_gk_names: tuple[str, ...] | None = ATTR_GROUPS_GK["Goalkeeping"]
        else:
            src_groups = ATTR_GROUPS_GK if is_gk1 else ATTR_GROUPS_OUTFIELD
            first_key = "Goalkeeping" if is_gk1 else "Technical"
            main_cols_spec = [
                (first_key, src_groups[first_key]),
                ("Mental", src_groups["Mental"]),
                ("Physical", src_groups["Physical"]),
            ]
            extra_gk_names = None

        grid3 = QGridLayout()
        grid3.setContentsMargins(0, 0, 0, 0)
        grid3.setHorizontalSpacing(10)
        grid3.setVerticalSpacing(10)
        for col_i, (gname, anames) in enumerate(main_cols_spec):
            rows_spec: list[tuple[str, Any, Any, bool]] = []
            for an in anames:
                hk = HIDDEN_NAME_TO_KEY.get(an)
                if hk and hk in hidden_set:
                    continue
                rows_spec.append((an, a1.get(an), a2.get(an) if is_cmp else None, False))
            if rows_spec:
                card = _build_attr_card(
                    gname,
                    rows_spec,
                    avg1=_cat_avg(a1, anames, masked1),
                    avg2=_cat_avg(a2, anames, masked2) if is_cmp else None,
                )
                grid3.addWidget(card, 0, col_i)
                grid3.setColumnStretch(col_i, 1)
        bl.addLayout(grid3)

        if extra_gk_names is not None:
            gk_rows = [(an, a1.get(an), a2.get(an), False) for an in extra_gk_names]
            bl.addWidget(
                _build_attr_card(
                    "Goalkeeping",
                    gk_rows,
                    cols_inside=3,
                    avg1=_cat_avg(a1, extra_gk_names, masked1),
                    avg2=_cat_avg(a2, extra_gk_names, masked2),
                )
            )

        # ── Hidden Attributes Card (strictly respects privacy["hide_hidden_attrs"] & invert=True) ──
        hidden_rows: list[tuple[str, Any, Any, bool]] = []
        for dkey, aname, disp_lbl, inv in _HIDDEN_ATTR_SPECS:
            if dkey in hidden_set:
                continue
            v1 = a1[aname] if aname in a1 else d1.get(dkey)
            v2 = (a2[aname] if aname in a2 else d2.get(dkey)) if is_cmp else None
            if v1 is None and v2 is None:
                continue
            hidden_rows.append((disp_lbl, v1, v2, inv))
        if hidden_rows:
            bl.addWidget(_build_attr_card("Hidden Attributes", hidden_rows, cols_inside=3))

        lay.addWidget(self._body)
        self._sync_ui()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, emit: bool = False) -> None:
        want = bool(expanded)
        if self._expanded == want:
            return
        self._expanded = want
        self._sync_ui()
        if emit:
            self.toggled.emit(self._expanded)

    def toggle(self) -> None:
        self._expanded = not self._expanded
        self._sync_ui()
        self.toggled.emit(self._expanded)

    def _sync_ui(self) -> None:
        chev = "▾" if self._expanded else "▸"
        if self._summary:
            self._hdr.setText(f"{chev}  {self._title}    —    {self._summary}")
        else:
            self._hdr.setText(f"{chev}  {self._title}")
        self._body.setVisible(self._expanded)


# ─────────────────────────────────────────────────────────────────────
# 4. Auxiliary Dialogs: Compare Player Picker & Edit Radar Axes
# ─────────────────────────────────────────────────────────────────────
class ComparePickerDialog(QDialog):
    def __init__(
        self,
        shortlist_uids: set[int],
        exclude_uid: int,
        prefer_bucket: str,
        state: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select Player to Compare")
        self.resize(520, 480)
        self._sl = set(shortlist_uids)
        self._exclude = int(exclude_uid)
        self._prefer_bucket = prefer_bucket
        self._state = state
        self.selected_uid: int | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        self.le_search = QLineEdit(self)
        self.le_search.setPlaceholderText("Search player name or club…")
        self.le_search.textChanged.connect(self._schedule_refresh)
        self.le_search.returnPressed.connect(self._on_return_pressed)
        lay.addWidget(self.le_search)

        self.list_w = QListWidget(self)
        self.list_w.itemDoubleClicked.connect(self._accept_current)
        lay.addWidget(self.list_w, 1)

        foot = QHBoxLayout()
        hint = QLabel("Tip: Shortlisted & same-position peers appear first.", self)
        hint.setObjectName("MutedLabel")
        b_cancel = QPushButton("Cancel", self)
        b_cancel.setAutoDefault(False)
        b_ok = QPushButton("Compare", self)
        b_ok.setProperty("variant", "primary")
        b_ok.setAutoDefault(True)
        b_ok.setDefault(True)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self._accept_current)
        foot.addWidget(hint)
        foot.addStretch(1)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        lay.addLayout(foot)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._populate)
        self._populate()
        self.le_search.setFocus()

    def _on_return_pressed(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._populate()
        self._accept_current()

    def done(self, r: int) -> None:
        if hasattr(self, "_timer"):
            self._timer.stop()
        super().done(r)

    def _schedule_refresh(self) -> None:
        self._timer.start()

    def _populate(self) -> None:
        q = self.le_search.text().strip()
        self.list_w.clear()
        pb_id = se.POS_BUCKET_ID.get(self._prefer_bucket, 2)
        shown: list[dict[str, Any]] = []
        if self._state is not None:
            shown = self._state.stats_search_compare(
                query=q,
                prefer_bucket=pb_id,
                shortlist_uids=self._sl,
                exclude_uid=self._exclude,
                limit=80,
            )
            if q and len(shown) < 80:
                seen_u = {int(r["uid"]) for r in shown}
                for r in self._state.search_players_for_compare(q, limit=25):
                    if len(shown) >= 80:
                        break
                    uid = int(r["uid"])
                    if uid != self._exclude and uid not in seen_u:
                        seen_u.add(uid)
                        shown.append(r)
            elif not q and self._sl:
                seen_u = {int(r["uid"]) for r in shown}
                missing_sl = [u for u in self._sl if u != self._exclude and u not in seen_u]
                if missing_sl:
                    extra_sl: list[dict[str, Any]] = []
                    for u in missing_sl[:25]:
                        br = self._state.stats_player_brief(u)
                        if br is None and hasattr(self._state, "player_attributes_detail"):
                            det = self._state.player_attributes_detail(u, use_export=False)
                            if det is not None:
                                br = {
                                    "uid": int(u),
                                    "name": str(det.get("name") or ""),
                                    "club": str(det.get("club") or ""),
                                    "age": det.get("age"),
                                    "positions": str(det.get("positions") or ""),
                                    "minutes": 0,
                                    "avg_rating": None,
                                }
                        if br is not None:
                            extra_sl.append(br)
                    if extra_sl:
                        shown = (extra_sl + shown)[:80]

        for r in shown:
            uid = int(r["uid"])
            star = "★ " if uid in self._sl else ""
            mins = int(r.get("minutes") or 0)
            mins_s = f"{mins:,} mins" if mins > 0 else "0 mins"
            avgr = r.get("avg_rating")
            avgr_s = f" · {float(avgr):.2f}" if avgr is not None else ""
            pos_s = str(r.get("positions") or r.get("primary_pos") or "—")
            age_s = str(r.get("age") if r.get("age") is not None else "—")
            club_s = str(r.get("club") or "Free Agent")
            txt = f"{star}{r.get('name', '')}  —  {club_s} · Age {age_s} · {pos_s}  ({mins_s}{avgr_s})"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, uid)
            self.list_w.addItem(it)
        if self.list_w.count() > 0:
            self.list_w.setCurrentRow(0)

    def _accept_current(self) -> None:
        it = self.list_w.currentItem()
        if it is None:
            return
        self.selected_uid = int(it.data(Qt.ItemDataRole.UserRole))
        self.accept()


class EditRadarStatsDialog(QDialog):
    def __init__(
        self,
        current_axes: list[str],
        privacy: dict[str, Any] | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Radar Statistics (5–10 Axes)")
        self.resize(470, 520)
        self._privacy = privacy or {}
        self.selected_axes: list[str] = list(current_axes)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        pre_row = QHBoxLayout()
        pre_row.setSpacing(6)
        lbl_p = QLabel("Presets:", self)
        lbl_p.setObjectName("MutedLabel")
        pre_row.addWidget(lbl_p)
        for pname, keys in (
            ("Outfield", se.DEFAULT_RADAR_OUTFIELD),
            ("Defender", se.DEFAULT_RADAR_DEFENDER),
            ("GK", se.DEFAULT_RADAR_GK),
            ("Scouting", se.DEFAULT_RADAR_SCOUTING),
        ):
            b = QPushButton(pname, self)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, ks=keys: self._apply_preset(ks))
            pre_row.addWidget(b)
        pre_row.addStretch(1)
        lay.addLayout(pre_row)

        self.list_w = QListWidget(self)
        cur_set = set(current_axes)
        for sd in se.STAT_DEFS:
            if not _stat_allowed(sd.key, self._privacy):
                continue
            it = QListWidgetItem(f"[{sd.group}]  {sd.label}")
            it.setData(Qt.ItemDataRole.UserRole, sd.key)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if sd.key in cur_set else Qt.CheckState.Unchecked)
            self.list_w.addItem(it)
        self.list_w.itemChanged.connect(self._update_count)
        lay.addWidget(self.list_w, 1)

        foot = QHBoxLayout()
        self.lbl_cnt = QLabel("", self)
        self.lbl_cnt.setObjectName("MutedLabel")
        b_cancel = QPushButton("Cancel", self)
        b_cancel.setAutoDefault(False)
        self.b_apply = QPushButton("Apply Radar", self)
        self.b_apply.setProperty("variant", "primary")
        self.b_apply.setAutoDefault(True)
        self.b_apply.setDefault(True)
        b_cancel.clicked.connect(self.reject)
        self.b_apply.clicked.connect(self._on_apply)
        foot.addWidget(self.lbl_cnt)
        foot.addStretch(1)
        foot.addWidget(b_cancel)
        foot.addWidget(self.b_apply)
        lay.addLayout(foot)
        self._update_count()

    def _checked_keys(self) -> list[str]:
        out: list[str] = []
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(str(it.data(Qt.ItemDataRole.UserRole)))
        return out

    def _apply_preset(self, keys: tuple[str, ...]) -> None:
        kset = {k for k in keys if _stat_allowed(k, self._privacy)}
        self.list_w.blockSignals(True)
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            it.setCheckState(Qt.CheckState.Checked if str(it.data(Qt.ItemDataRole.UserRole)) in kset else Qt.CheckState.Unchecked)
        self.list_w.blockSignals(False)
        self._update_count()

    def _update_count(self) -> None:
        cnt = len(self._checked_keys())
        ok = 5 <= cnt <= 10
        self.lbl_cnt.setText(f"Selected: {cnt} / 10 (choose 5–10)")
        self.b_apply.setEnabled(ok)

    def _on_apply(self) -> None:
        self.selected_axes = self._checked_keys()
        self.accept()


# ─────────────────────────────────────────────────────────────────────
# 5. FMST26 Player Stats & Dual-Player Compare Modal
# ─────────────────────────────────────────────────────────────────────
class PlayerStatsModal(QDialog):
    shortlistToggled = Signal(int, str)

    def __init__(
        self,
        *,
        state: Any,
        uid: int,
        palette: dict[str, Any],
        shortlist_uids: set[int],
        currency: str = "EUR",
        eur_rate: float = 1.18,
        privacy: dict[str, Any] | None = None,
        compare_uid: int | None = None,
        dataset: dict[str, Any] | None = None,
        season_label: str = "Current Season",
        season_key: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._palette = palette
        self._sl: set[int] = set(shortlist_uids)
        self._currency = currency
        self._eur_rate = eur_rate
        self._season_label: str = str(season_label or "Current Season")
        self._season_key: str = str(season_key or ("current" if self._season_label == "Current Season" else "archived"))
        self._omit_pressures: bool = self._season_key != "current"
        eff_priv = dict(privacy or {})
        if self._omit_pressures:
            eff_priv["_hide_pressures"] = True
        self._privacy = eff_priv

        self._uid1: int = int(uid)
        self._uid2: int | None = int(compare_uid) if compare_uid is not None else None
        # Derive initial benchmark & radar axes with ZERO redundant double stats_player_modal call!
        brief = state.stats_player_brief(self._uid1) if hasattr(state, "stats_player_brief") else None
        if brief is not None:
            pm = int(brief.get("pos_mask") or 0)
            has_ms = int(brief.get("minutes") or 0) > 0
            is_gk_hint = pm == 1
            if is_gk_hint:
                pbuk_hint = "GK"
            elif pm & se.POS_PILL_BITS["FWD"]:
                pbuk_hint = "FWD"
            elif pm & se.POS_PILL_BITS["MID"]:
                pbuk_hint = "MID"
            elif pm & se.POS_PILL_BITS["DEF"]:
                pbuk_hint = "DEF"
            else:
                pbuk_hint = "MID"
            self._rec1 = {"uid": self._uid1, "name": brief.get("name") or "Player", "has_match_stats": has_ms, "is_gk": is_gk_hint, "pos_bucket": pbuk_hint}
        else:
            # Not in StatsSoaCache => 0-minute player outside top 4,000 -> Scouting defaults directly!
            self._rec1 = {"uid": self._uid1, "name": "Player", "has_match_stats": False, "is_gk": False, "pos_bucket": "MID"}
        self._rec2: dict[str, Any] | None = None
        self._scale_mode: str = "percentile" if self._uid2 is not None else "minmax"
        self._ca_revealed: bool = False
        self._cohort_mode: str = "same_pos"  # same_pos | same_bucket | all | shortlist
        self._bench_cat: str = self._default_benchmark_category()
        self._radar_axes: list[str] = self._default_radar_axes()
        self._expanded_groups: set[str] = set()

        self.setWindowTitle(f"Player Statistics — {self._rec1.get('name', 'Player')}")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            av = screen.availableGeometry()
            # Account for Windows titlebar/frame chrome so 1080p@150% and 768p laptops NEVER clip behind taskbar!
            frame_w, frame_h = 28, 60
            min_w = min(880, max(560, av.width() - frame_w))
            min_h = min(660, max(420, av.height() - frame_h))
            init_w = min(1480, max(min_w, min(max(1160, int(av.width() * 0.78)), av.width() - frame_w)))
            init_h = min(980, max(min_h, min(max(820, int(av.height() * 0.88)), av.height() - frame_h)))
            self.setMinimumSize(min_w, min_h)
            self.resize(init_w, init_h)
            self.move(
                av.left() + max(0, (av.width() - init_w) // 2),
                av.top() + max(0, (av.height() - init_h - 38) // 2),
            )
        else:
            self.setMinimumSize(820, 600)
            self.resize(1380, 900)

        self._build_ui()
        self._rebuild_all(is_initial=True)

    def _benchmark_cat_allowed(self, cat: str) -> bool:
        keys = se.BENCHMARK_CATEGORIES.get(cat, ())
        return any(_stat_allowed(k, self._privacy) for k in keys)

    def _default_benchmark_category(self) -> str:
        if not self._rec1.get("has_match_stats"):
            return "Scouting Ability" if self._benchmark_cat_allowed("Scouting Ability") else "Overall Production"
        if self._rec1.get("is_gk"):
            return "Goalkeeping"
        b = self._rec1.get("pos_bucket", "MID")
        if b == "FWD":
            return "Attacking Actions"
        if b == "DEF":
            return "Defending & Pressing"
        return "Passing & Creation"

    def _default_radar_axes(self) -> list[str]:
        if not self._rec1.get("has_match_stats"):
            cand = se.DEFAULT_RADAR_SCOUTING
        elif self._rec1.get("is_gk"):
            cand = se.DEFAULT_RADAR_GK
        elif self._rec1.get("pos_bucket") == "DEF":
            cand = se.DEFAULT_RADAR_DEFENDER
        else:
            cand = se.DEFAULT_RADAR_OUTFIELD
        out = [k for k in cand if _stat_allowed(k, self._privacy)]
        # Keep outfield default radar a balanced 8-axis polygon when archived seasons omit pressures
        if self._omit_pressures and cand is se.DEFAULT_RADAR_OUTFIELD and len(out) == 7:
            for repl in ("interceptions_p90", "dribbles_p90", "shots_p90"):
                if _stat_allowed(repl, self._privacy) and repl not in out:
                    out.insert(1, repl)
                    break
        if len(out) < 5:
            for sd in se.STAT_DEFS:
                if _stat_allowed(sd.key, self._privacy) and sd.key not in out:
                    out.append(sd.key)
                    if len(out) >= 6:
                        break
        return out

    def _build_ui(self) -> None:
        pal = self._palette
        is_light = _is_light(pal)
        sub_fg = "#334155" if is_light else "#cbd5e1"
        sec_fg = "#475569" if is_light else "#9fb0c7"
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Top Modal Header (Optional Face Portrait(s) + 2 crisp, high-contrast rows) ──
        hdr = QFrame(self)
        hdr.setObjectName("HeaderBar")
        h_outer = QHBoxLayout(hdr)
        h_outer.setContentsMargins(18, 12, 18, 12)
        h_outer.setSpacing(14)

        self.lbl_face1 = QLabel(hdr)
        self.lbl_face1.setFixedSize(68, 68)
        self.lbl_face1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_face1.hide()
        h_outer.addWidget(self.lbl_face1, 0, Qt.AlignmentFlag.AlignVCenter)

        self.lbl_face2 = QLabel(hdr)
        self.lbl_face2.setFixedSize(68, 68)
        self.lbl_face2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_face2.hide()
        h_outer.addWidget(self.lbl_face2, 0, Qt.AlignmentFlag.AlignVCenter)

        hv = QVBoxLayout()
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(6)
        h_outer.addLayout(hv, 1)

        h_row1 = QHBoxLayout()
        h_row1.setSpacing(9)
        self.lbl_title = QLabel("", hdr)
        self.lbl_title.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_title.setStyleSheet("font-size: 21px; font-weight: 800; background: transparent;")
        self.lbl_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        acc_hex = pal.get("accent", "#60a5fa")
        self.lbl_season_badge = QLabel(self._season_label, hdr)
        self.lbl_season_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.lbl_season_badge.setStyleSheet(
            f"font-size: 11.5px; font-weight: 700; color: {acc_hex}; "
            f"background-color: rgba(88, 166, 255, 0.12); border: 1px solid rgba(88, 166, 255, 0.35); "
            f"border-radius: 5px; padding: 3px 9px;"
        )
        if self._omit_pressures:
            self.lbl_season_badge.setToolTip(
                f"Viewing {self._season_label}. FM27 archived seasons omit pressure counts."
            )

        self.btn_sl = QPushButton("☆ Shortlist", hdr)
        self.btn_sl.setAutoDefault(False)
        self.btn_sl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sl.clicked.connect(self._toggle_p1_shortlist)

        self.btn_cmp = QPushButton("+ Compare", hdr)
        self.btn_cmp.setAutoDefault(False)
        self.btn_cmp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cmp.clicked.connect(self._pick_compare_player)

        self.btn_clear_cmp = QPushButton("✕ End Compare", hdr)
        self.btn_clear_cmp.setAutoDefault(False)
        self.btn_clear_cmp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_cmp.clicked.connect(self._clear_compare)
        self.btn_clear_cmp.hide()

        btn_close = QPushButton("✕", hdr)
        btn_close.setAutoDefault(False)
        btn_close.setFixedSize(32, 32)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setStyleSheet("QPushButton { padding: 0px; font-size: 14px; }")
        btn_close.clicked.connect(self.accept)

        h_row1.addWidget(self.lbl_title, 1)
        h_row1.addWidget(self.lbl_season_badge)
        h_row1.addWidget(self.btn_sl)
        h_row1.addWidget(self.btn_cmp)
        h_row1.addWidget(self.btn_clear_cmp)
        h_row1.addWidget(btn_close)
        hv.addLayout(h_row1)

        h_row2 = QHBoxLayout()
        h_row2.setSpacing(10)
        self.lbl_sub = QLabel("", hdr)
        self.lbl_sub.setStyleSheet(f"color: {sub_fg}; font-size: 13.5px; font-weight: 500; background: transparent;")
        self.lbl_sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        lbl_cv = QLabel("COMPARE VS", hdr)
        lbl_cv.setStyleSheet(f"color: {sec_fg}; font-size: 11.5px; font-weight: 800; letter-spacing: 0.5px;")

        self.cb_cohort = QComboBox(hdr)
        self.cb_cohort.setMinimumWidth(215)
        self.cb_cohort.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        install_scrollable_combo(self.cb_cohort, max_visible=12)
        self.cb_cohort.currentIndexChanged.connect(self._on_cohort_changed)

        h_row2.addWidget(self.lbl_sub, 1)
        h_row2.addWidget(lbl_cv)
        h_row2.addWidget(self.cb_cohort)
        hv.addLayout(h_row2)
        root.addWidget(hdr)

        # ── Scrollable Body (smooth scroll, zero horizontal overflow, generous bottom padding!) ──
        self.scroll = _SpeedScrollArea(self)
        self.scroll.set_scroll_speed(115)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body_widget = QWidget(self.scroll)
        self._body_widget.setMinimumWidth(0)
        self._body_lay = QVBoxLayout(self._body_widget)
        self._body_lay.setContentsMargins(20, 14, 20, 48)
        self._body_lay.setSpacing(12)

        # Optional 0-mins info banner
        self.lbl_no_mins = QLabel("", self._body_widget)
        self.lbl_no_mins.setWordWrap(True)
        self.lbl_no_mins.setStyleSheet(
            f"background-color: rgba(96, 165, 250, 0.12); border: 1px solid rgba(96, 165, 250, 0.35); "
            f"border-radius: 7px; padding: 9px 13px; font-size: 13px; color: {pal.get('text', '#eef3fa')};"
        )
        self.lbl_no_mins.hide()
        self._body_lay.addWidget(self.lbl_no_mins)

        # ── Card 1: Position Benchmark ──
        self.bench_card = QFrame(self._body_widget)
        self.bench_card.setObjectName("Card")
        bl = QVBoxLayout(self.bench_card)
        bl.setContentsMargins(16, 13, 16, 13)
        bl.setSpacing(9)

        btop = QHBoxLayout()
        self.lbl_bench_title = QLabel("POSITION BENCHMARK", self.bench_card)
        self.lbl_bench_title.setStyleSheet(
            f"font-size: 12px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};"
        )
        self.lbl_bench_n = QLabel("", self.bench_card)
        self.lbl_bench_n.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {sub_fg};")
        btop.addWidget(self.lbl_bench_title)
        btop.addStretch(1)
        btop.addWidget(self.lbl_bench_n)
        bl.addLayout(btop)

        brow = QHBoxLayout()
        brow.setSpacing(14)

        self._no_wheel_filter = _NoWheelFilter(self)
        self.cb_bench_cat = QComboBox(self.bench_card)
        self.cb_bench_cat.setMinimumWidth(195)
        self.cb_bench_cat.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cb_bench_cat.installEventFilter(self._no_wheel_filter)
        install_scrollable_combo(self.cb_bench_cat, max_visible=12)
        for cat in se.BENCHMARK_CATEGORIES:
            if not self._benchmark_cat_allowed(cat):
                continue
            self.cb_bench_cat.addItem(cat, cat)
        idx_c = self.cb_bench_cat.findData(self._bench_cat)
        if idx_c >= 0:
            self.cb_bench_cat.setCurrentIndex(idx_c)
        self.cb_bench_cat.currentIndexChanged.connect(self._on_bench_cat_changed)

        self.lbl_bench_rank = QLabel("Top —%", self.bench_card)
        self.lbl_bench_rank.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_bench_rank.setStyleSheet("font-size: 16px; font-weight: 800;")

        self.btn_capa = QPushButton("Show CA/PA", self.bench_card)
        self.btn_capa.setAutoDefault(False)
        self.btn_capa.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_capa.clicked.connect(self._toggle_capa)

        self.lbl_val_peer = QLabel("", self.bench_card)
        self.lbl_val_peer.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_val_peer.setWordWrap(True)
        self.lbl_val_peer.setStyleSheet("font-size: 13.5px;")

        brow.addWidget(self.cb_bench_cat)
        brow.addWidget(self.lbl_bench_rank)
        brow.addStretch(1)
        brow.addWidget(self.btn_capa)
        bl.addLayout(brow)
        bl.addWidget(self.lbl_val_peer)
        self._body_lay.addWidget(self.bench_card)

        # ── Card 2: Statistics Overview (Accordions + Dynamic Expand All / Collapse All) ──
        ov_hdr_row = QHBoxLayout()
        ov_hdr_row.setContentsMargins(2, 4, 2, 0)
        ov_hdr_row.setSpacing(10)
        lbl_ov = QLabel("STATISTICS OVERVIEW", self._body_widget)
        lbl_ov.setStyleSheet(
            f"font-size: 12px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};"
        )
        self.btn_toggle_all_acc = QPushButton("Expand All", self._body_widget)
        self.btn_toggle_all_acc.setAutoDefault(False)
        self.btn_toggle_all_acc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_all_acc.setToolTip("Expand or collapse all sections (including Attributes)")
        self.btn_toggle_all_acc.clicked.connect(self._toggle_all_accordions)
        ov_hdr_row.addWidget(lbl_ov)
        ov_hdr_row.addStretch(1)
        ov_hdr_row.addWidget(self.btn_toggle_all_acc)
        self._body_lay.addLayout(ov_hdr_row)

        self.acc_container = QWidget(self._body_widget)
        self._acc_lay = QVBoxLayout(self.acc_container)
        self._acc_lay.setContentsMargins(0, 0, 0, 0)
        self._acc_lay.setSpacing(6)
        self._body_lay.addWidget(self.acc_container)

        # ── Card 3: Statistical Radar ──
        self.radar_card = QFrame(self._body_widget)
        self.radar_card.setObjectName("Card")
        rl = QVBoxLayout(self.radar_card)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.setSpacing(8)

        rtop = QHBoxLayout()
        lbl_rt = QLabel("STATISTICAL RADAR", self.radar_card)
        lbl_rt.setStyleSheet(
            f"font-size: 12px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};"
        )
        self.btn_scale = QPushButton("Scale: Min–Max", self.radar_card)
        self.btn_scale.setAutoDefault(False)
        self.btn_scale.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_scale.clicked.connect(self._toggle_radar_scale)
        self.btn_edit_axes = QPushButton("Edit Stats", self.radar_card)
        self.btn_edit_axes.setAutoDefault(False)
        self.btn_edit_axes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_axes.clicked.connect(self._edit_radar_axes)
        rtop.addWidget(lbl_rt)
        rtop.addStretch(1)
        rtop.addWidget(self.btn_scale)
        rtop.addWidget(self.btn_edit_axes)
        rl.addLayout(rtop)

        self.lbl_radar_legend = QLabel("", self.radar_card)
        self.lbl_radar_legend.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_radar_legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_radar_legend.setStyleSheet("font-size: 13.5px; background: transparent;")
        rl.addWidget(self.lbl_radar_legend)

        self.radar_widget = RadarChartWidget(self.radar_card)
        rl.addWidget(self.radar_widget)

        self.lbl_radar_sub = QLabel("", self.radar_card)
        self.lbl_radar_sub.setWordWrap(True)
        self.lbl_radar_sub.setStyleSheet(f"color: {sub_fg}; font-size: 12.5px; background: transparent;")
        self.lbl_radar_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rl.addWidget(self.lbl_radar_sub)
        self._body_lay.addWidget(self.radar_card)

        # ── Card 4: Per 90 Breakdown ──
        p90_hdr_row = QHBoxLayout()
        p90_hdr_row.setContentsMargins(2, 4, 2, 0)
        self.lbl_p90_title = QLabel("PER 90 BREAKDOWN", self._body_widget)
        self.lbl_p90_title.setStyleSheet(
            f"font-size: 12px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};"
        )
        self.lbl_p90_hint = QLabel("", self._body_widget)
        self.lbl_p90_hint.setWordWrap(True)
        self.lbl_p90_hint.setStyleSheet(f"color: {sub_fg}; font-size: 12.5px;")
        p90_hdr_row.addWidget(self.lbl_p90_title)
        p90_hdr_row.addStretch(1)
        p90_hdr_row.addWidget(self.lbl_p90_hint)
        self._body_lay.addLayout(p90_hdr_row)

        self.per90_widget = Per90BreakdownWidget(self._body_widget)
        self._body_lay.addWidget(self.per90_widget)
        self._body_lay.addSpacing(32)
        self._body_lay.addStretch(1)

        self.scroll.setWidget(self._body_widget)
        root.addWidget(self.scroll, 1)

    def _sync_cohort_combo(self) -> None:
        if self._cohort_mode == "shortlist" and not self._sl:
            self._cohort_mode = "same_pos"
        ppos = self._rec1.get("primary_pos", "MC")
        pbuk = self._rec1.get("pos_bucket", "MID")
        self.cb_cohort.blockSignals(True)
        self.cb_cohort.clear()
        self.cb_cohort.addItem(f"Same Position ({ppos})", "same_pos")
        self.cb_cohort.addItem(f"Same Group ({pbuk})", "same_bucket")
        self.cb_cohort.addItem("All Players", "all")
        if self._sl:
            self.cb_cohort.addItem(f"Shortlist ({len(self._sl)})", "shortlist")
        idx = self.cb_cohort.findData(self._cohort_mode)
        self.cb_cohort.setCurrentIndex(idx if idx >= 0 else 0)
        self.cb_cohort.blockSignals(False)

    def _cohort_label_for(self, resolved_mode: str) -> str:
        ppos = self._rec1.get("primary_pos", "MC")
        pbuk = self._rec1.get("pos_bucket", "MID")
        if resolved_mode == "same_pos":
            return f"{ppos}s"
        if resolved_mode == "same_bucket":
            return f"{pbuk}s"
        if resolved_mode == "shortlist":
            return "Shortlist"
        return "All Players"

    def _sync_header_buttons(self) -> None:
        pal = self._palette
        p1_hex = _p1_color(pal).name()
        p2_hex = _p2_color(pal).name()
        muted = pal.get("muted", "#96a4b8")
        r1 = self._rec1
        r2 = self._rec2

        season_tag = self._season_label or "Current Season"
        title_suffix = f" [{season_tag}]" if season_tag != "Current Season" else ""
        if hasattr(self, "lbl_season_badge"):
            self.lbl_season_badge.setText(season_tag)

        if r2 is not None:
            self.setWindowTitle(f"Player Statistics — {r1.get('name') or 'Player'} vs {r2.get('name') or 'Player'}{title_suffix}")
            n1_esc = html.escape(str(r1.get("name") or ""))
            n2_esc = html.escape(str(r2.get("name") or ""))
            self.lbl_title.setText(
                f"<span style='color:{p1_hex}'>{n1_esc}</span> "
                f"<span style='color:{muted}; font-weight:500; font-size:14px'>vs</span> "
                f"<span style='color:{p2_hex}'>{n2_esc}</span>"
            )
            sub1 = f"{r1.get('club') or 'Free Agent'} · Age {r1.get('age') if r1.get('age') is not None else '—'} · {r1.get('positions') or r1.get('primary_pos', '')}"
            sub2 = f"{r2.get('club') or 'Free Agent'} · Age {r2.get('age') if r2.get('age') is not None else '—'} · {r2.get('positions') or r2.get('primary_pos', '')}"
            full_sub = f"{sub1}   |   {sub2}"
            self.lbl_sub.setText(full_sub)
            self.lbl_sub.setToolTip(f"{full_sub}\nScope: {season_tag}")
            self.btn_cmp.setText("Change Compare")
            self.btn_clear_cmp.show()
        else:
            self.setWindowTitle(f"Player Statistics — {r1.get('name') or 'Player'}{title_suffix}")
            self.lbl_title.setText(html.escape(str(r1.get("name") or "Player")))
            mins = int(r1.get("minutes") or 0)
            mins_s = f" · {mins:,} mins ({int(r1.get('apps') or 0)} apps)" if mins > 0 else " · 0 mins played"
            full_sub = (
                f"{r1.get('club') or 'Free Agent'} · Age {r1.get('age') if r1.get('age') is not None else '—'} · {r1.get('positions') or r1.get('primary_pos', '')}{mins_s}"
            )
            self.lbl_sub.setText(full_sub)
            self.lbl_sub.setToolTip(f"{full_sub}\nScope: {season_tag}")
            self.btn_cmp.setText("+ Compare")
            self.btn_clear_cmp.hide()

        uid1 = int(r1.get("uid") or 0)
        in_sl = uid1 in self._sl
        self.btn_sl.setText("★ Shortlisted" if in_sl else "☆ Shortlist")
        if in_sl:
            g = _gold_color(pal).name()
            self.btn_sl.setStyleSheet(
                f"QPushButton {{ color: {g}; border: 1px solid {g}; font-weight: 700; }}"
            )
        else:
            self.btn_sl.setStyleSheet("")
        self._sync_face_portraits()

    def _apply_face_portrait(self, lbl: QLabel, uid: int, *, border_hex: str, border_px: int = 1, tooltip: str = "") -> None:
        fp: Path | None = None
        if uid > 0 and self._state is not None and hasattr(self._state, "resolve_face"):
            try:
                fp = self._state.resolve_face(int(uid))
            except Exception:
                fp = None
        if fp is not None and Path(fp).is_file():
            pm = QPixmap(str(fp))
            if not pm.isNull():
                dpr = 2
                inner = max(56, 68 - 2 * border_px - 2)
                scaled = pm.scaled(
                    inner * dpr,
                    inner * dpr,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                scaled.setDevicePixelRatio(float(dpr))
                lbl.setPixmap(scaled)
                lbl.setStyleSheet(
                    f"QLabel {{ border: {border_px}px solid {border_hex}; border-radius: 9px; "
                    f"background-color: {self._palette.get('panel2', '#070a0f')}; padding: 1px; }}"
                )
                lbl.setToolTip(tooltip)
                lbl.show()
                return
        lbl.clear()
        lbl.setToolTip("")
        lbl.hide()

    def _sync_face_portraits(self) -> None:
        pal = self._palette
        r1 = self._rec1
        r2 = self._rec2
        uid1 = int(r1.get("uid") or self._uid1 or 0)
        is_cmp = r2 is not None
        self._apply_face_portrait(
            self.lbl_face1,
            uid1,
            border_hex=_p1_color(pal).name() if is_cmp else pal.get("line", "#1f2937"),
            border_px=2 if is_cmp else 1,
            tooltip=str(r1.get("name") or ""),
        )
        if is_cmp:
            uid2 = int(r2.get("uid") or self._uid2 or 0)
            self._apply_face_portrait(
                self.lbl_face2,
                uid2,
                border_hex=_p2_color(pal).name(),
                border_px=2,
                tooltip=str(r2.get("name") or ""),
            )
        else:
            self.lbl_face2.clear()
            self.lbl_face2.setToolTip("")
            self.lbl_face2.hide()

    def done(self, result: int) -> None:
        if hasattr(self, "lbl_face1"):
            self.lbl_face1.clear()
        if hasattr(self, "lbl_face2"):
            self.lbl_face2.clear()
        super().done(result)

    def _rebuild_all(self, *, is_initial: bool = False) -> None:
        bench_keys = [k for k in se.BENCHMARK_CATEGORIES.get(self._bench_cat, ()) if _stat_allowed(k, self._privacy)]
        bench_ids = [se.STAT_ID_BY_KEY[k] for k in bench_keys if k in se.STAT_ID_BY_KEY]
        radar_ids = [se.STAT_ID_BY_KEY[k] for k in self._radar_axes if k in se.STAT_ID_BY_KEY]
        payload = self._state.stats_player_modal(
            self._uid1,
            uid2=self._uid2 or 0,
            cohort_mode=se.COHORT_MODE_ID.get(self._cohort_mode, 0),
            shortlist_uids=self._sl,
            bench_ids=bench_ids,
            radar_ids=radar_ids,
        )
        if not payload or not payload.get("player"):
            if is_initial:
                self._rec1 = {}
                self._rec2 = None
            return
        self._rec1 = payload["player"]
        self._rec2 = payload["compare"]
        if is_initial:
            # Verify initial GK/bucket hint against exact Rust player record; only re-fetch if defaults changed!
            want_cat = self._default_benchmark_category()
            want_axes = self._default_radar_axes()
            if want_cat != self._bench_cat or want_axes != self._radar_axes:
                self._bench_cat = want_cat
                self._radar_axes = want_axes
                idx_bc = self.cb_bench_cat.findData(self._bench_cat)
                if idx_bc >= 0:
                    self.cb_bench_cat.blockSignals(True)
                    self.cb_bench_cat.setCurrentIndex(idx_bc)
                    self.cb_bench_cat.blockSignals(False)
                self._rebuild_all(is_initial=False)
                return
            self.setWindowTitle(f"Player Statistics — {self._rec1.get('name', 'Player')}")

        self._sync_cohort_combo()
        self._sync_header_buttons()
        r1 = self._rec1
        r2 = self._rec2
        pal = self._palette

        season_tag = self._season_label or "Current Season"
        n1_lbl = str(r1.get("name") or "this player")
        if r2 is not None:
            n2_lbl = str(r2.get("name") or "the compared player")
            r1_ok = bool(r1.get("has_match_stats"))
            r2_ok = bool(r2.get("has_match_stats"))
            if (not r1_ok) and (not r2_ok):
                self.lbl_no_mins.setText(
                    f"No match minutes were recorded for {n1_lbl} or {n2_lbl} in {season_tag} — "
                    "showing Scouting metrics & attributes (switch Radar axes via 'Edit Stats' anytime)."
                )
                self.lbl_no_mins.show()
            elif not r1_ok:
                self.lbl_no_mins.setText(
                    f"No match minutes were recorded for {n1_lbl} in {season_tag} — "
                    "match-based radar and Per-90 metrics show '—' for them."
                )
                self.lbl_no_mins.show()
            elif not r2_ok:
                self.lbl_no_mins.setText(
                    f"No match minutes were recorded for {n2_lbl} in {season_tag} — "
                    "match-based radar and Per-90 metrics show '—' for them."
                )
                self.lbl_no_mins.show()
            else:
                self.lbl_no_mins.hide()
        elif not r1.get("has_match_stats"):
            self.lbl_no_mins.setText(
                f"No match minutes were recorded for {n1_lbl} in {season_tag} — "
                "showing Scouting metrics & attributes (switch Radar axes via 'Edit Stats' anytime)."
            )
            self.lbl_no_mins.show()
        else:
            self.lbl_no_mins.hide()

        cohort_n = int(payload.get("cohort_n") or 0)
        resolved_mode = str(payload.get("resolved_mode") or "all")
        clabel = self._cohort_label_for(resolved_mode)
        fb_tag = " (FALLBACK)" if resolved_mode != self._cohort_mode else ""

        # ── 1. Position Benchmark Card ──
        self.lbl_bench_title.setText(f"POSITION BENCHMARK  vs  {clabel.upper()}{fb_tag}")
        self.lbl_bench_n.setText(f"{cohort_n:,} peers")

        p1_bp_raw = payload.get("p1_bench_pct")
        good_hex = pal.get("good", "#3fb950")
        warn_hex = pal.get("warn", "#d29922")
        bad_hex = pal.get("bad", "#f85149")
        muted_hex = pal.get("muted", "#96a4b8")
        if p1_bp_raw is not None and math.isfinite(float(p1_bp_raw)):
            p1_top = max(1, int(round(100.0 - float(p1_bp_raw))))
            p1_top_s = f"Top {p1_top}%"
            col1 = good_hex if p1_top <= 25 else (warn_hex if p1_top <= 60 else bad_hex)
        else:
            p1_top_s = "Top —%"
            col1 = muted_hex
        if r2 is not None:
            p2_bp_raw = payload.get("p2_bench_pct")
            if p2_bp_raw is not None and math.isfinite(float(p2_bp_raw)):
                p2_top_s = f"Top {max(1, int(round(100.0 - float(p2_bp_raw))))}%"
            else:
                p2_top_s = "Top —%"
            self.lbl_bench_rank.setText(
                f"<span style='color:{_p1_color(pal).name()}'>{p1_top_s}</span> "
                f"<span style='color:{muted_hex}'>vs</span> "
                f"<span style='color:{_p2_color(pal).name()}'>{p2_top_s}</span>"
            )
        else:
            self.lbl_bench_rank.setText(f"<span style='color:{col1}'>{p1_top_s}</span>")

        # CA/PA toggle button
        hide_ca = bool(self._privacy.get("hide_ca"))
        hide_pa = bool(self._privacy.get("hide_pa"))
        hide_proj = bool(self._privacy.get("hide_proj_ca"))
        if hide_ca and hide_pa:
            self.btn_capa.setText("CA / PA Masked")
            self.btn_capa.setEnabled(False)
        elif not self._ca_revealed:
            self.btn_capa.setText("Show CA / PA")
            self.btn_capa.setEnabled(True)
        else:
            ca1 = "—" if hide_ca else str(int(round(r1["ca"])) if r1.get("ca") is not None else "—")
            pa1 = r1.get("pa")
            pa1_ok = pa1 is not None and math.isfinite(float(pa1)) and float(pa1) >= 0.0
            pa1_s = "—" if hide_pa else (str(int(round(float(pa1)))) if pa1_ok else "?")
            if r2 is not None:
                ca2 = "—" if hide_ca else str(int(round(r2["ca"])) if r2.get("ca") is not None else "—")
                pa2 = r2.get("pa")
                pa2_ok = pa2 is not None and math.isfinite(float(pa2)) and float(pa2) >= 0.0
                pa2_s = "—" if hide_pa else (str(int(round(float(pa2)))) if pa2_ok else "?")
                self.btn_capa.setText(f"CA/PA: {ca1}/{pa1_s} vs {ca2}/{pa2_s}")
            else:
                pca1 = None if hide_proj else r1.get("proj_ca")
                pca_s = f" · Proj {float(pca1):.1f}" if pca1 is not None else ""
                self.btn_capa.setText(f"CA {ca1} / PA {pa1_s}{pca_s}")

        # Value peer comparison
        val1 = r1.get("value_num")
        val1_s = se.format_stat_value("value_num", val1, currency=self._currency, eur_rate=self._eur_rate)
        p1_vp = payload.get("p1_val_pct")
        if val1 is not None and float(val1) > 0:
            if p1_vp is not None and math.isfinite(float(p1_vp)):
                vp = int(round(float(p1_vp)))
                peer_txt = f"Pricier than {vp}% of peers" if vp >= 50 else f"Cheaper than {100 - vp}% of peers"
            else:
                peer_txt = "No valued peers"
        else:
            peer_txt = "Free / Unlisted"
        muted = pal.get("muted", "#96a4b8")
        money = pal.get("money", "#79b68a")
        if r2 is not None:
            val2_s = se.format_stat_value("value_num", r2.get("value_num"), currency=self._currency, eur_rate=self._eur_rate)
            self.lbl_val_peer.setText(
                f"<span style='color:{muted}'>Value:</span> "
                f"<b style='color:{_p1_color(pal).name()}'>{val1_s}</b> "
                f"<span style='color:{muted}'>vs</span> "
                f"<b style='color:{_p2_color(pal).name()}'>{val2_s}</b>"
            )
        else:
            self.lbl_val_peer.setText(
                f"<span style='color:{muted}'>Value:</span> "
                f"<b style='color:{money}'>{val1_s}</b> "
                f"<span style='color:{muted}'>({peer_txt})</span>"
            )

        # ── 2. Statistics Overview Accordions (FM27 Attributes + Stat Groups, preserving expanded state!) ──
        for i in range(self._acc_lay.count()):
            w = self._acc_lay.itemAt(i).widget()
            if isinstance(w, (AccordionSection, AttributesAccordionSection)):
                if w.is_expanded():
                    self._expanded_groups.add(w._title)
                else:
                    self._expanded_groups.discard(w._title)
        while self._acc_lay.count():
            it = self._acc_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        self._acc_sections: list[AccordionSection | AttributesAccordionSection] = []

        # FM27 Attributes section at the top of Statistics Overview
        if hasattr(self._state, "player_attributes_detail"):
            attr_d1 = self._state.player_attributes_detail(self._uid1)
            attr_d2 = self._state.player_attributes_detail(self._uid2) if (self._uid2 and r2 is not None) else None
            if attr_d1 is not None:
                attr_sec = AttributesAccordionSection(
                    attr_d1,
                    attr_d2,
                    self._privacy,
                    pal,
                    expanded=("Attributes" in self._expanded_groups),
                    parent=self.acc_container,
                )
                attr_sec.toggled.connect(lambda exp, t="Attributes": self._on_accordion_toggled(t, exp))
                self._acc_lay.addWidget(attr_sec)
                self._acc_sections.append(attr_sec)

        show_gk_grp = bool(r1.get("is_gk") or (r2 and r2.get("is_gk")))
        groups = [g for g in se.STAT_GROUPS if (g != "Goalkeeping" or show_gk_grp)]
        for grp in groups:
            sdefs = [sd for sd in se.STATS_BY_GROUP.get(grp, []) if _stat_allowed(sd.key, self._privacy)]
            if not sdefs:
                continue
            acc_rows: list[tuple[str, str, str | None, int]] = []
            for sd in sdefs:
                raw1 = r1.get(sd.key)
                t1 = se.format_stat_value(sd.key, raw1, currency=self._currency, eur_rate=self._eur_rate)
                t2: str | None = None
                winner = 0
                if r2 is not None:
                    raw2 = r2.get(sd.key)
                    t2 = se.format_stat_value(sd.key, raw2, currency=self._currency, eur_rate=self._eur_rate)
                    if raw1 is not None and raw2 is not None:
                        try:
                            f1, f2 = float(raw1), float(raw2)
                            if not (math.isfinite(f1) and math.isfinite(f2)):
                                winner = 0
                            elif sd.fmt == "money" and (f1 <= 0.0 or f2 <= 0.0):
                                winner = 0
                            elif abs(f1 - f2) > 1e-6:
                                if sd.higher_is_better:
                                    winner = 1 if f1 > f2 else 2
                                else:
                                    winner = 1 if f1 < f2 else 2
                        except (TypeError, ValueError):
                            pass
                acc_rows.append((sd.label, t1, t2, winner))

            summary = self._accordion_summary(grp, r1, r2=r2)
            sec = AccordionSection(grp, summary, acc_rows, pal, expanded=(grp in self._expanded_groups), parent=self.acc_container)
            sec.toggled.connect(lambda exp, t=grp: self._on_accordion_toggled(t, exp))
            self._acc_lay.addWidget(sec)
            self._acc_sections.append(sec)

        self._sync_expand_all_btn()

        # ── 3. Statistical Radar (pre-computed in parallel Rust!) ──
        self.btn_scale.setText("Scale: Min–Max" if self._scale_mode == "minmax" else "Scale: Percentile")
        p1_norm: list[float | None] = []
        p2_norm: list[float | None] = []
        avg_norm: list[float | None] = []
        best_norm: list[float | None] = []
        p1_raw_s: list[str] = []
        p2_raw_s: list[str] = []
        avg_raw_s: list[str] = []
        best_raw_s: list[str] = []
        p1_pcts: list[float | None] = []
        p2_pcts: list[float | None] = []
        radar_rows = payload.get("radar_rows") or []
        use_pct = self._scale_mode == "percentile"

        for idx_k, k in enumerate(self._radar_axes):
            if idx_k < len(radar_rows):
                p1_mm, p1_pn, p1_p, p2_mm, p2_pn, p2_p, avg_mm, avg_pn, vmean, vbest = radar_rows[idx_k]
            else:
                p1_mm = p1_pn = p2_mm = p2_pn = avg_mm = avg_pn = None
                p1_p = p2_p = vmean = vbest = None
            p1_pcts.append(p1_p)
            p1_raw_s.append(se.format_stat_value(k, r1.get(k), currency=self._currency, eur_rate=self._eur_rate))
            p1_norm.append(p1_pn if use_pct else p1_mm)
            avg_norm.append(avg_pn if use_pct else avg_mm)
            best_norm.append(1.0 if vbest is not None else None)
            avg_raw_s.append(se.format_stat_value(k, vmean, currency=self._currency, eur_rate=self._eur_rate))
            best_raw_s.append(se.format_stat_value(k, vbest, currency=self._currency, eur_rate=self._eur_rate))
            if r2 is not None:
                p2_pcts.append(p2_p)
                p2_raw_s.append(se.format_stat_value(k, r2.get(k), currency=self._currency, eur_rate=self._eur_rate))
                p2_norm.append(p2_pn if use_pct else p2_mm)

        self.radar_widget.set_data(
            palette=pal,
            axes=self._radar_axes,
            p1_name=str(r1.get("name") or "Player 1"),
            p1_norm=p1_norm,
            p1_raw=p1_raw_s,
            p1_pct=p1_pcts,
            avg_norm=avg_norm,
            avg_raw=avg_raw_s,
            best_norm=best_norm,
            best_raw=best_raw_s,
            p2_name=str(r2.get("name") or "") if r2 is not None else "",
            p2_norm=p2_norm if r2 is not None else None,
            p2_raw=p2_raw_s if r2 is not None else None,
            p2_pct=p2_pcts if r2 is not None else None,
        )

        p1_hex = _p1_color(pal).name()
        p2_hex = _p2_color(pal).name()
        avg_hex = _avg_color(pal).name()
        best_hex = _best_color(pal).name()
        n1_esc = html.escape(str(r1.get("name") or ""))
        if r2 is not None:
            n2_esc = html.escape(str(r2.get("name") or ""))
            self.lbl_radar_legend.setText(
                f"<span style='color:{p1_hex}'>■</span> <b>{n1_esc}</b> &nbsp;&nbsp;&nbsp; "
                f"<span style='color:{p2_hex}'>■</span> <b>{n2_esc}</b> &nbsp;&nbsp;&nbsp; "
                f"<span style='color:{avg_hex}'>---</span> Average"
            )
        else:
            self.lbl_radar_legend.setText(
                f"<span style='color:{p1_hex}'>■</span> <b>{n1_esc}</b> &nbsp;&nbsp;&nbsp; "
                f"<span style='color:{avg_hex}'>---</span> Average &nbsp;&nbsp;&nbsp; "
                f"<span style='color:{best_hex}'>---</span> Best"
            )

        if self._scale_mode == "minmax":
            self.lbl_radar_sub.setText(
                f"Min–max normalized (0 = cohort min, 100 = cohort best among {cohort_n:,} {clabel}) · Hover vertices for exact values"
            )
        else:
            self.lbl_radar_sub.setText(
                f"Percentile rank (0–100 among {cohort_n:,} {clabel}) · Hover vertices for exact values"
            )

        # ── 4. Per 90 Breakdown 3x2 Grid ──
        if r2 is not None:
            self.lbl_p90_hint.setText(f"Top bar: {r1.get('name', '')}  ·  Bottom bar: {r2.get('name', '')}")
        else:
            self.lbl_p90_hint.setText("Values per 90 mins · Percentages show completion or action share")
        self.per90_widget.populate(
            r1,
            pal,
            rec2=r2,
            is_gk=bool(r1.get("is_gk") and (r2 is None or r2.get("is_gk"))),
            omit_pressures=self._omit_pressures,
        )
        self.per90_widget.updateGeometry()
        self._body_lay.activate()
        self._body_widget.updateGeometry()

    def _on_accordion_toggled(self, title: str, expanded: bool) -> None:
        if expanded:
            self._expanded_groups.add(title)
        else:
            self._expanded_groups.discard(title)
        self._sync_expand_all_btn()
        self._body_lay.activate()
        self._body_widget.updateGeometry()

    def _sync_expand_all_btn(self) -> None:
        secs = getattr(self, "_acc_sections", [])
        if not secs:
            self.btn_toggle_all_acc.setVisible(False)
            return
        self.btn_toggle_all_acc.setVisible(True)
        all_open = all(s.is_expanded() for s in secs)
        self.btn_toggle_all_acc.setText("Collapse All" if all_open else "Expand All")

    def _toggle_all_accordions(self) -> None:
        secs = getattr(self, "_acc_sections", [])
        if not secs:
            return
        want_open = not all(s.is_expanded() for s in secs)
        if not want_open:
            self._expanded_groups.clear()
        for s in secs:
            s.set_expanded(want_open, emit=False)
            if want_open:
                self._expanded_groups.add(s._title)
        self._sync_expand_all_btn()
        self._body_lay.activate()
        self._body_widget.updateGeometry()

    def _accordion_summary(self, grp: str, r: dict[str, Any], *, r2: dict[str, Any] | None = None) -> str:
        if r2 is not None:
            return ""
        if grp != "Scouting" and not r.get("has_match_stats"):
            return "No match minutes"
        if grp == "General":
            av = r.get("avg_rating")
            av_s = f" · {float(av):.2f} avg" if av is not None else ""
            return f"{int(r.get('minutes') or 0):,} mins · {int(r.get('apps') or 0)} apps{av_s}"
        if grp == "Attacking":
            return f"{int(r.get('goals') or 0)} G · {float(r.get('xg') or 0.0):.2f} xG · {int(r.get('assists') or 0)} A"
        if grp == "Passing":
            return f"{float(r.get('pass_pct') or 0.0):.0f}% pass · {float(r.get('prog_pass_p90') or 0.0):.2f} PrgP/90 · {float(r.get('key_pass_p90') or 0.0):.2f} KP/90"
        if grp == "Defending":
            if self._omit_pressures:
                return f"{float(r.get('tkl_comp_p90') or 0.0):.2f} Tkl/90 · {float(r.get('interceptions_p90') or 0.0):.2f} Int/90 · {float(r.get('clearances_p90') or 0.0):.2f} Clr/90"
            return f"{float(r.get('tkl_comp_p90') or 0.0):.2f} Tkl/90 · {float(r.get('interceptions_p90') or 0.0):.2f} Int/90 · {float(r.get('press_comp_p90') or 0.0):.2f} Prs/90"
        if grp == "Goalkeeping":
            return f"{int(r.get('clean_sheets') or 0)} CS · {float(r.get('save_pct') or 0.0):.0f}% Sv · {float(r.get('xg_prev_p90') or 0.0):.2f} xGP/90"
        if grp == "Physical":
            return f"{float(r.get('distance_p90') or 0.0):.2f} km/90 · {float(r.get('sprints_p90') or 0.0):.1f} Spr/90"
        if grp == "Derived":
            return f"{float(r.get('ga_p90') or 0.0):.2f} G+A/90 · {float(r.get('xg_xa_p90') or 0.0):.2f} xGI/90"
        if grp == "Scouting":
            parts: list[str] = []
            if _stat_allowed("best_ip_score", self._privacy):
                ip = r.get("best_ip_score")
                parts.append(f"IP {float(ip):.1f}" if ip is not None else "IP —")
            if _stat_allowed("best_oop_score", self._privacy):
                oop = r.get("best_oop_score")
                parts.append(f"OOP {float(oop):.1f}" if oop is not None else "OOP —")
            if not parts:
                parts.append(f"Age {r.get('age') if r.get('age') is not None else '—'}")
            return " · ".join(parts)
        return ""

    def _toggle_p1_shortlist(self) -> None:
        uid = int(self._rec1.get("uid") or 0)
        name = str(self._rec1.get("name") or "")
        if uid <= 0:
            return
        prev_mode = self._cohort_mode
        if uid in self._sl:
            self._sl.discard(uid)
        else:
            self._sl.add(uid)
        self.shortlistToggled.emit(uid, name)
        self._sync_header_buttons()
        self._sync_cohort_combo()
        if prev_mode == "shortlist":
            self._rebuild_all()

    def _pick_compare_player(self) -> None:
        dlg = ComparePickerDialog(
            self._sl,
            self._uid1,
            str(self._rec1.get("pos_bucket") or "MID"),
            self._state,
            self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_uid is not None:
                self._uid2 = int(dlg.selected_uid)
                self._scale_mode = "percentile"
                self._rebuild_all()
        finally:
            dlg.hide()
            dlg.deleteLater()

    def _clear_compare(self) -> None:
        self._uid2 = None
        self._rec2 = None
        self._scale_mode = "minmax"
        self._rebuild_all()

    def _on_cohort_changed(self) -> None:
        data = self.cb_cohort.currentData()
        if data:
            self._cohort_mode = str(data)
            self._rebuild_all()

    def _on_bench_cat_changed(self) -> None:
        data = self.cb_bench_cat.currentData()
        if data:
            self._bench_cat = str(data)
            self._rebuild_all()

    def _toggle_capa(self) -> None:
        if self._privacy.get("hide_ca") and self._privacy.get("hide_pa"):
            return
        self._ca_revealed = not self._ca_revealed
        self._rebuild_all()

    def _toggle_radar_scale(self) -> None:
        self._scale_mode = "percentile" if self._scale_mode == "minmax" else "minmax"
        self._rebuild_all()

    def _edit_radar_axes(self) -> None:
        dlg = EditRadarStatsDialog(self._radar_axes, self._privacy, self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and len(dlg.selected_axes) >= 5:
                self._radar_axes = dlg.selected_axes
                self._rebuild_all()
        finally:
            dlg.hide()
            dlg.deleteLater()


# ─────────────────────────────────────────────────────────────────────
# 6. Interactive Scatter Plot Canvas Widget (FMST26 Style)
# ─────────────────────────────────────────────────────────────────────
class ScatterPlotWidget(QWidget):
    playerStatsRequested = Signal(int)
    playerCtrlClicked = Signal(int, str)
    playerDrawerRequested = Signal(int)

    def __init__(self, state: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._state: Any = state
        self._palette: dict[str, Any] = {}
        self._buf: bytes = b""
        self._n_pts: int = 0
        self._uids: memoryview | None = None
        self._buckets: memoryview | None = None
        self._xs: memoryview | None = None
        self._ys: memoryview | None = None
        self._labels: list[tuple[int, bool, str]] = []
        self._screen_pts: list[tuple[float, float]] = []
        self._x_key: str = "goals_p90"
        self._y_key: str = "xg_p90"
        self._x_bounds: tuple[float, float] = (0.0, 1.0)
        self._y_bounds: tuple[float, float] = (0.0, 1.0)
        self._x_mean: float = 0.0
        self._y_mean: float = 0.0
        self._sl_uids: set[int] = set()
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._hover_idx: int = -1
        self._hover_brief: tuple[int, dict[str, Any] | None] = (-1, None)
        self._loan_uids: set[int] = set()
        self._loan_parent_cache: dict[int, str] = {}

    def set_state(self, state: Any) -> None:
        self._state = state
        self._loan_parent_cache.clear()

    def set_loan_uids(self, loan_uids: set[int]) -> None:
        self._loan_uids = set(loan_uids)
        self._loan_parent_cache.clear()

    def clear(self) -> None:
        self._buf = b""
        self._n_pts = 0
        self._uids = None
        self._buckets = None
        self._xs = None
        self._ys = None
        self._labels = []
        self._screen_pts = []
        self._hover_idx = -1
        self._hover_brief = (-1, None)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        hide_tooltip_now()
        self.update()

    def set_rust_buffer(
        self,
        buf: bytes,
        *,
        palette: dict[str, Any],
        x_key: str,
        y_key: str,
        shortlist_uids: set[int],
        currency: str = "EUR",
        eur_rate: float = 1.18,
    ) -> tuple[int, int]:
        self._palette = palette
        self._x_key = x_key
        self._y_key = y_key
        self._sl_uids = set(shortlist_uids)
        self._currency = currency
        self._eur_rate = eur_rate
        self._screen_pts = []
        self._hover_idx = -1
        self._hover_brief = (-1, None)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        hide_tooltip_now()

        if len(buf) < 36:
            self.clear()
            return 0, 0

        total_m, n_pts, _has_ms, _p0, _p1, _p2, bx0, bx1, by0, by1, xmean, ymean = struct.unpack_from(
            "<IIBBBB6f", buf, 0
        )
        need = 36 + n_pts * 13
        if len(buf) < need:
            self.clear()
            return 0, 0
        off = 36
        mv = memoryview(buf)
        uids_mv = mv[off : off + n_pts * 4].cast("I")
        off += n_pts * 4
        buckets_mv = mv[off : off + n_pts]
        off += n_pts
        xs_mv = mv[off : off + n_pts * 4].cast("f")
        off += n_pts * 4
        ys_mv = mv[off : off + n_pts * 4].cast("f")
        off += n_pts * 4

        n_labels = struct.unpack_from("<I", buf, off)[0] if off + 4 <= len(buf) else 0
        off += 4
        labels: list[tuple[int, bool, str]] = []
        lbl_hdr = struct.Struct("<IBH").unpack_from
        for _ in range(n_labels):
            if off + 7 > len(buf):
                break
            pi, is_sl, nl = lbl_hdr(buf, off)
            off += 7
            nm = buf[off : off + nl].decode("utf-8", errors="replace")
            off += nl
            labels.append((int(pi), bool(is_sl), nm))

        self._buf = buf
        self._n_pts = int(n_pts)
        self._uids = uids_mv
        self._buckets = buckets_mv
        self._xs = xs_mv
        self._ys = ys_mv
        self._labels = labels
        self._x_bounds = (float(bx0), float(bx1))
        self._y_bounds = (float(by0), float(by1))
        self._x_mean = float(xmean)
        self._y_mean = float(ymean)
        self.update()
        return int(n_pts), int(total_m)

    def update_shortlist(self, shortlist_uids: set[int]) -> None:
        self._sl_uids = set(shortlist_uids)
        self.update()

    def update_visual_context(self, *, palette: dict[str, Any], currency: str, eur_rate: float) -> None:
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self.update()

    def _scaled_font(self, delta_pt: int, *, min_px: int = 10, bold: bool = False) -> QFont:
        f = QFont(self.font())
        px = f.pixelSize()
        if px > 0:
            f.setPixelSize(max(min_px, px + delta_pt))
        else:
            pt = f.pointSize()
            f.setPointSize(max(8, (pt if pt > 0 else 10) + delta_pt))
        if bold:
            f.setBold(True)
        return f

    def _plot_rect(self) -> QRectF:
        f_tick = self._scaled_font(-2, min_px=10)
        fm = QFontMetrics(f_tick)
        y0, y1 = self._y_bounds
        max_yw = 36
        if math.isfinite(y0) and math.isfinite(y1):
            for k in range(6):
                yv = y0 + (k / 5.0) * (y1 - y0)
                max_yw = max(max_yw, fm.horizontalAdvance(self._fmt_tick(self._y_key, yv, self._y_bounds)))
        left_m = max(72.0, min(148.0, 34.0 + float(max_yw) + 10.0))
        return QRectF(left_m, 34.0, max(120.0, self.width() - left_m - 28.0), max(120.0, self.height() - 84.0))

    def _to_screen(self, rect: QRectF, fx: float, fy: float) -> tuple[float, float]:
        x0, x1 = self._x_bounds
        y0, y1 = self._y_bounds
        tx = (fx - x0) / max(1e-9, x1 - x0)
        ty = (fy - y0) / max(1e-9, y1 - y0)
        return rect.left() + tx * rect.width(), rect.bottom() - ty * rect.height()

    def _hit_test(self, pos: QPointF) -> int:
        if not self._screen_pts or self._uids is None:
            return -1
        best_i = -1
        best_d2 = 13.0 * 13.0
        px, py = pos.x(), pos.y()
        uids = self._uids
        n_uids = len(uids)
        sl = self._sl_uids
        for priority_sl in (True, False):
            for i, (sx, sy) in enumerate(self._screen_pts):
                if i >= n_uids:
                    break
                is_sl = int(uids[i]) in sl
                if is_sl != priority_sl:
                    continue
                d2 = (sx - px) ** 2 + (sy - py) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best_i = i
            if best_i >= 0:
                return best_i
        return -1

    def _brief_for_uid(self, uid: int) -> dict[str, Any]:
        if self._hover_brief[0] == uid and self._hover_brief[1] is not None:
            return self._hover_brief[1]
        info = self._state.stats_player_brief(uid) if self._state is not None else None
        if info is None:
            info = {"uid": uid, "name": f"Player {uid}", "club": "", "age": None, "positions": "", "minutes": 0}
        self._hover_brief = (uid, info)
        return info

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        idx = self._hit_test(event.position())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
        if idx >= 0 and self._uids is not None and self._xs is not None and self._ys is not None:
            uid = int(self._uids[idx])
            fx = float(self._xs[idx])
            fy = float(self._ys[idx])
            r = self._brief_for_uid(uid)
            sd_x = se.STAT_BY_KEY.get(self._x_key)
            sd_y = se.STAT_BY_KEY.get(self._y_key)
            xl = sd_x.label if sd_x else self._x_key
            yl = sd_y.label if sd_y else self._y_key
            xv_s = se.format_stat_value(self._x_key, fx, currency=self._currency, eur_rate=self._eur_rate)
            yv_s = se.format_stat_value(self._y_key, fy, currency=self._currency, eur_rate=self._eur_rate)
            gold_hex = _gold_color(self._palette).name()
            sl_badge = f" <span style='color:{gold_hex}'>★ Shortlisted</span>" if uid in self._sl_uids else ""
            loan_fg_hex = loan_badge_colors(self._palette)[0].name()
            loan_badge = ""
            if uid in self._loan_uids:
                lp = self._loan_parent_cache.get(uid)
                if lp is None:
                    lp = ""
                    if self._state is not None and hasattr(self._state, "loan_parent_club_for_uid"):
                        try:
                            lp = str(self._state.loan_parent_club_for_uid(uid) or "").strip()
                        except Exception:
                            lp = ""
                    self._loan_parent_cache[uid] = lp
                loan_lbl = f"On loan from {html.escape(lp)}" if lp else "On Loan"
                loan_badge = f" <span style='color:{loan_fg_hex}; font-weight:700;'>[{loan_lbl}]</span>"
            age_s = r.get("age") if r.get("age") is not None else "—"
            tip = (
                f"<b>{html.escape(str(r.get('name', '')))}</b>{loan_badge}{sl_badge}<br>"
                f"{html.escape(str(r.get('club') or 'Free Agent'))} · Age {age_s} · {html.escape(str(r.get('positions') or '—'))}<br>"
                f"{html.escape(xl)}: <b>{html.escape(xv_s)}</b><br>"
                f"{html.escape(yl)}: <b>{html.escape(yv_s)}</b><br>"
                f"Minutes: {int(r.get('minutes') or 0):,}"
            )
            QToolTip.showText(event.globalPosition().toPoint() + QPoint(14, 14), tip, self)
        else:
            hide_tooltip_now()

    def leaveEvent(self, event: QEvent) -> None:
        hide_tooltip_if_left(self)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        idx = self._hit_test(event.position())
        if idx < 0 or self._uids is None:
            super().mousePressEvent(event)
            return
        uid = int(self._uids[idx])
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                nm = str(self._brief_for_uid(uid).get("name") or "")
                self.playerCtrlClicked.emit(uid, nm)
            else:
                self.playerStatsRequested.emit(uid)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.playerDrawerRequested.emit(uid)
            event.accept()
            return
        super().mousePressEvent(event)

    def _fmt_tick(self, key: str, val: float, bounds: tuple[float, float] | None = None) -> str:
        if not math.isfinite(val):
            return "—"
        sd = se.STAT_BY_KEY.get(key)
        if sd and sd.fmt == "money":
            return se.format_stat_value(key, val, currency=self._currency, eur_rate=self._eur_rate)
        if sd and sd.fmt == "pct":
            return f"{val:.0f}%"
        b = bounds if bounds is not None else self._x_bounds
        span = abs(b[1] - b[0]) if (math.isfinite(b[0]) and math.isfinite(b[1])) else 0.0
        if sd and sd.fmt in ("int", "ca") and span >= 5:
            return f"{int(round(val)):,}"
        if abs(val) >= 100:
            return f"{val:.0f}"
        if abs(val) >= 10:
            return f"{val:.1f}"
        return f"{val:.2f}"

    def paintEvent(self, _event: Any) -> None:
        pal = self._palette
        is_light = _is_light(pal)
        rect = self._plot_rect()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        canvas_bg = QColor("#ffffff" if is_light else pal.get("panel2", "#070a0f"))
        border_col = QColor(pal.get("line", "#1f2937"))
        grid_col = QColor("#e2e8f0" if is_light else "#16202e")
        muted_col = QColor(pal.get("muted", "#96a4b8"))
        strong_col = QColor(pal.get("text_strong", "#ffffff"))

        # ── Top Legend Row ──
        f_leg = self._scaled_font(-1, min_px=11)
        p.setFont(f_leg)
        fm_l = QFontMetrics(f_leg)
        lx = rect.left()
        ly = 16.0
        for bucket in ("GK", "DEF", "MID", "FWD"):
            col = QColor(POS_BUCKET_COLORS[bucket])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(lx + 4, ly), 4.0, 4.0)
            p.setPen(muted_col)
            p.drawText(QPointF(lx + 12, ly + fm_l.ascent() * 0.35), bucket)
            lx += 18 + fm_l.horizontalAdvance(bucket) + 12

        gold = _gold_color(pal)
        d_cx, d_cy = lx + 5, ly
        diam = QPolygonF([
            QPointF(d_cx, d_cy - 5), QPointF(d_cx + 5, d_cy),
            QPointF(d_cx, d_cy + 5), QPointF(d_cx - 5, d_cy),
        ])
        p.setPen(QPen(QColor("#0b0e14" if not is_light else "#78350f"), 1.0))
        p.setBrush(gold)
        p.drawPolygon(diam)
        p.setPen(muted_col)
        p.drawText(QPointF(d_cx + 10, ly + fm_l.ascent() * 0.35), "Shortlisted")

        hint_txt = "Click: Player Stats · Ctrl+Click: Shortlist · Right-click: Side Panel"
        hw = fm_l.horizontalAdvance(hint_txt)
        if rect.right() - (d_cx + 95) > hw:
            p.setPen(muted_col)
            p.drawText(QPointF(rect.right() - hw, ly + fm_l.ascent() * 0.35), hint_txt)

        # ── Plot Box ──
        p.setPen(QPen(border_col, 1.0))
        p.setBrush(canvas_bg)
        p.drawRoundedRect(rect, 6.0, 6.0)

        if self._n_pts <= 0 or self._xs is None or self._ys is None or self._uids is None or self._buckets is None:
            self._screen_pts = []
            p.setPen(muted_col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "No players match the current Statistics filters.")
            p.end()
            return

        # ── Gridlines & Axis Ticks (5 steps) ──
        f_tick = self._scaled_font(-2, min_px=10)
        p.setFont(f_tick)
        x0, x1 = self._x_bounds
        y0, y1 = self._y_bounds
        if not (math.isfinite(x0) and math.isfinite(x1) and math.isfinite(y0) and math.isfinite(y1)):
            self._screen_pts = []
            p.setPen(muted_col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Invalid axis bounds.")
            p.end()
            return
        for k in range(6):
            t = k / 5.0
            gx = rect.left() + t * rect.width()
            if 0 < k < 5:
                p.setPen(QPen(grid_col, 0.85))
                p.drawLine(QPointF(gx, rect.top() + 1), QPointF(gx, rect.bottom() - 1))
            xv = x0 + t * (x1 - x0)
            p.setPen(muted_col)
            xt = self._fmt_tick(self._x_key, xv, self._x_bounds)
            if k == 0:
                p.drawText(QRectF(rect.left(), rect.bottom() + 4, 86, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, xt)
            elif k == 5:
                p.drawText(QRectF(rect.right() - 86, rect.bottom() + 4, 86, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, xt)
            else:
                p.drawText(QRectF(gx - 42, rect.bottom() + 4, 84, 16), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, xt)
            gy = rect.bottom() - t * rect.height()
            if 0 < k < 5:
                p.setPen(QPen(grid_col, 0.85))
                p.drawLine(QPointF(rect.left() + 1, gy), QPointF(rect.right() - 1, gy))
            yv = y0 + t * (y1 - y0)
            p.setPen(muted_col)
            p.drawText(
                QRectF(26.0, gy - 8, max(16.0, rect.left() - 32.0), 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                self._fmt_tick(self._y_key, yv, self._y_bounds),
            )

        # ── Axis Titles ──
        sd_x = se.STAT_BY_KEY.get(self._x_key)
        sd_y = se.STAT_BY_KEY.get(self._y_key)
        f_ax = self._scaled_font(-1, min_px=11, bold=True)
        p.setFont(f_ax)
        p.setPen(strong_col)
        p.drawText(
            QRectF(rect.left(), rect.bottom() + 23, rect.width(), 20),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            sd_x.label if sd_x else self._x_key,
        )
        p.save()
        p.translate(16.0, rect.center().y())
        p.rotate(-90.0)
        p.drawText(
            QRectF(-rect.height() * 0.5, -10.0, rect.height(), 20.0),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            sd_y.label if sd_y else self._y_key,
        )
        p.restore()

        # Clip interior for crosshairs, dots, labels
        p.save()
        p.setClipRect(rect.adjusted(1, 1, -1, -1))

        # ── Mean Crosshairs (dashed) ──
        mx, my = self._to_screen(rect, self._x_mean, self._y_mean)
        mean_pen = QPen(QColor("#64748b" if is_light else "#475569"), 1.1, Qt.PenStyle.DashLine)
        p.setPen(mean_pen)
        p.drawLine(QPointF(mx, rect.top()), QPointF(mx, rect.bottom()))
        p.drawLine(QPointF(rect.left(), my), QPointF(rect.right(), my))

        p.setFont(f_tick)
        p.setPen(muted_col)
        p.drawText(QPointF(min(rect.right() - 78, mx + 4), rect.top() + 14), f"Avg {self._fmt_tick(self._x_key, self._x_mean, self._x_bounds)}")
        p.drawText(QPointF(rect.left() + 6, max(rect.top() + 14, my - 5)), f"Avg {self._fmt_tick(self._y_key, self._y_mean, self._y_bounds)}")

        # ── Precompute screen points & paint regular dots directly from flat memoryviews ──
        n_pts = self._n_pts
        xs = self._xs
        ys = self._ys
        uids = self._uids
        buckets = self._buckets
        sl = self._sl_uids
        r_left, r_w = rect.left(), rect.width()
        r_bot, r_h = rect.bottom(), rect.height()
        inv_x = 1.0 / max(1e-9, x1 - x0)
        inv_y = 1.0 / max(1e-9, y1 - y0)

        brush_by_id = []
        for bk in ("GK", "DEF", "MID", "FWD"):
            c = QColor(POS_BUCKET_COLORS[bk])
            c.setAlpha(180 if not is_light else 195)
            brush_by_id.append(QBrush(c))

        spts: list[tuple[float, float]] = [(0.0, 0.0)] * n_pts
        sl_indices: list[int] = []
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n_pts):
            xv_i = xs[i]
            yv_i = ys[i]
            if not (math.isfinite(xv_i) and math.isfinite(yv_i)):
                spts[i] = (-1e6, -1e6)
                continue
            sx = r_left + ((xv_i - x0) * inv_x) * r_w
            sy = r_bot - ((yv_i - y0) * inv_y) * r_h
            spts[i] = (sx, sy)
            if int(uids[i]) in sl:
                sl_indices.append(i)
                continue
            b_id = buckets[i]
            p.setBrush(brush_by_id[b_id if b_id < 4 else 2])
            p.drawEllipse(QPointF(sx, sy), 3.4, 3.4)
        self._screen_pts = spts

        # ── Paint Shortlisted Gold Diamonds on top ──
        stroke_sl = QPen(QColor("#090c11" if not is_light else "#78350f"), 1.4)
        p.setPen(stroke_sl)
        p.setBrush(gold)
        for i in sl_indices:
            sx, sy = spts[i]
            d = QPolygonF([
                QPointF(sx, sy - 6.0), QPointF(sx + 6.0, sy),
                QPointF(sx, sy + 6.0), QPointF(sx - 6.0, sy),
            ])
            p.drawPolygon(d)

        # ── Smart non-overlapping outlier + shortlisted player labels (pre-ranked by Rust!) ──
        f_pt = QFont(self.font())
        base_px = f_pt.pixelSize()
        if base_px > 0:
            f_pt.setPixelSize(max(13, base_px))
        else:
            f_pt.setPointSize(max(10, f_pt.pointSize()))
        f_pt.setBold(True)
        p.setFont(f_pt)
        fm_p = QFontMetrics(f_pt)
        placed_rects: list[QRectF] = []
        for pi, is_sl_lbl, raw_nm in self._labels:
            if len(placed_rects) >= 16 or pi >= n_pts:
                break
            sx, sy = spts[pi]
            nm = raw_nm
            if len(nm) > 18 and " " in nm:
                parts = nm.split()
                nm = f"{parts[0][0]}. {' '.join(parts[1:])}"
            tw = fm_p.horizontalAdvance(nm) + 12
            th = fm_p.height() + 4
            chosen: QRectF | None = None
            for ox, oy in ((8, -th * 0.5), (-tw - 8, -th * 0.5), (-tw * 0.5, -th - 7)):
                cand = QRectF(sx + ox, sy + oy, tw, th)
                if not rect.adjusted(4, 16, -4, -4).contains(cand):
                    continue
                if any(cand.intersects(pr) for pr in placed_rects):
                    continue
                chosen = cand
                break
            if chosen is not None:
                placed_rects.append(chosen)
                is_sl = int(uids[pi]) in sl
                pill_bg = QColor("#141b26" if not is_light else "#f8fafc")
                pill_bg.setAlpha(210)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pill_bg)
                p.drawRoundedRect(chosen, 4.0, 4.0)
                p.setPen(gold if is_sl else strong_col)
                p.drawText(chosen, Qt.AlignmentFlag.AlignCenter, nm)

        # ── Hovered Player Highlight ──
        if 0 <= self._hover_idx < len(spts):
            sx, sy = spts[self._hover_idx]
            p.setPen(QPen(QColor("#ffffff" if not is_light else "#0f172a"), 2.0))
            p.setBrush(_p1_color(pal))
            p.drawEllipse(QPointF(sx, sy), 6.5, 6.5)

        p.restore()
        p.end()


# ─────────────────────────────────────────────────────────────────────
# 7. Zero-Dict Memoryview Virtualized Statistics Table Model (Rust-backed)
# ─────────────────────────────────────────────────────────────────────
def _unpack_stats_table_buf(buf: bytes) -> tuple[Any, ...] | None:
    """Validate and zero-copy unpack a Rust stats_query_table binary buffer."""
    if len(buf) < 16:
        return None
    try:
        total_m, n_m, n_cols = struct.unpack_from("<III", buf, 0)
        off = 16
        mv = memoryview(buf)
        need_base = off + n_m * (7 + n_cols * 5) + (n_m + 1) * 4 + 4
        if len(buf) < need_base:
            return None
        uids_mv = mv[off : off + n_m * 4].cast("I"); off += n_m * 4
        ages_mv = mv[off : off + n_m]; off += n_m
        pos_mv = mv[off : off + n_m * 2].cast("H"); off += n_m * 2
        vals_mv = mv[off : off + n_m * n_cols * 4].cast("f"); off += n_m * n_cols * 4
        pcts_mv = mv[off : off + n_m * n_cols]; off += n_m * n_cols
        name_offs_mv = mv[off : off + (n_m + 1) * 4].cast("I"); off += (n_m + 1) * 4
        name_len = struct.unpack_from("<I", buf, off)[0]; off += 4
        if off + name_len + (n_m + 1) * 4 + 4 > len(buf):
            return None
        names_mv = mv[off : off + name_len]; off += name_len
        club_offs_mv = mv[off : off + (n_m + 1) * 4].cast("I"); off += (n_m + 1) * 4
        club_len = struct.unpack_from("<I", buf, off)[0]; off += 4
        if off + club_len > len(buf):
            return None
        clubs_mv = mv[off : off + club_len]
        return (
            total_m, n_m, n_cols, uids_mv, ages_mv, pos_mv,
            vals_mv, pcts_mv, name_offs_mv, names_mv, club_offs_mv, clubs_mv,
        )
    except Exception:
        return None


_POS_PRIMARY_ORDER_BITS: tuple[int, ...] = (13, 11, 12, 10, 7, 6, 9, 8, 5, 4, 3, 2, 1, 0)


def _primary_pos_from_mask(pm: int) -> int:
    """Resolve primary tactical position bit (0=GK .. 13=ST, 7=MC fallback) matching Rust StatsSoaCache."""
    if pm <= 0:
        return 7
    if pm == 1:
        return 0
    for bit in _POS_PRIMARY_ORDER_BITS:
        if pm & (1 << bit):
            return bit
    return 7


def _compute_stats_row_order(
    parsed: tuple[Any, ...],
    sort_specs: list[tuple[int, bool]],
    *,
    percentiles: bool,
) -> list[int] | None:
    """Compute a stable hierarchical multi-sort row permutation for a Rust stats table buffer.

    Returns None when single-column sorting is already satisfied by Rust; otherwise returns
    a list mapping visual row -> raw buffer row with missing/NaN values always sunk last.
    """
    if len(sort_specs) <= 1:
        return None
    (
        _tm, n_m, n_cols, _uids_mv, ages_mv, pos_mv,
        vals_mv, pcts_mv, name_offs_mv, names_mv, club_offs_mv, clubs_mv,
    ) = parsed
    n_rows = int(n_m)
    if n_rows <= 1:
        return None
    order = list(range(n_rows))
    for col_idx, desc in reversed(sort_specs):
        present: list[tuple[Any, int]] = []
        missing: list[int] = []
        if col_idx == 0:
            for rr in order:
                s = int(name_offs_mv[rr])
                e = int(name_offs_mv[rr + 1])
                txt = bytes(names_mv[s:e]).decode("utf-8", errors="replace").strip().casefold()
                if txt:
                    present.append((txt, rr))
                else:
                    missing.append(rr)
        elif col_idx == 1:
            for rr in order:
                s = int(club_offs_mv[rr])
                e = int(club_offs_mv[rr + 1])
                txt = bytes(clubs_mv[s:e]).decode("utf-8", errors="replace").strip().casefold()
                if txt:
                    present.append((txt, rr))
                else:
                    missing.append(rr)
        elif col_idx == 2:
            for rr in order:
                ag = int(ages_mv[rr])
                if ag == 0xFF:
                    missing.append(rr)
                else:
                    present.append((ag, rr))
        elif col_idx == 3:
            for rr in order:
                present.append((_primary_pos_from_mask(int(pos_mv[rr])), rr))
        else:
            si = col_idx - 4
            if not (0 <= si < n_cols):
                continue
            if percentiles:
                for rr in order:
                    pb = int(pcts_mv[rr * n_cols + si])
                    if pb == 255:
                        missing.append(rr)
                    else:
                        present.append((pb, rr))
            else:
                for rr in order:
                    fv = float(vals_mv[rr * n_cols + si])
                    if math.isfinite(fv):
                        present.append((fv, rr))
                    else:
                        missing.append(rr)
        present.sort(key=lambda it: it[0], reverse=bool(desc))
        order = [rr for _, rr in present] + missing
    return order


def _load_stats_col_prefs() -> dict[str, list[str]]:
    qs = QSettings(_STATS_QSETTINGS_ORG, _STATS_QSETTINGS_APP)
    raw = qs.value(_STATS_COLS_PREF_KEY, "")
    out: dict[str, list[str]] = {}
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for cat, cols in parsed.items():
                    if str(cat) in se.TABLE_PRESET_COLS and isinstance(cols, list):
                        clean = list(dict.fromkeys(str(k) for k in cols if str(k) in se.STAT_BY_KEY))
                        if clean and tuple(clean) != tuple(se.TABLE_PRESET_COLS.get(str(cat), ())):
                            out[str(cat)] = clean
        except Exception:
            pass
    return out


def _save_stats_col_prefs(custom_map: dict[str, list[str]]) -> None:
    qs = QSettings(_STATS_QSETTINGS_ORG, _STATS_QSETTINGS_APP)
    clean_out: dict[str, list[str]] = {}
    for cat, cols in custom_map.items():
        if cat in se.TABLE_PRESET_COLS and isinstance(cols, list):
            clean = list(dict.fromkeys(str(k) for k in cols if str(k) in se.STAT_BY_KEY))
            if clean and tuple(clean) != tuple(se.TABLE_PRESET_COLS.get(cat, ())):
                clean_out[cat] = clean
    qs.setValue(_STATS_COLS_PREF_KEY, json.dumps(clean_out, separators=(",", ":")))
    qs.sync()


class _StatsTableModel(QAbstractTableModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buf: bytes = b""
        self._n_rows: int = 0
        self._n_cols: int = 0
        self._uids: memoryview | None = None
        self._ages: memoryview | None = None
        self._pos_masks: memoryview | None = None
        self._vals: memoryview | None = None
        self._pcts: memoryview | None = None
        self._name_offs: memoryview | None = None
        self._names_buf: memoryview | None = None
        self._club_offs: memoryview | None = None
        self._clubs_buf: memoryview | None = None
        self._row_order: list[int] | None = None

        self._stat_keys: list[str] = list(se.TABLE_PRESET_COLS["Attacking"])
        self._heatmap: bool = False
        self._percentiles: bool = False
        self._sl_uids: set[int] = set()
        self._loan_uids: set[int] = set()
        self._loan_parent_lookup: Any = None
        self._loan_parent_cache: dict[int, str] = {}
        self._palette: dict[str, Any] = {}
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._sort_col: int = 5
        self._sort_desc: bool = True
        self._sort_specs: list[tuple[int, bool]] = [(5, True)]
        self._club_colors_by_name: dict[str, tuple[int, int]] = {}

    def _raw_row(self, row: int) -> int:
        if self._row_order is not None and 0 <= row < len(self._row_order):
            return self._row_order[row]
        return row

    def set_club_colors(self, by_name: dict[str, tuple[int, int]] | None) -> None:
        self._club_colors_by_name = dict(by_name or {})
        if self._n_rows > 0:
            self.dataChanged.emit(self.index(0, 1), self.index(self._n_rows - 1, 1))

    def set_loan_uids(self, loan_uids: set[int]) -> None:
        self._loan_uids = set(loan_uids)
        self._loan_parent_cache.clear()
        if self._n_rows > 0:
            self.dataChanged.emit(self.index(0, 0), self.index(self._n_rows - 1, 0))

    def set_loan_parent_lookup(self, lookup_fn: Any) -> None:
        self._loan_parent_lookup = lookup_fn
        self._loan_parent_cache.clear()

    def loan_parent_club_for_uid(self, uid: int) -> str:
        if uid not in self._loan_uids:
            return ""
        cached = self._loan_parent_cache.get(uid)
        if cached is not None:
            return cached
        lp = ""
        if callable(self._loan_parent_lookup):
            try:
                lp = str(self._loan_parent_lookup(uid) or "").strip()
            except Exception:
                lp = ""
        self._loan_parent_cache[uid] = lp
        return lp

    def loan_tooltip_html(self, row: int) -> str:
        if not (0 <= row < self._n_rows) or self._uids is None:
            return ""
        uid = self.row_uid(row)
        if uid not in self._loan_uids:
            return ""
        lp = self.loan_parent_club_for_uid(uid)
        return format_loan_tooltip_html(self.row_name(row), lp, self._palette)

    def clear(self) -> None:
        self.beginResetModel()
        self._buf = b""
        self._n_rows = 0
        self._n_cols = 0
        self._uids = None
        self._ages = None
        self._pos_masks = None
        self._vals = None
        self._pcts = None
        self._name_offs = None
        self._names_buf = None
        self._club_offs = None
        self._clubs_buf = None
        self._row_order = None
        self._club_colors_by_name = {}
        self._loan_parent_cache.clear()
        self.endResetModel()

    def set_rust_buffer(
        self,
        buf: bytes,
        *,
        stat_keys: list[str],
        heatmap: bool,
        percentiles: bool,
        shortlist_uids: set[int],
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        sort_col: int,
        sort_desc: bool,
        sort_specs: list[tuple[int, bool]] | None = None,
    ) -> tuple[int, int]:
        # Parse & validate buffer BEFORE beginResetModel so a bad/truncated buffer can never wedge Qt's model state!
        parsed = _unpack_stats_table_buf(buf)
        eff_specs = list(sort_specs) if sort_specs else [(sort_col, sort_desc)]
        row_order = _compute_stats_row_order(parsed, eff_specs, percentiles=percentiles) if parsed is not None else None

        self.beginResetModel()
        try:
            self._stat_keys = list(stat_keys)
            self._heatmap = heatmap
            self._percentiles = percentiles
            self._sl_uids = set(shortlist_uids)
            self._palette = palette
            self._currency = currency
            self._eur_rate = eur_rate
            self._sort_specs = eff_specs
            self._sort_col = eff_specs[0][0] if eff_specs else sort_col
            self._sort_desc = eff_specs[0][1] if eff_specs else sort_desc
            self._row_order = row_order

            if parsed is None:
                self._buf = b""
                self._n_rows = 0
                self._n_cols = 0
                self._uids = self._ages = self._pos_masks = self._vals = self._pcts = None
                self._name_offs = self._names_buf = self._club_offs = self._clubs_buf = None
                self._row_order = None
                return 0, 0

            (
                total_m, n_m, n_cols, uids_mv, ages_mv, pos_mv,
                vals_mv, pcts_mv, name_offs_mv, names_mv, club_offs_mv, clubs_mv,
            ) = parsed
            self._buf = buf
            self._n_rows = int(n_m)
            self._n_cols = int(n_cols)
            self._uids = uids_mv
            self._ages = ages_mv
            self._pos_masks = pos_mv
            self._vals = vals_mv
            self._pcts = pcts_mv
            self._name_offs = name_offs_mv
            self._names_buf = names_mv
            self._club_offs = club_offs_mv
            self._clubs_buf = clubs_mv
            return int(n_m), int(total_m)
        finally:
            self.endResetModel()

    def set_display_flags(self, *, heatmap: bool, percentiles: bool) -> None:
        self._heatmap = heatmap
        self._percentiles = percentiles
        if self._n_rows > 0:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self._n_rows - 1, self.columnCount() - 1),
            )

    def set_visual_context(self, *, palette: dict[str, Any], currency: str, eur_rate: float) -> None:
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        if self.columnCount() > 0:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.columnCount() - 1)
        if self._n_rows > 0 and self.columnCount() > 0:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self._n_rows - 1, self.columnCount() - 1),
            )

    def update_shortlist(self, shortlist_uids: set[int]) -> None:
        self._sl_uids = set(shortlist_uids)
        if self._n_rows > 0:
            self.dataChanged.emit(self.index(0, 0), self.index(self._n_rows - 1, 0))

    def row_uid(self, row: int) -> int:
        if 0 <= row < self._n_rows and self._uids is not None:
            return int(self._uids[self._raw_row(row)])
        return 0

    def row_name(self, row: int) -> str:
        if 0 <= row < self._n_rows and self._name_offs is not None and self._names_buf is not None:
            rr = self._raw_row(row)
            s = int(self._name_offs[rr])
            e = int(self._name_offs[rr + 1])
            return bytes(self._names_buf[s:e]).decode("utf-8", errors="replace")
        return ""

    def row_club(self, row: int) -> str:
        if 0 <= row < self._n_rows and self._club_offs is not None and self._clubs_buf is not None:
            rr = self._raw_row(row)
            s = int(self._club_offs[rr])
            e = int(self._club_offs[rr + 1])
            return bytes(self._clubs_buf[s:e]).decode("utf-8", errors="replace") or "Free Agent"
        return "Free Agent"

    def row_age(self, row: int) -> int | None:
        if 0 <= row < self._n_rows and self._ages is not None:
            a = int(self._ages[self._raw_row(row)])
            return None if a == 0xFF else a
        return None

    def row_positions(self, row: int) -> str:
        if 0 <= row < self._n_rows and self._pos_masks is not None:
            return decode_pos_mask(int(self._pos_masks[self._raw_row(row)])) or "—"
        return "—"

    def row_stat_val(self, row: int, stat_idx: int) -> float | None:
        if 0 <= row < self._n_rows and 0 <= stat_idx < self._n_cols and self._vals is not None:
            v = float(self._vals[self._raw_row(row) * self._n_cols + stat_idx])
            return None if math.isnan(v) else v
        return None

    def rowCount(self, _parent: QModelIndex = QModelIndex()) -> int:
        return 0 if _parent.isValid() else self._n_rows

    def columnCount(self, _parent: QModelIndex = QModelIndex()) -> int:
        return 0 if _parent.isValid() else (4 + len(self._stat_keys))

    def _sort_indicator_for_section(self, section: int) -> str:
        for idx_s, (sc, sdesc) in enumerate(self._sort_specs):
            if sc == section:
                arrow = "▼" if sdesc else "▲"
                return f"{arrow}{idx_s + 1}" if len(self._sort_specs) > 1 else arrow
        return ""

    def _base_header_label(self, section: int) -> str:
        fixed_h = ("Player", "Club", "Age", "Pos")
        if section < 4:
            return fixed_h[section]
        k = self._stat_keys[section - 4]
        sd = se.STAT_BY_KEY.get(k)
        return sd.short if sd else k

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation != Qt.Orientation.Horizontal:
            return None
        if section < 0 or section >= 4 + len(self._stat_keys):
            return None
        base = self._base_header_label(section)
        ind = self._sort_indicator_for_section(section)
        if role == ROLE_STATS_BASE_LABEL:
            return base
        if role == ROLE_STATS_SORT_IND:
            return ind
        if role == ROLE_STATS_IS_SORTED:
            return bool(ind)
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{base} {ind}" if ind else base
        if role == Qt.ItemDataRole.ForegroundRole:
            if ind:
                return QBrush(QColor(self._palette.get("accent", "#60a5fa")))
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            hint = "Click: Sort · Ctrl+Click: Multi-Sort · Ctrl+Right-Click: Remove Sort · Right-Click: Edit Stats Columns"
            if section >= 4:
                k = self._stat_keys[section - 4]
                sd = se.STAT_BY_KEY.get(k)
                title = sd.label if sd else k
                return f"{title}\n{hint}"
            return f"{base}\n{hint}"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter) if section in (0, 1, 3) else int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = index.row()
        c = index.column()
        if r < 0 or r >= self._n_rows or self._uids is None:
            return None
        rr = self._raw_row(r)
        uid = int(self._uids[rr])

        if role == ROLE_STATS_ON_LOAN:
            return c == 0 and uid in self._loan_uids

        if role == Qt.ItemDataRole.DisplayRole:
            if c == 0:
                star = "★ " if uid in self._sl_uids else ""
                return f"{star}{self.row_name(r)}"
            if c == 1:
                return self.row_club(r)
            if c == 2:
                ag = self.row_age(r)
                return str(ag) if ag is not None else "—"
            if c == 3:
                return self.row_positions(r)
            si = c - 4
            if si < 0 or si >= self._n_cols or si >= len(self._stat_keys):
                return "—"
            if self._percentiles and self._pcts is not None:
                pb = int(self._pcts[rr * self._n_cols + si])
                return _format_percentile_ordinal(float(pb)) if pb != 255 else "—"
            return se.format_stat_value(
                self._stat_keys[si],
                self.row_stat_val(r, si),
                currency=self._currency,
                eur_rate=self._eur_rate,
            )

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if c in (0, 1, 3):
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.DecorationRole:
            if c == 1:
                cname = self.row_club(r).strip()
                if cname and cname.lower() != "free agent":
                    pair = self._club_colors_by_name.get(cname)
                    bg_c, fg_c = pair if pair is not None else (None, None)
                    return club_badge_pixmap(bg_c, fg_c, self._palette, club_name=cname, width=14, height=12)
            return None

        if role == Qt.ItemDataRole.ForegroundRole:
            if c == 0 and uid in self._sl_uids:
                return QBrush(_gold_color(self._palette))
            if c == 1:
                cname = self.row_club(r).strip()
                if cname and cname.lower() != "free agent":
                    pair = self._club_colors_by_name.get(cname)
                    bg_c, fg_c = pair if pair is not None else (None, None)
                    bg_col = club_row_bg_color(bg_c, fg_c, self._palette, club_name=cname, emphasis=True)
                    return QBrush(club_cell_fg_color(bg_col, self._palette))
                return QBrush(QColor(self._palette.get("muted", "#96a4b8")))
            return None

        if role == Qt.ItemDataRole.FontRole:
            if c == 0:
                f = QFont()
                f.setBold(True)
                return f
            if c == 1:
                cname = self.row_club(r).strip()
                if cname and cname.lower() != "free agent":
                    f = QFont()
                    f.setWeight(QFont.Weight.DemiBold)
                    return f
            return None

        if role == Qt.ItemDataRole.BackgroundRole:
            if c == 1:
                cname = self.row_club(r).strip()
                if cname and cname.lower() != "free agent":
                    pair = self._club_colors_by_name.get(cname)
                    bg_c, fg_c = pair if pair is not None else (None, None)
                    return QBrush(club_row_bg_color(bg_c, fg_c, self._palette, club_name=cname, emphasis=True))
                return None
            if self._heatmap and c >= 4:
                si = c - 4
                if 0 <= si < self._n_cols and self._pcts is not None:
                    pb = int(self._pcts[rr * self._n_cols + si])
                    if pb != 255:
                        return QBrush(_heatmap_bg_color(float(pb), _is_light(self._palette)))
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            if c >= 4:
                si = c - 4
                if 0 <= si < self._n_cols and si < len(self._stat_keys):
                    k = self._stat_keys[si]
                    sd = se.STAT_BY_KEY.get(k)
                    raw_s = se.format_stat_value(k, self.row_stat_val(r, si), currency=self._currency, eur_rate=self._eur_rate)
                    pb = int(self._pcts[rr * self._n_cols + si]) if self._pcts is not None else 255
                    pct_s = f" ({_format_percentile_ordinal(float(pb))} pct)" if pb != 255 else ""
                    return f"{self.row_name(r)} — {sd.label if sd else k}: {raw_s}{pct_s}"
            if c == 0:
                if uid in self._loan_uids:
                    lp = self.loan_parent_club_for_uid(uid)
                    loan_pfx = f"On loan from {lp} · " if lp else "On Loan · "
                else:
                    loan_pfx = ""
                return f"{loan_pfx}Left-click: Player Stats Modal · Ctrl+click: Add/remove Shortlist · Right-click: Actions"
        return None


class _StatsNameDelegate(QStyledItemDelegate):
    """Paints a crisp [LOAN] badge right beside loaned player names in the Statistics table."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette: dict[str, Any] = {}

    def set_palette(self, palette: dict[str, Any]) -> None:
        self._palette = palette

    def loan_badge_rect(self, option: QStyleOptionViewItem, index: QModelIndex) -> QRect | None:
        """Return viewport-coordinate hit rect for a loaned player's Name-cell Loan badge, or None."""
        if not index.isValid() or not index.data(ROLE_STATS_ON_LOAN):
            return None
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        tr = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        hm = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, opt.widget) + 1
        if tr.isValid() and tr.width() > hm * 2:
            tr = tr.adjusted(hm, 0, -hm, 0)
        else:
            tr = option.rect.adjusted(6, 0, -6, 0)
        layout = compute_loan_badge_layout(tr, opt.text, opt.font, is_on_loan=True)
        if layout is None:
            return None
        return loan_badge_hit_rect(layout[0], option.rect)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        if not index.data(ROLE_STATS_ON_LOAN):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        tr = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        hm = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, opt.widget) + 1
        if tr.isValid() and tr.width() > hm * 2:
            tr = tr.adjusted(hm, 0, -hm, 0)
        else:
            tr = option.rect.adjusted(6, 0, -6, 0)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        is_sel = bool(opt.state & QStyle.StateFlag.State_Selected)
        if not is_sel:
            painter.fillRect(option.rect, loan_cell_tint_color(self._palette))
        if is_sel:
            fg_col = opt.palette.color(QPalette.ColorRole.HighlightedText)
        else:
            fg_brush = index.data(Qt.ItemDataRole.ForegroundRole)
            fg_col = fg_brush.color() if isinstance(fg_brush, QBrush) else opt.palette.color(QPalette.ColorRole.Text)
        painter.save()
        painter.setClipRect(option.rect)
        paint_name_with_loan_badge(
            painter,
            tr,
            text,
            opt.font,
            fg_col,
            self._palette,
            is_on_loan=True,
            selected=is_sel,
        )
        painter.restore()


class _StatsHeaderView(QHeaderView):
    """Multi-sort & right-click customizable horizontal header for the Statistics table."""

    sortRequested = Signal(int, bool)       # (logical_col, is_ctrl)
    sortRemoveRequested = Signal(int)       # (logical_col) on Ctrl+Right-Click
    headerContextRequested = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setStretchLastSection(False)
        self.setMouseTracking(True)
        self.palette_dict: dict[str, Any] = {}
        self._press_pos: QPoint | None = None
        self._press_logical: int = -1
        self._dragging: bool = False

    def paintSection(self, painter: QPainter, rect: QRect, logicalIndex: int) -> None:
        mdl = self.model()
        if mdl is None or logicalIndex < 0 or logicalIndex >= mdl.columnCount():
            super().paintSection(painter, rect, logicalIndex)
            return
        is_sorted = bool(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_STATS_IS_SORTED))
        if not is_sorted:
            super().paintSection(painter, rect, logicalIndex)
            return
        pal = self.palette_dict
        is_light = _is_light(pal)
        accent = QColor(pal.get("accent", "#60a5fa"))
        bg = QColor("#dbeafe") if is_light else QColor("#153152")
        fg = QColor("#1d4ed8") if is_light else QColor("#ffffff")

        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, bg)
        painter.setPen(QColor(pal.get("line", "#1f2937")))
        painter.drawLine(rect.topRight(), rect.bottomRight())
        painter.fillRect(QRect(rect.left(), rect.bottom() - 2, rect.width(), 3), accent)

        base_lbl = str(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_STATS_BASE_LABEL) or "")
        sort_ind = str(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_STATS_SORT_IND) or "")
        align = mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, Qt.ItemDataRole.TextAlignmentRole) or int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        f = QFont(self.font())
        f.setBold(True)
        if f.pixelSize() > 0:
            f.setPixelSize(max(11, f.pixelSize() - 1))
        elif f.pointSizeF() > 0:
            f.setPointSizeF(max(8.0, f.pointSizeF() - 0.5))
        txt_rect = rect.adjusted(4, 2, -4, -2)
        f_ind = QFont(f)
        if f.pixelSize() > 0:
            f_ind.setPixelSize(max(10, f.pixelSize() - 1))
        elif f.pointSizeF() > 0:
            f_ind.setPointSizeF(max(7.5, f.pointSizeF() - 0.75))
        fm_ind = QFontMetrics(f_ind)
        ind_w = fm_ind.horizontalAdvance(sort_ind) + 2
        gap = 3
        avail_w = txt_rect.width() - ind_w - gap
        fm_lbl = QFontMetrics(f)
        elided = fm_lbl.elidedText(base_lbl, Qt.TextElideMode.ElideRight, avail_w) if avail_w >= 6 else ""
        if avail_w < 6 or not elided:
            painter.setFont(f_ind)
            painter.setPen(accent if not is_light else fg)
            painter.drawText(txt_rect, int(Qt.AlignmentFlag.AlignCenter), sort_ind)
        else:
            lbl_w = min(avail_w, fm_lbl.horizontalAdvance(elided))
            total_w = lbl_w + gap + ind_w

            if int(align) & int(Qt.AlignmentFlag.AlignRight):
                sx = max(txt_rect.left(), txt_rect.right() - total_w + 1)
            elif int(align) & int(Qt.AlignmentFlag.AlignHCenter):
                sx = txt_rect.left() + max(0, (txt_rect.width() - total_w) // 2)
            else:
                sx = txt_rect.left()

            painter.setFont(f)
            painter.setPen(fg)
            painter.drawText(QRect(sx, txt_rect.top(), lbl_w, txt_rect.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
            painter.setFont(f_ind)
            painter.setPen(accent if not is_light else fg)
            painter.drawText(QRect(sx + lbl_w + gap, txt_rect.top(), ind_w, txt_rect.height()), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), sort_ind)
        painter.restore()

    def _is_near_resize_edge(self, pos: QPoint, logical: int) -> bool:
        if logical < 0:
            return True
        visual = self.visualIndex(logical)
        sec_pos = self.sectionViewportPosition(logical)
        sec_w = self.sectionSize(logical)
        return (abs(pos.x() - (sec_pos + sec_w)) <= 5) or (visual > 0 and abs(pos.x() - sec_pos) <= 5)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        hide_tooltip_now()
        pos = event.position().toPoint()
        logical = self.logicalIndexAt(pos)
        mods = event.modifiers()
        if event.button() == Qt.MouseButton.RightButton:
            if logical >= 0:
                if mods & Qt.KeyboardModifier.ControlModifier:
                    self.sortRemoveRequested.emit(logical)
                else:
                    self.headerContextRequested.emit(logical, event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            near_edge = self._is_near_resize_edge(pos, logical)
            self._press_pos = pos
            self._press_logical = -1 if near_edge else logical
            self._dragging = False
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        hide_tooltip_now()
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            logical = self.logicalIndexAt(pos)
            if logical >= 0 and not self._is_near_resize_edge(pos, logical):
                self._press_pos = pos
                self._press_logical = logical
                self._dragging = False
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_pos is not None:
            if (event.position().toPoint() - self._press_pos).manhattanLength() > 6:
                self._dragging = True
                hide_tooltip_now()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        was_click = (
            event.button() == Qt.MouseButton.LeftButton
            and not self._dragging
            and self._press_logical >= 0
            and self.rect().contains(pos)
        )
        logical = self._press_logical
        self._press_pos = None
        self._press_logical = -1
        self._dragging = False
        super().mouseReleaseEvent(event)
        if was_click:
            is_ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.sortRequested.emit(logical, is_ctrl)


class _StatsTableView(QTableView):
    rowClicked = Signal(int)
    rowCtrlClicked = Signal(int)
    rowRightClicked = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._last_tip_cell: tuple[int, int] = (-1, -1)
        self._loan_badge_hover: tuple[int, int] | None = None
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(31)
        self.stats_header = _StatsHeaderView(self)
        self.setHorizontalHeader(self.stats_header)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def _loan_badge_hit_rect(self, idx: QModelIndex) -> QRect | None:
        if not idx.isValid():
            return None
        dlg = self.itemDelegateForIndex(idx)
        if dlg is None or not hasattr(dlg, "loan_badge_rect"):
            return None
        vrect = self.visualRect(idx)
        if not vrect.isValid() or vrect.isEmpty():
            return None
        opt = QStyleOptionViewItem()
        self.initViewItemOption(opt)
        opt.rect = vrect
        opt.widget = self
        return dlg.loan_badge_rect(opt, idx)

    def viewportEvent(self, event: QEvent) -> bool:
        et = event.type()
        if et == QEvent.Type.ToolTip and self._loan_badge_hover is not None and QToolTip.isVisible():
            return True
        if et == QEvent.Type.Leave:
            self._last_tip_cell = (-1, -1)
            self._loan_badge_hover = None
            hide_tooltip_if_left(self.viewport())
        elif et == QEvent.Type.Wheel:
            self._loan_badge_hover = None
            hide_tooltip_now()
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pt = event.position().toPoint()
        idx = self.indexAt(pt)
        cell = (idx.row(), idx.column()) if idx.isValid() else (-1, -1)
        cell_changed = cell != self._last_tip_cell
        self._last_tip_cell = cell

        loan_hit: QRect | None = None
        if idx.isValid() and idx.column() == 0 and QApplication.activePopupWidget() is None and idx.data(ROLE_STATS_ON_LOAN):
            loan_hit = self._loan_badge_hit_rect(idx)

        if loan_hit is not None and loan_hit.contains(pt):
            if self._loan_badge_hover != cell or not QToolTip.isVisible():
                self._loan_badge_hover = cell
                mdl = self.model()
                tip = mdl.loan_tooltip_html(idx.row()) if (mdl is not None and hasattr(mdl, "loan_tooltip_html")) else ""
                if tip:
                    anchor = self.viewport().mapToGlobal(QPoint(loan_hit.left(), loan_hit.center().y()))
                    QToolTip.showText(anchor, tip, self.viewport(), loan_hit)
        else:
            was_loan_hover = self._loan_badge_hover is not None
            self._loan_badge_hover = None
            if cell_changed or was_loan_hover:
                hide_tooltip_now()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._last_tip_cell = (-1, -1)
        self._loan_badge_hover = None
        hide_tooltip_if_left(self)
        super().leaveEvent(event)

    def wheelEvent(self, event: Any) -> None:
        self._loan_badge_hover = None
        hide_tooltip_now()
        super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._loan_badge_hover = None
        hide_tooltip_now()
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid():
            row = idx.row()
            if event.button() == Qt.MouseButton.LeftButton:
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.rowCtrlClicked.emit(row)
                    event.accept()
                    return
                super().mousePressEvent(event)
                self.rowClicked.emit(row)
                return
            if event.button() == Qt.MouseButton.RightButton:
                self.selectRow(row)
                self.rowRightClicked.emit(row, event.globalPosition().toPoint())
                event.accept()
                return
        super().mousePressEvent(event)


# ─────────────────────────────────────────────────────────────────────
# 8. FMST26 Statistics Workspace (Tab View: Table | Scatter)
# ─────────────────────────────────────────────────────────────────────
class StatisticsWorkspace(QWidget):
    openStatsModalRequested = Signal(int)
    openDrawerRequested = Signal(int)
    shortlistToggled = Signal(int, str)
    copyNameRequested = Signal(str)
    countChanged = Signal(int, int)
    seasonChanged = Signal(str)

    def __init__(self, state: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state: Any = state
        self._ready: bool = False
        self._has_match_stats: bool = False
        self._season_key: str = "current"
        self._season_label: str = "Current Season"
        self._history_supported: bool = True
        self._history_loaded: bool = False
        self._available_years: list[dict[str, Any]] = []
        self._shown_count: int = 0
        self._total_count: int = 0
        self._palette: dict[str, Any] = {}
        self._privacy: dict[str, Any] = {}
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._sl_uids: set[int] = set()
        self._loan_uids: set[int] = set()
        self._skills_catalog: list[dict[str, Any]] = []
        self._height_unit: str = "cm"
        self._zoom_pct: int = 100
        self._club_colors_by_name: dict[str, tuple[int, int]] = {}

        self._active_cat: str = "Attacking"
        self._view_mode: str = "scatter"  # "table" | "scatter"
        self._heatmap: bool = True
        self._percentiles: bool = False
        self._vs_same_pos: bool = True
        self._sl_only: bool = False
        self._selected_pos: set[str] = set()
        self._qf_adv_filters: dict[str, Any] = {"gender_mode": "all"}
        self._qf_fields: dict[str, str] = {}
        self._qf_stat_filters: dict[str, dict[str, str]] = {}
        self._qf_stat_pct_filters: dict[str, dict[str, str]] = {}
        self._qf_club_text: str = ""
        self._qf_nation_codes: list[str] = []
        self._qf_scope: str = "all"
        self._qf_pos_str: str = ""
        self._qf_allowed_uids: list[int] | None = None
        self._qf_cache_dirty: bool = True
        self._qf_cache_sig: tuple[Any, ...] | None = None
        self._pending_club_search: bool = False
        self._sort_col: int = 5
        self._sort_key: str = "goals_p90"
        self._sort_desc: bool = True
        self._sort_keys: list[str] = ["goals_p90"]
        self._sort_dirs: dict[str, bool] = {"goals_p90": True}
        self._custom_cat_cols: dict[str, list[str]] = _load_stats_col_prefs()
        self._last_save_key: str = ""
        self._last_col_sig: tuple[str, ...] = ()

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(90)
        self._search_timer.timeout.connect(self._recompute_view)

        self._build_ui()

    def set_state(self, state: Any) -> None:
        self._state = state
        if hasattr(self, "scatter_widget"):
            self.scatter_widget.set_state(state)

    def last_counts(self) -> tuple[int, int]:
        return self._shown_count, self._total_count

    def clear_view_buffers(self) -> None:
        """Drop all UI table/scatter buffers immediately when leaving Statistics tab (0 idle RAM)."""
        self._ready = False
        self._search_timer.stop()
        if hasattr(self, "table_model"):
            self.table_model.clear()
        if hasattr(self, "scatter_widget"):
            self.scatter_widget.clear()

    def reset_for_new_save(self) -> None:
        """Reset per-save Statistics defaults and drop ALL stale filters/buffers when switching or unloading saves."""
        self._ready = False
        self._has_match_stats = False
        self._season_key = "current"
        self._season_label = "Current Season"
        self._history_supported = True
        self._history_loaded = False
        self._available_years = []
        self._last_save_key = ""
        self._last_col_sig = ()
        self._shown_count = 0
        self._total_count = 0
        self._pending_club_search = False
        self._club_colors_by_name.clear()
        self._loan_uids.clear()
        if hasattr(self, "table_model"):
            self.table_model.set_loan_uids(set())
        if hasattr(self, "scatter_widget"):
            self.scatter_widget.set_loan_uids(set())
        self._reset_filter_widgets()
        self._sync_season_combo()
        self.clear_view_buffers()

    def _reset_filter_widgets(self) -> None:
        self._search_timer.stop()
        self._pending_club_search = False
        if hasattr(self, "le_search"):
            self.le_search.blockSignals(True)
            self.le_search.clear()
            self.le_search.blockSignals(False)
        if hasattr(self, "btn_sl_only"):
            self.btn_sl_only.blockSignals(True)
            self.btn_sl_only.setChecked(False)
            self.btn_sl_only.setStyleSheet("")
            self.btn_sl_only.blockSignals(False)
        self._sl_only = False
        self._selected_pos.clear()
        for bp in getattr(self, "_pos_btns", {}).values():
            bp.blockSignals(True)
            bp.setChecked(False)
            bp.setProperty("variant", "")
            bp.style().unpolish(bp)
            bp.style().polish(bp)
            bp.blockSignals(False)
        for attr_name in ("le_xmin", "le_xmax", "le_ymin", "le_ymax"):
            le = getattr(self, attr_name, None)
            if le is not None:
                le.clear()
        self._qf_adv_filters = {"gender_mode": "all"}
        self._qf_fields = {}
        self._qf_stat_filters = {}
        self._qf_stat_pct_filters = {}
        self._qf_club_text = ""
        self._qf_nation_codes = []
        self._qf_scope = "all"
        self._qf_pos_str = ""
        self._qf_allowed_uids = None
        self._qf_cache_dirty = True
        self._qf_cache_sig = None
        self._sync_quick_filter_badge()

    def set_skills_catalog(self, skills: list[dict[str, Any]]) -> None:
        self._skills_catalog = list(skills or [])

    def apply_club_search(self, club_name: str) -> None:
        """Focus Statistics workspace on a specific club (clearing stale filters so full squad displays)."""
        self._reset_filter_widgets()
        self.le_search.blockSignals(True)
        self.le_search.setText(str(club_name or "").strip())
        self.le_search.blockSignals(False)
        self.sp_min_mins.blockSignals(True)
        self.sp_min_mins.setValue(0)
        self.sp_min_mins.blockSignals(False)
        self._pending_club_search = True
        self._sync_toolbar_state()
        if self._ready:
            self._pending_club_search = False
            self._recompute_view()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── ROW 1: Category Pills + Heatmap / Percentiles / vs Same Pos + Table|Scatter + Export CSV ──
        row1_frame = QFrame(self)
        row1_frame.setObjectName("ToolBar")
        row1_frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r1 = QHBoxLayout(row1_frame)
        r1.setContentsMargins(12, 6, 12, 6)
        r1.setSpacing(5)

        self._cat_btns: dict[str, QPushButton] = {}
        for grp in se.STAT_GROUPS:
            b = QPushButton(grp, row1_frame)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, g=grp: self._set_category(g))
            self._cat_btns[grp] = b
            r1.addWidget(b)

        r1.addStretch(1)

        self.btn_heatmap = QPushButton("Heatmap", row1_frame)
        self.btn_heatmap.setCheckable(True)
        self.btn_heatmap.setChecked(self._heatmap)
        self.btn_heatmap.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_heatmap.toggled.connect(self._on_display_toggles_changed)

        self.btn_pct = QPushButton("Percentiles", row1_frame)
        self.btn_pct.setCheckable(True)
        self.btn_pct.setChecked(self._percentiles)
        self.btn_pct.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pct.toggled.connect(self._on_display_toggles_changed)

        self.btn_vs_pos = QPushButton("vs Same Position", row1_frame)
        self.btn_vs_pos.setCheckable(True)
        self.btn_vs_pos.setChecked(self._vs_same_pos)
        self.btn_vs_pos.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_vs_pos.toggled.connect(self._on_display_toggles_changed)

        self.btn_edit_stats_cols = QPushButton("Edit Stats Columns", row1_frame)
        self.btn_edit_stats_cols.setIcon(stats_columns_icon(self._palette, 15))
        self.btn_edit_stats_cols.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_stats_cols.setToolTip(
            "Customize Statistics table columns — add, remove & reorder any of the 85 match/scouting stats (also right-click any column header)"
        )
        self.btn_edit_stats_cols.clicked.connect(self._open_edit_stats_columns)

        self.btn_mode_table = QPushButton("Table", row1_frame)
        self.btn_mode_table.setCheckable(True)
        self.btn_mode_table.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_table.clicked.connect(lambda: self._set_view_mode("table"))

        self.btn_mode_scatter = QPushButton("Scatter", row1_frame)
        self.btn_mode_scatter.setCheckable(True)
        self.btn_mode_scatter.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_scatter.clicked.connect(lambda: self._set_view_mode("scatter"))

        self.btn_export_stats = QPushButton("Export CSV", row1_frame)
        self.btn_export_stats.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_stats.clicked.connect(self._export_csv)

        r1.addWidget(self.btn_heatmap)
        r1.addWidget(self.btn_pct)
        r1.addWidget(self.btn_vs_pos)
        r1.addWidget(self.btn_edit_stats_cols)
        r1.addSpacing(6)
        r1.addWidget(self.btn_mode_table)
        r1.addWidget(self.btn_mode_scatter)
        r1.addSpacing(4)
        r1.addWidget(self.btn_export_stats)
        root.addWidget(row1_frame)

        # ── ROW 2: Search + ★ Shortlist + Filters + Season Picker + Min mins + Clear + Count ──
        row2_frame = QFrame(self)
        row2_frame.setObjectName("FilterBar")
        row2_frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r2 = QHBoxLayout(row2_frame)
        r2.setContentsMargins(12, 5, 12, 5)
        r2.setSpacing(6)

        self.le_search = QLineEdit(row2_frame)
        self.le_search.setPlaceholderText("Search player / club…")
        self.le_search.setMinimumWidth(145)
        self.le_search.setMaximumWidth(215)
        self.le_search.textEdited.connect(lambda: self._search_timer.start())

        self.btn_sl_only = QPushButton("★ Shortlist", row2_frame)
        self.btn_sl_only.setCheckable(True)
        self.btn_sl_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sl_only.toggled.connect(self._on_sl_only_toggled)

        self.btn_quick_filters = QPushButton("Expanded Statistics Filters", row2_frame)
        self.btn_quick_filters.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quick_filters.setToolTip(
            "Expanded Statistics Filters — filter by any match stat (raw values & percentiles), scouting presets, club, nation, positions, attributes, contract, loan, foot & skills"
        )
        self.btn_quick_filters.clicked.connect(self._open_quick_filters)

        self.cb_season = QComboBox(row2_frame)
        self.cb_season.setMinimumWidth(160)
        self.cb_season.setMaximumWidth(220)
        self.cb_season.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cb_season.setCursor(Qt.CursorShape.PointingHandCursor)
        install_scrollable_combo(self.cb_season, max_visible=14)
        self._season_wheel_guard = _NoWheelFilter(self.cb_season)
        self.cb_season.installEventFilter(self._season_wheel_guard)
        self.cb_season.activated.connect(self._on_season_combo_activated)

        lbl_mm = QLabel("Min mins", row2_frame)
        lbl_mm.setObjectName("MutedLabel")
        self.sp_min_mins = QSpinBox(row2_frame)
        self.sp_min_mins.setRange(0, 50000)
        self.sp_min_mins.setSingleStep(90)
        self.sp_min_mins.setValue(270)
        self.sp_min_mins.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_min_mins.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_min_mins.setFixedWidth(62)
        self.sp_min_mins.setToolTip("Minimum minutes played for the selected season scope (scroll wheel or type a value)")
        self.sp_min_mins.valueChanged.connect(lambda: self._search_timer.start())

        self.btn_clear = QPushButton("Clear", row2_frame)
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear_filters)

        self.lbl_count = QLabel("0 players", row2_frame)
        self.lbl_count.setObjectName("MutedLabel")

        r2.addWidget(self.le_search)
        r2.addWidget(self.btn_sl_only)
        r2.addWidget(self.btn_quick_filters)
        r2.addWidget(self.cb_season)
        r2.addWidget(lbl_mm)
        r2.addWidget(self.sp_min_mins)
        r2.addWidget(self.btn_clear)
        r2.addStretch(1)
        r2.addWidget(self.lbl_count)
        self._sync_season_combo()
        root.addWidget(row2_frame)

        # ── ROW 2b: Position Pills Strip (dedicated compact bar -> zero widget overlaps at any zoom/width) ──
        row2b_frame = QFrame(self)
        row2b_frame.setObjectName("FilterBar")
        row2b_frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r2b = QHBoxLayout(row2b_frame)
        r2b.setContentsMargins(12, 3, 12, 4)
        r2b.setSpacing(4)

        lbl_pos = QLabel("Pos", row2b_frame)
        lbl_pos.setObjectName("MutedLabel")
        r2b.addWidget(lbl_pos)
        r2b.addSpacing(2)

        self._pos_btns: dict[str, QPushButton] = {}
        for pos in POS_PILL_ORDER:
            bp = QPushButton(pos, row2b_frame)
            bp.setCheckable(True)
            bp.setCursor(Qt.CursorShape.PointingHandCursor)
            bp.setMinimumWidth(34)
            bp.setStyleSheet("QPushButton { padding: 2px 6px; font-size: 11px; }")
            bp.toggled.connect(lambda checked, p=pos: self._on_pos_pill_toggled(p, checked))
            self._pos_btns[pos] = bp
            r2b.addWidget(bp)
        r2b.addStretch(1)
        root.addWidget(row2b_frame)

        # ── ROW 3: Scatter Controls Bar (X Axis + Min/Max | Y Axis + Min/Max | Swap) ──
        self.scatter_bar = QFrame(self)
        self.scatter_bar.setObjectName("FilterBar")
        self.scatter_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r3 = QHBoxLayout(self.scatter_bar)
        r3.setContentsMargins(12, 5, 12, 5)
        r3.setSpacing(6)

        lbl_x = QLabel("X Axis", self.scatter_bar)
        lbl_x.setObjectName("MutedLabel")
        self.cb_x = QComboBox(self.scatter_bar)
        self.cb_x.setMinimumWidth(210)
        install_scrollable_combo(self.cb_x, max_visible=16)
        self.cb_x.currentIndexChanged.connect(self._refresh_scatter_only)

        self.le_xmin = QLineEdit(self.scatter_bar)
        self.le_xmin.setPlaceholderText("Min")
        self.le_xmin.setFixedWidth(56)
        self.le_xmin.textEdited.connect(lambda: self._search_timer.start())

        self.le_xmax = QLineEdit(self.scatter_bar)
        self.le_xmax.setPlaceholderText("Max")
        self.le_xmax.setFixedWidth(56)
        self.le_xmax.textEdited.connect(lambda: self._search_timer.start())

        lbl_y = QLabel("Y Axis", self.scatter_bar)
        lbl_y.setObjectName("MutedLabel")
        self.cb_y = QComboBox(self.scatter_bar)
        self.cb_y.setMinimumWidth(210)
        install_scrollable_combo(self.cb_y, max_visible=16)
        self.cb_y.currentIndexChanged.connect(self._refresh_scatter_only)

        self.le_ymin = QLineEdit(self.scatter_bar)
        self.le_ymin.setPlaceholderText("Min")
        self.le_ymin.setFixedWidth(56)
        self.le_ymin.textEdited.connect(lambda: self._search_timer.start())

        self.le_ymax = QLineEdit(self.scatter_bar)
        self.le_ymax.setPlaceholderText("Max")
        self.le_ymax.setFixedWidth(56)
        self.le_ymax.textEdited.connect(lambda: self._search_timer.start())

        self.btn_swap_xy = QPushButton("⇄ Swap", self.scatter_bar)
        self.btn_swap_xy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_swap_xy.clicked.connect(self._swap_axes)

        self.btn_reset_xy = QPushButton("Reset Bounds", self.scatter_bar)
        self.btn_reset_xy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_xy.clicked.connect(self._reset_axis_bounds)

        r3.addWidget(lbl_x)
        r3.addWidget(self.cb_x)
        r3.addWidget(self.le_xmin)
        r3.addWidget(self.le_xmax)
        r3.addSpacing(12)
        r3.addWidget(lbl_y)
        r3.addWidget(self.cb_y)
        r3.addWidget(self.le_ymin)
        r3.addWidget(self.le_ymax)
        r3.addSpacing(8)
        r3.addWidget(self.btn_swap_xy)
        r3.addWidget(self.btn_reset_xy)
        r3.addStretch(1)
        root.addWidget(self.scatter_bar)

        # ── Content Stack: 0 = Status/Loading, 1 = Table, 2 = Scatter ──
        self.stack = QStackedWidget(self)

        # Page 0: Loading / Empty Banner
        p0 = QWidget(self.stack)
        p0l = QVBoxLayout(p0)
        p0l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame(p0)
        card.setObjectName("Card")
        card.setFixedWidth(440)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(8)
        self.lbl_state_title = QLabel("Statistics Workspace", card)
        self.lbl_state_title.setObjectName("CardTitle")
        self.lbl_state_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_state_sub = QLabel("Load an FM27 save to explore season statistics, percentiles, radars & scatter plots.", card)
        self.lbl_state_sub.setObjectName("MutedLabel")
        self.lbl_state_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_state_sub.setWordWrap(True)
        cl.addWidget(self.lbl_state_title)
        cl.addWidget(self.lbl_state_sub)
        p0l.addWidget(card)
        self.stack.addWidget(p0)

        # Page 1: Virtualized Stats Table
        self.table_model = _StatsTableModel(self)
        if self._state is not None and hasattr(self._state, "loan_parent_club_for_uid"):
            self.table_model.set_loan_parent_lookup(self._state.loan_parent_club_for_uid)
        self.table_view = _StatsTableView(self.stack)
        self._name_delegate = _StatsNameDelegate(self.table_view)
        self.table_view.setItemDelegateForColumn(0, self._name_delegate)
        self.table_view.setModel(self.table_model)
        self.table_view.stats_header.sortRequested.connect(self._on_table_header_sort)
        self.table_view.stats_header.sortRemoveRequested.connect(self._on_table_header_sort_remove)
        self.table_view.stats_header.headerContextRequested.connect(self._on_table_header_context)
        self.table_view.rowClicked.connect(self._on_table_row_clicked)
        self.table_view.rowCtrlClicked.connect(self._on_table_row_ctrl_clicked)
        self.table_view.rowRightClicked.connect(self._on_table_row_right_clicked)
        self.stack.addWidget(self.table_view)

        # Page 2: Interactive Scatter Plot
        scatter_wrap = QWidget(self.stack)
        swl = QVBoxLayout(scatter_wrap)
        swl.setContentsMargins(10, 8, 10, 8)
        self.scatter_widget = ScatterPlotWidget(self._state, scatter_wrap)
        self.scatter_widget.playerStatsRequested.connect(self.openStatsModalRequested.emit)
        self.scatter_widget.playerCtrlClicked.connect(self.shortlistToggled.emit)
        self.scatter_widget.playerDrawerRequested.connect(self.openDrawerRequested.emit)
        swl.addWidget(self.scatter_widget, 1)
        self.stack.addWidget(scatter_wrap)

        root.addWidget(self.stack, 1)
        self._populate_axis_combos()
        self._sync_toolbar_state()

    def _eff_privacy(self) -> dict[str, Any]:
        if self._season_key != "current":
            p = dict(self._privacy)
            p["_hide_pressures"] = True
            return p
        return self._privacy

    def _populate_axis_combos(self) -> None:
        cur_x = self.cb_x.currentData()
        cur_y = self.cb_y.currentData()
        eff_priv = self._eff_privacy()
        self.cb_x.blockSignals(True)
        self.cb_y.blockSignals(True)
        self.cb_x.clear()
        self.cb_y.clear()
        for sd in se.STAT_DEFS:
            if sd.key in _SCATTER_AXIS_EXCLUDED_ATTRS:
                continue
            if not _stat_allowed(sd.key, eff_priv):
                continue
            label = f"[{sd.group}]  {sd.label}"
            self.cb_x.addItem(label, sd.key)
            self.cb_y.addItem(label, sd.key)
        def_x = cur_x or ("goals_p90" if self._has_match_stats else "proj_ca")
        def_y = cur_y or ("xg_p90" if self._has_match_stats else "best_ip_score")
        ix = self.cb_x.findData(def_x)
        iy = self.cb_y.findData(def_y)
        n_items = self.cb_x.count()
        if ix < 0:
            ix = 0 if n_items > 0 else -1
            if cur_x is not None:
                self.le_xmin.clear()
                self.le_xmax.clear()
        if iy < 0:
            iy = (1 if ix == 0 else 0) if n_items > 1 else (0 if n_items == 1 else -1)
            if cur_y is not None:
                self.le_ymin.clear()
                self.le_ymax.clear()
        elif iy == ix and n_items > 1 and cur_y is None:
            iy = 1 if ix == 0 else 0
        if ix >= 0:
            self.cb_x.setCurrentIndex(ix)
        if iy >= 0:
            self.cb_y.setCurrentIndex(iy)
        self.cb_x.blockSignals(False)
        self.cb_y.blockSignals(False)

    def show_loading(self, title: str, subtitle: str) -> None:
        self._ready = False
        if hasattr(self, "cb_season"):
            self.cb_season.setEnabled(False)
        self.lbl_state_title.setText(title)
        self.lbl_state_sub.setText(subtitle)
        self.stack.setCurrentIndex(0)

    def set_club_colors(self, by_name: dict[str, tuple[int, int]] | None) -> None:
        self._club_colors_by_name = dict(by_name or {})
        self.table_model.set_club_colors(self._club_colors_by_name)

    def _apply_row_metrics(self) -> None:
        scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
        rh = max(26, round(int(self._palette.get("row_h", 34)) * scale))
        if hasattr(self, "table_view"):
            self.table_view.verticalHeader().setDefaultSectionSize(rh)
        if hasattr(self, "sp_min_mins"):
            self.sp_min_mins.setFixedWidth(max(58, round(62 * scale)))
        if hasattr(self, "cb_season"):
            self.cb_season.setMinimumWidth(max(150, round(162 * scale)))
            self.cb_season.setMaximumWidth(max(210, round(235 * scale)))
        pill_px = max(10, round(11 * scale))
        pill_w = max(32, round(34 * scale))
        pill_qss = f"QPushButton {{ padding: 2px 6px; font-size: {pill_px}px; }}"
        for bp in getattr(self, "_pos_btns", {}).values():
            bp.setMinimumWidth(pill_w)
            bp.setStyleSheet(pill_qss)

    def set_theme_context(
        self,
        *,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        privacy: dict[str, Any],
        zoom_pct: int | None = None,
        height_unit: str | None = None,
        skills_catalog: list[dict[str, Any]] | None = None,
    ) -> None:
        prev_priv = dict(self._privacy)
        prev_cur = (self._currency, self._eur_rate)
        prev_hu = self._height_unit
        prev_font_pt = int(self._palette.get("font_pt", 11))
        new_priv = dict(privacy or {})
        new_hu = ("ft" if str(height_unit).lower() == "ft" else "cm") if height_unit is not None else self._height_unit
        priv_changed = new_priv != prev_priv
        cur_changed = (currency, eur_rate) != prev_cur
        hu_changed = new_hu != prev_hu
        zoom_changed = zoom_pct is not None and max(50, min(200, int(zoom_pct))) != self._zoom_pct
        font_metrics_changed = zoom_changed or (int(palette.get("font_pt", 11)) != prev_font_pt)
        self._palette = palette
        if hasattr(self, "_name_delegate"):
            self._name_delegate.set_palette(palette)
        if hasattr(self, "table_view") and hasattr(self.table_view, "stats_header"):
            self.table_view.stats_header.palette_dict = palette
            self.table_view.stats_header.viewport().update()
        self._currency = currency
        self._eur_rate = eur_rate
        self._privacy = new_priv
        self._height_unit = new_hu
        if zoom_pct is not None:
            self._zoom_pct = max(50, min(200, int(zoom_pct)))
        self._apply_row_metrics()
        if skills_catalog is not None:
            self._skills_catalog = list(skills_catalog)
        if priv_changed or cur_changed or hu_changed:
            self._qf_cache_dirty = True
        if priv_changed:
            self._prune_qf_for_privacy()
            self._populate_axis_combos()
        if font_metrics_changed:
            self._last_col_sig = ()
        self._sync_toolbar_state()
        if not (self._ready and self.isVisible()):
            return
        if priv_changed or ((cur_changed or hu_changed) and self._qf_active_count() > 0):
            self._recompute_view()
            return
        # Pure theme / zoom / currency change: repaint in-place without resetting table scroll!
        if self._view_mode == "scatter" and cur_changed:
            xk = str(self.cb_x.currentData() or "")
            yk = str(self.cb_y.currentData() or "")
            has_money_bound = (
                (xk in se.STAT_BY_KEY and se.STAT_BY_KEY[xk].fmt == "money" and (self.le_xmin.text().strip() or self.le_xmax.text().strip()))
                or (yk in se.STAT_BY_KEY and se.STAT_BY_KEY[yk].fmt == "money" and (self.le_ymin.text().strip() or self.le_ymax.text().strip()))
            )
            if has_money_bound:
                self._refresh_scatter_only()
                return
        self.table_model.set_visual_context(palette=palette, currency=currency, eur_rate=eur_rate)
        if font_metrics_changed and self._view_mode == "table":
            self._autosize_table_cols()
            self._last_col_sig = tuple(self.table_model._stat_keys)
        self.scatter_widget.update_visual_context(palette=palette, currency=currency, eur_rate=eur_rate)

    def set_shortlist_uids(self, uids: set[int], *, recompute: bool = True) -> None:
        self._sl_uids = set(uids)
        self.btn_sl_only.setText(f"★ Shortlist ({len(self._sl_uids)})" if self._sl_uids else "★ Shortlist")
        if recompute and self._ready and self.isVisible():
            if self._sl_only:
                self._recompute_view()
            elif self._view_mode == "scatter":
                self._refresh_scatter_only()
            else:
                self.table_model.update_shortlist(self._sl_uids)
                self.scatter_widget.update_shortlist(self._sl_uids)

    _FIXED_SORT_KEYS: tuple[str, ...] = ("_name", "_club", "_age", "_pos")

    def _active_cols_for_cat(self, grp: str | None = None) -> list[str]:
        cat = grp or self._active_cat
        eff_priv = self._eff_privacy()
        raw = self._custom_cat_cols.get(cat) or se.TABLE_PRESET_COLS.get(cat, ())
        cols = [k for k in raw if k in se.STAT_BY_KEY and _stat_allowed(k, eff_priv)]
        if not cols:
            cols = [k for k in se.TABLE_PRESET_COLS.get(cat, ()) if k in se.STAT_BY_KEY and _stat_allowed(k, eff_priv)]
        if not cols:
            cols = [sd.key for sd in se.STAT_DEFS if _stat_allowed(sd.key, eff_priv)][:8]
        return cols

    def _default_dir_for_key(self, key: str) -> bool:
        if key in self._FIXED_SORT_KEYS:
            return False
        if self._percentiles:
            return True
        sd = se.STAT_BY_KEY.get(key)
        return True if (sd is None or (sd.higher_is_better and key != "age")) else False

    def _default_sort_for_cols(self, grp: str, cols: list[str]) -> tuple[int, str, bool]:
        if not cols:
            return 0, "_name", False
        if grp == "Scouting":
            for pref in ("proj_ca", "ca", "best_ip_score", "best_oop_score", "value_num"):
                if pref in cols:
                    return 4 + cols.index(pref), pref, True
        idx = 1 if (len(cols) > 1 and cols[0] == "minutes") else 0
        k = cols[idx]
        return 4 + idx, k, self._default_dir_for_key(k)

    def _set_single_sort(self, col_idx: int, key: str, desc: bool) -> None:
        self._sort_col = col_idx
        self._sort_key = key
        self._sort_desc = desc
        self._sort_keys = [key]
        self._sort_dirs = {key: desc}

    def _resolve_sort_specs_for_cols(self, cols: list[str]) -> list[tuple[int, bool]]:
        valid_keys: list[str] = []
        specs: list[tuple[int, bool]] = []
        for sk in self._sort_keys:
            if sk in valid_keys:
                continue
            if sk in self._FIXED_SORT_KEYS:
                ci = self._FIXED_SORT_KEYS.index(sk)
                valid_keys.append(sk)
                specs.append((ci, bool(self._sort_dirs.get(sk, False))))
            elif sk in cols:
                ci = 4 + cols.index(sk)
                valid_keys.append(sk)
                specs.append((ci, bool(self._sort_dirs.get(sk, self._default_dir_for_key(sk)))))
        if not specs:
            sc, new_k, sd_flag = self._default_sort_for_cols(self._active_cat, cols)
            self._set_single_sort(sc, new_k, sd_flag)
            return [(sc, sd_flag)]
        self._sort_keys = valid_keys
        self._sort_dirs = {k: bool(self._sort_dirs.get(k, d)) for k, (_c, d) in zip(valid_keys, specs)}
        self._sort_col, self._sort_desc = specs[0]
        self._sort_key = valid_keys[0]
        return specs

    def _resolve_sort_for_cols(self, cols: list[str]) -> tuple[int, bool]:
        specs = self._resolve_sort_specs_for_cols(cols)
        return specs[0]

    def _pick_default_axes(self, has_ms: bool) -> tuple[str, str]:
        if has_ms:
            return "goals_p90", "xg_p90"
        cands = [k for k in ("proj_ca", "best_oop_score", "ca", "best_ip_score", "value_num", "age") if _stat_allowed(k, self._privacy)]
        xk = cands[0] if cands else "age"
        yk = next((k for k in ("best_ip_score", "best_oop_score", "ca", "value_num", "age") if k != xk and _stat_allowed(k, self._privacy)), xk)
        return xk, yk

    def _sync_season_combo(self) -> None:
        if not hasattr(self, "cb_season"):
            return
        cb = self.cb_season
        cb.blockSignals(True)
        cb.clear()
        cb.addItem("Current Season", "current")
        cb.setItemData(0, "Active current-season match statistics (fastest default).", Qt.ItemDataRole.ToolTipRole)
        if not self._history_supported:
            cb.setEnabled(False)
            cb.setToolTip("Past season history requires loading the FM27 .fm save directly.")
        elif not self._history_loaded:
            cb.addItem("All Seasons (So Far)", "all")
            cb.setItemData(
                1,
                "Sum all completed club seasons plus in-progress current season (loads archive once per save).",
                Qt.ItemDataRole.ToolTipRole,
            )
            cb.addItem("Specific Year…", "__load_years__")
            cb.setItemData(
                2,
                "Load completed season years from the save so you can pick a specific year (e.g. Season 2026).",
                Qt.ItemDataRole.ToolTipRole,
            )
            cb.setEnabled(self._ready)
            cb.setToolTip(
                "Choose Current Season, All Seasons (So Far), or a specific past season year.\n"
                "Selecting All Seasons or Specific Year reads archived seasons once per save."
            )
        elif self._available_years:
            cb.addItem("All Seasons (So Far)", "all")
            cb.setItemData(
                1,
                "All completed club seasons + in-progress current season (deduplicated). Note: FM27 archives omit pressure counts.",
                Qt.ItemDataRole.ToolTipRole,
            )
            for y_info in self._available_years:
                yk = str(y_info.get("key") or "")
                ylbl = str(y_info.get("label") or yk)
                ycnt = int(y_info.get("player_count") or 0)
                if not yk:
                    continue
                cb.addItem(ylbl, yk)
                cb.setItemData(
                    cb.count() - 1,
                    f"{ylbl} archived club stats (league + cup + continental) — {ycnt:,} players. Note: FM27 archives omit pressure counts.",
                    Qt.ItemDataRole.ToolTipRole,
                )
            cb.setEnabled(self._ready)
            if self._season_key == "current":
                cb.setToolTip("Viewing Current Season match statistics.\nSwitch to All Seasons (So Far) or any archived season year.")
            elif self._season_key == "all":
                cb.setToolTip(
                    "Viewing All Seasons (So Far): archived club seasons + deduplicated current season.\n"
                    "Note: FM27 archived seasons omit pressure counts."
                )
            else:
                cb.setToolTip(
                    f"Viewing {self._season_label} archived club statistics (league + cup + continental).\n"
                    "Note: FM27 archived seasons omit pressure counts."
                )
        else:
            cb.setEnabled(False)
            cb.setToolTip("Current Season (no completed past seasons with match minutes archived in this save yet).")

        idx = cb.findData(self._season_key)
        cb.setCurrentIndex(idx if idx >= 0 else 0)
        cb.blockSignals(False)

    def _on_season_combo_activated(self, idx: int) -> None:
        if idx < 0 or not self._ready:
            return
        sk = str(self.cb_season.itemData(idx) or "current")
        if sk == self._season_key and sk != "__load_years__":
            return
        self.seasonChanged.emit(sk)

    def set_dataset(self, dataset: dict[str, Any]) -> None:
        meta = dataset or {}
        ready = bool(meta.get("ready"))
        has_ms = bool(meta.get("has_match_stats"))
        skey = str(meta.get("save_key") or "")
        is_new_save = bool(ready and skey != self._last_save_key)
        prev_has_ms = self._has_match_stats
        prev_season = self._season_key
        new_season = str(meta.get("season") or "current")
        season_switched = bool(ready and (not is_new_save) and new_season != prev_season)

        self._ready = ready
        self._has_match_stats = has_ms
        self._season_key = new_season
        self._season_label = str(meta.get("season_label") or "Current Season")
        self._history_supported = bool(meta.get("history_supported", True))
        self._history_loaded = bool(meta.get("history_loaded", False))
        self._available_years = list(meta.get("available_years") or [])
        self._total_count = int(meta.get("active_count") or meta.get("total_with_mins") or 0)
        if not ready:
            self._last_save_key = ""
            self._club_colors_by_name.clear()
            self._loan_uids.clear()
            self.table_model.set_loan_uids(set())
            self.scatter_widget.set_loan_uids(set())
            self.clear_view_buffers()
            self._sync_season_combo()
            self._sync_toolbar_state()
            self.show_loading("No Save Loaded", "Open an FM27 .fm save to analyze match statistics, radars, and scatter plots.")
            return
        self._last_save_key = skey
        if self._state is not None and hasattr(self._state, "on_loan_uids"):
            try:
                self._loan_uids = set(self._state.on_loan_uids())
            except Exception:
                self._loan_uids = set()
        else:
            self._loan_uids = set()
        self.table_model.set_loan_parent_lookup(
            self._state.loan_parent_club_for_uid if (self._state is not None and hasattr(self._state, "loan_parent_club_for_uid")) else None
        )
        self.table_model.set_loan_uids(self._loan_uids)
        self.scatter_widget.set_loan_uids(self._loan_uids)
        if self._state is not None and hasattr(self._state, "club_colors"):
            try:
                _by_uid, by_name = self._state.club_colors()
                self.set_club_colors(by_name)
            except Exception:
                self.set_club_colors({})
        else:
            self.set_club_colors({})
        self._qf_cache_dirty = True
        self._populate_axis_combos()
        eff_priv = self._eff_privacy()
        need_defaults_reset = (
            is_new_save
            or (season_switched and (not prev_has_ms) and has_ms and self._active_cat == "Scouting" and self.sp_min_mins.value() == 0)
            or (season_switched and prev_has_ms and (not has_ms))
        )
        if need_defaults_reset:
            if not self._pending_club_search:
                self.sp_min_mins.blockSignals(True)
                self.sp_min_mins.setValue(270 if has_ms else 0)
                self.sp_min_mins.blockSignals(False)
            self._active_cat = "Attacking" if has_ms else "Scouting"
            cols = self._active_cols_for_cat(self._active_cat)
            sc, sk, sd_f = self._default_sort_for_cols(self._active_cat, cols)
            self._set_single_sort(sc, sk, sd_f)
            xk, yk = self._pick_default_axes(has_ms)
            self.cb_x.blockSignals(True)
            self.cb_y.blockSignals(True)
            ix = self.cb_x.findData(xk)
            iy = self.cb_y.findData(yk)
            if ix >= 0:
                self.cb_x.setCurrentIndex(ix)
            if iy >= 0:
                self.cb_y.setCurrentIndex(iy)
            self.cb_x.blockSignals(False)
            self.cb_y.blockSignals(False)
            for le in (self.le_xmin, self.le_xmax, self.le_ymin, self.le_ymax):
                le.clear()
        elif season_switched and prev_season == "all" and new_season != "all" and self.sp_min_mins.value() > 3500:
            # Avoid stranding a single-season view on 0 players after using a multi-season Min mins threshold
            self.sp_min_mins.blockSignals(True)
            self.sp_min_mins.setValue(270 if has_ms else 0)
            self.sp_min_mins.blockSignals(False)
        self._pending_club_search = False
        self._sync_season_combo()
        self._sync_toolbar_state()
        self._recompute_view()

    def _sync_toolbar_state(self) -> None:
        pal = self._palette
        p1_hex = _p1_color(pal).name() if pal else "#e846b8"
        gold_hex = _gold_color(pal).name() if pal else "#facc15"
        for grp, btn in self._cat_btns.items():
            active = grp == self._active_cat
            btn.setChecked(active)
            btn.setProperty("variant", "active" if active else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self.btn_mode_table.setChecked(self._view_mode == "table")
        self.btn_mode_scatter.setChecked(self._view_mode == "scatter")
        for b, is_on in ((self.btn_mode_table, self._view_mode == "table"), (self.btn_mode_scatter, self._view_mode == "scatter")):
            if is_on:
                b.setStyleSheet(
                    f"QPushButton {{ background-color: {p1_hex}; color: #ffffff; border: 1px solid {p1_hex}; font-weight: 700; }}"
                )
            else:
                b.setStyleSheet("")

        self.btn_heatmap.setVisible(self._view_mode == "table")
        self.btn_pct.setVisible(self._view_mode == "table")
        self.btn_vs_pos.setVisible(self._view_mode == "table")
        if hasattr(self, "btn_edit_stats_cols"):
            self.btn_edit_stats_cols.setVisible(self._view_mode == "table")
            is_cust = self._active_cat in self._custom_cat_cols
            self.btn_edit_stats_cols.setIcon(stats_columns_icon(pal, 15, on_active=is_cust))
            self.btn_edit_stats_cols.setProperty("variant", "active" if is_cust else "")
            self.btn_edit_stats_cols.style().unpolish(self.btn_edit_stats_cols)
            self.btn_edit_stats_cols.style().polish(self.btn_edit_stats_cols)
        self.scatter_bar.setVisible(self._view_mode == "scatter")

        if self._sl_only:
            self.btn_sl_only.setStyleSheet(
                f"QPushButton {{ color: {gold_hex}; border: 1px solid {gold_hex}; font-weight: 700; }}"
            )
        else:
            self.btn_sl_only.setStyleSheet("")

        for b in (self.btn_heatmap, self.btn_pct, self.btn_vs_pos):
            b.setProperty("variant", "active" if b.isChecked() else "")
            b.style().unpolish(b)
            b.style().polish(b)

        self._sync_quick_filter_badge()

        if self._ready:
            self.stack.setCurrentIndex(1 if self._view_mode == "table" else 2)

    def _prune_qf_for_privacy(self) -> None:
        """Strip Expanded Filter keys now blocked by privacy/Fog-of-War so badge & backend stay in sync."""
        from qt_ui.columns import _QF_FIELD_MAP

        priv = self._privacy
        sc = self._qf_scope
        pruned: dict[str, str] = {}
        for fk, val in self._qf_fields.items():
            col_key = ""
            if fk in _QF_FIELD_MAP:
                col_key = _QF_FIELD_MAP[fk][0]
            elif fk.startswith("attr:") and (fk.endswith(":min") or fk.endswith(":max")):
                col_key = fk[:-4]
            elif fk.startswith("col:") and (fk.endswith(":min") or fk.endswith(":max")):
                col_key = fk[4:-4]
            if col_key and (is_col_hidden_by_privacy(col_key, priv) or is_col_masked_by_privacy(col_key, priv, scope=sc)):
                continue
            pruned[fk] = val
        self._qf_fields = pruned
        if is_col_masked_by_privacy("left_foot", priv, scope=sc) and "foot_mode" in self._qf_adv_filters:
            self._qf_adv_filters = {k: v for k, v in self._qf_adv_filters.items() if k != "foot_mode"}
        # Prune permanent privacy-blocked stats (preserve archive-only pressure filters non-destructively across season switches).
        # Note: stats_query_table enforces Fog-of-War globally (no own-club bypass for full-cohort stat percentiles).
        perm_priv = dict(priv or {})
        perm_priv.pop("_hide_pressures", None)
        def _non_empty_bound(val: Any) -> str:
            return "" if (val is None or isinstance(val, bool)) else str(val).strip()
        def _clean_stat_map(raw_map: dict[str, Any], *, is_pct: bool) -> dict[str, dict[str, str]]:
            out_m: dict[str, dict[str, str]] = {}
            for k, v in raw_map.items():
                if k not in se.STAT_BY_KEY or not _stat_allowed(k, perm_priv) or not isinstance(v, dict):
                    continue
                lo_s = _non_empty_bound(v.get("min"))
                hi_s = _non_empty_bound(v.get("max"))
                lo_ok = lo_s if (lo_s and self._parse_stat_bound_text(lo_s, k, is_pct=is_pct) is not None) else ""
                hi_ok = hi_s if (hi_s and self._parse_stat_bound_text(hi_s, k, is_pct=is_pct) is not None) else ""
                if lo_ok or hi_ok:
                    out_m[k] = {"min": lo_ok, "max": hi_ok}
            return out_m
        self._qf_stat_filters = _clean_stat_map(self._qf_stat_filters, is_pct=False)
        self._qf_stat_pct_filters = _clean_stat_map(self._qf_stat_pct_filters, is_pct=True)
        self._qf_cache_dirty = True
        self._qf_cache_sig = None

    def _active_stat_filter_maps(self) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
        """Return (raw_map, pct_map) filtered to currently allowed stats with at least one parseable bound."""
        eff = dict(self._eff_privacy() or {})
        raw_ok: dict[str, dict[str, str]] = {}
        for k, v in self._qf_stat_filters.items():
            if k not in se.STAT_BY_KEY or not _stat_allowed(k, eff) or not isinstance(v, dict):
                continue
            lo = self._parse_stat_bound_text(v.get("min", ""), k, is_pct=False)
            hi = self._parse_stat_bound_text(v.get("max", ""), k, is_pct=False)
            if lo is not None or hi is not None:
                raw_ok[k] = v
        pct_ok: dict[str, dict[str, str]] = {}
        for k, v in self._qf_stat_pct_filters.items():
            if k not in se.STAT_BY_KEY or not _stat_allowed(k, eff) or not isinstance(v, dict):
                continue
            lo = self._parse_stat_bound_text(v.get("min", ""), k, is_pct=True)
            hi = self._parse_stat_bound_text(v.get("max", ""), k, is_pct=True)
            if lo is not None or hi is not None:
                pct_ok[k] = v
        return raw_ok, pct_ok

    def _parsed_qf_col_filters(self) -> dict[str, Any]:
        if not self._qf_fields:
            return {}
        return qf_fields_to_col_filters(
            self._qf_fields,
            currency=self._currency,
            eur_rate=self._eur_rate,
            height_unit=self._height_unit,
        )

    def _has_non_stat_qf(self) -> bool:
        if self._parsed_qf_col_filters():
            return True
        if any(
            v and not (k == "gender_mode" and v == "all") and k != "skill_mode"
            for k, v in self._qf_adv_filters.items()
        ):
            return True
        if self._qf_scope == "my_club":
            return True
        if self._qf_pos_str.strip() and core_analyze.parse_position_specs(self._qf_pos_str):
            return True
        if self._qf_club_text.strip():
            return True
        if self._qf_nation_codes:
            return True
        return False

    def _qf_active_count(self) -> int:
        raw_ok, pct_ok = self._active_stat_filter_maps()
        # Count only actually parseable profile/attr column filter pairs so badge == dialog footer == query semantics
        cnt = len(self._parsed_qf_col_filters()) + len(raw_ok) + len(pct_ok)
        cnt += sum(
            1 for k, v in self._qf_adv_filters.items()
            if v and not (k == "gender_mode" and v == "all") and k != "skill_mode"
        )
        if self._qf_scope == "my_club":
            cnt += 1
        if self._qf_pos_str.strip() and core_analyze.parse_position_specs(self._qf_pos_str):
            cnt += 1
        if self._qf_club_text.strip():
            cnt += 1
        if self._qf_nation_codes:
            cnt += 1
        return cnt

    def _sync_quick_filter_badge(self) -> None:
        if not hasattr(self, "btn_quick_filters"):
            return
        cnt = self._qf_active_count()
        self.btn_quick_filters.setText(
            f"Expanded Statistics Filters ({cnt})" if cnt else "Expanded Statistics Filters"
        )
        self.btn_quick_filters.setProperty("variant", "active" if cnt else "")
        self.btn_quick_filters.style().unpolish(self.btn_quick_filters)
        self.btn_quick_filters.style().polish(self.btn_quick_filters)

    def _parse_stat_bound_text(self, raw: Any, stat_key: str, *, is_pct: bool) -> float | None:
        if raw is None or isinstance(raw, bool):
            return None
        s = str(raw).strip()
        if not s:
            return None
        if not is_pct:
            sd = se.STAT_BY_KEY.get(stat_key)
            if sd is not None and sd.fmt == "money":
                return parse_money_bound(s, self._currency, self._eur_rate)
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
            if not math.isfinite(fv):
                return None
            if is_pct:
                return max(0.0, min(100.0, fv))
            return fv
        except ValueError:
            return None

    def _resolve_allowed_uids(self) -> list[int] | None:
        if self._qf_active_count() == 0 or self._state is None:
            return None
        min_m = int(self.sp_min_mins.value()) if hasattr(self, "sp_min_mins") else 0
        eff_priv = self._eff_privacy()
        cur_sig = (
            self._season_key,
            min_m,
            bool(self._vs_same_pos),
            bool(eff_priv.get("_hide_pressures")),
        )
        if self._qf_cache_dirty or self._qf_cache_sig != cur_sig:
            base_uids: list[int] | None = None
            if self._has_non_stat_qf():
                col_filters = qf_fields_to_col_filters(
                    self._qf_fields,
                    currency=self._currency,
                    eur_rate=self._eur_rate,
                    height_unit=self._height_unit,
                )
                if self._qf_club_text.strip():
                    col_filters["club"] = {"text": self._qf_club_text.strip()}
                if self._qf_nation_codes:
                    col_filters["nation"] = {"codes": list(self._qf_nation_codes)}
                params: dict[str, Any] = {
                    "scope": self._qf_scope if self._qf_scope in ("my_club", "all") else "all",
                    "pos": self._qf_pos_str,
                    "col_filters": col_filters,
                    "adv_filters": dict(self._qf_adv_filters),
                    "use_export": False,
                }
                base_uids = self._state.resolve_quick_filter_uids(params)
                if not base_uids:
                    self._qf_allowed_uids = []
                    self._qf_cache_dirty = False
                    self._qf_cache_sig = cur_sig
                    return self._qf_allowed_uids

            raw_ok, pct_ok = self._active_stat_filter_maps()
            parsed_raw: dict[str, tuple[float | None, float | None]] = {}
            for skey, spec in raw_ok.items():
                lo, hi = self._norm_bounds(
                    self._parse_stat_bound_text(spec.get("min", ""), skey, is_pct=False),
                    self._parse_stat_bound_text(spec.get("max", ""), skey, is_pct=False),
                )
                if lo is not None or hi is not None:
                    parsed_raw[skey] = (lo, hi)
            parsed_pct: dict[str, tuple[float | None, float | None]] = {}
            for skey, spec in pct_ok.items():
                lo, hi = self._norm_bounds(
                    self._parse_stat_bound_text(spec.get("min", ""), skey, is_pct=True),
                    self._parse_stat_bound_text(spec.get("max", ""), skey, is_pct=True),
                )
                if lo is not None or hi is not None:
                    parsed_pct[skey] = (lo, hi)

            if not parsed_raw and not parsed_pct:
                self._qf_allowed_uids = base_uids
                self._qf_cache_dirty = False
                self._qf_cache_sig = cur_sig
                return self._qf_allowed_uids

            stat_keys = list(dict.fromkeys((*parsed_raw.keys(), *parsed_pct.keys())))
            stat_ids = [se.STAT_ID_BY_KEY[k] for k in stat_keys]
            # Evaluate against full cohort when ANY percentile filter is active so percentiles reflect true cohort rank
            query_allowed = None if parsed_pct else base_uids
            buf = self._state.stats_query_table(
                min_mins=min_m,
                shortlist_uids=self._sl_uids,
                shortlist_only=False,
                pos_mask_filter=0,
                query="",
                stat_ids=stat_ids,
                sort_col=-4,
                sort_desc=True,
                sort_by_pct=False,
                vs_same_pos=self._vs_same_pos,
                allowed_uids=query_allowed,
            )
            parsed_buf = _unpack_stats_table_buf(buf)
            if parsed_buf is None:
                self._qf_allowed_uids = []
                self._qf_cache_dirty = False
                self._qf_cache_sig = cur_sig
                return self._qf_allowed_uids

            _tm, n_m, n_cols, uids_mv, _ages, _pos, vals_mv, pcts_mv, *_rest = parsed_buf
            base_set = set(base_uids) if (parsed_pct and base_uids is not None) else None
            raw_checks: list[tuple[int, float | None, float | None, float]] = []
            pct_checks: list[tuple[int, float | None, float | None]] = []
            for ci, skey in enumerate(stat_keys):
                if skey in parsed_raw:
                    lo, hi = parsed_raw[skey]
                    sd = se.STAT_BY_KEY.get(skey)
                    eps = 0.0 if (sd is not None and sd.fmt == "int") else 1e-5
                    raw_checks.append((ci, lo, hi, eps))
                if skey in parsed_pct:
                    lo_p, hi_p = parsed_pct[skey]
                    pct_checks.append((ci, lo_p, hi_p))

            matched: list[int] = []
            for r in range(n_m):
                uid = int(uids_mv[r])
                if base_set is not None and uid not in base_set:
                    continue
                base = r * n_cols
                ok = True
                for ci, lo, hi, eps in raw_checks:
                    fv = float(vals_mv[base + ci])
                    if not math.isfinite(fv):
                        ok = False
                        break
                    if lo is not None and fv < (lo - eps):
                        ok = False
                        break
                    if hi is not None and fv > (hi + eps):
                        ok = False
                        break
                if not ok:
                    continue
                for ci, lo_p, hi_p in pct_checks:
                    pb = int(pcts_mv[base + ci])
                    if pb == 255:
                        ok = False
                        break
                    if lo_p is not None and pb < lo_p:
                        ok = False
                        break
                    if hi_p is not None and pb > hi_p:
                        ok = False
                        break
                if ok:
                    matched.append(uid)

            self._qf_allowed_uids = matched
            self._qf_cache_dirty = False
            self._qf_cache_sig = cur_sig
        return self._qf_allowed_uids

    def _open_quick_filters(self) -> None:
        if self._state is None:
            return
        from qt_ui.dialogs import ExpandedStatisticsFiltersDialog

        dlg = ExpandedStatisticsFiltersDialog(
            self._state,
            adv_filters=dict(self._qf_adv_filters),
            qf_fields=dict(self._qf_fields),
            stat_filters={k: dict(v) for k, v in self._qf_stat_filters.items()},
            stat_pct_filters={k: dict(v) for k, v in self._qf_stat_pct_filters.items()},
            scope=self._qf_scope,
            pos_str=self._qf_pos_str,
            club_text=self._qf_club_text,
            nation_codes=list(self._qf_nation_codes),
            skills_catalog=self._skills_catalog,
            privacy=self._eff_privacy(),
            currency=self._currency,
            height_unit=self._height_unit,
            season_label=self._season_label,
            min_mins=int(self.sp_min_mins.value()),
            vs_same_pos=self._vs_same_pos,
            has_match_stats=self._has_match_stats,
            parent=self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                res = dlg.result_payload()
                if res is not None:
                    self._qf_adv_filters = dict(res.get("adv_filters") or {"gender_mode": "all"})
                    self._qf_fields = dict(res.get("fields") or {})
                    self._qf_stat_filters = {
                        str(k): dict(v) for k, v in (res.get("stat_filters") or {}).items()
                        if isinstance(v, dict)
                    }
                    self._qf_stat_pct_filters = {
                        str(k): dict(v) for k, v in (res.get("stat_pct_filters") or {}).items()
                        if isinstance(v, dict)
                    }
                    self._qf_club_text = str(res.get("club_text") or "").strip()
                    self._qf_nation_codes = [
                        str(x).strip().upper() for x in (res.get("nation_codes") or []) if str(x).strip()
                    ]
                    sc = res.get("scope")
                    self._qf_scope = str(sc) if sc in ("my_club", "all") else "all"
                    if "pos" in res:
                        self._qf_pos_str = str(res.get("pos") or "").strip()
                    if "vs_same_pos" in res:
                        want_vs = bool(res["vs_same_pos"])
                        if want_vs != self._vs_same_pos:
                            self._vs_same_pos = want_vs
                            self.btn_vs_pos.blockSignals(True)
                            self.btn_vs_pos.setChecked(want_vs)
                            self.btn_vs_pos.blockSignals(False)
                    mins_spec = self._qf_stat_filters.get("minutes")
                    if isinstance(mins_spec, dict):
                        m_lo, m_hi = self._norm_bounds(
                            self._parse_stat_bound_text(mins_spec.get("min", ""), "minutes", is_pct=False),
                            self._parse_stat_bound_text(mins_spec.get("max", ""), "minutes", is_pct=False),
                        )
                        cur_floor = int(self.sp_min_mins.value())
                        if m_lo is not None and int(m_lo) < cur_floor:
                            self.sp_min_mins.blockSignals(True)
                            self.sp_min_mins.setValue(max(0, int(m_lo)))
                            self.sp_min_mins.blockSignals(False)
                        elif m_lo is None and m_hi is not None and int(m_hi) < cur_floor:
                            self.sp_min_mins.blockSignals(True)
                            self.sp_min_mins.setValue(0)
                            self.sp_min_mins.blockSignals(False)
                    self._prune_qf_for_privacy()
                    self._qf_cache_dirty = True
                    self._qf_cache_sig = None
                    self._sync_toolbar_state()
                    self._recompute_view()
        finally:
            dlg.hide()
            dlg.deleteLater()

    def _has_low_minutes_filter(self) -> bool:
        mins_spec = self._qf_stat_filters.get("minutes")
        if not isinstance(mins_spec, dict):
            return False
        m_lo, m_hi = self._norm_bounds(
            self._parse_stat_bound_text(mins_spec.get("min", ""), "minutes", is_pct=False),
            self._parse_stat_bound_text(mins_spec.get("max", ""), "minutes", is_pct=False),
        )
        return (m_lo is not None and m_lo < 270) or (m_hi is not None and m_hi < 270)

    def _set_category(self, grp: str) -> None:
        prev_cat = self._active_cat
        self._active_cat = grp
        cols = self._active_cols_for_cat(self._active_cat)
        sc, sk, sd_f = self._default_sort_for_cols(grp, cols)
        self._set_single_sort(sc, sk, sd_f)
        if grp == "Scouting" and self.sp_min_mins.value() > 0:
            self.sp_min_mins.blockSignals(True)
            self.sp_min_mins.setValue(0)
            self.sp_min_mins.blockSignals(False)
        elif (
            prev_cat == "Scouting"
            and grp != "Scouting"
            and self._has_match_stats
            and self.sp_min_mins.value() == 0
            and not self._has_low_minutes_filter()
        ):
            self.sp_min_mins.blockSignals(True)
            self.sp_min_mins.setValue(270)
            self.sp_min_mins.blockSignals(False)
        # In scatter mode, clicking a category also updates X/Y to representative axes and clears stale bounds!
        if self._view_mode == "scatter":
            sx, sy = self._pick_default_axes(False)
            cat_defaults = {
                "General": ("minutes", "avg_rating"),
                "Attacking": ("goals_p90", "xg_p90"),
                "Passing": ("prog_pass_p90", "key_pass_p90"),
                "Defending": ("tkl_comp_p90", "interceptions_p90"),
                "Goalkeeping": ("save_pct", "xg_prev_p90"),
                "Physical": ("distance_p90", "sprints_p90"),
                "Derived": ("ga_p90", "xg_xa_p90"),
                "Scouting": (sx, sy),
            }
            if grp in cat_defaults:
                xk, yk = cat_defaults[grp]
                ix = self.cb_x.findData(xk)
                iy = self.cb_y.findData(yk)
                self.cb_x.blockSignals(True)
                self.cb_y.blockSignals(True)
                if ix >= 0:
                    self.cb_x.setCurrentIndex(ix)
                if iy >= 0:
                    self.cb_y.setCurrentIndex(iy)
                self.cb_x.blockSignals(False)
                self.cb_y.blockSignals(False)
                for le in (self.le_xmin, self.le_xmax, self.le_ymin, self.le_ymax):
                    le.clear()
        self._sync_toolbar_state()
        self._recompute_view()

    def _set_view_mode(self, mode: str) -> None:
        if mode == self._view_mode:
            self._sync_toolbar_state()
            return
        self._view_mode = mode
        if mode == "scatter":
            self.table_model.clear()
        else:
            self.scatter_widget.clear()
        self._sync_toolbar_state()
        if self._ready:
            self._recompute_view()

    def _on_display_toggles_changed(self) -> None:
        prev_vs = self._vs_same_pos
        prev_pct = self._percentiles
        self._heatmap = self.btn_heatmap.isChecked()
        self._percentiles = self.btn_pct.isChecked()
        self._vs_same_pos = self.btn_vs_pos.isChecked()
        if self._percentiles != prev_pct:
            for sk in list(self._sort_keys):
                if sk not in self._FIXED_SORT_KEYS:
                    sd = se.STAT_BY_KEY.get(sk)
                    if sd is not None and (not sd.higher_is_better or sk == "age"):
                        self._sort_dirs[sk] = not bool(self._sort_dirs.get(sk, True))
            if self._sort_keys:
                self._sort_desc = bool(self._sort_dirs.get(self._sort_keys[0], self._sort_desc))
        self._sync_toolbar_state()
        if self._vs_same_pos != prev_vs and self._qf_stat_pct_filters:
            self._qf_cache_dirty = True
            self._qf_cache_sig = None
        any_stat_sort = any(sk not in self._FIXED_SORT_KEYS for sk in self._sort_keys)
        need_recompute = (
            self._ready
            and (
                (self._vs_same_pos != prev_vs and bool(self._qf_stat_pct_filters))
                or (
                    self._view_mode == "table"
                    and (self._vs_same_pos != prev_vs or (self._percentiles != prev_pct and any_stat_sort))
                )
            )
        )
        if need_recompute:
            self._recompute_view()
        else:
            self.table_model.set_display_flags(
                heatmap=self._heatmap,
                percentiles=self._percentiles,
            )

    def _on_sl_only_toggled(self, checked: bool) -> None:
        self._sl_only = checked
        self._sync_toolbar_state()
        self._recompute_view()

    def _on_pos_pill_toggled(self, pos: str, checked: bool) -> None:
        if checked:
            self._selected_pos.add(pos)
        else:
            self._selected_pos.discard(pos)
        btn = self._pos_btns[pos]
        btn.setProperty("variant", "active" if checked else "")
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        self._recompute_view()

    def _clear_filters(self) -> None:
        self._reset_filter_widgets()
        self.sp_min_mins.blockSignals(True)
        self.sp_min_mins.setValue(270 if (self._has_match_stats and self._active_cat != "Scouting") else 0)
        self.sp_min_mins.blockSignals(False)
        if not self._has_match_stats:
            self._active_cat = "Scouting"
            xk, yk = self._pick_default_axes(False)
            self.cb_x.blockSignals(True)
            self.cb_y.blockSignals(True)
            ix = self.cb_x.findData(xk)
            iy = self.cb_y.findData(yk)
            if ix >= 0:
                self.cb_x.setCurrentIndex(ix)
            if iy >= 0:
                self.cb_y.setCurrentIndex(iy)
            self.cb_x.blockSignals(False)
            self.cb_y.blockSignals(False)
        self._sync_toolbar_state()
        self._recompute_view()

    def _swap_axes(self) -> None:
        ix = self.cb_x.currentIndex()
        iy = self.cb_y.currentIndex()
        self.cb_x.blockSignals(True)
        self.cb_y.blockSignals(True)
        self.cb_x.setCurrentIndex(iy)
        self.cb_y.setCurrentIndex(ix)
        self.cb_x.blockSignals(False)
        self.cb_y.blockSignals(False)
        xmin, xmax = self.le_xmin.text(), self.le_xmax.text()
        self.le_xmin.setText(self.le_ymin.text())
        self.le_xmax.setText(self.le_ymax.text())
        self.le_ymin.setText(xmin)
        self.le_ymax.setText(xmax)
        self._refresh_scatter_only()

    def _reset_axis_bounds(self) -> None:
        for le in (self.le_xmin, self.le_xmax, self.le_ymin, self.le_ymax):
            le.clear()
        self._refresh_scatter_only()

    def _parse_axis_bound(self, le: QLineEdit, stat_key: str) -> float | None:
        return self._parse_stat_bound_text(le.text(), stat_key, is_pct=False)

    @staticmethod
    def _norm_bounds(lo: float | None, hi: float | None) -> tuple[float | None, float | None]:
        if lo is not None and hi is not None and lo > hi:
            return hi, lo
        return lo, hi

    def _pos_mask_filter(self) -> int:
        m = 0
        for p in self._selected_pos:
            m |= se.POS_PILL_BITS.get(p, 0)
        return m

    def _recompute_view(self) -> None:
        if not self._ready or self._state is None:
            self.lbl_count.setText("0 players")
            return
        q = self.le_search.text().strip()
        min_m = int(self.sp_min_mins.value())
        pmask = self._pos_mask_filter()

        if self._view_mode == "table":
            cols = self._active_cols_for_cat(self._active_cat)
            stat_ids = [se.STAT_ID_BY_KEY[k] for k in cols if k in se.STAT_ID_BY_KEY]
            sort_specs = self._resolve_sort_specs_for_cols(cols)
            sort_col, sort_desc = sort_specs[0]
            rust_sort = sort_col - 4  # -4=name, -3=club, -2=age, -1=pos, 0..n_cols-1=stat col
            allowed_uids = self._resolve_allowed_uids()
            buf = self._state.stats_query_table(
                min_mins=min_m,
                shortlist_uids=self._sl_uids,
                shortlist_only=self._sl_only,
                pos_mask_filter=pmask,
                query=q,
                stat_ids=stat_ids,
                sort_col=rust_sort,
                sort_desc=sort_desc,
                sort_by_pct=self._percentiles,
                vs_same_pos=self._vs_same_pos,
                allowed_uids=allowed_uids,
            )
            if not self.table_model._club_colors_by_name and self._club_colors_by_name:
                self.table_model.set_club_colors(self._club_colors_by_name)
            shown, total = self.table_model.set_rust_buffer(
                buf,
                stat_keys=cols,
                heatmap=self._heatmap,
                percentiles=self._percentiles,
                shortlist_uids=self._sl_uids,
                palette=self._palette,
                currency=self._currency,
                eur_rate=self._eur_rate,
                sort_col=sort_col,
                sort_desc=sort_desc,
                sort_specs=sort_specs,
            )
            self._shown_count = shown
            self._total_count = total
            self.lbl_count.setText(f"{shown:,} players")
            self.countChanged.emit(shown, total)
            col_sig = tuple(cols)
            if col_sig != self._last_col_sig:
                self._last_col_sig = col_sig
                self._autosize_table_cols()
            self.stack.setCurrentIndex(1)
        else:
            self._refresh_scatter_only()
            self.stack.setCurrentIndex(2)

    def _autosize_table_cols(self) -> None:
        hdr = self.table_view.horizontalHeader()
        scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
        font_px = max(12, round(float(self._palette.get("font_pt", 11)) * 1.24 * scale))
        f_cell = QFont(self.table_view.font())
        f_cell.setPixelSize(font_px)
        fm = QFontMetrics(f_cell)
        f_bold = QFont(f_cell)
        f_bold.setBold(True)
        fm_b = QFontMetrics(f_bold)
        sample_n = min(self.table_model.rowCount(), 120)

        def _fit_text_col(col_idx: int, min_w: int, max_w: int, extra_px: int, use_bold: bool = False) -> int:
            h_txt = str(
                self.table_model.headerData(col_idx, Qt.Orientation.Horizontal, ROLE_STATS_BASE_LABEL)
                or self.table_model.headerData(col_idx, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
                or ""
            )
            w_hdr = fm_b.horizontalAdvance(f"{h_txt} ▼1") + 16
            meas = fm_b if use_bold else fm
            ws: list[int] = []
            for r in range(sample_n):
                idx_rc = self.table_model.index(r, col_idx)
                txt = str(self.table_model.data(idx_rc, Qt.ItemDataRole.DisplayRole) or "")
                if txt and txt != "—":
                    loan_pad = round(48 * scale) if (col_idx == 0 and self.table_model.data(idx_rc, ROLE_STATS_ON_LOAN)) else 0
                    ws.append(meas.horizontalAdvance(txt) + extra_px + loan_pad)
            if ws:
                ws.sort()
                p92 = ws[min(len(ws) - 1, int(len(ws) * 0.92))]
                target = max(w_hdr, p92)
            else:
                target = w_hdr
            return max(min_w, min(max_w, target))

        self.table_view.setColumnWidth(0, _fit_text_col(0, round(128 * scale), round(220 * scale), 26, use_bold=True))
        self.table_view.setColumnWidth(1, _fit_text_col(1, round(86 * scale), round(180 * scale), 34, use_bold=True))
        self.table_view.setColumnWidth(2, _fit_text_col(2, round(46 * scale), round(92 * scale), 14, use_bold=False))
        self.table_view.setColumnWidth(3, _fit_text_col(3, round(62 * scale), round(128 * scale), 16, use_bold=False))
        for c in range(4, self.table_model.columnCount()):
            self.table_view.setColumnWidth(c, _fit_text_col(c, round(68 * scale), round(145 * scale), 18, use_bold=False))
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)

    def _refresh_scatter_only(self) -> None:
        if not self._ready or self._state is None:
            return
        xk = str(self.cb_x.currentData() or "goals_p90")
        yk = str(self.cb_y.currentData() or "xg_p90")
        xmin, xmax = self._norm_bounds(self._parse_axis_bound(self.le_xmin, xk), self._parse_axis_bound(self.le_xmax, xk))
        ymin, ymax = self._norm_bounds(self._parse_axis_bound(self.le_ymin, yk), self._parse_axis_bound(self.le_ymax, yk))
        allowed_uids = self._resolve_allowed_uids()
        buf = self._state.stats_query_scatter(
            min_mins=int(self.sp_min_mins.value()),
            shortlist_uids=self._sl_uids,
            shortlist_only=self._sl_only,
            pos_mask_filter=self._pos_mask_filter(),
            query=self.le_search.text().strip(),
            x_stat=se.STAT_ID_BY_KEY.get(xk, 12),
            y_stat=se.STAT_ID_BY_KEY.get(yk, 14),
            xmin=xmin,
            xmax=xmax,
            ymin=ymin,
            ymax=ymax,
            allowed_uids=allowed_uids,
        )
        shown, total = self.scatter_widget.set_rust_buffer(
            buf,
            palette=self._palette,
            x_key=xk,
            y_key=yk,
            shortlist_uids=self._sl_uids,
            currency=self._currency,
            eur_rate=self._eur_rate,
        )
        self._shown_count = shown
        self._total_count = total
        self.lbl_count.setText(f"{shown:,} players")
        self.countChanged.emit(shown, total)

    def _col_key_for_table_section(self, col: int) -> str | None:
        if col < 0 or col >= self.table_model.columnCount():
            return None
        if col < 4:
            return self._FIXED_SORT_KEYS[col]
        si = col - 4
        cols = self.table_model._stat_keys
        if 0 <= si < len(cols):
            return cols[si]
        return None

    def _on_table_header_clicked(self, col: int) -> None:
        self._on_table_header_sort(col, False)

    def _on_table_header_sort(self, col: int, is_ctrl: bool) -> None:
        clicked_key = self._col_key_for_table_section(col)
        if not clicked_key:
            return
        if is_ctrl:
            if clicked_key in self._sort_keys:
                self._sort_dirs[clicked_key] = not bool(self._sort_dirs.get(clicked_key, self._default_dir_for_key(clicked_key)))
            else:
                self._sort_keys.append(clicked_key)
                self._sort_dirs[clicked_key] = self._default_dir_for_key(clicked_key)
            if self._sort_keys:
                self._sort_key = self._sort_keys[0]
                self._sort_desc = bool(self._sort_dirs.get(self._sort_key, True))
        else:
            if len(self._sort_keys) == 1 and self._sort_keys[0] == clicked_key:
                new_desc = not bool(self._sort_dirs.get(clicked_key, True))
            else:
                new_desc = self._default_dir_for_key(clicked_key)
            self._set_single_sort(col, clicked_key, new_desc)
        self._recompute_view()

    def _on_table_header_sort_remove(self, col: int) -> None:
        clicked_key = self._col_key_for_table_section(col)
        if not clicked_key or clicked_key not in self._sort_keys:
            return
        if len(self._sort_keys) <= 1:
            return
        self._sort_keys = [k for k in self._sort_keys if k != clicked_key]
        self._sort_dirs.pop(clicked_key, None)
        if self._sort_keys:
            self._sort_key = self._sort_keys[0]
            self._sort_desc = bool(self._sort_dirs.get(self._sort_key, True))
        self._recompute_view()

    def _open_edit_stats_columns(self) -> None:
        from qt_ui.dialogs import EditStatsColumnsDialog

        eff_priv = self._eff_privacy()
        cur_cols = self._active_cols_for_cat(self._active_cat)
        catalog: list[tuple[str, str, str, str]] = []
        for sd in se.STAT_DEFS:
            if not _stat_allowed(sd.key, eff_priv):
                continue
            catalog.append((sd.key, f"{sd.label}  ({sd.short})", sd.group, f"{sd.label} [{sd.group}]"))
        presets: list[tuple[str, list[str]]] = []
        def_cat = [k for k in se.TABLE_PRESET_COLS.get(self._active_cat, ()) if _stat_allowed(k, eff_priv)]
        if def_cat:
            presets.append((f"Default ({self._active_cat})", def_cat))
        for g in se.STAT_GROUPS:
            gcols = [k for k in se.TABLE_PRESET_COLS.get(g, ()) if _stat_allowed(k, eff_priv)]
            if gcols and g != self._active_cat:
                presets.append((g, gcols))
        dlg = EditStatsColumnsDialog(
            catalog=catalog,
            visible_keys=cur_cols,
            presets=presets,
            category_label=self._active_cat,
            palette=self._palette,
            parent=self.window() or self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                chosen = [k for k in dlg.result_columns() if k in se.STAT_BY_KEY and _stat_allowed(k, eff_priv)]
                if chosen:
                    self._set_custom_cols_for_active_cat(chosen)
        finally:
            dlg.hide()
            dlg.deleteLater()

    def _set_custom_cols_for_active_cat(self, cols: list[str]) -> None:
        eff_priv = self._eff_privacy()
        clean = list(dict.fromkeys(k for k in cols if k in se.STAT_BY_KEY))
        if not clean:
            return
        full_default = list(se.TABLE_PRESET_COLS.get(self._active_cat, ()))
        # Always preserve currently privacy-/archive-hidden columns from prior config BEFORE comparing against
        # full_default so temporary masking or archived-season edits never wipe saved pressure/CA/PA columns.
        prev_raw = list(self._custom_cat_cols.get(self._active_cat) or full_default)
        merged = list(clean)
        for idx_h, hk in enumerate(prev_raw):
            if hk in se.STAT_BY_KEY and not _stat_allowed(hk, eff_priv) and hk not in merged:
                merged.insert(min(idx_h, len(merged)), hk)
        if merged == full_default:
            self._custom_cat_cols.pop(self._active_cat, None)
        else:
            self._custom_cat_cols[self._active_cat] = merged
        _save_stats_col_prefs(self._custom_cat_cols)
        self._last_col_sig = ()
        self._sync_toolbar_state()
        if self._ready and self._view_mode == "table":
            self._recompute_view()

    def _reset_active_cat_cols(self) -> None:
        self._custom_cat_cols.pop(self._active_cat, None)
        _save_stats_col_prefs(self._custom_cat_cols)
        self._last_col_sig = ()
        self._sync_toolbar_state()
        if self._ready and self._view_mode == "table":
            self._recompute_view()

    def _on_table_header_context(self, col: int, gpos: QPoint) -> None:
        clicked_key = self._col_key_for_table_section(col)
        col_lbl = str(self.table_model._base_header_label(col)) if 0 <= col < self.table_model.columnCount() else ""
        cur_cols = self._active_cols_for_cat(self._active_cat)
        menu = QMenu(self)
        try:
            a_edit = menu.addAction(stats_columns_icon(self._palette, 15), "Edit Statistics Columns…")
            a_rem_sort = None
            a_clear_ms = None
            if len(self._sort_keys) > 1:
                menu.addSeparator()
                if clicked_key and clicked_key in self._sort_keys:
                    a_rem_sort = menu.addAction(f"Remove '{col_lbl}' from Multi-Sort")
                a_clear_ms = menu.addAction("Clear Multi-Sort (Keep Primary)")
            a_hide = None
            if col >= 4 and clicked_key in cur_cols and len(cur_cols) > 1:
                menu.addSeparator()
                a_hide = menu.addAction(f"Hide '{col_lbl}' Column")
            menu.addSeparator()
            a_fit = menu.addAction("Auto-Fit Column Widths")
            a_reset = None
            if self._active_cat in self._custom_cat_cols:
                a_reset = menu.addAction(f"Reset '{self._active_cat}' Columns to Default")
            chosen = menu.exec(gpos)
            if chosen == a_edit:
                self._open_edit_stats_columns()
            elif a_rem_sort is not None and chosen == a_rem_sort:
                self._on_table_header_sort_remove(col)
            elif a_clear_ms is not None and chosen == a_clear_ms:
                pk = self._sort_keys[0]
                pdesc = bool(self._sort_dirs.get(pk, True))
                self._sort_keys = [pk]
                self._sort_dirs = {pk: pdesc}
                self._sort_key = pk
                self._sort_desc = pdesc
                self._recompute_view()
            elif a_hide is not None and chosen == a_hide and clicked_key:
                self._set_custom_cols_for_active_cat([k for k in cur_cols if k != clicked_key])
            elif chosen == a_fit:
                self._autosize_table_cols()
            elif a_reset is not None and chosen == a_reset:
                self._reset_active_cat_cols()
        finally:
            menu.hide()
            menu.deleteLater()

    def _on_table_row_clicked(self, row: int) -> None:
        uid = self.table_model.row_uid(row)
        if uid > 0:
            self.openStatsModalRequested.emit(uid)

    def _on_table_row_ctrl_clicked(self, row: int) -> None:
        uid = self.table_model.row_uid(row)
        if uid > 0:
            self.shortlistToggled.emit(uid, self.table_model.row_name(row))

    def _on_table_row_right_clicked(self, row: int, gpos: QPoint) -> None:
        uid = self.table_model.row_uid(row)
        if uid <= 0:
            return
        name = self.table_model.row_name(row)
        in_sl = uid in self._sl_uids
        menu = QMenu(self)
        try:
            a_stats = menu.addAction("Open Player Stats & Radar")
            a_drawer = menu.addAction("Open Side Panel")
            a_sl = menu.addAction("★ Remove from Shortlist" if in_sl else "☆ Add to Shortlist")
            menu.addSeparator()
            a_copy = menu.addAction(f"Copy '{name}'")
            chosen = menu.exec(gpos)
            if chosen == a_stats:
                self.openStatsModalRequested.emit(uid)
            elif chosen == a_drawer:
                self.openDrawerRequested.emit(uid)
            elif chosen == a_sl:
                self.shortlistToggled.emit(uid, name)
            elif chosen == a_copy:
                self.copyNameRequested.emit(name)
        finally:
            menu.hide()
            menu.deleteLater()

    def _export_csv(self) -> None:
        if self._search_timer.isActive():
            self._search_timer.stop()
            self._recompute_view()
        if not self._ready or self._state is None or self._shown_count <= 0:
            QMessageBox.information(self, "Export Statistics CSV", "No players in the current statistics view to export.")
            return
        is_scatter = self._view_mode == "scatter"
        eff_priv = self._eff_privacy()
        xk = str(self.cb_x.currentData() or "goals_p90")
        yk = str(self.cb_y.currentData() or "xg_p90")
        season_slug = ""
        if self._season_key == "all":
            season_slug = "_all_seasons"
        elif self._season_key.startswith("year:"):
            yr_part = self._season_key[5:].strip()
            if yr_part:
                season_slug = f"_{yr_part}"
        def_stem = (
            f"fm27_scatter_{xk}_vs_{yk}{season_slug}"
            if is_scatter
            else f"fm27_stats_{self._active_cat.lower()}{season_slug}"
        )
        try:
            import ui as core_ui
            exp_dir = core_ui.ensure_export_subdir("shortlists" if self._sl_only else "statistics")
        except Exception:
            exp_dir = Path.home()
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Export Statistics CSV",
            str(exp_dir / f"{def_stem}.csv"),
            "CSV Files (*.csv)",
        )
        if not dest:
            return
        sort_specs_exp: list[tuple[int, bool]] = []
        if is_scatter:
            cols = [k for k in dict.fromkeys((xk, yk, "minutes")) if _stat_allowed(k, eff_priv)]
            eff_sort_col = 0
            eff_sort_desc = True
            eff_by_pct = False
            xmin, xmax = self._norm_bounds(self._parse_axis_bound(self.le_xmin, xk), self._parse_axis_bound(self.le_xmax, xk))
            ymin, ymax = self._norm_bounds(self._parse_axis_bound(self.le_ymin, yk), self._parse_axis_bound(self.le_ymax, yk))
            # Quantize bounds to f32 to match Rust stats_query_scatter f32 comparisons on exact decimal bounds
            def _q32(v: float | None) -> float | None:
                if v is None:
                    return None
                try:
                    return float(struct.unpack("<f", struct.pack("<f", float(v)))[0])
                except (OverflowError, ValueError):
                    return v
            xmin, xmax, ymin, ymax = _q32(xmin), _q32(xmax), _q32(ymin), _q32(ymax)
        else:
            cols = self._active_cols_for_cat(self._active_cat)
            sort_specs_exp = self._resolve_sort_specs_for_cols(cols)
            sc, sd_flag = sort_specs_exp[0]
            eff_sort_col = sc - 4
            eff_sort_desc = sd_flag
            eff_by_pct = self._percentiles
            xmin = xmax = ymin = ymax = None

        stat_ids = [se.STAT_ID_BY_KEY[k] for k in cols if k in se.STAT_ID_BY_KEY]
        allowed_uids = self._resolve_allowed_uids()
        buf = self._state.stats_query_table(
            min_mins=int(self.sp_min_mins.value()),
            shortlist_uids=self._sl_uids,
            shortlist_only=self._sl_only,
            pos_mask_filter=self._pos_mask_filter(),
            query=self.le_search.text().strip(),
            stat_ids=stat_ids,
            sort_col=eff_sort_col,
            sort_desc=eff_sort_desc,
            sort_by_pct=eff_by_pct,
            vs_same_pos=self._vs_same_pos,
            allowed_uids=allowed_uids,
        )
        parsed = _unpack_stats_table_buf(buf)
        if parsed is None:
            QMessageBox.warning(self, "Export Failed", "No statistics data was available to export.")
            return
        (
            _tm, n_m, n_cols, uids_mv, ages_mv, pos_mv,
            vals_mv, pcts_mv, name_offs, names_mv, club_offs, clubs_mv,
        ) = parsed
        exp_order = (
            _compute_stats_row_order(parsed, sort_specs_exp, percentiles=self._percentiles)
            if (not is_scatter and len(sort_specs_exp) > 1)
            else None
        )

        use_pct_export = (not is_scatter) and self._percentiles
        col_headers = []
        for k in cols:
            lbl = se.STAT_BY_KEY[k].label if k in se.STAT_BY_KEY else k
            if use_pct_export:
                lbl = f"{lbl} (Pct)"
            elif k in se.STAT_BY_KEY and se.STAT_BY_KEY[k].fmt == "money":
                lbl = f"{lbl} ({self._currency})"
            col_headers.append(lbl)
        headers = ["UID", "Name", "Club", "Age", "Positions", "Shortlisted", "Season"] + col_headers
        season_tag = self._season_label or "Current Season"
        x_ci = cols.index(xk) if (is_scatter and xk in cols) else -1
        y_ci = cols.index(yk) if (is_scatter and yk in cols) else -1
        out_rows: list[list[Any]] = []
        try:
            row_iter = exp_order if exp_order is not None else range(n_m)
            for r in row_iter:
                base = r * n_cols
                if is_scatter and x_ci >= 0 and y_ci >= 0:
                    fx = float(vals_mv[base + x_ci])
                    fy = float(vals_mv[base + y_ci])
                    if not (math.isfinite(fx) and math.isfinite(fy)):
                        continue
                    if xmin is not None and fx < xmin:
                        continue
                    if xmax is not None and fx > xmax:
                        continue
                    if ymin is not None and fy < ymin:
                        continue
                    if ymax is not None and fy > ymax:
                        continue
                uid = int(uids_mv[r])
                nm = bytes(names_mv[name_offs[r] : name_offs[r + 1]]).decode("utf-8", errors="replace")
                cl = bytes(clubs_mv[club_offs[r] : club_offs[r + 1]]).decode("utf-8", errors="replace")
                ag = "" if ages_mv[r] == 0xFF else int(ages_mv[r])
                pos_s = decode_pos_mask(int(pos_mv[r]))
                row: list[Any] = [uid, nm, cl, ag, pos_s, "Yes" if uid in self._sl_uids else "", season_tag]
                for ci in range(n_cols):
                    if use_pct_export:
                        pb = int(pcts_mv[base + ci])
                        row.append("" if pb == 255 else pb)
                    else:
                        fv = float(vals_mv[base + ci])
                        if not math.isfinite(fv):
                            row.append("")
                        else:
                            k = cols[ci] if ci < len(cols) else ""
                            sd = se.STAT_BY_KEY.get(k)
                            if sd and sd.fmt == "money":
                                row.append(se.format_stat_value(k, fv, currency=self._currency, eur_rate=self._eur_rate))
                            else:
                                row.append(round(fv, 3))
                out_rows.append(row)
            if not out_rows:
                empty_msg = (
                    "No players match the current axis bounds to export."
                    if is_scatter
                    else "No players match the current filters to export."
                )
                QMessageBox.information(self, "Export Statistics CSV", empty_msg)
                return
            with open(dest, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(headers)
                w.writerows(out_rows)
            QMessageBox.information(self, "Export Complete", f"Exported {len(out_rows):,} players to:\n{dest}")
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))
