"""Offline dependency installation and the release-specific exporter migration."""
import hashlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_helper as setup
import vital_assets


class TestOfflineVitals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.app = self.base / "FMPY27"
        self.logic = self.app / "logic"
        self.bridge = self.logic / "data/vitals-bootstrap"
        self.bridge.mkdir(parents=True)
        self.game = self.base / "Football Manager 27"
        self.game.mkdir()
        (self.game / "fm.exe").touch()

    def make_exporter_vital(self, bytes_):
        item = self.bridge / "fmviewexporter/FMViewExporter.dll"
        item.parent.mkdir(parents=True)
        item.write_bytes(bytes_)
        return hashlib.sha256(bytes_).hexdigest()

    def test_old_updater_payload_moves_to_vitals(self):
        item = self.bridge / "fmviewexporter/FMViewExporter.dll"
        self.make_exporter_vital(b"offline exporter")
        installed = self.logic / "vitals"
        self.assertEqual(vital_assets.vitals_root(self.logic), installed)
        self.assertFalse(item.exists())
        self.assertEqual((installed / "fmviewexporter/FMViewExporter.dll").read_bytes(), b"offline exporter")
        self.assertEqual(vital_assets.vitals_root(self.logic), installed)

    def test_wheel_install_has_no_package_index(self):
        wheel = self.bridge / "fmsave/fmsave-0.18.1-py3-none-any.whl"
        wheel.parent.mkdir()
        wheel.touch()
        with patch.object(vital_assets.subprocess, "run") as run:
            run.return_value.returncode = 0
            vital_assets.install_missing_fmsave(Path(sys.executable), self.logic)
        cmd = run.call_args.args[0]
        self.assertIn("--no-index", cmd)
        self.assertEqual(cmd[cmd.index("--find-links") + 1], str(self.logic / "vitals/fmsave"))
        self.assertEqual(cmd[-1], "fmsave==0.18.1")

    def test_setup_installs_offline_and_preserves_existing_components(self):
        loader_dir = self.bridge / "bepinex"
        loader_dir.mkdir()
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as loader:
            loader.writestr("BepInEx/core/BepInEx.Unity.IL2CPP.dll", b"loader")
            loader.writestr("winhttp.dll", b"doorstop")
        loader_bytes = payload.getvalue()
        (loader_dir / "win-x64.zip").write_bytes(loader_bytes)
        digest = self.make_exporter_vital(b"patched exporter")
        with (
            patch.object(setup, "LOGIC_DIR", self.logic),
            patch.object(setup, "_BUNDLED_EXPORTER_SHA256", digest),
            patch.object(setup, "_BUNDLED_BEPINEX_SHA256", {"win-x64": hashlib.sha256(loader_bytes).hexdigest()}),
            patch("urllib.request.urlopen", side_effect=AssertionError("Setup must be offline")),
        ):
            linux = setup.auto_install_bepinex(self.game, self.base / "exports", os_key="linux")
            self.assertTrue(linux["needs_proton_override"])
            self.assertEqual(linux["mode"], "full_bundle")
            self.assertEqual((self.game / setup.BEPINEX_PLUGIN_REL).read_bytes(), b"patched exporter")
            expected_path = setup.format_bepinex_output_folder(self.base / "exports", "linux", game_dir=self.game)
            self.assertIn(expected_path, (self.game / setup.BEPINEX_CFG_REL).read_text())
            (self.game / "winhttp.dll").write_bytes(b"keep loader")
            (self.game / setup.BEPINEX_PLUGIN_REL).write_bytes(b"keep existing exporter")
            setup.auto_install_bepinex(self.game, self.base / "exports", os_key="linux")
            self.assertEqual((self.game / setup.BEPINEX_PLUGIN_REL).read_bytes(), b"keep existing exporter")
            self.assertEqual((self.game / "winhttp.dll").read_bytes(), b"keep loader")

    def test_unique_id_migration_only_on_target_release_and_one_success(self):
        version = self.app / "VERSION"
        with (
            patch.object(setup, "APP_ROOT", self.app),
            patch.object(setup, "LOGIC_DIR", self.logic),
            patch.object(setup, "upgrade_bundled_exporter", side_effect=[PermissionError("locked"), True]) as upgrade,
        ):
            version.write_text("1.0.19")
            setup.refresh_bundled_exporter(self.game)
            self.assertEqual(upgrade.call_count, 0)
            version.write_text("1.0.20")
            setup.refresh_bundled_exporter(self.game)
            self.assertFalse((self.logic / ".fmviewexporter-uid-fix-1.0.20").exists())
            setup.refresh_bundled_exporter(self.game)
            self.assertTrue((self.logic / ".fmviewexporter-uid-fix-1.0.20").exists())
            setup.refresh_bundled_exporter(self.game)
            version.write_text("1.0.21")
            setup.refresh_bundled_exporter(self.game)
            self.assertEqual(upgrade.call_count, 2)


if __name__ == "__main__":
    unittest.main()
