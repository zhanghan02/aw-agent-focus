"""Build a self-contained aw-agent-focus package for the current OS."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"


def run(command: list[str], *, cwd: Path = ROOT) -> None:
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def clean_directory(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def pyinstaller_entry(script: Path, name: str, dist: Path, work: Path, *, windowed: bool,
                      onefile: bool = False, add_web: bool = False) -> Path:
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--name", name, "--distpath", str(dist), "--workpath", str(work),
        "--specpath", str(work), "--paths", str(ROOT),
    ]
    command.append("--onefile" if onefile else "--onedir")
    command.append("--windowed" if windowed else "--noconsole")
    if add_web:
        command.extend(["--add-data", f"{ROOT / 'web'}{os.pathsep}web"])
        if os.name == "nt":
            helper = Path("aw_agent_focus/text/foreground.ps1")
            command.extend(["--add-data", f"{ROOT / helper}{os.pathsep}{helper.parent}"])
    command.append(str(script))
    run(command)
    if platform.system() == "Darwin" and windowed:
        result = dist / f"{name}.app"
    elif onefile:
        result = dist / (f"{name}.exe" if os.name == "nt" else name)
    else:
        result = dist / name
    if not result.exists():
        raise RuntimeError(f"PyInstaller did not create {result}")
    return result


def unpack_activitywatch(archive: Path, destination: Path, *, macos: bool) -> Path:
    if macos and archive.suffix.casefold() == ".dmg":
        mountpoint = Path(tempfile.mkdtemp(prefix="activitywatch-mount-"))
        try:
            run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mountpoint), str(archive)])
            matches = sorted(mountpoint.rglob("ActivityWatch.app"))
            if not matches:
                raise RuntimeError("ActivityWatch disk image has no ActivityWatch.app")
            destination.mkdir(parents=True, exist_ok=True)
            target = destination / "ActivityWatch.app"
            shutil.copytree(matches[0], target, symlinks=True)
            return target
        finally:
            subprocess.run(["hdiutil", "detach", str(mountpoint)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(mountpoint, ignore_errors=True)
    extracted = destination.parent / "activitywatch-unpacked"
    clean_directory(extracted)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(extracted)
    if macos:
        matches = sorted(extracted.rglob("ActivityWatch.app"))
        if matches:
            destination.mkdir(parents=True, exist_ok=True)
            target = destination / "ActivityWatch.app"
            shutil.copytree(matches[0], target, symlinks=True)
            return target
        matches = sorted(path for path in extracted.rglob("aw-qt") if path.is_file())
        if not matches:
            raise RuntimeError("ActivityWatch archive has no ActivityWatch.app or aw-qt")
        source_root = matches[0].parent
        while source_root.parent != extracted and source_root.parent.name:
            source_root = source_root.parent
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_root, destination, dirs_exist_ok=True)
        make_macos_binaries_executable(destination)
        return destination / "aw-qt"
    matches = sorted(extracted.rglob("aw-qt.exe"))
    if not matches:
        raise RuntimeError("ActivityWatch archive has no aw-qt.exe")
    source_root = matches[0].parent
    while source_root.parent != extracted and source_root.parent.name:
        source_root = source_root.parent
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_root, destination, dirs_exist_ok=True)
    return destination / "aw-qt.exe"


def copy_activitywatch(source: Path, destination: Path, *, macos: bool) -> Path:
    if macos:
        destination.mkdir(parents=True, exist_ok=True)
        app = source if source.name == "ActivityWatch.app" else source / "ActivityWatch.app"
        if app.is_dir():
            target = destination / "ActivityWatch.app"
            shutil.copytree(app, target, symlinks=True)
            return target
        executable = source if source.name == "aw-qt" else source / "aw-qt"
        if not executable.is_file():
            raise RuntimeError(f"ActivityWatch.app or aw-qt not found at {source}")
        shutil.copytree(executable.parent, destination, dirs_exist_ok=True)
        make_macos_binaries_executable(destination)
        return destination / "aw-qt"
    executable = source if source.name.casefold() == "aw-qt.exe" else source / "aw-qt.exe"
    if not executable.is_file():
        raise RuntimeError(f"aw-qt.exe not found at {executable}")
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(executable.parent, destination, dirs_exist_ok=True)
    return destination / "aw-qt.exe"


def make_macos_binaries_executable(root: Path) -> None:
    executable_names = {
        "aw-qt", "aw-server", "aw-server-rust", "aw-watcher-window", "aw-watcher-window-macos",
        "aw-watcher-afk", "aw-watcher-input", "aw-notify", "aw-sync",
    }
    for path in root.rglob("*"):
        if not path.is_file() or path.name not in executable_names:
            continue
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def build_windows(stage: Path, output: Path, version: str, activitywatch: Path) -> Path:
    stage = stage.resolve()
    output = output.resolve()
    build = ROOT / "build/release"
    dist = build / "dist"
    work = build / "work"
    clean_directory(build)
    launcher = pyinstaller_entry(PACKAGING / "launcher.py", "AW-Agent-Focus", dist, work / "launcher",
                                 windowed=True, onefile=True)
    server = pyinstaller_entry(ROOT / "server.py", "aw-agent-focus-server", dist, work / "server",
                               windowed=False, add_web=True)
    clean_directory(stage)
    shutil.copy2(launcher, stage / launcher.name)
    shutil.copytree(server, stage / "server")
    copy_activitywatch(activitywatch, stage / "activitywatch", macos=False)
    shutil.copy2(PACKAGING / "THIRD_PARTY_NOTICES.md", stage / "THIRD_PARTY_NOTICES.md")
    output.mkdir(parents=True, exist_ok=True)
    installer = output / f"AW-Agent-Focus-Setup-{version}-windows-x64.exe"
    run([
        "iscc", f"/DAppVersion={version}", f"/DSourceDir={stage}",
        f"/DOutputDir={output}", str(PACKAGING / "windows-installer.iss"),
    ])
    if not installer.exists():
        raise RuntimeError(f"Inno Setup did not create {installer}")
    return installer


def build_macos(stage: Path, output: Path, version: str, activitywatch: Path) -> Path:
    stage = stage.resolve()
    output = output.resolve()
    build = ROOT / "build/release"
    dist = build / "dist"
    work = build / "work"
    clean_directory(build)
    launcher = pyinstaller_entry(PACKAGING / "launcher.py", "AW Agent Focus", dist, work / "launcher",
                                 windowed=True)
    server = pyinstaller_entry(ROOT / "server.py", "aw-agent-focus-server", dist, work / "server",
                               windowed=False, add_web=True)
    clean_directory(stage)
    app = stage / launcher.name
    shutil.copytree(launcher, app)
    shutil.copytree(server, app / "Contents/Resources/server")
    copy_activitywatch(activitywatch, app / "Contents/Resources/activitywatch", macos=True)
    shutil.copy2(PACKAGING / "THIRD_PARTY_NOTICES.md", app / "Contents/Resources/THIRD_PARTY_NOTICES.md")
    output.mkdir(parents=True, exist_ok=True)
    dmg = output / f"AW-Agent-Focus-{version}-macos-{platform.machine().lower()}.dmg"
    run([
        "hdiutil", "create", "-volname", "AW Agent Focus", "-srcfolder", str(stage),
        "-ov", "-format", "UDZO", str(dmg),
    ])
    if not dmg.exists():
        raise RuntimeError(f"hdiutil did not create {dmg}")
    return dmg


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--activitywatch-archive", type=Path)
    parser.add_argument("--activitywatch-app", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--stage", type=Path, default=ROOT / "build/release-stage")
    args = parser.parse_args()

    is_macos = platform.system() == "Darwin"
    if bool(args.activitywatch_archive) == bool(args.activitywatch_app):
        parser.error("provide exactly one of --activitywatch-archive or --activitywatch-app")
    if args.activitywatch_app and not is_macos:
        parser.error("--activitywatch-app is only valid on macOS")
    if args.activitywatch_archive and not args.activitywatch_archive.is_file():
        parser.error(f"ActivityWatch archive not found: {args.activitywatch_archive}")

    with tempfile.TemporaryDirectory(prefix="aw-agent-focus-build-") as temporary:
        root = Path(temporary)
        activitywatch = root / "activitywatch"
        if args.activitywatch_archive:
            unpack_activitywatch(args.activitywatch_archive, activitywatch, macos=is_macos)
        else:
            copy_activitywatch(args.activitywatch_app, activitywatch, macos=True)
        if is_macos:
            artifact = build_macos(args.stage, args.output, args.version, activitywatch)
        elif os.name == "nt":
            artifact = build_windows(args.stage, args.output, args.version, activitywatch)
        else:
            parser.error("release packaging supports Windows and macOS only")
    print(f"Created {artifact}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
