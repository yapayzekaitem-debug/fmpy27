# language: Python 3.11+, file: logic/qt_ui/clubs_view.py, target: Native Rust-backed Clubs Analytics Workspace (Most Valuable, League, Nation, Managers, Squad Stats) & Club Detail Dialog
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
    QCoreApplication,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QSettings,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QMouseEvent, QPainter, QPalette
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
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import analyze as core_analyze
from qt_ui.columns import format_height, format_loan_tooltip_html, nation_display_name
from qt_ui.theme import (
    CLUB_COLOR_NONE,
    _srgb_rel_lum,
    ability_color,
    club_badge_pixmap,
    club_cell_fg_color,
    club_row_bg_color,
    compute_loan_badge_layout,
    flag_pixmap,
    hide_tooltip_if_left,
    hide_tooltip_now,
    install_scrollable_combo,
    loan_badge_hit_rect,
    loan_cell_tint_color,
    paint_name_with_loan_badge,
    resolve_club_rgb_pair,
    resolve_palette,
    score_color,
    stat_color,
)

ROLE_SQUAD_ON_LOAN = int(Qt.ItemDataRole.UserRole) + 16
ROLE_SQUAD_ON_LOAN_CELL = int(Qt.ItemDataRole.UserRole) + 17


class _SquadNameDelegate(QStyledItemDelegate):
    """Paints a crisp [LOAN] badge right beside loaned player names in the Club Squad roster."""

    def __init__(self, palette: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette

    def loan_badge_rect(self, option: QStyleOptionViewItem, index: QModelIndex) -> QRect | None:
        """Return viewport-coordinate hit rect for a loaned player's Name-cell Loan badge, or None."""
        if not index.isValid() or not index.data(ROLE_SQUAD_ON_LOAN):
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
        if not index.data(ROLE_SQUAD_ON_LOAN):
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


class _SquadTableWidget(QTableWidget):
    """QTableWidget with instant 0 ms Loan-badge hover overlay and 0 ms tooltip dismissal."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._last_tip_cell: tuple[int, int] = (-1, -1)
        self._loan_badge_hover: tuple[int, int] | None = None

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
        if idx.isValid() and QApplication.activePopupWidget() is None:
            if idx.data(ROLE_SQUAD_ON_LOAN):
                loan_hit = self._loan_badge_hit_rect(idx)
            elif idx.data(ROLE_SQUAD_ON_LOAN_CELL):
                loan_hit = self.visualRect(idx)

        if loan_hit is not None and loan_hit.contains(pt):
            if self._loan_badge_hover != cell or not QToolTip.isVisible():
                self._loan_badge_hover = cell
                tip = idx.data(Qt.ItemDataRole.ToolTipRole)
                if tip:
                    anchor = self.viewport().mapToGlobal(QPoint(loan_hit.left(), loan_hit.center().y()))
                    QToolTip.showText(anchor, str(tip), self.viewport(), loan_hit)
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
        super().mousePressEvent(event)

_CLUB_REC_STRUCT = struct.Struct("<6q3i3I8f3hH4B2I")
_CLUB_REC_SIZE = _CLUB_REC_STRUCT.size  # 124 bytes
_I64_MIN = -(1 << 63)
_LIVE_PTS_NONE = -32768  # i16::MIN sentinel from Rust clubs.rs

# (col_key, header_label, rust_sort_col, default_desc, default_width, align_right, privacy_gate)
_CLUB_COL_SPECS: tuple[tuple[str, str, int, bool, int, bool, str], ...] = (
    ("club", "Club", 0, False, 205, False, ""),
    ("nation", "Nation", 1, False, 136, False, ""),
    ("league", "League", 2, False, 148, False, ""),
    ("pos", "Pos", 3, False, 74, True, ""),
    ("manager", "Manager", 4, False, 168, False, ""),
    ("mgr_ca", "Mgr CA", 5, True, 74, True, "ca"),
    ("squad", "Squad", 6, True, 66, True, ""),
    ("total_value", "Squad Value", 7, True, 114, True, ""),
    ("avg_value", "Avg Value", 8, True, 102, True, ""),
    ("wage_yr", "Wage/yr", 9, True, 108, True, ""),
    ("reputation", "Rep", 10, True, 74, True, "rep"),
    ("avg_age", "Avg Age", 11, False, 74, True, ""),
    ("avg_ca", "Avg CA", 12, True, 74, True, "ca"),
    ("top11_ca", "Top 11 CA", 13, True, 86, True, "ca"),
    ("avg_pa", "Avg PA", 14, True, 74, True, "pa"),
    ("avg_proj_ca", "Proj CA", 15, True, 78, True, "proj"),
    ("avg_ip", "Avg IP", 16, True, 74, True, "dwrs"),
    ("avg_oop", "Avg OOP", 17, True, 78, True, "dwrs"),
    ("wonderkids", "U21 WK", 18, True, 76, True, "pa"),
    ("avg_rating", "AvgR", 19, True, 68, True, ""),
    ("total_goals", "Goals", 20, True, 68, True, ""),
    ("balance", "Balance", 21, True, 106, True, ""),
    ("transfer_budget", "Trans. Budget", 22, True, 114, True, ""),
    ("top_player", "Star Player", 23, False, 162, False, ""),
)


def _is_light(pal: dict[str, Any]) -> bool:
    return str(pal.get("key") or "").lower() == "daylight"


def _col_allowed_by_privacy(gate: str, privacy: dict[str, Any], *, is_own_club: bool = False) -> bool:
    if not gate or not privacy:
        return True
    if gate == "ca":
        return not bool(privacy.get("hide_ca"))
    if gate == "pa":
        return not bool(privacy.get("hide_pa"))
    if gate == "proj":
        return not bool(privacy.get("hide_proj_ca"))
    if gate == "rep":
        return not bool(privacy.get("hide_reputation"))
    if gate == "dev":
        return not bool(privacy.get("hide_dev_pct"))
    if gate == "gap":
        return not bool(privacy.get("hide_gap") or privacy.get("hide_ca") or privacy.get("hide_pa"))
    if gate == "dwrs":
        if privacy.get("attribute_masking_mode", "off") != "off" and privacy.get("mask_hide_unscouted_ratings"):
            return bool(is_own_club and privacy.get("mask_allow_own_club", True))
    return True


# Squad Roster customizable column catalog (auto-remembered via QSettings without config save/load)
# (key, header_label, align_right, default_width, privacy_gate, query_col)
_SQUAD_COL_CATALOG: tuple[tuple[str, str, bool, int, str, str], ...] = (
    ("name", "Player", False, 178, "", "name"),
    ("nation", "Country", False, 136, "", "nation"),
    ("positions", "Positions", False, 118, "", "positions"),
    ("age", "Age", True, 54, "", "age"),
    ("value", "Value", True, 98, "", "value"),
    ("wage_yr", "Wage/yr", True, 98, "", "wage_yr"),
    ("contract_end", "Expires", False, 92, "", "contract_end"),
    ("ca", "CA", True, 56, "ca", "ca"),
    ("pa", "PA", True, 56, "pa", "pa"),
    ("proj_ca", "Proj CA", True, 70, "proj", "proj_ca"),
    ("best_ip_score", "Best IP", True, 70, "dwrs", "best_ip_score"),
    ("best_oop_score", "Best OOP", True, 74, "dwrs", "best_oop_score"),
    ("apps", "Apps", True, 56, "", "apps"),
    ("goals", "Goals", True, 58, "", "goals"),
    ("avg_rating", "AvgR", True, 62, "", "avg_rating"),
    ("assists", "Assists", True, 62, "", "assists"),
    ("caps", "Caps", True, 54, "", "caps"),
    ("wage_wk", "Wage/wk", True, 92, "", "wage_wk"),
    ("release_clause", "Rel. Clause", True, 102, "", "release_clause"),
    ("dev_pct", "Dev %", True, 66, "dev", "dev_pct"),
    ("gap", "Gap", True, 56, "gap", "gap"),
    ("squad_status", "Squad Status", False, 118, "", "squad_status"),
    ("height_cm", "Height", True, 74, "", "height_cm"),
    ("on_loan", "Loan", False, 64, "", "on_loan"),
)
_SQUAD_COL_BY_KEY: dict[str, tuple[str, str, bool, int, str, str]] = {c[0]: c for c in _SQUAD_COL_CATALOG}
_DEFAULT_SQUAD_COLS: tuple[str, ...] = (
    "name", "nation", "positions", "age", "value", "wage_yr", "contract_end",
    "ca", "pa", "proj_ca", "best_ip_score", "best_oop_score", "apps", "goals", "avg_rating",
)
_SQUAD_QSETTINGS_ORG = "FMPY27"
_SQUAD_QSETTINGS_APP = "FMPY27"
_SQUAD_COLS_PREF_KEY = "club_squad/columns_v1"
_SQUAD_WIDTHS_PREF_KEY = "club_squad/widths_v1"


def _load_squad_col_prefs() -> tuple[list[str], dict[str, int]]:
    qs = QSettings(_SQUAD_QSETTINGS_ORG, _SQUAD_QSETTINGS_APP)
    raw_cols = qs.value(_SQUAD_COLS_PREF_KEY, "")
    raw_w = qs.value(_SQUAD_WIDTHS_PREF_KEY, "")
    # Graceful one-way migration fallback from legacy FMPYTHONSCOUT QSettings namespace
    if not (isinstance(raw_cols, str) and raw_cols.strip()) and not (isinstance(raw_w, str) and raw_w.strip()):
        legacy_qs = QSettings("FMPYTHONSCOUT", "FMPYTHONSCOUT")
        raw_cols = legacy_qs.value(_SQUAD_COLS_PREF_KEY, "")
        raw_w = legacy_qs.value(_SQUAD_WIDTHS_PREF_KEY, "")
    cols_out: list[str] = list(_DEFAULT_SQUAD_COLS)
    if isinstance(raw_cols, str) and raw_cols.strip():
        try:
            parsed = json.loads(raw_cols)
            if isinstance(parsed, list):
                clean = [str(k) for k in parsed if str(k) in _SQUAD_COL_BY_KEY]
                # Deduplicate preserving order; Player column is always required
                dedup = list(dict.fromkeys(clean))
                if "name" not in dedup:
                    dedup.insert(0, "name")
                if dedup:
                    cols_out = dedup
        except Exception:
            pass
    widths_out: dict[str, int] = {}
    if isinstance(raw_w, str) and raw_w.strip():
        try:
            parsed_w = json.loads(raw_w)
            if isinstance(parsed_w, dict):
                for k, v in parsed_w.items():
                    if str(k) in _SQUAD_COL_BY_KEY and isinstance(v, (int, float)) and not isinstance(v, bool):
                        iv = int(round(v))
                        if 36 <= iv <= 640:
                            widths_out[str(k)] = iv
        except Exception:
            pass
    return cols_out, widths_out


def _save_squad_col_prefs(cols: list[str], widths: dict[str, int]) -> None:
    qs = QSettings(_SQUAD_QSETTINGS_ORG, _SQUAD_QSETTINGS_APP)
    dedup = list(dict.fromkeys(k for k in cols if k in _SQUAD_COL_BY_KEY))
    if "name" not in dedup:
        dedup.insert(0, "name")
    clean_w = {k: int(v) for k, v in widths.items() if k in _SQUAD_COL_BY_KEY and 36 <= int(v) <= 640}
    qs.setValue(_SQUAD_COLS_PREF_KEY, json.dumps(dedup, separators=(",", ":")))
    qs.setValue(_SQUAD_WIDTHS_PREF_KEY, json.dumps(clean_w, separators=(",", ":")))
    qs.sync()


def _unpack_clubs_buf(buf: bytes) -> dict[str, Any] | None:
    """Validate and zero-copy unpack a Rust fm_cs_clubs_query binary buffer."""
    if len(buf) < 16:
        return None
    try:
        total_clubs, n_m, n_loaded, _pad = struct.unpack_from("<IIII", buf, 0)
        off = 16
        rec_bytes = n_m * _CLUB_REC_SIZE
        if off + rec_bytes > len(buf):
            return None
        rec_start = off
        off += rec_bytes
        mv = memoryview(buf)
        arenas: list[tuple[memoryview, memoryview]] = []
        for _ in range(6):
            need_o = (n_m + 1) * 4
            if off + need_o + 4 > len(buf):
                return None
            offs_mv = mv[off : off + need_o].cast("I")
            off += need_o
            slen = struct.unpack_from("<I", buf, off)[0]
            off += 4
            if off + slen > len(buf):
                return None
            data_mv = mv[off : off + slen]
            off += slen
            arenas.append((offs_mv, data_mv))
        return {
            "buf": buf,
            "total_clubs": int(total_clubs),
            "n_rows": int(n_m),
            "n_loaded": int(n_loaded),
            "rec_start": rec_start,
            "arenas": arenas,  # 0=name, 1=nation_name, 2=nation_key, 3=league_name, 4=manager_name, 5=top_player_name
        }
    except Exception:
        return None


def _read_arena_str(arenas: list[tuple[memoryview, memoryview]], idx_arena: int, row: int) -> str:
    offs, data = arenas[idx_arena]
    s = int(offs[row])
    e = int(offs[row + 1])
    if e <= s:
        return ""
    return bytes(data[s:e]).decode("utf-8", errors="replace")


def _unpack_club_row_dict(parsed: dict[str, Any], row: int) -> dict[str, Any] | None:
    if row < 0 or row >= parsed["n_rows"]:
        return None
    buf = parsed["buf"]
    rec_off = parsed["rec_start"] + row * _CLUB_REC_SIZE
    (
        club_uid, total_value, avg_value, total_wage_yr, balance, transfer_budget,
        reputation, nation_id, mgr_nation_id,
        squad_count, total_goals, top_player_uid,
        avg_age, avg_ca, top11_ca, avg_pa, avg_proj_ca, avg_ip, avg_oop, avg_rating,
        display_pos, live_pts, mgr_ca,
        wonderkids, mgr_age, academy, youth_rec, flags,
        bg_rgb, fg_rgb,
    ) = _CLUB_REC_STRUCT.unpack_from(buf, rec_off)
    arenas = parsed["arenas"]
    return {
        "club_uid": int(club_uid),
        "name": _read_arena_str(arenas, 0, row),
        "nation_name": _read_arena_str(arenas, 1, row),
        "nation_key": _read_arena_str(arenas, 2, row),
        "league_name": _read_arena_str(arenas, 3, row),
        "manager_name": _read_arena_str(arenas, 4, row),
        "top_player_name": _read_arena_str(arenas, 5, row),
        "total_value": int(total_value),
        "avg_value": int(avg_value),
        "total_wage_yr": int(total_wage_yr),
        "balance": None if balance == _I64_MIN else int(balance),
        "transfer_budget": None if transfer_budget == _I64_MIN else int(transfer_budget),
        "reputation": None if reputation < 0 else int(reputation),
        "nation_id": int(nation_id),
        "mgr_nation_id": int(mgr_nation_id),
        "squad_count": int(squad_count),
        "total_goals": int(total_goals),
        "top_player_uid": int(top_player_uid),
        "avg_age": float(avg_age) if math.isfinite(avg_age) else None,
        "avg_ca": float(avg_ca) if math.isfinite(avg_ca) else None,
        "top11_ca": float(top11_ca) if math.isfinite(top11_ca) else None,
        "avg_pa": float(avg_pa) if math.isfinite(avg_pa) else None,
        "avg_proj_ca": float(avg_proj_ca) if math.isfinite(avg_proj_ca) else None,
        "avg_ip": float(avg_ip) if math.isfinite(avg_ip) else None,
        "avg_oop": float(avg_oop) if math.isfinite(avg_oop) else None,
        "avg_rating": float(avg_rating) if math.isfinite(avg_rating) else None,
        "display_pos": None if display_pos <= 0 else int(display_pos),
        "live_pts": None if live_pts == _LIVE_PTS_NONE else int(live_pts),
        "mgr_ca": None if mgr_ca < 0 else int(mgr_ca),
        "wonderkids": None if wonderkids == 0xFFFF else int(wonderkids),
        "mgr_age": None if mgr_age == 255 else int(mgr_age),
        "academy": None if academy == 0 else int(academy),
        "youth_rec": None if youth_rec == 0 else int(youth_rec),
        "flags": int(flags),
        "bg_rgb": int(bg_rgb),
        "fg_rgb": int(fg_rgb),
        "is_managed": bool(flags & 1),
        "has_loaded_league": bool(flags & 2),
        "is_human_manager": bool(flags & 4),
    }


def _fmt_money(val: int | float | None, currency: str, eur_rate: float, *, zero_dash: bool = True) -> str:
    if val is None or isinstance(val, bool):
        return "—"
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(fv):
        return "—"
    if fv == 0.0:
        return "—" if zero_dash else (core_analyze.format_money_in_currency(0, currency, eur_rate) or "0")
    if fv < 0.0:
        s = core_analyze.format_money_in_currency(-fv, currency, eur_rate)
        return f"-{s}" if s else "—"
    return core_analyze.format_money_in_currency(fv, currency, eur_rate) or "—"


def _fmt_signed_money(val: int | None, currency: str, eur_rate: float) -> str:
    return _fmt_money(val, currency, eur_rate, zero_dash=False)


# ─────────────────────────────────────────────────────────────────────
# 1. Zero-Dict Virtualized Clubs Table Model
# ─────────────────────────────────────────────────────────────────────
class _ClubsTableModel(QAbstractTableModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._parsed: dict[str, Any] | None = None
        self._cols: list[tuple[str, str, int, bool, int, bool, str]] = list(_CLUB_COL_SPECS)
        self._palette: dict[str, Any] = resolve_palette(None)
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._sort_rust_col: int = 7
        self._sort_desc: bool = True

    def clear(self) -> None:
        self.beginResetModel()
        self._parsed = None
        self.endResetModel()

    def set_visible_columns(self, privacy: dict[str, Any]) -> None:
        new_cols = [c for c in _CLUB_COL_SPECS if _col_allowed_by_privacy(c[6], privacy)]
        if new_cols != self._cols:
            self.beginResetModel()
            self._cols = new_cols
            self.endResetModel()

    def set_rust_buffer(
        self,
        buf: bytes,
        *,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        privacy: dict[str, Any],
        sort_rust_col: int,
        sort_desc: bool,
    ) -> tuple[int, int, int]:
        parsed = _unpack_clubs_buf(buf)
        new_cols = [c for c in _CLUB_COL_SPECS if _col_allowed_by_privacy(c[6], privacy)]
        self.beginResetModel()
        self._parsed = parsed
        self._cols = new_cols
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self._sort_rust_col = sort_rust_col
        self._sort_desc = sort_desc
        self.endResetModel()
        if parsed is None:
            return 0, 0, 0
        return parsed["n_rows"], parsed["total_clubs"], parsed["n_loaded"]

    def set_visual_context(self, *, palette: dict[str, Any], currency: str, eur_rate: float) -> None:
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        if self.rowCount() > 0 and self.columnCount() > 0:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def col_spec(self, col: int) -> tuple[str, str, int, bool, int, bool, str] | None:
        if 0 <= col < len(self._cols):
            return self._cols[col]
        return None

    def row_dict(self, row: int) -> dict[str, Any] | None:
        if self._parsed is None:
            return None
        return _unpack_club_row_dict(self._parsed, row)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid() or self._parsed is None:
            return 0
        return int(self._parsed["n_rows"])

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._cols)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation != Qt.Orientation.Horizontal or not (0 <= section < len(self._cols)):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            _key, lbl, rcol, _dd, _w, _ar, _gate = self._cols[section]
            if rcol == self._sort_rust_col:
                return f"{lbl} {'▼' if self._sort_desc else '▲'}"
            return lbl
        if role == Qt.ItemDataRole.TextAlignmentRole:
            align_r = self._cols[section][5]
            return int((Qt.AlignmentFlag.AlignRight if align_r else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or self._parsed is None:
            return None
        r = index.row()
        c = index.column()
        if not (0 <= r < self._parsed["n_rows"] and 0 <= c < len(self._cols)):
            return None

        col_key, _lbl, _rcol, _dd, _w, align_r, _gate = self._cols[c]
        buf = self._parsed["buf"]
        rec_off = self._parsed["rec_start"] + r * _CLUB_REC_SIZE
        arenas = self._parsed["arenas"]

        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int((Qt.AlignmentFlag.AlignRight if align_r else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)

        (
            club_uid, total_value, avg_value, total_wage_yr, balance, transfer_budget,
            reputation, _nation_id, _mgr_nation_id,
            squad_count, total_goals, _top_player_uid,
            avg_age, avg_ca, top11_ca, avg_pa, avg_proj_ca, avg_ip, avg_oop, avg_rating,
            display_pos, live_pts, mgr_ca,
            wonderkids, _mgr_age, _academy, _youth_rec, flags,
            bg_rgb, fg_rgb,
        ) = _CLUB_REC_STRUCT.unpack_from(buf, rec_off)

        pal = self._palette
        is_managed = bool(flags & 1)
        is_human_mgr = bool(flags & 4)
        club_name_s = _read_arena_str(arenas, 0, r)

        if role == Qt.ItemDataRole.DecorationRole:
            if col_key == "club":
                return club_badge_pixmap(
                    bg_rgb, fg_rgb, pal, club_uid=int(club_uid), club_name=club_name_s, width=18, height=15
                )
            if col_key == "nation":
                nkey = _read_arena_str(arenas, 2, r)
                if nkey and nkey.upper() != "XX":
                    return flag_pixmap(nkey, 22, 16)
            return None

        if role == Qt.ItemDataRole.BackgroundRole:
            bg_col = club_row_bg_color(
                bg_rgb, fg_rgb, pal,
                club_uid=int(club_uid),
                club_name=club_name_s,
                emphasis=(col_key == "club"),
            )
            return QBrush(bg_col)

        if role == Qt.ItemDataRole.DisplayRole:
            if col_key == "club":
                return f"★ {club_name_s}" if is_managed else club_name_s
            if col_key == "nation":
                return _read_arena_str(arenas, 1, r) or "—"
            if col_key == "league":
                return _read_arena_str(arenas, 3, r) or "—"
            if col_key == "pos":
                if display_pos <= 0:
                    return "—"
                return f"#{display_pos} ({live_pts})" if live_pts != _LIVE_PTS_NONE else f"#{display_pos}"
            if col_key == "manager":
                m = _read_arena_str(arenas, 4, r)
                if not m:
                    return "—"
                return f"{m} (You)" if is_human_mgr else m
            if col_key == "mgr_ca":
                return str(mgr_ca) if mgr_ca >= 0 else "—"
            if col_key == "squad":
                return str(squad_count)
            if col_key == "total_value":
                return _fmt_money(total_value, self._currency, self._eur_rate, zero_dash=True) if total_value > 0 else "—"
            if col_key == "avg_value":
                return _fmt_money(avg_value, self._currency, self._eur_rate, zero_dash=True) if avg_value > 0 else "—"
            if col_key == "wage_yr":
                return _fmt_money(total_wage_yr, self._currency, self._eur_rate, zero_dash=True) if total_wage_yr > 0 else "—"
            if col_key == "reputation":
                return f"{reputation:,}" if reputation >= 0 else "—"
            if col_key == "avg_age":
                return f"{avg_age:.1f}" if math.isfinite(avg_age) else "—"
            if col_key == "avg_ca":
                return f"{avg_ca:.1f}" if math.isfinite(avg_ca) else "—"
            if col_key == "top11_ca":
                return f"{top11_ca:.1f}" if math.isfinite(top11_ca) else "—"
            if col_key == "avg_pa":
                return f"{avg_pa:.1f}" if math.isfinite(avg_pa) else "—"
            if col_key == "avg_proj_ca":
                return f"{avg_proj_ca:.1f}" if math.isfinite(avg_proj_ca) else "—"
            if col_key == "avg_ip":
                return f"{avg_ip:.1f}" if math.isfinite(avg_ip) else "—"
            if col_key == "avg_oop":
                return f"{avg_oop:.1f}" if math.isfinite(avg_oop) else "—"
            if col_key == "wonderkids":
                return str(wonderkids) if wonderkids != 0xFFFF else "—"
            if col_key == "avg_rating":
                return f"{avg_rating:.2f}" if math.isfinite(avg_rating) else "—"
            if col_key == "total_goals":
                return f"{total_goals:,}" if total_goals > 0 else "0"
            if col_key == "balance":
                return _fmt_signed_money(None if balance == _I64_MIN else balance, self._currency, self._eur_rate)
            if col_key == "transfer_budget":
                return _fmt_signed_money(None if transfer_budget == _I64_MIN else transfer_budget, self._currency, self._eur_rate)
            if col_key == "top_player":
                return _read_arena_str(arenas, 5, r) or "—"
            return ""

        if role == Qt.ItemDataRole.ForegroundRole:
            if col_key == "club":
                bg_col = club_row_bg_color(
                    bg_rgb, fg_rgb, pal, club_uid=int(club_uid), club_name=club_name_s, emphasis=True
                )
                return QBrush(club_cell_fg_color(bg_col, pal, is_managed=is_managed))
            if col_key == "manager" and is_human_mgr:
                return QBrush(QColor("#d97706" if _is_light(pal) else "#facc15"))
            if col_key in ("total_value", "avg_value", "wage_yr", "transfer_budget"):
                return QBrush(QColor(pal.get("money", "#79b68a")))
            if col_key == "balance" and balance != _I64_MIN:
                if balance < 0:
                    return QBrush(QColor(pal.get("bad", "#f85149")))
                return QBrush(QColor(pal.get("money", "#79b68a")))
            if col_key == "mgr_ca" and mgr_ca >= 0:
                return QBrush(ability_color(mgr_ca, pal))
            if col_key == "avg_ca" and math.isfinite(avg_ca):
                return QBrush(ability_color(avg_ca, pal))
            if col_key == "top11_ca" and math.isfinite(top11_ca):
                return QBrush(ability_color(top11_ca, pal))
            if col_key == "avg_pa" and math.isfinite(avg_pa):
                return QBrush(ability_color(avg_pa, pal))
            if col_key == "avg_proj_ca" and math.isfinite(avg_proj_ca):
                return QBrush(ability_color(avg_proj_ca, pal))
            if col_key == "avg_ip" and math.isfinite(avg_ip):
                return QBrush(score_color(avg_ip, pal))
            if col_key == "avg_oop" and math.isfinite(avg_oop):
                return QBrush(score_color(avg_oop, pal))
            if col_key == "wonderkids" and wonderkids != 0xFFFF and wonderkids >= 3:
                return QBrush(QColor(pal.get("good", "#3fb950")))
            return None

        if role == Qt.ItemDataRole.FontRole:
            if col_key == "club" or (col_key == "manager" and is_human_mgr) or col_key == "total_value":
                f = QFont()
                f.setBold(True)
                return f
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            if col_key == "club":
                return "Left-click: Open Club Details & Squad · Right-click: Actions"
            if col_key == "pos" and display_pos > 0:
                if live_pts != _LIVE_PTS_NONE:
                    return f"Current League Position #{display_pos} ({live_pts} pts)"
                return f"Last Known League Position #{display_pos}"
            if col_key == "wonderkids":
                return "Players aged ≤21 with PA ≥ 150"
            return None

        return None


class _ClubsTableView(QTableView):
    rowClicked = Signal(int)
    rowRightClicked = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._last_tip_cell: tuple[int, int] = (-1, -1)
        self.setAlternatingRowColors(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(32)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setStretchLastSection(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        idx = self.indexAt(event.position().toPoint())
        cell = (idx.row(), idx.column()) if idx.isValid() else (-1, -1)
        if cell != self._last_tip_cell:
            self._last_tip_cell = cell
            hide_tooltip_now()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._last_tip_cell = (-1, -1)
        hide_tooltip_if_left(self)
        super().leaveEvent(event)

    def wheelEvent(self, event: Any) -> None:
        hide_tooltip_now()
        super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        hide_tooltip_now()
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid():
            row = idx.row()
            if event.button() == Qt.MouseButton.LeftButton:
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
# 2. Club Detail & Squad Roster Modal
# ─────────────────────────────────────────────────────────────────────
class ClubDetailDialog(QDialog):
    openPlayerStatsRequested = Signal(int)
    openPlayerDrawerRequested = Signal(int)
    filterPlayersRequested = Signal(str)
    filterStatsRequested = Signal(str)

    def __init__(
        self,
        club: dict[str, Any],
        *,
        state: Any,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        privacy: dict[str, Any],
        gender_filter: int = 0,
        zoom_pct: int = 100,
        height_unit: str = "cm",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._club = club
        self._state = state
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self._privacy = privacy or {}
        self._gender_filter = gender_filter
        self._zoom_pct = max(50, min(200, int(zoom_pct)))
        self._height_unit = "ft" if str(height_unit).lower() == "ft" else "cm"
        self._squad_rows: list[dict[str, Any]] = []
        self._squad_col_keys, self._squad_col_widths = _load_squad_col_prefs()
        self._active_squad_cols: list[tuple[str, str, bool, int, str, str]] = []
        self._rebuilding_squad: bool = False
        self._save_prefs_timer = QTimer(self)
        self._save_prefs_timer.setSingleShot(True)
        self._save_prefs_timer.setInterval(200)
        self._save_prefs_timer.timeout.connect(self._flush_squad_col_prefs)
        self.post_action: tuple[str, Any] | None = None

        self.setWindowTitle(f"Club Overview — {club.get('name', 'Club')}")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            av = screen.availableGeometry()
            frame_w, frame_h = 28, 60
            max_w = max(560, av.width() - frame_w)
            max_h = max(420, av.height() - frame_h)
            min_w = min(820, max_w)
            min_h = min(560, max_h)
            self.setMinimumSize(min_w, min_h)
            w = max(min_w, min(1240, max(980, int(av.width() * 0.72)), max_w))
            h = max(min_h, min(840, max(680, int(av.height() * 0.82)), max_h))
            self.resize(w, h)
            x = av.left() + max(0, (av.width() - w) // 2)
            y = av.top() + max(0, (av.height() - h - 38) // 2)
            self.move(x, y)
        else:
            self.setMinimumSize(820, 560)
            self.resize(1120, 760)

        self._build_ui()
        self._load_squad()

    def _build_ui(self) -> None:
        c = self._club
        pal = self._palette
        is_light = _is_light(pal)
        sub_fg = "#334155" if is_light else "#cbd5e1"
        lbl_fg = "#1e293b" if is_light else "#dce5f2"
        sec_fg = "#334155" if is_light else "#cbd5e1"
        strong_fg = pal.get("text_strong", "#ffffff")
        money_fg = pal.get("money", "#79b68a")
        gold_fg = "#d97706" if is_light else "#facc15"
        line_hex = pal.get("line_soft", "#141b24")
        c_bg_rgb = c.get("bg_rgb", CLUB_COLOR_NONE)
        c_fg_rgb = c.get("fg_rgb", CLUB_COLOR_NONE)
        c_uid = int(c.get("club_uid", -1)) if isinstance(c.get("club_uid"), int) else -1
        c_name = str(c.get("name") or "")
        hdr_tint = club_row_bg_color(c_bg_rgb, c_fg_rgb, pal, club_uid=c_uid, club_name=c_name, emphasis=True)
        raw_bg, raw_fg = resolve_club_rgb_pair(c_bg_rgb, c_fg_rgb, club_uid=c_uid, club_name=c_name)
        bg_lum = _srgb_rel_lum((raw_bg >> 16) & 0xFF, (raw_bg >> 8) & 0xFF, raw_bg & 0xFF)
        accent_rgb = raw_fg if ((not is_light and bg_lum < 0.03) or (is_light and bg_lum > 0.86)) else raw_bg
        accent_hex = f"#{(accent_rgb >> 16) & 0xFF:02x}{(accent_rgb >> 8) & 0xFF:02x}{accent_rgb & 0xFF:02x}"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Header Bar (accented with club's auto-contrast FM27 color) ──
        hdr = QFrame(self)
        hdr.setObjectName("HeaderBar")
        hdr.setStyleSheet(
            f"QFrame#HeaderBar {{ background-color: {hdr_tint.name()}; border-bottom: 3px solid {accent_hex}; }}"
        )
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(20, 14, 18, 14)
        hl.setSpacing(12)

        lbl_crest = QLabel(hdr)
        lbl_crest.setPixmap(club_badge_pixmap(c_bg_rgb, c_fg_rgb, pal, club_uid=c_uid, club_name=c_name, width=28, height=24))
        hl.addWidget(lbl_crest)

        nkey = str(c.get("nation_key") or "")
        if nkey and nkey.upper() != "XX":
            lbl_flag = QLabel(hdr)
            lbl_flag.setPixmap(flag_pixmap(nkey, 34, 24))
            hl.addWidget(lbl_flag)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        hdr_fg = club_cell_fg_color(hdr_tint, pal).name()
        hdr_gold = club_cell_fg_color(hdr_tint, pal, is_managed=True).name()
        star_tag = f" <span style='color:{hdr_gold}; font-size:14px;'>★ Managed Club</span>" if c.get("is_managed") else ""
        lbl_name = QLabel(f"{html.escape(c_name or 'Club')}{star_tag}", hdr)
        lbl_name.setTextFormat(Qt.TextFormat.RichText)
        lbl_name.setStyleSheet(f"color: {hdr_fg}; font-size: 22px; font-weight: 800; background: transparent;")

        sub_parts: list[str] = []
        if c.get("nation_name"):
            sub_parts.append(str(c["nation_name"]))
        if c.get("league_name"):
            lg_s = str(c["league_name"])
            if c.get("display_pos"):
                pos_s = f"#{c['display_pos']}"
                if c.get("live_pts") is not None:
                    pos_s += f" ({c['live_pts']} pts)"
                lg_s += f" · {pos_s}"
            sub_parts.append(lg_s)
        if not self._privacy.get("hide_reputation") and c.get("reputation") is not None:
            sub_parts.append(f"Reputation {c['reputation']:,}")
        lbl_sub = QLabel("  ·  ".join(sub_parts) or "Club Profile", hdr)
        lbl_sub.setStyleSheet(f"color: {hdr_fg}; font-size: 14px; font-weight: 500; background: transparent;")
        title_col.addWidget(lbl_name)
        title_col.addWidget(lbl_sub)
        hl.addLayout(title_col, 1)

        btn_players = QPushButton("View in Players Tab", hdr)
        btn_players.setAutoDefault(False)
        btn_players.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_players.clicked.connect(self._open_in_players)

        btn_stats = QPushButton("View in Statistics Tab", hdr)
        btn_stats.setAutoDefault(False)
        btn_stats.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_stats.clicked.connect(self._open_in_stats)

        btn_close = QPushButton("✕", hdr)
        btn_close.setAutoDefault(False)
        btn_close.setFixedSize(32, 32)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setStyleSheet("QPushButton { padding: 0px; font-size: 14px; }")
        btn_close.clicked.connect(self.accept)

        hl.addWidget(btn_players)
        hl.addWidget(btn_stats)
        hl.addWidget(btn_close)
        root.addWidget(hdr)

        # ── Body ──
        body = QWidget(self)
        blay = QVBoxLayout(body)
        blay.setContentsMargins(18, 14, 18, 16)
        blay.setSpacing(12)

        # Two summary cards side-by-side
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)

        def _make_kv_card(title_s: str, rows_kv: list[tuple[str, str, str]]) -> QFrame:
            card = QFrame(body)
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 13, 16, 13)
            cl.setSpacing(7)
            t = QLabel(title_s.upper(), card)
            t.setStyleSheet(f"font-size: 13px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};")
            cl.addWidget(t)
            trs: list[str] = []
            for k_s, v_s, v_col in rows_kv:
                trs.append(
                    f"<tr>"
                    f"<td style='color:{lbl_fg}; font-size:15px; font-weight:500; padding:4px 14px 4px 0; border-bottom:1px solid {line_hex};'>{html.escape(k_s)}</td>"
                    f"<td align='right' style='color:{v_col}; font-size:16px; font-weight:700; padding:4px 0; border-bottom:1px solid {line_hex}; white-space:nowrap;'>{html.escape(v_s)}</td>"
                    f"</tr>"
                )
            lbl = QLabel("<table width='100%' cellspacing='0' cellpadding='0'>" + "".join(trs) + "</table>", card)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setStyleSheet("border: none; background: transparent;")
            cl.addWidget(lbl)
            cl.addStretch(1)
            return card

        mgr_name = str(c.get("manager_name") or "Vacant / Unlisted")
        if c.get("is_human_manager"):
            mgr_name += " (You)"
        if c.get("mgr_age") is not None:
            mgr_name += f" · Age {c['mgr_age']}"

        left_kv: list[tuple[str, str, str]] = [
            ("Head Manager", mgr_name, gold_fg if c.get("is_human_manager") else strong_fg),
        ]
        if not self._privacy.get("hide_ca") and c.get("mgr_ca") is not None:
            left_kv.append(("Manager CA", str(c["mgr_ca"]), ability_color(c["mgr_ca"], pal).name()))
        left_kv.append(("Squad Size / Avg Age", f"{c.get('squad_count', 0)} players · {c['avg_age']:.1f} yrs" if c.get("avg_age") is not None else f"{c.get('squad_count', 0)} players", strong_fg))
        if not self._privacy.get("hide_ca"):
            ca_s = f"{c['avg_ca']:.1f}" if c.get("avg_ca") is not None else "—"
            t11_s = f"{c['top11_ca']:.1f}" if c.get("top11_ca") is not None else "—"
            left_kv.append(("Avg CA / Top 11 CA", f"{ca_s}  /  {t11_s}", ability_color(c["top11_ca"], pal).name() if c.get("top11_ca") is not None else strong_fg))
        if not self._privacy.get("hide_pa"):
            pa_s = f"{c['avg_pa']:.1f}" if c.get("avg_pa") is not None else "—"
            wk_s = str(c["wonderkids"]) if c.get("wonderkids") is not None else "—"
            left_kv.append(("Avg PA / U21 Wonderkids", f"{pa_s}  /  {wk_s}", strong_fg))
        if not self._privacy.get("hide_proj_ca") and c.get("avg_proj_ca") is not None:
            left_kv.append(("Avg Projected CA", f"{c['avg_proj_ca']:.1f}", ability_color(c["avg_proj_ca"], pal).name()))
        allow_own_ratings = bool(self._club.get("is_managed")) and bool(self._privacy.get("mask_allow_own_club", True))
        if not (self._privacy.get("attribute_masking_mode", "off") != "off" and self._privacy.get("mask_hide_unscouted_ratings") and not allow_own_ratings):
            if c.get("avg_ip") is not None or c.get("avg_oop") is not None:
                ip_s = f"{c['avg_ip']:.1f}" if c.get("avg_ip") is not None else "—"
                oop_s = f"{c['avg_oop']:.1f}" if c.get("avg_oop") is not None else "—"
                left_kv.append(("Avg IP / Avg OOP", f"{ip_s}  /  {oop_s}", strong_fg))
        if c.get("avg_rating") is not None or c.get("total_goals"):
            ar_s = f"{c['avg_rating']:.2f}" if c.get("avg_rating") is not None else "—"
            left_kv.append(("Season AvgR / Squad Goals", f"{ar_s}  ·  {int(c.get('total_goals') or 0):,} goals", strong_fg))

        right_kv: list[tuple[str, str, str]] = [
            ("Total Squad Value", _fmt_money(c["total_value"], self._currency, self._eur_rate, zero_dash=True) if c.get("total_value", 0) > 0 else "—", money_fg),
            ("Average Player Value", _fmt_money(c["avg_value"], self._currency, self._eur_rate, zero_dash=True) if c.get("avg_value", 0) > 0 else "—", money_fg),
            ("Annual Wage Bill", _fmt_money(c["total_wage_yr"], self._currency, self._eur_rate, zero_dash=True) if c.get("total_wage_yr", 0) > 0 else "—", money_fg),
            ("Most Valuable Player", str(c.get("top_player_name") or "—"), strong_fg),
        ]
        if c.get("balance") is not None:
            bcol = pal.get("bad", "#f85149") if c["balance"] < 0 else money_fg
            right_kv.append(("Club Balance", _fmt_signed_money(c["balance"], self._currency, self._eur_rate), bcol))
        if c.get("transfer_budget") is not None:
            right_kv.append(("Transfer Budget", _fmt_signed_money(c["transfer_budget"], self._currency, self._eur_rate), money_fg))
        if c.get("academy") is not None:
            right_kv.append(("Youth Academy (1–20)", str(c["academy"]), stat_color(c["academy"], pal).name()))
        if c.get("youth_rec") is not None:
            right_kv.append(("Youth Recruitment (1–20)", str(c["youth_rec"]), stat_color(c["youth_rec"], pal).name()))

        cards_row.addWidget(_make_kv_card("Management & Squad Quality", left_kv), 1)
        cards_row.addWidget(_make_kv_card("Valuation, Finances & Facilities", right_kv), 1)
        blay.addLayout(cards_row)

        # ── Squad Roster Table ──
        sq_hdr = QHBoxLayout()
        self.lbl_sq_title = QLabel("SQUAD ROSTER", body)
        self.lbl_sq_title.setStyleSheet(f"font-size: 13px; font-weight: 800; letter-spacing: 0.7px; color: {sec_fg};")
        lbl_sq_hint = QLabel(
            "Click: Stats & Radar · Right-click row: Panel · Right-click header: Columns",
            body,
        )
        lbl_sq_hint.setStyleSheet(f"color: {sub_fg}; font-size: 13px;")
        sq_hdr.addWidget(self.lbl_sq_title)
        sq_hdr.addStretch(1)
        sq_hdr.addWidget(lbl_sq_hint)
        blay.addLayout(sq_hdr)

        self.tbl_squad = _SquadTableWidget(body)
        self._squad_name_delegate = _SquadNameDelegate(self._palette, self.tbl_squad)
        self.tbl_squad.setItemDelegate(self._squad_name_delegate)
        self.tbl_squad.setAlternatingRowColors(True)
        self.tbl_squad.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_squad.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_squad.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_squad.setShowGrid(False)
        self.tbl_squad.setWordWrap(False)
        self.tbl_squad.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tbl_squad.verticalHeader().setVisible(False)
        scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
        sq_row_h = max(26, round(int(self._palette.get("row_h", 32)) * scale))
        self.tbl_squad.verticalHeader().setDefaultSectionSize(sq_row_h)
        sq_hh = self.tbl_squad.horizontalHeader()
        sq_hh.setHighlightSections(False)
        sq_hh.setSectionsMovable(True)
        sq_hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        sq_hh.customContextMenuRequested.connect(self._on_squad_header_context)
        sq_hh.sectionMoved.connect(self._on_squad_section_moved)
        sq_hh.sectionResized.connect(self._on_squad_section_resized)
        self.tbl_squad.setSortingEnabled(False)
        self.tbl_squad.cellClicked.connect(self._on_squad_clicked)
        self.tbl_squad.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_squad.customContextMenuRequested.connect(self._on_squad_context)
        blay.addWidget(self.tbl_squad, 1)

        root.addWidget(body, 1)

    def _effective_squad_cols(self) -> list[tuple[str, str, bool, int, str, str]]:
        is_own = bool(self._club.get("is_managed"))
        out = [
            _SQUAD_COL_BY_KEY[k]
            for k in self._squad_col_keys
            if k in _SQUAD_COL_BY_KEY and _col_allowed_by_privacy(_SQUAD_COL_BY_KEY[k][4], self._privacy, is_own_club=is_own)
        ]
        if not any(c[0] == "name" for c in out):
            out.insert(0, _SQUAD_COL_BY_KEY["name"])
        return out

    def _load_squad(self) -> None:
        if self._state is None:
            return
        raw_uid = self._club.get("club_uid")
        has_uid = False
        club_uid = -1
        if raw_uid is not None and not isinstance(raw_uid, bool):
            try:
                club_uid = int(raw_uid)
                has_uid = club_uid >= 0
            except (TypeError, ValueError):
                has_uid = False
        cname = str(self._club.get("name") or "").strip()
        if not has_uid and not cname:
            return
        gmode = "all" if self._gender_filter == 2 else ("women" if self._gender_filter == 1 else "exclude_women")
        req_cols = list(
            dict.fromkeys(
                c[5] for c in _SQUAD_COL_CATALOG if _col_allowed_by_privacy(c[4], self._privacy)
            )
        )

        # When querying by exact club_uid, use gender_mode="all" for exact parity with Rust ClubsCache::build
        q_params: dict[str, Any] = {
            "scope": "all",
            "adv_filters": {"gender_mode": "all" if has_uid else gmode},
            "sort_by": "value",
            "sort_dir": "desc",
            "limit": 0,
            "columns": req_cols,
            "use_export": False,
        }
        if has_uid:
            q_params["club_uid"] = club_uid
        else:
            q_params["col_filters"] = {"club": {"text": cname}}

        res = self._state.query(q_params, cancel_existing=False)
        raw_rows = res.get("rows") or []
        if has_uid:
            rows = list(raw_rows)
        else:
            rows = [r for r in raw_rows if str(r.get("club") or "").strip() == cname]
        self._squad_rows = rows
        self.lbl_sq_title.setText(f"SQUAD ROSTER ({len(rows)} PLAYERS)")
        self._render_squad_table()

    def _render_squad_table(self) -> None:
        rows = self._squad_rows
        col_defs = self._effective_squad_cols()
        self._active_squad_cols = col_defs
        pal = self._palette
        money_col = QColor(pal.get("money", "#79b68a"))
        strong_col = QColor(pal.get("text_strong", "#ffffff"))
        good_col = QColor(pal.get("good", "#3fb950"))
        warn_col = QColor(pal.get("warn", "#d29922"))
        muted_col = QColor(pal.get("muted", "#96a4b8"))
        accent_col = QColor(pal.get("accent", "#60a5fa"))

        def _safe_float(v: Any) -> float | None:
            if v is None or isinstance(v, bool) or v == "":
                return None
            try:
                fv = float(v)
                return fv if math.isfinite(fv) else None
            except (TypeError, ValueError):
                return None

        self._rebuilding_squad = True
        try:
            # Reset visual section order before rebuilding columns
            hh = self.tbl_squad.horizontalHeader()
            self.tbl_squad._last_tip_cell = (-1, -1)
            self.tbl_squad._loan_badge_hover = None
            self.tbl_squad.setColumnCount(0)
            self.tbl_squad.setColumnCount(len(col_defs))
            self.tbl_squad.setHorizontalHeaderLabels([c[1] for c in col_defs])
            self.tbl_squad.setRowCount(len(rows))

            for ri, pr in enumerate(rows):
                for ci, (ck, _h, align_r, _w, _gate, _qcol) in enumerate(col_defs):
                    val = pr.get(ck)
                    txt = "—"
                    fg: QColor | None = None
                    icon: QIcon | None = None
                    tip: str = ""
                    if ck == "name":
                        txt = str(val or "")
                        fg = strong_col
                        if pr.get("on_loan"):
                            lp = str(pr.get("loan_parent_club") or "").strip()
                            tip = format_loan_tooltip_html(txt, lp, pal)
                    elif ck == "nation":
                        nkeys = [str(k) for k in (pr.get("nation_keys") or []) if k and str(k).upper() != "XX"]
                        if nkeys:
                            primary_k = nkeys[0]
                            disp = nation_display_name(primary_k)
                            txt = disp if (disp and disp != primary_k) else str(pr.get("nation_code") or primary_k)
                            pm = flag_pixmap(primary_k, 20, 14)
                            if not pm.isNull():
                                icon = QIcon(pm)
                            if len(nkeys) > 1:
                                tip = " / ".join(nation_display_name(nk) for nk in nkeys)
                        else:
                            nc = str(pr.get("nation_code") or "").strip()
                            txt = nc or "—"
                    elif ck in ("positions", "contract_end", "squad_status"):
                        txt = str(val or "—")
                        if ck == "positions" and txt != "—":
                            fg = accent_col
                    elif ck in ("age", "apps", "goals", "assists", "caps"):
                        fv = _safe_float(val)
                        txt = str(int(round(fv))) if fv is not None else "—"
                    elif ck == "value":
                        vn = pr.get("value_num")
                        txt = _fmt_money(vn, self._currency, self._eur_rate, zero_dash=True) if (isinstance(vn, (int, float)) and not isinstance(vn, bool) and vn > 0) else "—"
                        fg = money_col
                    elif ck == "wage_yr":
                        wn = pr.get("wage_yr_num")
                        txt = _fmt_money(wn, self._currency, self._eur_rate, zero_dash=True) if (isinstance(wn, (int, float)) and not isinstance(wn, bool) and wn > 0) else "—"
                        fg = money_col
                    elif ck == "wage_wk":
                        wn = pr.get("wage_wk_num")
                        txt = _fmt_money(wn, self._currency, self._eur_rate, zero_dash=True) if (isinstance(wn, (int, float)) and not isinstance(wn, bool) and wn > 0) else "—"
                        fg = money_col
                    elif ck == "release_clause":
                        rcn = pr.get("release_clause_num")
                        txt = _fmt_money(rcn, self._currency, self._eur_rate, zero_dash=True) if (isinstance(rcn, (int, float)) and not isinstance(rcn, bool) and rcn > 0) else "—"
                        fg = money_col if txt != "—" else muted_col
                    elif ck in ("ca", "pa", "proj_ca"):
                        fv = _safe_float(val)
                        if fv is not None:
                            txt = f"{fv:.1f}" if ck == "proj_ca" else str(int(round(fv)))
                            fg = ability_color(fv, pal)
                    elif ck == "dev_pct":
                        fv = _safe_float(val)
                        if fv is not None:
                            txt = f"{fv:.1f}%"
                            fg = good_col if fv >= 70 else (warn_col if fv >= 40 else muted_col)
                    elif ck == "gap":
                        fv = _safe_float(val)
                        if fv is not None:
                            iv = int(round(fv))
                            txt = f"+{iv}" if iv > 0 else str(iv)
                            fg = good_col if iv >= 25 else (muted_col if iv <= 0 else None)
                    elif ck in ("best_ip_score", "best_oop_score"):
                        fv = _safe_float(val)
                        if fv is not None:
                            txt = f"{fv:.1f}"
                            fg = score_color(fv, pal)
                    elif ck == "avg_rating":
                        fv = _safe_float(val)
                        if fv is not None and fv > 0.0:
                            txt = f"{fv:.2f}"
                    elif ck == "height_cm":
                        hn = pr.get("height_num")
                        txt = format_height(hn, self._height_unit) if (isinstance(hn, (int, float)) and hn > 0) else "—"
                    elif ck == "on_loan":
                        txt = "Loan" if val else "—"
                        if val:
                            fg = warn_col
                            lp = str(pr.get("loan_parent_club") or "").strip()
                            tip = format_loan_tooltip_html(str(pr.get("name") or ""), lp, pal)

                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(int((Qt.AlignmentFlag.AlignRight if align_r else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter))
                    if icon is not None:
                        it.setIcon(icon)
                    if tip:
                        it.setToolTip(tip)
                    if fg is not None:
                        it.setForeground(QBrush(fg))
                    if ck == "name":
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                        if pr.get("on_loan"):
                            it.setData(ROLE_SQUAD_ON_LOAN, True)
                    elif ck == "on_loan" and val:
                        it.setData(ROLE_SQUAD_ON_LOAN_CELL, True)
                    self.tbl_squad.setItem(ri, ci, it)

            scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
            font_px = max(12, round(float(self._palette.get("font_pt", 11)) * 1.24 * scale))
            # Use QSS-scaled font metrics so auto-fit never clips headers/values at 115%-200% zoom
            f_cell = QFont(self.tbl_squad.font())
            f_cell.setPixelSize(font_px)
            fm = QFontMetrics(f_cell)
            f_bold = QFont(f_cell)
            f_bold.setBold(True)
            fm_b = QFontMetrics(f_bold)
            sample_rows = min(len(rows), 100)
            for ci, (ck, hdr_lbl, _ar, default_w, _gate, _qc) in enumerate(col_defs):
                saved_w = self._squad_col_widths.get(ck)
                if saved_w is not None:
                    w_px = saved_w
                else:
                    # Smart content-aware auto-fit so squad columns hug actual data without excess gaps or clipping
                    w_hdr = fm_b.horizontalAdvance(hdr_lbl) + 26
                    meas = fm_b if ck == "name" else fm
                    extra = 40 if ck == "nation" else 24
                    ws: list[int] = []
                    for r_i in range(sample_rows):
                        item_c = self.tbl_squad.item(r_i, ci)
                        if item_c is not None:
                            t_c = item_c.text()
                            if t_c and t_c != "—":
                                loan_pad = round(48 * scale) if (ck == "name" and item_c.data(ROLE_SQUAD_ON_LOAN)) else 0
                                ws.append(meas.horizontalAdvance(t_c) + extra + loan_pad)
                    if ws:
                        ws.sort()
                        p95 = ws[min(len(ws) - 1, int(len(ws) * 0.95))]
                        fit_w = max(w_hdr, p95)
                    else:
                        fit_w = max(w_hdr, round(default_w * scale))
                    cap_w = max(w_hdr, round(default_w * scale * 1.35), 96)
                    w_px = max(44, min(cap_w, fit_w))
                self.tbl_squad.setColumnWidth(ci, max(40, w_px))
            hh.setStretchLastSection(False)
        finally:
            self._rebuilding_squad = False

    def _flush_squad_col_prefs(self) -> None:
        self._save_prefs_timer.stop()
        _save_squad_col_prefs(self._squad_col_keys, self._squad_col_widths)

    def done(self, result: int) -> None:
        if hasattr(self, "_save_prefs_timer") and self._save_prefs_timer.isActive():
            self._flush_squad_col_prefs()
        super().done(result)

    def _visual_squad_col_keys(self) -> list[str]:
        hh = self.tbl_squad.horizontalHeader()
        n = len(self._active_squad_cols)
        out: list[str] = []
        for vi in range(n):
            li = hh.logicalIndex(vi)
            if 0 <= li < n:
                out.append(self._active_squad_cols[li][0])
        return out or [c[0] for c in self._active_squad_cols]

    def _toggle_squad_col(self, col_key: str) -> None:
        if col_key == "name" or col_key not in _SQUAD_COL_BY_KEY:
            return
        if col_key in self._squad_col_keys:
            self._squad_col_keys = [k for k in self._squad_col_keys if k != col_key]
        else:
            # Insert near its natural catalog neighbor if present, else append
            cat_keys = [c[0] for c in _SQUAD_COL_CATALOG]
            pos_c = cat_keys.index(col_key)
            ins_at = len(self._squad_col_keys)
            for nxt in cat_keys[pos_c + 1 :]:
                if nxt in self._squad_col_keys:
                    ins_at = self._squad_col_keys.index(nxt)
                    break
            self._squad_col_keys.insert(ins_at, col_key)
        self._flush_squad_col_prefs()
        self._render_squad_table()

    def _move_squad_col(self, col_key: str, delta: int) -> None:
        vis_keys = self._visual_squad_col_keys()
        if col_key not in vis_keys:
            return
        cur_i = vis_keys.index(col_key)
        tgt_i = cur_i + delta
        if not (0 <= tgt_i < len(vis_keys)):
            return
        neighbor = vis_keys[tgt_i]
        # Ensure saved list matches current visual order before swapping neighbors
        hidden_saved = [k for k in self._squad_col_keys if k not in vis_keys]
        ordered = list(vis_keys) + hidden_saved
        i1 = ordered.index(col_key)
        i2 = ordered.index(neighbor)
        ordered[i1], ordered[i2] = ordered[i2], ordered[i1]
        self._squad_col_keys = ordered
        self._flush_squad_col_prefs()
        self._render_squad_table()

    def _autofit_squad_cols(self) -> None:
        self._squad_col_widths = {}
        self._flush_squad_col_prefs()
        self._render_squad_table()

    def _reset_squad_cols(self) -> None:
        self._squad_col_keys = list(_DEFAULT_SQUAD_COLS)
        self._squad_col_widths = {}
        self._flush_squad_col_prefs()
        self._render_squad_table()

    def _on_squad_section_moved(self, _logical: int, _old_vis: int, _new_vis: int) -> None:
        if self._rebuilding_squad or not self._active_squad_cols:
            return
        new_vis_keys = self._visual_squad_col_keys()
        # Preserve any privacy-hidden columns in saved list without wiping user prefs
        hidden_saved = [k for k in self._squad_col_keys if k not in new_vis_keys]
        self._squad_col_keys = new_vis_keys + hidden_saved
        self._flush_squad_col_prefs()

    def _on_squad_section_resized(self, logical: int, _old_sz: int, new_sz: int) -> None:
        if self._rebuilding_squad:
            return
        if 0 <= logical < len(self._active_squad_cols) and 36 <= int(new_sz) <= 640:
            ck = self._active_squad_cols[logical][0]
            self._squad_col_widths[ck] = int(new_sz)
            self._save_prefs_timer.start()

    def _populate_columns_menu(self, menu: QMenu, clicked_key: str | None = None) -> None:
        vis_keys = self._visual_squad_col_keys()
        if clicked_key and clicked_key in vis_keys:
            idx_v = vis_keys.index(clicked_key)
            lbl_c = _SQUAD_COL_BY_KEY[clicked_key][1]
            a_left = menu.addAction(f"Move '{lbl_c}' Left")
            a_left.setEnabled(idx_v > 0)
            a_left.triggered.connect(lambda _c=False, k=clicked_key: self._move_squad_col(k, -1))
            a_right = menu.addAction(f"Move '{lbl_c}' Right")
            a_right.setEnabled(idx_v < len(vis_keys) - 1)
            a_right.triggered.connect(lambda _c=False, k=clicked_key: self._move_squad_col(k, 1))
            if clicked_key != "name":
                a_hide = menu.addAction(f"Hide '{lbl_c}'")
                a_hide.triggered.connect(lambda _c=False, k=clicked_key: self._toggle_squad_col(k))
            menu.addSeparator()

        vis_set = set(self._squad_col_keys)
        for ck, clbl, _ar, _w, gate, _qc in _SQUAD_COL_CATALOG:
            if not _col_allowed_by_privacy(gate, self._privacy):
                continue
            act = menu.addAction(clbl)
            act.setCheckable(True)
            act.setChecked(ck in vis_set)
            if ck == "name":
                act.setEnabled(False)
            else:
                act.triggered.connect(lambda _c=False, k=ck: self._toggle_squad_col(k))
        menu.addSeparator()
        a_fit = menu.addAction("Auto-Fit Column Widths")
        a_fit.triggered.connect(self._autofit_squad_cols)
        a_reset = menu.addAction("Reset Default Columns")
        a_reset.triggered.connect(self._reset_squad_cols)

    def _on_squad_header_context(self, pos: QPoint) -> None:
        hh = self.tbl_squad.horizontalHeader()
        logical = hh.logicalIndexAt(pos)
        clicked_key = self._active_squad_cols[logical][0] if (0 <= logical < len(self._active_squad_cols)) else None
        menu = QMenu(self)
        try:
            self._populate_columns_menu(menu, clicked_key=clicked_key)
            menu.exec(hh.mapToGlobal(pos))
        finally:
            menu.hide()
            menu.deleteLater()

    def _on_squad_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._squad_rows):
            uid = int(self._squad_rows[row].get("uid") or 0)
            if uid > 0:
                self.post_action = ("player_stats", uid)
                self.accept()

    def _on_squad_context(self, pos: QPoint) -> None:
        idx = self.tbl_squad.indexAt(pos)
        uid = 0
        if idx.isValid() and 0 <= idx.row() < len(self._squad_rows):
            uid = int(self._squad_rows[idx.row()].get("uid") or 0)
        clicked_key = (
            self._active_squad_cols[idx.column()][0]
            if (idx.isValid() and 0 <= idx.column() < len(self._active_squad_cols))
            else None
        )
        menu = QMenu(self)
        try:
            a_stats = None
            a_drawer = None
            if uid > 0:
                a_stats = menu.addAction("Open Player Stats & Radar")
                a_drawer = menu.addAction("Open Side Panel")
                menu.addSeparator()
            col_sub = menu.addMenu("Customize Columns")
            self._populate_columns_menu(col_sub, clicked_key=clicked_key)
            chosen = menu.exec(self.tbl_squad.viewport().mapToGlobal(pos))
            if chosen is not None and chosen == a_stats:
                self.post_action = ("player_stats", uid)
                self.accept()
            elif chosen is not None and chosen == a_drawer:
                self.post_action = ("drawer", uid)
                self.accept()
        finally:
            menu.hide()
            menu.deleteLater()

    def _open_in_players(self) -> None:
        cname = str(self._club.get("name") or "").strip()
        if cname:
            self.post_action = ("players", cname)
            self.accept()

    def _open_in_stats(self) -> None:
        cname = str(self._club.get("name") or "").strip()
        if cname:
            self.post_action = ("stats", cname)
            self.accept()


# ─────────────────────────────────────────────────────────────────────
# 3. Clubs Workspace (Main Tab View)
# ─────────────────────────────────────────────────────────────────────
class ClubsWorkspace(QWidget):
    openPlayerStatsRequested = Signal(int)
    openPlayerDrawerRequested = Signal(int)
    filterPlayersByClubRequested = Signal(str, str)
    filterStatsByClubRequested = Signal(str)
    copyTextRequested = Signal(str)
    countChanged = Signal(int, int)

    _SORT_PRESETS: tuple[tuple[str, int, bool, str], ...] = (
        ("Most Valuable", 7, True, ""),
        ("Highest Rep", 10, True, "rep"),
        ("Wage Bill", 9, True, ""),
        ("Top Squad (XI)", 13, True, "ca"),
        ("Most Wonderkids", 18, True, "pa"),
        ("Top Managers", 5, True, "ca"),
        ("League Pos", 3, False, ""),
    )

    def __init__(self, state: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state: Any = state
        self._ready: bool = False
        self._palette: dict[str, Any] = resolve_palette(None)
        self._privacy: dict[str, Any] = {}
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._zoom_pct: int = 100
        self._height_unit: str = "cm"
        self._pending_refresh: str = ""
        self._last_save_key: str = ""
        self._shown_count: int = 0
        self._total_count: int = 0
        self._loaded_count: int = 0
        self._sort_rust_col: int = 7
        self._sort_desc: bool = True
        self._last_col_sig: tuple[str, ...] = ()
        self._user_resized_cols: dict[str, int] = {}
        self._suppress_col_resize: bool = False

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(90)
        self._search_timer.timeout.connect(self._recompute_view)

        self._build_ui()

    def set_state(self, state: Any) -> None:
        self._state = state

    def last_counts(self) -> tuple[int, int]:
        return self._shown_count, self._total_count

    def _current_players_gender_mode(self) -> str:
        g = int(self.cb_gender.currentData() or 0) if hasattr(self, "cb_gender") else 0
        return "all" if g == 2 else ("women" if g == 1 else "exclude_women")

    def clear_view_buffers(self) -> None:
        self._ready = False
        self._search_timer.stop()
        if hasattr(self, "table_model"):
            self.table_model.clear()

    def _reset_filter_widgets(self) -> None:
        self._search_timer.stop()
        if hasattr(self, "le_search"):
            self.le_search.blockSignals(True)
            self.le_search.clear()
            self.le_search.blockSignals(False)
        if hasattr(self, "cb_nation"):
            self.cb_nation.blockSignals(True)
            self.cb_nation.clear()
            self.cb_nation.addItem("All Nations", -1)
            self.cb_nation.blockSignals(False)
        if hasattr(self, "cb_league"):
            self.cb_league.blockSignals(True)
            self.cb_league.clear()
            self.cb_league.addItem("All Leagues", "")
            self.cb_league.blockSignals(False)
        if hasattr(self, "cb_gender"):
            self.cb_gender.blockSignals(True)
            self.cb_gender.setCurrentIndex(0)
            self.cb_gender.blockSignals(False)
        if hasattr(self, "sp_min_squad"):
            self.sp_min_squad.blockSignals(True)
            self.sp_min_squad.setValue(1)
            self.sp_min_squad.blockSignals(False)
        if hasattr(self, "btn_loaded_only"):
            self.btn_loaded_only.blockSignals(True)
            self.btn_loaded_only.setChecked(False)
            self.btn_loaded_only.blockSignals(False)
        if hasattr(self, "btn_has_mgr"):
            self.btn_has_mgr.blockSignals(True)
            self.btn_has_mgr.setChecked(False)
            self.btn_has_mgr.blockSignals(False)
        self._sort_rust_col = 7
        self._sort_desc = True
        if hasattr(self, "lbl_count"):
            self.lbl_count.setText("0 clubs")
        self._sync_toolbar_state()

    def reset_for_new_save(self) -> None:
        self._ready = False
        self._last_save_key = ""
        self._last_col_sig = ()
        self._pending_refresh = ""
        self._shown_count = 0
        self._total_count = 0
        self._loaded_count = 0
        self._reset_filter_widgets()
        self.clear_view_buffers()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── ROW 1: Quick Sort Presets + Loaded Leagues Only + With Manager + Export CSV ──
        row1 = QFrame(self)
        row1.setObjectName("ToolBar")
        row1.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r1 = QHBoxLayout(row1)
        r1.setContentsMargins(10, 6, 10, 6)
        r1.setSpacing(4)

        lbl_sort = QLabel("Rank:", row1)
        lbl_sort.setObjectName("MutedLabel")
        r1.addWidget(lbl_sort)

        self._preset_btns: list[tuple[QPushButton, int, bool, str]] = []
        for title, rcol, desc, gate in self._SORT_PRESETS:
            b = QPushButton(title, row1)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _c=False, rc=rcol, d=desc: self._apply_sort_preset(rc, d))
            self._preset_btns.append((b, rcol, desc, gate))
            r1.addWidget(b)

        r1.addStretch(1)

        self.btn_loaded_only = QPushButton("Loaded Only", row1)
        self.btn_loaded_only.setCheckable(True)
        self.btn_loaded_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_loaded_only.setToolTip("Show only clubs competing in active/loaded leagues")
        self.btn_loaded_only.toggled.connect(self._on_filter_changed)

        self.btn_has_mgr = QPushButton("With Manager", row1)
        self.btn_has_mgr.setCheckable(True)
        self.btn_has_mgr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_has_mgr.setToolTip("Show only clubs with an assigned head manager")
        self.btn_has_mgr.toggled.connect(self._on_filter_changed)

        self.btn_export_csv = QPushButton("Export CSV", row1)
        self.btn_export_csv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_csv.clicked.connect(self._export_csv)

        r1.addWidget(self.btn_loaded_only)
        r1.addWidget(self.btn_has_mgr)
        r1.addSpacing(2)
        r1.addWidget(self.btn_export_csv)
        root.addWidget(row1)

        # ── ROW 2: Search + Nation + League + Gender + Min Squad + Clear + Count ──
        row2 = QFrame(self)
        row2.setObjectName("FilterBar")
        row2.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        r2 = QHBoxLayout(row2)
        r2.setContentsMargins(10, 5, 10, 5)
        r2.setSpacing(5)

        self.le_search = QLineEdit(row2)
        self.le_search.setPlaceholderText("Search club, manager, nation or league…")
        self.le_search.setMinimumWidth(120)
        self.le_search.setMaximumWidth(260)
        self.le_search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.le_search.textEdited.connect(lambda: self._search_timer.start())

        lbl_nat = QLabel("Nation", row2)
        lbl_nat.setObjectName("MutedLabel")
        self.cb_nation = QComboBox(row2)
        self.cb_nation.setMinimumWidth(105)
        self.cb_nation.setMaximumWidth(210)
        self.cb_nation.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_nation.addItem("All Nations", -1)
        install_scrollable_combo(self.cb_nation, max_visible=16)
        self.cb_nation.currentIndexChanged.connect(self._on_filter_changed)

        lbl_lg = QLabel("League", row2)
        lbl_lg.setObjectName("MutedLabel")
        self.cb_league = QComboBox(row2)
        self.cb_league.setMinimumWidth(105)
        self.cb_league.setMaximumWidth(220)
        self.cb_league.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_league.addItem("All Leagues", "")
        install_scrollable_combo(self.cb_league, max_visible=16)
        self.cb_league.currentIndexChanged.connect(self._on_filter_changed)

        self.cb_gender = QComboBox(row2)
        self.cb_gender.addItem("Men's Clubs", 0)
        self.cb_gender.addItem("Women's Clubs", 1)
        self.cb_gender.addItem("All Clubs", 2)
        self.cb_gender.setMinimumWidth(96)
        self.cb_gender.currentIndexChanged.connect(self._on_gender_or_min_changed)

        lbl_ms = QLabel("Min", row2)
        lbl_ms.setObjectName("MutedLabel")
        lbl_ms.setToolTip("Minimum number of players at the club")
        self.sp_min_squad = QSpinBox(row2)
        self.sp_min_squad.setRange(1, 80)
        self.sp_min_squad.setValue(1)
        self.sp_min_squad.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_min_squad.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_min_squad.setFixedWidth(44)
        self.sp_min_squad.setToolTip("Minimum number of players at the club")
        self.sp_min_squad.valueChanged.connect(self._on_gender_or_min_changed)

        self.btn_clear = QPushButton("Clear", row2)
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear_filters)

        self.lbl_count = QLabel("0 clubs", row2)
        self.lbl_count.setObjectName("MutedLabel")

        r2.addWidget(self.le_search, 1)
        r2.addWidget(lbl_nat)
        r2.addWidget(self.cb_nation)
        r2.addWidget(lbl_lg)
        r2.addWidget(self.cb_league)
        r2.addWidget(self.cb_gender)
        r2.addWidget(lbl_ms)
        r2.addWidget(self.sp_min_squad)
        r2.addWidget(self.btn_clear)
        r2.addStretch(1)
        r2.addWidget(self.lbl_count)
        root.addWidget(row2)

        # ── Content Stack: 0 = Status/Loading, 1 = Clubs Table ──
        self.stack = QStackedWidget(self)

        p0 = QWidget(self.stack)
        p0l = QVBoxLayout(p0)
        p0l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame(p0)
        card.setObjectName("Card")
        card.setFixedWidth(460)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(8)
        self.lbl_state_title = QLabel("Clubs Overview", card)
        self.lbl_state_title.setObjectName("CardTitle")
        self.lbl_state_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_state_sub = QLabel(
            "Load an FM27 save to explore club valuations, wages, managers, leagues, wonderkids & squad quality.",
            card,
        )
        self.lbl_state_sub.setObjectName("MutedLabel")
        self.lbl_state_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_state_sub.setWordWrap(True)
        cl.addWidget(self.lbl_state_title)
        cl.addWidget(self.lbl_state_sub)
        p0l.addWidget(card)
        self.stack.addWidget(p0)

        self.table_model = _ClubsTableModel(self)
        self.table_view = _ClubsTableView(self.stack)
        self.table_view.setModel(self.table_model)
        self.table_view.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.table_view.horizontalHeader().sectionResized.connect(self._on_club_section_resized)
        self.table_view.horizontalHeader().sectionDoubleClicked.connect(self._on_club_header_double_clicked)
        self.table_view.rowClicked.connect(self._on_row_clicked)
        self.table_view.rowRightClicked.connect(self._on_row_right_clicked)
        self.stack.addWidget(self.table_view)

        root.addWidget(self.stack, 1)
        self._sync_toolbar_state()

    def show_loading(self, title: str, subtitle: str) -> None:
        self._ready = False
        self.lbl_state_title.setText(title)
        self.lbl_state_sub.setText(subtitle)
        self.stack.setCurrentIndex(0)

    def _apply_row_metrics(self) -> None:
        scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
        rh = max(26, round(int(self._palette.get("row_h", 34)) * scale))
        if hasattr(self, "table_view"):
            self.table_view.verticalHeader().setDefaultSectionSize(rh)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if self._ready and self._pending_refresh:
            kind = self._pending_refresh
            self._pending_refresh = ""
            if kind == "recompute":
                self._recompute_view()
            else:
                self.table_model.set_visual_context(palette=self._palette, currency=self._currency, eur_rate=self._eur_rate)
                self._apply_row_metrics()
                self._autosize_cols()

    def set_theme_context(
        self,
        *,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        privacy: dict[str, Any],
        zoom_pct: int | None = None,
        height_unit: str | None = None,
    ) -> None:
        prev_priv = dict(self._privacy)
        new_priv = dict(privacy or {})
        priv_changed = new_priv != prev_priv
        zoom_changed = zoom_pct is not None and max(50, min(200, int(zoom_pct))) != self._zoom_pct
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self._privacy = new_priv
        if zoom_pct is not None:
            self._zoom_pct = max(50, min(200, int(zoom_pct)))
        if height_unit is not None:
            self._height_unit = "ft" if str(height_unit).lower() == "ft" else "cm"
        self._apply_row_metrics()
        if priv_changed:
            # Ensure active sort col is still allowed under updated privacy
            allowed_rcols = {c[2] for c in _CLUB_COL_SPECS if _col_allowed_by_privacy(c[6], self._privacy)}
            if self._sort_rust_col not in allowed_rcols:
                self._sort_rust_col = 7
                self._sort_desc = True
        self._sync_toolbar_state()
        if not self._ready:
            return
        if not self.isVisible():
            self._pending_refresh = "recompute" if (priv_changed or self._pending_refresh == "recompute") else "visual"
            return
        self._pending_refresh = ""
        if priv_changed:
            self._recompute_view()
        else:
            self.table_model.set_visual_context(palette=palette, currency=currency, eur_rate=eur_rate)
            if zoom_changed:
                self._autosize_cols()

    def set_dataset(self, meta: dict[str, Any]) -> None:
        info = meta or {}
        ready = bool(info.get("ready"))
        skey = str(info.get("save_key") or "")
        is_new_save = bool(ready and skey != self._last_save_key)
        self._ready = ready
        self._pending_refresh = ""
        if not ready:
            self._last_save_key = ""
            self._reset_filter_widgets()
            self.clear_view_buffers()
            self.show_loading("No Save Loaded", "Open an FM27 .fm save to browse clubs, valuations, managers, and leagues.")
            return
        self._last_save_key = skey
        if is_new_save:
            self._sort_rust_col = 7
            self._sort_desc = True
            self._user_resized_cols.clear()
        self._apply_row_metrics()
        self._populate_facets()
        self._sync_toolbar_state()
        self._recompute_view()

    def _populate_facets(self) -> None:
        if self._state is None:
            return
        cur_nat = self.cb_nation.currentData()
        cur_lg = str(self.cb_league.currentData() or "")
        gender = int(self.cb_gender.currentData() or 0)
        min_sq = int(self.sp_min_squad.value())
        nations, leagues = self._state.clubs_facets(gender=gender, min_squad=min_sq)

        self.cb_nation.blockSignals(True)
        self.cb_nation.clear()
        self.cb_nation.addItem("All Nations", -1)
        for nid, nname, nkey, cnt in nations:
            ic = QIcon(flag_pixmap(nkey, 20, 14)) if (nkey and nkey.upper() != "XX") else QIcon()
            if not ic.isNull():
                self.cb_nation.addItem(ic, f"{nname} ({cnt})", int(nid))
            else:
                self.cb_nation.addItem(f"{nname} ({cnt})", int(nid))
        idx_n = self.cb_nation.findData(cur_nat)
        self.cb_nation.setCurrentIndex(idx_n if idx_n >= 0 else 0)
        self.cb_nation.blockSignals(False)

        self.cb_league.blockSignals(True)
        self.cb_league.clear()
        self.cb_league.addItem("All Leagues", "")
        for lg_name, cnt in leagues:
            self.cb_league.addItem(f"{lg_name} ({cnt})", lg_name)
        idx_l = self.cb_league.findData(cur_lg)
        self.cb_league.setCurrentIndex(idx_l if idx_l >= 0 else 0)
        self.cb_league.blockSignals(False)

    def _sync_toolbar_state(self) -> None:
        for btn, rcol, _desc, gate in self._preset_btns:
            allowed = _col_allowed_by_privacy(gate, self._privacy)
            btn.setVisible(allowed)
            active = allowed and (rcol == self._sort_rust_col)
            btn.setChecked(active)
            btn.setProperty("variant", "active" if active else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        for b in (self.btn_loaded_only, self.btn_has_mgr):
            b.setProperty("variant", "active" if b.isChecked() else "")
            b.style().unpolish(b)
            b.style().polish(b)

    def _apply_sort_preset(self, rcol: int, default_desc: bool) -> None:
        if self._sort_rust_col == rcol:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_rust_col = rcol
            self._sort_desc = default_desc
        if rcol == 3 and not self.btn_loaded_only.isChecked():
            # League Position sort is most meaningful with loaded leagues, keep user toggle respectful
            pass
        self._sync_toolbar_state()
        self._recompute_view()

    def _on_filter_changed(self) -> None:
        self._sync_toolbar_state()
        self._recompute_view()

    def _on_gender_or_min_changed(self) -> None:
        if self._ready:
            self._populate_facets()
            self._recompute_view()

    def _clear_filters(self) -> None:
        self._search_timer.stop()
        self.le_search.blockSignals(True)
        self.le_search.clear()
        self.le_search.blockSignals(False)
        self.cb_nation.blockSignals(True)
        self.cb_nation.setCurrentIndex(0)
        self.cb_nation.blockSignals(False)
        self.cb_league.blockSignals(True)
        self.cb_league.setCurrentIndex(0)
        self.cb_league.blockSignals(False)
        self.cb_gender.blockSignals(True)
        self.cb_gender.setCurrentIndex(0)
        self.cb_gender.blockSignals(False)
        self.sp_min_squad.blockSignals(True)
        self.sp_min_squad.setValue(1)
        self.sp_min_squad.blockSignals(False)
        self.btn_loaded_only.blockSignals(True)
        self.btn_loaded_only.setChecked(False)
        self.btn_loaded_only.blockSignals(False)
        self.btn_has_mgr.blockSignals(True)
        self.btn_has_mgr.setChecked(False)
        self.btn_has_mgr.blockSignals(False)
        self._sort_rust_col = 7
        self._sort_desc = True
        if self._ready:
            self._populate_facets()
        self._sync_toolbar_state()
        self._recompute_view()

    def _recompute_view(self) -> None:
        if not self._ready or self._state is None:
            self.lbl_count.setText("0 clubs")
            return
        nid_raw = self.cb_nation.currentData()
        nid = int(nid_raw) if nid_raw is not None else -1
        lg = str(self.cb_league.currentData() or "")
        gender = int(self.cb_gender.currentData() or 0)
        min_sq = int(self.sp_min_squad.value())

        buf = self._state.query_clubs(
            query=self.le_search.text().strip(),
            nation_id=nid,
            league=lg,
            gender=gender,
            min_squad=min_sq,
            loaded_only=self.btn_loaded_only.isChecked(),
            has_manager_only=self.btn_has_mgr.isChecked(),
            sort_col=self._sort_rust_col,
            sort_desc=self._sort_desc,
        )
        shown, total, loaded_n = self.table_model.set_rust_buffer(
            buf,
            palette=self._palette,
            currency=self._currency,
            eur_rate=self._eur_rate,
            privacy=self._privacy,
            sort_rust_col=self._sort_rust_col,
            sort_desc=self._sort_desc,
        )
        self._shown_count = shown
        self._total_count = total
        self._loaded_count = loaded_n
        self.lbl_count.setText(f"{shown:,} clubs")
        self.countChanged.emit(shown, total)

        col_sig = tuple(c[0] for c in self.table_model._cols)
        if col_sig != self._last_col_sig:
            self._last_col_sig = col_sig
        self._autosize_cols()
        self.stack.setCurrentIndex(1)

    def _on_club_section_resized(self, logical: int, _old: int, new_size: int) -> None:
        if self._suppress_col_resize:
            return
        spec = self.table_model.col_spec(logical)
        if spec is not None:
            self._user_resized_cols[spec[0]] = max(40, int(new_size))

    def _on_club_header_double_clicked(self, logical: int) -> None:
        spec = self.table_model.col_spec(logical)
        if spec is not None:
            self._user_resized_cols.pop(spec[0], None)
            self._autosize_cols()

    def _autosize_cols(self) -> None:
        hdr = self.table_view.horizontalHeader()
        scale = max(0.75, min(1.8, self._zoom_pct / 100.0))
        fm = QFontMetrics(self.table_view.font())
        f_bold = QFont(self.table_view.font())
        f_bold.setBold(True)
        fm_b = QFontMetrics(f_bold)
        sample_n = min(self.table_model.rowCount(), 120)
        # Tight max caps per text column so one long name never creates giant whitespace gaps across rows
        max_caps: dict[str, int] = {
            "club": round(215 * scale),
            "nation": round(142 * scale),
            "league": round(175 * scale),
            "manager": round(175 * scale),
            "top_player": round(170 * scale),
        }
        self._suppress_col_resize = True
        try:
            for ci, spec in enumerate(self.table_model._cols):
                ck, hdr_lbl, _rc, _desc, def_w, _ar, _gate = spec
                if ck in self._user_resized_cols:
                    self.table_view.setColumnWidth(ci, max(40, int(self._user_resized_cols[ck])))
                    continue
                # Include sort indicator room in header measurement
                w_hdr = fm_b.horizontalAdvance(f"{hdr_lbl} ▼") + 18
                extra = 32 if ck in ("club", "nation") else 18
                meas = fm_b if ck == "club" else fm
                ws: list[int] = []
                for ri in range(sample_n):
                    val = self.table_model.data(self.table_model.index(ri, ci), Qt.ItemDataRole.DisplayRole)
                    txt = str(val or "")
                    if txt and txt != "—":
                        ws.append(meas.horizontalAdvance(txt) + extra)
                if ws:
                    ws.sort()
                    # 92nd percentile fits ~92%+ of rows completely while eliminating outlier-driven gaps
                    p92 = ws[min(len(ws) - 1, int(len(ws) * 0.92))]
                    fit_w = max(w_hdr, p92)
                else:
                    fit_w = max(w_hdr, round(def_w * scale))
                cap_w = max_caps.get(ck, max(w_hdr, round(def_w * scale * 1.15)))
                final_w = max(44, min(cap_w, fit_w))
                self.table_view.setColumnWidth(ci, final_w)
            hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        finally:
            self._suppress_col_resize = False

    def _on_header_clicked(self, col: int) -> None:
        spec = self.table_model.col_spec(col)
        if spec is None:
            return
        rcol = spec[2]
        def_desc = spec[3]
        if self._sort_rust_col == rcol:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_rust_col = rcol
            self._sort_desc = def_desc
        self._sync_toolbar_state()
        self._recompute_view()

    def _open_club_detail(self, club: dict[str, Any]) -> None:
        dlg = ClubDetailDialog(
            club,
            state=self._state,
            palette=self._palette,
            currency=self._currency,
            eur_rate=self._eur_rate,
            privacy=self._privacy,
            gender_filter=int(self.cb_gender.currentData() or 0),
            zoom_pct=self._zoom_pct,
            height_unit=self._height_unit,
            parent=self.window() or self,
        )
        action: tuple[str, Any] | None = None
        try:
            dlg.exec()
            action = dlg.post_action
        finally:
            dlg.hide()
            dlg.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if action is not None:
            kind, payload = action
            if kind == "player_stats":
                self.openPlayerStatsRequested.emit(int(payload))
            elif kind == "drawer":
                self.openPlayerDrawerRequested.emit(int(payload))
            elif kind == "players":
                self.filterPlayersByClubRequested.emit(str(payload), self._current_players_gender_mode())
            elif kind == "stats":
                self.filterStatsByClubRequested.emit(str(payload))

    def _on_row_clicked(self, row: int) -> None:
        club = self.table_model.row_dict(row)
        if club is not None:
            self._open_club_detail(club)

    def _on_row_right_clicked(self, row: int, gpos: QPoint) -> None:
        club = self.table_model.row_dict(row)
        if club is None:
            return
        cname = str(club.get("name") or "")
        mname = str(club.get("manager_name") or "")
        cname_lbl = cname.replace("&", "&&")
        mname_lbl = mname.replace("&", "&&")
        menu = QMenu(self)
        try:
            a_open = menu.addAction("Open Club Details & Squad")
            a_players = menu.addAction("View Squad in Players Tab")
            a_stats = menu.addAction("View Squad in Statistics Tab")
            menu.addSeparator()
            a_copy_c = menu.addAction(f"Copy Club '{cname_lbl}'")
            a_copy_m = menu.addAction(f"Copy Manager '{mname_lbl}'") if mname else None
            chosen = menu.exec(gpos)
            if chosen == a_open:
                self._open_club_detail(club)
            elif chosen == a_players:
                self.filterPlayersByClubRequested.emit(cname, self._current_players_gender_mode())
            elif chosen == a_stats:
                self.filterStatsByClubRequested.emit(cname)
            elif chosen == a_copy_c:
                self.copyTextRequested.emit(cname)
            elif a_copy_m is not None and chosen == a_copy_m:
                self.copyTextRequested.emit(mname)
        finally:
            menu.hide()
            menu.deleteLater()

    def _export_csv(self) -> None:
        if not self._ready or self.table_model.rowCount() <= 0:
            QMessageBox.information(self, "Export Clubs CSV", "No clubs in the current view to export.")
            return
        try:
            import ui as core_ui
            exp_dir = core_ui.ensure_export_subdir("clubs")
        except Exception:
            exp_dir = Path.home()
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Export Clubs CSV",
            str(exp_dir / "fm27_clubs.csv"),
            "CSV Files (*.csv)",
        )
        if not dest:
            return
        cols = self.table_model._cols
        headers = [f"{c[1]} ({self._currency})" if c[0] in ("total_value", "avg_value", "wage_yr", "balance", "transfer_budget") else c[1] for c in cols]
        try:
            with open(dest, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["Club UID"] + headers)
                n_r = self.table_model.rowCount()
                for ri in range(n_r):
                    cd = self.table_model.row_dict(ri)
                    if cd is None:
                        continue
                    row_out: list[Any] = [cd["club_uid"]]
                    for ci in range(len(cols)):
                        val = self.table_model.data(self.table_model.index(ri, ci), Qt.ItemDataRole.DisplayRole)
                        row_out.append("" if val in (None, "—") else val)
                    w.writerow(row_out)
            QMessageBox.information(self, "Export Complete", f"Exported {n_r:,} clubs to:\n{dest}")
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))
