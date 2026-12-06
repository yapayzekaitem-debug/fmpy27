# language: Python 3.11+, file: logic/tests/test_ux_polish.py, target: Unit & Qt tests for reactive hover-overlay dismissal, fast initial PlayerDrawer opening, and cross-view LOAN indicators
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

LOGIC_DIR = Path(__file__).resolve().parents[1]
if str(LOGIC_DIR) not in sys.path:
    sys.path.insert(0, str(LOGIC_DIR))

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QToolTip, QWidget

from qt_ui.drawer import PlayerDrawer, PlayerPitchFamiliarityWidget, _TwoColGridWidget, _WageHoverLabel, _WagePeriodPopup
from qt_ui.table_model import PlayerCellDelegate, PlayerTableModel, ROLE_ON_LOAN, ROLE_SHORTLISTED
from qt_ui.theme import (
    ReactiveTooltipFilter,
    hide_tooltip_if_left,
    hide_tooltip_now,
    install_reactive_tooltip_filter,
    loan_badge_colors,
    paint_name_with_loan_badge,
    resolve_palette,
)
from qt_ui.columns import build_col_catalog
from setup_helper import FacepackResolver


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class TestReactiveHoverOverlays(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_app()

    def test_hide_tooltip_now_dismisses_in_zero_ms(self) -> None:
        w = QWidget()
        w.resize(200, 200)
        w.show()
        self.app.processEvents()
        try:
            for i in range(4):
                QToolTip.showText(QPoint(120, 120), f"Instant tip {i % 2}", w)
                self.app.processEvents()
                self.assertTrue(QToolTip.isVisible(), f"Tooltip failed to show on cycle {i}")
                hide_tooltip_now()
                self.app.processEvents()
                self.assertFalse(QToolTip.isVisible(), f"Tooltip lingered after hide_tooltip_now on cycle {i}")
        finally:
            w.close()
            w.deleteLater()
            self.app.processEvents()

    def test_reactive_tooltip_filter_install_idempotent_and_dismisses_on_wheel_and_leave(self) -> None:
        f1 = install_reactive_tooltip_filter(self.app)
        f2 = install_reactive_tooltip_filter(self.app)
        self.assertIsInstance(f1, ReactiveTooltipFilter)
        self.assertIs(f1, f2)

        w = QWidget()
        w.resize(160, 120)
        w.move(40, 40)
        w.show()
        self.app.processEvents()
        try:
            QToolTip.showText(QPoint(120, 120), "Hover tip", w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            # Simulate MouseButtonPress -> must dismiss immediately
            f1.eventFilter(w, QEvent(QEvent.Type.MouseButtonPress))
            self.app.processEvents()
            self.assertFalse(QToolTip.isVisible())

            # Simulate WindowDeactivate -> must dismiss immediately
            QToolTip.showText(QPoint(120, 120), "Hover tip 2", w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            f1.eventFilter(w, QEvent(QEvent.Type.WindowDeactivate))
            self.app.processEvents()
            self.assertFalse(QToolTip.isVisible())

            # Simulate Leave with cursor far away -> must dismiss immediately
            QToolTip.showText(QPoint(120, 120), "Hover tip 3", w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            with mock.patch("qt_ui.theme.QCursor.pos", return_value=QPoint(5000, 5000)):
                f1.eventFilter(w, QEvent(QEvent.Type.Leave))
            self.app.processEvents()
            self.assertFalse(QToolTip.isVisible())
        finally:
            w.close()
            w.deleteLater()
            self.app.processEvents()

    def test_pitch_map_leave_event_dismisses_tooltip_immediately(self) -> None:
        pal = resolve_palette({"theme": "oled"})
        pitch = PlayerPitchFamiliarityWidget()
        pitch.set_data({"ST (C)": 20, "GK": 1}, pal)
        pitch.show()
        self.app.processEvents()
        try:
            QToolTip.showText(QPoint(150, 150), "ST (C) · Natural (20 / 20)", pitch)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            pitch._hover_pos = "ST (C)"
            pitch.leaveEvent(QEvent(QEvent.Type.Leave))
            self.app.processEvents()
            self.assertIsNone(pitch._hover_pos)
            self.assertFalse(QToolTip.isVisible())
        finally:
            pitch.close()
            pitch.deleteLater()
            self.app.processEvents()

    def test_wage_period_popup_corridor_watch_and_immediate_dismiss(self) -> None:
        pal = resolve_palette({"theme": "oled"})
        host = QWidget()
        host.resize(300, 200)
        lbl = _WageHoverLabel(host)
        lbl.setText("Wage/yr: €1.0M ▾")
        lbl.set_popup_context(pal, "yearly")
        lbl.setGeometry(20, 20, 160, 26)
        host.show()
        self.app.processEvents()
        try:
            lbl._show_popup()
            self.app.processEvents()
            pop = lbl._popup
            self.assertIsNotNone(pop)
            assert pop is not None
            self.assertTrue(pop.isVisible())
            self.assertTrue(pop._watch_timer.isActive())

            # Cursor directly over label -> stays visible
            lbl_center = lbl.mapToGlobal(lbl.rect().center())
            with mock.patch("qt_ui.drawer.QCursor.pos", return_value=lbl_center), \
                 mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=host):
                pop._check_cursor()
                self.assertTrue(pop.isVisible())

            # Cursor directly over popup -> stays visible
            pop_center = pop.frameGeometry().center()
            with mock.patch("qt_ui.drawer.QCursor.pos", return_value=pop_center), \
                 mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=host):
                pop._check_cursor()
                self.assertTrue(pop.isVisible())

            # Cursor moves far away -> closes IMMEDIATELY & stops watcher timer (0 idle cost!)
            with mock.patch("qt_ui.drawer.QCursor.pos", return_value=QPoint(4000, 4000)), \
                 mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=host):
                pop._check_cursor()
                self.assertFalse(pop.isVisible())
                self.assertFalse(pop._watch_timer.isActive())

            # Reopen and verify modal dialog activation dismisses popup immediately
            lbl._show_popup()
            self.app.processEvents()
            self.assertTrue(pop.isVisible())
            other_win = QWidget()
            try:
                with mock.patch("qt_ui.drawer.QCursor.pos", return_value=lbl_center), \
                     mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=other_win):
                    pop._check_cursor()
                    self.assertFalse(pop.isVisible())
                    self.assertFalse(pop._watch_timer.isActive())
            finally:
                other_win.deleteLater()

            # Reopen and verify horizontal window drift (>24px) dismisses popup immediately
            lbl._show_popup()
            self.app.processEvents()
            self.assertTrue(pop.isVisible())
            pop.move(pop.x() + 260, pop.y())
            with mock.patch("qt_ui.drawer.QCursor.pos", return_value=lbl_center), \
                 mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=host):
                pop._check_cursor()
                self.assertFalse(pop.isVisible())

            # Reopen and verify flipped-above-label corridor keeps popup open while cursor over popup
            lbl._show_popup()
            self.app.processEvents()
            pop.move(lbl.mapToGlobal(QPoint(0, 0)).x(), lbl.mapToGlobal(QPoint(0, 0)).y() - pop.height() - 3)
            with mock.patch("qt_ui.drawer.QCursor.pos", return_value=pop.frameGeometry().center()), \
                 mock.patch("qt_ui.drawer.QApplication.activeWindow", return_value=host):
                pop._check_cursor()
                self.assertTrue(pop.isVisible())
        finally:
            lbl.hide_popup()
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_hide_tooltip_if_left_handles_screen_edge_overlap_and_true_leave(self) -> None:
        w = QWidget()
        w.resize(200, 120)
        w.move(80, 80)
        w.show()
        self.app.processEvents()
        try:
            QToolTip.showText(QPoint(120, 120), "Edge tip", w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            # Cursor moved outside w -> dismisses in 0 ms
            with mock.patch("qt_ui.theme.QCursor.pos", return_value=QPoint(4000, 4000)):
                hide_tooltip_if_left(w)
            self.app.processEvents()
            self.assertFalse(QToolTip.isVisible())

            # Cursor still inside w AND over QTipLabel -> preserved (no flicker on screen-edge clamp)
            QToolTip.showText(QPoint(120, 120), "Edge tip 2", w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            fake_tip = mock.MagicMock()
            fake_tip.metaObject.return_value.className.return_value = "QTipLabel"
            inside_pt = w.mapToGlobal(w.rect().center())
            with mock.patch("qt_ui.theme.QCursor.pos", return_value=inside_pt), \
                 mock.patch("qt_ui.theme.QApplication.widgetAt", return_value=fake_tip):
                hide_tooltip_if_left(w)
            self.app.processEvents()
            self.assertTrue(QToolTip.isVisible())
            hide_tooltip_now()
        finally:
            w.close()
            w.deleteLater()
            self.app.processEvents()


class TestNonBlockingFacepackAndFastDrawer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_app()

    def test_facepack_resolver_nonblocking_direct_and_async_xml(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Tier 1 direct image
            direct_png = root / "101.png"
            direct_png.write_bytes(b"\x89PNG\r\n\x1a\n")
            # Tier 2 non-identity XML mapping
            sub = root / "custom"
            sub.mkdir()
            xml_png = sub / "mapped_star.png"
            xml_png.write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "config.xml").write_text(
                '<record><list id="maps">'
                '<record from="custom/mapped_star" to="graphics/pictures/person/202/portrait"/>'
                '</list></record>',
                encoding="utf-8",
            )

            res = FacepackResolver()
            # Direct hit returns synchronously without pending XML build
            fp1, pend1 = res.resolve_nonblocking(str(root), 101)
            self.assertEqual(fp1, direct_png)
            self.assertFalse(pend1)

            # XML-mapped miss triggers async build once and fires ready callback
            done_ev = threading.Event()
            fp2, pend2 = res.resolve_nonblocking(str(root), 202, on_ready=done_ev.set)
            if pend2:
                self.assertIsNone(fp2)
                self.assertTrue(done_ev.wait(timeout=5.0), "Async XML build callback did not fire")
                fp2_ready, pend2_ready = res.resolve_nonblocking(str(root), 202)
                self.assertFalse(pend2_ready)
                self.assertEqual(fp2_ready, xml_png)
            else:
                self.assertEqual(fp2, xml_png)

            # Unknown UID returns (None, False) immediately once built
            fp3, pend3 = res.resolve_nonblocking(str(root), 999999)
            self.assertIsNone(fp3)
            self.assertFalse(pend3)

            # Clear resets state cleanly
            res.clear()
            self.assertFalse(res._xml_built)

    def test_drawer_grid_deferred_roles_and_loan_pill(self) -> None:
        pal = resolve_palette({"theme": "oled"})
        drawer = PlayerDrawer()
        roles_meta = [
            {"id": "AF", "name": "Advanced Forward", "phase": "ip"},
            {"id": "CF", "name": "Complete Forward", "phase": "ip"},
            {"id": "PF", "name": "Pressing Forward", "phase": "oop"},
        ]
        drawer.set_context(palette=pal, currency="EUR", eur_rate=1.18, privacy={}, roles=roles_meta)
        try:
            detail = {
                "uid": 777,
                "name": "Loaned Wonderkid",
                "age": 19,
                "club": "Levante UD",
                "on_loan": True,
                "loan_parent_club": "Real Madrid",
                "positions": "ST",
                "ca": 135,
                "pa": 182,
                "value_num": 18_000_000,
                "wage_wk_num": 40_000,
                "wage_yr_num": 2_080_000,
                "left_foot": 14,
                "right_foot": 20,
                "nation_keys": ["ES"],
                "attrs": {"Finishing": 20, "Pace": 18, "Determination": 16},
                "strict_scores": {"ST": 82.5, "AM/W": 75.0},
                "pos_ratings": {"ST (C)": 20, "AM (L)": 15},
                "all_scores": {},
                "roles_deferred": True,
                "skills": ["Places Shots"],
                "extra": {},
            }
            drawer.show_player(detail, None, raw_mode=True)
            self.app.processEvents()
            # Loan indicator visible with parent club
            self.assertFalse(drawer._loan_lbl.isHidden())
            self.assertIn("On loan", drawer._loan_lbl.text())
            self.assertIn("Real Madrid", drawer._loan_lbl.text())
            # Deferred roles keeps empty warning hidden until roles arrive
            self.assertTrue(drawer._roles_empty.isHidden())
            self.assertEqual(len(drawer._roles_lbl._rows), 0)

            # Stale UID update must be ignored
            drawer.set_roles_scores(888, {"AF": 99.0})
            self.assertEqual(len(drawer._roles_lbl._rows), 0)

            # Matching UID populates roles grid cleanly
            drawer.set_roles_scores(777, {"AF": 84.2, "CF": 80.1, "PF": 78.9})
            self.assertFalse(drawer._roles_lbl.isHidden())
            self.assertTrue(drawer._roles_empty.isHidden())
            self.assertEqual(len(drawer._roles_lbl._rows), 2)

            # Paint grid into offscreen QImage (must not raise at any width, incl. masked bands & narrow widths)
            masked_detail = dict(
                detail,
                uid=779,
                is_masked=True,
                attrs={"Finishing": "18-20", "Pace": "20", "Crossing": "12-15", "Heading": "—"},
            )
            drawer.show_player(masked_detail, None, raw_mode=True)
            for test_w in (24, 60, 180, 460):
                for _ac, _at, agrid in drawer._attr_slots:
                    if not _ac.isHidden() and agrid.height() > 0:
                        agrid.resize(test_w, agrid.height())
                        img = QImage(test_w, max(20, agrid.height()), QImage.Format.Format_ARGB32)
                        agrid.render(img)

            # Long parent club name at 130% zoom must NEVER overflow drawer horizontally!
            long_detail = dict(
                detail,
                uid=780,
                on_loan=True,
                loan_parent_club="Club Atlético Independiente de Avellaneda",
            )
            drawer.resize(525, 760)
            drawer.set_context(palette=resolve_palette({"theme": "daylight"}), currency="EUR", eur_rate=1.18, privacy={}, roles=roles_meta, zoom_pct=130)
            # _apply_static_styles inside set_context must re-style _loan_lbl immediately
            self.assertIn("#36587a", drawer._loan_lbl.styleSheet())
            drawer.show_player(long_detail, None, raw_mode=True)
            drawer.show()
            self.app.processEvents()
            self.assertLessEqual(
                drawer.body.width(),
                drawer.scroll.viewport().width() + 2,
                f"Long parent club overflowed drawer: body={drawer.body.width()} viewport={drawer.scroll.viewport().width()}",
            )

            # Switching to non-loaned player hides loan pill and clears text
            detail2 = dict(detail, uid=778, name="Permanent Star", on_loan=False, loan_parent_club="")
            drawer.show_player(detail2, None, raw_mode=True)
            self.assertTrue(drawer._loan_lbl.isHidden())
            self.assertEqual(drawer._loan_lbl.text(), "")
        finally:
            drawer._on_close()
            drawer.deleteLater()
            self.app.processEvents()


class TestLoanIndicatorRendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_app()

    def test_table_model_loan_role_tooltip_and_pure_display_name(self) -> None:
        all_cols, _ = build_col_catalog([])
        cols = [c for c in all_cols if c.key in ("name", "club", "age", "on_loan")]
        mdl = PlayerTableModel()
        pal = resolve_palette({"theme": "oled"})
        mdl.set_theme_context(pal, currency="EUR", eur_rate=1.18, simplify_roles=True, height_unit="cm")
        mdl.set_columns_and_rows(
            cols,
            [
                {"uid": 1, "name": "Pedro Loan", "club": "Levante", "age": 20, "on_loan": "Yes", "loan_parent_club": "Barcelona"},
                {"uid": 2, "name": "Carlos Owned", "club": "Levante", "age": 24, "on_loan": "", "loan_parent_club": ""},
            ],
        )
        idx_loan = mdl.index(0, 0)
        idx_perm = mdl.index(1, 0)
        # DisplayRole remains pure player name (never corrupts copy/search/export!)
        self.assertEqual(mdl.data(idx_loan, Qt.ItemDataRole.DisplayRole), "Pedro Loan")
        self.assertEqual(mdl.data(idx_perm, Qt.ItemDataRole.DisplayRole), "Carlos Owned")
        # ROLE_ON_LOAN flags only the loaned player
        self.assertTrue(mdl.data(idx_loan, ROLE_ON_LOAN))
        self.assertFalse(mdl.data(idx_perm, ROLE_ON_LOAN))
        # Name tooltip shows parent club for loaned player, None for non-loaned
        tip_loan = mdl.data(idx_loan, Qt.ItemDataRole.ToolTipRole)
        self.assertIsNotNone(tip_loan)
        self.assertIn("Barcelona", str(tip_loan))
        self.assertIsNone(mdl.data(idx_perm, Qt.ItemDataRole.ToolTipRole))

    def test_paint_name_with_loan_badge_across_widths_and_themes(self) -> None:
        for theme_key in ("oled", "daylight"):
            pal = resolve_palette({"theme": theme_key})
            for sel in (False, True):
                fg, bg, bd = loan_badge_colors(pal, selected=sel)
                self.assertTrue(fg.isValid() and bg.isValid() and bd.isValid())
                for width in (0, 20, 30, 55, 95, 160, 260):
                    img = QImage(max(width, 40), 34, QImage.Format.Format_ARGB32)
                    img.fill(QColor(pal["bg"]))
                    p = QPainter(img)
                    orig_col = QColor("#123456")
                    p.setPen(orig_col)
                    f = QFont("Segoe UI")
                    f.setPixelSize(13)
                    f.setBold(True)
                    paint_name_with_loan_badge(
                        p,
                        QRect(4, 0, max(0, width - 8), 34),
                        "Alejandro González Rodríguez",
                        f,
                        QColor(pal["text_strong"]),
                        pal,
                        is_on_loan=True,
                        selected=sel,
                    )
                    # Painter state must never leak outside paint_name_with_loan_badge
                    self.assertEqual(p.pen().color(), orig_col)
                    p.end()

            # Empty text & tiny height must render safely without clipping or negative rect errors
            for txt_case, h_case in (("", 28), ("—", 28), ("Short", 8)):
                img = QImage(160, max(h_case, 12), QImage.Format.Format_ARGB32)
                img.fill(QColor(pal["bg"]))
                p = QPainter(img)
                f = QFont("Segoe UI")
                f.setPixelSize(12)
                paint_name_with_loan_badge(
                    p,
                    QRect(4, 0, 152, h_case),
                    txt_case,
                    f,
                    QColor(pal["text_strong"]),
                    pal,
                    is_on_loan=True,
                    align=int(Qt.AlignmentFlag.AlignCenter),
                )
                p.end()


if __name__ == "__main__":
    unittest.main()
