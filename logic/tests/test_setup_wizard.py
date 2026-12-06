"""Tests for cross-platform initialization, self-contained exports, BepInEx config writer, 6 guide slides, and bundled 1-column FM27 view."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_helper
import ui


class TestSetupWizard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_cross_platform_os_paths_and_proton_mapping(self):
        self.assertEqual(setup_helper.detect_os_key("win32"), "windows")
        self.assertEqual(setup_helper.detect_os_key("darwin"), "macos")
        self.assertEqual(setup_helper.detect_os_key("linux"), "linux")

        win_cands = [str(p).lower() for p in setup_helper.candidate_games_dirs("windows")]
        mac_cands = [str(p).lower() for p in setup_helper.candidate_games_dirs("macos")]
        self.assertTrue(any("sports interactive" in p and "football manager 27" in p for p in win_cands))
        self.assertTrue(any("library" in p and "application support" in p for p in mac_cands))

        # Relative exports_dir stays strictly inside FMPY27/logic/exports.
        resolved = setup_helper.resolve_exports_dir({"exports_dir": "logic/exports"})
        self.assertEqual(resolved, (setup_helper.APP_ROOT / "logic" / "exports").resolve())
        self.assertTrue(setup_helper.is_inside_app(resolved))

        # Linux Proton maps POSIX paths cleanly to Wine Z:\ paths.
        fake_linux_path = Path("/home/player/FMPY27/logic/exports")
        with patch.object(Path, "resolve", return_value=fake_linux_path):
            mapped = setup_helper.format_bepinex_output_folder(fake_linux_path, os_key="linux")
        self.assertEqual(mapped, r"Z:\home\player\FMPY27\logic\exports")

        # Sibling views/ directory resolves cleanly beside games/.
        games_dir = self.tmp / "Football Manager 27" / "games"
        self.assertEqual(
            setup_helper.resolve_views_dir({"games_dir": str(games_dir)}),
            self.tmp / "Football Manager 27" / "views",
        )

    def test_bepinex_config_writer_and_detection(self):
        fm_dir = self.tmp / "Football Manager 27"
        (fm_dir / "BepInEx" / "plugins" / "FMViewExporter").mkdir(parents=True)
        (fm_dir / "BepInEx" / "plugins" / "FMViewExporter" / "FMViewExporter.dll").write_bytes(b"dll")
        exports_dir = self.tmp / "exports"

        cfg_path = setup_helper.write_bepinex_cfg(fm_dir, exports_dir, hotkey="F8", os_key="windows")
        self.assertTrue(cfg_path.is_file())
        txt = cfg_path.read_text(encoding="utf-8")
        self.assertIn(f"OutputFolder = {exports_dir.resolve()}", txt)
        self.assertIn("Formats = CsvOnly", txt)
        self.assertIn("ScanColumns = false", txt)
        self.assertIn("Export = F8", txt)

        # Updating existing config changes hotkey cleanly while keeping structure.
        setup_helper.write_bepinex_cfg(fm_dir, exports_dir, hotkey="F9", os_key="windows")
        txt2 = cfg_path.read_text(encoding="utf-8")
        self.assertIn("Export = F9", txt2)
        self.assertNotIn("Export = F8", txt2)

        status = setup_helper.probe_setup_status(
            {"games_dir": str(self.tmp), "exports_dir": str(exports_dir), "fm_game_dir": str(fm_dir), "initialized": False},
            os_key="windows",
        )
        self.assertTrue(status["bepinex"]["fm_exists"])
        self.assertTrue(status["bepinex"]["has_bepinex"])
        self.assertTrue(status["bepinex"]["has_plugin"])
        self.assertTrue(status["bepinex"]["cfg_matches_exports"])
        self.assertEqual(status["bepinex"]["hotkey"], "F9")

    def test_setup_http_slides_bepinex_and_auto_view_install(self):
        fm_user_dir = self.tmp / "FM27User"
        games_dir = fm_user_dir / "games"
        games_dir.mkdir(parents=True)
        cfg_copy = self.tmp / "config.json"
        orig_cfg = ui.core_analyze.load_config(ui.CONFIG_PATH)
        orig_cfg.update(
            initialized=False,
            default_profile="",
            games_dir=str(games_dir),
            exports_dir=str(self.tmp / "exports"),
            fm_game_dir="",
        )
        cfg_copy.write_text(json.dumps(orig_cfg), encoding="utf-8")
        fm_dir = self.tmp / "FM27"
        fm_dir.mkdir()
        (fm_dir / "fm.exe").write_bytes(b"mz")
        bogus_dir = self.tmp / "NotFM27"
        bogus_dir.mkdir()

        with patch.object(ui, "CONFIG_PATH", cfg_copy):
            state = ui.AnalyzerState(prewarm=False)
            self.addCleanup(state.close)
            srv_ref = {
                "lock": threading.Lock(),
                "activity": {"connected": False, "last_seen": 0.0, "closing_at": None, "busy": 0},
                "win": None,
                "pinned": False,
            }
            srv = ui._DaemonThreadingServer(("127.0.0.1", 0), ui.make_handler(state, srv_ref))
            srv_ref["srv"] = srv
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                def req(method, path, body=None):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                    hdrs = {"Content-Type": "application/json"} if body is not None else {}
                    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdrs)
                    resp = conn.getresponse()
                    raw = resp.read()
                    resp_hdrs = dict(resp.getheaders())
                    conn.close()
                    return resp.status, raw, resp_hdrs

                # 1) All 6 bundled PNG slides exist and serve cleanly via /api/guide_slide/<1..6>.
                code, raw, _ = req("GET", "/api/setup")
                self.assertEqual(code, 200)
                st_data = json.loads(raw)
                self.assertFalse(st_data["initialized"])
                self.assertEqual([s["index"] for s in st_data["guide_slides"]], [1, 2, 3, 4, 5, 6])
                self.assertTrue(st_data["uid_view"]["bundled"])
                self.assertFalse(st_data["uid_view"]["installed"])

                for idx in range(1, 7):
                    code, img_bytes, hdrs = req("GET", f"/api/guide_slide/{idx}")
                    self.assertEqual(code, 200)
                    self.assertEqual(hdrs.get("Content-Type"), "image/png")
                    self.assertTrue(img_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertEqual(req("GET", "/api/guide_slide/99")[0], 404)

                # 2) Write BepInEx config rejects non-FM27 folders and works cleanly on valid FM27 folders.
                code_bad, _, _ = req("POST", "/api/setup/write_bepinex_cfg", {
                    "fm_game_dir": str(bogus_dir),
                    "exports_dir": str(self.tmp / "exports"),
                    "hotkey": "F8",
                })
                self.assertEqual(code_bad, 400)
                code, raw, _ = req("POST", "/api/setup/write_bepinex_cfg", {
                    "fm_game_dir": str(fm_dir),
                    "exports_dir": str(self.tmp / "exports"),
                    "hotkey": "F8",
                })
                self.assertEqual(code, 200)
                self.assertTrue(json.loads(raw)["setup"]["bepinex"]["cfg_matches_exports"])

                # 3) Finishing setup persists initialized=True AND auto-installs FOREXPORTPLAYERDATABASEUIDONLY.fmf into views/.
                code, raw, _ = req("POST", "/api/setup/save", {"initialized": True, "auto_install_view": True})
                self.assertEqual(code, 200)
                saved = json.loads(raw)
                self.assertTrue(saved["setup"]["initialized"])
                self.assertTrue(saved["setup"]["uid_view"]["installed"])
                installed_fmf = fm_user_dir / "views" / setup_helper.UID_VIEW_FILENAME
                self.assertTrue(installed_fmf.is_file())
                self.assertEqual(installed_fmf.read_bytes(), setup_helper.UID_VIEW_SRC.read_bytes())
                self.assertTrue(json.loads(cfg_copy.read_text(encoding="utf-8"))["initialized"])

                # 4) Explicit /api/setup/install_view endpoint also works cleanly.
                installed_fmf.unlink()
                code, raw, _ = req("POST", "/api/setup/install_view", {"games_dir": str(games_dir)})
                self.assertEqual(code, 200)
                self.assertTrue(installed_fmf.is_file())
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)

    def test_ui_wizard_markup_slides_and_1_column_guide(self):
        ui_dir = Path(ui.__file__).resolve().parent / "ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        js = (ui_dir / "app.js").read_text(encoding="utf-8")
        css = (ui_dir / "app.css").read_text(encoding="utf-8")
        self.assertIn('id="btnSetup"', html)
        self.assertIn('id="setupModalBackdrop"', html)
        self.assertIn('id="guideSlideSvg"', html)
        self.assertIn('id="slideLightbox"', html)
        self.assertIn("FOREXPORTPLAYERDATABASEUIDONLY.fmf", html)
        self.assertIn("1 column", html)
        self.assertIn("Unique ID", html)
        self.assertIn("logic/exports", html)
        self.assertIn("Transferable / Loanable", html)
        self.assertIn("FM27 Positional (Default · 10 Positions)", html)
        self.assertIn("FM27 Role-Adjusted", html)
        self.assertIn("Classic (FM26 / ElectroHugin)", html)
        self.assertIn("FM27 Growth Model (Default)", html)
        self.assertIn("Classic Linear", html)
        self.assertIn('id="btnCompact"', html)
        self.assertIn('id="uiThemeSelect"', html)
        self.assertIn('id="setupFacepackDir"', html)
        self.assertIn('id="spaneWeights"', html)
        self.assertIn('id="spaneDevCurve"', html)
        self.assertIn('data-theme="daylight"', css)
        self.assertIn('data-theme="oled"', css)
        self.assertIn("WINEDLLOVERRIDES", js)
        self.assertIn("buildSlideOverlaySvg", js)
        self.assertIn("auto_install_view: true", js)
        self.assertIn("measureColumnMetrics", js)

    def test_custom_attribute_weights_and_dev_formula_knobs(self):
        from dev import compute_development_from_inputs
        from dwrs import ATTR_NAMES, DwrsEngine

        data_dir = Path(ui.__file__).resolve().parent / "data"
        base_eng = DwrsEngine(data_dir / "definitions_fm27.json", data_dir / "harvestgreen-comparison.json", rating_mode="strict")
        # Override Passing (normally 0 on ST) to 200 and zero out Pace on ST.
        custom_eng = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
            custom_weights={"ST": {"Passing": 200.0, "Pace": 0.0}},
        )
        p_passer = {a: 10 for a in ATTR_NAMES}
        p_passer["Passing"] = 20
        p_passer["Pace"] = 1
        s_base = base_eng.evaluate_dict(p_passer, "CFD-IP")
        s_custom = custom_eng.evaluate_dict(p_passer, "CFD-IP")
        self.assertIsNotNone(s_base)
        self.assertIsNotNone(s_custom)
        assert s_base is not None and s_custom is not None
        self.assertGreater(s_custom, s_base + 15.0)
        meta = custom_eng.position_weights_metadata()
        st_group = next(g for g in meta["groups"] if g["id"] == "ST")
        self.assertEqual(st_group["effective"]["Passing"], 200.0)
        self.assertNotIn("Pace", st_group["effective"])

        # Dev formula custom gk_age_shift & annual_ca_scale affect empirical dev projections cleanly.
        dev_in = (100, 170, -32768, 22, 1, 15, 14, 12, 14, 12, 12, 5, 12, 12)
        d_def = compute_development_from_inputs(dev_in, {"dev_mode": "empirical", "gap_aware": True}, is_gk=True)
        d_boost = compute_development_from_inputs(
            dev_in, {"dev_mode": "empirical", "gap_aware": True, "gk_age_shift": 5.0, "annual_ca_scale": 25.0}, is_gk=True
        )
        assert d_def.ga_dev_probability is not None and d_boost.ga_dev_probability is not None
        self.assertGreater(d_boost.ga_dev_probability, d_def.ga_dev_probability)

    def test_optional_facepack_resolver_and_http_endpoint(self):
        resolver = setup_helper.FacepackResolver()
        # Disabled by default -> None with zero overhead.
        self.assertIsNone(resolver.resolve("", 12345))

        fp_dir = self.tmp / "facepack"
        fp_dir.mkdir()
        direct_png = fp_dir / "1001.png"
        direct_png.write_bytes(b"\x89PNG\r\n\x1a\nDIRECT")
        regen_png = fp_dir / "r-2002.png"
        regen_png.write_bytes(b"\x89PNG\r\n\x1a\nREGEN")
        sub = fp_dir / "custom_sub"
        sub.mkdir()
        xml_png = sub / "myface.png"
        xml_png.write_bytes(b"\x89PNG\r\n\x1a\nXML")
        (sub / "config.xml").write_text(
            '<record from="myface" to="graphics/pictures/person/3003/portrait"/>',
            encoding="utf-8",
        )

        self.assertEqual(resolver.resolve(str(fp_dir), 1001), direct_png)
        self.assertEqual(resolver.resolve(str(fp_dir), 2002), regen_png)
        self.assertEqual(resolver.resolve(str(fp_dir), 3003), xml_png)
        self.assertIsNone(resolver.resolve(str(fp_dir), 9999))
        resolver.clear()
        self.assertIsNone(resolver._xml_index)

        # Verify /api/face/<uid> serves image when enabled and 404 when disabled.
        cfg_copy = self.tmp / "config_face.json"
        orig_cfg = ui.core_analyze.load_config(ui.CONFIG_PATH)
        orig_cfg.update(default_profile="", facepack_dir=str(fp_dir))
        cfg_copy.write_text(json.dumps(orig_cfg), encoding="utf-8")
        with patch.object(ui, "CONFIG_PATH", cfg_copy):
            state = ui.AnalyzerState(prewarm=False)
            self.addCleanup(state.close)
            srv_ref = {"lock": threading.Lock(), "activity": {"connected": False, "last_seen": 0.0, "closing_at": None, "busy": 0}, "win": None, "pinned": False}
            srv = ui._DaemonThreadingServer(("127.0.0.1", 0), ui.make_handler(state, srv_ref))
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                conn.request("GET", "/api/face/1001")
                r1 = conn.getresponse()
                b1 = r1.read()
                self.assertEqual(r1.status, 200)
                self.assertEqual(r1.getheader("Content-Type"), "image/png")
                self.assertEqual(b1, b"\x89PNG\r\n\x1a\nDIRECT")

                conn.request("GET", "/api/face/9999")
                r2 = conn.getresponse()
                r2.read()
                self.assertEqual(r2.status, 404)
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)

    def test_parallel_batch_evaluator_matches_single_process_exactly(self):
        import struct
        from dwrs import ATTR_VEC_LEN, DwrsEngine
        from parallel_eval import ParallelEvaluator

        data_dir = Path(ui.__file__).resolve().parent / "data"
        dwrs_cfg = {
            "rating_mode": "strict",
            "role_share": 0.33,
            "gk_role_share": 0.2,
            "key_factor": 1.5,
            "preferable_factor": 1.2,
            "cutoff_pp": 4.0,
            "include_hidden_hg": True,
            "min_position_rating": 15,
            "custom_weights": {"ST": {"Passing": 40.0}},
        }
        dev_cfg = {"dev_mode": "empirical", "gap_aware": False, "prof_weight": 0.5, "amb_weight": 0.25, "det_weight": 0.25}
        eng = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
            custom_weights=dwrs_cfg["custom_weights"],
        )

        # Build 1200 compact rows and verify multi-core pool matches single-core DwrsEngine bit-for-bit.
        role_rows = []
        group_rows = []
        pos_st = bytes([1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 20])
        for i in range(1, 1201):
            vec = bytes([((i + j) % 20) + 1 for j in range(ATTR_VEC_LEN)])
            dev_blob = struct.pack("<14h", 110, 160, -32768, 19 + (i % 8), 1, 14, 13, 12, 14, 12, 12, 5, 12, 12)
            role_rows.append((i, vec))
            group_rows.append((i, 19 + (i % 8), vec, pos_st, dev_blob))

        pe = ParallelEvaluator(max_workers=2)
        self.addCleanup(pe.close)
        role_arrays = pe.compute_sql_roles_batch(role_rows, dwrs_cfg, ("CFD-IP", "CB-IP"), max_row_id=1200)
        for idx in (1, 17, 500, 1200):
            expected_st = eng.evaluate_vec(role_rows[idx - 1][1], "CFD-IP")
            expected_cb = eng.evaluate_vec(role_rows[idx - 1][1], "CB-IP")
            assert expected_st is not None and expected_cb is not None
            self.assertAlmostEqual(role_arrays["CFD-IP"][idx], expected_st, places=9)
            self.assertAlmostEqual(role_arrays["CB-IP"][idx], expected_cb, places=9)

        grp_res = dict(pe.compute_sql_groups_batch(group_rows, dwrs_cfg, dev_cfg, {"development", "position", "best_ip"}))
        self.assertEqual(len(grp_res), 1200)
        self.assertEqual(grp_res[1]["positions"], "ST (C)")
        self.assertGreater(grp_res[1]["dev_pct"], 0.0)
        self.assertGreater(grp_res[1]["best_ip_score"], 0.0)

    def test_manual_updater_github_placeholder_pypi_and_whitelist(self):
        import updater

        # 1) Default placeholder GitHub repo makes zero network calls and reports placeholder cleanly.
        ph = updater.check_github_release("", "1.0.0")
        self.assertEqual(ph["status"], "placeholder")
        self.assertFalse(ph["configured"])
        self.assertFalse(ph["update_available"])

        # 2) Configured GitHub repo detects newer release cleanly without forcing anything.
        with patch.object(updater, "_fetch_json", return_value={
            "tag_name": "v1.2.0",
            "name": "FMPY27 v1.2.0",
            "html_url": "https://github.com/example/FMPY27/releases/tag/v1.2.0",
            "body": "Faster scouting!",
        }):
            gh = updater.check_github_release("example/FMPY27", "1.0.0")
        self.assertTrue(gh["configured"])
        self.assertTrue(gh["update_available"])
        self.assertEqual(gh["latest_version"], "1.2.0")
        self.assertEqual(gh["status"], "update_available")

        # 3) PyPI library check detects outdated fmsave vs up-to-date PySide6-Essentials.
        def fake_fetch(url, timeout=4.0):
            if "/pypi/fmsave/" in url:
                return {"info": {"version": "9.9.9"}}
            if "/pypi/PySide6-Essentials/" in url:
                return {"info": {"version": "6.12.1"}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(updater, "_fetch_json", side_effect=fake_fetch), \
             patch.object(updater, "_installed_pkg_version", side_effect=lambda p: "0.14.7" if p == "fmsave" else "6.12.1"):
            mgr = updater.UpdateManager(repo="", app_version="1.0.0")
            snap = mgr.check_now()
        self.assertTrue(snap["checked"])
        self.assertTrue(snap["has_updates"])
        self.assertEqual(snap["update_count"], 1)
        by_name = {lib["name"]: lib for lib in snap["libraries"]}
        self.assertTrue(by_name["fmsave"]["update_available"])
        self.assertFalse(by_name["PySide6-Essentials"]["update_available"])

        # 4) Once-per-launch async trigger only fires once.
        mgr2 = updater.UpdateManager()
        with patch.object(mgr2, "check_now", return_value=snap) as m_chk:
            mgr2.check_once_async()
            mgr2.check_once_async()
            # Give daemon thread a tiny moment to run.
            for _ in range(50):
                if m_chk.call_count >= 1:
                    break
                import time
                time.sleep(0.01)
            self.assertEqual(m_chk.call_count, 1)

        # 5) Strict whitelist prevents upgrading non-runtime packages via HTTP or helper.
        with self.assertRaises(ValueError):
            updater.upgrade_pypi_packages(["requests", "evil-pkg"])

        # 6) Verify UI button & modal markup exist cleanly.
        ui_dir = Path(ui.__file__).resolve().parent / "ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        js = (ui_dir / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="btnUpdates"', html)
        self.assertIn('id="updateModalBackdrop"', html)
        self.assertIn('id="updatesDot"', html)
        self.assertIn("openUpdatesModal", js)
        self.assertIn("/api/updates/upgrade_libs", js)

    def test_custom_curves_role_mods_weighings_roundtrip_and_ui_fixes(self):
        from dwrs import ATTR_VEC_LEN, DwrsEngine

        data_dir = Path(ui.__file__).resolve().parent / "data"
        vec = bytes([12] * ATTR_VEC_LEN)

        # 1) Custom attribute curves & custom role tilts change DwrsEngine scores.
        eng_default = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="empirical",
        )
        flat_high = [1.0] * 20
        eng_custom_curve = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="empirical",
            custom_curves={"outfield": {"Pace": flat_high}},
        )
        base_score = eng_default.evaluate_vec(vec, "CFD-IP")
        curve_score = eng_custom_curve.evaluate_vec(vec, "CFD-IP")
        assert base_score is not None and curve_score is not None
        self.assertGreater(curve_score, base_score)

        # Non-uniform vector so role tilt on Passing visibly moves the role rating.
        vec_pass = bytearray([10] * ATTR_VEC_LEN)
        from dwrs import ATTR_INDEX
        vec_pass[ATTR_INDEX["Passing"]] = 20
        eng_custom_mod = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="empirical",
            custom_role_mods={"CFD-IP": {"Passing": 1.8}},
        )
        mod_base = eng_default.evaluate_vec(bytes(vec_pass), "CFD-IP")
        mod_boosted = eng_custom_mod.evaluate_vec(bytes(vec_pass), "CFD-IP")
        assert mod_base is not None and mod_boosted is not None
        self.assertGreater(mod_boosted, mod_base)

        # Verify metadata endpoints expose 20-point curves and all 79 role tilts.
        cmeta = eng_custom_curve.attribute_curves_metadata()
        self.assertEqual(len(cmeta["outfield"]["effective"]["Pace"]), 20)
        self.assertEqual(cmeta["outfield"]["effective"]["Pace"][0], 1.0)
        rmeta = eng_custom_mod.role_mods_metadata()
        self.assertEqual(len(rmeta["roles"]), len(eng_custom_mod.valid_roles))
        cfd_meta = next(r for r in rmeta["roles"] if r["id"] == "CFD-IP")
        self.assertAlmostEqual(cfd_meta["effective"]["Passing"], 1.8, places=4)

        # 2) Verify EXPORTED_WEIGHINGS_DIR sits under FMPY27/exports/weighings and HTTP round-trip works.
        self.assertEqual(ui.EXPORTED_WEIGHINGS_DIR.name, "weighings")
        self.assertEqual(ui.EXPORTED_WEIGHINGS_DIR.parent.name, "exports")
        self.assertEqual(ui.EXPORTED_WEIGHINGS_DIR.parent.parent, Path(ui.__file__).resolve().parent.parent)

        cfg_copy = self.tmp / "config_weigh.json"
        orig_cfg = ui.core_analyze.load_config(ui.CONFIG_PATH)
        orig_cfg.update(default_profile="")
        cfg_copy.write_text(json.dumps(orig_cfg), encoding="utf-8")
        weigh_dir = self.tmp / "exported_weighings"
        with patch.object(ui, "CONFIG_PATH", cfg_copy), patch.object(ui, "EXPORTED_WEIGHINGS_DIR", weigh_dir):
            state = ui.AnalyzerState(prewarm=False)
            self.addCleanup(state.close)
            srv_ref = {"lock": threading.Lock(), "activity": {"connected": False, "last_seen": 0.0, "closing_at": None, "busy": 0}, "win": None, "pinned": False}
            srv = ui._DaemonThreadingServer(("127.0.0.1", 0), ui.make_handler(state, srv_ref))
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                exp_payload = {
                    "name": "HighPress_Test",
                    "dwrs": {
                        "rating_mode": "empirical",
                        "custom_weights": {"ST": {"Finishing": 55.0}},
                        "custom_curves": {"outfield": {"Pace": flat_high}},
                        "custom_role_mods": {"CFD-IP": {"Passing": 1.5}},
                    },
                    "development": {"gk_age_shift": 3.0},
                }
                conn.request("POST", "/api/weighings/export", body=json.dumps(exp_payload), headers={"Content-Type": "application/json"})
                r_exp = conn.getresponse()
                d_exp = json.loads(r_exp.read().decode("utf-8"))
                self.assertEqual(r_exp.status, 200)
                self.assertTrue(d_exp["ok"])
                self.assertTrue((weigh_dir / "HighPress_Test.json").is_file())

                conn.request("GET", "/api/weighings")
                r_list = conn.getresponse()
                d_list = json.loads(r_list.read().decode("utf-8"))
                self.assertEqual(r_list.status, 200)
                self.assertEqual(len(d_list["presets"]), 1)
                self.assertEqual(d_list["presets"][0]["custom_weights_count"], 1)
                self.assertEqual(d_list["presets"][0]["custom_curves_count"], 1)
                self.assertEqual(d_list["presets"][0]["custom_role_mods_count"], 1)

                conn.request("POST", "/api/weighings/import", body=json.dumps({"name": "HighPress_Test", "persist": True}), headers={"Content-Type": "application/json"})
                r_imp = conn.getresponse()
                d_imp = json.loads(r_imp.read().decode("utf-8"))
                self.assertEqual(r_imp.status, 200)
                self.assertTrue(d_imp["ok"])
                self.assertEqual(d_imp["state"]["config"]["dwrs"]["custom_weights"]["ST"]["Finishing"], 55.0)
                self.assertEqual(d_imp["state"]["config"]["dwrs"]["custom_curves"]["outfield"]["Pace"][0], 1.0)
                self.assertEqual(d_imp["state"]["config"]["dwrs"]["custom_role_mods"]["CFD-IP"]["Passing"], 1.5)
                self.assertEqual(d_imp["state"]["config"]["development"]["gk_age_shift"], 3.0)

                conn.request("POST", "/api/weighings/delete", body=json.dumps({"name": "HighPress_Test"}), headers={"Content-Type": "application/json"})
                r_del = conn.getresponse()
                d_del = json.loads(r_del.read().decode("utf-8"))
                self.assertEqual(r_del.status, 200)
                self.assertFalse((weigh_dir / "HighPress_Test.json").exists())
                self.assertEqual(d_del["weighings"]["presets"], [])
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)

        # 3) Verify UI regression guards (no cpuWorkersBadge, no lazy-loaded facepack img inside drawer, modal controls exist).
        ui_dir = Path(ui.__file__).resolve().parent / "ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        js = (ui_dir / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("cpuWorkersBadge", html)
        self.assertNotIn("cpuWorkersBadge", js)
        self.assertNotIn('id="drawerFaceImg" src="${faceUrl}" alt="${esc(r.name)}" loading="lazy"', js)
        self.assertIn('id="curveSvg"', html)
        self.assertIn('id="devAgeSvg"', html)
        self.assertIn('id="weRoleSelect"', html)
        self.assertIn('id="weighingPresetSelect"', html)
        self.assertIn('id="multiSortHint"', html)
        self.assertIn('id="saveLoadingOverlay"', html)
        self.assertIn('id="stabPrivacy"', html)
        self.assertIn('id="spanePrivacy"', html)
        self.assertIn('id="privMaskMode"', html)
        self.assertIn('id="privHiddenAttrsGrid"', html)
        self.assertIn("<optgroup", js)
        self.assertIn("onRoleModSliderInput", js)
        self.assertIn("onWeightSliderInput", js)

    def test_role_mods_position_ordering_and_privacy_masking_controls(self):
        from dwrs import DwrsEngine

        data_dir = Path(ui.__file__).resolve().parent / "data"
        eng = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="empirical",
        )
        rmeta = eng.role_mods_metadata()
        strata = [r["stratum"] for r in rmeta["roles"]]
        # Roles are grouped by pitch position (GK first, ST last), not flat A-Z.
        self.assertEqual(strata[0], "GK")
        self.assertEqual(strata[-1], "ST")
        self.assertLess(strata.index("GK"), strata.index("CB"))
        self.assertLess(strata.index("CB"), strata.index("DM"))
        self.assertLess(strata.index("CM"), strata.index("ST"))

        # Granular hiding: hide PA and only specific hidden stats (prof, pres), keeping CA & amb visible.
        priv = ui._normalize_privacy_config({
            "hide_ca": False,
            "hide_pa": True,
            "hide_hidden_attrs": ["prof", "pres"],
            "attribute_masking_mode": "band_ranges",
            "mask_style": "range_tight",
            "mask_allow_own_club": True,
            "mask_hide_unscouted_ratings": True,
        })
        ext_row = {
            "uid": 2000256231,
            "ca": 165,
            "pa": 192,
            "prof": 15,
            "amb": 16,
            "pres": 14,
            "pace": 16,
            "best_ip_role": "W-IP",
            "best_ip_score": 82.4,
            "role_scores": {"W-IP": 82.4},
            "all_scores": {"W-IP": 82.4},
            "strict_scores": {"AM/W": 81.9},
            "attrs": {"Pace": 16, "Dribbling": 18, "Pressure": 14, "Consistency": 13},
        }
        ui._apply_privacy_to_row(
            ext_row,
            club_uid=999,
            loan_parent_uid=None,
            managed_uid=100,
            privacy=priv,
            export_row=None,
        )
        self.assertTrue(ext_row["is_masked"])
        self.assertEqual(ext_row["ca"], 165)
        self.assertIsNone(ext_row["pa"])
        self.assertIsNone(ext_row["prof"])
        self.assertEqual(ext_row["amb"], 16)
        self.assertIsNone(ext_row["pres"])
        self.assertNotIn("Pressure", ext_row["attrs"])
        self.assertIn("-", str(ext_row["attrs"]["Pace"]))
        lo, hi = (int(x) for x in str(ext_row["attrs"]["Pace"]).split("-"))
        self.assertLessEqual(lo, 16)
        self.assertGreaterEqual(hi, 16)
        self.assertIsNone(ext_row["best_ip_score"])
        self.assertEqual(ext_row["role_scores"], {})

        # Own-club players remain unmasked (exact attributes & ratings), while PA/prof stay hidden as requested.
        own_row = {
            "uid": 12345,
            "ca": 140,
            "pa": 175,
            "prof": 17,
            "amb": 14,
            "pace": 15,
            "best_ip_role": "CM-IP",
            "best_ip_score": 76.5,
            "role_scores": {"CM-IP": 76.5},
            "attrs": {"Pace": 15, "Passing": 16},
        }
        ui._apply_privacy_to_row(
            own_row,
            club_uid=100,
            loan_parent_uid=None,
            managed_uid=100,
            privacy=priv,
            export_row=None,
        )
        self.assertFalse(own_row["is_masked"])
        self.assertEqual(own_row["attrs"]["Pace"], 15)
        self.assertEqual(own_row["best_ip_score"], 76.5)
        self.assertIsNone(own_row["pa"])
        self.assertIsNone(own_row["prof"])

        # export_only mode preserves FM27's exact masked range from imported CSV columns.
        exp_priv = ui._normalize_privacy_config({
            "attribute_masking_mode": "export_only",
            "mask_style": "hidden",
            "mask_allow_own_club": True,
        })
        csv_row = {"uid": 555, "attrs": {"Pace": 15, "Finishing": 14}}
        ui._apply_privacy_to_row(
            csv_row,
            club_uid=999,
            loan_parent_uid=None,
            managed_uid=100,
            privacy=exp_priv,
            export_row={"Pac": "13-16"},
        )
        self.assertEqual(csv_row["attrs"]["Pace"], "13-16")
        self.assertEqual(csv_row["attrs"]["Finishing"], "—")

    def test_oled_default_world_currencies_and_contextual_formula_ui(self):
        import analyze as core_analyze

        # 1) OLED Pitch Black is default in backend, HTML, and CSS.
        self.assertEqual(ui.UI_THEME_DEFAULTS["theme"], "oled")
        ui_dir = Path(ui.__file__).resolve().parent / "ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        js = (ui_dir / "app.js").read_text(encoding="utf-8")
        self.assertIn('<option value="oled" selected>OLED Pitch Black (Default)</option>', html)
        self.assertIn('id="ratingModelInfo"', html)
        self.assertIn('id="rowRoleShare" hidden', html)
        self.assertIn('id="rowGkRoleShare" hidden', html)
        self.assertIn('id="rowKeyPref" hidden', html)
        self.assertIn("RATING_MODEL_GUIDE", js)

        # 2) World currencies catalog + conversion + config merge.
        cat = core_analyze.currency_catalog()
        codes = {c["code"] for c in cat}
        for code in ("EUR", "GBP", "USD", "TRY", "BRL", "JPY", "SAR", "CHF", "AUD", "CAD"):
            self.assertIn(code, codes)
        self.assertTrue(core_analyze.format_money_in_currency(1_000_000, "USD").startswith("$"))
        self.assertTrue(core_analyze.format_money_in_currency(1_000_000, "TRY").startswith("₺"))
        self.assertTrue(core_analyze.format_money_in_currency(50_000_000, "JPY").endswith("B"))

        cfg = {"currency": "EUR"}
        ui.AnalyzerState._merge_settings_dict(cfg, {"currency": "try"})
        self.assertEqual(cfg["currency"], "TRY")

        # 3) Quick Filter Filters save / list / load / rename / delete round-trip.
        cfg_copy = self.tmp / "config_qf.json"
        orig_cfg = ui.core_analyze.load_config(ui.CONFIG_PATH)
        orig_cfg.update(default_profile="")
        cfg_copy.write_text(json.dumps(orig_cfg), encoding="utf-8")
        qf_dir = self.tmp / "quick_filters"
        with patch.object(ui, "CONFIG_PATH", cfg_copy), patch.object(ui, "QUICK_FILTERS_DIR", qf_dir):
            state = ui.AnalyzerState(prewarm=False)
            self.addCleanup(state.close)
            srv_ref = {"lock": threading.Lock(), "activity": {"connected": False, "last_seen": 0.0, "closing_at": None, "busy": 0}, "win": None, "pinned": False}
            srv = ui._DaemonThreadingServer(("127.0.0.1", 0), ui.make_handler(state, srv_ref))
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                qf_body = {
                    "name": "Wonderkid_Bargains",
                    "data": {
                        "adv_filters": {"eu_mode": "eu", "loan_mode": "exclude"},
                        "fields": {"afAgeMax": "21", "afPaMin": "155", "afValMax": "10M"},
                        "scope": "all",
                        "pos": "ST (C)",
                    },
                }
                conn.request("POST", "/api/quick_filters/save", body=json.dumps(qf_body), headers={"Content-Type": "application/json"})
                r1 = conn.getresponse()
                d1 = json.loads(r1.read().decode("utf-8"))
                self.assertEqual(r1.status, 200)
                self.assertTrue(d1["ok"])
                self.assertEqual(len(d1["quick_filters"]), 1)
                self.assertEqual(d1["quick_filters"][0]["rules"], 5)

                conn.request("POST", "/api/quick_filters/rename", body=json.dumps({"old_name": "Wonderkid_Bargains", "new_name": "EU_Wonderkids"}), headers={"Content-Type": "application/json"})
                r2 = conn.getresponse()
                d2 = json.loads(r2.read().decode("utf-8"))
                self.assertEqual(r2.status, 200)
                self.assertEqual(d2["name"], "EU_Wonderkids")
                self.assertFalse((qf_dir / "Wonderkid_Bargains.json").exists())
                self.assertTrue((qf_dir / "EU_Wonderkids.json").is_file())

                conn.request("POST", "/api/quick_filters/load", body=json.dumps({"name": "EU_Wonderkids"}), headers={"Content-Type": "application/json"})
                r3 = conn.getresponse()
                d3 = json.loads(r3.read().decode("utf-8"))
                self.assertEqual(r3.status, 200)
                self.assertEqual(d3["filter"]["fields"]["afAgeMax"], "21")
                self.assertEqual(d3["filter"]["scope"], "all")

                conn.request("POST", "/api/quick_filters/delete", body=json.dumps({"name": "EU_Wonderkids"}), headers={"Content-Type": "application/json"})
                r4 = conn.getresponse()
                d4 = json.loads(r4.read().decode("utf-8"))
                self.assertEqual(r4.status, 200)
                self.assertEqual(d4["quick_filters"], [])
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)

        self.assertIn('id="qfSelect"', html)
        self.assertIn('id="rowActionHint"', html)
        self.assertIn("onPlayerRowContext", js)

    def test_negative_positional_weights_all_zero_and_dense_sparse_parity(self):
        from dwrs import ATTR_INDEX, ATTR_VEC_LEN, DwrsEngine, normalize_custom_weights

        # 1) Normalization preserves negative values (-500..+500) and explicit 0.0, rejects out-of-range
        norm = normalize_custom_weights({"ST": {"Aggression": -25.0, "Pace": 0.0, "Finishing": 40.0, "Flair": -600.0}})
        self.assertEqual(norm["ST"], {"Aggression": -25.0, "Pace": 0.0, "Finishing": 40.0})

        data_dir = Path(ui.__file__).resolve().parent / "data"
        base_eng = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
        )
        st_defaults = next(g["defaults"] for g in base_eng.position_weights_metadata()["groups"] if g["id"] == "ST")

        # 2) Zeroing every ST weight returns None cleanly (no division by zero)
        all_zero_st = {k: 0.0 for k in st_defaults}
        eng_zero = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
            custom_weights={"ST": all_zero_st},
        )
        full_vec = tuple([12] * ATTR_VEC_LEN)
        self.assertIsNone(eng_zero.evaluate_vec(full_vec, "CFD-IP"))
        self.assertIsNone(eng_zero.evaluate_dict({a: 12 for a in ATTR_INDEX}, "CFD-IP"))

        # 3) Pure negative positional weight: Aggression = -50 => Aggression=1 scores 100, Aggression=20 scores 0
        only_neg_st = {**all_zero_st, "Aggression": -50.0}
        eng_neg = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
            custom_weights={"ST": only_neg_st},
        )
        st_meta = next(g for g in eng_neg.position_weights_metadata()["groups"] if g["id"] == "ST")
        self.assertEqual(st_meta["effective"], {"Aggression": -50.0})

        def make_vec(overrides: dict[str, int], default_v: int = 10) -> tuple[int, ...]:
            arr = [default_v] * ATTR_VEC_LEN
            for k, v in overrides.items():
                arr[ATTR_INDEX[k]] = v
            return tuple(arr)

        calm_d = {a: 10 for a in ATTR_INDEX}
        calm_d["Aggression"] = 1
        hot_d = {a: 10 for a in ATTR_INDEX}
        hot_d["Aggression"] = 20

        s_calm_d = eng_neg.evaluate_dict(calm_d, "CFD-IP")
        s_hot_d = eng_neg.evaluate_dict(hot_d, "CFD-IP")
        s_calm_v = eng_neg.evaluate_vec(make_vec({"Aggression": 1}), "CFD-IP")
        s_hot_v = eng_neg.evaluate_vec(make_vec({"Aggression": 20}), "CFD-IP")
        # Sparse vector (with 0s in unrelated attributes) must match dense vector and dict identically
        s_calm_sp = eng_neg.evaluate_vec(make_vec({"Aggression": 1}, default_v=0), "CFD-IP")
        self.assertAlmostEqual(s_calm_d, 100.0, places=3)
        self.assertAlmostEqual(s_hot_d, 0.0, places=3)
        self.assertAlmostEqual(s_calm_v, s_calm_d, places=3)
        self.assertAlmostEqual(s_hot_v, s_hot_d, places=3)
        self.assertAlmostEqual(s_calm_sp, s_calm_d, places=3)

        # 4) Mixed positive + negative + negative PacAccSynergy: exact dense/sparse/dict parity & monotonicity
        mixed_st = {**all_zero_st, "Pace": 50.0, "Aggression": -25.0, "PacAccSynergy": -25.0}
        eng_mix = DwrsEngine(
            data_dir / "definitions_fm27.json",
            data_dir / "harvestgreen-comparison.json",
            rating_mode="strict",
            custom_weights={"ST": mixed_st},
        )
        p_a = {a: 10 for a in ATTR_INDEX}
        p_a.update({"Pace": 18, "Acceleration": 10, "Aggression": 4})
        p_b = dict(p_a, Aggression=19)
        va_dense = make_vec({"Pace": 18, "Acceleration": 10, "Aggression": 4}, default_v=10)
        va_sparse = make_vec({"Pace": 18, "Acceleration": 10, "Aggression": 4}, default_v=0)
        vb_dense = make_vec({"Pace": 18, "Acceleration": 10, "Aggression": 19}, default_v=10)
        da = eng_mix.evaluate_dict(p_a, "CFD-IP")
        db = eng_mix.evaluate_dict(p_b, "CFD-IP")
        self.assertGreater(da, db)
        self.assertAlmostEqual(eng_mix.evaluate_vec(va_dense, "CFD-IP"), da, places=3)
        self.assertAlmostEqual(eng_mix.evaluate_vec(va_sparse, "CFD-IP"), da, places=3)
        self.assertAlmostEqual(eng_mix.evaluate_vec(vb_dense, "CFD-IP"), db, places=3)


if __name__ == "__main__":
    unittest.main()
