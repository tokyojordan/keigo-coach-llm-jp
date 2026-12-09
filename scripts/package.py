"""Build a portable Python app and a bilingual distribution using only the standard library."""
import tempfile
import zipapp
import zipfile
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns

ROOT = Path(__file__).resolve().parents[1]
MAC_LINUX = """#!/bin/sh
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo 'Install Python 3.10 or newer. / Python 3.10 以降をインストールしてください。'
    echo 'https://www.python.org/downloads/'
    read -r answer
    exit 1
fi
python3 Keigo-Coach.pyz "$@"
status=$?
if [ "$status" -ne 0 ]; then
    echo 'Press Enter to close. / Enter キーで閉じます。'
    read -r answer
fi
exit "$status"
"""
WINDOWS = """@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
    py -3 Keigo-Coach.pyz %*
    goto finished
)
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
    python Keigo-Coach.pyz %*
    goto finished
)
echo Install Python 3.10 or newer. / Python 3.10 以降をインストールしてください。
echo https://www.python.org/downloads/
pause
exit /b 1
:finished
if errorlevel 1 pause
"""


def normalize_tree(folder):
    folder.chmod(0o755)
    for item in folder.rglob("*"):
        item.chmod(0o755 if item.is_dir() else 0o644)


def build(dist=ROOT / "dist"):
    dist = Path(dist)
    dist.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "app"
        copytree(ROOT / "keigo_desk", stage / "keigo_desk", ignore=ignore_patterns("__pycache__", "*.pyc"))
        app = dist / "Keigo-Coach.pyz"
        (stage / "__main__.py").write_text("from keigo_desk.server import main\nraise SystemExit(main())\n", encoding="utf-8")
        normalize_tree(stage)
        zipapp.create_archive(stage, app, interpreter="/usr/bin/env python3", compressed=True)
        app.chmod(0o755)
        release = Path(tmp) / "Keigo-Coach"
        release.mkdir()
        copyfile(app, release / app.name)
        copyfile(ROOT / "README.md", release / "README.md")
        copyfile(ROOT / "LICENSE", release / "LICENSE")
        unix = release / "Start Keigo Coach.command"
        unix.write_text(MAC_LINUX, encoding="utf-8")
        unix.chmod(0o755)
        (release / "Start Keigo Coach.cmd").write_bytes(WINDOWS.replace("\n", "\r\n").encode("utf-8"))
        # Include the editable project and its tests in the same shareable download.
        source = release / "source"
        copytree(stage / "keigo_desk", source / "keigo_desk")
        for filename in (".gitignore", "LICENSE", "README.md", "pyproject.toml"):
            copyfile(ROOT / filename, source / filename)
        for folder in ("scripts", "tests"):
            copytree(ROOT / folder, source / folder, ignore=ignore_patterns("__pycache__", "*.pyc"))
        normalize_tree(source)
        target = dist / "Keigo-Coach.zip"
        executables = {"Keigo-Coach.pyz", "Start Keigo Coach.command"}
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(release.rglob("*")):
                if path.is_file():
                    arcname = path.relative_to(release.parent).as_posix()
                    info = zipfile.ZipInfo.from_file(path, arcname)
                    info.create_system = 3
                    mode = 0o100755 if path.parent == release and path.name in executables else 0o100644
                    info.external_attr = mode << 16
                    info.extra = b""
                    archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return target


if __name__ == "__main__":
    print(build())
