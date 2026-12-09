# language: Python 3.11+, file: logic/qt_ui/clubs_view.py, target: Native Rust-backed Clubs Analytics Workspace (Most Valuable, League, Nation, Managers, Squad Stats) & Club Detail Dialog
from __future__ import annotations

import csv
import html
import json
import math
import struct
import time
import unicodedata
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
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QFontMetrics, QIcon, QMouseEvent, QPainter, QPalette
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
    QScrollArea,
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
    club_columns_icon,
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

# (col_key, header_label, rust_sort_col_or_-1, default_desc, default_width, align_right, privacy_gate, category, tooltip)
_CLUB_COL_SPECS: tuple[tuple[str, str, int, bool, int, bool, str, str, str], ...] = (
    # Identity & League
    ("club", "Club", 0, False, 205, False, "", "Identity & League", "Club name with primary/secondary kit crest (always pinned)"),
    ("nation", "Nation", 1, False, 136, False, "", "Identity & League", "Club nation with flag"),
    ("league", "League", 2, False, 158, False, "", "Identity & League", "Current domestic league (both loaded & unloaded leagues)"),
    ("pos", "Pos", 3, False, 74, True, "", "Identity & League", "Current or last known league position"),
    ("live_pts", "Pts", -1, True, 60, True, "", "Identity & League", "Current live league points (loaded leagues)"),
    ("last_pos", "Prev Pos", -1, False, 74, True, "", "Identity & League", "Previous season finishing league position"),
    ("reputation", "Rep", 10, True, 74, True, "rep", "Identity & League", "Club reputation (0–10,000)"),
    ("loaded_status", "League Status", -1, True, 94, False, "", "Identity & League", "Active/loaded playable league vs view-only/unloaded"),
    ("parent_club", "Parent Club", -1, False, 154, False, "", "Identity & League", "Parent / senior affiliate club (if affiliate or B-team)"),
    # Stadium & Facilities
    ("stadium_cap", "Stadium", -1, True, 92, True, "", "Stadium & Facilities", "Total stadium capacity"),
    ("stadium_seated", "Seated", -1, True, 86, True, "", "Stadium & Facilities", "All-seater stadium capacity"),
    ("stadium_expansion", "Max Expand", -1, True, 92, True, "", "Stadium & Facilities", "Maximum stadium expansion capacity"),
    ("stadium_built", "Built", -1, False, 64, True, "", "Stadium & Facilities", "Year stadium was built"),
    ("training_fac", "Training", -1, True, 76, True, "", "Stadium & Facilities", "Training facilities rating (1–20)"),
    ("youth_fac", "Youth Fac.", -1, True, 82, True, "", "Stadium & Facilities", "Youth facilities rating (1–20)"),
    ("academy", "Academy", -1, True, 76, True, "", "Stadium & Facilities", "Academy / Junior coaching rating (1–20)"),
    ("youth_rec", "Youth Rec.", -1, True, 84, True, "", "Stadium & Facilities", "Youth recruitment network rating (1–20)"),
    ("corp_fac", "Corporate", -1, True, 82, True, "", "Stadium & Facilities", "Corporate facilities rating (1–20)"),
    # Management
    ("manager", "Manager", 4, False, 168, False, "", "Management", "Current head manager / head coach"),
    ("mgr_ca", "Mgr CA", 5, True, 74, True, "ca", "Management", "Head manager Current Ability"),
    ("mgr_age", "Mgr Age", -1, False, 72, True, "", "Management", "Head manager age"),
    # Ability & Potential
    ("avg_ca", "Avg CA", 12, True, 74, True, "ca", "Ability & Potential", "Mean squad Current Ability"),
    ("top11_ca", "Top 11 CA", 13, True, 86, True, "ca", "Ability & Potential", "Mean Current Ability of best 11 players"),
    ("max_ca", "Max CA", -1, True, 72, True, "ca", "Ability & Potential", "Highest individual CA in squad"),
    ("avg_pa", "Avg PA", 14, True, 74, True, "pa", "Ability & Potential", "Mean squad Potential Ability"),
    ("max_pa", "Max PA", -1, True, 72, True, "pa", "Ability & Potential", "Highest individual PA in squad"),
    ("avg_gap", "Avg Gap", -1, True, 76, True, "gap", "Ability & Potential", "Mean remaining potential headroom (Avg PA − Avg CA)"),
    ("avg_proj_ca", "Proj CA", 15, True, 78, True, "proj", "Ability & Potential", "Mean projected CA across squad"),
    ("avg_dev_pct", "Avg Dev%", -1, True, 82, True, "dev", "Ability & Potential", "Mean development probability % across squad"),
    ("avg_ip", "Avg IP", 16, True, 74, True, "dwrs", "Ability & Potential", "Mean In-Possession DWRS score"),
    ("avg_oop", "Avg OOP", 17, True, 78, True, "dwrs", "Ability & Potential", "Mean Out-of-Possession DWRS score"),
    ("wonderkids", "U21 WK", 18, True, 76, True, "pa", "Ability & Potential", "Players aged ≤21 with PA ≥ 150"),
    # Finances & Wages
    ("total_value", "Squad Value", 7, True, 114, True, "", "Finances & Wages", "Total estimated transfer value of squad"),
    ("avg_value", "Avg Value", 8, True, 102, True, "", "Finances & Wages", "Average transfer value per player"),
    ("wage_yr", "Wage/yr", 9, True, 108, True, "", "Finances & Wages", "Total annual player wage bill"),
    ("wage_wk", "Wage/wk", -1, True, 102, True, "", "Finances & Wages", "Total weekly player wage bill"),
    ("avg_wage_yr", "Avg Wage/yr", -1, True, 106, True, "", "Finances & Wages", "Average annual wage per player"),
    ("wage_budget_wk", "Wage Budget", -1, True, 110, True, "", "Finances & Wages", "Weekly board wage budget (loaded clubs)"),
    ("balance", "Balance", 21, True, 106, True, "", "Finances & Wages", "Club bank balance (loaded clubs)"),
    ("transfer_budget", "Trans. Budget", 22, True, 114, True, "", "Finances & Wages", "Remaining transfer budget (loaded clubs)"),
    ("net_transfers", "Net Spend", -1, True, 106, True, "", "Finances & Wages", "Season net transfer spend (loaded clubs)"),
    # Squad & Performance
    ("squad", "Squad", 6, True, 66, True, "", "Squad & Performance", "Total players at club"),
    ("avg_age", "Avg Age", 11, False, 74, True, "", "Squad & Performance", "Average squad age"),
    ("u21_count", "U21s", -1, True, 62, True, "", "Squad & Performance", "Squad players aged ≤21"),
    ("loaned_in", "Loans In", -1, True, 74, True, "", "Squad & Performance", "Players currently on loan at the club"),
    ("expiring_12m", "Exp ≤12m", -1, True, 78, True, "", "Squad & Performance", "Squad players with contracts expiring within 12 months"),
    ("avg_height", "Avg Height", -1, True, 86, True, "", "Squad & Performance", "Average squad height"),
    ("avg_player_rep", "Avg Pl. Rep", -1, True, 88, True, "rep", "Squad & Performance", "Average player current reputation"),
    ("avg_rating", "AvgR", 19, True, 68, True, "", "Squad & Performance", "Average squad season match rating"),
    ("total_goals", "Goals", 20, True, 68, True, "", "Squad & Performance", "Total season goals across squad"),
    ("total_assists", "Assists", -1, True, 68, True, "", "Squad & Performance", "Total season assists across squad"),
    ("total_caps", "Int'l Caps", -1, True, 78, True, "", "Squad & Performance", "Total senior international caps across squad"),
    ("top_player", "Star Player", 23, False, 162, False, "", "Squad & Performance", "Highest-valued / top-rated player at club"),
)
_CLUB_COL_BY_KEY: dict[str, tuple[str, str, int, bool, int, bool, str, str, str]] = {c[0]: c for c in _CLUB_COL_SPECS}
_DEFAULT_CLUB_COLS: tuple[str, ...] = (
    "club", "nation", "league", "pos", "manager", "mgr_ca", "squad",
    "total_value", "avg_value", "wage_yr", "reputation", "stadium_cap",
    "avg_age", "avg_ca", "top11_ca", "avg_pa", "avg_proj_ca",
    "avg_ip", "avg_oop", "wonderkids", "avg_rating", "total_goals",
    "balance", "transfer_budget", "top_player",
)
_CLUB_COL_PRESETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Default Overview", _DEFAULT_CLUB_COLS),
    ("Stadium & Facilities", (
        "club", "nation", "league", "reputation", "stadium_cap", "stadium_seated",
        "stadium_expansion", "stadium_built", "training_fac", "youth_fac", "academy",
        "youth_rec", "corp_fac", "balance", "transfer_budget",
    )),
    ("Youth & Potential", (
        "club", "nation", "league", "squad", "avg_age", "u21_count", "wonderkids",
        "avg_ca", "avg_pa", "max_pa", "avg_gap", "avg_proj_ca", "avg_dev_pct",
        "youth_fac", "academy", "youth_rec", "top_player",
    )),
    ("Finances & Wages", (
        "club", "nation", "league", "reputation", "total_value", "avg_value",
        "wage_yr", "wage_wk", "avg_wage_yr", "wage_budget_wk",
        "balance", "transfer_budget", "net_transfers", "expiring_12m", "loaned_in",
    )),
    ("Squad Depth & Form", (
        "club", "nation", "league", "pos", "live_pts", "manager", "mgr_ca", "mgr_age",
        "squad", "avg_age", "top11_ca", "max_ca", "avg_ip", "avg_oop",
        "avg_rating", "total_goals", "total_assists", "total_caps", "avg_height", "top_player",
    )),
    ("All Club Columns", tuple(c[0] for c in _CLUB_COL_SPECS)),
)
_CLUB_COLS_PREF_KEY = "clubs_table/columns_v1"
_CLUB_MONEY_COL_KEYS = frozenset({
    "total_value", "avg_value", "wage_yr", "wage_wk", "avg_wage_yr",
    "wage_budget_wk", "balance", "transfer_budget", "net_transfers",
})


def _load_club_col_prefs() -> list[str]:
    qs = QSettings("FMPY27", "FMPY27")
    raw = qs.value(_CLUB_COLS_PREF_KEY, "")
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                clean = list(dict.fromkeys(str(k) for k in parsed if str(k) in _CLUB_COL_BY_KEY))
                if "club" in clean:
                    clean.remove("club")
                clean.insert(0, "club")
                if len(clean) >= 2:
                    return clean
        except Exception:
            pass
    return list(_DEFAULT_CLUB_COLS)


def _save_club_col_prefs(cols: list[str]) -> None:
    qs = QSettings("FMPY27", "FMPY27")
    clean = list(dict.fromkeys(k for k in cols if k in _CLUB_COL_BY_KEY))
    if "club" in clean:
        clean.remove("club")
    clean.insert(0, "club")
    qs.setValue(_CLUB_COLS_PREF_KEY, json.dumps(clean, separators=(",", ":")))
    qs.sync()


# ── Continent & Prestige Ordering for Searchable League Picker ─────────
_CONTINENT_ORDER: tuple[str, ...] = (
    "Europe",
    "South America",
    "North & Central America",
    "Asia & Oceania",
    "Africa",
    "Other",
)
_CONTINENT_SHORT: dict[str, str] = {
    "Europe": "Europe",
    "South America": "S. America",
    "North & Central America": "N. America",
    "Asia & Oceania": "Asia & Oc.",
    "Africa": "Africa",
}
_NATION_TO_CONTINENT: dict[str, str] = {
    # Europe (UEFA)
    **{k: "Europe" for k in (
        "GB-ENG", "ES", "IT", "DE", "FR", "PT", "NL", "BE", "TR", "GB-SCT",
        "AT", "CH", "GR", "DK", "HR", "CZ", "PL", "NO", "SE", "UA", "RS", "RO",
        "RU", "HU", "CY", "IL", "SK", "BG", "SI", "IE", "FI", "IS", "BA",
        "GB-WLS", "GB-NIR", "AZ", "GE", "AM", "KZ", "AL", "MK", "ME", "XK",
        "BY", "LT", "LV", "EE", "MD", "LU", "MT", "FO", "GI", "AD", "SM", "LI",
        "GB", "MC", "ES-PV",
    )},
    # South America (CONMEBOL)
    **{k: "South America" for k in ("BR", "AR", "CO", "CL", "UY", "EC", "PY", "PE", "VE", "BO", "GY", "SR", "GF")},
    # North & Central America (CONCACAF)
    **{k: "North & Central America" for k in (
        "MX", "US", "CA", "CR", "HN", "PA", "JM", "SV", "GT", "TT", "HT", "CU",
        "DO", "NI", "CW", "BB", "BZ", "PR", "GP", "MQ", "BM", "AG", "GD", "KN",
        "LC", "VC", "AI", "AW", "BQ", "BS", "DM", "KY", "MF", "MS", "SX", "TC", "VG", "VI",
    )},
    # Asia & Oceania (AFC + OFC)
    **{k: "Asia & Oceania" for k in (
        "SA", "JP", "KR", "AU", "AE", "QA", "CN", "IR", "UZ", "IQ", "JO", "OM",
        "BH", "KW", "TH", "VN", "MY", "ID", "IN", "SG", "HK", "PH", "SY", "LB",
        "PS", "YE", "KP", "TW", "MM", "KH", "LA", "BD", "PK", "LK", "NP", "AF",
        "TJ", "TM", "KG", "MN", "NZ", "FJ", "PG", "NC", "PF", "SB", "VU", "WS",
        "AS", "BN", "BT", "CK", "GU", "MO", "MP", "MV", "TL", "TO", "TV",
    )},
    # Africa (CAF)
    **{k: "Africa" for k in (
        "EG", "MA", "ZA", "TN", "DZ", "NG", "GH", "SN", "CI", "CM", "ML", "BF",
        "CD", "CG", "GN", "GA", "ZM", "ZW", "AO", "TZ", "KE", "UG", "SD", "LY",
        "ET", "BJ", "TG", "NE", "MR", "CV", "GM", "GW", "SL", "LR", "GQ", "CF",
        "TD", "RW", "BI", "MW", "MZ", "NA", "BW", "LS", "SZ", "MG", "MU", "KM",
        "SC", "SO", "DJ", "ER", "SS", "ST", "TZ-ZN", "RE", "YT",
    )},
}
_COUNTRY_PRESTIGE_LIST: tuple[str, ...] = (
    # Europe top-to-bottom
    "GB-ENG", "ES", "IT", "DE", "FR", "PT", "NL", "BE", "TR", "GB-SCT",
    "AT", "CH", "GR", "DK", "HR", "CZ", "PL", "NO", "SE", "UA", "RS", "RO",
    "RU", "HU", "CY", "IL", "SK", "BG", "SI", "IE", "FI", "IS", "BA",
    "GB-WLS", "GB-NIR", "GB", "AZ", "GE", "AM", "KZ", "AL", "MK", "ME", "BY",
    "LT", "LV", "EE", "MD", "LU", "MT", "FO", "GI",
    # South America
    "BR", "AR", "CO", "CL", "UY", "EC", "PY", "PE", "VE", "BO",
    # North & Central America
    "MX", "US", "CA", "CR", "HN", "PA", "JM", "GT", "SV",
    # Asia & Oceania
    "SA", "JP", "KR", "AU", "AE", "QA", "CN", "IR", "UZ", "IQ", "TH", "IN", "MY", "ID", "VN", "NZ",
    # Africa
    "EG", "MA", "ZA", "TN", "DZ", "NG", "GH", "SN", "CI", "CM", "CD", "ZM", "AO", "TZ", "KE",
)
_COUNTRY_PRESTIGE_RANK: dict[str, int] = {k: i for i, k in enumerate(_COUNTRY_PRESTIGE_LIST)}

# Complete tier priority covering 130/130 COMPETITION_DB_NAMES so top flights ALWAYS sort above lower/synthetic tiers
_LEAGUE_TIER_PRIORITY: dict[str, int] = {
    # England
    "Premier League": 1, "EFL Championship": 2, "EFL League One": 3, "EFL League Two": 4,
    "National League": 5, "National League South": 6, "National League North / South": 6,
    # Spain
    "La Liga": 1, "La Liga 2": 2, "Primera Federación Gr. 1": 3, "Primera Federación Gr. 2": 4,
    "Segunda Federación Gr. 1": 5, "Segunda Federación Gr. 2": 6, "Segunda Federación Gr. 4": 6,
    # Italy
    "Serie A": 1, "Serie B": 2, "Serie C Girone A": 3, "Serie C Girone B": 4, "Serie C Girone C": 5,
    # Germany
    "Bundesliga": 1, "2. Bundesliga": 2, "3. Liga": 3,
    "Regionalliga Südwest": 4, "Regionalliga Bayern": 5, "Regionalliga Nordost": 6,
    # France
    "Ligue 1": 1, "Ligue 2": 2, "Championnat National": 3,
    "National 2 Gr. A": 4, "National 2 Gr. B": 5, "National 2 Gr. C": 6,
    # Portugal / Netherlands / Belgium / Turkey / Scotland
    "Liga Portugal": 1, "Liga Portugal 2": 2, "Liga 3": 3,
    "Eredivisie": 1, "Eerste Divisie": 2, "Tweede Divisie": 3,
    "Belgian Pro League": 1, "Challenger Pro League": 2, "Belgian National Division 1": 3,
    "Süper Lig": 1, "TFF 1. Lig": 2, "TFF 2. Lig (Beyaz)": 3, "TFF 2. Lig (Kırmızı)": 4,
    "Scottish Premiership": 1, "Scottish Championship": 2, "Scottish League One": 3, "Scottish League Two": 4,
    # Rest of Europe
    "Austrian Bundesliga": 1, "Austrian 2. Liga": 2,
    "Swiss Super League": 1, "Swiss Challenge League": 2,
    "Super League Greece": 1, "Super League Greece 2": 2,
    "Danish Superliga": 1, "Danish 1. Division": 2,
    "Eliteserien": 1, "OBOS-ligaen": 2,
    "Allsvenskan": 1, "Superettan": 2,
    "Czech First League": 1, "Czech National League": 2,
    "Croatian HNL": 1, "Prva NL (Croatia)": 2,
    "Ekstraklasa": 1, "I Liga (Poland)": 2,
    "Russian Premier League": 1, "Russian First League": 2,
    "Ukrainian Premier League": 1, "Ukrainian First League": 2,
    "Serbian SuperLiga": 1, "Serbian First League": 2,
    "Romanian SuperLiga": 1, "Liga II (Romania)": 2,
    "Nemzeti Bajnokság I": 1,
    "Cypriot First Division": 1,
    "Israeli Premier League": 1,
    "Bulgarian First League": 1,
    "Slovak First League": 1,
    "Slovenian PrvaLiga": 1,
    "Veikkausliiga": 1,
    "Besta deild karla": 1,
    "Premier League of Bosnia": 1,
    "Azerbaijan Premier League": 1,
    "Erovnuli Liga": 1,
    "Armenian Premier League": 1,
    "League of Ireland Premier Division": 1, "League of Ireland First Division": 2,
    "Cymru Premier": 1,
    # South America
    "Brasileirão Série A": 1, "Brasileirão Série B": 2, "Brasileirão Série C": 3, "Brasileirão Série D": 4,
    "Liga Profesional Argentina": 1, "Primera Nacional (Argentina)": 2,
    "Categoría Primera A": 1, "Categoría Primera B": 2,
    "Campeonato Nacional (Chile)": 1, "Primera B (Chile)": 2,
    "Primera División (Uruguay)": 1, "Segunda División (Uruguay)": 2,
    "LigaPro (Ecuador)": 1,
    "Liga 1 (Peru)": 1,
    "Primera División (Paraguay)": 1,
    "Liga FUTVE": 1,
    # North & Central America
    "Liga MX": 1, "Liga de Expansión MX": 2,
    "MLS": 1, "NWSL": 1, "USL Championship West": 2, "USL Championship East": 3,
    "Canadian Premier League": 1,
    # Asia & Oceania
    "Saudi Pro League": 1,
    "J1 League": 1, "J2 League": 2, "J3 League": 3,
    "K League 1": 1, "K League 2": 2, "K3 League": 3,
    "A-League Men": 1, "A-League Women": 1,
    "UAE Pro League": 1,
    "Qatar Stars League": 1,
    "Chinese Super League": 1,
    "Persian Gulf Pro League": 1,
    "Uzbekistan Super League": 1,
    "Kazakhstan Premier League": 1,
    # Africa
    "Egyptian Premier League": 1,
    "South African Premiership": 1, "Motsepe Foundation Championship": 2,
    "Botola Pro": 1,
    "Tunisian Ligue 1": 1,
}

_LEAGUE_FOLD_TABLE = str.maketrans({
    "ı": "i", "İ": "i", "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d", "Đ": "d", "ß": "ss", "ẞ": "ss",
})


def _fold_league_search(s: str) -> str:
    """Accent-/diacritic-insensitive search folding (matches 'Super Lig', 'Brasileirao', 'Kirmizi', etc.)."""
    t = str(s or "").translate(_LEAGUE_FOLD_TABLE)
    nfkd = unicodedata.normalize("NFKD", t)
    return "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn").casefold()


def _continent_for_nation(nkey: str) -> str:
    k = str(nkey or "").strip().upper()
    return _NATION_TO_CONTINENT.get(k, "Other")


def _league_sort_tuple(lg: dict[str, Any]) -> tuple[int, float, int, str]:
    nm = str(lg.get("name") or "")
    prio = _LEAGUE_TIER_PRIORITY.get(nm)
    if prio is None:
        if " League (#" in nm and nm.endswith(")"):
            prio = 1000
        elif " Women's Division " in nm:
            tail = nm.rsplit(" Women's Division ", 1)[-1].strip()
            prio = (200 + int(tail)) if (tail.isascii() and tail.isdigit()) else 200
        elif " Division " in nm:
            tail = nm.rsplit(" Division ", 1)[-1].strip()
            prio = (100 + int(tail)) if (tail.isascii() and tail.isdigit()) else 20
        else:
            # Real named leagues (e.g. loaded save competition_name) always outrank synthetic Division N fallbacks
            prio = 20
    return (prio, -float(lg.get("avg_rep") or 0.0), -int(lg.get("count") or 0), nm.lower())


def _group_leagues_by_continent_country(
    leagues: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Group rich league dicts into [(continent, [country_block, ...])] ordered Europe-first -> prestige -> tier."""
    by_cont: dict[str, dict[str, dict[str, Any]]] = {}
    for lg in leagues:
        nm = str(lg.get("name") or "").strip()
        if not nm:
            continue
        nk = str(lg.get("nation_key") or "").strip().upper()
        if nk == "XX":
            nk = ""
        nname = str(lg.get("nation_name") or "").strip() or (nation_display_name(nk) if nk else "International")
        cont = _continent_for_nation(nk)
        c_key = nk or f"__{nname.lower()}"
        c_map = by_cont.setdefault(cont, {})
        c_blk = c_map.get(c_key)
        if c_blk is None:
            c_blk = {
                "nation_key": nk,
                "nation_name": nname,
                "continent": cont,
                "leagues": [],
                "max_rep": 0.0,
            }
            c_map[c_key] = c_blk
        c_blk["leagues"].append(lg)
        rep = float(lg.get("avg_rep") or 0.0)
        if rep > c_blk["max_rep"]:
            c_blk["max_rep"] = rep

    out: list[tuple[str, list[dict[str, Any]]]] = []
    for cont in _CONTINENT_ORDER:
        c_map = by_cont.get(cont)
        if not c_map:
            continue
        c_list = list(c_map.values())
        for cb in c_list:
            cb["leagues"].sort(key=_league_sort_tuple)
        c_list.sort(
            key=lambda cb: (
                _COUNTRY_PRESTIGE_RANK.get(cb["nation_key"], 9999),
                -cb["max_rep"],
                cb["nation_name"].lower(),
            )
        )
        out.append((cont, c_list))
    return out


class _LeaguePickerPopup(QFrame):
    """Searchable Continent -> Country (SVG Flag) -> Expandable Lower Tiers multi-select league picker popup."""

    leagueSelected = Signal(str)
    leaguesChanged = Signal(list)

    _HEADLINE_COUNT = 2  # Show top 2 tiers directly (e.g. PL + C'ship), expand country button for lower tiers

    def __init__(self, palette: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("LeaguePickerPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self._palette = palette
        self._zoom_pct: int = 100
        self._leagues: list[dict[str, Any]] = []
        self._grouped_cache: list[tuple[str, list[dict[str, Any]]]] = []
        self._selected_list: list[str] = []
        self._last_anchor_league: str = ""
        self._visible_league_names: list[str] = []
        self._row_btns: dict[str, tuple[QPushButton, dict[str, Any], int]] = {}
        self._b_all: QPushButton | None = None
        self._continent_filter: str = "All"
        self._expanded_countries: set[str] = set()
        self._closing_internally: bool = False
        self._suppress_reopen_until: float = 0.0
        self.setMinimumWidth(360)
        self.setMaximumWidth(860)
        self.setMinimumHeight(280)
        self.setMaximumHeight(940)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 11, 12, 11)
        root.setSpacing(8)

        # Search input (matches league, country, OR continent name — accent-insensitive!)
        self.le_search = QLineEdit(self)
        self.le_search.setPlaceholderText("Search league, country, or continent (e.g. Europe, England, Liga)…")
        self.le_search.setClearButtonEnabled(True)
        self.le_search.textChanged.connect(self._on_search_changed)
        root.addWidget(self.le_search)

        # Continent filter pills (escape '&' -> '&&' so Qt never parses mnemonics)
        pill_row = QHBoxLayout()
        pill_row.setContentsMargins(0, 0, 0, 0)
        pill_row.setSpacing(4)
        self._cont_btns: dict[str, QPushButton] = {}
        for ckey, clbl in (
            ("All", "All"),
            ("Europe", "Europe"),
            ("South America", "S. America"),
            ("North & Central America", "N. America"),
            ("Asia & Oceania", "Asia && Oc."),
            ("Africa", "Africa"),
        ):
            b = QPushButton(clbl, self)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=ckey: self._set_continent_filter(k))
            self._cont_btns[ckey] = b
            pill_row.addWidget(b)
        pill_row.addStretch(1)
        root.addLayout(pill_row)

        # Compact inline multi-select info hint + Clear All Selection button
        info_row = QHBoxLayout()
        info_row.setContentsMargins(2, 0, 2, 0)
        info_row.setSpacing(8)
        self.lbl_multi_hint = QLabel("Click: pick 1  ·  Ctrl+Click: multi-select  ·  Shift+Click: range", self)
        self.lbl_multi_hint.setWordWrap(True)
        self.btn_clear_all = QPushButton("Clear All", self)
        self.btn_clear_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_all.setToolTip("Clear all selected leagues and show all clubs")
        self.btn_clear_all.clicked.connect(self._clear_all_selection)
        info_row.addWidget(self.lbl_multi_hint, 1)
        info_row.addWidget(self.btn_clear_all, 0)
        root.addLayout(info_row)

        # Scrollable hierarchical continent -> country -> leagues list
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self._body = QWidget(self.scroll)
        self._body.setStyleSheet("background: transparent;")
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(2, 2, 4, 6)
        self._body_lay.setSpacing(3)
        self.scroll.setWidget(self._body)
        root.addWidget(self.scroll, 1)

        self.apply_palette(palette)

    def _scale(self) -> float:
        return max(0.85, min(1.75, float(self._zoom_pct) / 100.0))

    def _base_font_px(self) -> int:
        sc = self._scale()
        fpt = float(self._palette.get("font_pt") or 11)
        return max(12, round(fpt * 1.24 * sc))

    def _anchor_contains_global(self, gpos: QPoint) -> bool:
        anchor = self.parentWidget()
        if anchor is None or not anchor.isVisible():
            return False
        return anchor.rect().contains(anchor.mapFromGlobal(gpos))

    def consume_toggle_close_guard(self) -> bool:
        now = time.monotonic()
        if now < self._suppress_reopen_until:
            self._suppress_reopen_until = 0.0
            return True
        return False

    def showEvent(self, event: Any) -> None:
        self._suppress_reopen_until = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        super().showEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.rect().contains(event.position().toPoint()):
            gpos = event.globalPosition().toPoint()
            if self._anchor_contains_global(gpos):
                self._suppress_reopen_until = time.monotonic() + 0.14
            # Clicking anywhere outside closes the dropdown without replaying the click to underlying rows/buttons
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
            self._closing_internally = True
            try:
                self.hide()
            finally:
                self._closing_internally = False
            event.accept()
            return
        super().mousePressEvent(event)

    def hideEvent(self, event: Any) -> None:
        if not self._closing_internally and self._anchor_contains_global(QCursor.pos()):
            self._suppress_reopen_until = time.monotonic() + 0.14
        super().hideEvent(event)

    def apply_palette(self, pal: dict[str, Any], *, zoom_pct: int | None = None) -> None:
        self._palette = pal
        if zoom_pct is not None:
            self._zoom_pct = max(50, min(200, int(zoom_pct)))
        base_px = self._base_font_px()
        is_light = _is_light(pal)
        bg = pal.get("panel", "#0f151e")
        bd = pal.get("accent", "#60a5fa") if not is_light else pal.get("line", "#cbd5e1")
        muted = pal.get("muted", "#96a4b8")
        self.setStyleSheet(
            f"QFrame#LeaguePickerPopup {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 9px; }}"
        )
        search_px = max(15, base_px + 1)
        pill_px = max(13, base_px - 1)
        hint_px = max(12, base_px - 1)
        clr_px = max(13, base_px - 1)
        self.le_search.setStyleSheet(f"QLineEdit {{ font-size: {search_px}px; padding: 7px 11px; }}")
        for b in self._cont_btns.values():
            b.setStyleSheet(f"QPushButton {{ padding: 4px 9px; font-size: {pill_px}px; font-weight: 600; }}")
        self.lbl_multi_hint.setStyleSheet(f"color: {muted}; font-size: {hint_px}px; background: transparent;")
        self.btn_clear_all.setStyleSheet(f"QPushButton {{ padding: 4px 11px; font-size: {clr_px}px; font-weight: 600; }}")
        self._sync_clear_all_btn()

    def _sync_clear_all_btn(self) -> None:
        n = len(self._selected_list)
        self.btn_clear_all.setText(f"Clear All ({n})" if n > 0 else "Clear All")
        self.btn_clear_all.setEnabled(n > 0)
        self.btn_clear_all.setProperty("variant", "active" if n > 0 else "")
        self.btn_clear_all.style().unpolish(self.btn_clear_all)
        self.btn_clear_all.style().polish(self.btn_clear_all)

    def configure(
        self,
        leagues: list[dict[str, Any]],
        selected: list[str] | tuple[str, ...] | str,
        palette: dict[str, Any],
        *,
        zoom_pct: int | None = None,
    ) -> None:
        self._leagues = list(leagues or [])
        self._grouped_cache = _group_leagues_by_continent_country(self._leagues)
        if isinstance(selected, str):
            sel_clean = [selected] if selected.strip() else []
        else:
            sel_clean = list(dict.fromkeys(str(x).strip() for x in (selected or ()) if str(x or "").strip()))
        self._selected_list = sel_clean
        self._last_anchor_league = sel_clean[-1] if sel_clean else ""
        self.apply_palette(palette, zoom_pct=zoom_pct)
        self._continent_filter = "All"
        # Auto-expand every country holding any currently selected lower-tier league
        self._expanded_countries.clear()
        if self._selected_list:
            sel_set = set(self._selected_list)
            for _cont, c_blocks in self._grouped_cache:
                for cb in c_blocks:
                    lgs = cb["leagues"]
                    for idx_l, lg in enumerate(lgs):
                        if lg["name"] in sel_set and idx_l >= self._HEADLINE_COUNT:
                            self._expanded_countries.add(cb["nation_key"] or cb["nation_name"])
                            break
        self.le_search.blockSignals(True)
        self.le_search.clear()
        self.le_search.blockSignals(False)
        self._sync_cont_pills()
        self._sync_clear_all_btn()
        self._rebuild_list()
        self.scroll.verticalScrollBar().setValue(0)

    def _sync_cont_pills(self) -> None:
        for k, b in self._cont_btns.items():
            on = k == self._continent_filter
            b.setChecked(on)
            b.setProperty("variant", "active" if on else "")
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_continent_filter(self, cont_key: str) -> None:
        self._continent_filter = cont_key
        self._sync_cont_pills()
        self._rebuild_list()
        self.scroll.verticalScrollBar().setValue(0)

    def _on_search_changed(self) -> None:
        self._rebuild_list()
        self.scroll.verticalScrollBar().setValue(0)

    def _toggle_country(self, country_id: str) -> None:
        if country_id in self._expanded_countries:
            self._expanded_countries.discard(country_id)
        else:
            self._expanded_countries.add(country_id)
        vpos = self.scroll.verticalScrollBar().value()
        self._rebuild_list()
        QTimer.singleShot(0, self, lambda p=vpos: self.scroll.verticalScrollBar().setValue(p))

    def _emit_selection(self) -> None:
        out = list(self._selected_list)
        self.leaguesChanged.emit(out)
        self.leagueSelected.emit(out[0] if len(out) == 1 else "")

    def _clear_all_selection(self, *, close_popup: bool = False) -> None:
        changed = bool(self._selected_list)
        self._selected_list = []
        self._last_anchor_league = ""
        self._refresh_visible_row_styles()
        self._sync_clear_all_btn()
        if close_popup:
            self._closing_internally = True
            try:
                self.hide()
            finally:
                self._closing_internally = False
        if changed or close_popup:
            self._emit_selection()

    def _pick(self, lg_name: str, *, force_modifiers: Qt.KeyboardModifier | None = None) -> None:
        if not lg_name:
            self._clear_all_selection(close_popup=True)
            return
        mods = force_modifiers if force_modifiers is not None else QApplication.keyboardModifiers()
        is_shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        is_ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)

        if is_shift:
            vis = self._visible_league_names
            if self._last_anchor_league in vis and lg_name in vis:
                i0 = vis.index(self._last_anchor_league)
                i1 = vis.index(lg_name)
                lo, hi = (i0, i1) if i0 <= i1 else (i1, i0)
                rng = vis[lo : hi + 1]
                if is_ctrl:
                    existing = set(self._selected_list)
                    for nm in rng:
                        if nm not in existing:
                            self._selected_list.append(nm)
                            existing.add(nm)
                else:
                    self._selected_list = list(rng)
            else:
                if lg_name not in self._selected_list:
                    self._selected_list.append(lg_name)
                self._last_anchor_league = lg_name
            self._refresh_visible_row_styles()
            self._sync_clear_all_btn()
            self._emit_selection()
            return

        if is_ctrl:
            if lg_name in self._selected_list:
                self._selected_list.remove(lg_name)
            else:
                self._selected_list.append(lg_name)
            self._last_anchor_league = lg_name
            self._refresh_visible_row_styles()
            self._sync_clear_all_btn()
            self._emit_selection()
            return

        # Plain single-click: pick just this league and close immediately
        self._selected_list = [lg_name]
        self._last_anchor_league = lg_name
        self._sync_clear_all_btn()
        self._closing_internally = True
        try:
            self.hide()
        finally:
            self._closing_internally = False
        self._emit_selection()

    def clear_state(self) -> None:
        self._closing_internally = True
        try:
            self.hide()
        finally:
            self._closing_internally = False
        self._leagues = []
        self._grouped_cache = []
        self._selected_list = []
        self._last_anchor_league = ""
        self._visible_league_names = []
        self._row_btns.clear()
        self._b_all = None
        self._expanded_countries.clear()
        self._clear_body()
        self._sync_clear_all_btn()

    def _clear_body(self) -> None:
        self._visible_league_names = []
        self._row_btns.clear()
        self._b_all = None
        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _style_league_btn(self, btn: QPushButton, lg: dict[str, Any], indent: int, is_sel: bool) -> None:
        pal = self._palette
        is_light = _is_light(pal)
        base_px = self._base_font_px()
        nm = str(lg["name"])
        cnt = int(lg.get("count") or 0)
        is_loaded = bool(lg.get("is_loaded"))
        suffix = f"  ({cnt})" if cnt > 0 else ""
        if is_loaded:
            suffix = f"  ●{suffix}"
        prefix = "✓  " if is_sel else ""
        btn.setText(f"{prefix}{nm}{suffix}".replace("&", "&&"))
        accent = pal.get("accent", "#60a5fa")
        hover_bg = "rgba(37, 99, 235, 0.12)" if is_light else "rgba(96, 165, 250, 0.16)"
        sel_bg = "rgba(37, 99, 235, 0.20)" if is_light else "rgba(96, 165, 250, 0.26)"
        fg = pal.get("text_strong", "#ffffff") if not is_light else "#0f172a"
        pad_l = 12 + indent
        row_px = max(16, base_px + 2)
        btn.setStyleSheet(
            f"QPushButton {{ text-align: left; border: none; border-radius: 6px; "
            f"padding: 8px 12px 8px {pad_l}px; font-size: {row_px}px; "
            f"font-weight: {'700' if is_sel else '600'}; "
            f"color: {accent if is_sel else fg}; "
            f"background-color: {sel_bg if is_sel else 'transparent'}; }}"
            f"QPushButton:hover {{ background-color: {hover_bg}; }}"
        )

    def _style_all_btn(self) -> None:
        if self._b_all is None:
            return
        pal = self._palette
        is_light = _is_light(pal)
        base_px = self._base_font_px()
        is_all = not self._selected_list
        accent = pal.get("accent", "#60a5fa")
        sel_bg = "rgba(37, 99, 235, 0.20)" if is_light else "rgba(96, 165, 250, 0.26)"
        hover_bg = "rgba(37, 99, 235, 0.12)" if is_light else "rgba(96, 165, 250, 0.16)"
        fg = pal.get("text_strong", "#ffffff") if not is_light else "#0f172a"
        row_px = max(16, base_px + 2)
        self._b_all.setStyleSheet(
            f"QPushButton {{ text-align: left; border: none; border-radius: 6px; padding: 8px 12px; "
            f"font-size: {row_px}px; font-weight: 700; color: {accent if is_all else fg}; "
            f"background-color: {sel_bg if is_all else 'transparent'}; }}"
            f"QPushButton:hover {{ background-color: {hover_bg}; }}"
        )

    def _refresh_visible_row_styles(self) -> None:
        sel_set = set(self._selected_list)
        self._style_all_btn()
        for nm, (btn, lg, indent) in self._row_btns.items():
            self._style_league_btn(btn, lg, indent, nm in sel_set)

    def _make_league_row(self, lg: dict[str, Any], *, indent: int = 0) -> QPushButton:
        row_px = max(16, self._base_font_px() + 2)
        nm = str(lg["name"])
        cnt = int(lg.get("count") or 0)
        nk = str(lg.get("nation_key") or "")
        is_sel = nm in self._selected_list
        is_loaded = bool(lg.get("is_loaded"))

        btn = QPushButton(self._body)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFlat(True)
        fw, fh = max(24, round(row_px * 1.55)), max(17, round(row_px * 1.08))
        if nk and nk.upper() != "XX":
            pm = flag_pixmap(nk, fw, fh)
            if not pm.isNull():
                btn.setIcon(QIcon(pm))
                btn.setIconSize(QSize(fw, fh))
        self._style_league_btn(btn, lg, indent, is_sel)
        btn.setToolTip(
            f"{nm} — {cnt} clubs"
            + (" (Loaded / Playable League)" if is_loaded else " (Unloaded / Generic League)")
            + "\nClick: select only this · Ctrl+Click: toggle multi-select · Shift+Click: range"
        )
        btn.clicked.connect(lambda _c=False, name=nm: self._pick(name))
        self._visible_league_names.append(nm)
        self._row_btns[nm] = (btn, lg, indent)
        return btn

    def _rebuild_list(self) -> None:
        self._clear_body()
        pal = self._palette
        is_light = _is_light(pal)
        base_px = self._base_font_px()
        q_raw = self.le_search.text().strip()
        q_fold = _fold_league_search(q_raw)
        q_tokens = [t for t in q_fold.split() if t]
        accent = pal.get("accent", "#60a5fa")
        muted = pal.get("muted", "#96a4b8")
        line_c = pal.get("line_soft", "#1a2230")
        hover_bg = "rgba(37, 99, 235, 0.12)" if is_light else "rgba(96, 165, 250, 0.16)"
        hdr_px = max(13, base_px - 1)
        exp_px = max(14, base_px)
        efw, efh = max(20, round(exp_px * 1.45)), max(14, round(exp_px * 1.02))

        # Top "All Leagues" reset button
        b_all = QPushButton(f"All Leagues  ({len(self._leagues)})", self._body)
        b_all.setCursor(Qt.CursorShape.PointingHandCursor)
        b_all.setFlat(True)
        b_all.clicked.connect(lambda: self._pick(""))
        self._b_all = b_all
        self._style_all_btn()
        self._body_lay.addWidget(b_all)

        grouped = self._grouped_cache or _group_leagues_by_continent_country(self._leagues)
        shown_any = False

        for cont, c_blocks in grouped:
            if self._continent_filter != "All" and cont != self._continent_filter:
                continue
            cont_hay = _fold_league_search(f"{cont} {_CONTINENT_SHORT.get(cont, '')}")
            cont_words = tuple(w.strip(".&") for w in cont_hay.split() if w.strip(".&"))

            def _tok_hits_cont(tok: str, _words: tuple[str, ...] = cont_words) -> bool:
                t = tok.strip(".&")
                return bool(t) and len(t) >= 2 and any(w.startswith(t) for w in _words)

            cont_matches_q = bool(q_tokens and all(_tok_hits_cont(tok) for tok in q_tokens))
            filtered_blocks: list[tuple[dict[str, Any], list[dict[str, Any]], bool]] = []
            for cb in c_blocks:
                cname_f = _fold_league_search(cb["nation_name"])
                nkey_f = cb["nation_key"].lower()
                country_matches_q = bool(
                    q_tokens
                    and (cont_matches_q or all((tok in cname_f or tok == nkey_f or _tok_hits_cont(tok)) for tok in q_tokens))
                )
                if not q_tokens or country_matches_q:
                    filtered_blocks.append((cb, cb["leagues"], bool(q_tokens and not cont_matches_q)))
                else:
                    hits = [
                        lg for lg in cb["leagues"]
                        if all(
                            (tok in f"{cname_f} {nkey_f} {_fold_league_search(lg['name'])}" or _tok_hits_cont(tok))
                            for tok in q_tokens
                        )
                    ]
                    if hits:
                        filtered_blocks.append((cb, hits, True))
            if not filtered_blocks:
                continue

            shown_any = True
            tot_lgs = sum(len(lgs) for _, lgs, _ in filtered_blocks)
            chdr = QLabel(f"{cont.upper()}   ·   {tot_lgs} league{'s' if tot_lgs != 1 else ''}", self._body)
            chdr.setStyleSheet(
                f"color: {accent}; font-size: {hdr_px}px; font-weight: 800; letter-spacing: 0.6px; "
                f"padding: 11px 6px 5px 6px; border-bottom: 1px solid {line_c};"
            )
            self._body_lay.addWidget(chdr)

            for bi, (cb, lgs, force_expand) in enumerate(filtered_blocks):
                cid = cb["nation_key"] or cb["nation_name"]
                is_exp = force_expand or (cid in self._expanded_countries)
                nk = cb["nation_key"]
                nname = cb["nation_name"]
                nname_esc = nname.replace("&", "&&")

                if len(lgs) <= self._HEADLINE_COUNT or is_exp:
                    for lg in lgs:
                        self._body_lay.addWidget(self._make_league_row(lg))
                    if len(lgs) > self._HEADLINE_COUNT and not force_expand:
                        b_col = QPushButton(f"▾  {nname_esc} — hide {len(lgs) - self._HEADLINE_COUNT} lower leagues", self._body)
                        b_col.setCursor(Qt.CursorShape.PointingHandCursor)
                        b_col.setFlat(True)
                        if nk and nk.upper() != "XX":
                            pm = flag_pixmap(nk, efw, efh)
                            if not pm.isNull():
                                b_col.setIcon(QIcon(pm))
                                b_col.setIconSize(QSize(efw, efh))
                        b_col.setStyleSheet(
                            f"QPushButton {{ text-align: left; border: none; border-radius: 5px; "
                            f"padding: 4px 10px 4px 18px; font-size: {exp_px}px; font-weight: 600; color: {muted}; background: transparent; }}"
                            f"QPushButton:hover {{ color: {accent}; background-color: {hover_bg}; }}"
                        )
                        b_col.clicked.connect(lambda _c=False, k=cid: self._toggle_country(k))
                        self._body_lay.addWidget(b_col)
                else:
                    for lg in lgs[: self._HEADLINE_COUNT]:
                        self._body_lay.addWidget(self._make_league_row(lg))
                    rem = len(lgs) - self._HEADLINE_COUNT
                    b_exp = QPushButton(f"▸  {nname_esc} — {rem} more league{'s' if rem != 1 else ''}", self._body)
                    b_exp.setCursor(Qt.CursorShape.PointingHandCursor)
                    b_exp.setFlat(True)
                    if nk and nk.upper() != "XX":
                        pm = flag_pixmap(nk, efw, efh)
                        if not pm.isNull():
                            b_exp.setIcon(QIcon(pm))
                            b_exp.setIconSize(QSize(efw, efh))
                    b_exp.setStyleSheet(
                        f"QPushButton {{ text-align: left; border: none; border-radius: 5px; "
                        f"padding: 5px 10px 5px 18px; font-size: {exp_px}px; font-weight: 600; "
                        f"color: {muted}; background: transparent; }}"
                        f"QPushButton:hover {{ color: {accent}; background-color: {hover_bg}; }}"
                    )
                    b_exp.clicked.connect(lambda _c=False, k=cid: self._toggle_country(k))
                    self._body_lay.addWidget(b_exp)

                # Distinct vertical spacing between countries so each country pyramid reads clearly
                if bi < len(filtered_blocks) - 1:
                    sp = QFrame(self._body)
                    sp.setFixedHeight(10)
                    sp.setStyleSheet("QFrame { background: transparent; border: none; }")
                    self._body_lay.addWidget(sp)

        if not shown_any:
            lbl_empty = QLabel("No leagues match your search.", self._body)
            lbl_empty.setObjectName("MutedLabel")
            lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_empty.setStyleSheet(f"color: {muted}; font-size: {max(15, base_px + 1)}px; padding: 24px;")
            self._body_lay.addWidget(lbl_empty)

        self._body_lay.addStretch(1)


class _LeaguePickerButton(QPushButton):
    """Toolbar dropdown button backed by _LeaguePickerPopup (continent/country-flag searchable multi-select picker)."""

    leagueChanged = Signal(str)
    leaguesChanged = Signal(list)

    def __init__(self, palette: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__("All Leagues ▾", parent)
        self._palette = palette
        self._zoom_pct: int = 100
        self._leagues: list[dict[str, Any]] = []
        self._league_by_name: dict[str, dict[str, Any]] = {}
        self._selected_list: list[str] = []
        self._popup = _LeaguePickerPopup(palette, self)
        self._popup.leaguesChanged.connect(self._on_popup_leagues_changed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(155)
        self.setMaximumWidth(280)
        self.setIconSize(QSize(18, 13))
        self.setToolTip(
            "Choose one or more domestic leagues (loaded or unloaded), organized by continent & country with flags and instant search.\n"
            "Click: pick 1 · Ctrl+Click: multi-select · Shift+Click: range"
        )
        self.clicked.connect(self._open_popup)

    def currentData(self) -> str:
        return self._selected_list[0] if len(self._selected_list) == 1 else ""

    def selected_leagues(self) -> list[str]:
        return list(self._selected_list)

    def set_palette(self, palette: dict[str, Any], *, zoom_pct: int | None = None) -> None:
        self._palette = palette
        if zoom_pct is not None:
            self._zoom_pct = max(50, min(200, int(zoom_pct)))
        self._popup.apply_palette(palette, zoom_pct=self._zoom_pct)

    def set_leagues(self, leagues: list[dict[str, Any]], *, preserve_selection: bool = True) -> None:
        self._leagues = list(leagues or [])
        self._league_by_name = {str(d.get("name") or ""): d for d in self._leagues if d.get("name")}
        if not preserve_selection:
            self._selected_list = []
        elif self._selected_list:
            self._selected_list = [lg for lg in self._selected_list if lg in self._league_by_name]
        self._sync_button_face()

    def set_selected_leagues(self, leagues: list[str] | tuple[str, ...], *, emit: bool = False) -> None:
        clean = list(dict.fromkeys(str(x or "").strip() for x in (leagues or ()) if str(x or "").strip()))
        if self._league_by_name:
            clean = [lg for lg in clean if lg in self._league_by_name]
        changed = clean != self._selected_list
        self._selected_list = clean
        self._sync_button_face()
        if emit and changed:
            self.leaguesChanged.emit(list(self._selected_list))
            self.leagueChanged.emit(self.currentData())

    def set_selected_league(self, league_name: str, *, emit: bool = False) -> None:
        want = str(league_name or "").strip()
        self.set_selected_leagues([want] if want else [], emit=emit)

    def clear_leagues(self) -> None:
        self._popup.clear_state()
        self._leagues = []
        self._league_by_name = {}
        self._selected_list = []
        self._sync_button_face()

    def _sync_button_face(self) -> None:
        n_sel = len(self._selected_list)
        if n_sel == 0:
            self.setIcon(QIcon())
            self.setText("All Leagues ▾")
            self.setProperty("variant", "")
            self.setToolTip(
                "Choose one or more domestic leagues (loaded or unloaded), organized by continent & country with flags and instant search.\n"
                "Click: pick 1 · Ctrl+Click: multi-select · Shift+Click: range"
            )
        elif n_sel == 1:
            sel = self._selected_list[0]
            info = self._league_by_name.get(sel)
            nk = str(info.get("nation_key") or "") if info else ""
            if nk and nk.upper() != "XX":
                pm = flag_pixmap(nk, 18, 13)
                self.setIcon(QIcon(pm) if not pm.isNull() else QIcon())
                self.setIconSize(QSize(18, 13))
            else:
                self.setIcon(QIcon())
            disp = sel if len(sel) <= 24 else (sel[:23] + "…")
            self.setText(f"{disp} ▾".replace("&", "&&"))
            self.setProperty("variant", "active")
            self.setToolTip(f"Selected League: {sel}\nOpen dropdown to Ctrl+Click / Shift+Click more leagues or Clear All.")
        else:
            nks = {
                str((self._league_by_name.get(lg) or {}).get("nation_key") or "").upper()
                for lg in self._selected_list
            }
            nks.discard("")
            nks.discard("XX")
            if len(nks) == 1:
                pm = flag_pixmap(next(iter(nks)), 18, 13)
                self.setIcon(QIcon(pm) if not pm.isNull() else QIcon())
                self.setIconSize(QSize(18, 13))
            else:
                self.setIcon(QIcon())
            self.setText(f"{n_sel} Leagues ▾")
            self.setProperty("variant", "active")
            shown = self._selected_list[:12]
            extra_s = f"\n…and {n_sel - len(shown)} more" if n_sel > len(shown) else ""
            self.setToolTip("Selected Leagues:\n• " + "\n• ".join(shown) + extra_s)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._popup.isVisible():
                self._popup._closing_internally = True
                try:
                    self._popup.hide()
                finally:
                    self._popup._closing_internally = False
                event.accept()
                return
            if self._popup.consume_toggle_close_guard():
                event.accept()
                return
        super().mousePressEvent(event)

    def _open_popup(self) -> None:
        if self._popup.isVisible():
            self._popup._closing_internally = True
            try:
                self._popup.hide()
            finally:
                self._popup._closing_internally = False
            return
        if self._popup.consume_toggle_close_guard():
            return
        self._popup.configure(self._leagues, self._selected_list, self._palette, zoom_pct=self._zoom_pct)
        sc = max(0.85, min(1.6, float(self._zoom_pct) / 100.0))
        pop_w = round(520 * sc)
        pop_h = round(560 * sc)
        anchor = self.mapToGlobal(QPoint(0, self.height() + 2))
        btn_center = self.mapToGlobal(self.rect().center())
        scr = QApplication.screenAt(btn_center) or self.screen() or QApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            pop_w = min(pop_w, max(340, geo.width() - 16))
            pop_h = min(pop_h, max(280, geo.height() - 16))
            px = min(anchor.x(), geo.right() - pop_w - 6)
            py = anchor.y()
            if py + pop_h > geo.bottom() - 6:
                above_y = self.mapToGlobal(QPoint(0, 0)).y() - pop_h - 2
                py = above_y if above_y >= geo.top() + 6 else max(geo.top() + 6, geo.bottom() - pop_h - 6)
            anchor = QPoint(max(geo.left() + 6, px), max(geo.top() + 6, py))
        self._popup.setMinimumHeight(min(360, pop_h))
        self._popup.resize(pop_w, pop_h)
        self._popup.move(anchor)
        self._popup.show()
        self._popup.le_search.setFocus()

    def _on_popup_leagues_changed(self, lg_names: list[str]) -> None:
        clean = list(dict.fromkeys(str(x or "").strip() for x in (lg_names or ()) if str(x or "").strip()))
        if clean != self._selected_list:
            self._selected_list = clean
            self._sync_button_face()
            self.leaguesChanged.emit(list(self._selected_list))
            self.leagueChanged.emit(self.currentData())


_POSITIVE_ONLY_EXTRA_KEYS = frozenset({
    "stadium_cap", "stadium_seated", "stadium_expansion", "stadium_built",
    "training_fac", "youth_fac", "corp_fac", "wage_budget_wk", "avg_height",
})


def _finite_num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        fv = float(v)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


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
        self._extras_by_uid: dict[int, dict[str, Any]] = {}
        self._row_order: list[int] | None = None
        self._selected_col_keys: list[str] = list(_DEFAULT_CLUB_COLS)
        self._cols: list[tuple[str, str, int, bool, int, bool, str, str, str]] = [
            _CLUB_COL_BY_KEY[k] for k in self._selected_col_keys if k in _CLUB_COL_BY_KEY
        ]
        self._palette: dict[str, Any] = resolve_palette(None)
        self._currency: str = "EUR"
        self._eur_rate: float = 1.18
        self._height_unit: str = "cm"
        self._sort_key: str = "total_value"
        self._sort_rust_col: int = 7
        self._sort_desc: bool = True

    def _raw_row(self, row: int) -> int:
        if self._row_order is not None and 0 <= row < len(self._row_order):
            return self._row_order[row]
        return row

    def clear(self) -> None:
        self.beginResetModel()
        self._parsed = None
        self._extras_by_uid = {}
        self._row_order = None
        self.endResetModel()

    def _resolve_visible_cols(self, col_keys: list[str], privacy: dict[str, Any]) -> list[tuple[str, str, int, bool, int, bool, str, str, str]]:
        out: list[tuple[str, str, int, bool, int, bool, str, str, str]] = []
        seen: set[str] = set()
        for k in col_keys:
            spec = _CLUB_COL_BY_KEY.get(k)
            if spec is not None and k not in seen and _col_allowed_by_privacy(spec[6], privacy):
                seen.add(k)
                out.append(spec)
        if not out:
            out = [_CLUB_COL_BY_KEY["club"], _CLUB_COL_BY_KEY["nation"]]
        return out

    def _compute_extra_sort_order(
        self,
        parsed: dict[str, Any] | None,
        extras_by_uid: dict[int, dict[str, Any]],
        sort_key: str,
        sort_desc: bool,
        privacy: dict[str, Any] | None = None,
        row_indices: list[int] | None = None,
    ) -> list[int] | None:
        spec = _CLUB_COL_BY_KEY.get(sort_key)
        if parsed is None or spec is None or spec[2] >= 0:
            return row_indices
        if privacy and not _col_allowed_by_privacy(spec[6], privacy):
            return row_indices
        n_rows = int(parsed["n_rows"])
        iter_rows: Any = row_indices if row_indices is not None else range(n_rows)
        if (len(row_indices) if row_indices is not None else n_rows) <= 1:
            return row_indices
        buf = parsed["buf"]
        rec_start = parsed["rec_start"]
        pos_only = sort_key in _POSITIVE_ONLY_EXTRA_KEYS
        present: list[tuple[Any, int]] = []
        missing: list[int] = []
        for r in iter_rows:
            rec_off = rec_start + r * _CLUB_REC_SIZE
            (
                club_uid, _tot_v, _avg_v, total_wage_yr, _bal, _tbud,
                _rep, _nid, _mnid,
                squad_count, _tot_g, _tp_uid,
                _avg_age, avg_ca, _top11, avg_pa, _avg_proj, _avg_ip, _avg_oop, _avg_r,
                _dpos, live_pts, _mgr_ca,
                _wk, mgr_age, academy, youth_rec, flags,
                _bg, _fg,
            ) = _CLUB_REC_STRUCT.unpack_from(buf, rec_off)
            ex = extras_by_uid.get(int(club_uid)) or {}
            val: Any = None
            if sort_key == "live_pts":
                val = None if live_pts == _LIVE_PTS_NONE else int(live_pts)
            elif sort_key == "last_pos":
                fv = _finite_num(ex.get("last_pos"))
                val = int(fv) if (fv is not None and fv > 0) else None
            elif sort_key == "loaded_status":
                val = 1 if (flags & 2) else 0
            elif sort_key == "parent_club":
                s = str(ex.get("parent_club") or "").strip().casefold()
                val = s if s else None
            elif sort_key == "academy":
                val = int(academy) if academy > 0 else None
            elif sort_key == "youth_rec":
                val = int(youth_rec) if youth_rec > 0 else None
            elif sort_key == "mgr_age":
                val = int(mgr_age) if mgr_age != 255 else None
            elif sort_key == "wage_wk":
                val = (total_wage_yr / 52.0) if total_wage_yr > 0 else None
            elif sort_key == "avg_wage_yr":
                val = (total_wage_yr / squad_count) if (total_wage_yr > 0 and squad_count > 0) else None
            elif sort_key == "avg_gap":
                val = (avg_pa - avg_ca) if (math.isfinite(avg_pa) and math.isfinite(avg_ca)) else None
            else:
                v = ex.get(sort_key)
                if v is not None and not isinstance(v, bool):
                    if isinstance(v, str):
                        s = v.strip().casefold()
                        val = s if s else None
                    else:
                        fv = _finite_num(v)
                        if fv is not None and (not pos_only or fv > 0.0):
                            val = fv
            if val is None:
                missing.append(r)
            else:
                present.append((val, r))
        present.sort(key=lambda it: it[0], reverse=bool(sort_desc))
        return [r for _, r in present] + missing

    def set_visible_columns(self, privacy: dict[str, Any], col_keys: list[str] | None = None) -> None:
        if col_keys is not None:
            self._selected_col_keys = list(col_keys)
        new_cols = self._resolve_visible_cols(self._selected_col_keys, privacy)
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
        col_keys: list[str] | None = None,
        extras_by_uid: dict[int, dict[str, Any]] | None = None,
        sort_key: str = "",
        height_unit: str = "cm",
        allowed_leagues: set[str] | None = None,
    ) -> tuple[int, int, int]:
        parsed = _unpack_clubs_buf(buf)
        if col_keys is not None:
            self._selected_col_keys = list(col_keys)
        new_cols = self._resolve_visible_cols(self._selected_col_keys, privacy)
        eff_extras = extras_by_uid if extras_by_uid is not None else self._extras_by_uid

        filtered_indices: list[int] | None = None
        loaded_override: int | None = None
        if parsed is not None and allowed_leagues:
            arenas = parsed["arenas"]
            pbuf = parsed["buf"]
            rec_start = parsed["rec_start"]
            n_all = int(parsed["n_rows"])
            filtered_indices = []
            ld_c = 0
            for r in range(n_all):
                if _read_arena_str(arenas, 3, r) in allowed_leagues:
                    filtered_indices.append(r)
                    if pbuf[rec_start + r * _CLUB_REC_SIZE + 115] & 2:
                        ld_c += 1
            loaded_override = ld_c

        if sort_key and sort_key in _CLUB_COL_BY_KEY:
            eff_sort_key = sort_key
        elif sort_rust_col >= 0:
            eff_sort_key = next((c[0] for c in _CLUB_COL_SPECS if c[2] == sort_rust_col), "total_value")
        else:
            eff_sort_key = "total_value"
        eff_spec = _CLUB_COL_BY_KEY.get(eff_sort_key)
        if eff_spec is None or not _col_allowed_by_privacy(eff_spec[6], privacy):
            eff_sort_key = "total_value"
            sort_rust_col = 7
            sort_desc = True
            row_order = filtered_indices
        else:
            row_order = self._compute_extra_sort_order(
                parsed, eff_extras, eff_sort_key, sort_desc, privacy=privacy, row_indices=filtered_indices
            )
        self.beginResetModel()
        self._parsed = parsed
        self._extras_by_uid = eff_extras
        self._row_order = row_order
        self._cols = new_cols
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self._height_unit = height_unit
        self._sort_key = eff_sort_key
        self._sort_rust_col = sort_rust_col
        self._sort_desc = sort_desc
        self.endResetModel()
        if parsed is None:
            return 0, 0, 0
        shown_n = len(row_order) if row_order is not None else int(parsed["n_rows"])
        loaded_n = loaded_override if loaded_override is not None else int(parsed["n_loaded"])
        return shown_n, int(parsed["total_clubs"]), loaded_n

    def set_visual_context(
        self,
        *,
        palette: dict[str, Any],
        currency: str,
        eur_rate: float,
        height_unit: str | None = None,
    ) -> None:
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        if height_unit is not None:
            self._height_unit = height_unit
        if self.columnCount() > 0:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.columnCount() - 1)
        if self.rowCount() > 0 and self.columnCount() > 0:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def col_spec(self, col: int) -> tuple[str, str, int, bool, int, bool, str, str, str] | None:
        if 0 <= col < len(self._cols):
            return self._cols[col]
        return None

    def row_dict(self, row: int) -> dict[str, Any] | None:
        if self._parsed is None or not (0 <= row < self.rowCount()):
            return None
        d = _unpack_club_row_dict(self._parsed, self._raw_row(row))
        if d is not None:
            ex = self._extras_by_uid.get(int(d["club_uid"]))
            if ex:
                d["extras"] = ex
        return d

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid() or self._parsed is None:
            return 0
        if self._row_order is not None:
            return len(self._row_order)
        return int(self._parsed["n_rows"])

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._cols)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation != Qt.Orientation.Horizontal or not (0 <= section < len(self._cols)):
            return None
        ckey, lbl, _rcol, _dd, _w, align_r, _gate, _cat, tip = self._cols[section]
        if role == Qt.ItemDataRole.DisplayRole:
            if ckey == self._sort_key:
                return f"{lbl} {'▼' if self._sort_desc else '▲'}"
            return lbl
        if role == Qt.ItemDataRole.ForegroundRole:
            if ckey == self._sort_key:
                return QBrush(QColor(self._palette.get("accent", "#60a5fa")))
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{tip}\nClick: Sort · Right-Click: Edit Club Columns"
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int((Qt.AlignmentFlag.AlignRight if align_r else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or self._parsed is None:
            return None
        r = index.row()
        c = index.column()
        if not (0 <= r < self.rowCount() and 0 <= c < len(self._cols)):
            return None

        rr = self._raw_row(r)
        col_key, _lbl, _rcol, _dd, _w, align_r, _gate, _cat, _tip = self._cols[c]
        buf = self._parsed["buf"]
        rec_off = self._parsed["rec_start"] + rr * _CLUB_REC_SIZE
        arenas = self._parsed["arenas"]

        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int((Qt.AlignmentFlag.AlignRight if align_r else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)

        (
            club_uid, total_value, avg_value, total_wage_yr, balance, transfer_budget,
            reputation, _nation_id, _mgr_nation_id,
            squad_count, total_goals, _top_player_uid,
            avg_age, avg_ca, top11_ca, avg_pa, avg_proj_ca, avg_ip, avg_oop, avg_rating,
            display_pos, live_pts, mgr_ca,
            wonderkids, mgr_age, academy, youth_rec, flags,
            bg_rgb, fg_rgb,
        ) = _CLUB_REC_STRUCT.unpack_from(buf, rec_off)

        pal = self._palette
        is_managed = bool(flags & 1)
        has_loaded_lg = bool(flags & 2)
        is_human_mgr = bool(flags & 4)
        club_name_s = _read_arena_str(arenas, 0, rr)
        ex = self._extras_by_uid.get(int(club_uid)) or {}

        if role == Qt.ItemDataRole.DecorationRole:
            if col_key == "club":
                return club_badge_pixmap(
                    bg_rgb, fg_rgb, pal, club_uid=int(club_uid), club_name=club_name_s, width=18, height=15
                )
            if col_key == "nation":
                nkey = _read_arena_str(arenas, 2, rr)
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
                return _read_arena_str(arenas, 1, rr) or "—"
            if col_key == "league":
                return _read_arena_str(arenas, 3, rr) or "—"
            if col_key == "pos":
                if display_pos <= 0:
                    return "—"
                return f"#{display_pos} ({live_pts})" if live_pts != _LIVE_PTS_NONE else f"#{display_pos}"
            if col_key == "live_pts":
                return str(live_pts) if live_pts != _LIVE_PTS_NONE else "—"
            if col_key == "last_pos":
                lp = _finite_num(ex.get("last_pos"))
                return f"#{int(round(lp))}" if (lp is not None and lp > 0) else "—"
            if col_key == "loaded_status":
                return "Loaded" if has_loaded_lg else "Unloaded"
            if col_key == "parent_club":
                return str(ex.get("parent_club") or "").strip() or "—"
            if col_key == "manager":
                m = _read_arena_str(arenas, 4, rr)
                if not m:
                    return "—"
                return f"{m} (You)" if is_human_mgr else m
            if col_key == "mgr_ca":
                return str(mgr_ca) if mgr_ca >= 0 else "—"
            if col_key == "mgr_age":
                return str(mgr_age) if mgr_age != 255 else "—"
            if col_key == "squad":
                return str(squad_count)
            if col_key == "total_value":
                return _fmt_money(total_value, self._currency, self._eur_rate, zero_dash=True) if total_value > 0 else "—"
            if col_key == "avg_value":
                return _fmt_money(avg_value, self._currency, self._eur_rate, zero_dash=True) if avg_value > 0 else "—"
            if col_key == "wage_yr":
                return _fmt_money(total_wage_yr, self._currency, self._eur_rate, zero_dash=True) if total_wage_yr > 0 else "—"
            if col_key == "wage_wk":
                return _fmt_money(total_wage_yr / 52.0, self._currency, self._eur_rate, zero_dash=True) if total_wage_yr > 0 else "—"
            if col_key == "avg_wage_yr":
                return _fmt_money(total_wage_yr / squad_count, self._currency, self._eur_rate, zero_dash=True) if (total_wage_yr > 0 and squad_count > 0) else "—"
            if col_key == "wage_budget_wk":
                wb = _finite_num(ex.get("wage_budget_wk"))
                return _fmt_money(wb, self._currency, self._eur_rate, zero_dash=True) if (wb is not None and wb > 0) else "—"
            if col_key == "net_transfers":
                nt = _finite_num(ex.get("net_transfers"))
                return _fmt_signed_money(int(round(nt)), self._currency, self._eur_rate) if nt is not None else "—"
            if col_key == "reputation":
                return f"{reputation:,}" if reputation >= 0 else "—"
            if col_key == "avg_age":
                return f"{avg_age:.1f}" if math.isfinite(avg_age) else "—"
            if col_key == "avg_ca":
                return f"{avg_ca:.1f}" if math.isfinite(avg_ca) else "—"
            if col_key == "top11_ca":
                return f"{top11_ca:.1f}" if math.isfinite(top11_ca) else "—"
            if col_key == "max_ca":
                fv = _finite_num(ex.get("max_ca"))
                return str(int(round(fv))) if fv is not None else "—"
            if col_key == "avg_pa":
                return f"{avg_pa:.1f}" if math.isfinite(avg_pa) else "—"
            if col_key == "max_pa":
                fv = _finite_num(ex.get("max_pa"))
                return str(int(round(fv))) if fv is not None else "—"
            if col_key == "avg_gap":
                return f"{(avg_pa - avg_ca):.1f}" if (math.isfinite(avg_pa) and math.isfinite(avg_ca)) else "—"
            if col_key == "avg_proj_ca":
                return f"{avg_proj_ca:.1f}" if math.isfinite(avg_proj_ca) else "—"
            if col_key == "avg_dev_pct":
                fv = _finite_num(ex.get("avg_dev_pct"))
                return f"{fv:.1f}%" if fv is not None else "—"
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
            if col_key == "total_assists":
                fv = _finite_num(ex.get("total_assists"))
                return f"{int(round(fv)):,}" if fv is not None else "—"
            if col_key == "total_caps":
                fv = _finite_num(ex.get("total_caps"))
                return f"{int(round(fv)):,}" if fv is not None else "—"
            if col_key == "balance":
                return _fmt_signed_money(None if balance == _I64_MIN else balance, self._currency, self._eur_rate)
            if col_key == "transfer_budget":
                return _fmt_signed_money(None if transfer_budget == _I64_MIN else transfer_budget, self._currency, self._eur_rate)
            if col_key == "top_player":
                return _read_arena_str(arenas, 5, rr) or "—"
            if col_key in ("stadium_cap", "stadium_seated", "stadium_expansion"):
                fv = _finite_num(ex.get(col_key))
                return f"{int(round(fv)):,}" if (fv is not None and fv > 0) else "—"
            if col_key == "stadium_built":
                fv = _finite_num(ex.get("stadium_built"))
                return str(int(round(fv))) if (fv is not None and fv > 0) else "—"
            if col_key == "academy":
                return str(academy) if academy > 0 else "—"
            if col_key == "youth_rec":
                return str(youth_rec) if youth_rec > 0 else "—"
            if col_key in ("training_fac", "youth_fac", "corp_fac"):
                fv = _finite_num(ex.get(col_key))
                return str(int(round(fv))) if (fv is not None and fv > 0) else "—"
            if col_key in ("u21_count", "loaned_in", "expiring_12m"):
                fv = _finite_num(ex.get(col_key))
                return str(int(round(fv))) if fv is not None else "—"
            if col_key == "avg_height":
                fv = _finite_num(ex.get("avg_height"))
                return format_height(fv, self._height_unit) if (fv is not None and fv > 0) else "—"
            if col_key == "avg_player_rep":
                fv = _finite_num(ex.get("avg_player_rep"))
                return f"{int(round(fv)):,}" if fv is not None else "—"
            return ""

        if role == Qt.ItemDataRole.ForegroundRole:
            if col_key == "club":
                bg_col = club_row_bg_color(
                    bg_rgb, fg_rgb, pal, club_uid=int(club_uid), club_name=club_name_s, emphasis=True
                )
                return QBrush(club_cell_fg_color(bg_col, pal, is_managed=is_managed))
            if col_key == "manager" and is_human_mgr:
                return QBrush(QColor("#d97706" if _is_light(pal) else "#facc15"))
            if col_key == "loaded_status":
                return QBrush(QColor(pal.get("good", "#3fb950") if has_loaded_lg else pal.get("muted", "#96a4b8")))
            if col_key in ("total_value", "avg_value", "wage_yr", "wage_wk", "avg_wage_yr", "wage_budget_wk", "transfer_budget"):
                return QBrush(QColor(pal.get("money", "#79b68a")))
            if col_key == "balance" and balance != _I64_MIN:
                if balance < 0:
                    return QBrush(QColor(pal.get("bad", "#f85149")))
                return QBrush(QColor(pal.get("money", "#79b68a")))
            if col_key == "net_transfers":
                nt_v = _finite_num(ex.get("net_transfers"))
                if nt_v is not None:
                    if nt_v < 0:
                        return QBrush(QColor(pal.get("bad", "#f85149")))
                    return QBrush(QColor(pal.get("money", "#79b68a")))
            if col_key == "mgr_ca" and mgr_ca >= 0:
                return QBrush(ability_color(mgr_ca, pal))
            if col_key == "avg_ca" and math.isfinite(avg_ca):
                return QBrush(ability_color(avg_ca, pal))
            if col_key == "top11_ca" and math.isfinite(top11_ca):
                return QBrush(ability_color(top11_ca, pal))
            if col_key == "max_ca":
                fv = _finite_num(ex.get("max_ca"))
                if fv is not None:
                    return QBrush(ability_color(fv, pal))
            if col_key == "avg_pa" and math.isfinite(avg_pa):
                return QBrush(ability_color(avg_pa, pal))
            if col_key == "max_pa":
                fv = _finite_num(ex.get("max_pa"))
                if fv is not None:
                    return QBrush(ability_color(fv, pal))
            if col_key == "avg_proj_ca" and math.isfinite(avg_proj_ca):
                return QBrush(ability_color(avg_proj_ca, pal))
            if col_key == "avg_ip" and math.isfinite(avg_ip):
                return QBrush(score_color(avg_ip, pal))
            if col_key == "avg_oop" and math.isfinite(avg_oop):
                return QBrush(score_color(avg_oop, pal))
            if col_key in ("training_fac", "youth_fac", "corp_fac"):
                fv = _finite_num(ex.get(col_key))
                if fv is not None and fv > 0:
                    return QBrush(stat_color(int(round(fv)), pal))
            if col_key == "academy" and academy > 0:
                return QBrush(stat_color(int(academy), pal))
            if col_key == "youth_rec" and youth_rec > 0:
                return QBrush(stat_color(int(youth_rec), pal))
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
            if col_key == "stadium_cap":
                cap_v = _finite_num(ex.get("stadium_cap"))
                if cap_v is not None and cap_v > 0:
                    parts_st = [f"Capacity: {int(round(cap_v)):,}"]
                    seat_v = _finite_num(ex.get("stadium_seated"))
                    if seat_v is not None and seat_v > 0:
                        parts_st.append(f"Seated: {int(round(seat_v)):,}")
                    exp_v = _finite_num(ex.get("stadium_expansion"))
                    if exp_v is not None and exp_v > 0:
                        parts_st.append(f"Max Expansion: {int(round(exp_v)):,}")
                    blt_v = _finite_num(ex.get("stadium_built"))
                    if blt_v is not None and blt_v > 0:
                        parts_st.append(f"Built: {int(round(blt_v))}")
                    return " · ".join(parts_st)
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
        is_own = bool(self._club.get("is_managed"))
        req_cols = list(
            dict.fromkeys(
                c[5] for c in _SQUAD_COL_CATALOG if _col_allowed_by_privacy(c[4], self._privacy, is_own_club=is_own)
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

        is_own = bool(self._club.get("is_managed"))
        vis_set = set(self._squad_col_keys)
        for ck, clbl, _ar, _w, gate, _qc in _SQUAD_COL_CATALOG:
            if not _col_allowed_by_privacy(gate, self._privacy, is_own_club=is_own):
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
        self._pending_facets_refresh: bool = False
        self._last_save_key: str = ""
        self._shown_count: int = 0
        self._total_count: int = 0
        self._loaded_count: int = 0
        self._sort_key: str = "total_value"
        self._sort_rust_col: int = 7
        self._sort_desc: bool = True
        self._club_col_keys: list[str] = _load_club_col_prefs()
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
            self.cb_league.clear_leagues()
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
        self._sort_key = "total_value"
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

        self.btn_edit_club_cols = QPushButton("Edit Club Columns", row1)
        self.btn_edit_club_cols.setIcon(club_columns_icon(self._palette, 16))
        self.btn_edit_club_cols.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_club_cols.setToolTip(
            "Edit Club Columns — choose & reorder stadium, facilities, avg PA, finances, squad depth & manager columns (also right-click any Clubs column header)"
        )
        self.btn_edit_club_cols.clicked.connect(self._open_edit_club_columns)

        self.btn_export_csv = QPushButton("Export CSV", row1)
        self.btn_export_csv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_csv.clicked.connect(self._export_csv)

        r1.addWidget(self.btn_loaded_only)
        r1.addWidget(self.btn_has_mgr)
        r1.addWidget(self.btn_edit_club_cols)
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
        self.cb_league = _LeaguePickerButton(self._palette, row2)
        self.cb_league.leaguesChanged.connect(lambda _lgs: self._on_filter_changed())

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
        hh = self.table_view.horizontalHeader()
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._on_club_header_context)
        hh.sectionClicked.connect(self._on_header_clicked)
        hh.sectionResized.connect(self._on_club_section_resized)
        hh.sectionDoubleClicked.connect(self._on_club_header_double_clicked)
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
        if self._ready and (self._pending_refresh or self._pending_facets_refresh):
            kind = self._pending_refresh
            need_facets = self._pending_facets_refresh
            self._pending_refresh = ""
            self._pending_facets_refresh = False
            if need_facets:
                self._populate_facets()
            if kind == "recompute":
                self._recompute_view()
            else:
                self.table_model.set_visual_context(
                    palette=self._palette,
                    currency=self._currency,
                    eur_rate=self._eur_rate,
                    height_unit=self._height_unit,
                )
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
        prev_cur = (self._currency, self._eur_rate)
        prev_hu = self._height_unit
        prev_font_pt = self._palette.get("font_pt")
        new_priv = dict(privacy or {})
        new_hu = ("ft" if str(height_unit).lower() == "ft" else "cm") if height_unit is not None else self._height_unit
        priv_changed = new_priv != prev_priv
        rep_priv_changed = bool(new_priv.get("hide_reputation")) != bool(prev_priv.get("hide_reputation"))
        cur_changed = (currency, eur_rate) != prev_cur
        hu_changed = new_hu != prev_hu
        zoom_changed = zoom_pct is not None and max(50, min(200, int(zoom_pct))) != self._zoom_pct
        font_changed = palette.get("font_pt") != prev_font_pt
        self._palette = palette
        self._currency = currency
        self._eur_rate = eur_rate
        self._privacy = new_priv
        self._height_unit = new_hu
        if zoom_pct is not None:
            self._zoom_pct = max(50, min(200, int(zoom_pct)))
        if hasattr(self, "cb_league"):
            self.cb_league.set_palette(palette, zoom_pct=self._zoom_pct)
        self._apply_row_metrics()
        if priv_changed:
            # Ensure active sort col is still allowed under updated privacy
            cur_spec = _CLUB_COL_BY_KEY.get(self._sort_key)
            if cur_spec is None or not _col_allowed_by_privacy(cur_spec[6], self._privacy):
                self._sort_key = "total_value"
                self._sort_rust_col = 7
                self._sort_desc = True
        self._sync_toolbar_state()
        if not self._ready:
            return
        if not self.isVisible():
            if rep_priv_changed:
                self._pending_facets_refresh = True
            self._pending_refresh = "recompute" if (priv_changed or self._pending_refresh == "recompute") else "visual"
            return
        self._pending_refresh = ""
        if rep_priv_changed or self._pending_facets_refresh:
            self._pending_facets_refresh = False
            self._populate_facets()
        if priv_changed:
            self._recompute_view()
        else:
            self.table_model.set_visual_context(
                palette=palette,
                currency=currency,
                eur_rate=eur_rate,
                height_unit=self._height_unit,
            )
            if zoom_changed or cur_changed or hu_changed or font_changed:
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
            self._sort_key = "total_value"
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
        gender = int(self.cb_gender.currentData() or 0)
        min_sq = int(self.sp_min_squad.value())
        if hasattr(self._state, "clubs_facets_rich"):
            nations, rich_leagues = self._state.clubs_facets_rich(gender=gender, min_squad=min_sq)
        else:
            nations, raw_lgs = self._state.clubs_facets(gender=gender, min_squad=min_sq)
            rich_leagues = [
                {"name": lg, "count": cnt, "nation_key": "", "nation_name": "", "avg_rep": 0.0, "is_loaded": False}
                for lg, cnt in raw_lgs
            ]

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

        self.cb_league.set_leagues(rich_leagues, preserve_selection=True)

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
        if hasattr(self, "btn_edit_club_cols"):
            is_cust = tuple(self._club_col_keys) != _DEFAULT_CLUB_COLS
            self.btn_edit_club_cols.setIcon(club_columns_icon(self._palette, 16, on_active=is_cust))
            self.btn_edit_club_cols.setProperty("variant", "active" if is_cust else "")
            self.btn_edit_club_cols.style().unpolish(self.btn_edit_club_cols)
            self.btn_edit_club_cols.style().polish(self.btn_edit_club_cols)

    def _apply_sort_preset(self, rcol: int, default_desc: bool) -> None:
        key_for_rcol = next((c[0] for c in _CLUB_COL_SPECS if c[2] == rcol), "total_value")
        if self._sort_key == key_for_rcol:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_key = key_for_rcol
            self._sort_rust_col = rcol
            self._sort_desc = default_desc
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
        self.cb_league.set_selected_league("", emit=False)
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
        self._sort_key = "total_value"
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
        sel_leagues = self.cb_league.selected_leagues()
        lg = sel_leagues[0] if len(sel_leagues) == 1 else ""
        allowed_leagues = set(sel_leagues) if len(sel_leagues) >= 2 else None
        gender = int(self.cb_gender.currentData() or 0)
        min_sq = int(self.sp_min_squad.value())

        rust_sort = self._sort_rust_col if self._sort_rust_col >= 0 else 7
        rust_desc = self._sort_desc if self._sort_rust_col >= 0 else True
        buf = self._state.query_clubs(
            query=self.le_search.text().strip(),
            nation_id=nid,
            league=lg,
            gender=gender,
            min_squad=min_sq,
            loaded_only=self.btn_loaded_only.isChecked(),
            has_manager_only=self.btn_has_mgr.isChecked(),
            sort_col=rust_sort,
            sort_desc=rust_desc,
        )
        extras_map = (
            self._state.clubs_extras(gender=gender)
            if hasattr(self._state, "clubs_extras")
            else {}
        )
        shown, total, loaded_n = self.table_model.set_rust_buffer(
            buf,
            palette=self._palette,
            currency=self._currency,
            eur_rate=self._eur_rate,
            privacy=self._privacy,
            sort_rust_col=self._sort_rust_col,
            sort_desc=self._sort_desc,
            col_keys=self._club_col_keys,
            extras_by_uid=extras_map,
            sort_key=self._sort_key,
            height_unit=self._height_unit,
            allowed_leagues=allowed_leagues,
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
                ck, hdr_lbl, _rc, _desc, def_w, _ar, _gate, _cat, _tip = spec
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
        ckey = spec[0]
        rcol = spec[2]
        def_desc = spec[3]
        if self._sort_key == ckey:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_key = ckey
            self._sort_rust_col = rcol
            self._sort_desc = def_desc
        self._sync_toolbar_state()
        self._recompute_view()

    def _open_edit_club_columns(self) -> None:
        from qt_ui.dialogs import EditClubColumnsDialog

        catalog: list[tuple[str, str, str, str]] = [
            (c[0], c[1], c[7], c[8])
            for c in _CLUB_COL_SPECS
            if _col_allowed_by_privacy(c[6], self._privacy)
        ]
        presets: list[tuple[str, list[str]]] = [
            (pname, [k for k in pcols if k in _CLUB_COL_BY_KEY and _col_allowed_by_privacy(_CLUB_COL_BY_KEY[k][6], self._privacy)])
            for pname, pcols in _CLUB_COL_PRESETS
        ]
        hidden_preserved: list[tuple[int, str]] = [
            (idx_h, k)
            for idx_h, k in enumerate(self._club_col_keys)
            if k in _CLUB_COL_BY_KEY and not _col_allowed_by_privacy(_CLUB_COL_BY_KEY[k][6], self._privacy)
        ]
        cur_vis = [k for k in self._club_col_keys if k in _CLUB_COL_BY_KEY and _col_allowed_by_privacy(_CLUB_COL_BY_KEY[k][6], self._privacy)]
        dlg = EditClubColumnsDialog(
            catalog=catalog,
            visible_keys=cur_vis,
            presets=presets,
            palette=self._palette,
            parent=self.window() or self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                chosen = list(dlg.result_columns())
                if chosen:
                    # Preserve privacy-hidden columns at their saved positions so temporary privacy never wipes preferences
                    for idx_h, hk in hidden_preserved:
                        if hk not in chosen:
                            chosen.insert(min(idx_h, len(chosen)), hk)
                    self._apply_club_columns(chosen)
        finally:
            dlg.hide()
            dlg.deleteLater()

    def _apply_club_columns(self, col_keys: list[str]) -> None:
        clean = list(dict.fromkeys(k for k in col_keys if k in _CLUB_COL_BY_KEY))
        if "club" in clean:
            clean.remove("club")
        clean.insert(0, "club")
        if len(clean) < 2:
            return
        self._club_col_keys = clean
        _save_club_col_prefs(clean)
        # If the user hid the currently sorted non-preset column, fall back cleanly so a sort indicator stays visible
        preset_rcols = {p[1] for p in self._SORT_PRESETS}
        if self._sort_key not in clean and self._sort_rust_col not in preset_rcols:
            self._sort_key = "total_value"
            self._sort_rust_col = 7
            self._sort_desc = True
        self._last_col_sig = ()
        self._sync_toolbar_state()
        if self._ready:
            self._recompute_view()
        else:
            self.table_model.set_visible_columns(self._privacy, self._club_col_keys)

    def _on_club_header_context(self, pos: QPoint) -> None:
        hh = self.table_view.horizontalHeader()
        logical = hh.logicalIndexAt(pos)
        spec = self.table_model.col_spec(logical) if logical >= 0 else None
        menu = QMenu(self)
        try:
            a_edit = menu.addAction(club_columns_icon(self._palette, 15), "Edit Club Columns…")
            a_hide = None
            if spec is not None and spec[0] != "club" and len(self.table_model._cols) > 2:
                menu.addSeparator()
                a_hide = menu.addAction(f"Hide '{spec[1]}' Column")
            menu.addSeparator()
            a_fit = menu.addAction("Auto-Fit Club Columns")
            a_reset = menu.addAction("Reset Default Club Columns")
            a_reset.setEnabled(tuple(self._club_col_keys) != _DEFAULT_CLUB_COLS)
            chosen = menu.exec(hh.mapToGlobal(pos))
            if chosen == a_edit:
                self._open_edit_club_columns()
            elif a_hide is not None and chosen == a_hide and spec is not None:
                self._apply_club_columns([k for k in self._club_col_keys if k != spec[0]])
            elif chosen == a_fit:
                self._user_resized_cols.clear()
                self._autosize_cols()
            elif chosen == a_reset:
                self._apply_club_columns(list(_DEFAULT_CLUB_COLS))
        finally:
            menu.hide()
            menu.deleteLater()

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
        headers = [f"{c[1]} ({self._currency})" if c[0] in _CLUB_MONEY_COL_KEYS else c[1] for c in cols]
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
