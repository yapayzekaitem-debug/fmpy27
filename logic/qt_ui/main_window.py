# language: Python 3.11+, file: logic/qt_ui/main_window.py, target: Native PySide6 MainWindow with rock-solid 3-bar top chrome, background save/query workers, virtualized table, player drawer, CSV export/import, and full feature parity
from __future__ import annotations

import copy
import math
import time
import uuid
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QIcon, QKeySequence, QPixmapCache, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import analyze as core_analyze
import ui as core_ui
from dwrs import familiarity_degree_info
from exporter_io import _read_text_with_fallback
from qt_ui.columns import (
    COL_PRESETS,
    ColDef,
    build_col_catalog,
    col_tooltip_parts,
    format_tooltip_html,
    is_col_hidden_by_privacy,
    is_col_masked_by_privacy,
    nation_display_name,
    parse_height_bound,
    parse_money_bound,
    qf_fields_to_col_filters,
    set_tooltip_theme,
)
from qt_ui.clubs_view import ClubsWorkspace
from qt_ui.dialogs import (
    ClickCheckListWidget,
    ColumnsDialog,
    ConfigsDialog,
    MultiSelectDialog,
    PositionsPitchPopup,
    QuickFiltersDialog,
    ReportBugDialog,
    SetupWizardDialog,
    UpdatesDialog,
    _PITCH_SHORT_TAG,
    format_position_spec_str,
    parse_position_spec_str,
)
from qt_ui.drawer import PlayerDrawer
from qt_ui.settings_dialog import SettingsDialog
from qt_ui.stats_view import PlayerStatsModal, StatisticsWorkspace
from qt_ui.table_model import PlayerTableWidget
from qt_ui.theme import (
    build_qpalette,
    build_qss,
    flag_pixmap,
    hide_tooltip_now,
    install_reactive_tooltip_filter,
    resolve_palette,
)
from setup_helper import resolve_exports_dir, resolve_games_dir
from updater import spawn_restarted_app


# Keep still-running QThreads alive across closeEvent so Qt never aborts with "Destroyed while thread is still running"
_DETACHED_MAIN_WORKERS: set[QThread] = set()


# ─────────────────────────────────────────────────────────────────────
# Background Worker Threads (zero UI freeze on save loads & queries)
# ─────────────────────────────────────────────────────────────────────
class _QueryWorker(QThread):
    queryDone = Signal(int, dict)
    queryFailed = Signal(int, str)

    def __init__(self, req_id: int, state: Any, params: dict[str, Any]) -> None:
        super().__init__()
        self.req_id = req_id
        self.state = state
        self.params = params

    def run(self) -> None:
        params = self.params
        self.params = {}
        try:
            res = self.state.query(params)
            self.queryDone.emit(self.req_id, res)
        except Exception as exc:
            self.queryFailed.emit(self.req_id, str(exc))


class _ChunkWorker(QThread):
    """Lightweight on-demand virtual-scroll chunk fetcher (loads only ~100 visible rows per request)."""

    chunkLoaded = Signal(int, int, list)
    chunkFailed = Signal(int, int)

    def __init__(self, req_id: int, chunk_idx: int, state: Any, params: dict[str, Any]) -> None:
        super().__init__()
        self.req_id = req_id
        self.chunk_idx = chunk_idx
        self.state = state
        self.params = params

    def run(self) -> None:
        params = self.params
        self.params = {}
        try:
            res = self.state.query(params, cancel_existing=False)
            if res.get("cancelled"):
                self.chunkFailed.emit(self.req_id, self.chunk_idx)
            else:
                self.chunkLoaded.emit(self.req_id, self.chunk_idx, list(res.get("rows") or []))
        except Exception:
            self.chunkFailed.emit(self.req_id, self.chunk_idx)


class _SaveLoadWorker(QThread):
    saveLoaded = Signal(dict)
    saveFailed = Signal(str)

    def __init__(self, state: Any, path_str: str) -> None:
        super().__init__()
        self.state = state
        self.path_str = path_str

    def run(self) -> None:
        try:
            if self.path_str:
                self.state.load_save(Path(self.path_str), include_stats=True)
            else:
                self.state.unload_save()
            self.saveLoaded.emit(self.state.status_payload())
        except Exception as exc:
            self.saveFailed.emit(str(exc))


class _DbExportWorker(QThread):
    exportDone = Signal(dict)
    exportFailed = Signal(str)

    def __init__(self, state: Any, dest_path: str) -> None:
        super().__init__()
        self.state = state
        self.dest_path = dest_path

    def run(self) -> None:
        try:
            res = self.state.export_database(Path(self.dest_path))
            self.exportDone.emit(res)
        except Exception as exc:
            self.exportFailed.emit(str(exc))


class _StatsLoadWorker(QThread):
    statsLoaded = Signal(int, dict)
    statsFailed = Signal(int, str)

    def __init__(self, req_id: int, state: Any, season: str | None = None) -> None:
        super().__init__()
        self.req_id = int(req_id)
        self.state = state
        self.season = season

    def run(self) -> None:
        try:
            res = self.state.ensure_advanced_stats(season=self.season)
            self.statsLoaded.emit(self.req_id, res)
        except Exception as exc:
            self.statsFailed.emit(self.req_id, str(exc))


class _ClubsLoadWorker(QThread):
    clubsLoaded = Signal(int, dict)
    clubsFailed = Signal(int, str)

    def __init__(self, req_id: int, state: Any) -> None:
        super().__init__()
        self.req_id = int(req_id)
        self.state = state

    def run(self) -> None:
        try:
            res = self.state.ensure_clubs_data()
            self.clubsLoaded.emit(self.req_id, res)
        except Exception as exc:
            self.clubsFailed.emit(self.req_id, str(exc))


# ─────────────────────────────────────────────────────────────────────
# Import CSV Multi-Select Popup (merge, upload, delete)
# ─────────────────────────────────────────────────────────────────────
class ExportCsvDialog(QDialog):
    def __init__(self, state: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import FM27 In-Game View / Transferable List")
        self.resize(580, 440)
        self.state = state
        self.changed = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        hint = QLabel(
            "Select one or more FM27 in-game view exports (e.g. Interested in Transfer / Loan, Scouting Range, "
            "or custom FM27 database filters exported via BepInEx F8) to filter your loaded save. "
            "Check multiple slices to merge them automatically.",
            self,
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.list_w = ClickCheckListWidget(self)
        self.list_w.setWordWrap(True)
        lay.addWidget(self.list_w, 1)

        row1 = QHBoxLayout()
        b_up = QPushButton("Upload File(s)…", self)
        b_up.setAutoDefault(False)
        b_del = QPushButton("Delete Selected File", self)
        b_del.setProperty("variant", "danger")
        b_del.setAutoDefault(False)
        self.btn_del = b_del
        b_none = QPushButton("None (Full Save)", self)
        b_none.setAutoDefault(False)
        b_up.clicked.connect(self._upload_files)
        b_del.clicked.connect(self._delete_selected)
        b_none.clicked.connect(self._clear_all)
        self.list_w.currentItemChanged.connect(lambda *_: self._sync_delete_btn())
        row1.addWidget(b_up)
        row1.addWidget(b_del)
        row1.addStretch(1)
        row1.addWidget(b_none)
        lay.addLayout(row1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton("Cancel", self)
        b_cancel.setAutoDefault(False)
        b_apply = QPushButton("Apply Selection", self)
        b_apply.setProperty("variant", "primary")
        b_apply.setAutoDefault(True)
        b_apply.setDefault(True)
        b_cancel.clicked.connect(self.reject)
        b_apply.clicked.connect(self._apply_selection)
        foot.addWidget(b_cancel)
        foot.addWidget(b_apply)
        lay.addLayout(foot)

        self._refresh()

    def _sync_delete_btn(self) -> None:
        it = self.list_w.currentItem()
        p = str(it.data(Qt.ItemDataRole.UserRole) or "") if it is not None else ""
        is_csv = bool(p) and Path(p).suffix.lower() == ".csv"
        self.btn_del.setEnabled(is_csv)
        if not p:
            self.btn_del.setToolTip("Select a .csv export file in the list to delete it.")
        elif not is_csv:
            self.btn_del.setToolTip("Only .csv export files can be deleted here (HTML exports are read-only).")
        else:
            self.btn_del.setToolTip(f"Permanently delete '{Path(p).name}'")

    def _refresh(self) -> None:
        payload = self.state.exports_payload()
        active_paths = {str(Path(p).resolve()).lower() for p in (self.state.active_export_paths or [])}
        self.list_w.clear()
        for exp in payload.get("exports", []):
            p = exp["path"]
            kb = max(1, int(exp.get("size", 0)) // 1024)
            it = QListWidgetItem(f"{exp['name']}  ({kb:,} KB)")
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            checked = str(Path(p).resolve()).lower() in active_paths
            it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.list_w.addItem(it)
        if self.list_w.count() == 0:
            empty_it = QListWidgetItem(
                "No FM27 in-game view exports found yet.\n"
                "Run Setup → Tab 2 (BepInEx Auto-Setup), press F8 in FM27, or click Upload File(s)…"
            )
            empty_it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list_w.addItem(empty_it)
        self._sync_delete_btn()

    def _upload_files(self) -> None:
        cfg = self.state.config if hasattr(self.state, "config") and isinstance(self.state.config, dict) else {}
        exp_dir = resolve_exports_dir(cfg)
        start_dir = str(exp_dir if exp_dir.is_dir() else Path.home())
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Upload FM27 Export CSV / HTML",
            start_dir,
            "FM Exports (*.csv *.html *.htm);;All Files (*)",
        )
        if not paths:
            return
        try:
            items = [(Path(p).name, _read_text_with_fallback(Path(p))) for p in paths]
            self.state.set_export_uploads(items)
            self.changed = True
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, "Upload Failed", str(exc))

    def _delete_selected(self) -> None:
        it = self.list_w.currentItem()
        if it is None:
            return
        p = str(it.data(Qt.ItemDataRole.UserRole) or "")
        if not p:
            return
        if QMessageBox.question(self, "Delete Export CSV", f"Permanently delete '{Path(p).name}'?") != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.state.delete_export_csv(p)
            if res.get("active_changed"):
                self.changed = True
            self._refresh()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))

    def _clear_all(self) -> None:
        self.state.set_export_paths([])
        self.changed = True
        self.accept()

    def _apply_selection(self) -> None:
        chosen: list[str] = []
        for i in range(self.list_w.count()):
            it = self.list_w.item(i)
            p = str(it.data(Qt.ItemDataRole.UserRole) or "")
            if p and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable) and it.checkState() == Qt.CheckState.Checked:
                chosen.append(p)
        try:
            self.state.set_export_paths(chosen)
            self.changed = True
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))


# ─────────────────────────────────────────────────────────────────────
# Dimmed Loading Overlay
# ─────────────────────────────────────────────────────────────────────
class LoadingOverlay(QFrame):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setStyleSheet("LoadingOverlay { background-color: rgba(4, 6, 8, 185); }")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame(self)
        card.setObjectName("Card")
        card.setFixedWidth(360)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.setSpacing(6)
        self.title_lbl = QLabel("Loading save file…", card)
        self.title_lbl.setObjectName("CardTitle")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_lbl = QLabel("Reading player database and club records.", card)
        self.sub_lbl.setObjectName("MutedLabel")
        self.sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_lbl.setWordWrap(True)
        cl.addWidget(self.title_lbl)
        cl.addWidget(self.sub_lbl)
        lay.addWidget(card)
        self.hide()

    def show_message(self, title: str, subtitle: str = "") -> None:
        self.title_lbl.setText(title)
        self.sub_lbl.setText(subtitle)
        if self.parentWidget():
            self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()


class _UpdateNoticeBanner(QFrame):
    """Small, non-intrusive, closeable startup update notification that auto-hides after 10 seconds."""

    openRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpdateNoticeBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 7, 8, 7)
        lay.setSpacing(8)

        self.dot_lbl = QLabel("●", self)
        self.msg_lbl = QLabel("", self)
        self.msg_lbl.setTextFormat(Qt.TextFormat.PlainText)

        self.btn_open = QPushButton("View", self)
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.clicked.connect(self._on_open)

        self.btn_close = QPushButton("✕", self)
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setToolTip("Dismiss notification")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.dismiss)

        lay.addWidget(self.dot_lbl)
        lay.addWidget(self.msg_lbl)
        lay.addWidget(self.btn_open)
        lay.addWidget(self.btn_close)

        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(10_000)
        self._auto_timer.timeout.connect(self.dismiss)
        self.hide()

    def apply_palette(self, pal: dict[str, Any]) -> None:
        is_light = pal.get("key") == "daylight"
        bg = "#fffbeb" if is_light else "#141a24"
        fg = "#1e293b" if is_light else "#f8fafc"
        border = "#d97706" if is_light else "#f59e0b"
        dot = "#d97706" if is_light else "#fbbf24"
        open_bg = "#f59e0b" if is_light else "rgba(245, 158, 11, 0.22)"
        open_fg = "#ffffff" if is_light else "#fde68a"
        close_fg = "#64748b" if is_light else "#94a3b8"
        self.setStyleSheet(
            f"QFrame#UpdateNoticeBanner {{ background-color: {bg}; border: 1.5px solid {border}; border-radius: 8px; }}"
        )
        self.dot_lbl.setStyleSheet(f"color: {dot}; font-weight: 900; border: none; background: transparent;")
        self.msg_lbl.setStyleSheet(f"color: {fg}; font-weight: 600; border: none; background: transparent;")
        self.btn_open.setStyleSheet(
            f"QPushButton {{ background-color: {open_bg}; color: {open_fg}; border: 1px solid {border}; "
            f"border-radius: 5px; padding: 2px 9px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {border}; color: #111827; }}"
        )
        self.btn_close.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {close_fg}; border: none; font-weight: 700; padding: 0; }}"
            f"QPushButton:hover {{ color: {fg}; }}"
        )

    def show_notice(self, message: str, *, anchor_top: int = 44) -> None:
        self._anchor_top = anchor_top
        self.msg_lbl.setText(message)
        self.adjustSize()
        self.reposition()
        self.raise_()
        self.show()
        self._auto_timer.start()

    def reposition(self) -> None:
        pw = self.parentWidget()
        if pw is None:
            return
        self.adjustSize()
        x = max(12, pw.width() - self.width() - 16)
        y = max(8, getattr(self, "_anchor_top", 44))
        self.move(x, y)

    def _on_open(self) -> None:
        self.dismiss()
        self.openRequested.emit()

    def dismiss(self) -> None:
        self._auto_timer.stop()
        self.hide()


# ─────────────────────────────────────────────────────────────────────
# MainWindow
# ─────────────────────────────────────────────────────────────────────
class ScoutMainWindow(QMainWindow):
    _exportsChangedSignal = Signal()
    _updatesChangedSignal = Signal(object)
    _facepackReadySignal = Signal()

    def __init__(self, state: Any, app: QApplication) -> None:
        super().__init__()
        self.state = state
        self.app = app
        install_reactive_tooltip_filter(app)
        self._facepackReadySignal.connect(self._on_facepack_index_ready, Qt.ConnectionType.QueuedConnection)
        self._drawer_open_gen: int = 0
        self.setWindowTitle("FMPY27")
        self.resize(1420, 860)
        self.setMinimumSize(920, 580)

        self._client_id = str(uuid.uuid4())
        self._view_rev = 0
        self._closing: bool = False
        self._query_req_id = 0
        self._query_worker: _QueryWorker | None = None
        self._chunk_worker: _ChunkWorker | None = None
        self._chunk_queue: list[int] = []
        self._chunk_size: int = 100
        self._active_query_base: dict[str, Any] | None = None
        self._pending_query_params: dict[int, dict[str, Any]] = {}
        self._last_query_ms: float = 0.0
        self._reset_scroll_on_done: bool = True
        self._save_worker: _SaveLoadWorker | None = None
        self._export_worker: _DbExportWorker | None = None
        self._stats_worker: _StatsLoadWorker | None = None
        self._stats_req_id: int = 0
        self._stats_buffers_cleared: bool = False
        self._stats_modal_open: bool = False
        self._clubs_worker: _ClubsLoadWorker | None = None
        self._clubs_req_id: int = 0
        self._clubs_dataset: dict[str, Any] | None = None
        self._clubs_buffers_cleared: bool = False
        self._overlay_owner: str = ""
        self._adv_stats_dataset: dict[str, Any] | None = None
        self._pending_stats_modal_uid: int | None = None
        self._active_tab: str = "players"  # "players" | "statistics" | "shortlist"
        self._shortlist_uids: set[int] = set(int(x) for x in (self.state.shortlist_uids() if hasattr(self.state, "shortlist_uids") else []))
        self._old_workers: list[QThread] = []

        self.status: dict[str, Any] = self.state.status_payload(include_auto=True)
        self.all_cols: list[ColDef] = []
        self.col_by_key: dict[str, ColDef] = {}
        self._rebuild_col_catalog()

        # View & query state (supports both Qt keys and legacy v2 profile keys like MAIN.json!)
        av = copy.deepcopy(self.status.get("active_view") or {})
        cfg = self.status.get("config", {})
        self.visible_keys: list[str] = list(COL_PRESETS["default"])
        self.col_widths: dict[str, int] = {}
        self.width_mode: str = "fit"
        self.freeze_first: bool = True
        default_simp = str(cfg.get("dwrs", {}).get("rating_mode", "strict")) in ("strict", "positional_blank")
        self.simplify_roles: bool = default_simp
        self.currency: str = str(cfg.get("currency") or "EUR")
        self.zoom_pct: int = 100
        self.main_scroll_speed: int = 100
        self.drawer_scroll_speed: int = 100
        self.total_matched: int = 0

        self.scope: str = "my_club" if self.status.get("save") else "all"
        self._search_text: str = ""
        self.selected_positions: list[str] = []
        self.selected_position_mins: dict[str, int] = {}
        self.target_roles: list[str] = []
        self.sort_bys: list[str] = ["proj_ca"]
        self.sort_dirs: dict[str, str] = {"proj_ca": "desc"}
        self.col_filters: dict[str, Any] = {}
        self.adv_filters: dict[str, Any] = {"gender_mode": "exclude_women"}
        self.qf_fields: dict[str, str] = {}
        self._apply_view_dict(av)
        self.pinned: bool = False
        self.drawer_raw_mode: bool = True
        self._active_drawer_uid: int | None = None
        self._last_exp_ver: int = int(self.status.get("exp_ver", 0))
        self._palette: dict[str, Any] = resolve_palette(cfg.get("ui"))

        self._build_ui()
        self._apply_theme_and_zoom()
        self._sync_club_colors_to_views()
        self._sync_header_and_controls()
        self._refresh_table_structure()

        # Debounce timers
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(240)
        self._search_timer.timeout.connect(lambda: self._run_query(reset_page=True))

        self._view_save_timer = QTimer(self)
        self._view_save_timer.setSingleShot(True)
        self._view_save_timer.setInterval(450)
        self._view_save_timer.timeout.connect(self._persist_view_state)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(2100)
        self._toast_timer.timeout.connect(self._on_toast_timeout)

        # One-shot idle RAM trimmer (fires ONCE 2.5s after activity settles — zero periodic timers, 0% idle CPU!)
        self._mem_trim_timer = QTimer(self)
        self._mem_trim_timer.setSingleShot(True)
        self._mem_trim_timer.setInterval(1_500)
        self._mem_trim_timer.timeout.connect(self._perform_idle_mem_trim)

        # One-shot settled background/minimize trimmer (2-stage settle after minimize/focus-loss, then stops — 0% idle CPU!)
        self._bg_trim_stage: int = 0
        self._bg_trim_timer = QTimer(self)
        self._bg_trim_timer.setSingleShot(True)
        self._bg_trim_timer.timeout.connect(self._on_bg_trim_timeout)
        app_inst = QApplication.instance()
        if isinstance(app_inst, QGuiApplication):
            app_inst.applicationStateChanged.connect(self._on_app_state_changed)

        # Event-driven export watcher (0.0% idle CPU — wakes ONLY when Windows kernel reports a file change!)
        self._exportsChangedSignal.connect(self._on_exports_fs_changed)
        if hasattr(self.state, "set_on_exports_changed"):
            self.state.set_on_exports_changed(self._exportsChangedSignal.emit)

        # Event-driven once-per-launch update status hook (zero polling timers, 0% idle CPU!)
        self._startup_update_notified = False
        self._prompted_for_exporter_update = False
        self._updates_dialog: UpdatesDialog | None = None
        self._last_update_snap: dict[str, Any] = {}
        self._updatesChangedSignal.connect(self._on_updates_status_changed)
        if hasattr(self.state, "set_on_updates_changed"):
            self.state.set_on_updates_changed(self._updatesChangedSignal.emit)
        # Catch the case where startup update check already finished before MainWindow finished init
        QTimer.singleShot(0, self._check_initial_update_status)

        # Shortcuts
        QShortcut(QKeySequence("Ctrl++"), self, activated=lambda: self._set_zoom(self.zoom_pct + 10))
        QShortcut(QKeySequence("Ctrl+="), self, activated=lambda: self._set_zoom(self.zoom_pct + 10))
        QShortcut(QKeySequence("Ctrl+-"), self, activated=lambda: self._set_zoom(self.zoom_pct - 10))
        QShortcut(QKeySequence("Ctrl+0"), self, activated=lambda: self._set_zoom(100))
        QShortcut(QKeySequence("F5"), self, activated=self._on_refresh_shortcut)
        QShortcut(QKeySequence("Escape"), self, activated=self._close_drawer)

        # Trigger initial query (or prompt Setup Wizard on very first run if uninitialized & no save)
        QTimer.singleShot(50, self._startup_kickoff)

    def _rebuild_col_catalog(self) -> None:
        self.all_cols, self.col_by_key = build_col_catalog(self.status.get("roles", []))

    def _apply_view_dict(self, av: dict[str, Any], *, reset_missing: bool = False) -> None:
        """Apply a saved view or profile dict (supports both Qt keys and legacy v2 profile keys like MAIN.json)."""
        if not isinstance(av, dict) or (not av and not reset_missing):
            return
        if reset_missing:
            cfg = self.status.get("config", {})
            self.visible_keys = list(COL_PRESETS["default"])
            self.col_widths = {}
            self.width_mode = "fit"
            self.freeze_first = True
            self.simplify_roles = str(cfg.get("dwrs", {}).get("rating_mode", "strict")) in ("strict", "positional_blank")
            self.currency = str(cfg.get("currency") or "EUR")
            self.zoom_pct = 100
            self.main_scroll_speed = 100
            self.drawer_scroll_speed = 100
            self.scope = "my_club" if self.status.get("save") else "all"
            self.sort_bys = ["proj_ca"]
            self.sort_dirs = {"proj_ca": "desc"}
            self.target_roles = []
            self._set_position_mins({})
            self.col_filters = {}
            self.adv_filters = {"gender_mode": "exclude_women"}
            self.qf_fields = {}
            self._search_text = ""
        if isinstance(av.get("visible"), list) and av["visible"]:
            vis = [k for k in av["visible"] if k in self.col_by_key]
            if vis:
                self.visible_keys = vis
        raw_widths = av.get("col_widths") if isinstance(av.get("col_widths"), dict) else av.get("widths")
        if isinstance(raw_widths, dict):
            cw_clean: dict[str, int] = {}
            for k, v in raw_widths.items():
                if isinstance(v, bool):
                    continue
                sv = str(v).strip()
                if sv.isascii() and sv.isdigit():
                    cw_clean[str(k)] = int(sv)
            self.col_widths = cw_clean
        wm = av.get("width_mode") or av.get("fitMode")
        if wm in ("fit", "compact", "auto"):
            self.width_mode = str(wm)
        if "freeze_first" in av:
            self.freeze_first = bool(av["freeze_first"])
        elif "freeze" in av:
            self.freeze_first = bool(av["freeze"])
        if "simplify_roles" in av:
            self.simplify_roles = bool(av["simplify_roles"])
        if av.get("currency"):
            self.currency = str(av["currency"])
        if av.get("zoom") is not None and not isinstance(av.get("zoom"), bool):
            try:
                self.zoom_pct = max(50, min(200, int(av["zoom"])))
            except (TypeError, ValueError):
                pass
        if av.get("main_scroll_speed") is not None:
            try:
                self.main_scroll_speed = max(25, min(400, int(av["main_scroll_speed"])))
            except (TypeError, ValueError):
                pass
        if av.get("drawer_scroll_speed") is not None:
            try:
                self.drawer_scroll_speed = max(25, min(400, int(av["drawer_scroll_speed"])))
            except (TypeError, ValueError):
                pass
        raw_sorts = av.get("sort_bys") or av.get("sortKeys")
        if isinstance(raw_sorts, list) and raw_sorts:
            self.sort_bys = [str(s) for s in raw_sorts if str(s).strip()]
        elif av.get("sortKey"):
            self.sort_bys = [str(av["sortKey"])]
        raw_dirs = av.get("sort_dirs") if isinstance(av.get("sort_dirs"), dict) else av.get("sortDirs")
        if isinstance(raw_dirs, dict) and raw_dirs:
            self.sort_dirs = {str(k): str(v) for k, v in raw_dirs.items()}
        elif av.get("sortDir") and self.sort_bys:
            self.sort_dirs = {self.sort_bys[0]: str(av["sortDir"])}
        if isinstance(av.get("col_filters"), dict):
            self.col_filters = copy.deepcopy(av["col_filters"])
        if isinstance(av.get("adv_filters"), dict):
            merged_adv = {"gender_mode": "exclude_women"}
            merged_adv.update(copy.deepcopy(av["adv_filters"]))
            self.adv_filters = merged_adv
        if isinstance(av.get("qf_fields"), dict):
            self.qf_fields = {str(k): str(v) for k, v in av["qf_fields"].items() if str(v).strip()}
        if "search" in av:
            self._search_text = str(av.get("search") or "").strip()
        qobj = av.get("query")
        raw_target_roles = av.get("target_roles") if isinstance(av.get("target_roles"), list) else None
        if isinstance(qobj, dict):
            sc = qobj.get("scope")
            if sc in ("my_club", "all"):
                self.scope = str(sc)
            if "pos" in qobj:
                pos_raw = str(qobj.get("pos") or "").strip()
                parsed = parse_position_spec_str(pos_raw, default_min=self._min_position_rating()) if pos_raw else {}
                self._set_position_mins(parsed)
            if "search" in qobj:
                self._search_text = str(qobj.get("search") or "").strip()
            if raw_target_roles is None and isinstance(qobj.get("roles"), list):
                raw_target_roles = qobj["roles"]
        if isinstance(raw_target_roles, list):
            self.target_roles = [str(r) for r in raw_target_roles if f"role:{r}" in self.col_by_key]
            for rid in self.target_roles:
                rk = f"role:{rid}"
                if rk not in self.visible_keys:
                    self.visible_keys.append(rk)

    def _min_position_rating(self) -> int:
        try:
            return max(1, min(20, int(self.status.get("config", {}).get("dwrs", {}).get("min_position_rating", 15))))
        except (TypeError, ValueError):
            return 15

    def _set_position_mins(self, pos_mins: dict[str, int]) -> None:
        self.selected_position_mins = {str(k): max(1, min(20, int(v))) for k, v in (pos_mins or {}).items()}
        self.selected_positions = list(self.selected_position_mins.keys())

    def _pos_spec_str(self) -> str:
        if self.selected_position_mins:
            return format_position_spec_str(self.selected_position_mins)
        return ",".join(self.selected_positions)

    def _filter_strip_pos_labels(self) -> list[str]:
        if self.selected_position_mins:
            return [f"{_PITCH_SHORT_TAG.get(k, k)} {v}+" for k, v in self.selected_position_mins.items()]
        return list(self.selected_positions)

    def _is_backgrounded(self) -> bool:
        if self.isMinimized() or not self.isVisible():
            return True
        app = QApplication.instance()
        if isinstance(app, QGuiApplication):
            if app.applicationState() != Qt.ApplicationState.ApplicationActive:
                return True
            if isinstance(app, QApplication) and app.activeWindow() is not None:
                return False
        return not self.isActiveWindow()

    def _flush_pending_bg_timers(self) -> None:
        if hasattr(self, "_view_save_timer") and self._view_save_timer.isActive():
            self._view_save_timer.stop()
            self._persist_view_state()
        if self.isMinimized() and hasattr(self, "_toast_timer") and self._toast_timer.isActive():
            self._toast_timer.stop()
            self.toast_lbl.hide()

    def _cancel_bg_trim(self) -> None:
        self._bg_trim_stage = 0
        if hasattr(self, "_bg_trim_timer"):
            self._bg_trim_timer.stop()

    def _schedule_bg_trim(self, *, minimized: bool = False, stage: int = 1) -> None:
        if not hasattr(self, "_bg_trim_timer"):
            return
        if hasattr(self, "_mem_trim_timer"):
            self._mem_trim_timer.stop()
        self._bg_trim_stage = stage
        if minimized:
            delay_ms = 350 if stage == 1 else 1_400
        else:
            delay_ms = 900 if stage == 1 else 1_800
            if stage == 1 and hasattr(self, "_toast_timer") and self._toast_timer.isActive():
                rem = self._toast_timer.remainingTime()
                if rem > 0:
                    delay_ms = max(delay_ms, rem + 250)
        self._bg_trim_timer.start(delay_ms)

    def _on_bg_trim_timeout(self) -> None:
        if not self._is_backgrounded():
            self._bg_trim_stage = 0
            return
        self._flush_pending_bg_timers()
        is_min = self.isMinimized() or not self.isVisible()
        self._perform_idle_mem_trim(drop_role_cache=is_min, release_workers=True)
        if self._bg_trim_stage == 1 and self._is_backgrounded():
            self._schedule_bg_trim(minimized=is_min, stage=2)
        else:
            self._bg_trim_stage = 0

    def _show_overlay(self, owner: str, title: str, subtitle: str) -> None:
        self._overlay_owner = owner
        self.overlay.show_message(title, subtitle)

    def _hide_overlay_if(self, owner: str) -> None:
        if not self._overlay_owner or self._overlay_owner == owner:
            self._overlay_owner = ""
            self.overlay.hide()

    def _on_refresh_shortcut(self) -> None:
        if self._closing or self.overlay.isVisible():
            return
        if self._active_tab == "statistics":
            if self.status.get("save"):
                if self._stats_worker is not None and self._stats_worker.isRunning():
                    return
                if self._adv_stats_dataset and self._adv_stats_dataset.get("ready"):
                    self._stats_buffers_cleared = False
                    self.stats_workspace.set_dataset(self._adv_stats_dataset)
                else:
                    self._ensure_stats_loaded_async()
            return
        if self._active_tab == "clubs":
            if self.status.get("save"):
                if self._clubs_dataset and self._clubs_dataset.get("ready"):
                    self._clubs_buffers_cleared = False
                    self.clubs_workspace.set_dataset(self._clubs_dataset)
                else:
                    self._ensure_clubs_loaded_async()
            return
        self._run_query(reset_page=False)

    def _maybe_restore_stats_workspace(self) -> None:
        if self._closing or not self.status.get("save"):
            return
        if self._active_tab == "statistics" and hasattr(self, "stats_workspace") and self._stats_buffers_cleared:
            self._stats_buffers_cleared = False
            if self._stats_worker is not None and self._stats_worker.isRunning():
                self.stats_workspace.show_loading(
                    "Loading FM27 Match Statistics…",
                    "Finishing the active season statistics request…",
                )
            elif self._adv_stats_dataset is None or not self._adv_stats_dataset.get("ready"):
                self._ensure_stats_loaded_async()
            else:
                self.stats_workspace.set_dataset(self._adv_stats_dataset)
        elif self._active_tab == "clubs" and hasattr(self, "clubs_workspace") and self._clubs_buffers_cleared:
            self._clubs_buffers_cleared = False
            if self._clubs_dataset is None or not self._clubs_dataset.get("ready"):
                self._ensure_clubs_loaded_async()
            else:
                self.clubs_workspace.set_dataset(self._clubs_dataset)

    def _on_app_state_changed(self, state: Qt.ApplicationState) -> None:
        if state == Qt.ApplicationState.ApplicationActive:
            self._cancel_bg_trim()
            if not self.isMinimized():
                self._maybe_restore_stats_workspace()
            self._schedule_mem_trim()
        else:
            self._flush_pending_bg_timers()
            self._schedule_bg_trim(minimized=self.isMinimized(), stage=1)

    def _on_toast_timeout(self) -> None:
        self.toast_lbl.hide()
        if self._is_backgrounded():
            self._schedule_bg_trim(minimized=self.isMinimized(), stage=2)

    def _schedule_mem_trim(self) -> None:
        if self._is_backgrounded():
            self._schedule_bg_trim(minimized=self.isMinimized(), stage=2)
            return
        if hasattr(self, "_mem_trim_timer"):
            self._mem_trim_timer.start()

    def _perform_idle_mem_trim(self, *, drop_role_cache: bool = False, release_workers: bool = True) -> None:
        try:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QPixmapCache.clear()
            if drop_role_cache:
                try:
                    from qt_ui.theme import clear_pixmap_caches
                    clear_pixmap_caches()
                except Exception:
                    pass
                if (self.isMinimized() or not self.isVisible()) and hasattr(self, "stats_workspace"):
                    self.stats_workspace.clear_view_buffers()
                    self._stats_buffers_cleared = True
                    self._adv_stats_dataset = None
                if (self.isMinimized() or not self.isVisible()) and hasattr(self, "clubs_workspace"):
                    self.clubs_workspace.clear_view_buffers()
                    self._clubs_buffers_cleared = True
                    self._clubs_dataset = None
            drop_stats = bool(
                not self._stats_modal_open
                and (drop_role_cache or getattr(self, "_active_tab", "players") != "statistics")
            )
            drop_clubs = bool(drop_role_cache or getattr(self, "_active_tab", "players") != "clubs")
            if hasattr(self.state, "trim_memory"):
                self.state.trim_memory(
                    drop_role_cache=drop_role_cache,
                    release_workers=release_workers,
                    drop_stats_cache=drop_stats,
                    drop_clubs_cache=drop_clubs,
                )
        except Exception:
            pass

    def _privacy(self) -> dict[str, Any]:
        return dict(self.status.get("config", {}).get("privacy") or {})

    def _eur_rate(self) -> float:
        return float(self.status.get("config", {}).get("eur_per_gbp") or core_analyze.EUR_PER_GBP)

    def _height_unit(self) -> str:
        hu = str((self.status.get("config", {}).get("ui") or {}).get("height_unit") or "cm").lower()
        return "ft" if hu == "ft" else "cm"

    def _effective_columns(self) -> list[ColDef]:
        priv = self._privacy()
        keys = [k for k in self.visible_keys if k in self.col_by_key and not is_col_hidden_by_privacy(k, priv)]
        # Append any newly selected Target Role columns to the far right (keep existing column positions untouched)
        for rid in self.target_roles:
            rk = f"role:{rid}"
            if rk in self.col_by_key and rk not in keys:
                keys.append(rk)
        if not keys:
            keys = ["name"]
        return [self.col_by_key[k] for k in keys]

    # ── UI Construction (Compact, Non-Wrapping 3-Bar Layout) ─────────
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ═══ BAR 1: HeaderBar ═══
        bar1 = QFrame(central)
        bar1.setObjectName("HeaderBar")
        self._header_bar = bar1
        l1 = QHBoxLayout(bar1)
        l1.setContentsMargins(12, 6, 12, 6)
        l1.setSpacing(7)

        brand = QLabel("FMPY27", bar1)
        brand.setObjectName("BrandTitle")
        brand.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

        self.lbl_save_pill = QLabel("No save loaded", bar1)
        self.lbl_save_pill.setObjectName("Pill")
        self.lbl_save_pill.setMinimumWidth(90)
        self.lbl_save_pill.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self.lbl_profile_pill = QLabel("", bar1)
        self.lbl_profile_pill.setObjectName("PillOk")
        self.lbl_profile_pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self.btn_pin = QPushButton("Pin", bar1)
        self.btn_pin.setCheckable(True)
        self.btn_pin.setToolTip("Keep FMPY27 floating above FM27")
        self.btn_setup = QPushButton("Setup", bar1)
        self.btn_updates = QPushButton("Updates", bar1)
        self.btn_report_bug = QPushButton("Report Bug", bar1)
        self.btn_report_bug.setToolTip("Report a bug or issue directly from FMPY27")
        self.btn_configs = QPushButton("Configs", bar1)
        self.btn_settings = QPushButton("Settings && Formulas", bar1)
        self.btn_export_csv = QPushButton("Export CSV", bar1)
        self.btn_export_csv.setProperty("variant", "primary")
        self.btn_export_all = QPushButton("CSV (79)", bar1)
        self.btn_quit = QPushButton("Quit", bar1)
        self.btn_quit.setProperty("variant", "danger")

        for b in (self.btn_pin, self.btn_setup, self.btn_updates, self.btn_report_bug, self.btn_configs, self.btn_settings, self.btn_export_csv, self.btn_export_all, self.btn_quit):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self.btn_pin.toggled.connect(self._toggle_pin)
        self.btn_setup.clicked.connect(self._open_setup)
        self.btn_updates.clicked.connect(self._open_updates)
        self.btn_report_bug.clicked.connect(self._open_report_bug)
        self.btn_configs.clicked.connect(self._open_configs)
        self.btn_settings.clicked.connect(self._open_settings)
        self.btn_export_csv.clicked.connect(lambda: self._export_csv(all_roles=False))
        self.btn_export_all.clicked.connect(lambda: self._export_csv(all_roles=True))
        self.btn_quit.clicked.connect(self.close)

        l1.addWidget(brand)
        l1.addWidget(self.lbl_save_pill, 1)
        l1.addWidget(self.lbl_profile_pill)
        l1.addWidget(self.btn_pin)
        l1.addWidget(self.btn_setup)
        l1.addWidget(self.btn_updates)
        l1.addWidget(self.btn_report_bug)
        l1.addWidget(self.btn_configs)
        l1.addWidget(self.btn_settings)
        l1.addWidget(self.btn_export_csv)
        l1.addWidget(self.btn_export_all)
        l1.addWidget(self.btn_quit)
        root.addWidget(bar1)

        # ═══ BAR 2: ToolBar (Save, Reload, Import CSV, Currency, Columns, Widths, Zoom) ═══
        bar2 = QFrame(central)
        bar2.setObjectName("ToolBar")
        l2 = QHBoxLayout(bar2)
        l2.setContentsMargins(10, 4, 10, 4)
        l2.setSpacing(5)

        self.cb_save = QComboBox(bar2)
        self.cb_save.setMinimumWidth(145)
        self.cb_save.setMaximumWidth(230)
        self.cb_save.setToolTip("Active FM27 save file")
        self.cb_save.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_save.activated.connect(self._on_save_combo_activated)

        self.btn_browse_save = QPushButton("Browse…", bar2)
        self.btn_browse_save.setToolTip("Browse for a .fm save file or previously exported .db database")
        self.btn_browse_save.clicked.connect(self._browse_save_file)

        self.btn_export_db = QPushButton("Export DB…", bar2)
        self.btn_export_db.setToolTip("Export the loaded in-memory database to a custom .db file (supports multiple exports)")
        self.btn_export_db.clicked.connect(self._export_save_db)
        self.btn_export_db.setEnabled(False)

        self.btn_reload = QPushButton("Reload", bar2)
        self.btn_reload.setToolTip("Reload current FM27 save from disk")
        self.btn_reload.clicked.connect(self._reload_current_save)

        self.btn_import_csv = QPushButton("In-Game View: Full Save ▾", bar2)
        self.btn_import_csv.setToolTip(
            format_tooltip_html(
                "Import FM27 In-Game View / Transferable List (Currently: Full Save)",
                "Filter this save down to the exact players shown in FM27's in-game database "
                "(e.g. Interested in Transfer, Interested in Loan, Transfer Listed, Scouting Range, or custom FM search filters).\n\n"
                "Why you need this:\n"
                "• FM27 calculates transfer/loan interest and in-game database filters live in the game UI — they are NOT stored in .fm save files.\n"
                "• Without an imported in-game view, FMPY27 shows every player in the save instead of players realistically willing to join your club.\n\n"
                "How to use:\n"
                "1. Install BepInEx via Setup → Tab 2 (1-Click Auto-Setup).\n"
                "2. In FM27's Player Database, apply your in-game filters (e.g. Interested in Transfer / Loan), select the 1-column Unique ID view, and press F8.\n"
                "3. Click here to pick one or multiple exported slices (multiple slices merge automatically).",
            )
        )
        self.btn_import_csv.clicked.connect(self._open_import_csv)

        self.cb_currency = QComboBox(bar2)
        self.cb_currency.setMinimumWidth(118)
        self.cb_currency.setMaximumWidth(155)
        self.cb_currency.setToolTip("Display currency for Value & Wages")
        for cur in self.status.get("currencies", core_analyze.currency_catalog()):
            self.cb_currency.addItem(f"{cur['symbol'].strip()} {cur['code']} - {cur['name']}", cur["code"])
        self.cb_currency.currentIndexChanged.connect(self._on_currency_changed)

        self.btn_columns = QPushButton("Columns", bar2)
        self.btn_columns.clicked.connect(self._open_columns)

        self.btn_fit = QPushButton("Fit", bar2)
        self.btn_compact = QPushButton("Cmp", bar2)
        self.btn_compact.setToolTip("Compact column widths")
        self.btn_auto = QPushButton("Auto", bar2)
        for b, mode in ((self.btn_fit, "fit"), (self.btn_compact, "compact"), (self.btn_auto, "auto")):
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, m=mode: self._set_width_mode(m))

        self.btn_freeze = QPushButton("Freeze", bar2)
        self.btn_freeze.setCheckable(True)
        self.btn_freeze.setChecked(self.freeze_first)
        self.btn_freeze.toggled.connect(self._toggle_freeze)

        self.btn_reset_w = QPushButton("↺W", bar2)
        self.btn_reset_w.setToolTip("Reset custom column widths")
        self.btn_reset_w.clicked.connect(self._reset_col_widths)

        lbl_z = QLabel("Zoom", bar2)
        lbl_z.setObjectName("MutedLabel")
        self.sl_zoom = QSlider(Qt.Orientation.Horizontal, bar2)
        self.sl_zoom.setRange(70, 160)
        self.sl_zoom.setFixedWidth(58)
        self.sl_zoom.setValue(max(70, min(160, self.zoom_pct)))
        self.sl_zoom.valueChanged.connect(self._on_zoom_slider)

        self.sp_zoom = QSpinBox(bar2)
        self.sp_zoom.setRange(50, 200)
        self.sp_zoom.setSingleStep(5)
        self.sp_zoom.setSuffix("%")
        self.sp_zoom.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_zoom.setFixedWidth(68)
        self.sp_zoom.setValue(self.zoom_pct)
        self.sp_zoom.valueChanged.connect(self._on_zoom_spin)

        l2.addWidget(self.cb_save, 1)
        l2.addWidget(self.btn_browse_save)
        l2.addWidget(self.btn_export_db)
        l2.addWidget(self.btn_reload)
        l2.addWidget(self.btn_import_csv)
        l2.addWidget(self.cb_currency)
        l2.addWidget(self.btn_columns)
        l2.addWidget(self.btn_fit)
        l2.addWidget(self.btn_compact)
        l2.addWidget(self.btn_auto)
        l2.addWidget(self.btn_freeze)
        l2.addWidget(self.btn_reset_w)
        l2.addStretch(1)
        l2.addWidget(lbl_z)
        l2.addWidget(self.sl_zoom)
        l2.addWidget(self.sp_zoom)
        root.addWidget(bar2)

        # ═══ VIEW NAVIGATION BAR: Players | Statistics | Clubs | ★ Shortlist (N) ═══
        self.nav_bar = QFrame(central)
        self.nav_bar.setObjectName("ToolBar")
        lnav = QHBoxLayout(self.nav_bar)
        lnav.setContentsMargins(12, 4, 12, 4)
        lnav.setSpacing(6)

        self.btn_tab_players = QPushButton("Players", self.nav_bar)
        self.btn_tab_players.setCheckable(True)
        self.btn_tab_players.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_players.setToolTip("Main scouting player table")
        self.btn_tab_players.clicked.connect(lambda: self._switch_tab("players"))

        self.btn_tab_stats = QPushButton("Statistics", self.nav_bar)
        self.btn_tab_stats.setCheckable(True)
        self.btn_tab_stats.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_stats.setToolTip("Season statistics table (Heatmap & Percentiles), Scatter Plot & Player Radar")
        self.btn_tab_stats.clicked.connect(lambda: self._switch_tab("statistics"))

        self.btn_tab_clubs = QPushButton("Clubs", self.nav_bar)
        self.btn_tab_clubs.setCheckable(True)
        self.btn_tab_clubs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_clubs.setToolTip("Clubs overview: valuations, wage bills, managers, leagues, nations & squad quality")
        self.btn_tab_clubs.clicked.connect(lambda: self._switch_tab("clubs"))

        self.btn_tab_shortlist = QPushButton("★ Shortlist", self.nav_bar)
        self.btn_tab_shortlist.setCheckable(True)
        self.btn_tab_shortlist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_shortlist.setToolTip("View shortlisted players (Ctrl+click any player row to add/remove)")
        self.btn_tab_shortlist.clicked.connect(lambda: self._switch_tab("shortlist"))

        self.btn_export_shortlist = QPushButton("Export Shortlist…", self.nav_bar)
        self.btn_export_shortlist.setProperty("variant", "primary")
        self.btn_export_shortlist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_shortlist.setToolTip("Export shortlisted players to FMPY27/exports/shortlists/ (CSV or JSON)")
        self.btn_export_shortlist.clicked.connect(self._export_shortlist)
        self.btn_export_shortlist.hide()

        self.btn_import_shortlist = QPushButton("Import Shortlist…", self.nav_bar)
        self.btn_import_shortlist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import_shortlist.setToolTip(
            "You can import your BepInEx export CSVs (or saved .json / .csv / .html shortlists) to import players into your Shortlist"
        )
        self.btn_import_shortlist.clicked.connect(self._import_shortlist)
        self.btn_import_shortlist.hide()

        self.btn_clear_shortlist = QPushButton("Clear Shortlist", self.nav_bar)
        self.btn_clear_shortlist.setProperty("variant", "danger")
        self.btn_clear_shortlist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_shortlist.setToolTip("Remove all players from this save's Shortlist")
        self.btn_clear_shortlist.clicked.connect(self._clear_shortlist_confirm)
        self.btn_clear_shortlist.hide()

        lnav.addWidget(self.btn_tab_players)
        lnav.addWidget(self.btn_tab_stats)
        lnav.addWidget(self.btn_tab_clubs)
        lnav.addWidget(self.btn_tab_shortlist)
        lnav.addStretch(1)
        lnav.addWidget(self.btn_import_shortlist)
        lnav.addWidget(self.btn_export_shortlist)
        lnav.addWidget(self.btn_clear_shortlist)
        root.addWidget(self.nav_bar)

        # ═══ BAR 3: FilterBar (Scope, Search, Positions, Roles, Paging, Run, Filters, Clear) ═══
        bar3 = QFrame(central)
        bar3.setObjectName("FilterBar")
        self._filter_bar = bar3
        l3 = QHBoxLayout(bar3)
        l3.setContentsMargins(12, 5, 12, 5)
        l3.setSpacing(6)

        self.cb_scope = QComboBox(bar3)
        self.cb_scope.addItem("My Club", "my_club")
        self.cb_scope.addItem("All Players", "all")
        self.cb_scope.setMinimumWidth(116)
        self.cb_scope.currentIndexChanged.connect(self._on_scope_changed)

        self.le_search = QLineEdit(bar3)
        self.le_search.setPlaceholderText("Search name / club / UID…")
        self.le_search.setMinimumWidth(160)
        self.le_search.setMaximumWidth(260)
        if self._search_text:
            self.le_search.setText(self._search_text)
        self.le_search.textEdited.connect(self._on_search_edited)

        self.btn_positions = QPushButton("All Positions ▾", bar3)
        self.btn_positions.clicked.connect(self._open_positions_picker)

        self.btn_roles = QPushButton("Target Roles ▾", bar3)
        self.btn_roles.clicked.connect(self._open_roles_picker)

        self.btn_run = QPushButton("Run", bar3)
        self.btn_run.setProperty("variant", "primary")
        self.btn_run.clicked.connect(lambda: self._run_query(reset_page=False))

        self.btn_filters = QPushButton("Filters", bar3)
        self.btn_filters.clicked.connect(self._open_quick_filters)

        self.btn_clear_f = QPushButton("Clear Filters", bar3)
        self.btn_clear_f.clicked.connect(self._clear_all_filters)

        self.btn_top = QPushButton("↑ Top", bar3)
        self.btn_top.setToolTip("Scroll back to the top of the list")
        self.btn_top.setEnabled(False)
        self.btn_top.clicked.connect(self.table_widget_scroll_top)

        ms_tip = "Main Menu Scroll Speed (25%–400%, default 100%)"
        lbl_ms = QLabel("Main Menu Scroll", bar3)
        lbl_ms.setObjectName("MutedLabel")
        lbl_ms.setToolTip(ms_tip)
        self.sl_main_scroll = QSlider(Qt.Orientation.Horizontal, bar3)
        self.sl_main_scroll.setRange(25, 400)
        self.sl_main_scroll.setSingleStep(5)
        self.sl_main_scroll.setPageStep(25)
        self.sl_main_scroll.setFixedWidth(58)
        self.sl_main_scroll.setValue(self.main_scroll_speed)
        self.sl_main_scroll.setToolTip(ms_tip)
        self.sl_main_scroll.valueChanged.connect(self._on_main_scroll_slider)

        self.sp_main_scroll = QSpinBox(bar3)
        self.sp_main_scroll.setRange(25, 400)
        self.sp_main_scroll.setSingleStep(10)
        self.sp_main_scroll.setSuffix("%")
        self.sp_main_scroll.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.sp_main_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sp_main_scroll.setFixedWidth(68)
        self.sp_main_scroll.setValue(self.main_scroll_speed)
        self.sp_main_scroll.setToolTip(ms_tip)
        self.sp_main_scroll.valueChanged.connect(self._on_main_scroll_spin)

        l3.addWidget(self.cb_scope)
        l3.addWidget(self.le_search, 1)
        l3.addWidget(self.btn_positions)
        l3.addWidget(self.btn_roles)
        l3.addWidget(self.btn_run)
        l3.addWidget(self.btn_filters)
        l3.addWidget(self.btn_clear_f)
        l3.addWidget(self.btn_top)
        l3.addStretch(1)
        l3.addWidget(lbl_ms)
        l3.addWidget(self.sl_main_scroll)
        l3.addWidget(self.sp_main_scroll)
        root.addWidget(bar3)

        # ═══ MAIN WORKSPACE: Resizable QSplitter (Stacked Views + Right Player Drawer) ═══
        self.splitter = QSplitter(Qt.Orientation.Horizontal, central)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(4)

        self.workspace_stack = QStackedWidget(self.splitter)

        self.table_widget = PlayerTableWidget(self.workspace_stack)
        self.table_widget.playerClicked.connect(self._on_player_row_clicked)
        self.table_widget.playerCtrlClicked.connect(self._on_shortlist_toggled)
        self.table_widget.playerRightClicked.connect(self._copy_player_name)
        self.table_widget.sortRequested.connect(self._on_header_sort)
        self.table_widget.sortDeselectRequested.connect(self._on_header_deselect_sort)
        self.table_widget.columnContextRequested.connect(self._open_column_context_menu)
        self.table_widget.columnsReordered.connect(self._on_columns_reordered)
        self.table_widget.columnResized.connect(self._on_column_resized)
        self.table_widget.filtersChanged.connect(self._on_inline_filters_changed)
        self.table_widget.nationPickerRequested.connect(self._open_nation_picker)
        self.table_widget.positionsPickerRequested.connect(self._open_positions_picker)
        self.table_widget.chunkRequested.connect(self._on_chunk_requested)
        self.table_widget.visibleRangeChanged.connect(self._on_visible_range_changed)

        self.stats_workspace = StatisticsWorkspace(self.state, self.workspace_stack)
        self.stats_workspace.openStatsModalRequested.connect(self._open_player_stats_modal)
        self.stats_workspace.openDrawerRequested.connect(self._open_player_drawer)
        self.stats_workspace.shortlistToggled.connect(self._on_shortlist_toggled)
        self.stats_workspace.copyNameRequested.connect(lambda name: self._copy_player_name(name, 0))
        self.stats_workspace.countChanged.connect(self._on_stats_count_changed)
        self.stats_workspace.seasonChanged.connect(self._on_stats_season_changed)

        self.clubs_workspace = ClubsWorkspace(self.state, self.workspace_stack)
        self.clubs_workspace.openPlayerStatsRequested.connect(self._open_player_stats_modal)
        self.clubs_workspace.openPlayerDrawerRequested.connect(self._open_player_drawer)
        self.clubs_workspace.filterPlayersByClubRequested.connect(self._filter_players_by_club)
        self.clubs_workspace.filterStatsByClubRequested.connect(self._filter_stats_by_club)
        self.clubs_workspace.copyTextRequested.connect(lambda txt: self._copy_player_name(txt, 0))
        self.clubs_workspace.countChanged.connect(self._on_clubs_count_changed)

        self.workspace_stack.addWidget(self.table_widget)
        self.workspace_stack.addWidget(self.stats_workspace)
        self.workspace_stack.addWidget(self.clubs_workspace)

        self.drawer = PlayerDrawer(self.splitter)
        self.drawer.hide()
        self.drawer.closed.connect(self._on_drawer_closed)
        self.drawer.rawToggled.connect(self._on_drawer_raw_toggled)
        self.drawer.copyNameRequested.connect(lambda name: self._copy_player_name(name, 0))
        self.drawer.shortlistToggled.connect(self._on_shortlist_toggled)
        self.drawer.statsRequested.connect(self._open_player_stats_modal)
        self.drawer.wagePeriodChanged.connect(self._on_drawer_wage_period_changed)
        self.drawer.scrollSpeedChanged.connect(self._on_drawer_scroll_changed)

        self.splitter.addWidget(self.workspace_stack)
        self.splitter.addWidget(self.drawer)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        root.addWidget(self.splitter, 1)

        # ═══ BOTTOM STATUS BAR (Match Stats + Row Action Hint) ═══
        sbar = QFrame(central)
        sbar.setObjectName("HeaderBar")
        sl = QHBoxLayout(sbar)
        sl.setContentsMargins(12, 3, 12, 3)
        sl.setSpacing(10)
        self.lbl_match_stat = QLabel("Ready", sbar)
        self.lbl_match_stat.setObjectName("StatusPill")
        self.lbl_row_hint = QLabel(
            "Left-click player row: Open side panel · Ctrl+click: Add/remove Shortlist · Right-click: Copy name",
            sbar,
        )
        self.lbl_row_hint.setObjectName("MutedLabel")
        sl.addWidget(self.lbl_match_stat)
        sl.addWidget(self.lbl_row_hint)
        sl.addStretch(1)
        root.addWidget(sbar)

        # Subtle greyed-out scrim overlay shown over the main window while Settings & Formulas is open
        self.modal_backdrop = QWidget(central)
        self.modal_backdrop.setObjectName("ModalBackdrop")
        self.modal_backdrop.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.modal_backdrop.hide()

        # Loading overlay, Toast label & closeable 10s Update notification banner
        self.overlay = LoadingOverlay(central)
        self.toast_lbl = QLabel("", central)
        self.toast_lbl.setStyleSheet(
            "background-color: #162336; color: #ffffff; border: 1px solid #60a5fa; "
            "border-radius: 6px; padding: 6px 14px; font-weight: 600;"
        )
        self.toast_lbl.hide()
        self.update_banner = _UpdateNoticeBanner(central)
        self.update_banner.openRequested.connect(self._open_updates)

    # ── Theme & Zoom ─────────────────────────────────────────────────
    def _apply_theme_and_zoom(self) -> None:
        self._palette = resolve_palette(self.status.get("config", {}).get("ui"))
        is_light = self._palette.get("key") == "daylight"
        set_tooltip_theme(is_light)
        self.app.setPalette(build_qpalette(self._palette))
        self.app.setStyleSheet(build_qss(self._palette, self.zoom_pct))
        if hasattr(self, "modal_backdrop"):
            veil = "rgba(15, 23, 42, 84)" if is_light else "rgba(18, 22, 28, 138)"
            self.modal_backdrop.setStyleSheet(f"QWidget#ModalBackdrop {{ background-color: {veil}; }}")
        self.table_widget.apply_theme(
            self._palette,
            self.zoom_pct,
            currency=self.currency,
            eur_rate=self._eur_rate(),
            simplify_roles=self.simplify_roles,
            height_unit=self._height_unit(),
        )
        self.drawer.set_context(
            palette=self._palette,
            currency=self.currency,
            eur_rate=self._eur_rate(),
            privacy=self._privacy(),
            roles=self.status.get("roles", []),
            zoom_pct=self.zoom_pct,
            height_unit=self._height_unit(),
            wage_period=self.state.get_drawer_wage_period(),
        )
        self.table_widget.set_scroll_speed(self.main_scroll_speed)
        self.drawer.set_scroll_speed(self.drawer_scroll_speed)
        if self._active_drawer_uid is not None and self.drawer.isVisible():
            self._open_player_drawer(self._active_drawer_uid)
        self.update_banner.apply_palette(self._palette)
        if getattr(self, "_last_update_snap", None):
            self._sync_update_indicator(self._last_update_snap)
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.set_theme_context(
                palette=self._palette,
                currency=self.currency,
                eur_rate=self._eur_rate(),
                privacy=self._privacy(),
                zoom_pct=self.zoom_pct,
                height_unit=self._height_unit(),
                skills_catalog=self.status.get("skills", []),
            )
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.set_theme_context(
                palette=self._palette,
                currency=self.currency,
                eur_rate=self._eur_rate(),
                privacy=self._privacy(),
                zoom_pct=self.zoom_pct,
                height_unit=self._height_unit(),
            )
        if hasattr(self, "btn_tab_players"):
            self._sync_nav_tabs()
        if hasattr(self, "btn_positions"):
            self._sync_filter_badges()

    def _set_zoom(self, pct: int) -> None:
        pct = max(50, min(200, int(pct)))
        if pct == self.zoom_pct:
            return
        self.zoom_pct = pct
        self.sl_zoom.blockSignals(True)
        self.sl_zoom.setValue(max(70, min(160, pct)))
        self.sl_zoom.blockSignals(False)
        self.sp_zoom.blockSignals(True)
        self.sp_zoom.setValue(pct)
        self.sp_zoom.blockSignals(False)
        self._apply_theme_and_zoom()
        self._schedule_view_save()

    def _on_zoom_slider(self, val: int) -> None:
        self._set_zoom(val)

    def _on_zoom_spin(self, val: int) -> None:
        self._set_zoom(val)

    def _set_main_scroll_speed(self, pct: int) -> None:
        pct = max(25, min(400, int(pct)))
        if pct == self.main_scroll_speed:
            return
        self.main_scroll_speed = pct
        self.sl_main_scroll.blockSignals(True)
        self.sl_main_scroll.setValue(pct)
        self.sl_main_scroll.blockSignals(False)
        self.sp_main_scroll.blockSignals(True)
        self.sp_main_scroll.setValue(pct)
        self.sp_main_scroll.blockSignals(False)
        self.table_widget.set_scroll_speed(pct)
        self._schedule_view_save()

    def _on_main_scroll_slider(self, val: int) -> None:
        self._set_main_scroll_speed(val)

    def _on_main_scroll_spin(self, val: int) -> None:
        self._set_main_scroll_speed(val)

    def _on_drawer_scroll_changed(self, pct: int) -> None:
        pct = max(25, min(400, int(pct)))
        if pct == self.drawer_scroll_speed:
            return
        self.drawer_scroll_speed = pct
        self._schedule_view_save()

    # ── Startup & Polling ────────────────────────────────────────────
    def _startup_kickoff(self) -> None:
        if self._closing:
            return
        setup = self.state.setup_payload()
        if self.status.get("save"):
            self._run_query(reset_page=True)
        elif not setup.get("initialized"):
            self._open_setup(first_run=True)
            self._schedule_mem_trim()
        else:
            self._update_match_status()
            self._schedule_mem_trim()

    def _on_exports_fs_changed(self) -> None:
        try:
            ver = self.state.exports_version()
            if ver != self._last_exp_ver:
                self._last_exp_ver = ver
                self._sync_export_button()
                if self._is_backgrounded():
                    self._schedule_bg_trim(minimized=self.isMinimized(), stage=2)
        except Exception:
            pass

    def _check_initial_update_status(self) -> None:
        try:
            upd = self.state.updates_status()
            if upd.get("checked"):
                self._on_updates_status_changed(upd)
        except Exception:
            pass

    def _on_updates_status_changed(self, upd: Any) -> None:
        if not isinstance(upd, dict):
            return
        self._last_update_snap = upd
        self._sync_update_indicator(upd)
        if self._updates_dialog is not None:
            self._updates_dialog.refresh_snapshot(upd)
        exporter = (upd.get("dependencies") or {}).get("exporter", {})
        if exporter.get("update_available") and not self._prompted_for_exporter_update:
            self._prompted_for_exporter_update = True
            QTimer.singleShot(0, self._open_updates)
        if upd.get("checked") and upd.get("has_updates") and not self._startup_update_notified:
            self._startup_update_notified = True
            self._show_startup_update_notice(upd)
        self._schedule_mem_trim()

    def _sync_update_indicator(self, upd: dict[str, Any]) -> None:
        is_light = self._palette.get("key") == "daylight"
        has_upd = bool(upd.get("has_updates"))
        restart_rec = bool(upd.get("restart_recommended"))
        if has_upd:
            count = max(1, int(upd.get("update_count") or 1))
            self.btn_updates.setText(f"● Updates ({count})")
            if is_light:
                self.btn_updates.setStyleSheet(
                    "QPushButton { background-color: rgba(245, 158, 11, 0.16); color: #b45309; "
                    "border: 1.5px solid #d97706; font-weight: 700; }"
                    "QPushButton:hover { background-color: rgba(245, 158, 11, 0.28); border-color: #b45309; }"
                )
            else:
                self.btn_updates.setStyleSheet(
                    "QPushButton { background-color: rgba(245, 158, 11, 0.16); color: #fbbf24; "
                    "border: 1.5px solid #f59e0b; font-weight: 700; }"
                    "QPushButton:hover { background-color: rgba(245, 158, 11, 0.26); border-color: #fbbf24; }"
                )
            lines = ["Updates available:"]
            app_info = upd.get("app") or {}
            if app_info.get("update_available"):
                rel = app_info.get("release_name") or f"v{app_info.get('latest_version', '')}"
                lines.append(f"• FMPY27: v{app_info.get('current_version', '')} → {rel}")
            if (upd.get("dependencies") or {}).get("exporter", {}).get("update_available"):
                lines.append("• FM View Exporter update available. Close Football Manager before installing.")
            for lib in upd.get("libraries") or []:
                if lib.get("update_available"):
                    lines.append(f"• {lib.get('name')}: {lib.get('installed')} → {lib.get('latest')}")
            lines.append("Click to review and install.")
            self.btn_updates.setToolTip("\n".join(lines))
        elif restart_rec:
            self.btn_updates.setText("↻ Restart")
            if is_light:
                self.btn_updates.setStyleSheet(
                    "QPushButton { background-color: rgba(34, 197, 94, 0.14); color: #15803d; "
                    "border: 1.5px solid #16a34a; font-weight: 700; }"
                )
            else:
                self.btn_updates.setStyleSheet(
                    "QPushButton { background-color: rgba(34, 197, 94, 0.16); color: #4ade80; "
                    "border: 1.5px solid #22c55e; font-weight: 700; }"
                )
            self.btn_updates.setToolTip("Update installed — open Updates to restart FMPY27 cleanly.")
        else:
            self.btn_updates.setText("Updates")
            self.btn_updates.setStyleSheet("")
            self.btn_updates.setToolTip("Check GitHub releases, local update ZIPs, and dependencies")

    def _show_startup_update_notice(self, upd: dict[str, Any]) -> None:
        parts: list[str] = []
        app_info = upd.get("app") or {}
        if app_info.get("update_available"):
            rel = str(app_info.get("release_name") or f"v{app_info.get('latest_version', '')}").strip()
            parts.append(f"FMPY27 {rel}")
        if (upd.get("dependencies") or {}).get("exporter", {}).get("update_available"):
            parts.append("FM View Exporter update ready. Close Football Manager to install.")
        lib_names = [
            f"{lib.get('name')} {lib.get('latest')}"
            for lib in (upd.get("libraries") or [])
            if lib.get("update_available")
        ]
        parts.extend(lib_names)
        if not parts:
            return
        prefix = "Updates available: " if len(parts) > 1 else "Update available: "
        anchor_y = (self._header_bar.height() + 6) if hasattr(self, "_header_bar") else 44
        self.update_banner.show_notice(prefix + " · ".join(parts), anchor_top=anchor_y)

    # ── Header / Controls Synchronization ────────────────────────────
    def _sync_header_and_controls(self) -> None:
        sv = self.status.get("save")
        if sv:
            club_txt = f" · {sv['managed_club']}" if sv.get("managed_club") else ""
            date_txt = f", {sv['game_date']}" if sv.get("game_date") else ""
            txt = f"{sv['name']} ({sv.get('build', '')}{date_txt} · {sv.get('player_count', 0):,} players{club_txt})"
            self.lbl_save_pill.setObjectName("PillOk")
            self.lbl_save_pill.setText(txt)
            self.lbl_save_pill.setToolTip(txt)
        else:
            self.lbl_save_pill.setObjectName("Pill")
            self.lbl_save_pill.setText("No save loaded — pick a .fm save or open Setup")
        self.lbl_save_pill.style().unpolish(self.lbl_save_pill)
        self.lbl_save_pill.style().polish(self.lbl_save_pill)

        # Active & default profile pill (compact so save pill stays readable)
        ap = self.state.active_profile or ""
        dp = str(self.status.get("default_profile") or "")
        if ap or dp:
            short = f"{ap} ★" if (ap and ap == dp) else (ap or f"★ {dp}")
            self.lbl_profile_pill.setText(short)
            self.lbl_profile_pill.setToolTip(f"Active config: {ap or 'None'} · Auto-load: {dp or 'None'}")
            self.lbl_profile_pill.show()
        else:
            self.lbl_profile_pill.hide()

        self.btn_configs.setText(f"Configs ({len(self.status.get('profiles', []))})")
        self.btn_columns.setText(f"Columns ({len(self._effective_columns())})")

        # Save dropdown (never pretends a save is loaded before the user picks one)
        self.cb_save.blockSignals(True)
        self.cb_save.clear()
        saves = self.status.get("files", {}).get("saves", [])
        cur_path = sv["path"] if sv else ""
        if not sv:
            self.cb_save.addItem("Select a .fm Save…", "")
        sel_idx = -1
        for item in saves:
            idx = self.cb_save.count()
            self.cb_save.addItem(item["name"], item["path"])
            if cur_path and str(Path(item["path"])) == str(Path(cur_path)):
                sel_idx = idx
        if sel_idx >= 0:
            self.cb_save.setCurrentIndex(sel_idx)
        elif sv:
            self.cb_save.insertItem(0, sv["name"], cur_path)
            self.cb_save.setCurrentIndex(0)
        else:
            self.cb_save.setCurrentIndex(0)
        self.cb_save.blockSignals(False)
        if hasattr(self, "btn_export_db"):
            self.btn_export_db.setEnabled(bool(sv))

        # Currency combo
        self.cb_currency.blockSignals(True)
        for i in range(self.cb_currency.count()):
            if self.cb_currency.itemData(i) == self.currency:
                self.cb_currency.setCurrentIndex(i)
                break
        self.cb_currency.blockSignals(False)

        # Scope & Search
        self.cb_scope.blockSignals(True)
        for i in range(self.cb_scope.count()):
            if self.cb_scope.itemData(i) == self.scope:
                self.cb_scope.setCurrentIndex(i)
                break
        self.cb_scope.blockSignals(False)
        if hasattr(self, "le_search") and self.le_search.text() != self._search_text:
            self.le_search.blockSignals(True)
            self.le_search.setText(self._search_text)
            self.le_search.blockSignals(False)

        # Width mode buttons
        self.btn_fit.setChecked(self.width_mode == "fit")
        self.btn_compact.setChecked(self.width_mode == "compact")
        self.btn_auto.setChecked(self.width_mode == "auto")
        self.btn_freeze.setChecked(self.freeze_first)

        if hasattr(self, "sl_zoom") and hasattr(self, "sp_zoom"):
            self.sl_zoom.blockSignals(True)
            self.sl_zoom.setValue(max(70, min(160, self.zoom_pct)))
            self.sl_zoom.blockSignals(False)
            self.sp_zoom.blockSignals(True)
            self.sp_zoom.setValue(self.zoom_pct)
            self.sp_zoom.blockSignals(False)

        if hasattr(self, "sl_main_scroll") and hasattr(self, "sp_main_scroll"):
            self.sl_main_scroll.blockSignals(True)
            self.sl_main_scroll.setValue(self.main_scroll_speed)
            self.sl_main_scroll.blockSignals(False)
            self.sp_main_scroll.blockSignals(True)
            self.sp_main_scroll.setValue(self.main_scroll_speed)
            self.sp_main_scroll.blockSignals(False)
        if hasattr(self, "table_widget"):
            self.table_widget.set_scroll_speed(self.main_scroll_speed)
        if hasattr(self, "drawer"):
            self.drawer.set_scroll_speed(self.drawer_scroll_speed)

        self._sync_export_button()
        self._sync_filter_badges()
        self._sync_shortlist_ui()

    def _sync_export_button(self) -> None:
        exp = self.state.exports_payload().get("active_export")
        if exp:
            raw_name = str(exp.get("name") or "")
            stem = raw_name[:-4] if raw_name.lower().endswith(".csv") else raw_name
            short_name = (stem[:18] + "…") if len(stem) > 19 else stem
            self.btn_import_csv.setText(f"In-Game View: {short_name} ({exp['uids']:,}) ▾")
            self.btn_import_csv.setProperty("variant", "active")
            self.btn_import_csv.setToolTip(
                format_tooltip_html(
                    f"Active FM27 In-Game View · {exp['name']} ({exp['uids']:,} players)",
                    f"Currently filtering this save to the {exp['uids']:,} player(s) exported from your FM27 in-game view "
                    "(e.g. Interested in Transfer / Loan, Scouting Range, or custom FM27 database filters).\n\n"
                    "• Click to switch views, check multiple exported slices to merge them together, or click 'None (Full Save)' to show the entire save again.\n"
                    "• Any new BepInEx F8 export from FM27 appears here automatically.",
                )
            )
        else:
            self.btn_import_csv.setText("In-Game View: Full Save ▾")
            self.btn_import_csv.setProperty("variant", "")
            self.btn_import_csv.setToolTip(
                format_tooltip_html(
                    "Import FM27 In-Game View / Transferable List (Currently: Full Save)",
                    "Filter this save down to the exact players shown in FM27's in-game database "
                    "(e.g. Interested in Transfer, Interested in Loan, Transfer Listed, Scouting Range, or custom FM search filters).\n\n"
                    "Why you need this:\n"
                    "• FM27 calculates transfer/loan interest and in-game database filters live in the game UI — they are NOT stored in .fm save files.\n"
                    "• Without an imported in-game view, FMPY27 shows every player in the save instead of players realistically willing to join your club.\n\n"
                    "How to use:\n"
                    "1. Install BepInEx via Setup → Tab 2 (1-Click Auto-Setup).\n"
                    "2. In FM27's Player Database, apply your in-game filters (e.g. Interested in Transfer / Loan), select the 1-column Unique ID view, and press F8.\n"
                    "3. Click here to pick one or multiple exported slices (multiple slices merge automatically).",
                )
            )
        self.btn_import_csv.style().unpolish(self.btn_import_csv)
        self.btn_import_csv.style().polish(self.btn_import_csv)

    def _sync_filter_badges(self) -> None:
        min_pos = self._min_position_rating()
        min_deg, min_col = familiarity_degree_info(min_pos)
        if not self.selected_positions:
            self.btn_positions.setText("All Pos ▾")
            self.btn_positions.setProperty("variant", "")
            self.btn_positions.setToolTip(
                format_tooltip_html(
                    f"Positions Filter · Min Familiarity: {min_deg} ({min_pos}+)",
                    "Click to open the Mini-Pitch position selector.\n"
                    "Click pitch jerseys to cycle FM familiarity degrees, or drag the right slider to change your saved Min Position Familiarity (1–20).",
                    title_color=min_col,
                )
            )
        else:
            if len(self.selected_positions) <= 2:
                if self.selected_position_mins:
                    lbls = [f"{_PITCH_SHORT_TAG.get(p, p)} {self.selected_position_mins[p]}+" for p in self.selected_positions if p in self.selected_position_mins]
                    self.btn_positions.setText(", ".join(lbls) + " ▾")
                else:
                    self.btn_positions.setText(",".join(self.selected_positions) + " ▾")
            else:
                self.btn_positions.setText(f"Pos ({len(self.selected_positions)}) ▾")
            self.btn_positions.setProperty("variant", "active")
            tip_lines: list[str] = []
            for p in self.selected_positions:
                mv = self.selected_position_mins.get(p, min_pos)
                dl, _ = familiarity_degree_info(mv)
                tip_lines.append(f"• {p}: {dl} ({mv}+)")
            tip_lines.append("")
            tip_lines.append(f"Saved Min Position Familiarity: {min_deg} ({min_pos}+)")
            self.btn_positions.setToolTip(
                format_tooltip_html(
                    f"Positions Filter ({len(self.selected_positions)} selected)",
                    "\n".join(tip_lines),
                    title_color=min_col,
                )
            )
        self.btn_positions.style().unpolish(self.btn_positions)
        self.btn_positions.style().polish(self.btn_positions)

        if not self.target_roles:
            self.btn_roles.setText("Target Roles ▾")
        else:
            self.btn_roles.setText(f"Roles ({len(self.target_roles)}) ▾")

        priv = self._privacy()
        eff_scope = "shortlist" if self._active_tab == "shortlist" else self.scope
        parsed_qf_cols = qf_fields_to_col_filters(
            self.qf_fields,
            currency=self.currency,
            eur_rate=self._eur_rate(),
            height_unit=self._height_unit(),
        )
        qf_pair_cnt = sum(
            1 for ck in parsed_qf_cols
            if not is_col_hidden_by_privacy(ck, priv) and not is_col_masked_by_privacy(ck, priv, eff_scope)
        )
        foot_blocked = is_col_masked_by_privacy("left_foot", priv, eff_scope)
        qf_cnt = qf_pair_cnt + sum(
            1 for k, v in self.adv_filters.items()
            if v
            and not (k == "gender_mode" and v == "exclude_women")
            and k != "skill_mode"
            and not (k == "foot_mode" and foot_blocked)
        )
        self.btn_filters.setText(f"Filters ({qf_cnt})" if qf_cnt else "Filters")
        self.btn_filters.setProperty("variant", "active" if qf_cnt else "")
        self.btn_filters.style().unpolish(self.btn_filters)
        self.btn_filters.style().polish(self.btn_filters)

    # ── Table Structure & Query Execution ────────────────────────────
    def _reparse_unit_col_filters(self) -> bool:
        money_keys = {"value", "wage_yr", "wage_mo", "wage_wk", "release_clause"}
        changed = False
        eur_rate = self._eur_rate()
        h_unit = self._height_unit()
        for ck, spec in list(self.col_filters.items()):
            if not isinstance(spec, dict):
                continue
            is_money = ck in money_keys
            is_height = ck == "height_cm"
            if not (is_money or is_height):
                continue
            for raw_k, bound_k in (("min_raw", "min"), ("max_raw", "max")):
                raw_s = str(spec.get(raw_k) or "").strip()
                if not raw_s:
                    continue
                val = parse_money_bound(raw_s, self.currency, eur_rate) if is_money else parse_height_bound(raw_s, h_unit)
                if val is not None and spec.get(bound_k) != val:
                    spec[bound_k] = val
                    changed = True
                elif val is None and bound_k in spec:
                    spec.pop(bound_k, None)
                    changed = True
        return changed

    def _merged_col_filters(self) -> dict[str, Any]:
        return qf_fields_to_col_filters(
            self.qf_fields,
            currency=self.currency,
            eur_rate=self._eur_rate(),
            height_unit=self._height_unit(),
            base_col_filters=self.col_filters,
        )

    def _active_header_filter_map(self) -> dict[str, Any]:
        hdr = self._merged_col_filters()
        adv = self.adv_filters or {}
        if adv.get("free_transfer"):
            hdr.setdefault("club", {"min": 1})
            hdr.setdefault("contract_end", {"min": 1})
        if adv.get("loan_mode"):
            hdr.setdefault("on_loan", {"min": 1})
        if adv.get("contract_expiry"):
            hdr.setdefault("contract_end", {"min": 1})
        fm = str(adv.get("foot_mode") or "").strip().lower()
        if fm:
            if fm == "left":
                hdr.setdefault("left_foot", {"min": 1})
            elif fm == "right":
                hdr.setdefault("right_foot", {"min": 1})
            else:
                hdr.setdefault("left_foot", {"min": 1})
                hdr.setdefault("right_foot", {"min": 1})
        hg = str(adv.get("hg_mode") or "").strip().lower()
        if hg == "club":
            hdr.setdefault("club", {"min": 1})
        elif hg in ("nation", "domestic"):
            hdr.setdefault("nation", {"min": 1})
        if adv.get("eu_mode"):
            hdr.setdefault("nation", {"min": 1})
        if adv.get("release_clause_mode"):
            hdr.setdefault("release_clause", {"min": 1})
        if adv.get("skill_ids"):
            hdr.setdefault("skill_count", {"min": 1})
        return hdr

    def _refresh_table_structure(self, rows: list[dict[str, Any]] | None = None) -> None:
        cols = self._effective_columns()
        self.table_widget.set_freeze_first(self.freeze_first)
        eff_scope = "shortlist" if self._active_tab == "shortlist" else self.scope
        self.table_widget.set_columns_and_rows(
            cols,
            list(rows) if rows is not None else None,
            col_widths=self.col_widths,
            width_mode=self.width_mode,
            privacy=self._privacy(),
            currency=self.currency,
            eur_rate=self._eur_rate(),
            existing_filters=self.col_filters,
            selected_pos=self._filter_strip_pos_labels(),
            height_unit=self._height_unit(),
            scope=eff_scope,
        )
        self.table_widget.model.set_sort_state(
            self.sort_bys, self.sort_dirs, self._active_header_filter_map(), self.selected_positions
        )
        self.table_widget.header.viewport().update()
        self.table_widget.frozen_header.viewport().update()
        self.btn_columns.setText(f"Columns ({len(cols)})")

    def _build_query_params(self, *, for_export: bool = False) -> dict[str, Any]:
        merged_filters = self._merged_col_filters()
        cols = self._effective_columns()
        req_roles = [c.role_id for c in cols if c.role_id]
        for rid in self.target_roles:
            if rid not in req_roles:
                req_roles.append(rid)

        search_txt = self.le_search.text().strip() if hasattr(self, "le_search") else self._search_text
        self._search_text = search_txt
        eff_scope = "shortlist" if self._active_tab == "shortlist" else self.scope
        params: dict[str, Any] = {
            "scope": eff_scope,
            "shortlist_only": bool(self._active_tab == "shortlist"),
            "search": search_txt,
            "pos": self._pos_spec_str(),
            "roles": req_roles,
            "role": self.target_roles[0] if self.target_roles else "",
            "role_col_strict": bool(self.simplify_roles),
            "col_filters": merged_filters,
            "adv_filters": copy.deepcopy(self.adv_filters),
            "sort_bys": list(self.sort_bys),
            "sort_by": self.sort_bys[0] if self.sort_bys else "proj_ca",
            "sort_dirs": dict(self.sort_dirs),
            "sort_dir": self.sort_dirs.get(self.sort_bys[0], "desc") if self.sort_bys else "desc",
            "use_export": True,
        }
        if for_export:
            params["limit"] = 0
            params["offset"] = 0
        else:
            params["limit"] = self._chunk_size
            params["offset"] = 0
            params["columns"] = [c.key for c in cols]
        return params

    def table_widget_scroll_top(self) -> None:
        if hasattr(self, "table_widget"):
            self.table_widget.scroll_to_top()

    def _update_match_status(self) -> None:
        if self._active_tab == "statistics":
            shown, total_n = self.stats_workspace.last_counts() if hasattr(self, "stats_workspace") else (0, 0)
            s_lbl = str((self._adv_stats_dataset or {}).get("season_label") or "Current Season")
            self.lbl_match_stat.setText(
                f"Statistics · {s_lbl} · {shown:,} players" + (f" (of {total_n:,})" if total_n else "")
            )
            self.btn_top.setEnabled(False)
            return
        if self._active_tab == "clubs":
            shown, total_n = self.clubs_workspace.last_counts() if hasattr(self, "clubs_workspace") else (0, 0)
            self.lbl_match_stat.setText(f"Clubs · {shown:,} clubs" + (f" (of {total_n:,})" if total_n else ""))
            self.btn_top.setEnabled(False)
            return
        if not self.status.get("save"):
            self.lbl_match_stat.setText("No save loaded — pick a .fm save above")
            self.btn_top.setEnabled(False)
            return
        if self.total_matched <= 0:
            if self._active_tab == "shortlist" and not self._shortlist_uids:
                self.lbl_match_stat.setText("Shortlist empty — Ctrl+click any player row to add")
            else:
                self.lbl_match_stat.setText(f"Matched 0 · {self._last_query_ms:.0f} ms")
            self.btn_top.setEnabled(False)
            return
        first_r, last_r = self.table_widget.visible_row_range()
        if first_r < 0:
            first_r, last_r = 0, min(self.total_matched - 1, 24)
        self.lbl_match_stat.setText(
            f"Matched {self.total_matched:,} · Viewing {first_r + 1:,}–{last_r + 1:,} · {self._last_query_ms:.0f} ms"
        )
        self.btn_top.setEnabled(first_r > 0)

    def _on_visible_range_changed(self, _first_r: int, _last_r: int) -> None:
        self._update_match_status()

    def _run_query(self, *, reset_page: bool = False) -> None:
        self._reset_scroll_on_done = bool(reset_page)
        if not self.status.get("save"):
            self.total_matched = 0
            self._active_query_base = None
            self._chunk_queue.clear()
            self.table_widget.model.set_virtual_total(0, [], chunk_size=self._chunk_size)
            self._update_match_status()
            return
        self._query_req_id += 1
        req_id = self._query_req_id
        self._chunk_queue.clear()
        self._active_query_base = None
        params = self._build_query_params(for_export=False)
        self._pending_query_params = {req_id: copy.deepcopy(params)}
        if self._active_tab not in ("statistics", "clubs"):
            self.lbl_match_stat.setText("Querying…")

        worker = _QueryWorker(req_id, self.state, params)
        worker.queryDone.connect(self._on_query_done)
        worker.queryFailed.connect(self._on_query_failed)
        worker.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(worker)
        self._query_worker = worker
        worker.start()

    def _on_worker_thread_finished(self) -> None:
        w = self.sender()
        if w is None:
            return
        if self._query_worker is w:
            self._query_worker = None
        if self._chunk_worker is w:
            self._chunk_worker = None
        if self._save_worker is w:
            self._save_worker = None
        if self._export_worker is w:
            self._export_worker = None
        if self._stats_worker is w:
            self._stats_worker = None
        if self._clubs_worker is w:
            self._clubs_worker = None
        if w in self._old_workers:
            self._old_workers.remove(w)
        w.deleteLater()

    def _on_query_done(self, req_id: int, res: dict[str, Any]) -> None:
        if self._closing or req_id != self._query_req_id or res.get("cancelled"):
            self._pending_query_params.pop(req_id, None)
            return
        self._active_query_base = self._pending_query_params.pop(req_id, None)
        rows = res.get("rows", [])
        self.total_matched = int(res.get("total_matched", 0))
        self._last_query_ms = float(res.get("elapsed_ms", 0.0))

        self.table_widget.model.set_sort_state(
            self.sort_bys, self.sort_dirs, self._active_header_filter_map(), self.selected_positions
        )
        self.table_widget.header.viewport().update()
        self.table_widget.frozen_header.viewport().update()
        prev_scroll = self.table_widget.table.verticalScrollBar().value()
        self.table_widget.model.set_virtual_total(self.total_matched, rows, chunk_size=self._chunk_size)
        self.table_widget.refit_club_column()
        self.table_widget.model.set_active_uid(self._active_drawer_uid)
        if self._reset_scroll_on_done or prev_scroll <= 0:
            self.table_widget.scroll_to_top()
        else:
            sb = self.table_widget.table.verticalScrollBar()
            sb.setValue(min(prev_scroll, sb.maximum()))
        self.table_widget._prefetch_visible_window()
        if self.width_mode == "fit":
            QTimer.singleShot(0, self.table_widget._refit_if_fit_mode)
        self._update_match_status()
        self._schedule_mem_trim()

    def _on_chunk_requested(self, chunk_idx: int) -> None:
        if self._active_query_base is None or chunk_idx < 0:
            return
        if chunk_idx * self._chunk_size >= self.total_matched:
            return
        if self.table_widget.model.is_chunk_loaded(chunk_idx):
            return
        if chunk_idx not in self._chunk_queue:
            self._chunk_queue.append(chunk_idx)
        self._drain_chunk_queue()

    def _drain_chunk_queue(self) -> None:
        if self._chunk_worker is not None and self._chunk_worker.isRunning():
            return
        if not self._chunk_queue or self._active_query_base is None:
            return
        first_r, last_r = self.table_widget.visible_row_range()
        mid_c = (max(0, first_r + last_r) // 2) // self._chunk_size if first_r >= 0 else 0

        # Drop stale off-screen chunks if user rapidly dragged scrollbar far away, and fetch closest visible chunk first
        kept: list[int] = []
        for c in self._chunk_queue:
            if self.table_widget.model.is_chunk_loaded(c):
                continue
            if abs(c - mid_c) > 4:
                self.table_widget.model.clear_pending_chunk(c)
            else:
                kept.append(c)
        self._chunk_queue = kept
        if not self._chunk_queue:
            return
        self._chunk_queue.sort(key=lambda c: abs(c - mid_c))
        target_chunk = self._chunk_queue.pop(0)

        req_id = self._query_req_id
        params = copy.deepcopy(self._active_query_base)
        params["limit"] = self._chunk_size
        params["offset"] = target_chunk * self._chunk_size
        params["skip_count"] = True

        cw = _ChunkWorker(req_id, target_chunk, self.state, params)
        cw.chunkLoaded.connect(self._on_chunk_done)
        cw.chunkFailed.connect(self._on_chunk_failed)
        cw.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(cw)
        self._chunk_worker = cw
        cw.start()

    def _on_chunk_done(self, req_id: int, chunk_idx: int, rows: list[dict[str, Any]]) -> None:
        if self._chunk_worker is self.sender():
            self._chunk_worker = None
        if self._closing:
            return
        if req_id == self._query_req_id:
            self.table_widget.model.put_chunk(chunk_idx, rows)
        self._drain_chunk_queue()

    def _on_chunk_failed(self, req_id: int, chunk_idx: int) -> None:
        if self._chunk_worker is self.sender():
            self._chunk_worker = None
        if self._closing:
            return
        if req_id == self._query_req_id:
            self.table_widget.model.clear_pending_chunk(chunk_idx)
        self._drain_chunk_queue()

    def _on_query_failed(self, req_id: int, msg: str) -> None:
        self._pending_query_params.pop(req_id, None)
        if self._closing or req_id != self._query_req_id:
            return
        if hasattr(self.state, "record_runtime_error"):
            self.state.record_runtime_error("Query", msg)
        if self._active_tab not in ("statistics", "clubs"):
            self.lbl_match_stat.setText("Query error")
        self._show_toast(f"Query failed: {msg}")

    # ── Save Loading ─────────────────────────────────────────────────
    def _default_save_browse_dir(self) -> str:
        cfg = self.status.get("config") if isinstance(self.status.get("config"), dict) else {}
        gdir = resolve_games_dir(cfg)
        if gdir.is_dir():
            return str(gdir)
        sv = self.status.get("save")
        if isinstance(sv, dict) and sv.get("path"):
            cur_parent = Path(str(sv["path"])).parent
            if cur_parent.is_dir():
                return str(cur_parent)
        if gdir.parent.is_dir():
            return str(gdir.parent)
        return str(Path.home())

    def _browse_save_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select FM27 Save or Exported Database",
            self._default_save_browse_dir(),
            "FM Saves & Databases (*.fm *.db);;FM Saves (*.fm);;Exported Databases (*.db);;All Files (*)",
        )
        if chosen:
            self._load_save_async(chosen)

    def _export_save_db(self) -> None:
        if self._export_worker is not None and self._export_worker.isRunning():
            self._show_toast("Database export is already in progress.")
            return
        sv = self.status.get("save")
        if not isinstance(sv, dict) or not sv.get("path"):
            self._show_toast("Load a save first before exporting a database.")
            return
        stem = Path(str(sv.get("name") or sv["path"])).stem or "fm_save"
        try:
            export_dir = core_ui.ensure_export_subdir("saves")
            suggested = str(export_dir / f"{stem}.db")
        except OSError:
            suggested = str(Path.home() / f"{stem}.db")
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Database Snapshot",
            suggested,
            "SQLite Database (*.db);;All Files (*)",
        )
        if not out_path:
            return
        self._show_overlay(
            "export",
            f"Exporting {Path(out_path).name}…",
            "Writing standalone SQLite database snapshot.",
        )
        worker = _DbExportWorker(self.state, out_path)
        worker.exportDone.connect(self._on_db_export_done)
        worker.exportFailed.connect(self._on_db_export_failed)
        worker.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(worker)
        self._export_worker = worker
        worker.start()

    def _on_db_export_done(self, info: dict[str, Any]) -> None:
        if self._closing:
            return
        self._hide_overlay_if("export")
        sz_mb = float(info.get("size_bytes", 0)) / 1_048_576
        cnt = int(info.get("player_count", 0))
        name = str(info.get("name") or Path(str(info.get("path") or "")).name or "database.db")
        self.status = self.state.status_payload()
        self._sync_header_and_controls()
        self._show_toast(f"Exported {name} ({cnt:,} players · {sz_mb:.1f} MB)")
        self._schedule_mem_trim()

    def _on_db_export_failed(self, msg: str) -> None:
        if self._closing:
            return
        self._hide_overlay_if("export")
        if hasattr(self.state, "record_runtime_error"):
            self.state.record_runtime_error("DbExport", msg)
        QMessageBox.warning(self, "Database Export Failed", msg)

    def _on_save_combo_activated(self, idx: int) -> None:
        data = str(self.cb_save.itemData(idx) or "")
        if data:
            self._load_save_async(data)

    def _reload_current_save(self) -> None:
        sv = self.status.get("save")
        if sv and sv.get("path"):
            self._load_save_async(sv["path"])
        else:
            self.cb_save.showPopup()

    def _load_save_async(self, path_str: str) -> None:
        if self._save_worker is not None and self._save_worker.isRunning():
            self._show_toast("A save load is already in progress.")
            return
        self._stats_req_id += 1
        self._drawer_open_gen += 1
        self._pending_stats_modal_uid = None
        self._adv_stats_dataset = None
        self._stats_buffers_cleared = False
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.reset_for_new_save()
        self._clubs_req_id += 1
        self._clubs_dataset = None
        self._clubs_buffers_cleared = False
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.reset_for_new_save()
        self._show_overlay(
            "save",
            f"Loading {Path(path_str).name}…",
            "Reading players, clubs, and contract records from the save.",
        )
        worker = _SaveLoadWorker(self.state, path_str)
        worker.saveLoaded.connect(self._on_save_loaded)
        worker.saveFailed.connect(self._on_save_failed)
        worker.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(worker)
        self._save_worker = worker
        worker.start()

    def _on_save_loaded(self, new_status: dict[str, Any]) -> None:
        if self._closing:
            return
        self._hide_overlay_if("save")
        self.status = new_status
        self._stats_req_id += 1
        self._adv_stats_dataset = None
        self._pending_stats_modal_uid = None
        self._stats_buffers_cleared = False
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.reset_for_new_save()
            self.stats_workspace.set_skills_catalog(new_status.get("skills", []))
        self._clubs_req_id += 1
        self._clubs_dataset = None
        self._clubs_buffers_cleared = False
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.reset_for_new_save()
        sv = new_status.get("save")
        has_save = isinstance(sv, dict) and bool(sv)
        if has_save and not sv.get("managed_club") and self.scope == "my_club":
            self.scope = "all"
        self._sync_club_colors_to_views()
        self._sync_header_and_controls()
        self._close_drawer()
        self._run_query(reset_page=True)
        if self._active_tab == "statistics" and has_save:
            self._ensure_stats_loaded_async()
        elif not has_save and hasattr(self, "stats_workspace"):
            self.stats_workspace.set_dataset({"ready": False, "has_match_stats": False, "active_count": 0})
        if self._active_tab == "clubs" and has_save:
            self._ensure_clubs_loaded_async()
        elif not has_save and hasattr(self, "clubs_workspace"):
            self.clubs_workspace.set_dataset({"ready": False})
        save_name = sv.get("name", "save") if isinstance(sv, dict) else ""
        self._show_toast(f"Loaded {save_name}" if save_name else "Save unloaded")
        self._schedule_mem_trim()

    def _sync_club_colors_to_views(self) -> None:
        by_uid: dict[int, tuple[int, int]] = {}
        by_name: dict[str, tuple[int, int]] = {}
        if hasattr(self.state, "club_colors"):
            try:
                by_uid, by_name = self.state.club_colors()
            except Exception:
                by_uid, by_name = {}, {}
        if hasattr(self, "table_widget") and hasattr(self.table_widget, "model"):
            self.table_widget.model.set_club_colors(by_uid, by_name)
        if hasattr(self, "stats_workspace"):
            if hasattr(self.stats_workspace, "set_club_colors"):
                self.stats_workspace.set_club_colors(by_name)
            elif hasattr(self.stats_workspace, "table_model"):
                self.stats_workspace.table_model.set_club_colors(by_name)

    def _on_save_failed(self, msg: str) -> None:
        if self._closing:
            return
        self._hide_overlay_if("save")
        self._sync_header_and_controls()
        if self.status.get("save"):
            if self._active_tab == "clubs":
                self._ensure_clubs_loaded_async()
            elif self._active_tab == "statistics":
                self._ensure_stats_loaded_async()
        if hasattr(self.state, "record_runtime_error"):
            self.state.record_runtime_error("SaveLoad", msg)
        QMessageBox.warning(self, "Save Load Failed", msg)

    # ── Table Interactions: Sort, Context Menu, Filters, Drawer, Copy ─
    def _on_header_sort(self, col_key: str, is_ctrl: bool) -> None:
        col = self.col_by_key.get(col_key)
        if col is None:
            return
        sk = col.server
        if is_ctrl:
            if sk in self.sort_bys:
                cur = self.sort_dirs.get(sk, "desc")
                self.sort_dirs[sk] = "asc" if cur == "desc" else "desc"
            else:
                self.sort_bys.append(sk)
                self.sort_dirs[sk] = "asc" if not col.num else "desc"
        else:
            if len(self.sort_bys) == 1 and self.sort_bys[0] == sk:
                cur = self.sort_dirs.get(sk, "desc")
                self.sort_dirs[sk] = "asc" if cur == "desc" else "desc"
            else:
                self.sort_bys = [sk]
                self.sort_dirs = {sk: ("asc" if not col.num else "desc")}
        self._schedule_view_save()
        self._run_query(reset_page=True)

    def _on_header_deselect_sort(self, col_key: str) -> None:
        col = self.col_by_key.get(col_key)
        if col is None:
            return
        sk = col.server
        if sk in self.sort_bys and len(self.sort_bys) > 1:
            self.sort_bys.remove(sk)
            self.sort_dirs.pop(sk, None)
            self._schedule_view_save()
            self._run_query(reset_page=True)

    def _open_column_context_menu(self, col_key: str, global_pos: QPoint) -> None:
        col = self.col_by_key.get(col_key)
        if col is None:
            return
        menu = QMenu(self)
        if col.server in self.sort_bys and len(self.sort_bys) > 1:
            act_rm_sort = QAction(f"Exclude '{col.label}' from Multi-Sort", menu)
            act_rm_sort.triggered.connect(lambda: self._on_header_deselect_sort(col_key))
            menu.addAction(act_rm_sort)
        if col_key in self.visible_keys and len(self.visible_keys) > 1:
            idx = self.visible_keys.index(col_key)
            if idx > 0:
                a_left = QAction("Move Column Left", menu)
                a_left.triggered.connect(lambda: self._shift_col(col_key, -1))
                menu.addAction(a_left)
            if idx < len(self.visible_keys) - 1:
                a_right = QAction("Move Column Right", menu)
                a_right.triggered.connect(lambda: self._shift_col(col_key, 1))
                menu.addAction(a_right)
            menu.addSeparator()
            a_del = QAction(f"Delete Column '{col.label}'", menu)
            a_del.triggered.connect(lambda: self._delete_col(col_key))
            menu.addAction(a_del)
        menu.addSeparator()
        a_edit = QAction("Edit All Columns…", menu)
        a_edit.triggered.connect(self._open_columns)
        menu.addAction(a_edit)
        try:
            menu.exec(global_pos)
        finally:
            menu.hide()
            menu.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _shift_col(self, col_key: str, delta: int) -> None:
        if col_key not in self.visible_keys or delta == 0:
            return
        priv = self._privacy()
        i = self.visible_keys.index(col_key)
        step = 1 if delta > 0 else -1
        j = i + step
        while 0 <= j < len(self.visible_keys) and is_col_hidden_by_privacy(self.visible_keys[j], priv):
            j += step
        if 0 <= j < len(self.visible_keys):
            self.visible_keys[i], self.visible_keys[j] = self.visible_keys[j], self.visible_keys[i]
            self._refresh_table_structure()
            self._schedule_view_save()

    def _delete_col(self, col_key: str) -> None:
        if col_key in self.visible_keys and len(self.visible_keys) > 1:
            col = self.col_by_key.get(col_key)
            rm_sort_keys = {col_key}
            if col is not None and col.server:
                rm_sort_keys.add(col.server)
            self.visible_keys.remove(col_key)
            self.col_filters.pop(col_key, None)
            if col_key.startswith("role:"):
                rid = col_key[5:]
                if rid in self.target_roles:
                    self.target_roles = [r for r in self.target_roles if r != rid]
                    self._sync_filter_badges()
            if any(sk in rm_sort_keys for sk in self.sort_bys):
                self.sort_bys = [sk for sk in self.sort_bys if sk not in rm_sort_keys] or ["proj_ca"]
                self.sort_dirs = {sk: self.sort_dirs.get(sk, "desc") for sk in self.sort_bys}
            self._refresh_table_structure()
            self._schedule_view_save()
            self._run_query(reset_page=False)

    def _on_columns_reordered(self, new_order: list[str]) -> None:
        priv = self._privacy()
        hidden_preserved = [
            (idx, k)
            for idx, k in enumerate(self.visible_keys)
            if k in self.col_by_key and is_col_hidden_by_privacy(k, priv)
        ]
        reordered = [k for k in new_order if k in self.col_by_key]
        for idx, k in hidden_preserved:
            if k not in reordered:
                reordered.insert(min(idx, len(reordered)), k)
        self.visible_keys = reordered
        self._refresh_table_structure()
        self._schedule_view_save()

    def _on_column_resized(self, col_key: str, width: int) -> None:
        self.col_widths[col_key] = int(width)
        self.width_mode = "auto"
        self.table_widget._width_mode = "auto"
        self.btn_fit.setChecked(False)
        self.btn_compact.setChecked(False)
        self.btn_auto.setChecked(True)
        self._schedule_view_save()

    def _on_search_edited(self, txt: str) -> None:
        self._search_text = txt.strip()
        self._schedule_view_save()
        self._search_timer.start()

    def _on_inline_filters_changed(self) -> None:
        strip_cols = {c.key for c in self.table_widget.filter_strip._columns}
        preserved = {k: v for k, v in self.col_filters.items() if k not in strip_cols}
        preserved.update(self.table_widget.filter_strip.collect_filters())
        self.col_filters = preserved
        self._schedule_view_save()
        self._run_query(reset_page=True)

    def _on_player_row_clicked(self, uid: int) -> None:
        if self.drawer.isVisible() and self._active_drawer_uid == uid:
            self._close_drawer()
            return
        self._open_player_drawer(uid)

    def _emit_facepack_ready(self) -> None:
        if self._closing:
            return
        try:
            self._facepackReadySignal.emit()
        except RuntimeError:
            pass

    def _on_facepack_index_ready(self) -> None:
        if self._closing or not self.drawer.isVisible():
            return
        uid = self._active_drawer_uid
        if uid is None:
            return
        fp, _pending = self.state.resolve_face_nonblocking(int(uid))
        if fp is not None:
            self.drawer.set_face_path(int(uid), fp)

    def _fill_deferred_drawer_roles(self, gen: int, uid: int, raw_mode: bool) -> None:
        if self._closing or gen != self._drawer_open_gen:
            return
        if not self.drawer.isVisible() or self._active_drawer_uid != uid:
            return
        if self.drawer_raw_mode != raw_mode:
            return
        scores = self.state.player_drawer_roles(int(uid), raw_mode=raw_mode)
        if gen == self._drawer_open_gen and self.drawer.isVisible() and self._active_drawer_uid == uid:
            self.drawer.set_roles_scores(int(uid), scores)

    def _open_player_drawer(self, uid: int) -> None:
        hide_tooltip_now()
        was_hidden = not self.drawer.isVisible()
        defer_roles = was_hidden and hasattr(self.state, "needs_cold_drawer_role_engine") and self.state.needs_cold_drawer_role_engine()
        detail = self.state.player_detail(
            uid,
            drawer="raw" if self.drawer_raw_mode else "drawer",
            use_export=(self._active_tab != "players" or self.scope != "my_club"),
            face_on_ready=self._emit_facepack_ready,
            include_roles=not defer_roles,
        )
        if detail is None:
            return
        self._drawer_open_gen += 1
        open_gen = self._drawer_open_gen
        self._active_drawer_uid = uid
        self.table_widget.model.set_active_uid(uid)
        raw_fp = str(detail.get("face_path") or "").strip()
        face_path = Path(raw_fp) if raw_fp else None
        if was_hidden:
            total = max(900, self.splitter.width())
            drawer_w = min(580, max(525, int(total * 0.42)))
            self.drawer.setUpdatesEnabled(False)
            try:
                # Set drawer visible + final width BEFORE populating so Qt lays out ONCE instead of twice!
                self.drawer.show()
                self.splitter.setSizes([max(320, total - drawer_w), drawer_w])
                self.drawer.show_player(detail, face_path, raw_mode=self.drawer_raw_mode)
                self.drawer.set_shortlisted(int(uid) in self._shortlist_uids)
            finally:
                self.drawer.setUpdatesEnabled(True)
        else:
            self.drawer.show_player(detail, face_path, raw_mode=self.drawer_raw_mode)
            self.drawer.set_shortlisted(int(uid) in self._shortlist_uids)
        if defer_roles and detail.get("roles_deferred"):
            raw_mode_snap = bool(self.drawer_raw_mode)
            QTimer.singleShot(
                16,
                lambda g=open_gen, u=int(uid), rm=raw_mode_snap: self._fill_deferred_drawer_roles(g, u, rm),
            )

    def _on_drawer_raw_toggled(self, checked: bool) -> None:
        self.drawer_raw_mode = checked
        if self._active_drawer_uid is not None:
            self._open_player_drawer(self._active_drawer_uid)

    def _on_drawer_wage_period_changed(self, period: str) -> None:
        saved = self.state.set_drawer_wage_period(period)
        self._apply_theme_and_zoom()
        labels = {"weekly": "Weekly", "monthly": "Monthly", "yearly": "Yearly"}
        self._show_toast(f"Drawer wage set to {labels.get(saved, saved)}")

    def _on_drawer_closed(self) -> None:
        self._drawer_open_gen += 1
        self._active_drawer_uid = None
        self.table_widget.model.set_active_uid(None)
        self.table_widget.table.clearSelection()
        self.table_widget.table.setFocus(Qt.FocusReason.OtherFocusReason)
        self._schedule_mem_trim()

    def _close_drawer(self) -> None:
        if self.drawer.isVisible():
            self.drawer._on_close()

    def _copy_player_name(self, name: str, _uid: int) -> None:
        if not name:
            return
        QGuiApplication.clipboard().setText(name)
        self._show_toast(f"Copied: {name}")

    # ── Navigation Tabs, Shortlist, Statistics & Clubs ───────────────
    def _sync_nav_tabs(self) -> None:
        is_light = self._palette.get("key") == "daylight"
        accent = self._palette.get("accent", "#60a5fa")
        pink = "#c02696" if is_light else "#e846b8"
        emerald = "#059669" if is_light else "#10b981"
        gold = "#d97706" if is_light else "#facc15"
        tab_styles = {
            "players": (self.btn_tab_players, accent, "#ffffff"),
            "statistics": (self.btn_tab_stats, pink, "#ffffff"),
            "clubs": (self.btn_tab_clubs, emerald, "#ffffff"),
            "shortlist": (self.btn_tab_shortlist, gold, "#0b1220" if not is_light else "#ffffff"),
        }
        for key, (btn, bg_col, fg_col) in tab_styles.items():
            active = self._active_tab == key
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {bg_col}; color: {fg_col}; border: 1px solid {bg_col}; "
                    f"font-weight: 700; padding: 3px 13px; border-radius: 6px; }}"
                )
            else:
                btn.setStyleSheet("QPushButton { padding: 3px 13px; border-radius: 6px; font-weight: 600; }")

        is_stats = self._active_tab == "statistics"
        is_clubs = self._active_tab == "clubs"
        is_sl = self._active_tab == "shortlist"
        if hasattr(self, "_filter_bar"):
            self._filter_bar.setVisible(not (is_stats or is_clubs))
        if hasattr(self, "cb_scope"):
            self.cb_scope.setVisible(not is_sl)
        if hasattr(self, "workspace_stack"):
            self.workspace_stack.setCurrentIndex(1 if is_stats else (2 if is_clubs else 0))
        if hasattr(self, "btn_import_shortlist"):
            self.btn_import_shortlist.setVisible(is_sl)
        if hasattr(self, "btn_export_shortlist"):
            self.btn_export_shortlist.setVisible(is_sl)
        if hasattr(self, "btn_clear_shortlist"):
            self.btn_clear_shortlist.setVisible(is_sl and len(self._shortlist_uids) > 0)
        if hasattr(self, "lbl_row_hint"):
            if is_stats:
                self.lbl_row_hint.setText(
                    "Left-click player: Open Stats & Radar · Ctrl+click: Add/remove Shortlist · Right-click: Side panel / actions"
                )
            elif is_clubs:
                self.lbl_row_hint.setText(
                    "Left-click club: Open Club Overview & Squad · Right-click: Jump to Players / Statistics or copy name"
                )
            else:
                self.lbl_row_hint.setText(
                    "Left-click player row: Open side panel · Ctrl+click: Add/remove Shortlist · Right-click: Copy name"
                )

    def _sync_shortlist_ui(self) -> None:
        sl = set(int(x) for x in (self.state.shortlist_uids() if hasattr(self.state, "shortlist_uids") else []))
        self._shortlist_uids = sl
        if hasattr(self, "btn_tab_shortlist"):
            self.btn_tab_shortlist.setText(f"★ Shortlist ({len(sl)})" if sl else "★ Shortlist")
        if hasattr(self, "table_widget"):
            self.table_widget.model.set_shortlist_uids(sl)
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.set_shortlist_uids(sl)
        if hasattr(self, "drawer") and self._active_drawer_uid is not None:
            self.drawer.set_shortlisted(int(self._active_drawer_uid) in sl)
        if hasattr(self, "btn_tab_players"):
            self._sync_nav_tabs()

    def _on_stats_count_changed(self, shown: int, total: int) -> None:
        if self._active_tab == "statistics":
            self._update_match_status()

    def _on_clubs_count_changed(self, shown: int, total: int) -> None:
        if self._active_tab == "clubs":
            self.lbl_match_stat.setText(f"Clubs · {shown:,} clubs (of {total:,})")

    def _switch_tab(self, tab: str) -> None:
        if tab not in ("players", "statistics", "clubs", "shortlist"):
            return
        prev = self._active_tab
        if tab == prev:
            self._sync_nav_tabs()
            return
        self._pending_stats_modal_uid = None
        self._active_tab = tab
        self._sync_nav_tabs()
        if prev == "statistics" and tab != "statistics":
            # Immediately release all UI stats buffers & ephemeral Rust StatsSoaCache (0 idle RAM!)
            self.stats_workspace.clear_view_buffers()
            self._stats_buffers_cleared = True
            if hasattr(self.state, "release_stats_cache"):
                self.state.release_stats_cache()
            self._schedule_mem_trim()
        if prev == "clubs" and tab != "clubs":
            # Immediately release all UI clubs buffers & ephemeral Rust ClubsCache (0 idle RAM!)
            self.clubs_workspace.clear_view_buffers()
            self._clubs_buffers_cleared = True
            if hasattr(self.state, "release_clubs_cache"):
                self.state.release_clubs_cache()
            self._schedule_mem_trim()
        if tab == "statistics":
            if not self.status.get("save"):
                self.stats_workspace.show_loading(
                    "No Save Loaded",
                    "Pick an FM27 .fm save above to explore season statistics, radars & scatter plots.",
                )
            elif self._stats_worker is not None and self._stats_worker.isRunning():
                # Keep loading banner intact while an in-flight season load/switch finishes
                self.stats_workspace.show_loading(
                    "Loading FM27 Match Statistics…",
                    "Finishing the active season statistics request…",
                )
            elif self._adv_stats_dataset is not None and self._adv_stats_dataset.get("ready"):
                self._stats_buffers_cleared = False
                self.stats_workspace.set_dataset(self._adv_stats_dataset)
            else:
                self._ensure_stats_loaded_async()
            self._update_match_status()
        elif tab == "clubs":
            if not self.status.get("save"):
                self.clubs_workspace.show_loading(
                    "No Save Loaded",
                    "Pick an FM27 .fm save above to browse clubs, valuations, managers, leagues & nations.",
                )
            elif self._clubs_dataset is not None and self._clubs_dataset.get("ready"):
                self._clubs_buffers_cleared = False
                self.clubs_workspace.set_dataset(self._clubs_dataset)
            else:
                self._ensure_clubs_loaded_async()
            self._update_match_status()
        else:
            target_scope = "shortlist" if tab == "shortlist" else self.scope
            cur_strip_scope = getattr(self.table_widget.filter_strip, "_scope", self.scope)
            if (prev == "shortlist" or tab == "shortlist" or cur_strip_scope != target_scope) and str(self._privacy().get("attribute_masking_mode") or "off").strip().lower() != "off":
                self._refresh_table_structure()
            self._run_query(reset_page=True)

    def _ensure_clubs_loaded_async(self) -> None:
        if self._clubs_worker is not None and self._clubs_worker.isRunning() and getattr(self._clubs_worker, "req_id", -1) == self._clubs_req_id:
            return
        self._clubs_req_id += 1
        req_id = self._clubs_req_id
        self.clubs_workspace.show_loading(
            "Loading FM27 Clubs & Managers…",
            "Scanning club valuations, head managers, nations, leagues & squad quality in parallel Rust.",
        )
        w = _ClubsLoadWorker(req_id, self.state)
        w.clubsLoaded.connect(self._on_clubs_loaded)
        w.clubsFailed.connect(self._on_clubs_failed)
        w.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(w)
        self._clubs_worker = w
        w.start()

    def _on_clubs_loaded(self, req_id: int, meta: dict[str, Any]) -> None:
        if self._closing or req_id != self._clubs_req_id:
            return
        if not self.status.get("save"):
            return
        self._clubs_dataset = meta
        if self._active_tab == "clubs" and not (self.isMinimized() or not self.isVisible()):
            self._clubs_buffers_cleared = False
            self.clubs_workspace.set_dataset(meta)
            self._update_match_status()
        else:
            self._clubs_buffers_cleared = True
            if hasattr(self.state, "release_clubs_cache"):
                self.state.release_clubs_cache()
        self._schedule_mem_trim()

    def _on_clubs_failed(self, req_id: int, msg: str) -> None:
        if self._closing or req_id != self._clubs_req_id:
            return
        self._clubs_buffers_cleared = False
        self.clubs_workspace.show_loading("Clubs Unavailable", msg)
        self._show_toast(f"Clubs load failed: {msg}")

    def _filter_players_by_club(self, club_name: str, gender_mode: str = "exclude_women") -> None:
        cname = str(club_name or "").strip()
        if not cname:
            return
        self._search_timer.stop()
        was_players = self._active_tab == "players"
        gmode = gender_mode if gender_mode in ("exclude_women", "men", "women", "all") else "exclude_women"
        self.scope = "all"
        self._search_text = ""
        if hasattr(self, "le_search"):
            self.le_search.blockSignals(True)
            self.le_search.clear()
            self.le_search.blockSignals(False)
        self._set_position_mins({})
        self.qf_fields = {}
        self.adv_filters = {"gender_mode": gmode}
        self.col_filters = {"club": {"text": cname}}
        if "club" not in self.visible_keys and "club" in self.col_by_key:
            insert_at = min(2, len(self.visible_keys))
            self.visible_keys.insert(insert_at, "club")
        self._sync_header_and_controls()
        self._refresh_table_structure()
        self._schedule_view_save()
        if was_players:
            self._run_query(reset_page=True)
        else:
            self._switch_tab("players")
        self._show_toast(f"Showing Players at {cname}")

    def _filter_stats_by_club(self, club_name: str) -> None:
        cname = str(club_name or "").strip()
        if not cname:
            return
        self.stats_workspace.apply_club_search(cname)
        self._switch_tab("statistics")
        self._show_toast(f"Showing Statistics for {cname}")

    def _on_shortlist_toggled(self, uid: int, name: str) -> None:
        if int(uid) <= 0:
            return
        added, total = self.state.toggle_shortlist(int(uid))
        self._sync_shortlist_ui()
        label = name or f"UID {uid}"
        if added:
            self._show_toast(f"★ Added {label} to Shortlist ({total})")
        else:
            self._show_toast(f"Removed {label} from Shortlist ({total})")
        if self._active_tab == "shortlist":
            self._run_query(reset_page=False)

    def _clear_shortlist_confirm(self) -> None:
        if not self._shortlist_uids:
            return
        ans = QMessageBox.question(
            self,
            "Clear Shortlist",
            f"Remove all {len(self._shortlist_uids):,} players from this save's Shortlist?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.state.clear_shortlist()
        self._sync_shortlist_ui()
        self._show_toast("Shortlist cleared")
        if self._active_tab == "shortlist":
            self._run_query(reset_page=True)

    def _export_shortlist(self) -> None:
        if not self.status.get("save"):
            QMessageBox.information(self, "No Save Loaded", "Load a save file before exporting your shortlist.")
            return
        if not self._shortlist_uids:
            QMessageBox.information(self, "Shortlist Empty", "Add players to your shortlist (Ctrl+click any row) before exporting.")
            return
        sv = self.status.get("save") or {}
        raw_stem = Path(str(sv.get("name") or sv.get("path") or "fm27")).stem
        safe_stem = "".join(ch if (ch.isalnum() or ch in ("_", "-", " ")) else "_" for ch in raw_stem).strip().replace(" ", "_") or "fm27"
        try:
            exp_dir = core_ui.ensure_export_subdir("shortlists")
        except OSError:
            exp_dir = Path.home()
        suggested = str(exp_dir / f"{safe_stem}_shortlist.csv")
        out_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Shortlist",
            suggested,
            "CSV Spreadsheet (*.csv);;FMPY27 Shortlist JSON (*.json)",
        )
        if not out_path:
            return
        dest = Path(out_path)
        want_json = dest.suffix.lower() == ".json" or ("*.json" in str(selected_filter) and dest.suffix.lower() != ".csv")
        if want_json and dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        elif (not want_json) and dest.suffix.lower() != ".csv":
            dest = dest.with_suffix(".csv")
        try:
            params = {
                "scope": "shortlist",
                "shortlist_only": True,
                "pos": "",
                "search": "",
                "roles": list(self.target_roles),
                "sort_bys": list(self.sort_bys),
                "sort_dirs": dict(self.sort_dirs),
                "col_filters": {},
                "adv_filters": {"gender_mode": "all"},
                "qf_fields": {},
                "currency": self.currency,
                "limit": 200000,
                "offset": 0,
                "use_export": False,
                "role_col_strict": bool(self.simplify_roles),
            }
            res = self.state.query(params, full_roles=False, cancel_existing=False)
            rows = res.get("rows") or []
            try:
                dest_disp = str(dest.relative_to(core_ui.APP_ROOT)).replace("\\", "/")
            except ValueError:
                dest_disp = str(dest)
            if want_json:
                info = self.state.export_shortlist_json(dest, rows)
                self._show_toast(f"Exported {info['count']:,} shortlisted players to {dest_disp}")
            else:
                extra_roles = [str(r) for r in (self.target_roles or [])]
                core_analyze.write_csv(
                    rows,
                    dest,
                    False,
                    self.state.engine,
                    self.currency,
                    self._eur_rate(),
                    extra_roles,
                )
                self._show_toast(f"Exported {len(rows):,} shortlisted players to {dest_disp}")
        except Exception as exc:
            QMessageBox.warning(self, "Shortlist Export Failed", str(exc))

    def _import_shortlist(self) -> None:
        if not self.status.get("save"):
            QMessageBox.information(self, "No Save Loaded", "Load a save file before importing a shortlist.")
            return
        try:
            exp_dir = resolve_exports_dir(self.state.config)
            exp_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            try:
                exp_dir = core_ui.ensure_export_subdir("shortlists")
            except OSError:
                exp_dir = Path.home()
        src_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Shortlist (BepInEx CSV or Saved Shortlist)",
            str(exp_dir),
            "Shortlist / BepInEx CSV (*.csv *.json *.html *.htm *.txt);;CSV Files (*.csv);;FMPY27 Shortlist JSON (*.json);;All Files (*)",
        )
        if not src_path:
            return
        try:
            uids = self.state.parse_shortlist_file(Path(src_path))
            if not uids:
                QMessageBox.information(self, "Import Shortlist", "No valid player UIDs were found in the selected file.")
                return
            added, total = self.state.add_shortlist_uids(uids)
            self._sync_shortlist_ui()
            if self._active_tab == "shortlist":
                self._run_query(reset_page=True)
            self._show_toast(f"Imported {added:,} player(s) into Shortlist ({total:,} total)")
        except Exception as exc:
            QMessageBox.warning(self, "Shortlist Import Failed", str(exc))

    def _on_stats_season_changed(self, season_key: str) -> None:
        if self._closing or not self.status.get("save"):
            if hasattr(self, "stats_workspace"):
                self.stats_workspace._sync_season_combo()
            return
        self._ensure_stats_loaded_async(season=str(season_key or "current"))

    def _ensure_stats_loaded_async(
        self,
        *,
        pending_modal_uid: int | None = None,
        season: str | None = None,
    ) -> None:
        if pending_modal_uid is not None:
            self._pending_stats_modal_uid = int(pending_modal_uid)
        if (
            self._stats_worker is not None
            and self._stats_worker.isRunning()
            and getattr(self._stats_worker, "req_id", -1) == self._stats_req_id
            and getattr(self._stats_worker, "season", None) == season
        ):
            return
        self._stats_req_id += 1
        req_id = self._stats_req_id
        if self._active_tab == "statistics" and pending_modal_uid is None:
            prev_ds = self._adv_stats_dataset or {}
            if season is not None and season != "current" and not prev_ds.get("history_loaded"):
                self.stats_workspace.show_loading(
                    "Loading Archived Season History…",
                    "Extracting completed past seasons from FM27 save (cached once per save for instant switching).",
                )
            elif season is not None:
                s_lbl = "All Seasons (So Far)" if season == "all" else (
                    f"Season {season[5:]}" if season.startswith("year:") else "Current Season"
                )
                self.stats_workspace.show_loading(
                    f"Switching to {s_lbl}…",
                    "Applying cached match statistics matrix & recalculating percentiles.",
                )
            else:
                self.stats_workspace.show_loading(
                    "Loading FM27 Match Statistics…",
                    "Extracting season match records, per-90 rates & percentiles (cached for this save).",
                )
        else:
            self._show_overlay(
                "stats",
                "Loading Match Statistics…",
                "Preparing Statistical Radar, Position Benchmark & Per-90 Breakdown.",
            )
        w = _StatsLoadWorker(req_id, self.state, season=season)
        w.statsLoaded.connect(self._on_stats_loaded)
        w.statsFailed.connect(self._on_stats_failed)
        w.finished.connect(self._on_worker_thread_finished)
        self._old_workers.append(w)
        self._stats_worker = w
        w.start()

    def _on_stats_loaded(self, req_id: int, dataset: dict[str, Any]) -> None:
        if self._closing or req_id != self._stats_req_id:
            return
        self._hide_overlay_if("stats")
        if not self.status.get("save"):
            return
        self._adv_stats_dataset = dataset
        puid = self._pending_stats_modal_uid
        self._pending_stats_modal_uid = None
        is_hidden = self.isMinimized() or not self.isVisible()
        if self._active_tab == "statistics" and not is_hidden:
            self.stats_workspace.set_shortlist_uids(self._shortlist_uids, recompute=False)
            self._stats_buffers_cleared = False
            self.stats_workspace.set_dataset(dataset)
            self._update_match_status()
        else:
            self.stats_workspace.set_shortlist_uids(self._shortlist_uids, recompute=False)
            self._stats_buffers_cleared = True
            if puid is None and (not self._stats_modal_open) and hasattr(self.state, "release_stats_cache"):
                self.state.release_stats_cache()
        notice = str(dataset.get("history_notice") or "").strip()
        if notice and not is_hidden:
            self._show_toast(notice)
        if puid is not None and not is_hidden:
            self._show_player_stats_modal_now(puid)
        elif puid is not None and (not self._stats_modal_open) and hasattr(self.state, "release_stats_cache"):
            self.state.release_stats_cache()
        self._schedule_mem_trim()

    def _on_stats_failed(self, req_id: int, msg: str) -> None:
        if self._closing or req_id != self._stats_req_id:
            return
        self._hide_overlay_if("stats")
        self._pending_stats_modal_uid = None
        is_hidden = self.isMinimized() or not self.isVisible()
        if self._adv_stats_dataset and self._adv_stats_dataset.get("ready") and self._active_tab == "statistics" and not is_hidden:
            self._stats_buffers_cleared = False
            self.stats_workspace.set_dataset(self._adv_stats_dataset)
            self._update_match_status()
        elif is_hidden:
            # Preserve recovery flag so restoring from minimized reloads cleanly
            self._stats_buffers_cleared = True
        else:
            self._stats_buffers_cleared = False
            self.stats_workspace.show_loading("Statistics Unavailable", msg)
        if not is_hidden:
            self._show_toast(f"Stats load failed: {msg}")

    def _open_player_stats_modal(self, uid: int) -> None:
        if not self.status.get("save"):
            self._show_toast("Load a save first to view player statistics.")
            return
        # Wait for any in-flight season load/switch so modal never opens against a matrix about to be swapped
        if self._stats_worker is not None and self._stats_worker.isRunning():
            self._pending_stats_modal_uid = int(uid)
            self._show_overlay(
                "stats",
                "Loading Match Statistics…",
                "Finishing season statistics update before opening Player Radar.",
            )
            return
        if not (self._adv_stats_dataset and self._adv_stats_dataset.get("ready")):
            self._ensure_stats_loaded_async(pending_modal_uid=int(uid))
            return
        self._show_player_stats_modal_now(int(uid))

    def _show_player_stats_modal_now(self, uid: int) -> None:
        ds = self._adv_stats_dataset
        if ds is None or not ds.get("ready"):
            return
        dlg = PlayerStatsModal(
            state=self.state,
            uid=int(uid),
            palette=self._palette,
            shortlist_uids=self._shortlist_uids,
            currency=self.currency,
            eur_rate=self._eur_rate(),
            privacy=self._privacy(),
            season_label=str(ds.get("season_label") or "Current Season"),
            season_key=str(ds.get("season") or "current"),
            parent=self,
        )
        if not dlg._rec1:
            self._dispose_dialog(dlg)
            self._show_toast("Statistics unavailable for this player.")
            if self._active_tab != "statistics" and hasattr(self.state, "release_stats_cache"):
                self.state.release_stats_cache()
            return
        dlg.shortlistToggled.connect(self._on_shortlist_toggled)
        self._stats_modal_open = True
        try:
            self._set_modal_backdrop(True)
            dlg.exec()
        finally:
            self._stats_modal_open = False
            self._set_modal_backdrop(False)
            self._dispose_dialog(dlg)
            if self._active_tab != "statistics" and hasattr(self.state, "release_stats_cache"):
                self.state.release_stats_cache()

    # ── Toolbar & Filterbar Handlers ─────────────────────────────────
    def _toggle_pin(self, checked: bool) -> None:
        self.pinned = bool(checked)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.pinned)
        self.show()
        self._show_toast("Window pinned on top" if self.pinned else "Window unpinned")

    def _on_currency_changed(self) -> None:
        code = str(self.cb_currency.currentData() or "EUR")
        if code == self.currency:
            return
        self.currency = code
        had_money_qf = any(
            str(self.qf_fields.get(k) or "").strip()
            for k in (
                "val_min", "val_max", "wage_min", "wage_max", "rc_min", "rc_max",
                "col:value:min", "col:value:max", "col:wage_yr:min", "col:wage_yr:max",
                "col:wage_mo:min", "col:wage_mo:max", "col:wage_wk:min", "col:wage_wk:max",
                "col:release_clause:min", "col:release_clause:max",
            )
        )
        col_changed = self._reparse_unit_col_filters()
        self._apply_theme_and_zoom()
        self._schedule_view_save()
        if col_changed or had_money_qf:
            self._run_query(reset_page=True)

    def _set_width_mode(self, mode: str) -> None:
        self.width_mode = mode
        self.btn_fit.setChecked(mode == "fit")
        self.btn_compact.setChecked(mode == "compact")
        self.btn_auto.setChecked(mode == "auto")
        self.table_widget.apply_column_widths(mode, self.col_widths)
        self._schedule_view_save()

    def _toggle_freeze(self, checked: bool) -> None:
        self.freeze_first = bool(checked)
        self.table_widget.set_freeze_first(self.freeze_first)
        self._schedule_view_save()

    def _reset_col_widths(self) -> None:
        self.col_widths = {}
        self.width_mode = "fit"
        self._set_width_mode("fit")

    def _on_scope_changed(self) -> None:
        self.scope = str(self.cb_scope.currentData() or "all")
        if str(self._privacy().get("attribute_masking_mode") or "off").strip().lower() != "off":
            self._refresh_table_structure()
            if self._active_drawer_uid is not None and self.drawer.isVisible():
                self._open_player_drawer(self._active_drawer_uid)
        self._schedule_view_save()
        self._run_query(reset_page=True)

    def _clear_all_filters(self) -> None:
        self._search_text = ""
        self.le_search.clear()
        self._set_position_mins({})
        old_role_keys = {f"role:{rid}" for rid in self.target_roles}
        if old_role_keys:
            kept = [k for k in self.visible_keys if k not in old_role_keys]
            self.visible_keys = kept or ["name"]
            self.sort_bys = [sk for sk in self.sort_bys if sk not in old_role_keys] or ["proj_ca"]
            self.sort_dirs = {sk: self.sort_dirs.get(sk, "desc") for sk in self.sort_bys}
        self.target_roles = []
        self.col_filters = {}
        self.qf_fields = {}
        self.adv_filters = {"gender_mode": "exclude_women"}
        self.table_widget.filter_strip.clear_all()
        self._sync_filter_badges()
        self._refresh_table_structure()
        self._schedule_view_save()
        self._run_query(reset_page=True)

    def _dispose_dialog(self, dlg: QDialog) -> None:
        dlg.hide()
        dlg.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if not self._closing:
            self._schedule_mem_trim()

    # ── Dialog Launchers ─────────────────────────────────────────────
    def _open_positions_picker(self) -> None:
        anchor: QWidget = self.btn_positions
        inline_pos_btn: QWidget | None = None
        info = self.table_widget.filter_strip._inputs.get("positions")
        if isinstance(info, dict) and isinstance(info.get("btn"), QWidget) and info["btn"].isVisible():
            inline_pos_btn = info["btn"]
            if self.sender() is self.table_widget:
                anchor = inline_pos_btn
        suppressed = getattr(self, "_pos_popup_suppressed_anchor", None)
        closed_at = float(getattr(self, "_pos_popup_closed_at", 0.0))
        self._pos_popup_suppressed_anchor = None
        if suppressed is anchor and (time.monotonic() - closed_at) < 0.35:
            return
        # Ensure selected_position_mins is populated if selected_positions was set externally
        init_mins = dict(self.selected_position_mins)
        if not init_mins and self.selected_positions:
            dmin = self._min_position_rating()
            init_mins = {p: dmin for p in self.selected_positions}
        toggle_anchors = (self.btn_positions, inline_pos_btn) if inline_pos_btn is not None else (self.btn_positions,)
        dlg = PositionsPitchPopup(init_mins, self._min_position_rating(), self._palette, parent=self, zoom_pct=self.zoom_pct)
        try:
            code = dlg.popup_under(anchor, toggle_anchors=toggle_anchors)
            if code == QDialog.DialogCode.Accepted:
                self._set_position_mins(dlg.selected_position_mins())
                if dlg.min_position_rating_changed():
                    new_min = dlg.min_position_rating()
                    try:
                        new_st = self.state.update_config({
                            "dwrs": {"min_position_rating": new_min},
                            "persist": True,
                            "profile": self.state.active_profile or None,
                        })
                        self.status = new_st
                        self._stats_req_id += 1
                        self._adv_stats_dataset = None
                        if hasattr(self, "stats_workspace"):
                            self.stats_workspace.clear_view_buffers()
                            self._stats_buffers_cleared = True
                        self._clubs_req_id += 1
                        self._clubs_dataset = None
                        if hasattr(self, "clubs_workspace"):
                            self.clubs_workspace.clear_view_buffers()
                            self._clubs_buffers_cleared = True
                        deg_lbl, _ = familiarity_degree_info(new_min)
                        self._show_toast(f"Min Position Familiarity saved: {deg_lbl} ({new_min}+)")
                    except Exception as exc:
                        QMessageBox.warning(self, "Save Failed", str(exc))
                self.table_widget.filter_strip.set_selected_positions(self._filter_strip_pos_labels())
                self._sync_filter_badges()
                self._schedule_view_save()
                self._run_query(reset_page=True)
                if dlg.min_position_rating_changed() and self._active_drawer_uid is not None and self.drawer.isVisible():
                    self._open_player_drawer(self._active_drawer_uid)
            elif dlg.dismissed_on_anchor is not None:
                self._pos_popup_suppressed_anchor = dlg.dismissed_on_anchor
                self._pos_popup_closed_at = time.monotonic()
        finally:
            self._dispose_dialog(dlg)

    def _open_nation_picker(self) -> None:
        raw_nations = self.status.get("nations") or core_analyze.nation_catalog()
        nations: list[tuple[str, str]] = []
        icons: dict[str, QIcon] = {}
        for n in raw_nations:
            key = str(n.get("key") or "").strip()
            if not key or key == "XX":
                continue
            name = str(n.get("name") or nation_display_name(key))
            fifa = ", ".join(str(x) for x in (n.get("fifa") or ()))
            suffix = f"{key} · {fifa}" if fifa and fifa != key else key
            nations.append((key, f"{name} ({suffix})"))
            pm = flag_pixmap(key, 24, 17)
            if not pm.isNull():
                icons[key] = QIcon(pm)
        nations.sort(key=lambda pair: pair[1].lower())
        cur = self.col_filters.get("nation", {}).get("codes", []) if isinstance(self.col_filters.get("nation"), dict) else []
        dlg = MultiSelectDialog("Filter by Nationality", nations, list(cur), icons=icons, parent=self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                codes = dlg.selected_keys()
                if codes:
                    self.col_filters["nation"] = {"codes": codes}
                else:
                    self.col_filters.pop("nation", None)
                self.table_widget.filter_strip.set_nation_codes(codes)
                self._schedule_view_save()
                self._run_query(reset_page=True)
        finally:
            self._dispose_dialog(dlg)

    def _open_roles_picker(self) -> None:
        roles_items = [
            (str(r["id"]), f"{r['id']} · {r['name']} ({'OOP' if r.get('phase') == 'oop' else 'IP'})")
            for r in self.status.get("roles", [])
        ]
        role_tooltips: dict[str, tuple[str, str]] = {}
        for r in self.status.get("roles", []):
            rid = str(r["id"])
            c = self.col_by_key.get(f"role:{rid}")
            if c is not None:
                role_tooltips[rid] = col_tooltip_parts(c, False)
        dlg = MultiSelectDialog(
            "Target Roles (adds rating columns & sorts)",
            roles_items,
            self.target_roles,
            simplify_option=("Use Positional Groups (10 simplified positions)", self.simplify_roles),
            single_click_exclusive=True,
            tooltips=role_tooltips,
            parent=self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                new_roles = dlg.selected_keys()
                old_set = set(self.target_roles)
                new_set = set(new_roles)
                removed_keys = {f"role:{rid}" for rid in (old_set - new_set)}
                if removed_keys:
                    self.visible_keys = [k for k in self.visible_keys if k not in removed_keys] or ["name"]
                    for rk in removed_keys:
                        self.col_filters.pop(rk, None)
                for rid in new_roles:
                    rk = f"role:{rid}"
                    if rk in self.col_by_key and rk not in self.visible_keys:
                        self.visible_keys.append(rk)
                group_ids = {str(g["id"]) for g in core_analyze.STRICT_ROLE_GROUPS} if hasattr(core_analyze, "STRICT_ROLE_GROUPS") else None
                if group_ids is None:
                    from qt_ui.columns import STRICT_ROLE_GROUPS
                    group_ids = {str(g["id"]) for g in STRICT_ROLE_GROUPS}
                has_raw_specific = any(rid not in group_ids for rid in new_roles)
                self.simplify_roles = False if has_raw_specific else dlg.simplify_checked
                self.target_roles = new_roles
                if new_roles:
                    self.sort_bys = [f"role:{rid}" for rid in new_roles]
                    self.sort_dirs = {sk: "desc" for sk in self.sort_bys}
                else:
                    self.sort_bys = [sk for sk in self.sort_bys if not sk.startswith("role:") or sk in self.visible_keys] or ["proj_ca"]
                    self.sort_dirs = {sk: self.sort_dirs.get(sk, "desc") for sk in self.sort_bys}
                self._sync_filter_badges()
                self._apply_theme_and_zoom()
                self._refresh_table_structure()
                self._schedule_view_save()
                self._run_query(reset_page=True)
        finally:
            self._dispose_dialog(dlg)

    def _open_quick_filters(self) -> None:
        eff_scope = "shortlist" if self._active_tab == "shortlist" else self.scope
        dlg = QuickFiltersDialog(
            self.state,
            adv_filters=self.adv_filters,
            qf_fields=self.qf_fields,
            scope=eff_scope,
            pos_str=self._pos_spec_str(),
            skills_catalog=self.status.get("skills", []),
            privacy=self._privacy(),
            currency=self.currency,
            height_unit=self._height_unit(),
            parent=self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                res = dlg.result_payload()
                if res is not None:
                    self.adv_filters = res["adv_filters"]
                    self.qf_fields = res["fields"]
                    prev_scope = self.scope
                    if self._active_tab != "shortlist" and res.get("scope") in ("my_club", "all"):
                        self.scope = res["scope"]
                    if "pos" in res:
                        raw_pos = str(res.get("pos") or "").strip()
                        self._set_position_mins(parse_position_spec_str(raw_pos, default_min=self._min_position_rating()) if raw_pos else {})
                    self.table_widget.filter_strip.set_selected_positions(self._filter_strip_pos_labels())
                    self._sync_header_and_controls()
                    if self.scope != prev_scope and str(self._privacy().get("attribute_masking_mode") or "off").strip().lower() != "off":
                        self._refresh_table_structure()
                    else:
                        self.table_widget.model.set_sort_state(
                            self.sort_bys, self.sort_dirs, self._active_header_filter_map(), self.selected_positions
                        )
                        self.table_widget.header.viewport().update()
                        self.table_widget.frozen_header.viewport().update()
                    self._schedule_view_save()
                    self._run_query(reset_page=True)
        finally:
            self._dispose_dialog(dlg)

    def _open_columns(self) -> None:
        dlg = ColumnsDialog(
            self.all_cols,
            self.visible_keys,
            privacy=self._privacy(),
            simplify_roles=self.simplify_roles,
            parent=self,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                prev_vis = list(self.visible_keys)
                prev_vis_roles = {k[5:] for k in prev_vis if k.startswith("role:")}
                self.visible_keys, self.simplify_roles = dlg.result_columns()
                removed_keys = set(prev_vis) - set(self.visible_keys)
                if removed_keys:
                    rm_sort_keys: set[str] = set(removed_keys)
                    for rk in removed_keys:
                        self.col_filters.pop(rk, None)
                        c = self.col_by_key.get(rk)
                        if c is not None and c.server:
                            rm_sort_keys.add(c.server)
                    if any(sk in rm_sort_keys for sk in self.sort_bys):
                        self.sort_bys = [sk for sk in self.sort_bys if sk not in rm_sort_keys] or ["proj_ca"]
                        self.sort_dirs = {sk: self.sort_dirs.get(sk, "desc") for sk in self.sort_bys}
                now_vis_roles = {k[5:] for k in self.visible_keys if k.startswith("role:")}
                removed_roles = prev_vis_roles - now_vis_roles
                if removed_roles:
                    self.target_roles = [r for r in self.target_roles if r not in removed_roles]
                self._sync_filter_badges()
                self._apply_theme_and_zoom()
                self._refresh_table_structure()
                self._schedule_view_save()
                self._run_query(reset_page=False)
        finally:
            self._dispose_dialog(dlg)

    def _open_import_csv(self) -> None:
        dlg = ExportCsvDialog(self.state, self)
        try:
            dlg.exec()
            if dlg.changed:
                self.status = self.state.status_payload()
                self._sync_export_button()
                if self.state.active_export is not None and self.scope == "my_club":
                    self.scope = "all"
                    self._sync_header_and_controls()
                    if str(self._privacy().get("attribute_masking_mode") or "off").strip().lower() != "off":
                        self._refresh_table_structure()
                self._run_query(reset_page=True)
        finally:
            self._dispose_dialog(dlg)

    def _set_modal_backdrop(self, visible: bool) -> None:
        if not hasattr(self, "modal_backdrop"):
            return
        if visible:
            cw = self.centralWidget()
            if cw is not None:
                self.modal_backdrop.setGeometry(cw.rect())
            self.modal_backdrop.raise_()
            self.modal_backdrop.show()
        else:
            self.modal_backdrop.hide()

    def _open_settings(self) -> None:
        self.status = self.state.status_payload()
        dlg: SettingsDialog | None = None
        try:
            dlg = SettingsDialog(self.state, self.status, self._palette, self)
            dlg.settingsApplied.connect(self._on_settings_applied)
            self._set_modal_backdrop(True)
            dlg.exec()
        except Exception as exc:
            self._set_modal_backdrop(False)
            if hasattr(self.state, "record_runtime_error"):
                self.state.record_runtime_error("OpenSettings", exc)
            QMessageBox.critical(self, "Failed to Open Settings", str(exc))
        finally:
            self._set_modal_backdrop(False)
            if dlg is not None:
                self._dispose_dialog(dlg)

    def _on_settings_applied(self, new_status: dict[str, Any]) -> None:
        old_mode = str(self.status.get("config", {}).get("dwrs", {}).get("rating_mode", "strict"))
        new_mode = str(new_status.get("config", {}).get("dwrs", {}).get("rating_mode", "strict"))
        pos_modes = ("strict", "positional_blank")
        if (old_mode in pos_modes) != (new_mode in pos_modes):
            self.simplify_roles = new_mode in pos_modes
        self.status = new_status
        self._stats_req_id += 1
        self._adv_stats_dataset = None
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.clear_view_buffers()
            self._stats_buffers_cleared = True
        self._clubs_req_id += 1
        self._clubs_dataset = None
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.clear_view_buffers()
            self._clubs_buffers_cleared = True
        self._rebuild_col_catalog()
        self._reparse_unit_col_filters()
        self._apply_theme_and_zoom()
        self._sync_header_and_controls()
        self._refresh_table_structure()
        self.table_widget.set_scroll_speed(self.main_scroll_speed)
        self.drawer.set_scroll_speed(self.drawer_scroll_speed)
        if self._active_drawer_uid is not None and self.drawer.isVisible():
            self._open_player_drawer(self._active_drawer_uid)
        self.update_banner.apply_palette(self._palette)
        if getattr(self, "_last_update_snap", None):
            self._sync_update_indicator(self._last_update_snap)
        if hasattr(self, "btn_positions"):
            self._sync_filter_badges()
        self._run_query(reset_page=False)
        if self._active_tab == "statistics" and self.status.get("save"):
            self._ensure_stats_loaded_async()
        if self._active_tab == "clubs" and self.status.get("save"):
            self._ensure_clubs_loaded_async()
        self._show_toast("Settings & formulas applied")

    def _open_configs(self) -> None:
        dlg = ConfigsDialog(self.state, self._current_view_snapshot, self)
        dlg.profileLoaded.connect(self._on_profile_loaded)
        dlg.profilesChanged.connect(self._on_profiles_changed)
        try:
            dlg.exec()
        finally:
            self._dispose_dialog(dlg)

    def _on_profiles_changed(self) -> None:
        self.status = self.state.status_payload()
        self._sync_header_and_controls()

    def _on_profile_loaded(self, res: dict[str, Any]) -> None:
        self.status = res.get("state") or self.state.status_payload(include_auto=True)
        self._stats_req_id += 1
        self._adv_stats_dataset = None
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.clear_view_buffers()
            self._stats_buffers_cleared = True
        if hasattr(self.state, "release_stats_cache"):
            self.state.release_stats_cache()
        self._clubs_req_id += 1
        self._clubs_dataset = None
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.clear_view_buffers()
            self._clubs_buffers_cleared = True
        if hasattr(self.state, "release_clubs_cache"):
            self.state.release_clubs_cache()
        prof = res.get("profile") or {}
        self._rebuild_col_catalog()
        self._apply_view_dict(prof, reset_missing=True)
        self._apply_theme_and_zoom()
        self._sync_header_and_controls()
        self._refresh_table_structure()
        self._schedule_view_save()
        self._run_query(reset_page=True)
        if self._active_tab == "statistics" and self.status.get("save"):
            self._ensure_stats_loaded_async()
        if self._active_tab == "clubs" and self.status.get("save"):
            self._ensure_clubs_loaded_async()
        self._show_toast(f"Loaded config '{res.get('name', '')}'")

    def _open_setup(self, _checked: bool = False, *, first_run: bool = False) -> None:
        dlg = SetupWizardDialog(self.state, self.state.setup_payload(), self, first_run=first_run)
        dlg.setupSaved.connect(lambda st, d=dlg: self._on_setup_saved(st, silent=bool(getattr(d, "_skipped_silent", False))))
        mutated = False
        try:
            dlg.exec()
            mutated = bool(getattr(dlg, "_mutated_setup", False))
        finally:
            self._dispose_dialog(dlg)
        if mutated and not self._closing:
            self.status = self.state.status_payload()
            self._sync_header_and_controls()
            self._update_match_status()
            if self._active_drawer_uid is not None and self.drawer.isVisible():
                self._open_player_drawer(self._active_drawer_uid)

    def _on_setup_saved(self, new_status: dict[str, Any], *, silent: bool = False) -> None:
        self.status = new_status
        self._sync_header_and_controls()
        self._update_match_status()
        if self._active_drawer_uid is not None and self.drawer.isVisible():
            self._open_player_drawer(self._active_drawer_uid)
        if silent:
            return
        if self.status.get("save"):
            self._show_toast("Setup settings updated")
        else:
            self._show_toast("Setup paths saved — choose a .fm save to load")

    def _open_updates(self) -> None:
        if self._updates_dialog is not None:
            return
        self.update_banner.dismiss()
        dlg = UpdatesDialog(self.state, self)
        self._updates_dialog = dlg
        dlg.restartRequested.connect(self._restart_app_now)
        try:
            dlg.exec()
        finally:
            self._updates_dialog = None
            self._dispose_dialog(dlg)
        self._sync_update_indicator(self.state.updates_status())

    def _open_report_bug(
        self,
        _checked: bool = False,
        *,
        prefill_category: str = "",
        prefill_title: str = "",
        prefill_description: str = "",
    ) -> None:
        self.status = self.state.status_payload()
        dlg = ReportBugDialog(
            self.state,
            self.status,
            zoom_pct=self.zoom_pct,
            prefill_category=prefill_category,
            prefill_title=prefill_title,
            prefill_description=prefill_description,
            parent=self,
        )
        try:
            dlg.exec()
        finally:
            self._dispose_dialog(dlg)

    def _restart_app_now(self) -> None:
        self._persist_view_state()
        try:
            spawn_restarted_app()
        except Exception as exc:
            QMessageBox.warning(self, "Restart Failed", f"Could not relaunch automatically:\n{exc}\n\nPlease reopen app.py manually.")
            return
        self.close()

    def _export_csv(self, *, all_roles: bool) -> None:
        if not self.status.get("save"):
            QMessageBox.information(self, "No Save Loaded", "Load a save file before exporting CSV.")
            return
        is_sl = self._active_tab == "shortlist"
        default_name = (
            "fm27_shortlist_all79.csv" if (is_sl and all_roles)
            else "fm27_shortlist.csv" if is_sl
            else ("fm27_players_all79.csv" if all_roles else "fm27_players.csv")
        )
        try:
            exp_dir = core_ui.ensure_export_subdir("shortlists" if is_sl else "players")
            suggested = str(exp_dir / default_name)
        except OSError:
            suggested = default_name
        out_path, _ = QFileDialog.getSaveFileName(self, "Export Filtered Players to CSV", suggested, "CSV Files (*.csv)")
        if not out_path:
            return
        try:
            params = self._build_query_params(for_export=True)
            res = self.state.query(params, full_roles=all_roles, cancel_existing=False)
            extra_roles = [str(r) for r in (params.get("roles") or [])]
            core_analyze.write_csv(
                res["rows"],
                Path(out_path),
                all_roles,
                self.state.engine,
                self.currency,
                self._eur_rate(),
                extra_roles,
            )
            self._show_toast(f"Exported {len(res['rows']):,} players to {Path(out_path).name}")
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))

    # ── View Persistence & Toast ─────────────────────────────────────
    def _current_view_snapshot(self) -> dict[str, Any]:
        search_txt = self.le_search.text().strip() if hasattr(self, "le_search") else self._search_text
        return {
            "visible": list(self.visible_keys),
            "target_roles": list(self.target_roles),
            "col_widths": dict(self.col_widths),
            "width_mode": self.width_mode,
            "freeze_first": self.freeze_first,
            "simplify_roles": self.simplify_roles,
            "currency": self.currency,
            "zoom": self.zoom_pct,
            "main_scroll_speed": self.main_scroll_speed,
            "drawer_scroll_speed": self.drawer_scroll_speed,
            "sort_bys": list(self.sort_bys),
            "sort_dirs": dict(self.sort_dirs),
            "col_filters": copy.deepcopy(self.col_filters),
            "adv_filters": copy.deepcopy(self.adv_filters),
            "qf_fields": dict(self.qf_fields),
            "query": {
                "scope": self.scope,
                "pos": self._pos_spec_str(),
                "search": search_txt,
                "roles": list(self.target_roles),
            },
        }

    def _schedule_view_save(self) -> None:
        self._view_save_timer.start()

    def _persist_view_state(self) -> None:
        try:
            self._view_rev += 1
            self.state.remember_view({
                "client": self._client_id,
                "revision": self._view_rev,
                "view": self._current_view_snapshot(),
            })
        except Exception:
            pass

    def _show_toast(self, text: str) -> None:
        self.toast_lbl.setText(text)
        self.toast_lbl.adjustSize()
        cw = self.centralWidget()
        if cw:
            x = max(12, cw.width() - self.toast_lbl.width() - 18)
            y = max(12, cw.height() - self.toast_lbl.height() - 16)
            self.toast_lbl.move(x, y)
        self.toast_lbl.raise_()
        self.toast_lbl.show()
        self._toast_timer.start()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        et = event.type()
        if et == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._flush_pending_bg_timers()
                self._schedule_bg_trim(minimized=True, stage=1)
            elif not self._is_backgrounded():
                self._cancel_bg_trim()
                self._maybe_restore_stats_workspace()
        elif et == QEvent.Type.WindowDeactivate:
            if self._is_backgrounded():
                self._flush_pending_bg_timers()
                self._schedule_bg_trim(minimized=self.isMinimized(), stage=1)
        elif et == QEvent.Type.WindowActivate:
            self._cancel_bg_trim()
            if not self.isMinimized():
                self._maybe_restore_stats_workspace()

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        if self.isMinimized() or not self.isVisible():
            self._flush_pending_bg_timers()
            self._schedule_bg_trim(minimized=True, stage=1)

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)
        cw = self.centralWidget()
        if cw and self.overlay.isVisible():
            self.overlay.setGeometry(cw.rect())
        if cw and hasattr(self, "modal_backdrop") and self.modal_backdrop.isVisible():
            self.modal_backdrop.setGeometry(cw.rect())
        if hasattr(self, "update_banner") and self.update_banner.isVisible():
            self.update_banner.reposition()
        if self.width_mode == "fit":
            self.table_widget.apply_column_widths("fit", self.col_widths)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._drawer_open_gen += 1
        if hasattr(self.state, "clear_facepack_callbacks"):
            self.state.clear_facepack_callbacks()
        hide_tooltip_now()
        self._mem_trim_timer.stop()
        self._cancel_bg_trim()
        app_inst = QApplication.instance()
        if isinstance(app_inst, QGuiApplication):
            try:
                app_inst.applicationStateChanged.disconnect(self._on_app_state_changed)
            except (RuntimeError, TypeError):
                pass
        self._search_timer.stop()
        self._view_save_timer.stop()
        self._toast_timer.stop()
        if hasattr(self, "clubs_workspace"):
            self.clubs_workspace.clear_view_buffers()
        if hasattr(self, "stats_workspace"):
            self.stats_workspace.clear_view_buffers()
        self._chunk_queue.clear()
        self._pending_query_params.clear()
        self._chunk_worker = None
        if hasattr(self.state, "_cancel_inflight_query"):
            try:
                self.state._cancel_inflight_query()
            except Exception:
                pass
        if hasattr(self.state, "set_on_exports_changed"):
            self.state.set_on_exports_changed(None)
        if hasattr(self.state, "set_on_updates_changed"):
            self.state.set_on_updates_changed(None)
        if hasattr(self, "update_banner"):
            self.update_banner.dismiss()
        self._persist_view_state()
        if hasattr(self.state, "stop_session_stats"):
            self.state.stop_session_stats()
        self.state.stop_watches()
        for w in list(self._old_workers):
            for sig_name in ("queryDone", "queryFailed", "chunkLoaded", "chunkFailed", "saveLoaded", "saveFailed", "exportDone", "exportFailed", "statsLoaded", "statsFailed", "clubsLoaded", "clubsFailed", "finished"):
                sig = getattr(w, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except (RuntimeError, TypeError):
                        pass
            if w.isRunning():
                w.wait(2000)
            if w.isRunning():
                _DETACHED_MAIN_WORKERS.add(w)
                w.finished.connect(lambda _w=w: (_DETACHED_MAIN_WORKERS.discard(_w), _w.deleteLater()))
        self._old_workers.clear()
        super().closeEvent(event)

