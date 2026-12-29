"""Offline tests for cross-platform ActivityWatch discovery."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aw_agent_focus.integrations.activitywatch import find_activitywatch


class ActivityWatchDiscoveryTests(unittest.TestCase):
    def test_macos_application_bundle_is_found(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = root / "home/Applications/ActivityWatch.app"
            executable = app / "Contents/MacOS/aw-qt"
            executable.parent.mkdir(parents=True)
            executable.touch()

            installation = find_activitywatch(
                platform_name="darwin",
                home=root / "home",
                env={"AW_ACTIVITYWATCH_PATH": str(app), "PATH": ""},
            )

            self.assertIsNotNone(installation)
            self.assertEqual(installation.app_bundle, app.resolve())
            self.assertEqual(installation.display_path, app.resolve())

    def test_bundled_macos_application_is_found_before_system_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable_path = root / "AW Agent Focus.app/Contents/MacOS/AW Agent Focus"
            executable_path.parent.mkdir(parents=True)
            executable_path.touch()
            app = executable_path.parents[2] / "Resources/activitywatch/ActivityWatch.app"
            aw_executable = app / "Contents/MacOS/aw-qt"
            aw_executable.parent.mkdir(parents=True)
            aw_executable.touch()

            installation = find_activitywatch(
                platform_name="darwin",
                home=root / "home",
                env={"PATH": ""},
                executable_path=executable_path,
            )

            self.assertIsNotNone(installation)
            self.assertEqual(installation.app_bundle, app.resolve())
            self.assertEqual(installation.source, "bundled")

    def test_bundled_macos_portable_archive_is_found(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable_path = root / "AW Agent Focus.app/Contents/MacOS/AW Agent Focus"
            executable_path.parent.mkdir(parents=True)
            executable_path.touch()
            aw_executable = executable_path.parents[1] / "Resources/activitywatch/aw-qt"
            aw_executable.parent.mkdir(parents=True)
            aw_executable.touch()

            installation = find_activitywatch(
                platform_name="darwin",
                home=root / "home",
                env={"PATH": ""},
                executable_path=executable_path,
            )

            self.assertIsNotNone(installation)
            self.assertEqual(installation.executable, aw_executable.resolve())
            self.assertIsNone(installation.app_bundle)

    def test_windows_installation_layout_is_found(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "Programs/ActivityWatch/aw-qt.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()

            installation = find_activitywatch(
                platform_name="win32",
                home=root / "home",
                env={"LOCALAPPDATA": str(root), "PATH": ""},
            )

            self.assertIsNotNone(installation)
            self.assertEqual(installation.executable, executable.resolve())
            self.assertIsNone(installation.app_bundle)


if __name__ == "__main__":
    unittest.main()
