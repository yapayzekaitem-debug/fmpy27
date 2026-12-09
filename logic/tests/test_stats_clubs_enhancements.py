from __future__ import annotations

import json
import math
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

LOGIC_DIR = Path(__file__).resolve().parents[1]
if str(LOGIC_DIR) not in sys.path:
    sys.path.insert(0, str(LOGIC_DIR))

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton

import analyze as core_analyze
import save_importer
import stats_engine as se
import ui as core_ui
from compact_store import CompactPlayerStore
import qt_ui.clubs_view as cv
import qt_ui.columns as qcols
import qt_ui.dialogs as dlgs
import qt_ui.stats_view as sv
import qt_ui.theme as theme


_APP = QApplication.instance() or QApplication([])


def _make_iso_qsettings(tmp_dir: str):
    ini_path = os.path.join(tmp_dir, "isolated_fmpy27.ini")

    class _IsoQSettings(QSettings):
        def __init__(self, *args, **kwargs):
            super().__init__(ini_path, QSettings.Format.IniFormat)

    return _IsoQSettings


def _make_synthetic_store() -> CompactPlayerStore:
    """Build a tiny real Rust CompactPlayerStore with men/women clubs, multi-pos players, and match stats."""
    from array import array
    from compact_store import _COL_POS
    from dwrs import ATTR_LIST, POS_INDEX

    base_attr_blob = bytes([12] * len(ATTR_LIST))
    n_schema = max(_COL_POS.values()) + 1

    def _build_row(
        uid: int, name: str, age: int, club: str, cuid: int | None, crep: int, is_free: int,
        pos_map: dict[str, int], ca: int, pa: int, rep_c: int, val_num: int, wage_wk: int,
        cend: str, ht: int, caps: int, apps: int, goals: int, ast: int, avgr: float | None, gender_v: int | None,
    ) -> tuple:
        r: list = [None] * n_schema
        r[_COL_POS["uid"]] = uid
        r[_COL_POS["save_uid"]] = uid
        r[_COL_POS["name"]] = name
        r[_COL_POS["age"]] = age
        r[_COL_POS["birth_date"]] = f"{2026 - age}-01-01"
        r[_COL_POS["club"]] = club
        r[_COL_POS["club_uid"]] = cuid
        r[_COL_POS["club_reputation"]] = crep
        r[_COL_POS["is_free"]] = is_free
        r[_COL_POS["gender"]] = gender_v
        r[_COL_POS["nation_ids"]] = json.dumps([139])
        r[_COL_POS["hg_nation_ids"]] = "[]"
        r[_COL_POS["hg_club_uids"]] = "[]"
        r[_COL_POS["height_num"]] = ht
        r[_COL_POS["left_foot"]] = 15
        r[_COL_POS["right_foot"]] = 18
        r[_COL_POS["on_loan"]] = 0
        r[_COL_POS["value_num"]] = val_num
        r[_COL_POS["wage_wk_num"]] = wage_wk
        r[_COL_POS["contract_end_str"]] = cend
        r[_COL_POS["squad_status"]] = "Squad Player"
        r[_COL_POS["caps"]] = caps
        r[_COL_POS["apps"]] = apps
        r[_COL_POS["goals"]] = goals
        r[_COL_POS["assists"]] = ast
        r[_COL_POS["avg_rating"]] = avgr
        r[_COL_POS["ca"]] = ca
        r[_COL_POS["pa"]] = pa
        for pk in ("prof", "amb", "pres", "cons", "imp_m", "inj", "loyalty", "adaptability", "sportsmanship", "temperament", "controversy", "versatility", "dirtiness"):
            if pk in _COL_POS:
                r[_COL_POS[pk]] = 15
        r[_COL_POS["rep_current"]] = rep_c
        r[_COL_POS["rep_home"]] = rep_c
        r[_COL_POS["rep_world"]] = rep_c
        r[_COL_POS["rep_bucket"]] = 100
        r[_COL_POS["attr_vec"]] = base_attr_blob
        pt = [1] * len(POS_INDEX)
        for plbl, pv in pos_map.items():
            if plbl in POS_INDEX:
                pt[POS_INDEX[plbl]] = pv
        r[_COL_POS["pos_tuple"]] = bytes(pt)
        r[_COL_POS["dev_inputs"]] = struct.pack("<14h", *([0] * 14))
        r[_COL_POS["skill_ids"]] = b""
        return tuple(r)

    rows = [
        _build_row(1, "Alpha GK", 24, "Test FC", 100, 6000, 0, {"GK": 20}, 130, 145, 7000, 5000000, 10000, "2027-06-30", 188, 12, 10, 0, 1, 7.1, 0),
        _build_row(2, "Beta Striker", 20, "Test FC", 100, 6000, 0, {"ST (C)": 20}, 140, 175, 7500, 12000000, 20000, "2026-10-01", 182, 5, 22, 15, 4, 7.4, 0),
        _build_row(3, "Gamma DualPos", 22, "Test FC", 100, 6000, 0, {"D (C)": 18, "ST (C)": 18}, 180, 185, 8000, 25000000, 35000, "2028-06-30", 190, 20, 25, 10, 5, 7.5, 1),
        _build_row(4, "Delta NoPos", 27, "Women United", 200, 5500, 0, {}, 110, 120, 5000, 1000000, 4000, "2027-06-30", 170, 3, 18, 2, 3, 6.9, 1),
        _build_row(5, "Epsilon Mid", 19, "Women United", 200, 5500, 0, {"M (C)": 19}, 115, 155, 5200, 2000000, 5000, "2026-09-15", 168, 2, 20, 4, 8, 7.2, 1),
        _build_row(6, "Zeta UnknownG", 25, "Women United", 200, 5500, 0, {"AM (L)": 18, "ST (C)": 17}, 170, 175, 6500, 8000000, 12000, "2029-06-30", 174, 8, 24, 9, 7, 7.3, None),
        _build_row(7, "Free Agent", 28, "", None, 0, 1, {"D (L)": 18}, 150, 155, 6000, 0, 0, "", 180, 10, 0, 0, 0, None, 0),
    ]
    store = CompactPlayerStore.from_rows(rows, {"game_date": "2026-07-01", "stats_ready": "1"})
    u_arr = array("q", [1, 2, 3, 4, 5, 6])
    n_f = 56
    f_arr = array("H", [0] * (len(u_arr) * n_f))
    for i in range(len(u_arr)):
        base = i * n_f
        f_arr[base + 0] = 900 + i * 100
        f_arr[base + 1] = 10 + i
        f_arr[base + 3] = 10 + i
        f_arr[base + 4] = (10 + i) * 72
        f_arr[base + 11] = i + 1
        f_arr[base + 12] = i
    store.attach_stats_raw(u_arr, f_arr, 10)
    return store


class TestPositionAndBoundParsing(unittest.TestCase):
    def test_parse_position_specs_bidirectional_and_multipos(self) -> None:
        self.assertEqual(core_analyze.parse_position_specs("d (c):18"), {"D (C)": 18})
        self.assertEqual(core_analyze.parse_position_specs("D(C):15,WB(L),ST(C)"), {"D (C)": 15, "WB (L)": 15, "ST (C)": 15})
        self.assertEqual(core_analyze.parse_position_specs("STC"), {"ST (C)": 15})
        self.assertEqual(core_analyze.parse_position_specs("D (RL)"), {"D (L)": 15, "D (R)": 15})
        self.assertEqual(core_analyze.parse_position_specs("AM (RLC):16"), {"AM (L)": 16, "AM (C)": 16, "AM (R)": 16})
        # Order-independent duplicate merge keeps min()
        self.assertEqual(core_analyze.parse_position_specs("D (C):18,DC:12"), {"D (C)": 12})
        self.assertEqual(core_analyze.parse_position_specs("DC:12,D (C):18"), {"D (C)": 12})
        # Invalid :rating suffixes rejected consistently across all helpers
        for bad in ("ST (C):99", "ST (C):0", "ST (C):abc", ",,,", "XYZ"):
            self.assertEqual(core_analyze.parse_position_specs(bad), {}, f"failed for {bad}")
            self.assertEqual(dlgs.parse_position_spec_str(bad), {}, f"failed for {bad}")
            self.assertEqual(dlgs._parse_stats_shorthand_positions(bad), set(), f"failed for {bad}")
        # Shorthand <-> canonical parity
        self.assertEqual(dlgs._parse_stats_shorthand_positions("D (RL), AM (C):17"), {"DL", "DR", "AMC"})
        self.assertEqual(dlgs.parse_position_spec_str("d (c):18, AM (RLC):15"), {"D (C)": 18, "AM (L)": 15, "AM (C)": 15, "AM (R)": 15})

    def test_money_and_qf_bound_parsing_edge_cases(self) -> None:
        # 0,500M must parse as 0.5M (500K), NOT 500M
        half_m = qcols.parse_money_bound("0,500M", "EUR", 1.18)
        self.assertIsNotNone(half_m)
        self.assertAlmostEqual(half_m, 500_000.0 / 1.18, places=1)
        # Dev% with trailing %, non-breaking space, unicode minus, multi-dot thousands, inverted bounds
        cf = qcols.qf_fields_to_col_filters(
            {
                "dev_min": "55%",
                "age_min": "28",
                "age_max": "20",
                "col:caps:min": "1\u00a0500",
                "col:goals:min": "0",
                "col:assists:min": "abc",
            },
            currency="EUR",
            eur_rate=1.18,
            height_unit="cm",
        )
        self.assertEqual(cf["dev_pct"], {"min": 55.0})
        self.assertEqual(cf["age"], {"min": 20.0, "max": 28.0})
        self.assertEqual(cf["caps"], {"min": 1500.0})
        self.assertEqual(cf["goals"], {"min": 0.0})
        self.assertNotIn("assists", cf)

    def test_nation_codes_and_inline_flags_vn_ni_re_yt(self) -> None:
        self.assertEqual(core_analyze.nation_svg_key(90), "VN")
        self.assertEqual(core_analyze.nation_svg_key(111), "NI")
        self.assertEqual(core_analyze.nation_svg_key(230), "RE")
        self.assertEqual(core_analyze.nation_svg_key(231), "YT")
        for code in ("VN", "NI", "RE", "YT"):
            raw = core_ui._get_flag_svg_bytes(code)
            self.assertTrue(raw.startswith(b"<svg"), f"missing SVG for {code}")
            pm = theme.flag_pixmap(code, 20, 14)
            self.assertFalse(pm.isNull(), f"null flag_pixmap for {code}")
            self.assertIn(code, qcols.NATION_KEY_NAMES)
            self.assertIn(code, cv._NATION_TO_CONTINENT)


class TestBackendWireAndQuickFilterPersistence(unittest.TestCase):
    def test_clubs_meta_v2_wire_roundtrip_and_corruption(self) -> None:
        meta = b"CMET_TEST_PAYLOAD"
        extras = {101: {"stadium_cap": 42000, "training_fac": 16}, 202: {"parent_club": "Levante UD"}}
        wire = save_importer.pack_clubs_meta_v2_wire(meta, extras)
        m_out, ex_out = save_importer.unpack_clubs_meta_v2_wire(wire)
        self.assertEqual(m_out, meta)
        self.assertEqual(ex_out, extras)
        # Trailing garbage rejected
        self.assertEqual(save_importer.unpack_clubs_meta_v2_wire(wire + b"X"), (b"", {}))
        # Truncated rejected
        self.assertEqual(save_importer.unpack_clubs_meta_v2_wire(wire[:-3]), (b"", {}))
        # Corrupt extras_z fails closed
        bad_wire = b"FMCX" + struct.pack("<II", len(meta), 5) + meta + b"NOTZL"
        self.assertEqual(save_importer.unpack_clubs_meta_v2_wire(bad_wire), (b"", {}))
        # Non-finite float rejected by allow_nan=False
        with self.assertRaises(ValueError):
            save_importer.pack_clubs_meta_v2_wire(meta, {1: {"x": float("nan")}})

    def test_quick_filter_save_and_rule_count_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state = core_ui.AnalyzerState()
            with mock.patch.object(core_ui, "QUICK_FILTERS_DIR", tmp_dir):
                # Empty payload defaults scope to "all" (0 rules), vs_same_pos=None omitted
                state.save_quick_filter("EmptyOne", {"fields": {"age_min": [], "ca_min": float("nan")}, "vs_same_pos": None})
                items = {x["name"]: x["rules"] for x in state.list_quick_filters()}
                self.assertEqual(items["EmptyOne"], 0)
                loaded = state.load_quick_filter("EmptyOne")["filter"]
                self.assertEqual(loaded["scope"], "all")
                self.assertNotIn("vs_same_pos", loaded)

                # Rich stats preset with 0 bound, valid/invalid stat bounds, source_tab="stats", explicit exclude_women
                state.save_quick_filter("StatsRich", {
                    "source_tab": "stats",
                    "scope": "my_club",
                    "pos": "D (RL)",
                    "club_text": "Levante",
                    "nation_codes": ["ES", "BR"],
                    "vs_same_pos": False,
                    "adv_filters": {"gender_mode": "exclude_women", "free_transfer": True},
                    "fields": {"age_min": 0, "age_max": 23, "afCaMin": "120", "afCaMax": "160"},
                    "stat_filters": {
                        "goals_p90": {"min": "0.5"},
                        "xg_p90": {"min": "abc"},  # unparseable -> not counted
                        "not_a_real_stat": {"min": "1"},  # unknown -> not counted
                    },
                    "stat_pct_filters": {"avg_rating": {"min": "80th"}},
                })
                items = {x["name"]: x["rules"] for x in state.list_quick_filters()}
                # 2 field pairs (age + afCa) + 2 adv (gender_mode + free) + 1 raw stat + 1 pct stat + 1 scope + 1 pos + 1 club + 1 nation = 10
                self.assertEqual(items["StatsRich"], 10)
                loaded_s = state.load_quick_filter("StatsRich")["filter"]
                self.assertIs(loaded_s["vs_same_pos"], False)


class TestDialogsAndColumnsEditors(unittest.TestCase):
    def test_quick_filters_dialog_opens_and_locks_shortlist_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = core_ui.AnalyzerState()
            with mock.patch.object(core_ui, "QUICK_FILTERS_DIR", Path(tmp)):
                state.save_quick_filter("MyClubAttr", {
                    "scope": "my_club",
                    "pos": "D (C):16",
                    "fields": {"pace_min": "15", "age_max": "24"},
                    "adv_filters": {"foot_mode": "left"},
                })
                priv = {"attribute_masking_mode": "band_ranges", "mask_allow_own_club": True}
                # Previously crashed on open with AttributeError: _suppress_summary
                dlg = dlgs.QuickFiltersDialog(
                    state,
                    adv_filters={"gender_mode": "exclude_women"},
                    qf_fields={},
                    scope="shortlist",
                    pos_str="ST (C):15",
                    skills_catalog=[],
                    privacy=priv,
                    currency="EUR",
                )
                try:
                    self.assertEqual(dlg.cb_gender.currentData(), "exclude_women")
                    # Loading a my_club preset while on Shortlist must NOT unmask pace/foot
                    idx = dlg.cb_saved.findData("MyClubAttr")
                    self.assertGreaterEqual(idx, 0)
                    dlg.cb_saved.setCurrentIndex(idx)
                    dlg._load_saved_qf()
                    self.assertEqual(dlg._scope, "shortlist")
                    self.assertFalse(dlg._fields["pace_min"].isEnabled())
                    self.assertFalse(dlg.cb_foot.isEnabled())
                    saved_payload = dlg._collect_current(for_save=True)
                    self.assertEqual(saved_payload["scope"], "all")
                    self.assertEqual(saved_payload["source_tab"], "players")
                    self.assertNotIn("gender_mode", saved_payload["adv_filters"])
                finally:
                    dlg.close()
                    dlg.deleteLater()

    def test_expanded_stats_filters_dialog_archive_fow_and_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = core_ui.AnalyzerState()
            with mock.patch.object(core_ui, "QUICK_FILTERS_DIR", Path(tmp)):
                priv = {"attribute_masking_mode": "band_ranges", "mask_allow_own_club": True, "_hide_pressures": True}
                dlg = dlgs.ExpandedStatisticsFiltersDialog(
                    state,
                    adv_filters={"gender_mode": "all"},
                    qf_fields={},
                    stat_filters={"press_att_p90": {"min": "15"}, "goals_p90": {"min": "0.4"}},
                    stat_pct_filters={"press_pct": {"min": "70"}, "avg_rating": {"min": "80"}},
                    scope="my_club",
                    pos_str="D (RL)",
                    club_text="",
                    nation_codes=["TT"],
                    skills_catalog=[],
                    privacy=priv,
                    currency="EUR",
                )
                try:
                    self.assertEqual(dlg.cb_gender.currentData(), "all")
                    # Nation button escapes '&' -> '&&'
                    self.assertIn("&&", dlg.btn_nations.text())
                    # Multi-pos parsed into shorthand pills
                    self.assertEqual(dlg._selected_positions, {"DL", "DR"})
                    # Type garbage text in Tab 1 + valid text in Pace while scope=my_club, then switch to all
                    dlg._stat_raw_inputs["xg_p90"][0].setText("notanumber")
                    dlg._fields["pace_min"].setText("16")
                    dlg._set_combo(dlg.cb_scope, "all")
                    dlg._on_scope_changed()
                    self.assertFalse(dlg._fields["pace_min"].isEnabled())
                    self.assertEqual(dlg._fields["pace_min"].text(), "")
                    # Collect drops garbage "notanumber" AND preserves archive-blocked pressure filters!
                    res = dlg._collect_current(for_save=True)
                    self.assertNotIn("xg_p90", res["stat_filters"])
                    self.assertEqual(res["stat_filters"]["press_att_p90"], {"min": "15"})
                    self.assertEqual(res["stat_pct_filters"]["press_pct"], {"min": "70"})
                    self.assertEqual(res["source_tab"], "stats")
                    self.assertNotIn("gender_mode", res["adv_filters"])
                finally:
                    dlg.close()
                    dlg.deleteLater()

    def test_scoped_columns_dialog_shift_click_selected_only_and_pinned(self) -> None:
        cat = [
            ("club", "Club", "Identity", "Club name"),
            ("nation", "Nation", "Identity", "Nation"),
            ("league", "League", "Identity", "League"),
            ("stadium_cap", "Capacity", "Stadium", "Stadium capacity"),
            ("avg_pa", "Avg PA", "Squad", "Avg PA"),
        ]
        dlg = dlgs.EditClubColumnsDialog(
            catalog=cat,
            visible_keys=["club", "nation", "league", "stadium_cap", "avg_pa"],
            presets=[("Default", ["club", "nation"])],
            palette=theme.resolve_palette({"theme": "daylight"}),
        )
        try:
            # Switch to "Selected Only" and Shift+Click rows 1..3 (nation, league, stadium_cap)
            dlg._set_cat_filter("Selected Only")
            self.assertEqual(dlg.cat_list.count(), 5)
            # Plain click row 1 to set anchor, then re-check and test batch Shift+Click across 1..3
            dlg.cat_list._last_row = 1
            dlg.cat_list._batch_toggling = True
            targets = [dlg.cat_list.item(r) for r in (1, 2, 3)]
            for it in targets:
                it.setCheckState(Qt.CheckState.Unchecked)
            dlg.cat_list._batch_toggling = False
            dlg.cat_list.batchToggleFinished.emit()
            # Exactly nation, league, stadium_cap unchecked; club & avg_pa remain!
            self.assertEqual(dlg.result_columns(), ["club", "avg_pa"])
            # Clicking pinned 'club' keeps it checked and bold
            club_item = dlg.cat_list.item(0)
            club_item.setCheckState(Qt.CheckState.Unchecked)
            self.assertEqual(club_item.checkState(), Qt.CheckState.Checked)
            self.assertTrue(club_item.font().bold())
            # Daylight active icons non-null
            for th in ("oled", "daylight"):
                pal = theme.resolve_palette({"theme": th})
                self.assertFalse(theme.club_columns_icon(pal, 16, on_active=True).isNull())
                self.assertFalse(theme.stats_columns_icon(pal, 16, on_active=True).isNull())
        finally:
            dlg.close()
            dlg.deleteLater()


class TestStatsMultiSortAndCustomColumns(unittest.TestCase):
    def test_pos_multisort_matches_rust_exact_asc_and_desc(self) -> None:
        store = _make_synthetic_store()
        try:
            stat_ids = [se.STAT_ID_BY_KEY["minutes"], se.STAT_ID_BY_KEY["goals_p90"]]
            for desc in (False, True):
                rust_buf = store.stats_query_table(
                    min_mins=0,
                    stat_ids=stat_ids,
                    sort_col=-1,  # Pos
                    sort_desc=desc,
                )
                parsed = sv._unpack_stats_table_buf(rust_buf)
                self.assertIsNotNone(parsed)
                rust_order_uids = [int(parsed[3][i]) for i in range(int(parsed[1]))]
                # Re-sort in Python with 2-col multi-sort (Pos + Name) using a name-sorted Rust buffer
                name_buf = store.stats_query_table(min_mins=0, stat_ids=stat_ids, sort_col=-4, sort_desc=False)
                parsed_n = sv._unpack_stats_table_buf(name_buf)
                py_order = sv._compute_stats_row_order(parsed_n, [(3, desc), (0, False)], percentiles=False)
                self.assertIsNotNone(py_order)
                py_pos_seq = [sv._primary_pos_from_mask(int(parsed_n[5][rr])) for rr in py_order]
                rust_pos_seq = [sv._primary_pos_from_mask(int(parsed[5][i])) for i in range(int(parsed[1]))]
                self.assertEqual(py_pos_seq, rust_pos_seq, f"Pos sort mismatch for desc={desc}")
                # Verify secondary sort (Age ASC) actually orders players with identical primary pos (ST: uids 2, 3, 6 -> ages 20, 22, 25)
                py_multi = sv._compute_stats_row_order(parsed_n, [(3, True), (2, False)], percentiles=False)
                st_ages = [int(parsed_n[4][rr]) for rr in py_multi if sv._primary_pos_from_mask(int(parsed_n[5][rr])) == 13]
                self.assertEqual(st_ages, sorted(st_ages))
        finally:
            store.close()

    def test_custom_stats_columns_preserve_hidden_and_axis_bound_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            iso_qs = _make_iso_qsettings(tmp)
            with mock.patch.object(sv, "QSettings", iso_qs):
                sview = sv.StatisticsWorkspace(None)
                try:
                    # Axis bound parsing delegates to European/unicode parser
                    sview.le_xmin.setText("0,125")
                    self.assertAlmostEqual(sview._parse_axis_bound(sview.le_xmin, "xg_p90"), 0.125, places=6)
                    sview.le_xmin.setText("1.234,50")
                    self.assertAlmostEqual(sview._parse_axis_bound(sview.le_xmin, "minutes"), 1234.5, places=6)
                    sview.le_xmin.setText("\u22120.5")
                    self.assertAlmostEqual(sview._parse_axis_bound(sview.le_xmin, "xg_overperf"), -0.5, places=6)

                    # Custom column preservation when privacy hides 'ca' and visible equals allowed_default
                    sview._active_cat = "Attacking"
                    def_att = list(se.TABLE_PRESET_COLS["Attacking"])
                    sview._custom_cat_cols["Attacking"] = def_att + ["ca"]
                    sview._privacy = {"hide_ca": True}
                    sview._set_custom_cols_for_active_cat(def_att)
                    self.assertIn("ca", sview._custom_cat_cols.get("Attacking", []))
                finally:
                    sview.close()
                    sview.deleteLater()


class TestClubsColumnsExtraSortAndLeaguePicker(unittest.TestCase):
    def test_league_sort_tuple_and_picker_search_rules(self) -> None:
        sample_leagues = [
            {"name": "Saudi Arabia Division 2", "count": 10, "nation_key": "SA", "nation_name": "Saudi Arabia", "avg_rep": 3800.0, "is_loaded": False},
            {"name": "Saudi Arabia Women's Division 1", "count": 8, "nation_key": "SA", "nation_name": "Saudi Arabia", "avg_rep": 2900.0, "is_loaded": False},
            {"name": "Saudi Pro League", "count": 18, "nation_key": "SA", "nation_name": "Saudi Arabia", "avg_rep": 5600.0, "is_loaded": False},
            {"name": "Saudi Arabia Division ²", "count": 2, "nation_key": "SA", "nation_name": "Saudi Arabia", "avg_rep": 1000.0, "is_loaded": False},
            {"name": "Ligue 1", "count": 18, "nation_key": "FR", "nation_name": "France", "avg_rep": 7000.0, "is_loaded": False},
            {"name": "Egyptian Premier League", "count": 18, "nation_key": "EG", "nation_name": "Egypt", "avg_rep": 5100.0, "is_loaded": False},
            {"name": "Süper Lig", "count": 18, "nation_key": "TR", "nation_name": "Turkey", "avg_rep": 6200.0, "is_loaded": False},
            {"name": "MLS", "count": 29, "nation_key": "US", "nation_name": "United States", "avg_rep": 5500.0, "is_loaded": False},
        ]
        sa_sorted = sorted([x for x in sample_leagues if x["nation_key"] == "SA"], key=cv._league_sort_tuple)
        self.assertEqual(sa_sorted[0]["name"], "Saudi Pro League")
        # Men's Division 2 MUST outrank Women's Division 1
        idx_m2 = [x["name"] for x in sa_sorted].index("Saudi Arabia Division 2")
        idx_w1 = [x["name"] for x in sa_sorted].index("Saudi Arabia Women's Division 1")
        self.assertLess(idx_m2, idx_w1)

        btn = cv._LeaguePickerButton(theme.resolve_palette({"theme": "oled"}))
        try:
            btn.set_leagues(sample_leagues)
            btn._popup.configure(sample_leagues, "", btn._palette)
            # Mid-word continent bug regression: "fr" MUST NOT match Africa -> Egypt, "en" MUST NOT match Central -> MLS
            btn._popup.le_search.setText("fr")
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            vis_texts = [w.text() for w in btn._popup._body.findChildren(QPushButton) if not w.text().startswith("All Leagues")]
            self.assertTrue(any("Ligue 1" in t for t in vis_texts))
            self.assertFalse(any("Egyptian" in t for t in vis_texts))
            btn._popup.le_search.setText("en")
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            vis_en = [w.text() for w in btn._popup._body.findChildren(QPushButton) if not w.text().startswith("All Leagues")]
            self.assertFalse(any("MLS" in t for t in vis_en))
            # Accent-insensitive search
            btn._popup.le_search.setText("Super Lig")
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            vis_tr = [w.text() for w in btn._popup._body.findChildren(QPushButton) if not w.text().startswith("All Leagues")]
            self.assertTrue(any("Süper Lig" in t for t in vis_tr))
            # Word-start continent search DOES match Africa -> Egyptian Premier League
            btn._popup.le_search.setText("Africa")
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            vis_af = [w.text() for w in btn._popup._body.findChildren(QPushButton) if not w.text().startswith("All Leagues")]
            self.assertTrue(any("Egyptian" in t for t in vis_af))
            # Scrollbar resets to 0 on search change
            btn._popup.scroll.verticalScrollBar().setRange(0, 500)
            btn._popup.scroll.verticalScrollBar().setValue(250)
            btn._popup.le_search.setText("Ligue")
            self.assertEqual(btn._popup.scroll.verticalScrollBar().value(), 0)
            # clear_leagues cleans popup state
            btn.clear_leagues()
            self.assertEqual(btn._popup._leagues, [])
            self.assertEqual(btn._popup._body.findChildren(QPushButton), [])
        finally:
            btn.close()
            btn.deleteLater()

    def test_league_picker_multiselect_clear_all_bigger_text_and_toggle_close(self) -> None:
        sample_leagues = [
            {"name": "Premier League", "count": 20, "nation_key": "GB-ENG", "nation_name": "England", "avg_rep": 8500.0, "is_loaded": True},
            {"name": "EFL Championship", "count": 24, "nation_key": "GB-ENG", "nation_name": "England", "avg_rep": 6500.0, "is_loaded": True},
            {"name": "La Liga", "count": 20, "nation_key": "ES", "nation_name": "Spain", "avg_rep": 8200.0, "is_loaded": True},
            {"name": "Serie A", "count": 20, "nation_key": "IT", "nation_name": "Italy", "avg_rep": 8000.0, "is_loaded": True},
            {"name": "Bundesliga", "count": 18, "nation_key": "DE", "nation_name": "Germany", "avg_rep": 7900.0, "is_loaded": True},
        ]
        btn = cv._LeaguePickerButton(theme.resolve_palette({"theme": "oled", "density": "comfortable"}))
        emitted: list[list[str]] = []
        btn.leaguesChanged.connect(lambda lgs: emitted.append(list(lgs)))
        try:
            btn.set_leagues(sample_leagues)
            btn._open_popup()
            self.assertTrue(btn._popup.isVisible())
            # Multi-select hint text & Clear All button exist; Clear All disabled when 0 selected
            self.assertIn("Ctrl+Click", btn._popup.lbl_multi_hint.text())
            self.assertIn("Shift+Click", btn._popup.lbl_multi_hint.text())
            self.assertFalse(btn._popup.btn_clear_all.isEnabled())

            # Bigger readable font sizing (>= 16px at 100% comfortable, scales up at 130% zoom)
            pl_btn = btn._popup._row_btns["Premier League"][0]
            self.assertIn("font-size: 16px", pl_btn.styleSheet())
            btn.set_palette(btn._palette, zoom_pct=130)
            btn._popup.configure(sample_leagues, [], btn._palette, zoom_pct=130)
            pl_btn_big = btn._popup._row_btns["Premier League"][0]
            self.assertIn("font-size: 20px", pl_btn_big.styleSheet())

            # Ctrl+Click adds leagues without closing popup
            btn._popup.show()
            btn._popup._pick("Premier League", force_modifiers=Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(btn.selected_leagues(), ["Premier League"])
            self.assertTrue(btn._popup.isVisible())
            self.assertTrue(btn._popup.btn_clear_all.isEnabled())
            self.assertEqual(btn._popup.btn_clear_all.text(), "Clear All (1)")
            self.assertTrue(btn._popup._row_btns["Premier League"][0].text().startswith("✓"))

            btn._popup._pick("La Liga", force_modifiers=Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(btn.selected_leagues(), ["Premier League", "La Liga"])
            self.assertEqual(btn.text(), "2 Leagues ▾")
            self.assertIn("Premier League", btn.toolTip())
            self.assertIn("La Liga", btn.toolTip())

            # Ctrl+Click again toggles off
            btn._popup._pick("Premier League", force_modifiers=Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(btn.selected_leagues(), ["La Liga"])

            # Shift+Click selects contiguous visible range from anchor ("Premier League") -> "Serie A"
            btn._popup._pick("Serie A", force_modifiers=Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(btn.selected_leagues(), ["Premier League", "EFL Championship", "La Liga", "Serie A"])
            self.assertEqual(btn._popup.btn_clear_all.text(), "Clear All (4)")

            # Ctrl+Shift+Click unions another range onto existing selection
            btn._popup._pick("Bundesliga", force_modifiers=(Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
            self.assertEqual(btn.selected_leagues(), ["Premier League", "EFL Championship", "La Liga", "Serie A", "Bundesliga"])

            # Clear All button clears selection cleanly and stays open
            btn._popup.btn_clear_all.click()
            self.assertEqual(btn.selected_leagues(), [])
            self.assertEqual(btn.text(), "All Leagues ▾")
            self.assertFalse(btn._popup.btn_clear_all.isEnabled())
            self.assertTrue(btn._popup.isVisible())

            # Clicking the League Picker button while popup is open closes it instead of reopening
            btn._open_popup()
            self.assertFalse(btn._popup.isVisible())
            # Simulated toggle-close guard from outside click on anchor button prevents immediate reopen
            btn._popup._suppress_reopen_until = cv.time.monotonic() + 0.14
            btn._open_popup()
            self.assertFalse(btn._popup.isVisible())
            # Next click after guard clears opens cleanly again
            btn._open_popup()
            self.assertTrue(btn._popup.isVisible())
            btn._popup.hide()

            # Verify _ClubsTableModel filters multi-league allowed_leagues cleanly (counts, loaded_n, & extra sort)
            def _pack_arena(vals: list[str]) -> bytes:
                offs = [0]
                chunks: list[bytes] = []
                cur = 0
                for s in vals:
                    b = s.encode("utf-8")
                    chunks.append(b)
                    cur += len(b)
                    offs.append(cur)
                blob = b"".join(chunks)
                return struct.pack(f"<{len(offs)}I", *offs) + struct.pack("<I", len(blob)) + blob

            recs = b"".join([
                cv._CLUB_REC_STRUCT.pack(
                    100, 900_000_000, 30_000_000, 150_000_000, 50_000_000, 40_000_000,
                    9000, 139, 139, 30, 50, 1, 25.0, 155.0, 165.0, 165.0, 160.0, 75.0, 74.0, 7.2,
                    1, 70, 170, 4, 48, 18, 18, 2, 0xFF0000, 0xFFFFFF,
                ),
                cv._CLUB_REC_STRUCT.pack(
                    200, 800_000_000, 28_000_000, 200_000_000, 40_000_000, 35_000_000,
                    8900, 796, 796, 28, 60, 2, 24.5, 154.0, 164.0, 166.0, 161.0, 76.0, 75.0, 7.3,
                    1, 75, 175, 5, 45, 19, 19, 2, 0xFFFFFF, 0x000080,
                ),
                cv._CLUB_REC_STRUCT.pack(
                    300, 400_000_000, 15_000_000, 60_000_000, 10_000_000, 12_000_000,
                    7800, 776, 776, 26, 40, 3, 26.0, 140.0, 148.0, 150.0, 146.0, 70.0, 69.0, 7.0,
                    2, 60, 150, 2, 50, 15, 15, 0, 0x0000FF, 0xFFFFFF,
                ),
            ])
            buf = (
                struct.pack("<IIII", 3, 3, 2, 0)
                + recs
                + _pack_arena(["Arsenal", "Real Madrid", "Inter"])
                + _pack_arena(["England", "Spain", "Italy"])
                + _pack_arena(["GB-ENG", "ES", "IT"])
                + _pack_arena(["Premier League", "La Liga", "Serie A"])
                + _pack_arena(["Mgr A", "Mgr B", "Mgr C"])
                + _pack_arena(["Star A", "Star B", "Star C"])
            )
            model = cv._ClubsTableModel()
            shown_all, tot_all, ld_all = model.set_rust_buffer(
                buf,
                palette=theme.resolve_palette({"theme": "oled"}),
                currency="EUR",
                eur_rate=1.18,
                privacy={},
                sort_rust_col=7,
                sort_desc=True,
            )
            self.assertEqual((shown_all, tot_all, ld_all), (3, 3, 2))
            shown_sub, _tot_sub, ld_sub = model.set_rust_buffer(
                buf,
                palette=theme.resolve_palette({"theme": "oled"}),
                currency="EUR",
                eur_rate=1.18,
                privacy={},
                sort_rust_col=7,
                sort_desc=True,
                allowed_leagues={"Premier League", "Serie A"},
            )
            self.assertEqual((shown_sub, ld_sub), (2, 1))
            self.assertEqual(model.rowCount(), 2)
            self.assertEqual([model.row_dict(i)["league_name"] for i in range(2)], ["Premier League", "Serie A"])
            shown_ex, _tot_ex, ld_ex = model.set_rust_buffer(
                buf,
                palette=theme.resolve_palette({"theme": "oled"}),
                currency="EUR",
                eur_rate=1.18,
                privacy={},
                sort_rust_col=-1,
                sort_desc=True,
                sort_key="wage_wk",
                allowed_leagues={"Premier League", "La Liga"},
            )
            self.assertEqual((shown_ex, ld_ex), (2, 2))
            self.assertEqual([model.row_dict(i)["name"] for i in range(2)], ["Real Madrid", "Arsenal"])
        finally:
            btn.close()
            btn.deleteLater()

    def test_clubs_aggregates_gender_parity_privacy_facets_and_malformed_extras(self) -> None:
        store = _make_synthetic_store()
        try:
            # Verify gender parity when has_clubs_meta() == False
            self.assertFalse(store.has_clubs_meta())
            agg_men = store.club_squad_aggregates(gender=0, ref_date_iso="2026-07-01")
            self.assertIn(100, agg_men)
            self.assertNotIn(200, agg_men)
            self.assertEqual(agg_men[100]["max_ca"], 180)  # includes all club 100 players matching Rust clubs.rs
            self.assertEqual(agg_men[100]["expiring_12m"], 2)  # Alpha GK 2027-06-30 + Beta Striker 2026-10-01 (excludes 2028-06-30)
            agg_women = store.club_squad_aggregates(gender=1, ref_date_iso="2026-07-01")
            self.assertIn(200, agg_women)
            self.assertNotIn(100, agg_women)
            self.assertEqual(agg_women[200]["max_ca"], 170)

            # Verify clubs_facets_rich hides reputation under privacy_flags=16
            _n, lgs_priv = store.clubs_facets_rich(gender=0, min_squad=1, privacy_flags=16)
            for lg in lgs_priv:
                self.assertEqual(lg["avg_rep"], 0.0)

            # Verify _ClubsTableModel survives NaN/inf/malformed extras without crashing and clears extras on clear()
            buf = store.clubs_query(gender=0, min_squad=1, sort_col=7, sort_desc=True, privacy_flags=0)
            model = cv._ClubsTableModel()
            bad_extras = {
                100: {
                    "last_pos": float("nan"),
                    "net_transfers": float("inf"),
                    "wage_budget_wk": -500,
                    "max_ca": "bad",
                    "max_pa": float("nan"),
                    "training_fac": -3,
                    "stadium_cap": float("inf"),
                    "stadium_seated": "bad",
                    "parent_club": "   ",
                }
            }
            model.set_rust_buffer(
                buf,
                palette=theme.resolve_palette({"theme": "oled"}),
                currency="EUR",
                eur_rate=1.18,
                privacy={},
                sort_rust_col=-1,
                sort_desc=False,
                col_keys=[s[0] for s in cv._CLUB_COL_SPECS],
                extras_by_uid=bad_extras,
                sort_key="stadium_cap",
            )
            self.assertGreater(model.rowCount(), 0)
            for c in range(model.columnCount()):
                idx = model.index(0, c)
                _ = model.data(idx, Qt.ItemDataRole.DisplayRole)
                _ = model.data(idx, Qt.ItemDataRole.ForegroundRole)
                _ = model.data(idx, Qt.ItemDataRole.ToolTipRole)
            model.clear()
            self.assertEqual(model._extras_by_uid, {})
        finally:
            store.close()


class TestMainWindowBoot(unittest.TestCase):
    def test_scout_main_window_boots_cleanly_without_crash(self) -> None:
        from qt_ui.main_window import ScoutMainWindow
        with tempfile.TemporaryDirectory() as tmp:
            iso_qs = _make_iso_qsettings(tmp)
            state = core_ui.AnalyzerState(prewarm=False)
            try:
                with (
                    mock.patch.object(cv, "QSettings", iso_qs),
                    mock.patch.object(sv, "QSettings", iso_qs),
                ):
                    win = ScoutMainWindow(state, _APP)
                    try:
                        self.assertIsNotNone(win.table_widget)
                        self.assertIsNotNone(win.stats_workspace)
                        self.assertIsNotNone(win.clubs_workspace)
                        # Exercise filter badge sync with privacy masking active
                        win.qf_fields = {"age_min": "18", "age_max": "23", "pace_min": "15"}
                        win.adv_filters = {"gender_mode": "exclude_women", "foot_mode": "left"}
                        win._sync_filter_badges()
                        self.assertIn("Filters (", win.btn_filters.text())
                    finally:
                        win.close()
                        win.deleteLater()
                        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            finally:
                state.close()


if __name__ == "__main__":
    unittest.main()
