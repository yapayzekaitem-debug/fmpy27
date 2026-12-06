# language: Python 3.11+, file: logic/qt_ui/table_model.py, target: Virtualized QAbstractTableModel, FM27 cell delegate, multi-sort header, frozen column, and synced inline column filters
from __future__ import annotations

from collections import OrderedDict
import math
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QCoreApplication,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import analyze as core_analyze
from qt_ui.columns import (
    ColDef,
    STRICT_GROUP_BY_MEMBER,
    col_header_label,
    col_tooltip_parts,
    format_height,
    format_loan_tooltip_html,
    format_tooltip_html,
    is_col_hidden_by_privacy,
    is_col_masked_by_privacy,
    parse_height_bound,
    parse_money_bound,
)
from qt_ui.theme import (
    ability_color,
    club_badge_pixmap,
    club_cell_fg_color,
    club_row_bg_color,
    compute_loan_badge_layout,
    flag_strip_pixmap,
    hide_tooltip_if_left,
    hide_tooltip_now,
    loan_badge_hit_rect,
    loan_cell_tint_color,
    masked_stat_color,
    paint_name_with_loan_badge,
    score_color,
    stat_color,
)

ROLE_CELL_KIND = int(Qt.ItemDataRole.UserRole) + 1
ROLE_TAG_TEXT = int(Qt.ItemDataRole.UserRole) + 2
ROLE_SCORE_TEXT = int(Qt.ItemDataRole.UserRole) + 3
ROLE_SHORTLISTED = int(Qt.ItemDataRole.UserRole) + 15
ROLE_ON_LOAN = int(Qt.ItemDataRole.UserRole) + 16
ROLE_FLAG_KEYS = int(Qt.ItemDataRole.UserRole) + 4
ROLE_ROW_DICT = int(Qt.ItemDataRole.UserRole) + 5
ROLE_COL_KEY = int(Qt.ItemDataRole.UserRole) + 6
ROLE_IS_SORTED = int(Qt.ItemDataRole.UserRole) + 7
ROLE_IS_FILTERED = int(Qt.ItemDataRole.UserRole) + 8
ROLE_SORT_INDICATOR = int(Qt.ItemDataRole.UserRole) + 9
ROLE_BASE_LABEL = int(Qt.ItemDataRole.UserRole) + 10

_INVERT_STAT_COLS = frozenset({"inj", "dirtiness", "controversy"})
_STAT_1_20_COLS = frozenset({
    "left_foot", "right_foot", "det", "work_rate", "inj", "prof", "amb", "pres",
    "cons", "imp_m", "loyalty", "adaptability", "sportsmanship", "temperament",
    "controversy", "versatility", "dirtiness",
})
_ROLE_SUMMARY_COLS = {
    "best_ip_score": ("best_ip_role", "best_ip_score"),
    "best_oop_score": ("best_oop_role", "best_oop_score"),
    "pure_ip_score": ("pure_ip_role", "pure_ip_score"),
    "pure_oop_score": ("pure_oop_role", "pure_oop_score"),
}


def _display_role_id(rid: str | None, simplify: bool) -> str:
    if not rid:
        return ""
    if simplify:
        grp = STRICT_GROUP_BY_MEMBER.get(rid)
        if grp:
            return str(grp["display_id"])
    return str(rid)


class PlayerTableModel(QAbstractTableModel):
    """True virtual-scrolling table model backed by a bounded LRU chunk cache (O(1) height & tiny RAM for 200k+ players)."""

    DEFAULT_CHUNK_SIZE = 100
    MAX_CACHED_CHUNKS = 10

    chunkRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._total_count: int = 0
        self._chunk_size: int = self.DEFAULT_CHUNK_SIZE
        self._max_chunks: int = self.MAX_CACHED_CHUNKS
        self._chunks: OrderedDict[int, list[dict[str, Any]]] = OrderedDict()
        self._pending_chunks: set[int] = set()
        self.columns: list[ColDef] = []
        self.palette: dict[str, Any] = {}
        self.currency: str = "EUR"
        self.eur_rate: float = float(core_analyze.EUR_PER_GBP)
        self.simplify_roles: bool = False
        self.height_unit: str = "cm"
        self.sort_bys: list[str] = ["proj_ca"]
        self.sort_dirs: dict[str, str] = {"proj_ca": "desc"}
        self.col_filters: dict[str, Any] = {}
        self.selected_positions: list[str] = []
        self.active_uid: int | None = None
        self.shortlist_uids: set[int] = set()
        self.club_colors_by_uid: dict[int, tuple[int, int]] = {}
        self.club_colors_by_name: dict[str, tuple[int, int]] = {}

    def set_club_colors(
        self,
        by_uid: dict[int, tuple[int, int]] | None,
        by_name: dict[str, tuple[int, int]] | None = None,
    ) -> None:
        self.club_colors_by_uid = dict(by_uid or {})
        self.club_colors_by_name = dict(by_name or {})
        if self._total_count > 0 and self.columns:
            last_c = len(self.columns) - 1
            for c_idx, chunk in list(self._chunks.items()):
                if not chunk:
                    continue
                r0 = c_idx * self._chunk_size
                r1 = min(self._total_count - 1, r0 + len(chunk) - 1)
                if r0 <= r1:
                    self.dataChanged.emit(self.index(r0, 0), self.index(r1, last_c))

    def _club_rgb_for_row(self, row: dict[str, Any]) -> tuple[int | None, int | None, int, str] | None:
        cname = str(row.get("club") or "").strip()
        if not cname or cname.lower() == "free agent":
            return None
        raw_cuid = row.get("club_uid")
        cuid = -1
        if raw_cuid is not None and not isinstance(raw_cuid, bool):
            try:
                cuid = int(raw_cuid)
            except (TypeError, ValueError):
                cuid = -1
        pair = self.club_colors_by_uid.get(cuid) if cuid >= 0 else None
        if pair is None:
            pair = self.club_colors_by_name.get(cname)
        if pair is not None:
            return pair[0], pair[1], cuid, cname
        return None, None, cuid, cname

    @property
    def chunk_size(self) -> int:
        return self._chunk_size

    @property
    def total_count(self) -> int:
        return self._total_count

    @property
    def rows(self) -> list[dict[str, Any]]:
        """Compatibility accessor returning cached chunk 0 rows (use row_at() for arbitrary virtual rows)."""
        return list(self._chunks.get(0) or [])

    def set_theme_context(
        self,
        palette: dict[str, Any],
        *,
        currency: str,
        eur_rate: float,
        simplify_roles: bool,
        height_unit: str = "cm",
    ) -> None:
        self.palette = palette
        self.currency = currency
        self.eur_rate = eur_rate
        self.simplify_roles = simplify_roles
        self.height_unit = str(height_unit or "cm")
        if self.columns:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self.columns) - 1)
        if self._total_count > 0 and self.columns:
            last_c = len(self.columns) - 1
            for c_idx, chunk in list(self._chunks.items()):
                if not chunk:
                    continue
                r0 = c_idx * self._chunk_size
                r1 = min(self._total_count - 1, r0 + len(chunk) - 1)
                if r0 <= r1:
                    self.dataChanged.emit(self.index(r0, 0), self.index(r1, last_c))

    def set_sort_state(
        self,
        sort_bys: list[str],
        sort_dirs: dict[str, str],
        col_filters: dict[str, Any],
        selected_positions: list[str] | None = None,
    ) -> None:
        self.sort_bys = list(sort_bys)
        self.sort_dirs = dict(sort_dirs)
        self.col_filters = dict(col_filters)
        if selected_positions is not None:
            self.selected_positions = list(selected_positions)
        if self.columns:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self.columns) - 1)

    def set_columns_and_rows(self, columns: list[ColDef], rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self.columns = list(columns)
        self._chunks.clear()
        self._pending_chunks.clear()
        self._total_count = len(rows)
        self._chunk_size = max(self.DEFAULT_CHUNK_SIZE, len(rows) or self.DEFAULT_CHUNK_SIZE)
        if rows:
            self._chunks[0] = list(rows)
        self.endResetModel()

    def set_columns_keep_data(self, columns: list[ColDef]) -> None:
        self.beginResetModel()
        self.columns = list(columns)
        self.endResetModel()

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._chunks.clear()
        self._pending_chunks.clear()
        self._total_count = len(rows)
        self._chunk_size = max(self.DEFAULT_CHUNK_SIZE, len(rows) or self.DEFAULT_CHUNK_SIZE)
        if rows:
            self._chunks[0] = list(rows)
        self.endResetModel()

    def set_virtual_total(
        self,
        total_count: int,
        first_chunk: list[dict[str, Any]],
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> None:
        """Reset model to virtual total_count rows with chunk 0 pre-populated (instant first paint, lazy rest)."""
        self.beginResetModel()
        self._total_count = max(0, int(total_count))
        self._chunk_size = max(50, int(chunk_size))
        self._chunks.clear()
        self._pending_chunks.clear()
        if first_chunk and self._total_count > 0:
            self._chunks[0] = list(first_chunk)
        self.endResetModel()

    def is_chunk_loaded(self, chunk_idx: int) -> bool:
        return chunk_idx in self._chunks

    def request_chunk_if_missing(self, chunk_idx: int) -> None:
        if chunk_idx < 0 or chunk_idx * self._chunk_size >= self._total_count:
            return
        if chunk_idx in self._chunks or chunk_idx in self._pending_chunks:
            return
        self._pending_chunks.add(chunk_idx)
        self.chunkRequested.emit(chunk_idx)

    def clear_pending_chunk(self, chunk_idx: int) -> None:
        self._pending_chunks.discard(chunk_idx)

    def put_chunk(self, chunk_idx: int, rows: list[dict[str, Any]]) -> None:
        """Insert a fetched virtual-scroll chunk into the LRU cache and repaint ONLY that row slice."""
        self._pending_chunks.discard(chunk_idx)
        if chunk_idx < 0 or chunk_idx * self._chunk_size >= self._total_count:
            return
        self._chunks[chunk_idx] = list(rows)
        self._chunks.move_to_end(chunk_idx)
        while len(self._chunks) > self._max_chunks:
            self._chunks.popitem(last=False)
        if self.columns and self._total_count > 0:
            r0 = chunk_idx * self._chunk_size
            r1 = min(self._total_count - 1, r0 + max(len(rows), self._chunk_size) - 1)
            if r0 <= r1:
                self.dataChanged.emit(self.index(r0, 0), self.index(r1, len(self.columns) - 1))

    def set_active_uid(self, uid: int | None) -> None:
        old = self.active_uid
        self.active_uid = uid
        if old == uid or self._total_count == 0 or not self.columns:
            return
        last_c = len(self.columns) - 1
        for c_idx, chunk in list(self._chunks.items()):
            base = c_idx * self._chunk_size
            for local_i, row in enumerate(chunk):
                ruid = row.get("uid")
                if ruid == old or ruid == uid:
                    r_idx = base + local_i
                    if r_idx < self._total_count:
                        self.dataChanged.emit(
                            self.index(r_idx, 0),
                            self.index(r_idx, last_c),
                            [Qt.ItemDataRole.BackgroundRole],
                        )

    def set_shortlist_uids(self, uids: set[int] | list[int]) -> None:
        new_set = {int(u) for u in uids}
        diff = new_set ^ self.shortlist_uids
        self.shortlist_uids = new_set
        if not diff or self._total_count == 0 or not self.columns:
            return
        last_c = len(self.columns) - 1
        for c_idx, chunk in list(self._chunks.items()):
            base = c_idx * self._chunk_size
            for local_i, row in enumerate(chunk):
                if row.get("uid") in diff:
                    r_idx = base + local_i
                    if r_idx < self._total_count:
                        self.dataChanged.emit(
                            self.index(r_idx, 0),
                            self.index(r_idx, last_c),
                            [ROLE_SHORTLISTED, Qt.ItemDataRole.DisplayRole],
                        )

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else self._total_count

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def row_at(self, row_idx: int) -> dict[str, Any] | None:
        if not (0 <= row_idx < self._total_count):
            return None
        c_idx = row_idx // self._chunk_size
        chunk = self._chunks.get(c_idx)
        if chunk is None:
            return None
        self._chunks.move_to_end(c_idx)
        local_i = row_idx % self._chunk_size
        return chunk[local_i] if local_i < len(chunk) else None

    def col_at(self, col_idx: int) -> ColDef | None:
        if 0 <= col_idx < len(self.columns):
            return self.columns[col_idx]
        return None

    def _has_active_filter(self, col: ColDef) -> bool:
        if col.key == "positions" and self.selected_positions:
            return True
        spec = self.col_filters.get(col.key)
        if not isinstance(spec, dict):
            return False
        if spec.get("min") not in (None, "") or spec.get("max") not in (None, ""):
            return True
        if str(spec.get("text") or "").strip():
            return True
        if isinstance(spec.get("codes"), list) and spec["codes"]:
            return True
        return False

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation != Qt.Orientation.Horizontal or not (0 <= section < len(self.columns)):
            return None
        col = self.columns[section]
        if role == Qt.ItemDataRole.DisplayRole:
            lbl = col_header_label(col, self.currency, self.simplify_roles)
            if col.server in self.sort_bys:
                sdir = self.sort_dirs.get(col.server, "desc")
                arrow = "▲" if sdir == "asc" else "▼"
                if len(self.sort_bys) > 1:
                    idx_num = self.sort_bys.index(col.server) + 1
                    lbl = f"{lbl} {arrow}{idx_num}"
                else:
                    lbl = f"{lbl} {arrow}"
            if self._has_active_filter(col):
                lbl = f"● {lbl}"
            return lbl
        if role == Qt.ItemDataRole.ForegroundRole:
            if col.server in self.sort_bys:
                return QBrush(QColor(self.palette.get("accent", "#60a5fa")))
            return QBrush(QColor(self.palette.get("th_text", "#ced9e8")))
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col.center:
                return int(Qt.AlignmentFlag.AlignCenter)
            if col.num:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            title, body = col_tooltip_parts(col, self.simplify_roles)
            hint = (
                "Click: Sort · Ctrl+Click: Multi-Sort · "
                "Ctrl+Right-Click: Remove from Multi-Sort · Right-Click: Column Actions"
            )
            return format_tooltip_html(title, body, extra_hint=hint)
        if role == ROLE_COL_KEY:
            return col.key
        if role == ROLE_IS_SORTED:
            return col.server in self.sort_bys
        if role == ROLE_IS_FILTERED:
            return self._has_active_filter(col)
        if role == ROLE_SORT_INDICATOR:
            if col.server in self.sort_bys:
                sdir = self.sort_dirs.get(col.server, "desc")
                arrow = "▲" if sdir == "asc" else "▼"
                if len(self.sort_bys) > 1:
                    return f"{arrow}{self.sort_bys.index(col.server) + 1}"
                return arrow
            return ""
        if role == ROLE_BASE_LABEL:
            lbl = col_header_label(col, self.currency, self.simplify_roles)
            return f"● {lbl}" if self._has_active_filter(col) else lbl
        return None

    def _raw_cell(self, row: dict[str, Any], col: ColDef) -> Any:
        k = col.key
        if col.attr_name:
            attrs = row.get("attrs")
            return attrs.get(col.attr_name) if isinstance(attrs, dict) else None
        if col.role_id:
            rscores = row.get("role_scores") or row.get("all_scores")
            return rscores.get(col.role_id) if isinstance(rscores, dict) else None
        if k == "wage_yr":
            return row.get("wage_yr_num")
        if k == "wage_mo":
            yr = row.get("wage_yr_num")
            if yr is not None:
                return yr / 12.0
            wk = row.get("wage_wk_num")
            return (wk * 52.0 / 12.0) if wk is not None else None
        if k == "wage_wk":
            return row.get("wage_wk_num")
        if k == "value":
            return row.get("value_num")
        if k == "release_clause":
            return row.get("release_clause_num")
        if k == "height_cm":
            return row.get("height_num")
        if k == "contract_end":
            v = row.get("contract_end")
            return v if v not in (None, "") else row.get("contract_end_str")
        return row.get(k)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r_idx, c_idx = index.row(), index.column()
        if not (0 <= r_idx < self._total_count and 0 <= c_idx < len(self.columns)):
            return None
        col = self.columns[c_idx]
        k = col.key
        pal = self.palette
        row = self.row_at(r_idx)
        if row is None:
            self.request_chunk_if_missing(r_idx // self._chunk_size)
            if role == ROLE_CELL_KIND:
                return "plain"
            if role == Qt.ItemDataRole.DisplayRole:
                return "…" if c_idx == 0 else ""
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(QColor(pal.get("muted", "#96a4b8")))
            if role == Qt.ItemDataRole.TextAlignmentRole:
                if col.center or k == "nation":
                    return int(Qt.AlignmentFlag.AlignCenter)
                if col.num:
                    return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            return None

        if role == ROLE_ROW_DICT:
            return row
        if role == ROLE_COL_KEY:
            return k
        if role == ROLE_SHORTLISTED:
            uid = row.get("uid")
            if isinstance(uid, int) and not isinstance(uid, bool):
                return uid in self.shortlist_uids
            try:
                return uid is not None and not isinstance(uid, bool) and int(uid) in self.shortlist_uids
            except (TypeError, ValueError):
                return False
        if role == ROLE_ON_LOAN:
            return bool(row.get("on_loan"))

        if role == Qt.ItemDataRole.BackgroundRole:
            if self.active_uid is not None and row.get("uid") == self.active_uid:
                return QBrush(QColor(pal.get("active_row", "#152740")))
            if k == "club":
                cinfo = self._club_rgb_for_row(row)
                if cinfo is not None:
                    bg_c, fg_c, cuid, cname = cinfo
                    return QBrush(club_row_bg_color(bg_c, fg_c, pal, club_uid=cuid, club_name=cname, emphasis=True))
            return None

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col.center or k == "nation":
                return int(Qt.AlignmentFlag.AlignCenter)
            if col.num:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        # Special nation flag strip
        if k == "nation":
            nkeys = row.get("nation_keys") or []
            if role == ROLE_CELL_KIND:
                return "flag"
            if role == ROLE_FLAG_KEYS:
                return tuple(nkeys)
            if role == Qt.ItemDataRole.DisplayRole:
                return "" if nkeys else (str(row.get("nation") or "—"))
            if role == Qt.ItemDataRole.ToolTipRole:
                ncode = str(row.get("nation_code") or row.get("nation") or "Unknown")
                return format_tooltip_html("Nationality", ncode)
            return None

        # Role summary pills (Best IP / OOP, Pure IP / OOP)
        if k in _ROLE_SUMMARY_COLS:
            r_field, s_field = _ROLE_SUMMARY_COLS[k]
            rid = row.get(r_field)
            sc = row.get(s_field)
            if role == ROLE_CELL_KIND:
                if sc is None:
                    return "masked" if row.get("is_masked") else "plain"
                return "role_pill"
            if role == ROLE_TAG_TEXT:
                return _display_role_id(rid, self.simplify_roles)
            if role == ROLE_SCORE_TEXT:
                return f"{float(sc):.1f}" if sc is not None else "—"
            if role == Qt.ItemDataRole.DisplayRole:
                if sc is None:
                    return "—"
                tag = _display_role_id(rid, self.simplify_roles)
                return f"{tag} {float(sc):.1f}" if tag else f"{float(sc):.1f}"
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(score_color(sc, pal) if sc is not None else QColor(pal.get("muted", "#96a4b8")))
            if role == Qt.ItemDataRole.ToolTipRole:
                if sc is None:
                    return format_tooltip_html(col.display_modal_label, "Unrated / masked")
                return format_tooltip_html(col.display_modal_label, f"{_display_role_id(rid, self.simplify_roles)} ({rid}): {float(sc):.2f}")
            return None

        val = self._raw_cell(row, col)

        # Tooltips
        if role == Qt.ItemDataRole.ToolTipRole:
            if k in ("name", "on_loan") and row.get("on_loan"):
                pname = str(row.get("name") or "")
                lp_club = str(row.get("loan_parent_club") or "").strip()
                return format_loan_tooltip_html(pname, lp_club, pal)
            if k == "skill_count":
                skills = row.get("skills") or []
                pname = str(row.get("name") or "")
                cnt_tag = f" ({len(skills)})" if skills else ""
                ttl = f"{pname} — Special Skills{cnt_tag}" if pname else f"Special Skills{cnt_tag}"
                if not skills:
                    return format_tooltip_html(ttl, "No special skills", title_color="#c084fc")
                return format_tooltip_html(ttl, "• " + "\n• ".join(str(s) for s in skills), title_color="#c084fc")
            if k == "release_clause":
                raw_info = str(row.get("release_clause_info") or "").strip()
                if not raw_info:
                    return None
                lines: list[str] = []
                for part in raw_info.split("|"):
                    if "=" not in part:
                        continue
                    cl_lbl, cl_gbp = part.split("=", 1)
                    try:
                        amt = core_analyze.format_money_in_currency(int(cl_gbp), self.currency, self.eur_rate)
                    except (TypeError, ValueError):
                        amt = cl_gbp
                    lines.append(f"• {cl_lbl}: {amt}")
                if not lines:
                    return None
                pname = str(row.get("name") or "")
                ttl = f"{pname} — Release Clauses" if pname else "Release Clauses"
                return format_tooltip_html(ttl, "\n".join(lines), title_color=pal.get("money", "#4ade80"))
            if k == "positions":
                return format_tooltip_html("Playable Positions", str(val or "—"))
            if col.role_id and val is not None:
                title, body = col_tooltip_parts(col, self.simplify_roles)
                return format_tooltip_html(f"{title} — {float(val):.2f}", body)
            return None

        # 1-20 attributes & hidden attrs (handles masked string ranges with FM-authentic band colors)
        if col.attr_name or k in _STAT_1_20_COLS:
            invert = k in _INVERT_STAT_COLS
            if isinstance(val, str):
                col_c, is_20, _has_band = masked_stat_color(val, pal, invert=invert)
                if role == ROLE_CELL_KIND:
                    return "stat20" if is_20 else "masked"
                if role == Qt.ItemDataRole.DisplayRole:
                    return val
                if role == Qt.ItemDataRole.ForegroundRole:
                    return QBrush(col_c)
                return None
            if val is None or val == 0:
                if role == ROLE_CELL_KIND:
                    return "plain"
                if role == Qt.ItemDataRole.DisplayRole:
                    return "—"
                if role == Qt.ItemDataRole.ForegroundRole:
                    return QBrush(QColor(pal.get("muted", "#96a4b8")))
                return None
            try:
                ival = int(val)
            except (TypeError, ValueError):
                ival = 0
            if role == ROLE_CELL_KIND:
                return "stat20" if (ival == 20 and not invert) else "stat"
            if role == Qt.ItemDataRole.DisplayRole:
                return str(ival)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(stat_color(ival, pal, invert=invert))
            return None

        # Role column score (role:<id>)
        if col.role_id:
            if role == ROLE_CELL_KIND:
                return "score"
            if role == Qt.ItemDataRole.DisplayRole:
                if val is None or isinstance(val, bool):
                    return "—"
                try:
                    fv = float(val)
                    return f"{fv:.1f}" if math.isfinite(fv) else "—"
                except (TypeError, ValueError):
                    return str(val) or "—"
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(score_color(val, pal) if val is not None else QColor(pal.get("muted", "#96a4b8")))
            return None

        # Money columns
        if col.money:
            if k == "value":
                is_missing = val is None or val == "" or (isinstance(val, (int, float)) and val < 0)
            else:
                is_missing = val is None or val == "" or (isinstance(val, (int, float)) and val <= 0)
            if role == ROLE_CELL_KIND:
                return "plain" if is_missing else "money"
            if role == Qt.ItemDataRole.DisplayRole:
                if is_missing:
                    return "—"
                return core_analyze.format_money_in_currency(val, self.currency, self.eur_rate)
            if role == Qt.ItemDataRole.ForegroundRole:
                if is_missing:
                    return QBrush(QColor(pal.get("muted", "#96a4b8")))
                return QBrush(QColor(pal.get("money", "#79b68a")))
            return None

        # Name column
        if k == "name":
            if role == ROLE_CELL_KIND:
                return "name"
            if role == Qt.ItemDataRole.DisplayRole:
                return str(val or "")
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(QColor(pal.get("text_strong", "#ffffff")))
            return None

        # Club column — auto-contrast FM27 club color background + dual-color badge
        if k == "club":
            cinfo = self._club_rgb_for_row(row)
            if role == ROLE_CELL_KIND:
                return "club" if cinfo is not None else "plain"
            if role == Qt.ItemDataRole.DisplayRole:
                return str(val or "—")
            if role == Qt.ItemDataRole.DecorationRole:
                if cinfo is not None:
                    bg_c, fg_c, cuid, cname = cinfo
                    return club_badge_pixmap(bg_c, fg_c, pal, club_uid=cuid, club_name=cname, width=15, height=13)
                return None
            if role == Qt.ItemDataRole.ForegroundRole:
                if cinfo is not None:
                    bg_c, fg_c, cuid, cname = cinfo
                    bg_col = club_row_bg_color(bg_c, fg_c, pal, club_uid=cuid, club_name=cname, emphasis=True)
                    return QBrush(club_cell_fg_color(bg_col, pal))
                return QBrush(QColor(pal.get("muted", "#96a4b8")))
            return None

        # Special Skills (SS) column — bold purple when > 0, muted when 0
        if k == "skill_count":
            if role == ROLE_CELL_KIND:
                return "skill"
            if role == Qt.ItemDataRole.DisplayRole:
                if val is None or val == "":
                    return "—"
                return str(val)
            if role == Qt.ItemDataRole.ForegroundRole:
                try:
                    iv = int(val)
                except (TypeError, ValueError):
                    iv = 0
                if iv > 0:
                    is_light = pal.get("key") == "daylight"
                    return QBrush(QColor("#7e22ce" if is_light else "#c084fc"))
                return QBrush(QColor(pal.get("muted", "#96a4b8")))
            return None

        # Other numeric/text columns
        if role == ROLE_CELL_KIND:
            return "plain"

        if role == Qt.ItemDataRole.DisplayRole:
            if val is None or val == "":
                return "—"
            if k == "pa" and isinstance(val, (int, float)) and val < 0:
                return "—"
            if k == "height_cm":
                return format_height(val, self.height_unit)
            if k in ("dev_pct", "ga_dev_pct"):
                try:
                    fv = float(val)
                    return f"{fv:.1f}%" if math.isfinite(fv) else "—"
                except (TypeError, ValueError):
                    return str(val)
            if k == "proj_ca":
                try:
                    fv = float(val)
                    return f"{fv:.1f}" if math.isfinite(fv) else "—"
                except (TypeError, ValueError):
                    return str(val)
            if k == "avg_rating":
                try:
                    fv = float(val)
                    return f"{fv:.2f}" if (math.isfinite(fv) and fv > 0) else "—"
                except (TypeError, ValueError):
                    return str(val)
            if k == "on_loan":
                return "Loan" if val else "—"
            if k == "gap":
                try:
                    iv = int(val)
                    return f"+{iv}" if iv > 0 else str(iv)
                except (TypeError, ValueError):
                    return str(val)
            return str(val)

        if role == Qt.ItemDataRole.ForegroundRole:
            if val is None or val == "":
                return QBrush(QColor(pal.get("muted", "#96a4b8")))
            if k == "pa" and isinstance(val, (int, float)) and val < 0:
                return QBrush(QColor(pal.get("muted", "#96a4b8")))
            if k in ("ca", "pa", "proj_ca"):
                return QBrush(ability_color(val, pal))
            elif k in ("dev_pct", "ga_dev_pct"):
                try:
                    fv = float(val)
                    if fv >= 70:
                        return QBrush(QColor(pal.get("good", "#3fb950")))
                    if fv >= 40:
                        return QBrush(QColor(pal.get("warn", "#d29922")))
                    return QBrush(QColor(pal.get("muted", "#96a4b8")))
                except (TypeError, ValueError):
                    pass
            elif k == "gap":
                try:
                    iv = int(val)
                    if iv >= 25:
                        return QBrush(QColor(pal.get("good", "#3fb950")))
                    if iv <= 0:
                        return QBrush(QColor(pal.get("muted", "#96a4b8")))
                except (TypeError, ValueError):
                    pass
            elif k == "positions":
                return QBrush(QColor(pal.get("accent", "#60a5fa")))
            return QBrush(QColor(pal.get("text", "#eef3fa")))

        return None


class PlayerCellDelegate(QStyledItemDelegate):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.palette: dict[str, Any] = {}
        self.zoom_pct: int = 100
        self.hover_row: int = -1
        self.hover_col: int = -1
        self._c_bg = QColor("#040608")
        self._c_row_alt = QColor("#090c11")
        self._c_hover = QColor("#131b26")
        self._c_cell_hover_bg = QColor(148, 163, 184, 26)
        self._c_line_soft = QColor("#141b24")
        self._c_line = QColor("#1f2937")
        self._c_muted = QColor("#96a4b8")
        self._c_text = QColor("#eef3fa")
        self._c_btn_bg = QColor("#111722")
        self._c_panel2 = QColor("#070a0f")
        self._c_stat20_bg = QColor(46, 212, 77, 36)
        self._c_stat20_fg = QColor("#2ed44d")
        self._pen_line_soft = QPen(self._c_line_soft)
        self._pen_line = QPen(self._c_line, 1.0)
        self._pen_stat20 = QPen(self._c_stat20_fg, 1.2)
        self._pen_cell_hover = QPen(QColor(148, 163, 184, 135), 1.0)

    def set_palette(self, pal: dict[str, Any], zoom_pct: int) -> None:
        self.palette = pal
        self.zoom_pct = zoom_pct
        is_light = pal.get("key") == "daylight"
        self._c_bg = QColor(pal.get("bg", "#040608"))
        self._c_row_alt = QColor(pal.get("row_alt", "#090c11"))
        self._c_hover = QColor(pal.get("row_hover", "#131b26"))
        self._c_line_soft = QColor(pal.get("line_soft", "#141b24"))
        self._c_line = QColor(pal.get("line", "#1f2937"))
        self._c_muted = QColor(pal.get("muted", "#96a4b8"))
        self._c_text = QColor(pal.get("text", "#eef3fa"))
        self._c_btn_bg = QColor(pal.get("btn_bg", "#111722"))
        self._c_panel2 = QColor(pal.get("panel2", "#070a0f"))
        self._c_stat20_bg = QColor(21, 128, 61, 28) if is_light else QColor(46, 212, 77, 36)
        self._c_stat20_fg = QColor("#15803d" if is_light else "#2ed44d")
        self._c_cell_hover_bg = QColor(100, 116, 139, 24) if is_light else QColor(148, 163, 184, 26)
        self._pen_line_soft = QPen(self._c_line_soft)
        self._pen_line = QPen(self._c_line, 1.0)
        self._pen_stat20 = QPen(self._c_stat20_fg, 1.2)
        self._pen_cell_hover = QPen(QColor(100, 116, 139, 130) if is_light else QColor(148, 163, 184, 135), 1.0)

    def loan_badge_rect(self, option: QStyleOptionViewItem, index: QModelIndex) -> QRect | None:
        """Return viewport-coordinate hit rect for a loaned player's Name-cell Loan badge, or None."""
        if not index.isValid() or index.data(ROLE_CELL_KIND) != "name" or not index.data(ROLE_ON_LOAN):
            return None
        r = option.rect.adjusted(6, 2, -6, -2)
        if index.data(ROLE_SHORTLISTED):
            f_star = QFont(option.font)
            f_star.setBold(True)
            sw = QFontMetrics(f_star).horizontalAdvance("★ ")
            r = r.adjusted(sw, 0, 0, 0)
        if r.width() <= 0 or r.height() <= 0:
            return None
        f = QFont(option.font)
        f.setBold(True)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        layout = compute_loan_badge_layout(r, text, f, is_on_loan=True)
        if layout is None:
            return None
        return loan_badge_hit_rect(layout[0], option.rect)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        kind = index.data(ROLE_CELL_KIND)
        pal = self.palette

        painter.save()
        # Draw row background (alternating or active)
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        if bg is not None:
            painter.fillRect(option.rect, bg)
        else:
            painter.fillRect(option.rect, self._c_row_alt if (index.row() % 2 == 1) else self._c_bg)
            # Very slight, flat matte wash ONLY on the Name cell for loaned players (never highlights whole row)
            if kind == "name" and index.data(ROLE_ON_LOAN):
                painter.fillRect(option.rect, loan_cell_tint_color(pal))

        # Subtle cell bottom border
        painter.setPen(self._pen_line_soft)
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

        # Crisp greyish highlight overlay spanning the ENTIRE hovered player row (frozen + main table)
        if index.row() == self.hover_row:
            painter.fillRect(option.rect, self._c_cell_hover_bg)
            painter.setPen(self._pen_cell_hover)
            x0, y0 = option.rect.left(), option.rect.top()
            x1, y1 = option.rect.right(), option.rect.bottom()
            painter.drawLine(x0, y0, x1, y0)
            painter.drawLine(x0, y1 - 1, x1, y1 - 1)
            if index.column() == 0 and x0 <= 1:
                painter.drawLine(x0, y0, x0, y1 - 1)

        r = option.rect.adjusted(6, 2, -6, -2)

        if kind == "flag":
            keys = index.data(ROLE_FLAG_KEYS) or ()
            if keys:
                scale = max(0.85, min(1.5, self.zoom_pct / 100.0))
                fw = max(24, round(28 * scale))
                fh = max(17, round(20 * scale))
                if len(keys) >= 2 and (len(keys) * fw + (len(keys) - 1) * 4) > option.rect.width() - 6:
                    fw = max(20, (option.rect.width() - 6 - (len(keys) - 1) * 4) // len(keys))
                    fh = max(14, round(fw * 0.71))
                pm: QPixmap = flag_strip_pixmap(keys, fw, fh)
                if not pm.isNull():
                    dpr = pm.devicePixelRatio() or 1.0
                    log_w = int(round(pm.width() / dpr))
                    log_h = int(round(pm.height() / dpr))
                    x = option.rect.x() + (option.rect.width() - log_w) // 2
                    y = option.rect.y() + (option.rect.height() - log_h) // 2
                    painter.drawPixmap(x, y, pm)
                    painter.restore()
                    return
            painter.setPen(self._c_muted)
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, str(index.data(Qt.ItemDataRole.DisplayRole) or "—"))
            painter.restore()
            return

        if kind == "stat20":
            text = str(index.data(Qt.ItemDataRole.DisplayRole) or "20")
            f = QFont(option.font)
            f.setBold(True)
            painter.setFont(f)
            fm = QFontMetrics(f)
            bw = max(24, fm.horizontalAdvance(text) + 10)
            bh = min(r.height(), fm.height() + 4)
            bx = r.right() - bw
            by = r.y() + (r.height() - bh) // 2
            box = QRectF(bx, by, bw, bh)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(self._c_stat20_bg)
            painter.setPen(self._pen_stat20)
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(self._c_stat20_fg)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            painter.restore()
            return

        if kind == "role_pill":
            tag = str(index.data(ROLE_TAG_TEXT) or "")
            sc_txt = str(index.data(ROLE_SCORE_TEXT) or "—")
            fg_brush = index.data(Qt.ItemDataRole.ForegroundRole)
            sc_col = fg_brush.color() if isinstance(fg_brush, QBrush) else self._c_text

            f_score = QFont(option.font)
            f_score.setBold(True)
            fm_s = QFontMetrics(f_score)
            sw = fm_s.horizontalAdvance(sc_txt) + 2

            if tag:
                f_tag = QFont(option.font)
                f_tag.setPixelSize(max(9, f_tag.pixelSize() - 2 if f_tag.pixelSize() > 0 else 10))
                f_tag.setBold(True)
                fm_t = QFontMetrics(f_tag)
                tw = fm_t.horizontalAdvance(tag) + 10
                th = min(r.height(), fm_t.height() + 4)
                tx = max(r.left(), r.right() - sw - tw - 6)
                ty = r.y() + (r.height() - th) // 2
                pill = QRectF(tx, ty, tw, th)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setBrush(self._c_btn_bg)
                painter.setPen(self._pen_line)
                painter.drawRoundedRect(pill, 4, 4)
                painter.setFont(f_tag)
                painter.setPen(self._c_muted)
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

            painter.setFont(f_score)
            painter.setPen(sc_col)
            painter.drawText(r, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), sc_txt)
            painter.restore()
            return

        if kind == "masked":
            text = str(index.data(Qt.ItemDataRole.DisplayRole) or "—")
            fg_brush = index.data(Qt.ItemDataRole.ForegroundRole)
            fg_col = fg_brush.color() if isinstance(fg_brush, QBrush) else self._c_muted
            is_hidden_dash = text.strip() in ("", "—", "-", "--", "–")
            f = QFont(option.font)
            f.setPixelSize(max(9, (f.pixelSize() - 1) if f.pixelSize() > 0 else 11))
            if not is_hidden_dash:
                f.setBold(True)
            painter.setFont(f)
            fm = QFontMetrics(f)
            bw = min(r.width(), fm.horizontalAdvance(text) + 10)
            bh = min(r.height(), fm.height() + 4)
            bx = r.right() - bw
            by = r.y() + (r.height() - bh) // 2
            box = QRectF(bx, by, bw, bh)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if is_hidden_dash:
                painter.setBrush(self._c_panel2)
                painter.setPen(self._pen_line)
                painter.drawRoundedRect(box, 4, 4)
                painter.setPen(self._c_muted)
            else:
                is_light = pal.get("key") == "daylight"
                tint_bg = QColor(fg_col.red(), fg_col.green(), fg_col.blue(), 24 if is_light else 30)
                tint_bd = QColor(fg_col.red(), fg_col.green(), fg_col.blue(), 110 if is_light else 120)
                painter.setBrush(tint_bg)
                painter.setPen(QPen(tint_bd, 1.0))
                painter.drawRoundedRect(box, 4, 4)
                painter.setPen(fg_col)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            painter.restore()
            return

        if kind == "club":
            text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            fg_brush = index.data(Qt.ItemDataRole.ForegroundRole)
            color = fg_brush.color() if isinstance(fg_brush, QBrush) else self._c_text
            pm = index.data(Qt.ItemDataRole.DecorationRole)
            painter.setClipRect(option.rect)
            tx_rect = QRect(r)
            if isinstance(pm, QPixmap) and not pm.isNull() and tx_rect.width() >= 22:
                dpr = pm.devicePixelRatio() or 1.0
                scale_z = max(0.85, min(1.5, self.zoom_pct / 100.0))
                lw = max(12, int(round((pm.width() / dpr) * scale_z)))
                lh = max(10, int(round((pm.height() / dpr) * scale_z)))
                py_pos = option.rect.y() + (option.rect.height() - lh) // 2
                painter.drawPixmap(QRect(tx_rect.left(), py_pos, lw, lh), pm)
                tx_rect.setLeft(tx_rect.left() + lw + 6)
            if tx_rect.width() > 6:
                f = QFont(option.font)
                f.setWeight(QFont.Weight.Bold if pal.get("high_contrast") else QFont.Weight.DemiBold)
                painter.setFont(f)
                fm = QFontMetrics(f)
                painter.setPen(color)
                elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, tx_rect.width())
                painter.drawText(tx_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
            painter.restore()
            return

        # Standard text / stat / score / money / name
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        fg_brush = index.data(Qt.ItemDataRole.ForegroundRole)
        color = fg_brush.color() if isinstance(fg_brush, QBrush) else self._c_text
        if kind != "name" and text in ("—", "--", "-"):
            align = int(Qt.AlignmentFlag.AlignCenter)
        else:
            align = index.data(Qt.ItemDataRole.TextAlignmentRole) or int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if kind == "name":
            painter.setClipRect(option.rect)
            if index.data(ROLE_SHORTLISTED):
                f_star = QFont(option.font)
                f_star.setBold(True)
                painter.setFont(f_star)
                is_light = pal.get("key") == "daylight"
                painter.setPen(QColor("#d97706" if is_light else "#f59e0b"))
                sw = QFontMetrics(f_star).horizontalAdvance("★ ")
                painter.drawText(r, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), "★")
                r = r.adjusted(sw, 0, 0, 0)
            if r.width() > 0:
                f = QFont(option.font)
                f.setBold(True)
                paint_name_with_loan_badge(
                    painter,
                    r,
                    text,
                    f,
                    color,
                    pal,
                    is_on_loan=bool(index.data(ROLE_ON_LOAN)),
                    selected=bool(bg is not None),
                    align=int(align),
                )
            painter.restore()
            return

        if kind in ("stat", "score", "skill") or pal.get("high_contrast"):
            f = QFont(option.font)
            f.setBold(True)
            painter.setFont(f)
            fm = QFontMetrics(f)
        else:
            painter.setFont(option.font)
            fm = option.fontMetrics
        painter.setPen(color)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(10, r.width()))
        painter.drawText(r, int(align), elided)
        painter.restore()


class ScoutHeaderView(QHeaderView):
    sortRequested = Signal(str, bool)          # (col_key, is_ctrl)
    sortDeselectRequested = Signal(str)        # (col_key)
    columnContextRequested = Signal(str, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)
        self.setSectionsMovable(True)
        self.setHighlightSections(False)
        self.setStretchLastSection(False)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self.palette_dict: dict[str, Any] = {}
        self._press_pos: QPoint | None = None
        self._press_logical: int = -1
        self._dragging = False
        self._hover_sec: int = -1

    def paintSection(self, painter: QPainter, rect: QRect, logicalIndex: int) -> None:
        mdl = self.model()
        if mdl is None or logicalIndex < 0 or logicalIndex >= mdl.columnCount():
            super().paintSection(painter, rect, logicalIndex)
            return
        is_sorted = bool(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_IS_SORTED))
        is_filtered = bool(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_IS_FILTERED))
        if not is_sorted and not is_filtered:
            super().paintSection(painter, rect, logicalIndex)
            return

        pal = self.palette_dict
        is_light = pal.get("key") == "daylight"
        accent = QColor(pal.get("accent", "#60a5fa"))
        good = QColor(pal.get("good", "#3fb950"))

        painter.save()
        if is_sorted:
            bg = QColor("#dbeafe") if is_light else QColor("#153152")
            fg = QColor("#1d4ed8") if is_light else QColor("#ffffff")
        else:
            bg = QColor("#dcfce7") if is_light else QColor("#10291c")
            fg = QColor("#15803d") if is_light else QColor("#bbf7d0")

        painter.fillRect(rect, bg)
        # Right column divider
        painter.setPen(QColor(pal.get("line", "#1f2937")))
        painter.drawLine(rect.topRight(), rect.bottomRight())
        # Crisp colored bottom/top highlight bars
        if is_sorted:
            painter.fillRect(QRect(rect.left(), rect.bottom() - 2, rect.width(), 3), accent)
        if is_filtered:
            painter.fillRect(QRect(rect.left(), rect.top(), rect.width(), 2), good)

        base_lbl = str(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_BASE_LABEL) or "")
        sort_ind = str(mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, ROLE_SORT_INDICATOR) or "")
        align = mdl.headerData(logicalIndex, Qt.Orientation.Horizontal, Qt.ItemDataRole.TextAlignmentRole) or int(Qt.AlignmentFlag.AlignCenter)

        f = QFont(self.font())
        f.setBold(True)
        txt_rect = rect.adjusted(4, 2, -4, -2)

        if sort_ind:
            # Always reserve exact space for the sort arrow (▲/▼/▼1) so it is NEVER elided into '...'!
            f_ind = QFont(f)
            base_px = f.pixelSize() if f.pixelSize() > 0 else max(11, int(round(f.pointSizeF() * 1.33)))
            if f.pixelSize() > 0:
                f_ind.setPixelSize(max(10, base_px - 1))
            fm_ind = QFontMetrics(f_ind)
            ind_w = fm_ind.horizontalAdvance(sort_ind) + 2
            gap = 3
            avail_lbl_w = max(8, txt_rect.width() - ind_w - gap)

            # Auto-fit label font by up to 2px if needed so short names like "Det ▼" never elide at all
            f_lbl = QFont(f)
            fm_lbl = QFontMetrics(f_lbl)
            if fm_lbl.horizontalAdvance(base_lbl) > avail_lbl_w and base_px > 10:
                for step in (1, 2):
                    if f_lbl.pixelSize() > 0:
                        f_lbl.setPixelSize(max(9, base_px - step))
                    else:
                        f_lbl.setPointSizeF(max(7.5, f.pointSizeF() - step * 0.75))
                    fm_lbl = QFontMetrics(f_lbl)
                    if fm_lbl.horizontalAdvance(base_lbl) <= avail_lbl_w:
                        break

            elided_lbl = fm_lbl.elidedText(base_lbl, Qt.TextElideMode.ElideRight, avail_lbl_w)
            lbl_w = min(avail_lbl_w, fm_lbl.horizontalAdvance(elided_lbl))
            total_w = lbl_w + gap + ind_w

            if int(align) & int(Qt.AlignmentFlag.AlignRight):
                start_x = txt_rect.right() - total_w + 1
            elif int(align) & int(Qt.AlignmentFlag.AlignHCenter):
                start_x = txt_rect.left() + max(0, (txt_rect.width() - total_w) // 2)
            else:
                start_x = txt_rect.left()

            lbl_rect = QRect(start_x, txt_rect.top(), lbl_w, txt_rect.height())
            ind_rect = QRect(start_x + lbl_w + gap, txt_rect.top(), ind_w, txt_rect.height())

            painter.setFont(f_lbl)
            painter.setPen(fg)
            painter.drawText(lbl_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided_lbl)

            painter.setFont(f_ind)
            painter.setPen(accent if not is_light else fg)
            painter.drawText(ind_rect, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), sort_ind)
        else:
            painter.setFont(f)
            painter.setPen(fg)
            elided = QFontMetrics(f).elidedText(base_lbl, Qt.TextElideMode.ElideRight, max(10, txt_rect.width()))
            painter.drawText(txt_rect, int(align), elided)
        painter.restore()

    def _col_key_for_section(self, logical: int) -> str:
        mdl = self.model()
        if mdl is None or logical < 0 or logical >= mdl.columnCount():
            return ""
        val = mdl.headerData(logical, Qt.Orientation.Horizontal, ROLE_COL_KEY)
        return str(val or "")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        hide_tooltip_now()
        pos = event.position().toPoint()
        logical = self.logicalIndexAt(pos)
        mods = event.modifiers()
        if event.button() == Qt.MouseButton.RightButton:
            ck = self._col_key_for_section(logical)
            if ck:
                if mods & Qt.KeyboardModifier.ControlModifier:
                    self.sortDeselectRequested.emit(ck)
                else:
                    self.columnContextRequested.emit(ck, event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            # Check if near resize handle
            visual = self.visualIndex(logical)
            sec_pos = self.sectionViewportPosition(logical)
            sec_w = self.sectionSize(logical)
            near_edge = (abs(pos.x() - (sec_pos + sec_w)) <= 5) or (visual > 0 and abs(pos.x() - sec_pos) <= 5)
            self._press_pos = pos
            self._press_logical = -1 if near_edge else logical
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_pos is not None:
            if (event.position().toPoint() - self._press_pos).manhattanLength() > 6:
                self._dragging = True
                hide_tooltip_now()
        elif not self._dragging:
            logical = self.logicalIndexAt(event.position().toPoint())
            if logical != self._hover_sec:
                self._hover_sec = logical
                mdl = self.model()
                if mdl is not None and 0 <= logical < mdl.columnCount():
                    tip = mdl.headerData(logical, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole)
                    if tip:
                        QToolTip.showText(event.globalPosition().toPoint() + QPoint(14, 14), str(tip), self)
                    else:
                        hide_tooltip_now()
                else:
                    hide_tooltip_now()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover_sec = -1
        hide_tooltip_if_left(self)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        was_click = (
            event.button() == Qt.MouseButton.LeftButton
            and not self._dragging
            and self._press_logical >= 0
        )
        logical = self._press_logical
        self._press_pos = None
        self._press_logical = -1
        self._dragging = False
        super().mouseReleaseEvent(event)
        if was_click:
            ck = self._col_key_for_section(logical)
            if ck:
                is_ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self.sortRequested.emit(ck, is_ctrl)


class InlineFilterStrip(QFrame):
    """Horizontally-aligned per-column inline filter row positioned directly below the column headers."""

    filtersChanged = Signal()
    nationPickerRequested = Signal()
    positionsPickerRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("InlineFilterStrip")
        self._strip_h = 32
        self._font_px = 12
        self.setFixedHeight(self._strip_h)
        self._cells: dict[str, QWidget] = {}
        self._inputs: dict[str, dict[str, Any]] = {}
        self._columns: list[ColDef] = []
        self._privacy: dict[str, Any] = {}
        self._currency: str = "EUR"
        self._eur_rate: float = float(core_analyze.EUR_PER_GBP)
        self._height_unit: str = "cm"
        self._nation_codes: list[str] = []
        self._selected_pos: list[str] = []
        self._block_emit = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(260)
        self._debounce.timeout.connect(self.filtersChanged.emit)

    def _box_stylesheet(self) -> str:
        num_font = max(10, self._font_px - 1)
        return (
            "QFrame { background: transparent; border-right: 1px solid rgba(148,163,184,0.34); }"
            f"QLineEdit {{ padding: 1px 4px; font-size: {self._font_px}px; border-radius: 5px; }}"
            f"QLineEdit#MinInput {{ padding: 1px 2px; font-size: {num_font}px; "
            "border-top-left-radius: 5px; border-bottom-left-radius: 5px; "
            "border-top-right-radius: 0px; border-bottom-right-radius: 0px; "
            "border-right: 1px solid rgba(96,165,250,0.32); }"
            f"QLineEdit#MaxInput {{ padding: 1px 2px; font-size: {num_font}px; "
            "border-top-left-radius: 0px; border-bottom-left-radius: 0px; "
            "border-top-right-radius: 5px; border-bottom-right-radius: 5px; "
            "border-left: none; }"
            f"QPushButton {{ padding: 1px 4px; font-size: {self._font_px}px; border-radius: 5px; }}"
        )

    def set_strip_metrics(self, height: int, font_px: int) -> None:
        self._strip_h = max(28, int(height))
        self._font_px = max(11, int(font_px))
        self.setFixedHeight(self._strip_h)
        ctrl_h = max(22, self._strip_h - 6)
        inp_css = self._box_stylesheet()
        for box in self._cells.values():
            box.setStyleSheet(inp_css)
        for info in self._inputs.values():
            for k in ("min", "max", "range", "text", "btn"):
                w = info.get(k)
                if w is not None:
                    w.setFixedHeight(ctrl_h)

    @staticmethod
    def _format_range_text(spec: dict[str, Any]) -> str:
        lo = spec.get("min_raw", spec.get("min", ""))
        hi = spec.get("max_raw", spec.get("max", ""))
        lo_s = "" if lo in (None, "") else str(lo)
        hi_s = "" if hi in (None, "") else str(hi)
        if lo_s and hi_s:
            return f"{lo_s}-{hi_s}"
        if lo_s:
            return lo_s
        if hi_s:
            return f"-{hi_s}"
        return ""

    @staticmethod
    def _parse_range_text(raw: str) -> tuple[str, str]:
        s = raw.strip()
        if not s:
            return "", ""
        if s.startswith("<="):
            return "", s[2:].strip()
        if s.startswith("<"):
            return "", s[1:].strip()
        if s.startswith(">="):
            return s[2:].strip(), ""
        if s.startswith(">"):
            return s[1:].strip(), ""
        if s.startswith("-"):
            return "", s[1:].strip()
        if "-" in s[1:]:
            left, right = s.split("-", 1)
            return left.strip(), right.strip()
        return s, ""

    def set_context(
        self,
        columns: list[ColDef],
        *,
        privacy: dict[str, Any],
        currency: str,
        eur_rate: float,
        existing_filters: dict[str, Any],
        selected_pos: list[str],
        height_unit: str = "cm",
        scope: str = "all",
    ) -> None:
        self._columns = list(columns)
        self._privacy = dict(privacy or {})
        self._scope = str(scope or "all")
        self._currency = currency
        self._eur_rate = eur_rate
        self._height_unit = str(height_unit or "cm")
        self._selected_pos = list(selected_pos)
        nc = existing_filters.get("nation", {}).get("codes") if isinstance(existing_filters.get("nation"), dict) else []
        self._nation_codes = list(nc) if isinstance(nc, list) else []

        for w in self._cells.values():
            w.hide()
            w.deleteLater()
        self._cells.clear()
        self._inputs.clear()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        ctrl_h = max(22, self._strip_h - 6)
        box_css = self._box_stylesheet()

        self._block_emit = True
        try:
            for col in self._columns:
                box = QFrame(self)
                box.setStyleSheet(box_css)
                lay = QHBoxLayout(box)
                lay.setContentsMargins(4, 3, 5, 3)
                lay.setSpacing(3)
                hidden = is_col_hidden_by_privacy(col.key, self._privacy)
                masked = (not hidden) and is_col_masked_by_privacy(col.key, self._privacy, self._scope)
                spec = existing_filters.get(col.key) if isinstance(existing_filters.get(col.key), dict) else {}

                if hidden or masked:
                    btn = QPushButton("Masked" if masked else "—", box)
                    btn.setEnabled(False)
                    btn.setFixedHeight(ctrl_h)
                    if masked:
                        btn.setToolTip("Disabled while Attribute Masking is active for external players (switch scope to My Club or adjust Settings → Privacy).")
                    lay.addWidget(btn)
                    self._inputs[col.key] = {"kind": "disabled", "btn": btn}
                elif col.key == "nation":
                    btn = QPushButton(self._nation_btn_label(), box)
                    btn.setFixedHeight(ctrl_h)
                    btn.clicked.connect(self.nationPickerRequested.emit)
                    lay.addWidget(btn)
                    self._inputs[col.key] = {"kind": "nation", "btn": btn}
                elif col.key == "positions":
                    btn = QPushButton(self._pos_btn_label(), box)
                    btn.setFixedHeight(ctrl_h)
                    btn.clicked.connect(self.positionsPickerRequested.emit)
                    lay.addWidget(btn)
                    self._inputs[col.key] = {"kind": "positions", "btn": btn}
                elif col.num:
                    le_min = QLineEdit(box)
                    le_max = QLineEdit(box)
                    le_min.setObjectName("MinInput")
                    le_max.setObjectName("MaxInput")
                    le_min.setPlaceholderText("≥")
                    le_max.setPlaceholderText("≤")
                    le_min.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    le_max.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    le_min.setMinimumWidth(18)
                    le_max.setMinimumWidth(18)
                    if col.key == "height_cm" and self._height_unit == "ft":
                        le_min.setToolTip("Min height (e.g. 6'0\" or 183)")
                        le_max.setToolTip("Max height (e.g. 6'4\" or 193)")
                    else:
                        le_min.setToolTip(f"{col.label} Minimum")
                        le_max.setToolTip(f"{col.label} Maximum")
                    le_min.setFixedHeight(ctrl_h)
                    le_max.setFixedHeight(ctrl_h)
                    if spec.get("min_raw") not in (None, ""):
                        le_min.setText(str(spec["min_raw"]))
                    elif spec.get("min") not in (None, ""):
                        le_min.setText(str(spec["min"]))
                    if spec.get("max_raw") not in (None, ""):
                        le_max.setText(str(spec["max_raw"]))
                    elif spec.get("max") not in (None, ""):
                        le_max.setText(str(spec["max"]))
                    le_min.textEdited.connect(self._schedule_emit)
                    le_max.textEdited.connect(self._schedule_emit)
                    lay.setContentsMargins(4, 3, 5, 3)
                    lay.setSpacing(0)
                    lay.addWidget(le_min)
                    lay.addWidget(le_max)
                    self._inputs[col.key] = {
                        "kind": "num",
                        "min": le_min,
                        "max": le_max,
                        "money": col.money,
                        "height": col.key == "height_cm",
                    }
                else:
                    le = QLineEdit(box)
                    le.setPlaceholderText("Filter…")
                    le.setFixedHeight(ctrl_h)
                    if spec.get("text"):
                        le.setText(str(spec["text"]))
                    le.textEdited.connect(self._schedule_emit)
                    lay.addWidget(le)
                    self._inputs[col.key] = {"kind": "text", "text": le}

                box.show()
                self._cells[col.key] = box
        finally:
            self._block_emit = False

    def _schedule_emit(self) -> None:
        if not self._block_emit:
            self._debounce.start()

    def _nation_btn_label(self) -> str:
        if not self._nation_codes:
            return "All"
        if len(self._nation_codes) <= 2:
            return ",".join(self._nation_codes)
        return f"{len(self._nation_codes)} nat"

    def _pos_btn_label(self) -> str:
        if not self._selected_pos:
            return "All"
        if len(self._selected_pos) <= 2:
            return ",".join(self._selected_pos)
        return f"{len(self._selected_pos)} pos"

    def set_nation_codes(self, codes: list[str]) -> None:
        self._nation_codes = list(codes)
        info = self._inputs.get("nation")
        if info and "btn" in info:
            info["btn"].setText(self._nation_btn_label())

    def set_selected_positions(self, positions: list[str]) -> None:
        self._selected_pos = list(positions)
        info = self._inputs.get("positions")
        if info and "btn" in info:
            info["btn"].setText(self._pos_btn_label())

    def sync_geometry(self, header: QHeaderView, freeze_first: bool = False) -> None:
        if not self._columns:
            return
        total_w = self.width()
        h = self.height()
        first_w = header.sectionSize(0) if (freeze_first and header.count() > 0) else 0
        need_w: int | None = None
        for logical, col in enumerate(self._columns):
            cell = self._cells.get(col.key)
            if cell is None:
                continue
            w = header.sectionSize(logical)
            info = self._inputs.get(col.key)
            if info and info.get("kind") == "num":
                le_min = info["min"]
                le_max = info["max"]
                if need_w is None:
                    need_w = QFontMetrics(le_min.font()).horizontalAdvance("Max") + 6
                half_w = (w - 11) // 2
                p_min = "Min" if half_w >= need_w else "≥"
                p_max = "Max" if half_w >= need_w else "≤"
                if le_min.placeholderText() != p_min:
                    le_min.setPlaceholderText(p_min)
                if le_max.placeholderText() != p_max:
                    le_max.setPlaceholderText(p_max)
            if freeze_first and logical == 0:
                target = QRect(0, 0, w, h)
                if cell.geometry() != target:
                    cell.setGeometry(target)
                vis = w > 0
                if cell.isVisible() != vis:
                    cell.setVisible(vis)
            else:
                x = header.sectionViewportPosition(logical)
                if freeze_first and x < first_w:
                    clip_x = first_w
                    rem_w = (x + w) - first_w
                    if rem_w <= 2:
                        if cell.isVisible():
                            cell.setVisible(False)
                    else:
                        target = QRect(clip_x, 0, rem_w, h)
                        if cell.geometry() != target:
                            cell.setGeometry(target)
                        if not cell.isVisible():
                            cell.setVisible(True)
                elif x + w <= 0 or x >= total_w or w <= 0:
                    if cell.isVisible():
                        cell.setVisible(False)
                else:
                    target = QRect(x, 0, w, h)
                    if cell.geometry() != target:
                        cell.setGeometry(target)
                    if not cell.isVisible():
                        cell.setVisible(True)
        if freeze_first and self._columns:
            first_cell = self._cells.get(self._columns[0].key)
            if first_cell is not None and first_cell.isVisible():
                first_cell.raise_()

    def collect_filters(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for col in self._columns:
            info = self._inputs.get(col.key)
            if not info:
                continue
            kind = info["kind"]
            if kind == "nation":
                if self._nation_codes:
                    out["nation"] = {"codes": list(self._nation_codes)}
            elif kind in ("num", "range"):
                if kind == "range":
                    raw_min, raw_max = self._parse_range_text(info["range"].text())
                else:
                    raw_min = info["min"].text().strip()
                    raw_max = info["max"].text().strip()
                if not raw_min and not raw_max:
                    continue
                entry: dict[str, Any] = {}
                if raw_min:
                    entry["min_raw"] = raw_min
                    if info.get("money"):
                        v = parse_money_bound(raw_min, self._currency, self._eur_rate)
                        if v is not None:
                            entry["min"] = v
                    elif info.get("height"):
                        v = parse_height_bound(raw_min, self._height_unit)
                        if v is not None:
                            entry["min"] = v
                    else:
                        try:
                            fv = float(raw_min)
                            if math.isfinite(fv):
                                entry["min"] = fv
                        except ValueError:
                            pass
                if raw_max:
                    entry["max_raw"] = raw_max
                    if info.get("money"):
                        v = parse_money_bound(raw_max, self._currency, self._eur_rate)
                        if v is not None:
                            entry["max"] = v
                    elif info.get("height"):
                        v = parse_height_bound(raw_max, self._height_unit)
                        if v is not None:
                            entry["max"] = v
                    else:
                        try:
                            fv = float(raw_max)
                            if math.isfinite(fv):
                                entry["max"] = fv
                        except ValueError:
                            pass
                if "min" in entry or "max" in entry:
                    out[col.key] = entry
            elif kind == "text":
                txt = info["text"].text().strip()
                if txt:
                    out[col.key] = {"text": txt}
        return out

    def clear_all(self) -> None:
        self._block_emit = True
        try:
            self._nation_codes = []
            self._selected_pos = []
            for info in self._inputs.values():
                k = info["kind"]
                if k == "num":
                    info["min"].clear()
                    info["max"].clear()
                elif k == "range":
                    info["range"].clear()
                elif k == "text":
                    info["text"].clear()
                elif k == "nation":
                    info["btn"].setText("All")
                elif k == "positions":
                    info["btn"].setText("All")
        finally:
            self._block_emit = False


class _ScoutTableView(QTableView):
    rowLeftClicked = Signal(int)
    rowCtrlClicked = Signal(int)
    rowRightClicked = Signal(int)
    rowHovered = Signal(int)  # hovered row index, or -1 on leave

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._filter_bar_height = 30
        self._on_geometries_updated = None
        self._last_hover_row: int = -1
        self._last_tip_cell: tuple[int, int] = (-1, -1)
        self._loan_badge_hover: tuple[int, int] | None = None
        self._scroll_speed_pct: int = 100
        self._wheel_rem_x: float = 0.0
        self._wheel_rem_y: float = 0.0
        self._horiz_scroll_target: QTableView | None = None

    def set_scroll_speed(self, pct: int) -> None:
        self._scroll_speed_pct = max(25, min(400, int(pct)))
        self._wheel_rem_x = 0.0
        self._wheel_rem_y = 0.0

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        scale = self._scroll_speed_pct / 100.0
        pdelta = event.pixelDelta()
        adelta = event.angleDelta()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if not pdelta.isNull():
            dx = float(pdelta.x()) * scale
            dy = float(pdelta.y()) * scale
        else:
            lines = max(1, QApplication.wheelScrollLines())
            row_h = max(20, self.verticalHeader().defaultSectionSize())
            notch_px = float(lines * row_h)
            dx = (float(adelta.x()) / 120.0) * notch_px * scale
            dy = (float(adelta.y()) / 120.0) * notch_px * scale
        if shift and dx == 0.0 and dy != 0.0:
            dx, dy = dy, 0.0

        moved = False
        if dy != 0.0:
            vsb = self.verticalScrollBar()
            if vsb is not None and vsb.maximum() > vsb.minimum():
                total_y = self._wheel_rem_y + dy
                step_y = int(total_y)
                self._wheel_rem_y = total_y - step_y
                if step_y != 0:
                    vsb.setValue(max(vsb.minimum(), min(vsb.maximum(), vsb.value() - step_y)))
                moved = True
        if dx != 0.0:
            hsb_owner = self._horiz_scroll_target if self._horiz_scroll_target is not None else self
            hsb = hsb_owner.horizontalScrollBar()
            if hsb is not None and hsb.maximum() > hsb.minimum():
                total_x = self._wheel_rem_x + dx
                step_x = int(total_x)
                self._wheel_rem_x = total_x - step_x
                if step_x != 0:
                    hsb.setValue(max(hsb.minimum(), min(hsb.maximum(), hsb.value() - step_x)))
                moved = True
        if moved or dy != 0.0 or dx != 0.0:
            event.accept()
            return
        super().wheelEvent(event)

    def set_filter_bar_height(self, height: int) -> None:
        self._filter_bar_height = max(0, int(height))
        self.updateGeometries()

    def updateGeometries(self) -> None:
        super().updateGeometries()
        hdr = self.horizontalHeader()
        hdr_h = hdr.height() if not hdr.isHidden() else 0
        self.setViewportMargins(0, hdr_h + self._filter_bar_height, 0, 0)
        if not hdr.isHidden() and hdr_h > 0:
            fw = self.frameWidth()
            hdr.setGeometry(fw, fw, max(0, self.viewport().width()), hdr_h)
        if callable(self._on_geometries_updated):
            self._on_geometries_updated()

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
        # Never trigger delegate repaints on cursor hover over the virtualized table
        if et in (QEvent.Type.HoverMove, QEvent.Type.HoverEnter, QEvent.Type.HoverLeave):
            return False
        if et == QEvent.Type.ToolTip and self._loan_badge_hover is not None and QToolTip.isVisible():
            return True
        if et == QEvent.Type.Leave:
            if self._last_hover_row != -1:
                self._last_hover_row = -1
                self.rowHovered.emit(-1)
            if self._last_tip_cell != (-1, -1):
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
        row = idx.row() if idx.isValid() else -1
        if row != self._last_hover_row:
            self._last_hover_row = row
            self.rowHovered.emit(row)
        cell = (idx.row(), idx.column()) if idx.isValid() else (-1, -1)
        cell_changed = cell != self._last_tip_cell
        self._last_tip_cell = cell

        # Instant 0 ms loan parent-club overlay when hovering directly over the Loan badge (or Loan column)
        loan_hit: QRect | None = None
        if idx.isValid() and QApplication.activePopupWidget() is None and idx.data(ROLE_ON_LOAN):
            ck = idx.data(ROLE_COL_KEY)
            if ck == "name":
                loan_hit = self._loan_badge_hit_rect(idx)
            elif ck == "on_loan":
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
            if cell_changed:
                if idx.isValid() and QApplication.activePopupWidget() is None and idx.data(ROLE_COL_KEY) == "skill_count":
                    tip = idx.data(Qt.ItemDataRole.ToolTipRole)
                    if tip:
                        QToolTip.showText(
                            event.globalPosition().toPoint() + QPoint(14, 14),
                            str(tip),
                            self.viewport(),
                            self.visualRect(idx),
                        )
                    else:
                        hide_tooltip_now()
                else:
                    hide_tooltip_now()
            elif was_loan_hover:
                hide_tooltip_now()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._last_hover_row != -1:
            self._last_hover_row = -1
            self.rowHovered.emit(-1)
        if self._last_tip_cell != (-1, -1):
            self._last_tip_cell = (-1, -1)
        self._loan_badge_hover = None
        hide_tooltip_if_left(self)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._loan_badge_hover = None
        hide_tooltip_now()
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid():
            if event.button() == Qt.MouseButton.RightButton:
                self.rowRightClicked.emit(idx.row())
                event.accept()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.rowCtrlClicked.emit(idx.row())
                    event.accept()
                    return
                super().mousePressEvent(event)
                self.rowLeftClicked.emit(idx.row())
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        # Treat rapid second clicks identically to normal clicks so fast open/close toggling never drops clicks
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)


class PlayerTableWidget(QWidget):
    """Complete virtualized FM27 player table with header multi-sort, inline column filters, and frozen Name column."""

    playerClicked = Signal(int)
    playerCtrlClicked = Signal(int, str)
    playerRightClicked = Signal(str, int)
    sortRequested = Signal(str, bool)
    sortDeselectRequested = Signal(str)
    columnContextRequested = Signal(str, QPoint)
    columnsReordered = Signal(list)
    columnResized = Signal(str, int)
    filtersChanged = Signal()
    nationPickerRequested = Signal()
    positionsPickerRequested = Signal()
    chunkRequested = Signal(int)
    visibleRangeChanged = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = PlayerTableModel(self)
        self.delegate = PlayerCellDelegate(self)
        self.freeze_first = True
        self._suppress_section_signals = False
        self._pending_reorder: list[str] | None = None
        self._width_mode: str = "fit"
        self._col_widths: dict[str, int] = {}
        self._last_zoom_pct: int = 100
        self._last_vis_range: tuple[int, int] = (-1, -1)

        self._prefetch_timer = QTimer(self)
        self._prefetch_timer.setSingleShot(True)
        self._prefetch_timer.setInterval(30)
        self._prefetch_timer.timeout.connect(self._prefetch_visible_window)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.table = _ScoutTableView(self)
        self.header = ScoutHeaderView(self.table)
        self.table.setHorizontalHeader(self.header)
        self.table.setModel(self.model)
        self.table.setItemDelegate(self.delegate)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setMouseTracking(True)
        self.table.viewport().setMouseTracking(True)
        self.table.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, False)
        self.table.setAttribute(Qt.WidgetAttribute.WA_Hover, False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

        # Frozen first-column overlay table (same top margin so row 1 aligns pixel-for-pixel!)
        self.frozen = _ScoutTableView(self.table)
        self.frozen.setModel(self.model)
        self.frozen.setItemDelegate(self.delegate)
        self.frozen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.frozen.verticalHeader().hide()
        self.frozen.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.frozen.verticalHeader().setDefaultSectionSize(34)
        self.frozen.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.frozen.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.frozen.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.frozen.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.frozen.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.frozen.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.frozen.setShowGrid(False)
        self.frozen.setWordWrap(False)
        self.frozen.setMouseTracking(True)
        self.frozen.viewport().setMouseTracking(True)
        self.frozen.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, False)
        self.frozen.setAttribute(Qt.WidgetAttribute.WA_Hover, False)
        self.frozen.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.frozen.setStyleSheet("QTableView { border: none; border-right: 1px solid #263244; }")
        self.frozen._horiz_scroll_target = self.table
        self.frozen.setSelectionModel(self.table.selectionModel())
        self.frozen_header = ScoutHeaderView(self.frozen)
        self.frozen_header.setSectionsMovable(False)
        self.frozen.setHorizontalHeader(self.frozen_header)
        self.table.viewport().stackUnder(self.frozen)

        # Inline Filter Strip sits directly BELOW the column header (between header and Row 1!)
        self.filter_strip = InlineFilterStrip(self.table)
        self.filter_strip.raise_()
        self.table._on_geometries_updated = self._sync_overlays

        lay.addWidget(self.table, 1)

        # Signal wiring
        self.table.rowLeftClicked.connect(self._on_row_left_click)
        self.table.rowCtrlClicked.connect(self._on_row_ctrl_click)
        self.table.rowRightClicked.connect(self._on_row_right_click)
        self.frozen.rowLeftClicked.connect(self._on_row_left_click)
        self.frozen.rowCtrlClicked.connect(self._on_row_ctrl_click)
        self.frozen.rowRightClicked.connect(self._on_row_right_click)
        self.table.rowHovered.connect(self._on_row_hovered)
        self.frozen.rowHovered.connect(self._on_row_hovered)

        self.header.sortRequested.connect(self.sortRequested.emit)
        self.header.sortDeselectRequested.connect(self.sortDeselectRequested.emit)
        self.header.columnContextRequested.connect(self.columnContextRequested.emit)
        self.frozen_header.sortRequested.connect(self.sortRequested.emit)
        self.frozen_header.sortDeselectRequested.connect(self.sortDeselectRequested.emit)
        self.frozen_header.columnContextRequested.connect(self.columnContextRequested.emit)

        self.header.sectionResized.connect(self._on_section_resized)
        self.frozen_header.sectionResized.connect(self._on_frozen_section_resized)
        self.header.sectionMoved.connect(self._on_section_moved)
        self.table.horizontalScrollBar().valueChanged.connect(self._sync_overlays)
        self.table.verticalScrollBar().valueChanged.connect(self.frozen.verticalScrollBar().setValue)
        self.frozen.verticalScrollBar().valueChanged.connect(self.table.verticalScrollBar().setValue)
        self.table.verticalScrollBar().valueChanged.connect(self._on_vscroll_changed)
        self.model.chunkRequested.connect(self.chunkRequested.emit)
        self.model.modelReset.connect(self._clear_hover_state)

        self.filter_strip.filtersChanged.connect(self.filtersChanged.emit)
        self.filter_strip.nationPickerRequested.connect(self.nationPickerRequested.emit)
        self.filter_strip.positionsPickerRequested.connect(self.positionsPickerRequested.emit)

    def visible_row_range(self) -> tuple[int, int]:
        rc = self.model.rowCount()
        if rc <= 0:
            return (-1, -1)
        vp_h = max(1, self.table.viewport().height())
        first_r = self.table.rowAt(2)
        if first_r < 0:
            row_h = max(1, self.table.verticalHeader().defaultSectionSize())
            first_r = min(rc - 1, max(0, self.table.verticalScrollBar().value() // row_h))
        last_r = self.table.rowAt(max(2, vp_h - 2))
        if last_r < 0:
            row_h = max(1, self.table.verticalHeader().defaultSectionSize())
            last_r = min(rc - 1, first_r + max(1, vp_h // row_h) + 1)
        return (first_r, max(first_r, min(rc - 1, last_r)))

    def _on_vscroll_changed(self, _val: int) -> None:
        rng = self.visible_row_range()
        if rng != self._last_vis_range:
            self._last_vis_range = rng
            self.visibleRangeChanged.emit(rng[0], rng[1])
        self._prefetch_timer.start()

    def _prefetch_visible_window(self) -> None:
        first_r, last_r = self.visible_row_range()
        if first_r < 0:
            return
        cs = self.model.chunk_size
        c0 = first_r // cs
        c1 = last_r // cs
        # Visible chunks first, plus 1 predictive lookahead chunk when near a boundary
        for c in range(c0, c1 + 1):
            self.model.request_chunk_if_missing(c)
        if (last_r % cs) >= (cs - 35):
            self.model.request_chunk_if_missing(c1 + 1)
        if c0 > 0 and (first_r % cs) <= 20:
            self.model.request_chunk_if_missing(c0 - 1)

    def scroll_to_top(self) -> None:
        self.table.verticalScrollBar().setValue(0)
        self.frozen.verticalScrollBar().setValue(0)

    def set_scroll_speed(self, pct: int) -> None:
        clamped = max(25, min(400, int(pct)))
        self.table.set_scroll_speed(clamped)
        self.frozen.set_scroll_speed(clamped)

    def _clear_hover_state(self) -> None:
        self.delegate.hover_row = -1
        self.table._last_hover_row = -1
        self.table._last_tip_cell = (-1, -1)
        self.table._loan_badge_hover = None
        self.frozen._last_hover_row = -1
        self.frozen._last_tip_cell = (-1, -1)
        self.frozen._loan_badge_hover = None
        hide_tooltip_now()

    def _on_row_hovered(self, row: int) -> None:
        if row == -1:
            src = self.sender()
            if src is self.frozen and self.table.viewport().underMouse():
                return
            if src is self.table and self.frozen.viewport().underMouse():
                return
        old_r = self.delegate.hover_row
        if row == old_r:
            return
        self.delegate.hover_row = row
        # Repaint ONLY the 1-2 changed rows across frozen + main table viewports
        rc = self.model.rowCount()
        for r_i in (old_r, row):
            if 0 <= r_i < rc:
                y = self.table.rowViewportPosition(r_i)
                h = self.table.rowHeight(r_i)
                if h > 0:
                    self.table.viewport().update(QRect(0, y, self.table.viewport().width(), h))
                    if self.frozen.isVisible():
                        fy = self.frozen.rowViewportPosition(r_i)
                        self.frozen.viewport().update(QRect(0, fy, self.frozen.viewport().width(), h))

    def _on_row_left_click(self, row_idx: int) -> None:
        row = self.model.row_at(row_idx)
        if row and row.get("uid") is not None:
            self.playerClicked.emit(int(row["uid"]))

    def _on_row_ctrl_click(self, row_idx: int) -> None:
        row = self.model.row_at(row_idx)
        if row and row.get("uid") is not None:
            self.playerCtrlClicked.emit(int(row["uid"]), str(row.get("name") or ""))

    def _on_row_right_click(self, row_idx: int) -> None:
        row = self.model.row_at(row_idx)
        if row and row.get("uid") is not None:
            self.playerRightClicked.emit(str(row.get("name") or ""), int(row["uid"]))

    def _on_section_resized(self, logical: int, _old: int, new_size: int) -> None:
        if logical == 0:
            if self.frozen.columnWidth(0) != new_size:
                self.frozen_header.blockSignals(True)
                try:
                    self.frozen.setColumnWidth(0, new_size)
                finally:
                    self.frozen_header.blockSignals(False)
            self._update_frozen_geometry()
        self.filter_strip.sync_geometry(self.header, self.freeze_first)
        if not self._suppress_section_signals:
            col = self.model.col_at(logical)
            if col:
                self._col_widths[col.key] = new_size
                self.columnResized.emit(col.key, new_size)

    def _on_frozen_section_resized(self, logical: int, _old: int, new_size: int) -> None:
        if logical != 0 or self._suppress_section_signals:
            return
        clamped = max(60, int(new_size))
        if self.table.columnWidth(0) != clamped:
            self.table.setColumnWidth(0, clamped)
        else:
            if self.frozen.columnWidth(0) != clamped:
                self.frozen_header.blockSignals(True)
                try:
                    self.frozen.setColumnWidth(0, clamped)
                finally:
                    self.frozen_header.blockSignals(False)
            self._update_frozen_geometry()
            self.filter_strip.sync_geometry(self.header, self.freeze_first)

    def _reset_header_order(self) -> None:
        """Reset QHeaderView visual-to-logical mapping to identity (vis == log) so model order and visual order never double-permute."""
        for hdr in (self.header, self.frozen_header):
            for log in range(hdr.count()):
                cur_vis = hdr.visualIndex(log)
                if cur_vis != log:
                    hdr.moveSection(cur_vis, log)

    def _flush_pending_reorder(self) -> None:
        order = self._pending_reorder
        self._pending_reorder = None
        if order:
            self.columnsReordered.emit(order)

    def _on_section_moved(self, _logical: int, _old_vis: int, _new_vis: int) -> None:
        if self._suppress_section_signals:
            return
        new_order: list[str] = []
        for vis in range(self.header.count()):
            log = self.header.logicalIndex(vis)
            col = self.model.col_at(log)
            if col:
                new_order.append(col.key)
        self.filter_strip.sync_geometry(self.header, self.freeze_first)
        if new_order:
            self._pending_reorder = new_order
            QTimer.singleShot(0, self._flush_pending_reorder)

    def set_freeze_first(self, enabled: bool) -> None:
        self.freeze_first = bool(enabled)
        self._sync_frozen_columns()
        self._sync_overlays()

    def apply_theme(self, palette: dict[str, Any], zoom_pct: int, *, currency: str, eur_rate: float, simplify_roles: bool, height_unit: str = "cm") -> None:
        zoom_changed = int(zoom_pct) != self._last_zoom_pct
        self._last_zoom_pct = int(zoom_pct)
        self.delegate.set_palette(palette, zoom_pct)
        self.header.palette_dict = palette
        self.frozen_header.palette_dict = palette
        scale = max(0.75, min(1.8, zoom_pct / 100.0))
        row_h = max(28, round(palette.get("row_h", 34) * scale))
        hdr_h = max(32, round(34 * scale))
        flt_h = max(30, round(32 * scale))
        flt_font = max(11, round(11 * scale))
        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.frozen.verticalHeader().setDefaultSectionSize(row_h)
        self.header.setFixedHeight(hdr_h)
        self.frozen_header.setFixedHeight(hdr_h)
        self.filter_strip._currency = currency
        self.filter_strip._eur_rate = eur_rate
        self.filter_strip._height_unit = str(height_unit or "cm")
        ht_info = self.filter_strip._inputs.get("height_cm")
        if isinstance(ht_info, dict) and ht_info.get("kind") == "num":
            if self.filter_strip._height_unit == "ft":
                ht_info["min"].setToolTip("Min height (e.g. 6'0\" or 183)")
                ht_info["max"].setToolTip("Max height (e.g. 6'4\" or 193)")
            else:
                ht_info["min"].setToolTip("Height Minimum")
                ht_info["max"].setToolTip("Height Maximum")
        self.filter_strip.set_strip_metrics(flt_h, flt_font)
        self.table.set_filter_bar_height(flt_h)
        self.frozen.set_filter_bar_height(flt_h)
        self.table.updateGeometries()
        self.frozen.updateGeometries()
        border_col = palette.get("line", "#1f2937")
        self.frozen.setStyleSheet(f"QTableView {{ border: none; border-right: 1px solid {border_col}; }}")
        for view in (self.table, self.frozen):
            view.setMouseTracking(True)
            view.setAttribute(Qt.WidgetAttribute.WA_Hover, False)
            view.viewport().setMouseTracking(True)
            view.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, False)
        self.model.set_theme_context(palette, currency=currency, eur_rate=eur_rate, simplify_roles=simplify_roles, height_unit=height_unit)
        if zoom_changed and self.model.columns:
            self.apply_column_widths(self._width_mode)
        self._sync_overlays()

    def set_columns_and_rows(
        self,
        columns: list[ColDef],
        rows: list[dict[str, Any]] | None,
        *,
        col_widths: dict[str, int],
        width_mode: str,
        privacy: dict[str, Any],
        currency: str,
        eur_rate: float,
        existing_filters: dict[str, Any],
        selected_pos: list[str],
        height_unit: str = "cm",
        scope: str = "all",
    ) -> None:
        self._col_widths = dict(col_widths)
        self.delegate.hover_row = -1
        self.delegate.hover_col = -1
        self.table._last_hover_row = -1
        self.frozen._last_hover_row = -1
        self.table._last_tip_cell = (-1, -1)
        self.table._loan_badge_hover = None
        self.frozen._last_tip_cell = (-1, -1)
        self.frozen._loan_badge_hover = None
        self._suppress_section_signals = True
        try:
            if rows is None:
                self.model.set_columns_keep_data(columns)
            else:
                self.model.set_columns_and_rows(columns, rows)
            self._reset_header_order()
            self.filter_strip.set_context(
                columns,
                privacy=privacy,
                currency=currency,
                eur_rate=eur_rate,
                existing_filters=existing_filters,
                selected_pos=selected_pos,
                height_unit=height_unit,
                scope=scope,
            )
            self.apply_column_widths(width_mode, col_widths)
            self._sync_frozen_columns()
        finally:
            self._suppress_section_signals = False
        self._sync_overlays()

    def _ideal_club_width(self, c: ColDef) -> int:
        """Compute a tight content-fitted width for the Club column from loaded rows (avoids empty gaps)."""
        zoom_scale = max(0.85, min(1.8, self.delegate.zoom_pct / 100.0))
        f = QFont(self.table.font())
        f.setPixelSize(max(12, round(13.5 * zoom_scale)))
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        hdr_w = fm.horizontalAdvance(c.label) + 28
        widths: list[int] = []
        # Badge (~15px * zoom) + gap (6px) + left/right padding (16px)
        badge_pad = int(round(15 * min(1.5, zoom_scale))) + 24
        for chunk in self.model._chunks.values():
            for row in chunk:
                cn = str(row.get("club") or "").strip()
                if cn:
                    widths.append(fm.horizontalAdvance(cn) + badge_pad)
                if len(widths) >= 120:
                    break
            if len(widths) >= 120:
                break
        if not widths:
            return max(c.min_w, round(c.def_w * zoom_scale))
        widths.sort()
        p92 = widths[min(len(widths) - 1, int(len(widths) * 0.92))]
        return max(c.min_w, min(round(176 * zoom_scale), max(hdr_w, p92)))

    def refit_club_column(self) -> None:
        """Auto-fit the Club column to loaded rows when not manually resized by the user."""
        if "club" in self._col_widths:
            return
        cols = self.model.columns
        if not cols or not any(c.key == "club" for c in cols):
            return
        if self._width_mode == "fit":
            self.apply_column_widths("fit")
        else:
            self._suppress_section_signals = True
            try:
                for i, c in enumerate(cols):
                    if c.key == "club":
                        w = self._ideal_club_width(c)
                        if self._width_mode == "compact":
                            w = max(c.min_w, int(round(w * 0.92)))
                        self.table.setColumnWidth(i, w)
                        break
            finally:
                self._suppress_section_signals = False
            self._sync_overlays()

    def apply_column_widths(self, width_mode: str, col_widths: dict[str, int] | None = None) -> None:
        self._width_mode = str(width_mode or "fit")
        if col_widths is not None:
            self._col_widths = dict(col_widths)
        cols = self.model.columns
        if not cols:
            return
        self._suppress_section_signals = True
        try:
            vp_w = self.table.viewport().width()
            # Before first show/layout pass, viewport().width() can still be tiny (~100px); fall back to widget width
            if vp_w >= 240:
                sb = self.table.verticalScrollBar()
                sb_reserve = 0 if sb.isVisible() else max(10, sb.sizeHint().width())
                avail = max(240, vp_w - sb_reserve - 2)
            else:
                avail = max(400, self.width() - 22)

            if self._width_mode == "fit":
                n = len(cols)
                bases = [
                    float(self._ideal_club_width(c)) if (c.key == "club" and "club" not in self._col_widths) else float(max(c.min_w, c.def_w))
                    for c in cols
                ]
                mins = [float(max(34, c.min_w)) for c in cols]
                min_sum = sum(mins)
                if min_sum > avail:
                    # Many columns on a narrow window: scale floors proportionally so every column stays visible
                    ratio = avail / min_sum
                    widths = [max(28, int(m * ratio)) for m in mins]
                else:
                    widths = [0] * n
                    unlocked = set(range(n))
                    rem = float(avail)
                    # Cap club column width in fit mode so wide windows don't inflate empty space in club cells
                    club_caps = {
                        i: int(round(bases[i] * 1.12))
                        for i, c in enumerate(cols)
                        if c.key == "club" and "club" not in self._col_widths
                    }
                    while unlocked:
                        total_u = sum(bases[i] for i in unlocked) or 1.0
                        clamped_lo = [i for i in unlocked if (bases[i] * rem / total_u) <= mins[i]]
                        clamped_hi = [
                            i for i in unlocked
                            if i in club_caps and len(unlocked) > 1 and (bases[i] * rem / total_u) > club_caps[i]
                        ]
                        if not clamped_lo and not clamped_hi:
                            for i in unlocked:
                                widths[i] = int(round(bases[i] * rem / total_u))
                            break
                        for i in clamped_lo:
                            widths[i] = int(round(mins[i]))
                            rem -= widths[i]
                            unlocked.discard(i)
                        for i in clamped_hi:
                            if i in unlocked:
                                widths[i] = club_caps[i]
                                rem -= widths[i]
                                unlocked.discard(i)

                # Absorb any ±1..N rounding drift so sum(widths) <= avail to the exact pixel
                diff = int(avail) - sum(widths)
                if diff != 0:
                    order = sorted(range(n), key=lambda i: (cols[i].key != "club", widths[i]), reverse=True)
                    step = 1 if diff > 0 else -1
                    idx_k = 0
                    while diff != 0 and idx_k < abs(diff) + n * 4:
                        ci = order[idx_k % n]
                        if step > 0 or widths[ci] > 28:
                            widths[ci] += step
                            diff -= step
                        idx_k += 1

                for i, w in enumerate(widths):
                    self.table.setColumnWidth(i, w)
                if sum(widths) <= max(avail, vp_w):
                    self.table.horizontalScrollBar().setValue(0)
            elif self._width_mode == "compact":
                for i, c in enumerate(cols):
                    if c.key == "club" and "club" not in self._col_widths:
                        w = max(c.min_w, int(round(self._ideal_club_width(c) * 0.92)))
                    else:
                        w = max(c.min_w, int(round(c.def_w * 0.88)))
                    self.table.setColumnWidth(i, w)
            else:  # "auto"
                for i, c in enumerate(cols):
                    if c.key == "club" and "club" not in self._col_widths:
                        w = self._ideal_club_width(c)
                    else:
                        w = max(c.min_w, int(self._col_widths.get(c.key, c.def_w)))
                    self.table.setColumnWidth(i, w)
            if self.header.count() > 0:
                self.frozen.setColumnWidth(0, self.table.columnWidth(0))
        finally:
            self._suppress_section_signals = False
        self._sync_overlays()

    def _refit_if_fit_mode(self) -> None:
        if self._width_mode == "fit" and self.model.columns and self.table.viewport().width() >= 240:
            self.apply_column_widths("fit")

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        if self._width_mode == "fit":
            QTimer.singleShot(0, self._refit_if_fit_mode)

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        if self._width_mode == "fit" and self.model.columns:
            self.apply_column_widths("fit")
        else:
            self._sync_overlays()

    def _sync_frozen_columns(self) -> None:
        n = self.model.columnCount()
        show = self.freeze_first and n > 1
        self.frozen.setVisible(show)
        if not show:
            return
        for c in range(n):
            self.frozen.setColumnHidden(c, c != 0)
        self.frozen.setColumnWidth(0, self.table.columnWidth(0))
        self._update_frozen_geometry()

    def _update_frozen_geometry(self) -> None:
        if not self.frozen.isVisible() or self.model.columnCount() == 0:
            return
        fw = self.table.columnWidth(0)
        vh = self.table.viewport().height() + self.header.height() + self.filter_strip.height()
        target = QRect(self.table.frameWidth(), self.table.frameWidth(), fw, vh)
        if self.frozen.geometry() != target:
            self.frozen.setGeometry(target)

    def _sync_overlays(self) -> None:
        self._update_frozen_geometry()
        fw = self.table.frameWidth()
        hdr_h = self.header.height()
        flt_h = self.filter_strip.height()
        vp_w = max(100, self.table.viewport().width())
        hdr_rect = QRect(fw, fw, vp_w, hdr_h)
        if self.header.geometry() != hdr_rect:
            self.header.setGeometry(hdr_rect)
        if self.frozen.isVisible():
            fh_rect = QRect(0, 0, max(0, self.table.columnWidth(0)), hdr_h)
            if self.frozen_header.geometry() != fh_rect:
                self.frozen_header.setGeometry(fh_rect)
        flt_rect = QRect(fw, fw + hdr_h, vp_w, flt_h)
        if self.filter_strip.geometry() != flt_rect:
            self.filter_strip.setGeometry(flt_rect)
            self.filter_strip.raise_()
        self.filter_strip.sync_geometry(self.header, self.freeze_first and self.model.columnCount() > 1)
