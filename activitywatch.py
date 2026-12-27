"""Locate and start a local ActivityWatch installation on supported desktops."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Mapping


@dataclass(frozen=True)
class ActivityWatchInstallation:
    """The executable and, on macOS, the application bundle to launch."""

    executable: Path
    app_bundle: Path | None = None
    source: str = ""

    @property
    def display_path(self) -> Path:
        return self.app_bundle or self.executable


def _app_bundle(path: Path) -> Path | None:
    path = path.expanduser().resolve()
    if path.name == "ActivityWatch.app" and path.is_dir():
        executable = path / "Contents/MacOS/aw-qt"
        return path if executable.is_file() else None
    return None


def _executable(path: Path) -> Path | None:
    path = path.expanduser().resolve()
    if path.is_file() and path.name.casefold() in {"aw-qt", "aw-qt.exe"}:
        return path
    if path.is_dir():
        for candidate in (path / "aw-qt", path / "aw-qt.exe"):
            if candidate.is_file():
                return candidate
    return None


def _from_candidate(path: Path, platform_name: str, source: str) -> ActivityWatchInstallation | None:
    app = _app_bundle(path) if platform_name == "darwin" else None
    if app is not None:
        return ActivityWatchInstallation(app / "Contents/MacOS/aw-qt", app, source)
    executable = _executable(path)
    if executable is not None:
        return ActivityWatchInstallation(executable, None, source)
    return None


def _package_candidates(platform_name: str, executable_path: Path | None) -> list[Path]:
    if executable_path is None:
        return []
    executable_path = executable_path.expanduser().resolve()
    candidates = []
    for parent in (executable_path.parent, *executable_path.parents):
        if platform_name == "darwin":
            candidates.extend((
                parent / "Resources/activitywatch/ActivityWatch.app",
                parent / "activitywatch/ActivityWatch.app",
                parent / "Resources/activitywatch/aw-qt",
                parent / "activitywatch/aw-qt",
            ))
        else:
            candidates.extend((parent / "activitywatch/aw-qt.exe", parent / "aw-qt.exe"))
    return candidates


def _path_executable(name: str, path_value: str | None) -> Path | None:
    for directory in (path_value or "").split(os.pathsep):
        if not directory:
            continue
        candidate = Path(directory) / name
        if candidate.is_file():
            return candidate
    return None


def find_activitywatch(*, platform_name: str | None = None, home: Path | None = None,
                       env: Mapping[str, str] | None = None,
                       executable_path: Path | None = None) -> ActivityWatchInstallation | None:
    """Find ActivityWatch without requiring a platform-specific installer layout.

    ``platform_name``, ``home``, ``env`` and ``executable_path`` are injectable so
    discovery can be tested without touching a user's real installation.
    """

    platform_name = platform_name or sys.platform
    home = (home or Path.home()).expanduser()
    env = env or os.environ
    candidates: list[tuple[Path, str]] = []

    configured = env.get("AW_ACTIVITYWATCH_PATH") or env.get("AW_ACTIVITYWATCH_APP")
    if configured:
        candidates.append((Path(configured), "AW_ACTIVITYWATCH_PATH"))
    candidates.extend((path, "bundled") for path in _package_candidates(platform_name, executable_path))

    if platform_name == "darwin":
        candidates.extend((path, "macOS application") for path in (
            Path("/Applications/ActivityWatch.app"),
            home / "Applications/ActivityWatch.app",
            Path("/opt/homebrew/Applications/ActivityWatch.app"),
            Path("/usr/local/Applications/ActivityWatch.app"),
        ))
        for root in (Path("/opt/homebrew/Caskroom/activitywatch"), Path("/usr/local/Caskroom/activitywatch")):
            if root.is_dir():
                candidates.extend((path, "Homebrew cask") for path in root.glob("*/ActivityWatch.app"))
        path_executable = _path_executable("aw-qt", env.get("PATH"))
        if path_executable is not None:
            candidates.append((path_executable, "PATH"))
    elif platform_name == "win32":
        for variable, relative in (
            ("LOCALAPPDATA", "Programs/ActivityWatch/aw-qt.exe"),
            ("ProgramFiles", "ActivityWatch/aw-qt.exe"),
            ("ProgramFiles(x86)", "ActivityWatch/aw-qt.exe"),
        ):
            parent = env.get(variable)
            if parent:
                candidates.append((Path(parent) / relative, variable))
        path_executable = _path_executable("aw-qt.exe", env.get("PATH"))
        if path_executable is not None:
            candidates.append((path_executable, "PATH"))
    else:
        path_executable = _path_executable("aw-qt", env.get("PATH"))
        if path_executable is None:
            path_executable = Path(shutil.which("aw-qt") or "") if shutil.which("aw-qt") else None
        if path_executable is not None:
            candidates.append((path_executable, "PATH"))

    seen = set()
    for path, source in candidates:
        key = str(path.expanduser())
        if key in seen:
            continue
        seen.add(key)
        installation = _from_candidate(path, platform_name, source)
        if installation is not None:
            return installation
    return None


def launch_activitywatch(installation: ActivityWatchInstallation) -> subprocess.Popen:
    """Launch ActivityWatch using the application bundle on macOS."""

    if installation.app_bundle is not None and sys.platform == "darwin":
        return subprocess.Popen(
            ["open", "-a", str(installation.app_bundle)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(
        [str(installation.executable)],
        cwd=installation.executable.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=(os.name != "nt"),
    )
