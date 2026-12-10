"""Local-only app update and bundled dependency checks."""
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_helper
import updater
import vital_assets


class LocalUpdatesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = updater.update_folder(self.root)
        folder.mkdir(parents=True)
        self.folder = folder
        (self.root / "VERSION").write_text("1.0.20", encoding="utf-8")
        (self.root / "app.py").write_text("# old launcher")
        (self.root / "logic/ui.py").write_text("# old UI")
        (self.root / "logic/config.json").write_text('{"personal": true}')

    def stage(self, filename, version, *, wrapped=True):
        lead = "FMPY27-source/" if wrapped else ""
        archive = self.folder / filename
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(lead + "VERSION", version)
            zf.writestr(lead + "app.py", "# new launcher")
            zf.writestr(lead + "logic/ui.py", "# new UI")
            zf.writestr(lead + "logic/config.json", '{"personal": false}')
            zf.writestr(lead + "logic/vitals/fmsave/fmsave-0.18.1-py3-none-any.whl", "fixture")
        return archive

    def test_startup_and_manual_check_use_same_local_inputs(self):
        (self.folder / "not-an-update.zip").write_bytes(b"not a zip")
        self.stage("older.zip", "1.0.19")
        self.stage("maintainer-zip.zip", "1.0.21")
        finished = threading.Event()
        inventory = {"fmsave": {"installed": False}, "bepinex": {"installed": True}}
        manager = updater.UpdateManager(app_root=self.root, dependency_status=lambda: inventory.copy())
        manager.set_on_status_changed(lambda _: finished.set())
        with patch("urllib.request.urlopen", side_effect=URLError("offline")):
            manager.check_once_async()
            self.assertTrue(finished.wait(3))
            self.assertEqual(manager.status()["app"]["latest_version"], "1.0.21")
            self.assertEqual(manager.status()["dependencies"], inventory)
            self.stage("newer.zip", "1.0.22", wrapped=False)
            snapshot = manager.check_now()
            self.assertEqual(snapshot["app"]["archive_name"], "newer.zip")
            self.assertEqual(snapshot["app"]["latest_version"], "1.0.22")

    def test_apply_local_app_update_preserves_settings_and_staging(self):
        archive = self.stage("local-release.zip", "1.0.21")
        qt = self.root / "logic/vitals/qt"
        qt.mkdir()
        (qt / "keep.whl").touch()
        manager = updater.UpdateManager(app_root=self.root)
        with patch("urllib.request.urlopen", side_effect=URLError("offline")):
            manager.check_now()
            result = manager.manual_install_app_update()
        self.assertEqual(result["new_version"], "1.0.21")
        self.assertTrue(result["updates"]["restart_recommended"])
        self.assertFalse(result["updates"]["app"]["update_available"])
        self.assertEqual((self.root / "app.py").read_text(), "# new launcher")
        self.assertEqual((self.root / "logic/config.json").read_text(), '{"personal": true}')
        self.assertTrue(archive.exists())
        self.assertTrue((qt / "keep.whl").is_file())
        with self.assertRaisesRegex(ValueError, "newer"):
            updater.apply_local_update(archive, app_root=self.root)

    def test_startup_selects_newer_github_release_and_installs_it(self):
        local = self.stage("local.zip", "1.0.21")
        remote_archive = self.stage("mock-download.zip", "1.0.22")
        payload = remote_archive.read_bytes()
        remote_archive.unlink()
        release = {"tag_name": "v1.0.22", "assets": [{"name": "FMPY27-v1.0.22.zip"}]}
        finished = threading.Event()
        manager = updater.UpdateManager(app_root=self.root)
        manager.set_on_status_changed(lambda _: finished.set())
        branch = {"sha": "a" * 40}
        with (
            patch.object(updater, "_fetch_json", side_effect=[release, branch, release, branch]),
            patch.object(updater, "_fetch_text", return_value="1.0.22"),
            patch.object(updater, "_download_github_update", side_effect=lambda _, path: path.write_bytes(payload)) as download,
        ):
            manager.check_once_async()
            self.assertTrue(finished.wait(3))
            self.assertEqual(manager.status()["app"]["source"], "release")
            self.assertEqual(manager.manual_install_app_update()["new_version"], "1.0.22")
            download.assert_called_once()
        self.assertTrue(local.exists())
        self.assertEqual((self.root / "logic/config.json").read_text(), '{"personal": true}')

    def test_partial_install_is_detected_and_can_install_from_zip(self):
        (self.root / "logic/ui.py").unlink()
        archive = self.stage("restore.zip", "1.0.20")
        app = updater.check_local_app_update(self.root)
        self.assertFalse(app["installed"])
        self.assertTrue(app["update_available"])
        updater.apply_local_update(archive, app_root=self.root)
        self.assertTrue(updater.check_local_app_update(self.root)["installed"])

    def test_missing_and_installed_dependencies_are_checked_locally(self):
        logic = self.root / "logic"
        bridge = logic / "data/vitals-bootstrap"
        (bridge / "fmsave").mkdir(parents=True)
        (bridge / "fmsave/fmsave-0.18.1-py3-none-any.whl").touch()
        (bridge / "bepinex").mkdir()
        (bridge / "bepinex/win-x64.zip").touch()
        (bridge / "fmviewexporter").mkdir()
        (bridge / "fmviewexporter/FMViewExporter.dll").touch()
        game = self.root / "FM27"
        game.mkdir()
        (game / "fm.exe").touch()
        with patch.object(vital_assets.importlib.metadata, "version", side_effect=vital_assets.importlib.metadata.PackageNotFoundError("fmsave")):
            self.assertFalse(vital_assets.check_local_fmsave(logic)["installed"])
        with patch.object(vital_assets.importlib.metadata, "version", return_value="0.17.1"):
            self.assertTrue(vital_assets.check_local_fmsave(logic)["update_available"])
        self.assertTrue(self.folder.is_dir())
        with patch.object(setup_helper, "LOGIC_DIR", logic):
            before = setup_helper.check_local_exporter(game)
            self.assertTrue(before["exporter"]["can_install"])
            core = game / "BepInEx/core/BepInEx.Unity.IL2CPP.dll"
            core.parent.mkdir(parents=True)
            core.touch()
            (game / "BepInEx/LogOutput.log").write_text("BepInEx 6.0.0-be.700 - fm")
            after = setup_helper.check_local_exporter(game)
            self.assertTrue(after["bepinex"]["installed"])
            self.assertTrue(after["bepinex"]["update_available"])
            self.assertFalse(after["exporter"]["installed"])


if __name__ == "__main__":
    unittest.main()
