# language: Python 3.11+, file: logic/tests/test_stats_seasons.py, target: Comprehensive unit tests for multi-season / per-year Statistics backend, dedup, overflow protection, wire serialization, concurrency guards, and UI Season picker
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
import zlib
from array import array
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

LOGIC_DIR = Path(__file__).resolve().parents[1]
if str(LOGIC_DIR) not in sys.path:
    sys.path.insert(0, str(LOGIC_DIR))

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

import save_importer as si
import stats_engine as se
import ui as core_ui
from qt_ui.stats_view import StatisticsWorkspace, _stat_allowed


def _rec(
    uid: int,
    kind: str,
    *,
    year: int = 0,
    club_uid: int | None = 100,
    team_id: int | None = 50,
    comp_ref: int | None = 7,
    starts: int = 10,
    subs: int = 0,
    mins: int = 900,
    goals: int = 3,
    assists: int = 2,
    shots: int = 20,
    passes_att: int = 300,
    passes_comp: int = 240,
    tackles_att: int = 15,
    fouls_made: int = 8,
    xg: float = 2.5,
    npxg: float | None = 2.5,
    xa: float = 1.4,
    distance_km: float = 100.0,
    rated_apps: int | None = None,
    avg_rating: float | None = 7.2,
) -> SimpleNamespace:
    return SimpleNamespace(
        player_uid=uid,
        kind=kind,
        season_year=year,
        club_uid=club_uid,
        team_id=team_id,
        competition_reference=comp_ref,
        starts=starts,
        substitute_appearances=subs,
        minutes=mins,
        goals=goals,
        assists=assists,
        shots=shots,
        passes_attempted=passes_att,
        passes_completed=passes_comp,
        tackles_attempted=tackles_att,
        fouls_made=fouls_made,
        expected_goals=xg,
        non_penalty_expected_goals=npxg,
        expected_assists=xa,
        distance_km=distance_km,
        rated_appearances=starts + subs if rated_apps is None else rated_apps,
        average_rating=avg_rating,
    )


def _unpack_bundle(bundle: tuple[bytes, bytes, int, int]) -> tuple[dict[int, list[int]], int]:
    zu, zf, _rsc, real_cnt = bundle
    if not zu:
        return {}, real_cnt
    u = array("q")
    u.frombytes(zlib.decompress(zu))
    f = array("H")
    f.frombytes(zlib.decompress(zf))
    return {int(u[i]): list(f[i * 56 : (i + 1) * 56]) for i in range(len(u))}, real_cnt


class TestStatsSeasons(unittest.TestCase):
    def test_pack_raw_stats_preserves_avg_rating_and_per90_ratios_over_u16_limit(self) -> None:
        # 1. Career > 65,535 minutes (90,000 mins, 500 goals = true 0.50 G/90, 1200 rated apps @ 7.85)
        recs = {
            777: [
                _rec(
                    777,
                    "league",
                    starts=1000,
                    subs=0,
                    mins=90000,
                    goals=500,
                    passes_att=80000,
                    passes_comp=69600,  # exact 87.0%
                    rated_apps=1200,
                    avg_rating=7.85,
                )
            ]
        }
        u_arr, f_arr, r_sc = si._pack_raw_stats_records(recs)
        self.assertEqual(list(u_arr), [777])
        mins = int(f_arr[0])
        goals = int(f_arr[11])
        pass_att = int(f_arr[23])
        pass_comp = int(f_arr[24])
        r_cnt = int(f_arr[3])
        r_sum = int(f_arr[4])
        self.assertEqual(mins, 65535)
        self.assertAlmostEqual(goals * 90.0 / mins, 0.50, places=2)
        self.assertAlmostEqual(pass_comp * 100.0 / pass_att, 87.0, places=1)
        self.assertLessEqual(r_sum, 65535)
        self.assertAlmostEqual(r_sum / (r_sc * r_cnt), 7.85, places=2)

        # 2. High-volume passer under 65,535 mins whose passes_attempted > 65,535 (must preserve 87.0%, NOT 99.6%!)
        recs2 = {
            778: [
                _rec(
                    778,
                    "league",
                    starts=600,
                    subs=0,
                    mins=54000,
                    goals=20,
                    passes_att=75000,
                    passes_comp=65250,  # exact 87.0%
                    avg_rating=7.40,
                )
            ]
        }
        _u2, f2, _r2 = si._pack_raw_stats_records(recs2)
        self.assertEqual(int(f2[23]), 65535)
        self.assertAlmostEqual(int(f2[24]) * 100.0 / int(f2[23]), 87.0, places=1)

    def test_pack_raw_stats_ignores_non_positive_average_rating(self) -> None:
        # Sparse 0.0 average_rating on 2025 must NOT halve 2026's 7.60 rating to 3.80
        recs = {
            501: [
                _rec(501, "league", starts=30, mins=2700, rated_apps=30, avg_rating=0.0),
                _rec(501, "league", starts=30, mins=2700, rated_apps=30, avg_rating=7.6),
            ]
        }
        _u, f, r_sc = si._pack_raw_stats_records(recs)
        self.assertAlmostEqual(int(f[4]) / (r_sc * int(f[3])), 7.60, places=2)

    def test_extract_raw_stats_py_falls_back_for_zero_min_slots_and_stoppage_apps(self) -> None:
        cur_recs = [
            # Player 101: 0-min league/overall -> must fall back to calendar_year_overall
            _rec(101, "league", starts=0, subs=0, mins=0, goals=0),
            _rec(101, "overall", starts=0, subs=0, mins=0, goals=0),
            _rec(101, "calendar_year_overall", starts=20, subs=0, mins=1800, goals=7),
            # Player 102: 0-min/0-app overall + 0-min/1-sub league -> must NOT be dropped by empty overall!
            _rec(102, "overall", starts=0, subs=0, mins=0, goals=0),
            _rec(102, "league", starts=0, subs=1, mins=0, goals=0),
        ]
        u_arr, f_arr, _rsc = si._extract_raw_stats_py(None, cur_recs)
        by_u = {int(u_arr[i]): list(f_arr[i * 56 : (i + 1) * 56]) for i in range(len(u_arr))}
        self.assertEqual(by_u[101][0], 1800)
        self.assertEqual(by_u[101][11], 7)
        self.assertIn(102, by_u)
        self.assertEqual(by_u[102][2], 1)  # substitute_appearances == 1

    def test_extract_season_history_bundles_dedupes_safely_and_zero_pads(self) -> None:
        hist_recs = [
            # P1: exact twin archive row + excluded int/friendly + rolling cyo in cur
            _rec(1, "league", year=2026, club_uid=645, team_id=504, starts=44, mins=3815, goals=12, assists=9),
            _rec(1, "league", year=2026, club_uid=645, team_id=504, starts=44, mins=3815, goals=12, assists=9),
            _rec(1, "international", year=2026, club_uid=645, team_id=504, starts=2, mins=180, goals=1),
            _rec(1, "non_competitive", year=2026, club_uid=645, team_id=504, starts=3, mins=270, goals=4),
            # P2: 2025 + 2026 (where cur league matches 2026, cur cup is unarchived)
            _rec(2, "league", year=2025, club_uid=10, team_id=10, starts=15, mins=1350, goals=4, assists=1),
            _rec(2, "league", year=2026, club_uid=20, team_id=20, starts=10, mins=900, goals=2, assists=1),
            # P4: Same-club identical 1x90m 0-goal cup game in 2025 AND 2026 (with different passes) -> BOTH kept!
            _rec(4, "cup", year=2025, club_uid=55, team_id=55, starts=1, mins=90, goals=0, passes_att=40, avg_rating=6.5),
            _rec(4, "cup", year=2025, club_uid=55, team_id=55, starts=1, mins=90, goals=0, passes_att=55, avg_rating=7.9),
            # P5: A-team + B-team in same club archived in 2026 -> cur overall rows per team must dedup cleanly!
            _rec(5, "league", year=2026, club_uid=80, team_id=801, starts=10, mins=900, goals=1, passes_att=200),
            _rec(5, "league", year=2026, club_uid=80, team_id=802, starts=5, mins=450, goals=0, passes_att=100),
            # P6: Mid-season transfer -> cur has Club A overall (1800m) + Club B league (90m): neither dropped!
            _rec(6, "league", year=2025, club_uid=90, team_id=90, starts=20, mins=1800, goals=5),
        ]
        cur_recs = [
            _rec(1, "overall", club_uid=645, team_id=504, starts=0, mins=0, goals=0),
            _rec(1, "calendar_year_overall", club_uid=645, team_id=504, starts=25, mins=2100, goals=6),
            _rec(2, "league", club_uid=20, team_id=20, starts=10, mins=900, goals=2, assists=1),
            _rec(2, "cup", club_uid=20, team_id=20, starts=2, mins=180, goals=1, assists=0),
            _rec(2, "overall", club_uid=20, team_id=20, starts=12, mins=1080, goals=3, assists=1),
            _rec(3, "calendar_year_overall", club_uid=30, team_id=30, starts=5, mins=450, goals=1, assists=0),
            # P4 unarchived cur cup game at same club (different passes_att -> must NOT collide with 2025!)
            _rec(4, "cup", club_uid=55, team_id=55, starts=1, mins=90, goals=0, passes_att=62, avg_rating=7.1),
            # P5 already-archived A-team + B-team overall rows
            _rec(5, "overall", club_uid=80, team_id=801, starts=10, mins=900, goals=1, passes_att=200),
            _rec(5, "overall", club_uid=80, team_id=802, starts=5, mins=450, goals=0, passes_att=100),
            # P6 mid-season transfer: Club A overall (unarchived) + Club B league (unarchived)
            _rec(6, "overall", club_uid=91, team_id=91, starts=20, mins=1800, goals=8),
            _rec(6, "league", club_uid=92, team_id=92, starts=1, mins=90, goals=1),
        ]

        fake_save = SimpleNamespace(
            player_season_stats=lambda: cur_recs,
            player_season_history=lambda: hist_recs,
        )

        @contextmanager
        def _fake_open(_p, _reader):
            yield fake_save

        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "dummy.fm"
            fp.write_bytes(b"fm")
            with patch.object(si, "source_key", return_value="k1"), \
                 patch.object(si.core_analyze, "open_save_in_memory", side_effect=_fake_open):
                res = si.extract_season_history_bundles(fp, "k1")

        # Wire pack/unpack round-trip fidelity
        wire = si.pack_season_history_wire(res)
        res2 = si.unpack_season_history_wire(wire)
        self.assertEqual(res2["years"], res["years"])
        self.assertEqual(res2["has_history"], True)

        y26, y26_cnt = _unpack_bundle(res2["bundles_z"]["year:2026"])
        self.assertEqual(y26_cnt, 3)  # P1, P2, P5 genuinely active in 2026
        self.assertEqual(y26[1][0], 3815)
        self.assertEqual(y26[2][0], 900)
        self.assertEqual(y26[5][0], 1350)
        # P3 & P6 were absent in 2026 but active in cur -> explicitly zero-padded to suppress base-column leaks!
        self.assertIn(3, y26)
        self.assertEqual(y26[3][0], 0)
        self.assertEqual(y26[3][1], 0)

        y25, y25_cnt = _unpack_bundle(res2["bundles_z"]["year:2025"])
        self.assertEqual(y25_cnt, 3)  # P2, P4, P6
        self.assertEqual(y25[4][0], 180)  # BOTH distinct 2025 cup games kept!

        all_m, _all_cnt = _unpack_bundle(res2["bundles_z"]["all"])
        self.assertEqual(all_m[1][0], 3815)                # cyo not double-counted
        self.assertEqual(all_m[2][0], 1350 + 900 + 180)    # 2025 + 2026 + unarchived cur cup
        self.assertEqual(all_m[3][0], 450)                 # debut player kept
        self.assertEqual(all_m[4][0], 180 + 90)            # 2x 2025 cup + unarchived cur cup
        self.assertEqual(all_m[5][0], 1350)                # A-team + B-team deduped (NOT 2700!)
        self.assertEqual(all_m[6][0], 1800 + 1800 + 90)    # 2025 + Club A overall + Club B league

    def test_generation_guard_prevents_superseded_worker_overwriting_store(self) -> None:
        # Simulate Worker 1 (season='all') blocked in Phase 2 while Worker 2 (season='current') completes first
        st = core_ui.AnalyzerState(save_override=None, prewarm=False)
        try:
            gate_entered = threading.Event()
            gate_release = threading.Event()
            attached_calls: list[str] = []

            class _FakeStore:
                meta = {"source_key": "sk1", "stats_ready": "1", "full_stats_ready": "1"}
                def attach_stats_raw(self, u, f, rsc):
                    attached_calls.append(f"raw:{len(u)}")
                    return len(u)
                def stats_meta(self):
                    return (True, 10, 128)
                def prepare_and_fill_groups(self, *a, **kw):
                    pass
                def close(self):
                    pass

            st._store = _FakeStore()
            st.save_path = Path("fake.fm")
            st._loaded_source_key = "sk1"
            dummy_bundle = (zlib.compress(array("q", [1]).tobytes(), 1), zlib.compress(array("H", [900] + [0]*55).tobytes(), 1), 10, 1)

            def _slow_extract(_p, _k):
                gate_entered.set()
                gate_release.wait(timeout=5.0)
                return {
                    "bundles_z": {"current": dummy_bundle, "all": dummy_bundle, "year:2026": dummy_bundle},
                    "years": [{"key": "year:2026", "year": 2026, "label": "Season 2026", "player_count": 1}],
                    "has_history": True,
                    "history_supported": True,
                }

            out1: list[dict] = []
            with patch.object(st, "_extract_season_history_isolated", side_effect=_slow_extract):
                t1 = threading.Thread(target=lambda: out1.append(st.ensure_advanced_stats(season="all")))
                t1.start()
                self.assertTrue(gate_entered.wait(timeout=3.0))
                # Worker 2 arrives while Worker 1 is still decoding and requests 'current'
                res2 = st.ensure_advanced_stats(season="current")
                self.assertEqual(res2["season"], "current")
                gate_release.set()
                t1.join(timeout=5.0)

            # Worker 1 MUST NOT have overwritten _stats_active_season or called attach_stats_raw!
            self.assertEqual(st._stats_active_season, "current")
            self.assertEqual(attached_calls, [])
            self.assertTrue(st._stats_history_loaded)  # Decoded cache still saved cleanly!
            # Subsequent explicit switch to 'all' uses cached history & hides pressure stats
            res3 = st.ensure_advanced_stats(season="all")
            self.assertEqual(res3["season"], "all")
            self.assertIn("press_comp_p90", st._stats_hidden_keys())
        finally:
            st.close()
            self.assertIsNone(st.save_path)
            self.assertIsNone(st._loaded_source_key)

    def test_statistics_workspace_season_combo_pressures_and_wheel_guard(self) -> None:
        app = QApplication.instance() or QApplication(["test_stats_seasons"])
        _ = app
        ws = StatisticsWorkspace(state=None)
        try:
            ws.set_dataset({
                "ready": True,
                "has_match_stats": True,
                "active_count": 100,
                "save_key": "s1",
                "season": "current",
                "season_label": "Current Season",
                "history_supported": True,
                "history_loaded": False,
                "available_years": [],
            })
            self.assertEqual([ws.cb_season.itemData(i) for i in range(ws.cb_season.count())], ["current", "all", "__load_years__"])
            self.assertTrue(_stat_allowed("press_comp_p90", ws._eff_privacy()))

            # Mouse wheel on closed cb_season must be ignored (no accidental season switch!)
            emitted: list[str] = []
            ws.seasonChanged.connect(emitted.append)
            wev = QWheelEvent(
                QPointF(10, 10), QPointF(10, 10),
                ws.cb_season.rect().topLeft(), ws.cb_season.rect().topLeft(),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False,
            )
            QApplication.sendEvent(ws.cb_season, wev)
            self.assertEqual(emitted, [])
            self.assertEqual(ws.cb_season.currentData(), "current")

            # After switching to archived Season 2026: pressures hidden from eff_privacy & scatter axes
            ws.set_dataset({
                "ready": True,
                "has_match_stats": True,
                "active_count": 500,
                "save_key": "s1",
                "season": "year:2026",
                "season_label": "Season 2026",
                "history_supported": True,
                "history_loaded": True,
                "available_years": [
                    {"key": "year:2027", "year": 2027, "label": "Season 2027", "player_count": 200},
                    {"key": "year:2026", "year": 2026, "label": "Season 2026", "player_count": 500},
                ],
            })
            self.assertEqual(ws.cb_season.currentData(), "year:2026")
            self.assertFalse(_stat_allowed("press_comp_p90", ws._eff_privacy()))
            axis_keys = [ws.cb_x.itemData(i) for i in range(ws.cb_x.count())]
            self.assertNotIn("press_comp_p90", axis_keys)
            self.assertNotIn("press_att_p90", axis_keys)

            # Switching from All Seasons (Min mins=5000) to single Season 2026 resets high Min mins cleanly
            ws.set_dataset({
                "ready": True, "has_match_stats": True, "active_count": 600, "save_key": "s1",
                "season": "all", "season_label": "All Seasons (So Far)",
                "history_supported": True, "history_loaded": True,
                "available_years": [{"key": "year:2026", "year": 2026, "label": "Season 2026", "player_count": 500}],
            })
            ws.sp_min_mins.setValue(5000)
            ws.set_dataset({
                "ready": True, "has_match_stats": True, "active_count": 500, "save_key": "s1",
                "season": "year:2026", "season_label": "Season 2026",
                "history_supported": True, "history_loaded": True,
                "available_years": [{"key": "year:2026", "year": 2026, "label": "Season 2026", "player_count": 500}],
            })
            self.assertEqual(ws.sp_min_mins.value(), 270)

            # Switching back to 0-minute Current Season resets to Scouting + Min mins 0 (no 0-player strand!)
            ws.set_dataset({
                "ready": True, "has_match_stats": False, "active_count": 0, "save_key": "s1",
                "season": "current", "season_label": "Current Season",
                "history_supported": True, "history_loaded": True,
                "available_years": [{"key": "year:2026", "year": 2026, "label": "Season 2026", "player_count": 500}],
            })
            self.assertEqual(ws._active_cat, "Scouting")
            self.assertEqual(ws.sp_min_mins.value(), 0)
            self.assertEqual(ws.cb_x.currentData(), "proj_ca")

            ws.reset_for_new_save()
            self.assertEqual(ws._season_key, "current")
            self.assertFalse(ws._history_loaded)
        finally:
            ws.close()
            ws.deleteLater()


if __name__ == "__main__":
    unittest.main()
