"""Build a single-file CLI with the Python standard library. No package downloads."""

import argparse
import os
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from codex_sift import __version__
from codex_sift.project import DEFAULT_PATH
from codex_sift.store import atomic_write

ROOT = Path(__file__).resolve().parent
ENTRY = b"from codex_sift.cli import main\nraise SystemExit(main())\n"
MAGIC = b"#!/usr/bin/env python3\n# Codex Sift zipapp\n"
APP = [
    "__init__.py",
    "__main__.py",
    "activity.py",
    "live.py",
    "panel.py",
    "panel.html",
    "hud_demo.html",
    "history.py",
    "tasks.py",
    "cli.py",
    "demo.py",
    "logs.py",
    "project.py",
    "recommend.py",
    "report.py",
    "report.html",
    "store.py",
    "usage.py",
]
SOURCES = [
    "sift",
    "Sift.command",
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "docs/guide.md",
    "docs/images/hud.png",
    "docs/images/ring.png",
    "benchmarks/coverage.py",
    "benchmarks/README.md",
    "benchmarks/field.md",
    "STUDY.md",
    "build.py",
    "measure.py",
    ".gitignore",
    "macos/SiftLive.swift",
    "macos/ComposerHUD.swift",
    "macos/HUDViews.swift",
    "macos/ModelPicker.swift",
    "macos/DraftPreview.swift",
    "macos/tools/MakeIcon.swift",
    "macos/install.py",
    "tests/test_live.py",
    "tests/test_panel.py",
    "tests/test_history.py",
    "tests/test_tasks.py",
    "tests/test_recommend.py",
    "tests/__init__.py",
    "tests/test_distribution.py",
    "tests/test_resilience.py",
    "tests/test_workflows.py",
    "tests/test_demo.py",
    "tests/test_store.py",
    "tests/test_interruption.py",
    "tests/test_context.py",
    "tests/test_logs.py",
] + ["codex_sift/" + name for name in APP]


def include(bundle, path, prefix=""):
    source = ROOT / path
    if source.is_symlink() or ROOT not in source.resolve().parents:
        raise ValueError("Unexpected external source path")
    entry = ZipInfo(prefix + path)
    entry.compress_type = ZIP_DEFLATED
    entry.external_attr = (0o100755 if os.access(source, os.X_OK) else 0o100644) << 16
    bundle.writestr(entry, source.read_bytes())


def source_archive():
    target = ROOT / "dist" / f"codex-sift-{__version__}-source.zip"
    target.parent.mkdir(exist_ok=True)
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        for path in SOURCES:
            include(bundle, path, "codex-sift/")
    atomic_write(target, output.getvalue(), 0o644)
    return target


def build(target):
    if target.is_symlink():
        raise ValueError("Refusing to overwrite a symbolic link")
    if target.exists():
        with target.open("rb") as old:
            if old.read(len(MAGIC)) != MAGIC:
                raise ValueError("Destination is not a Codex Sift executable")
    target.parent.mkdir(parents=True, exist_ok=True)
    output = BytesIO()
    output.write(MAGIC)
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        # Fix timestamp and permissions on the generated entry point as well.
        entry = ZipInfo("__main__.py")
        entry.external_attr = 0o100644 << 16
        bundle.writestr(entry, ENTRY)
        include(bundle, "LICENSE")
        for name in APP:
            include(bundle, "codex_sift/" + name)
    atomic_write(target, output.getvalue(), 0o755)
    return target


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    choices = ap.add_mutually_exclusive_group()
    choices.add_argument(
        "--source", action="store_true", help="Build the source-only archive"
    )
    choices.add_argument(
        "--install", action="store_true", help="Write to ~/.local/bin/codex-sift"
    )
    args = ap.parse_args()
    try:
        print(
            source_archive()
            if args.source
            else build(DEFAULT_PATH if args.install else ROOT / "dist" / "codex-sift")
        )
    except (ValueError, OSError) as error:
        sys.exit(str(error))
