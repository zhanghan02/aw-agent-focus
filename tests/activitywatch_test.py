"""Offline tests for ActivityWatch discovery and window watcher recovery."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aw_agent_focus.integrations.activitywatch import find_activitywatch
from aw_agent_focus.integrations import supervisor, window_watcher as recovery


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


class WatcherRecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logs = self.root / "activitywatch/activitywatch/Logs/aw-watcher-window"
        self.logs.mkdir(parents=True)
        self.exe = self.root / "aw-watcher-window/aw-watcher-window.exe"
        self.exe.parent.mkdir()
        self.exe.touch()

    def test_manual_stop_and_stale_crash_do_not_restart(self):
        log = self.logs / "aw-watcher-window_2026-12-29T09-00-00.log"
        log.write_bytes(b"[ERROR]: Unhandled exception\nOSError: [WinError 1455]")
        at = log.stat().st_mtime
        self.assertTrue(recovery._crashed(1, at - 1, self.logs))
        self.assertFalse(recovery._crashed(1, at + 1, self.logs))
        self.assertFalse(recovery._crashed(0, at - 1, self.logs))
        self.assertFalse(recovery._crashed(0xC000013A, at - 1, self.logs))
        current = self.logs / "aw-watcher-window_2026-12-29T10-00-00.log"
        current.write_bytes(b"[INFO ]: aw-watcher-window started")
        self.assertFalse(recovery._crashed(1, at - 1, self.logs))

    def simulate(self, processes, exits, launches=(), *, managed=False):
        class Finished(Exception):
            pass

        with (
            patch.dict(os.environ, LOCALAPPDATA=str(self.root)),
            patch.object(recovery, "find_activitywatch", return_value=Mock(executable=self.root / "aw-qt.exe")),
            patch.object(recovery, "_processes", side_effect=[*processes, Finished]),
            patch.object(supervisor, "wait_for_exit", side_effect=exits),
            patch.object(supervisor, "available_commit", return_value=1024**3),
            patch.object(supervisor, "running", return_value=False),
            patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
            patch.object(subprocess, "Popen", side_effect=launches) as start,
            patch.object(recovery.time, "sleep") as sleep,
            self.assertRaises(Finished),
        ):
            recovery.monitor_window_watcher(managed)
        return start, [call.args[0] for call in sleep.call_args_list]

    def test_retry_failed_launch_then_respect_clean_exit(self):
        owner = (11, 12)
        with self.assertLogs(level="WARNING"):
            start, waits = self.simulate(
                [(owner, 13), (owner, None), (owner, None), (owner, None)],
                [0xC0000005, 0], [OSError(1455, "memory"), Mock(pid=14)],
            )
        self.assertEqual(start.call_count, 2)
        self.assertEqual(start.call_args.args[0], [str(self.exe)])
        self.assertEqual(waits[:2], [15, 30])

    def test_no_duplicate_or_restart_after_activitywatch_stops(self):
        owner = (11, 12)
        start, _ = self.simulate(
            [(owner, None), (owner, 13), (owner, 14), (None, None), ((21, 22), None)],
            [0xC0000005, 0xC0000005],
        )
        start.assert_not_called()

    def test_supervised_watcher_recovers_exit_one_without_log_then_respects_clean_stop(self):
        owner = (11, 12)
        start, waits = self.simulate(
            [(owner, 13), (owner, None), (owner, None), (owner, None)],
            [1, 0], [Mock(pid=14)], managed=True,
        )
        self.assertEqual(start.call_count, 1)
        self.assertEqual(waits[:2], [20, 30])
        start, _ = self.simulate(
            [(owner, 13), (owner, 15), (None, None), ((21, 22), None)],
            [1, 1], managed=True,
        )
        start.assert_not_called()

    def test_watcher_disappears_before_monitor_can_open_it(self):
        owner = (11, 12)
        with self.assertLogs(level="WARNING"):
            start, _ = self.simulate(
                [(owner, 13), (owner, None)], [OSError("process gone"), 0],
                [Mock(pid=14)], managed=True,
            )
        start.assert_called_once()


class CompanionRecoveryTest(unittest.TestCase):
    def test_adopt_retry_low_memory_and_leave_stopped_after_normal_exit(self):
        class Finished(Exception):
            pass

        for name, port in (("guard", None), ("dashboard", 8765)):
            child = Mock(pid=32)
            child.wait.return_value = 0
            with (
                self.subTest(name=name),
                patch.object(supervisor, "_companion_pid", side_effect=[31, None, None, Finished]),
                patch.object(supervisor, "available_commit", side_effect=[1024**3, 0] + [1024**3] * 5),
                patch.object(supervisor, "wait_for_exit", return_value=1),
                patch.object(supervisor.socket, "socket"),
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
                patch.object(subprocess, "Popen", return_value=child) as start,
                patch.object(supervisor.time, "sleep") as sleep,
                self.assertLogs(level="WARNING"),
                self.assertRaises(Finished),
            ):
                supervisor.monitor_companion(name, "pythonw", Path("script.py"), Path("data"), port)
            start.assert_called_once()
            options = start.call_args.args[0]
            self.assertEqual(options[-2:], ["--data-dir", "data"])
            self.assertIn("--port" if port else "--run", options)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [5, 10, 60, 60])

    def test_manual_dashboard_does_not_compete_with_supervisor(self):
        with patch.object(supervisor, "running", return_value=True), patch.object(recovery, "_processes") as find:
            recovery.monitor_window_watcher()
        find.assert_not_called()


if __name__ == "__main__":
    unittest.main()
