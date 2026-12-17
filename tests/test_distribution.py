import os
import subprocess
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import build
from codex_sift.logs import LIMIT, capture
from codex_sift.store import Store
from measure import samples


class PackageTests(unittest.TestCase):
    def test_bundle_in_an_empty_project(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / ".git").mkdir()
            cli = build.build(root / "tool")
            env = dict(os.environ, CODEX_HOME=d, XDG_STATE_HOME=str(root / "state"))

            def run(*args):
                return subprocess.check_output(
                    [sys.executable, str(cli), *args], env=env, cwd=d, text=True
                ).strip()

            self.assertIn("No readable", run("status"))
            draft = subprocess.check_output(
                [sys.executable, str(cli), "preview", "--json"],
                input="Add a PRIVATE_DRAFT widget",
                env=env,
                cwd=d,
                text=True,
            )
            self.assertIn('"basis": "unavailable"', draft)
            self.assertNotIn("PRIVATE_DRAFT", draft)
            self.assertIn(
                '"reason": "missing"',
                run("watch", "--project-root", d, "--once", "--json"),
            )
            run("handoff", "--goal", "Personal goal", "--next", "Keep it local")
            page = Path(run("report"))
            self.assertIn("Personal goal", page.read_text())
            run("handoff", "--clear")
            self.assertNotIn("Personal goal", page.read_text())
            with ZipFile(cli) as files:
                self.assertIn("codex_sift/report.html", files.namelist())
                self.assertNotIn("build.py", files.namelist())

    def test_build_does_not_replace_user_program(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "existing"
            target.write_text("previous")
            with self.assertRaises(ValueError):
                build.build(target)
            self.assertEqual(target.read_text(), "previous")

    def test_sample_diagnostics(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(base=Path(d))
            for name, data, expected in samples():
                with self.subTest(name=name):
                    stream = BytesIO()
                    capture(store, [], LIMIT, stdin=BytesIO(data), stdout=stream)
                    self.assertIn(expected, stream.getvalue())
                    self.assertLessEqual(len(stream.getvalue()), min(LIMIT, len(data)))


class ReleaseChecks(unittest.TestCase):
    def test_build_includes_license_demo_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = build.build(Path(tmp) / "sift-cli")
            with ZipFile(app) as archive:
                names = set(archive.namelist())
                self.assertTrue(
                    {
                        "codex_sift/demo.py",
                        "codex_sift/report.html",
                        "codex_sift/panel.html",
                        "LICENSE",
                    }
                    <= names
                )
                self.assertEqual(
                    archive.read("LICENSE"), (build.ROOT / "LICENSE").read_bytes()
                )
            first = app.read_bytes()
            self.assertEqual(build.build(app).read_bytes(), first)

    def test_source_allowlist_is_complete(self):
        allowed = set(build.SOURCES)
        self.assertEqual(len(allowed), len(build.SOURCES))
        for name in ("LICENSE", "build.py", "pyproject.toml", "README.md"):
            self.assertIn(name, allowed)
        for folder, ext in (
            ("tests", "py"),
            ("codex_sift", "py"),
            ("codex_sift", "html"),
            ("macos", "swift"),
        ):
            for path in (build.ROOT / folder).glob("*." + ext):
                self.assertIn(path.relative_to(build.ROOT).as_posix(), allowed)
        for name in allowed:
            self.assertTrue((build.ROOT / name).is_file(), name)
